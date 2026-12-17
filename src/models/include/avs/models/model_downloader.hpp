#pragma once

#include "avs/models/model_manifest.hpp"
#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <memory>
#include <string>

namespace avs::models {

enum class DownloadState {
    Idle,
    Connecting,
    Downloading,
    Verifying,
    Completed,
    Failed,
    Cancelled
};

[[nodiscard]] const char* to_string(DownloadState state) noexcept;

struct DownloadProgress {
    uint64_t bytes_received{0};
    uint64_t total_bytes{0};
    double speed_bytes_per_sec{0.0};
    DownloadState state{DownloadState::Idle};
    std::string error_message;
};

using ProgressCallback = std::function<void(const DownloadProgress&)>;

class CancellationToken {
public:
    void cancel() noexcept { cancelled_.store(true, std::memory_order_relaxed); }
    [[nodiscard]] bool is_cancelled() const noexcept { return cancelled_.load(std::memory_order_relaxed); }
    void reset() noexcept { cancelled_.store(false, std::memory_order_relaxed); }

private:
    std::atomic<bool> cancelled_{false};
};

struct DownloadResult {
    bool success{false};
    DownloadState final_state{DownloadState::Failed};
    std::string error_message;
    std::filesystem::path final_path;
    uint64_t bytes_downloaded{0};
};

class ModelDownloader {
public:
    explicit ModelDownloader(std::filesystem::path scratch_dir = {});

    [[nodiscard]] const std::filesystem::path& scratch_dir() const noexcept { return scratch_dir_; }
    void set_scratch_dir(std::filesystem::path scratch_dir) { scratch_dir_ = std::move(scratch_dir); }

    [[nodiscard]] DownloadResult download(
        const ModelDescriptor& descriptor,
        const std::filesystem::path& destination_dir,
        ProgressCallback progress_cb = nullptr,
        std::shared_ptr<CancellationToken> cancel_token = nullptr);

    [[nodiscard]] DownloadResult download_from_url(
        const std::string& url,
        const ModelDescriptor& descriptor,
        const std::filesystem::path& destination_dir,
        ProgressCallback progress_cb = nullptr,
        std::shared_ptr<CancellationToken> cancel_token = nullptr);

private:
    std::filesystem::path scratch_dir_;
};

} // namespace avs::models

