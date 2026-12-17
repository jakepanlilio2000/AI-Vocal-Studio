#include "avs/audio/ab_rms_matcher.hpp"
#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace avs::audio {

SignalMeasurements AbRmsMatcher::measure_signal(const float* stereo_samples, int64_t frames) {
    if (stereo_samples == nullptr || frames < 1 || frames > MAX_TIMELINE_FRAMES) {
        throw std::invalid_argument("COMPARISON_ALIGNMENT: Use a bounded 44.1 kHz stereo timeline.");
    }

    size_t total_samples = static_cast<size_t>(frames) * PROJECT_CHANNELS;
    double sum_sq = 0.0;
    double peak = 0.0;
    uint64_t clipped = 0;

    for (size_t i = 0; i < total_samples; ++i) {
        double v = static_cast<double>(stereo_samples[i]);
        if (!std::isfinite(v)) {
            throw std::runtime_error("COMPARISON_NONFINITE: Finite samples are required.");
        }
        sum_sq += v * v;
        double abs_v = std::abs(v);
        if (abs_v > peak) peak = abs_v;
        if (abs_v >= 1.0) ++clipped;
    }

    double rms = std::sqrt(sum_sq / static_cast<double>(total_samples));
    return SignalMeasurements{frames, PROJECT_SAMPLE_RATE, rms, peak, clipped};
}

ComparisonLevels AbRmsMatcher::calculate_levels(const float* signal_a, const float* signal_b, int64_t frames) {
    SignalMeasurements ma = measure_signal(signal_a, frames);
    SignalMeasurements mb = measure_signal(signal_b, frames);

    double target_rms = std::min(ma.rms, mb.rms);

    double ga = 1.0;
    double gb = 1.0;
    if (ma.rms > 1e-9 && mb.rms > 1e-9) {
        ga = target_rms / ma.rms;
        gb = target_rms / mb.rms;
    }

    ga = std::clamp(ga, 0.0, 1.0);
    gb = std::clamp(gb, 0.0, 1.0);

    ComparisonLevels levels;
    levels.a = ma;
    levels.b = mb;
    levels.gain_a = ga;
    levels.gain_b = gb;
    levels.policy = "full-program-rms-attenuate-v1";
    levels.render_policy = "comparison-f32-rms-master-hardclip-v1";
    return levels;
}

void AbRmsMatcher::apply_gain(const float* in_samples, float* out_samples, size_t sample_count, double gain) {
    if (in_samples == nullptr || out_samples == nullptr) {
        return;
    }
    float f_gain = static_cast<float>(gain);
    for (size_t i = 0; i < sample_count; ++i) {
        out_samples[i] = in_samples[i] * f_gain;
    }
}

} // namespace avs::audio

