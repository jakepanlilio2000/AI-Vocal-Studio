#pragma once

#include "avs/worker/worker_protocol.hpp"
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace avs::media {

struct RgbaColor {
    uint8_t r{255};
    uint8_t g{255};
    uint8_t b{255};
    uint8_t a{255};
};

struct SubtitleStyle {
    std::string font_name{"Roboto"};
    std::filesystem::path font_path;
    uint32_t font_size{48};
    RgbaColor primary_color{255, 255, 255, 255};
    RgbaColor karaoke_highlight_color{255, 215, 0, 255}; // Gold
    RgbaColor outline_color{0, 0, 0, 255};
    uint32_t outline_width{3};
    uint32_t margin_v{60};
};

class SubtitleRenderer {
public:
    explicit SubtitleRenderer(SubtitleStyle style = {});

    [[nodiscard]] const SubtitleStyle& style() const noexcept { return style_; }
    void set_style(SubtitleStyle style) { style_ = std::move(style); }

    void load_cues(std::vector<avs::worker::CueSegment> cues);
    [[nodiscard]] const std::vector<avs::worker::CueSegment>& cues() const noexcept { return cues_; }

    [[nodiscard]] std::string compile_ass_script() const;

    // Renders subtitle overlay on top of frame at timestamp_us
    // out_rgba must have capacity width * height * 4 bytes
    void render_frame_rgba(int64_t timestamp_us, uint32_t width, uint32_t height, uint8_t* out_rgba) const;

private:
    SubtitleStyle style_;
    std::vector<avs::worker::CueSegment> cues_;
};

} // namespace avs::media

