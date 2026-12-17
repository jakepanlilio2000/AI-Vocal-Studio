#include "avs/audio/mix_f64_hardclip.hpp"
#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <unordered_set>

namespace avs::audio {

AlignedMixer::AlignedMixer(MixerSettings settings, int64_t total_frames, bool defer_output_clip)
    : settings_(std::move(settings))
    , total_frames_(total_frames)
    , defer_output_clip_(defer_output_clip) {
    if (total_frames_ < 0 || total_frames_ > MAX_TIMELINE_FRAMES) {
        throw std::invalid_argument("MIX_ALIGNMENT: Timeline frames exceed bounds [0, 79380000]");
    }
    validate_settings(settings_);
    track_peaks_.resize(settings_.tracks.size(), 0.0f);
}

void AlignedMixer::validate_settings(const MixerSettings& settings) {
    if (settings.policy != "mix-f64-hardclip-v1") {
        throw std::invalid_argument("MIX_SETTINGS: Unsupported DSP policy: " + settings.policy);
    }
    if (settings.tracks.empty() || settings.tracks.size() > MAX_MIXER_TRACKS) {
        throw std::invalid_argument("MIX_TRACKS: Mix must have 1-17 uniquely identified tracks");
    }

    std::unordered_set<std::string> ids;
    size_t original_count = 0;
    bool audition_found = (settings.audition == "mix");

    for (const auto& track : settings.tracks) {
        if (track.id.empty()) {
            throw std::invalid_argument("MIX_SETTINGS: Track ID cannot be empty");
        }
        if (!ids.insert(track.id).second) {
            throw std::invalid_argument("MIX_TRACKS: Duplicate track ID: " + track.id);
        }
        if (track.is_original) {
            ++original_count;
        }
        if (!std::isfinite(track.gain) || track.gain < 0.0 || track.gain > 4.0) {
            throw std::invalid_argument("MIX_SETTINGS: Track gain must be finite in range [0, 4]");
        }
        if (!std::isfinite(track.pan) || track.pan < -1.0 || track.pan > 1.0) {
            throw std::invalid_argument("MIX_SETTINGS: Track pan must be finite in range [-1, 1]");
        }
        if (track.id == settings.audition) {
            audition_found = true;
        }
    }

    if (original_count > 1) {
        throw std::invalid_argument("MIX_TRACKS: At most one original reference track is permitted");
    }
    if (!audition_found) {
        throw std::invalid_argument("MIX_SETTINGS: Audition target track not found: " + settings.audition);
    }
    if (!std::isfinite(settings.master_gain) || settings.master_gain < 0.0 || settings.master_gain > 4.0) {
        throw std::invalid_argument("MIX_SETTINGS: Master gain must be finite in range [0, 4]");
    }
    if (settings.source_only && (settings.tracks.size() != 1 || !settings.tracks[0].is_original)) {
        throw std::invalid_argument("MIX_SETTINGS: Source-only mode requires exactly one original track");
    }
}

void AlignedMixer::update_settings(const MixerSettings& settings) {
    validate_settings(settings);
    settings_ = settings;
    if (track_peaks_.size() != settings_.tracks.size()) {
        track_peaks_.assign(settings_.tracks.size(), 0.0f);
    }
}

MixerMeters AlignedMixer::meters() const {
    MixerMeters m;
    m.track_peaks = track_peaks_;
    m.master_peak = master_peak_;
    m.clipped_samples = clipped_samples_;
    return m;
}

int64_t AlignedMixer::mix_frames(int64_t start_frame, int64_t frame_count,
                                 const std::vector<TrackAudioBuffer>& track_buffers,
                                 float* output_interleaved) {
    if (start_frame < 0 || start_frame > total_frames_ || frame_count <= 0) {
        return 0;
    }

    int64_t available_frames = total_frames_ - start_frame;
    int64_t frames_to_mix = std::min(frame_count, available_frames);
    if (frames_to_mix <= 0) {
        return 0;
    }

    bool any_solo = false;
    for (const auto& track : settings_.tracks) {
        if ((!track.is_original || settings_.source_only) && track.enabled && track.solo) {
            any_solo = true;
            break;
        }
    }

    std::vector<const float*> active_ptrs;
    std::vector<double> gains_l;
    std::vector<double> gains_r;

    for (size_t t = 0; t < settings_.tracks.size(); ++t) {
        const auto& track = settings_.tracks[t];
        bool audible = false;

        if (settings_.audition == "mix") {
            audible = (!track.is_original || settings_.source_only) &&
                      track.enabled &&
                      !track.muted &&
                      (!any_solo || track.solo);
        } else {
            audible = (track.id == settings_.audition);
        }

        double gain = (audible && !settings_.master_muted)
            ? (settings_.audition == "mix" ? track.gain : 1.0)
            : 0.0;

        float track_peak = 0.0f;
        if (gain > 0.0 && t < track_buffers.size() && track_buffers[t].data != nullptr) {
            const auto& buf = track_buffers[t];
            if (start_frame < buf.frame_count) {
                const float* ptr = buf.data + (start_frame * 2);
                active_ptrs.push_back(ptr);

                double pan = track.pan;
                double pan_l = (pan <= 0.0) ? 1.0 : (1.0 - pan);
                double pan_r = (pan >= 0.0) ? 1.0 : (1.0 + pan);

                gains_l.push_back(gain * pan_l);
                gains_r.push_back(gain * pan_r);

                // Compute individual track peak for this slice
                int64_t available_track_frames = std::min(frames_to_mix, buf.frame_count - start_frame);
                for (int64_t i = 0; i < available_track_frames * 2; ++i) {
                    float val = std::abs(ptr[i] * static_cast<float>(gain));
                    if (val > track_peak) track_peak = val;
                }
            }
        }
        if (t < track_peaks_.size()) {
            track_peaks_[t] = track_peak;
        }
    }

    float m_peak = 0.0f;
    uint64_t clipped = 0;

    mix_samples_f64_hardclip(active_ptrs,
                             gains_l,
                             gains_r,
                             settings_.master_muted ? 0.0 : settings_.master_gain,
                             static_cast<size_t>(frames_to_mix),
                             output_interleaved,
                             m_peak,
                             clipped,
                             defer_output_clip_);

    master_peak_ = m_peak;
    clipped_samples_ += clipped;

    return frames_to_mix * 2;
}

void AlignedMixer::mix_samples_f64_hardclip(
    const std::vector<const float*>& active_track_ptrs,
    const std::vector<double>& gains_l,
    const std::vector<double>& gains_r,
    double master_gain,
    size_t frame_count,
    float* out_stereo,
    float& out_master_peak,
    uint64_t& out_clipped_count,
    bool defer_output_clip) {

    float peak = 0.0f;
    uint64_t clipped = 0;

    for (size_t f = 0; f < frame_count; ++f) {
        size_t sample_idx = f * 2;
        double sum_l = 0.0;
        double sum_r = 0.0;

        for (size_t t = 0; t < active_track_ptrs.size(); ++t) {
            const float* track_data = active_track_ptrs[t];
            double sl = static_cast<double>(track_data[sample_idx]);
            double sr = static_cast<double>(track_data[sample_idx + 1]);
            sum_l += sl * gains_l[t];
            sum_r += sr * gains_r[t];
        }

        double val_l = sum_l * master_gain;
        double val_r = sum_r * master_gain;

        if (!std::isfinite(val_l) || !std::isfinite(val_r)) {
            throw std::runtime_error("MIX_NONFINITE: Mix produced a non-finite sample; output was refused.");
        }

        double abs_l = std::abs(val_l);
        double abs_r = std::abs(val_r);

        if (abs_l > 1.0) ++clipped;
        if (abs_r > 1.0) ++clipped;

        float max_sample = static_cast<float>(std::max(abs_l, abs_r));
        if (max_sample > peak) peak = max_sample;

        if (defer_output_clip) {
            out_stereo[sample_idx] = static_cast<float>(val_l);
            out_stereo[sample_idx + 1] = static_cast<float>(val_r);
        } else {
            out_stereo[sample_idx] = static_cast<float>(std::clamp(val_l, -1.0, 1.0));
            out_stereo[sample_idx + 1] = static_cast<float>(std::clamp(val_r, -1.0, 1.0));
        }
    }

    out_master_peak = peak;
    out_clipped_count = clipped;
}

} // namespace avs::audio

