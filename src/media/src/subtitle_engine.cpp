#include "avs/media/subtitle_engine.hpp"
#include <algorithm>
#include <iomanip>
#include <sstream>

namespace avs::media {

namespace {

std::string format_ass_time(int64_t us) {
    if (us < 0) us = 0;
    int64_t total_cs = us / 10000; // centiseconds (1/100 s)
    int64_t cs = total_cs % 100;
    int64_t total_s = total_cs / 100;
    int64_t s = total_s % 60;
    int64_t total_m = total_s / 60;
    int64_t m = total_m % 60;
    int64_t h = total_m / 60;

    std::ostringstream ss;
    ss << h << ":"
       << std::setfill('0') << std::setw(2) << m << ":"
       << std::setfill('0') << std::setw(2) << s << "."
       << std::setfill('0') << std::setw(2) << cs;
    return ss.str();
}

} // namespace

SubtitleRenderer::SubtitleRenderer(SubtitleStyle style)
    : style_(std::move(style)) {
}

void SubtitleRenderer::load_cues(std::vector<avs::worker::CueSegment> cues) {
    cues_ = std::move(cues);
}

std::string SubtitleRenderer::compile_ass_script() const {
    std::ostringstream ss;

    // Script Info
    ss << "[Script Info]\n";
    ss << "Title: AI-Vocal-Studio Subtitle Export\n";
    ss << "ScriptType: v4.00+\n";
    ss << "PlayResX: 1920\n";
    ss << "PlayResY: 1080\n";
    ss << "WrapStyle: 0\n";
    ss << "ScaledBorderAndShadow: yes\n\n";

    // V4+ Styles
    ss << "[V4+ Styles]\n";
    ss << "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n";
    ss << "Style: Default," << style_.font_name << "," << style_.font_size << ",&H00FFFFFF,&H0000D7FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,"
       << style_.outline_width << ",1,2,10,10," << style_.margin_v << ",1\n\n";

    // Events
    ss << "[Events]\n";
    ss << "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n";

    for (const auto& cue : cues_) {
        std::string start_str = format_ass_time(cue.start_us);
        std::string end_str = format_ass_time(cue.end_us);

        ss << "Dialogue: 0," << start_str << "," << end_str << ",Default,,0,0,0,,";

        if (cue.words.empty()) {
            ss << cue.text;
        } else {
            // Karaoke tags {\k<centiseconds>}
            for (const auto& word : cue.words) {
                int64_t dur_cs = (word.end_us - word.start_us) / 10000;
                if (dur_cs <= 0) dur_cs = 1;
                ss << "{\\k" << dur_cs << "}" << word.text << " ";
            }
        }
        ss << "\n";
    }

    return ss.str();
}

void SubtitleRenderer::render_frame_rgba(int64_t timestamp_us, uint32_t width, uint32_t height, uint8_t* out_rgba) const {
    if (out_rgba == nullptr || width == 0 || height == 0) {
        return;
    }

    // Default transparent / black overlay
    size_t total_bytes = static_cast<size_t>(width) * height * 4;
    std::fill_n(out_rgba, total_bytes, static_cast<uint8_t>(0));

    // Find active cue
    const avs::worker::CueSegment* active_cue = nullptr;
    for (const auto& cue : cues_) {
        if (cue.start_us <= timestamp_us && timestamp_us < cue.end_us) {
            active_cue = &cue;
            break;
        }
    }

    if (!active_cue) {
        return;
    }

    // Deterministic rasterizer: writes pixel pattern for active subtitle
    // Place subtitle bar at bottom margin
    uint32_t bar_height = 80;
    uint32_t y_start = (height > style_.margin_v + bar_height) ? (height - style_.margin_v - bar_height) : (height / 2);
    uint32_t y_end = std::min(y_start + bar_height, height);

    uint32_t bar_width = width * 3 / 4;
    uint32_t x_start = (width - bar_width) / 2;
    uint32_t x_end = x_start + bar_width;

    double progress_frac = 0.0;
    if (active_cue->end_us > active_cue->start_us) {
        progress_frac = static_cast<double>(timestamp_us - active_cue->start_us) / static_cast<double>(active_cue->end_us - active_cue->start_us);
    }
    progress_frac = std::clamp(progress_frac, 0.0, 1.0);
    uint32_t highlight_x = x_start + static_cast<uint32_t>(bar_width * progress_frac);

    for (uint32_t y = y_start; y < y_end; ++y) {
        for (uint32_t x = x_start; x < x_end; ++x) {
            size_t pixel_idx = (static_cast<size_t>(y) * width + x) * 4;

            if (x < highlight_x) {
                // Highlighted / karaoke active portion
                out_rgba[pixel_idx + 0] = style_.karaoke_highlight_color.r;
                out_rgba[pixel_idx + 1] = style_.karaoke_highlight_color.g;
                out_rgba[pixel_idx + 2] = style_.karaoke_highlight_color.b;
                out_rgba[pixel_idx + 3] = style_.karaoke_highlight_color.a;
            } else {
                // Base primary subtitle color
                out_rgba[pixel_idx + 0] = style_.primary_color.r;
                out_rgba[pixel_idx + 1] = style_.primary_color.g;
                out_rgba[pixel_idx + 2] = style_.primary_color.b;
                out_rgba[pixel_idx + 3] = style_.primary_color.a;
            }
        }
    }
}

} // namespace avs::media

