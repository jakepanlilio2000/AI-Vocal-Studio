#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace avs::audio {

constexpr size_t MAX_MIXER_TRACKS = 17;
constexpr int64_t MAX_TIMELINE_FRAMES = 79380000; // ~30 minutes at 44.1 kHz
constexpr uint32_t PROJECT_SAMPLE_RATE = 44100;
constexpr uint32_t PROJECT_CHANNELS = 2;

struct TrackConfig {
    std::string id;
    std::string name;
    bool enabled{true};
    bool muted{false};
    bool solo{false};
    bool is_original{false};
    double gain{1.0}; // 0.0 to 4.0
    double pan{0.0};  // -1.0 (left) to +1.0 (right)
};

struct MixerSettings {
    std::string policy{"mix-f64-hardclip-v1"};
    std::vector<TrackConfig> tracks;
    double master_gain{1.0}; // 0.0 to 4.0
    bool master_muted{false};
    std::string audition{"mix"}; // "mix" or track_id
    bool source_only{false};
};

struct MixerMeters {
    std::vector<float> track_peaks;
    float master_peak{0.0f};
    uint64_t clipped_samples{0};
};

struct TrackAudioBuffer {
    std::string track_id;
    const float* data{nullptr}; // interleaved stereo float samples
    int64_t frame_count{0};
};

} // namespace avs::audio

