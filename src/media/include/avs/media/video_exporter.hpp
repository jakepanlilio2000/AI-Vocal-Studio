#pragma once

#include "avs/media/subtitle_engine.hpp"
#include <cstdint>
#include <filesystem>
#include <functional>
#include <string>

namespace avs::media {

struct VideoExportSettings {
    uint32_t width{1920};
    uint32_t height{1080};
    uint32_t fps{30};
    uint32_t audio_bitrate_kbps{320};
    uint32_t video_bitrate_kbps{8000};
    int64_t duration_us{0};
};

struct VideoExportResult {
    bool success{false};
    std::filesystem::path output_path;
    std::string sha256;
    uint64_t byte_size{0};
    std::string error_message;
};

using ExportProgressFn = std::function<void(double fraction, const std::string& stage)>;

class VideoExporter {
public:
    explicit VideoExporter(std::filesystem::path scratch_dir = {});

    [[nodiscard]] const std::filesystem::path& scratch_dir() const noexcept { return scratch_dir_; }

    [[nodiscard]] VideoExportResult export_video(
        const std::filesystem::path& input_audio_path,
        const SubtitleRenderer& subtitle_renderer,
        const std::filesystem::path& destination_path,
        const VideoExportSettings& settings,
        ExportProgressFn progress = nullptr);

private:
    std::filesystem::path scratch_dir_;
};

} // namespace avs::media

