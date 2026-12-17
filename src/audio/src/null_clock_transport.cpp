#include "avs/audio/audio_transport.hpp"
#include <algorithm>
#include <atomic>
#include <mutex>

namespace avs::audio {

class NullClockTransport final : public IAudioTransport {
public:
    NullClockTransport() = default;
    ~NullClockTransport() override = default;

    std::vector<AudioDeviceInfo> list_devices() override {
        return {
            {"null-device-1", "Offline Null Device (Deterministic)", true}
        };
    }

    void select_device(const std::string& device_id) override {
        std::lock_guard<std::mutex> lock(mutex_);
        device_id_ = device_id;
    }

    void load_source(int64_t total_frames, AudioReadCallback read_callback) override {
        std::lock_guard<std::mutex> lock(mutex_);
        total_frames_ = total_frames;
        read_callback_ = std::move(read_callback);
        position_frames_ = 0;
        state_ = TransportState::Stopped;
        diagnosis_.clear();
    }

    void unload_source() override {
        std::lock_guard<std::mutex> lock(mutex_);
        total_frames_ = 0;
        read_callback_ = nullptr;
        position_frames_ = 0;
        state_ = TransportState::Empty;
        diagnosis_.clear();
    }

    void play() override {
        std::lock_guard<std::mutex> lock(mutex_);
        if (state_ == TransportState::Empty || !read_callback_) {
            return;
        }
        if (position_frames_ >= total_frames_) {
            position_frames_ = 0;
        }
        state_ = TransportState::Playing;
    }

    void pause() override {
        std::lock_guard<std::mutex> lock(mutex_);
        if (state_ == TransportState::Playing) {
            state_ = TransportState::Paused;
        }
    }

    void stop() override {
        std::lock_guard<std::mutex> lock(mutex_);
        if (state_ != TransportState::Empty) {
            state_ = TransportState::Stopped;
            position_frames_ = 0;
        }
    }

    void seek(int64_t frame) override {
        std::lock_guard<std::mutex> lock(mutex_);
        position_frames_ = std::clamp(frame, static_cast<int64_t>(0), total_frames_);
    }

    TransportSnapshot snapshot() override {
        std::lock_guard<std::mutex> lock(mutex_);
        TransportSnapshot s;
        s.state = state_;
        s.position_frames = position_frames_;
        s.total_frames = total_frames_;
        s.sample_rate = PROJECT_SAMPLE_RATE;
        s.device_id = device_id_;
        s.diagnosis = diagnosis_;
        s.underruns = 0;
        return s;
    }

    // Advances the deterministic transport clock by reading frames
    int64_t advance_clock(int64_t frames, float* output_interleaved) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (state_ != TransportState::Playing || !read_callback_) {
            return 0;
        }
        int64_t frames_to_read = std::min(frames, total_frames_ - position_frames_);
        if (frames_to_read <= 0) {
            state_ = TransportState::Stopped;
            position_frames_ = total_frames_;
            return 0;
        }
        int64_t samples_read = read_callback_(position_frames_, output_interleaved, frames_to_read);
        position_frames_ += (samples_read / PROJECT_CHANNELS);
        if (position_frames_ >= total_frames_) {
            state_ = TransportState::Stopped;
        }
        return samples_read;
    }

private:
    std::mutex mutex_;
    TransportState state_{TransportState::Empty};
    int64_t position_frames_{0};
    int64_t total_frames_{0};
    AudioReadCallback read_callback_;
    std::string device_id_{"null-device-1"};
    std::string diagnosis_;
};

std::unique_ptr<IAudioTransport> create_null_clock_transport() {
    return std::make_unique<NullClockTransport>();
}

} // namespace avs::audio

