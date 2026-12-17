#pragma once

#include "avs/audio/audio_types.hpp"
#include <vector>

namespace avs::audio {

class AlignedMixer {
public:
    explicit AlignedMixer(MixerSettings settings, int64_t total_frames = 0, bool defer_output_clip = false);

    void update_settings(const MixerSettings& settings);
    [[nodiscard]] const MixerSettings& settings() const noexcept { return settings_; }
    [[nodiscard]] int64_t total_frames() const noexcept { return total_frames_; }
    [[nodiscard]] MixerMeters meters() const;

    int64_t mix_frames(int64_t start_frame, int64_t frame_count,
                       const std::vector<TrackAudioBuffer>& track_buffers,
                       float* output_interleaved);

    static void mix_samples_f64_hardclip(
        const std::vector<const float*>& active_track_ptrs,
        const std::vector<double>& gains_l,
        const std::vector<double>& gains_r,
        double master_gain,
        size_t frame_count,
        float* out_stereo,
        float& out_master_peak,
        uint64_t& out_clipped_count,
        bool defer_output_clip = false);

private:
    MixerSettings settings_;
    int64_t total_frames_{0};
    bool defer_output_clip_{false};
    mutable std::vector<float> track_peaks_;
    mutable float master_peak_{0.0f};
    mutable uint64_t clipped_samples_{0};

    void validate_settings(const MixerSettings& settings);
};

} // namespace avs::audio

