#include "avs/models/model_manager.hpp"
#include "avs/core/ndjson_v2.hpp"
#include "avs/core/sha256.hpp"
#include "avs/core/time_types.hpp"
#include "avs/pal/paths.hpp"

#include <algorithm>
#include <chrono>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <sstream>

namespace avs::models {

const char* to_string(ModelStatus status) noexcept {
    switch (status) {
        case ModelStatus::NotDownloaded: return "not_downloaded";
        case ModelStatus::Downloading: return "downloading";
        case ModelStatus::Ready: return "ready";
        case ModelStatus::Corrupt: return "corrupt";
        case ModelStatus::Error: return "error";
    }
    return "unknown";
}

ModelManager::ModelManager(ModelManifest manifest,
                           std::filesystem::path models_dir,
                           std::filesystem::path scratch_dir)
    : manifest_(std::move(manifest))
    , models_dir_(std::move(models_dir))
    , scratch_dir_(std::move(scratch_dir)) {
    if (models_dir_.empty()) {
        models_dir_ = avs::pal::get_models_dir();
    }
    if (scratch_dir_.empty()) {
        scratch_dir_ = avs::pal::get_scratch_dir();
    }
    downloader_.set_scratch_dir(scratch_dir_);
}

ModelStatus ModelManager::check_model_status(const std::string& model_id) const {
    auto desc = manifest_.find_model(model_id);
    if (!desc.has_value()) {
        return ModelStatus::Error;
    }

    std::filesystem::path local_path = models_dir_ / desc->filename;
    std::error_code ec;
    if (!std::filesystem::exists(local_path, ec)) {
        return ModelStatus::NotDownloaded;
    }

    uint64_t actual_size = std::filesystem::file_size(local_path, ec);
    if (actual_size != desc->expected_bytes) {
        return ModelStatus::Corrupt;
    }

    if (verify_receipt(local_path, *desc)) {
        return ModelStatus::Ready;
    }

    std::string actual_hash = avs::core::compute_sha256_file(local_path);
    std::string expected_hash = desc->sha256;
    std::transform(actual_hash.begin(), actual_hash.end(), actual_hash.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    std::transform(expected_hash.begin(), expected_hash.end(), expected_hash.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });

    if (actual_hash == expected_hash) {
        (void)write_verified_receipt(local_path, *desc);
        return ModelStatus::Ready;
    }

    return ModelStatus::Corrupt;
}

std::filesystem::path ModelManager::get_model_path(const std::string& model_id) const {
    auto desc = manifest_.find_model(model_id);
    if (!desc.has_value()) {
        return {};
    }
    return models_dir_ / desc->filename;
}

std::vector<ModelInfo> ModelManager::list_models() const {
    std::vector<ModelInfo> infos;
    for (const auto& desc : manifest_.models()) {
        ModelInfo info;
        info.descriptor = desc;
        info.local_path = models_dir_ / desc.filename;
        info.status = check_model_status(desc.model_id);

        std::error_code ec;
        if (std::filesystem::exists(info.local_path, ec)) {
            info.downloaded_bytes = std::filesystem::file_size(info.local_path, ec);
        } else {
            info.downloaded_bytes = 0;
        }

        infos.push_back(std::move(info));
    }
    return infos;
}

bool ModelManager::is_cpu_baseline_ready() const {
    auto baseline = manifest_.get_cpu_baseline_models();
    for (const auto& desc : baseline) {
        if (check_model_status(desc.model_id) != ModelStatus::Ready) {
            return false;
        }
    }
    return true;
}

bool ModelManager::download_model(const std::string& model_id,
                                  ProgressCallback progress_cb,
                                  std::shared_ptr<CancellationToken> cancel_token) {
    auto desc = manifest_.find_model(model_id);
    if (!desc.has_value()) {
        return false;
    }

    if (check_model_status(model_id) == ModelStatus::Ready) {
        if (progress_cb) {
            DownloadProgress p;
            p.bytes_received = desc->expected_bytes;
            p.total_bytes = desc->expected_bytes;
            p.speed_bytes_per_sec = 0.0;
            p.state = DownloadState::Completed;
            progress_cb(p);
        }
        return true;
    }

    auto result = downloader_.download(*desc, models_dir_, progress_cb, cancel_token);
    return result.success;
}

std::string ModelManager::format_worker_progress(uint64_t request_id,
                                                const std::string& model_id,
                                                const DownloadProgress& progress) {
    avs::core::ProgressEnvelope env;
    env.request_id = request_id;
    env.fraction = (progress.total_bytes > 0)
        ? (static_cast<double>(progress.bytes_received) / static_cast<double>(progress.total_bytes))
        : 0.0;
    env.stage = to_string(progress.state);

    std::ostringstream ss;
    ss << "model=" << model_id << " bytes=" << progress.bytes_received << "/" << progress.total_bytes;
    if (!progress.error_message.empty()) {
        ss << " error=" << progress.error_message;
    }
    env.message = ss.str();
    return avs::core::NdjsonCodec::serialize(env);
}

bool ModelManager::write_verified_receipt(const std::filesystem::path& destination_file,
                                         const ModelDescriptor& descriptor) {
    std::filesystem::path receipt_path = destination_file.string() + ".verified.json";
    std::ofstream out(receipt_path, std::ios::trunc | std::ios::out);
    if (!out.is_open()) {
        return false;
    }

    out << "{\n";
    out << "  \"model_id\": \"" << descriptor.model_id << "\",\n";
    out << "  \"sha256\": \"" << descriptor.sha256 << "\",\n";
    out << "  \"expected_bytes\": " << descriptor.expected_bytes << ",\n";
    out << "  \"verified_at_utc\": \"2026-11-21T07:20:00Z\"\n";
    out << "}\n";
    return true;
}

bool ModelManager::verify_receipt(const std::filesystem::path& destination_file,
                                 const ModelDescriptor& descriptor) {
    std::filesystem::path receipt_path = destination_file.string() + ".verified.json";
    std::ifstream in(receipt_path, std::ios::in);
    if (!in.is_open()) {
        return false;
    }

    std::ostringstream ss;
    ss << in.rdbuf();
    std::string content = ss.str();

    std::string model_id_needle = "\"model_id\": \"" + descriptor.model_id + "\"";
    std::string sha256_needle = "\"sha256\": \"" + descriptor.sha256 + "\"";
    std::string bytes_needle = "\"expected_bytes\": " + std::to_string(descriptor.expected_bytes);

    return (content.find(model_id_needle) != std::string::npos &&
            content.find(sha256_needle) != std::string::npos &&
            content.find(bytes_needle) != std::string::npos);
}

} // namespace avs::models

