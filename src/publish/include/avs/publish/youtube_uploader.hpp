#pragma once

#include "avs/pal/secret_store.hpp"
#include <cstdint>
#include <filesystem>
#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace avs::publish {

struct VideoUploadMetadata {
    std::string title;
    std::string description;
    std::vector<std::string> tags;
    std::string privacy_status{"private"}; // Invariant: MUST default to "private"
};

struct UploadProgress {
    uint64_t bytes_uploaded{0};
    uint64_t total_bytes{0};
    double fraction{0.0};
    std::string stage;
};

struct UploadResult {
    bool success{false};
    std::string video_id;
    std::string video_url;
    std::string verified_sha256;
    std::string error_message;
};

using UploadProgressFn = std::function<void(const UploadProgress&)>;

// Mockable HTTP transport for unit testing
struct HttpResponse {
    int status_code{0};
    std::string headers;
    std::string body;
};

using HttpTransportFn = std::function<HttpResponse(
    const std::string& method,
    const std::string& url,
    const std::vector<std::pair<std::string, std::string>>& headers,
    const std::string& body)>;

class YouTubeUploader {
public:
    explicit YouTubeUploader(avs::pal::SecretStore& secret_store);

    [[nodiscard]] static std::string secret_key_for_session(const std::string& export_sha256);

    // Uploads export video, binding to verified SHA-256 and reconciling any interrupted transfer
    [[nodiscard]] UploadResult upload_video(
        const std::filesystem::path& export_mp4_path,
        const std::string& expected_sha256,
        const VideoUploadMetadata& metadata,
        UploadProgressFn progress_cb = nullptr,
        HttpTransportFn http_transport = nullptr);

    // Reconcile uncertain resumable transfer offset
    [[nodiscard]] static std::optional<uint64_t> reconcile_transfer_offset(
        const std::string& session_uri,
        uint64_t total_file_size,
        HttpTransportFn http_transport);

private:
    avs::pal::SecretStore& secret_store_;
};

} // namespace avs::publish

