#include "avs/worker/worker_client.hpp"
#include <iostream>
#include <stdexcept>
#include <vector>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace avs::worker {

struct WorkerClient::Impl {
#ifdef _WIN32
    HANDLE hChildStdIn_Write{NULL};
    HANDLE hChildStdOut_Read{NULL};
    HANDLE hJob{NULL};
    PROCESS_INFORMATION pi{};
    bool running{false};

    ~Impl() {
        cleanup();
    }

    void cleanup() {
        running = false;
        if (hChildStdIn_Write) {
            CloseHandle(hChildStdIn_Write);
            hChildStdIn_Write = NULL;
        }
        if (hChildStdOut_Read) {
            CloseHandle(hChildStdOut_Read);
            hChildStdOut_Read = NULL;
        }
        if (pi.hProcess) {
            TerminateProcess(pi.hProcess, 0);
            WaitForSingleObject(pi.hProcess, 1000);
            CloseHandle(pi.hProcess);
            pi.hProcess = NULL;
        }
        if (pi.hThread) {
            CloseHandle(pi.hThread);
            pi.hThread = NULL;
        }
        if (hJob) {
            CloseHandle(hJob);
            hJob = NULL;
        }
    }
#endif
};

WorkerClient::WorkerClient(std::filesystem::path worker_executable_path)
    : worker_path_(std::move(worker_executable_path))
    , impl_(std::make_unique<Impl>()) {
}

WorkerClient::~WorkerClient() = default;

WorkerClient::WorkerClient(WorkerClient&&) noexcept = default;
WorkerClient& WorkerClient::operator=(WorkerClient&&) noexcept = default;

bool WorkerClient::start() {
#ifdef _WIN32
    if (impl_->running) {
        return true;
    }

    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(SECURITY_ATTRIBUTES);
    sa.bInheritHandle = TRUE;
    sa.lpSecurityDescriptor = NULL;

    HANDLE hChildStdIn_Read = NULL;
    HANDLE hChildStdOut_Write = NULL;

    if (!CreatePipe(&impl_->hChildStdOut_Read, &hChildStdOut_Write, &sa, 0)) {
        return false;
    }
    if (!SetHandleInformation(impl_->hChildStdOut_Read, HANDLE_FLAG_INHERIT, 0)) {
        CloseHandle(hChildStdOut_Write);
        CloseHandle(impl_->hChildStdOut_Read);
        return false;
    }

    if (!CreatePipe(&hChildStdIn_Read, &impl_->hChildStdIn_Write, &sa, 0)) {
        CloseHandle(hChildStdOut_Write);
        CloseHandle(impl_->hChildStdOut_Read);
        return false;
    }
    if (!SetHandleInformation(impl_->hChildStdIn_Write, HANDLE_FLAG_INHERIT, 0)) {
        CloseHandle(hChildStdIn_Read);
        CloseHandle(impl_->hChildStdIn_Write);
        CloseHandle(hChildStdOut_Write);
        CloseHandle(impl_->hChildStdOut_Read);
        return false;
    }

    // Windows Job Object for automatic process-tree cleanup
    impl_->hJob = CreateJobObjectW(NULL, NULL);
    if (impl_->hJob) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli{};
        jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(impl_->hJob, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli));
    }

    STARTUPINFOW si{};
    si.cb = sizeof(STARTUPINFOW);
    si.hStdError = hChildStdOut_Write;
    si.hStdOutput = hChildStdOut_Write;
    si.hStdInput = hChildStdIn_Read;
    si.dwFlags |= STARTF_USESTDHANDLES;

    std::wstring cmd = L"\"" + worker_path_.wstring() + L"\"";
    std::vector<wchar_t> cmd_buf(cmd.begin(), cmd.end());
    cmd_buf.push_back(L'\0');

    BOOL success = CreateProcessW(
        NULL,
        cmd_buf.data(),
        NULL,
        NULL,
        TRUE,
        CREATE_NO_WINDOW | CREATE_SUSPENDED,
        NULL,
        NULL,
        &si,
        &impl_->pi);

    CloseHandle(hChildStdIn_Read);
    CloseHandle(hChildStdOut_Write);

    if (!success) {
        impl_->cleanup();
        return false;
    }

    if (impl_->hJob) {
        AssignProcessToJobObject(impl_->hJob, impl_->pi.hProcess);
    }
    ResumeThread(impl_->pi.hThread);

    impl_->running = true;
    return true;
#else
    return false;
#endif
}

void WorkerClient::stop() {
#ifdef _WIN32
    impl_->cleanup();
#endif
}

bool WorkerClient::is_running() const noexcept {
#ifdef _WIN32
    return impl_->running;
#else
    return false;
#endif
}

std::string WorkerClient::call_method(
    const std::string& method,
    const std::string& params_json,
    WorkerProgressCallback progress_cb,
    std::chrono::milliseconds timeout) {

    (void)timeout;
    if (!is_running() && !start()) {
        throw std::runtime_error("Failed to start worker process: " + worker_path_.string());
    }

#ifdef _WIN32
    uint64_t req_id = next_request_id_++;

    avs::core::RequestEnvelope req;
    req.request_id = req_id;
    req.method = method;
    req.params_json = params_json;

    std::string line = avs::core::NdjsonCodec::serialize(req);
    DWORD bytes_written = 0;
    if (!WriteFile(impl_->hChildStdIn_Write, line.data(), static_cast<DWORD>(line.size()), &bytes_written, NULL)) {
        throw std::runtime_error("Failed to write request to worker stdin");
    }

    // Read responses line by line
    std::string read_buf;
    char ch = 0;
    DWORD bytes_read = 0;

    while (true) {
        read_buf.clear();
        while (ReadFile(impl_->hChildStdOut_Read, &ch, 1, &bytes_read, NULL) && bytes_read > 0) {
            if (ch == '\n') break;
            if (read_buf.size() > avs::core::MAX_NDJSON_LINE_BYTES) {
                throw std::runtime_error("Worker response line exceeded maximum NDJSON bound (65536 bytes)");
            }
            read_buf += ch;
        }

        if (read_buf.empty()) {
            throw std::runtime_error("Worker process closed stdout unexpectedly");
        }
        if (read_buf.back() == '\r') {
            read_buf.pop_back();
        }

        auto envelope = avs::core::NdjsonCodec::deserialize(read_buf);

        if (std::holds_alternative<avs::core::ProgressEnvelope>(envelope)) {
            const auto& prog = std::get<avs::core::ProgressEnvelope>(envelope);
            if (progress_cb) {
                progress_cb(prog);
            }
        } else if (std::holds_alternative<avs::core::ResponseEnvelope>(envelope)) {
            const auto& resp = std::get<avs::core::ResponseEnvelope>(envelope);
            if (resp.request_id != req_id) {
                throw std::runtime_error("Worker response request_id mismatch: expected " +
                                         std::to_string(req_id) + ", got " + std::to_string(resp.request_id));
            }
            return resp.result_json;
        } else if (std::holds_alternative<avs::core::ErrorEnvelope>(envelope)) {
            const auto& err = std::get<avs::core::ErrorEnvelope>(envelope);
            throw std::runtime_error("Worker method error (" + std::to_string(err.code) + "): " + err.message);
        }
    }
#else
    (void)method;
    (void)params_json;
    (void)progress_cb;
    throw std::runtime_error("WorkerClient not supported on this platform");
#endif
}

} // namespace avs::worker

