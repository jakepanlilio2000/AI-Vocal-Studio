#if defined(__APPLE__)

#include "avs/pal/process_supervisor.hpp"
#include <csignal>
#include <chrono>
#include <spawn.h>
#include <sys/wait.h>
#include <thread>
#include <vector>

extern char** environ;

namespace avs::pal {

class PosixGroupProcessSupervisor : public IProcessSupervisor {
public:
    ~PosixGroupProcessSupervisor() override {
        kill_tree();
    }

    void spawn(
        const std::filesystem::path& executable,
        const std::vector<std::string>& args,
        const std::filesystem::path& /*working_dir*/
    ) override {
        kill_tree();

        std::vector<std::string> all_args;
        all_args.push_back(executable.string());
        for (const auto& a : args) {
            all_args.push_back(a);
        }

        std::vector<char*> argv;
        for (auto& str : all_args) {
            argv.push_back(const_cast<char*>(str.c_str()));
        }
        argv.push_back(nullptr);

        posix_spawnattr_t attr;
        posix_spawnattr_init(&attr);
        posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETPGROUP);
        posix_spawnattr_setpgroup(&attr, 0);

        int status = posix_spawnp(&pid_, executable.c_str(), nullptr, &attr, argv.data(), environ);
        posix_spawnattr_destroy(&attr);

        if (status != 0) {
            pid_ = -1;
            throw std::runtime_error("posix_spawnp failed with status: " + std::to_string(status));
        }
    }

    bool wait_for_exit(uint32_t timeout_ms, int32_t* exit_code) override {
        if (pid_ <= 0) return true;

        auto start = std::chrono::steady_clock::now();
        while (true) {
            int status = 0;
            pid_t res = waitpid(pid_, &status, WNOHANG);
            if (res == pid_) {
                if (exit_code) {
                    *exit_code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
                }
                pid_ = -1;
                return true;
            } else if (res < 0) {
                pid_ = -1;
                return true;
            }

            auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::steady_clock::now() - start
            ).count();
            if (elapsed >= timeout_ms) {
                return false;
            }

            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
    }

    void kill_tree() override {
        if (pid_ > 0) {
            killpg(pid_, SIGKILL);
            int status = 0;
            waitpid(pid_, &status, WNOHANG);
            pid_ = -1;
        }
    }

    [[nodiscard]] bool is_running() const override {
        if (pid_ <= 0) return false;
        int status = 0;
        pid_t res = waitpid(pid_, &status, WNOHANG);
        return (res == 0);
    }

private:
    pid_t pid_{-1};
};

std::unique_ptr<IProcessSupervisor> create_platform_process_supervisor() {
    return std::make_unique<PosixGroupProcessSupervisor>();
}

} // namespace avs::pal

#endif

