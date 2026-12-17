#pragma once

#include "avs/models/model_downloader.hpp"
#include "avs/models/model_manifest.hpp"
#include <filesystem>
#include <memory>
#include <string>
#include <vector>

namespace avs::models {

enum class ModelStatus {
    NotDownloaded,
    Downloading,
    Ready,
    Corrupt,
    Error
};

[[nodiscard]] const char* to_string(ModelStatus status) noexcept;

struct ModelInfo {
    ModelDescriptor descriptor;
    ModelStatus status{ModelStatus::NotDownloaded};
    std::filesystem::path local_path;
    uint64_t downloaded_bytes{0};
    std::string error_message;
};

class ModelManager {
public:
    explicit ModelManager(ModelManifest manifest,
                          std::filesystem::path models_dir = {},
                          std::filesystem::path scratch_dir = {});

    [[nodiscard]] const ModelManifest& manifest() const noexcept { return manifest_; }
    [[nodiscard]] const std::filesystem::path& models_dir() const noexcept { return models_dir_; }
    [[nodiscard]] const std::filesystem::path& scratch_dir() const noexcept { return scratch_dir_; }

    [[nodiscard]] ModelStatus check_model_status(const std::string& model_id) const;
    [[nodiscard]] std::filesystem::path get_model_path(const std::string& model_id) const;
    [[nodiscard]] std::vector<ModelInfo> list_models() const;

    [[nodiscard]] bool is_cpu_baseline_ready() const;

    bool download_model(const std::string& model_id,
                        ProgressCallback progress_cb = nullptr,
                        std::shared_ptr<CancellationToken> cancel_token = nullptr);

    [[nodiscard]] static std::string format_worker_progress(uint64_t request_id,
                                                            const std::string& model_id,
                                                            const DownloadProgress& progress);

    static bool write_verified_receipt(const std::filesystem::path& destination_file,
                                       const ModelDescriptor& descriptor);
    static bool verify_receipt(const std::filesystem::path& destination_file,
                               const ModelDescriptor& descriptor);

private:
    ModelManifest manifest_;
    std::filesystem::path models_dir_;
    std::filesystem::path scratch_dir_;
    ModelDownloader downloader_;
};

} // namespace avs::models

