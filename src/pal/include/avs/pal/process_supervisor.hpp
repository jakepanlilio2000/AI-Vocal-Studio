#pragma once

#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>
#include <vector>

namespace avs::pal {

class IProcessSupervisor {
public:
    virtual ~IProcessSupervisor() = default;
    virtual void spawn(
        const std::filesystem::path& executable,
        const std::vector<std::string>& args,
        const std::filesystem::path& working_dir = {}
    ) = 0;
    virtual bool wait_for_exit(uint32_t timeout_ms, int32_t* exit_code = nullptr) = 0;
    virtual void kill_tree() = 0;
    [[nodiscard]] virtual bool is_running() const = 0;
};

[[nodiscard]] std::unique_ptr<IProcessSupervisor> create_platform_process_supervisor();

} // namespace avs::pal

