#if defined(_WIN32)

#include "avs/pal/process_supervisor.hpp"
#ifndef WIN32_LEAN_AND_MEAN
    #define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <sstream>
#include <stdexcept>

namespace avs::pal {

namespace {

std::wstring to_wstring(const std::string& str) {
    if (str.empty()) return {};
    int size = MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), nullptr, 0);
    std::wstring result(size, 0);
    MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), result.data(), size);
    return result;
}

std::wstring build_command_line(const std::filesystem::path& executable, const std::vector<std::string>& args) {
    std::wostringstream oss;
    oss << L"\"" << executable.wstring() << L"\"";
    for (const auto& arg : args) {
        std::wstring warg = to_wstring(arg);
        if (warg.find(L' ') != std::wstring::npos || warg.find(L'\t') != std::wstring::npos) {
            oss << L" \"" << warg << L"\"";
        } else {
            oss << L" " << warg;
        }
    }
    return oss.str();
}

} // namespace

class WinJobProcessSupervisor : public IProcessSupervisor {
public:
    WinJobProcessSupervisor() {
        job_handle_ = CreateJobObjectW(nullptr, nullptr);
        if (!job_handle_) {
            throw std::runtime_error("CreateJobObjectW failed with error: " + std::to_string(GetLastError()));
        }

        JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli = {0};
        jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!SetInformationJobObject(job_handle_, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli))) {
            CloseHandle(job_handle_);
            job_handle_ = nullptr;
            throw std::runtime_error("SetInformationJobObject failed with error: " + std::to_string(GetLastError()));
        }
    }

    ~WinJobProcessSupervisor() override {
        kill_tree();
    }

    void spawn(
        const std::filesystem::path& executable,
        const std::vector<std::string>& args,
        const std::filesystem::path& working_dir
    ) override {
        kill_tree();

        // Recreate job if it was closed
        if (!job_handle_) {
            job_handle_ = CreateJobObjectW(nullptr, nullptr);
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli = {0};
            jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            SetInformationJobObject(job_handle_, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli));
        }

        std::wstring cmd_line = build_command_line(executable, args);
        std::vector<wchar_t> cmd_buf(cmd_line.begin(), cmd_line.end());
        cmd_buf.push_back(L'\0');

        STARTUPINFOW si = {0};
        si.cb = sizeof(si);
        PROCESS_INFORMATION pi = {0};

        LPCWSTR cwd = working_dir.empty() ? nullptr : working_dir.c_str();

        BOOL ok = CreateProcessW(
            nullptr,
            cmd_buf.data(),
            nullptr,
            nullptr,
            FALSE,
            CREATE_SUSPENDED,
            nullptr,
            cwd,
            &si,
            &pi
        );

        if (!ok) {
            throw std::runtime_error("CreateProcessW failed with error: " + std::to_string(GetLastError()));
        }

        if (!AssignProcessToJobObject(job_handle_, pi.hProcess)) {
            TerminateProcess(pi.hProcess, 1);
            CloseHandle(pi.hProcess);
            CloseHandle(pi.hThread);
            throw std::runtime_error("AssignProcessToJobObject failed with error: " + std::to_string(GetLastError()));
        }

        ResumeThread(pi.hThread);
        CloseHandle(pi.hThread);

        process_handle_ = pi.hProcess;
    }

    bool wait_for_exit(uint32_t timeout_ms, int32_t* exit_code) override {
        if (!process_handle_) {
            return true;
        }

        DWORD wait_res = WaitForSingleObject(process_handle_, timeout_ms);
        if (wait_res == WAIT_OBJECT_0) {
            if (exit_code) {
                DWORD code = 0;
                GetExitCodeProcess(process_handle_, &code);
                *exit_code = static_cast<int32_t>(code);
            }
            CloseHandle(process_handle_);
            process_handle_ = nullptr;
            return true;
        } else if (wait_res == WAIT_TIMEOUT) {
            return false;
        }

        throw std::runtime_error("WaitForSingleObject failed with error: " + std::to_string(GetLastError()));
    }

    void kill_tree() override {
        if (job_handle_) {
            TerminateJobObject(job_handle_, 1);
            CloseHandle(job_handle_);
            job_handle_ = nullptr;
        }
        if (process_handle_) {
            CloseHandle(process_handle_);
            process_handle_ = nullptr;
        }
    }

    [[nodiscard]] bool is_running() const override {
        if (!process_handle_) return false;
        DWORD code = 0;
        if (GetExitCodeProcess(process_handle_, &code)) {
            return (code == STILL_ACTIVE);
        }
        return false;
    }

private:
    HANDLE job_handle_{nullptr};
    HANDLE process_handle_{nullptr};
};

std::unique_ptr<IProcessSupervisor> create_platform_process_supervisor() {
    return std::make_unique<WinJobProcessSupervisor>();
}

} // namespace avs::pal

#endif

