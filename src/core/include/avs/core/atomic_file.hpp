#pragma once

#include <filesystem>
#include <string>

namespace avs::core {

class OwnedScratchDirectory {
public:
    explicit OwnedScratchDirectory(const std::filesystem::path& base_dir, const std::string& prefix = "scratch_");
    ~OwnedScratchDirectory();

    OwnedScratchDirectory(const OwnedScratchDirectory&) = delete;
    OwnedScratchDirectory& operator=(const OwnedScratchDirectory&) = delete;

    OwnedScratchDirectory(OwnedScratchDirectory&& other) noexcept;
    OwnedScratchDirectory& operator=(OwnedScratchDirectory&& other) noexcept;

    [[nodiscard]] const std::filesystem::path& path() const noexcept { return path_; }
    void release() noexcept { released_ = true; }

private:
    std::filesystem::path path_;
    bool released_{false};
};

// Atomically promotes staged_part_path to destination_path.
// Enforces no-replace policy: if destination_path already exists, fails closed.
// Syncs parent directory to durable storage.
void atomic_publish_file(const std::filesystem::path& staged_part_path, const std::filesystem::path& destination_path);

} // namespace avs::core

