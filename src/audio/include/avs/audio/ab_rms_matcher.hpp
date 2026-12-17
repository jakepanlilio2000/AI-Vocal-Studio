#pragma once

#include "avs/audio/audio_types.hpp"
#include <string>

namespace avs::audio {

struct SignalMeasurements {
    int64_t frames{0};
    uint32_t sample_rate{PROJECT_SAMPLE_RATE};
    double rms{0.0};
    double peak{0.0};
    uint64_t clipped_samples{0};
};

struct ComparisonLevels {
    SignalMeasurements a;
    SignalMeasurements b;
    double gain_a{1.0};
    double gain_b{1.0};
    std::string policy{"full-program-rms-attenuate-v1"};
    std::string render_policy{"comparison-f32-rms-master-hardclip-v1"};
};

class AbRmsMatcher {
public:
    [[nodiscard]] static SignalMeasurements measure_signal(const float* stereo_samples, int64_t frames);

    [[nodiscard]] static ComparisonLevels calculate_levels(const float* signal_a, const float* signal_b, int64_t frames);

    static void apply_gain(const float* in_samples, float* out_samples, size_t sample_count, double gain);
};

} // namespace avs::audio

