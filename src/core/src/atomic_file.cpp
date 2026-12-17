#include "avs/core/atomic_file.hpp"
#include <chrono>
#include <fstream>
#include <random>
#include <sstream>
#include <stdexcept>

#if defined(_WIN32)
    #ifndef WIN32_LEAN_AND_MEAN
        #define WIN32_LEAN_AND_MEAN
    #endif
    #include <windows.h>
#else
    #include <fcntl.h>
    #include <unistd.h>
#endif

namespace avs::core {

namespace {

std::string generate_random_suffix() {
    auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    std::random_device rd;
    std::mt19937_64 gen(rd() ^ now);
    std::uniform_int_distribution<uint64_t> dis;
    std::ostringstream oss;
    oss << std::hex << dis(gen);
    return oss.str();
}

} // namespace

OwnedScratchDirectory::OwnedScratchDirectory(const std::filesystem::path& base_dir, const std::string& prefix) {
    std::filesystem::path candidate = base_dir / (prefix + generate_random_suffix());
    while (std::filesystem::exists(candidate)) {
        candidate = base_dir / (prefix + generate_random_suffix());
    }
    std::filesystem::create_directories(candidate);
    path_ = candidate;
}

OwnedScratchDirectory::~OwnedScratchDirectory() {
    if (!released_ && !path_.empty()) {
        std::error_code ec;
        std::filesystem::remove_all(path_, ec);
    }
}

OwnedScratchDirectory::OwnedScratchDirectory(OwnedScratchDirectory&& other) noexcept
    : path_(std::move(other.path_)), released_(other.released_) {
    other.released_ = true;
}

OwnedScratchDirectory& OwnedScratchDirectory::operator=(OwnedScratchDirectory&& other) noexcept {
    if (this != &other) {
        if (!released_ && !path_.empty()) {
            std::error_code ec;
            std::filesystem::remove_all(path_, ec);
        }
        path_ = std::move(other.path_);
        released_ = other.released_;
        other.released_ = true;
    }
    return *this;
}

void atomic_publish_file(const std::filesystem::path& staged_part_path, const std::filesystem::path& destination_path) {
    if (!std::filesystem::exists(staged_part_path)) {
        throw std::runtime_error("Staged part file does not exist: " + staged_part_path.string());
    }

    // Strict no-replace check
    if (std::filesystem::exists(destination_path)) {
        throw std::runtime_error("Destination file already exists (atomic no-replace policy enforced): " + destination_path.string());
    }

    auto parent_dir = destination_path.parent_path();
    if (!parent_dir.empty()) {
        std::filesystem::create_directories(parent_dir);
    }

#if defined(_WIN32)
    // MoveFileExW without MOVEFILE_REPLACE_EXISTING ensures fail-closed atomic move
    BOOL ok = MoveFileExW(
        staged_part_path.c_str(),
        destination_path.c_str(),
        MOVEFILE_COPY_ALLOWED
    );
    if (!ok) {
        DWORD err = GetLastError();
        throw std::runtime_error("MoveFileExW failed with error code: " + std::to_string(err));
    }

    // Parent directory flush
    HANDLE h_dir = CreateFileW(
        parent_dir.c_str(),
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        nullptr,
        OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS,
        nullptr
    );
    if (h_dir != INVALID_HANDLE_VALUE) {
        FlushFileBuffers(h_dir);
        CloseHandle(h_dir);
    }
#else
    // POSIX rename: check first, or link + unlink
    int res = link(staged_part_path.c_str(), destination_path.c_str());
    if (res != 0) {
        throw std::runtime_error("link() failed during atomic publication: " + std::string(strerror(errno)));
    }
    unlink(staged_part_path.c_str());

    int dir_fd = open(parent_dir.c_str(), O_RDONLY | O_DIRECTORY);
    if (dir_fd >= 0) {
        fsync(dir_fd);
        close(dir_fd);
    }
#endif
}

} // namespace avs::core

