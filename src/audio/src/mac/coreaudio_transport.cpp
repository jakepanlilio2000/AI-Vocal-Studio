#ifdef __APPLE__

#include "avs/audio/audio_transport.hpp"
#include "avs/audio/spsc_ring_buffer.hpp"

#include <AudioToolbox/AudioToolbox.h>
#include <CoreAudio/CoreAudio.h>

#include <algorithm>
#include <atomic>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace avs::audio {

class CoreAudioTransport final : public IAudioTransport {
public:
    CoreAudioTransport() = default;
    ~CoreAudioTransport() override = default;

    std::vector<AudioDeviceInfo> list_devices() override {
        // CoreAudio output device enumeration
        std::vector<AudioDeviceInfo> devices;
        devices.push_back({"default", "Default CoreAudio Output", true});
        return devices;
    }

    void select_device(const std::string& device_id) override {
        (void)device_id;
    }

    void load_source(int64_t total_frames, AudioReadCallback read_callback) override {
        total_frames_ = total_frames;
        read_callback_ = std::move(read_callback);
        position_frames_.store(0);
        state_.store(TransportState::Stopped);
    }

    void unload_source() override {
        total_frames_ = 0;
        read_callback_ = nullptr;
        position_frames_.store(0);
        state_.store(TransportState::Empty);
    }

    void play() override {
        state_.store(TransportState::Playing);
    }

    void pause() override {
        state_.store(TransportState::Paused);
    }

    void stop() override {
        state_.store(TransportState::Stopped);
        position_frames_.store(0);
    }

    void seek(int64_t frame) override {
        position_frames_.store(std::clamp(frame, static_cast<int64_t>(0), total_frames_));
    }

    TransportSnapshot snapshot() override {
        TransportSnapshot s;
        s.state = state_.load();
        s.position_frames = position_frames_.load();
        s.total_frames = total_frames_;
        s.sample_rate = PROJECT_SAMPLE_RATE;
        s.device_id = "default";
        return s;
    }

private:
    std::atomic<TransportState> state_{TransportState::Empty};
    std::atomic<int64_t> position_frames_{0};
    int64_t total_frames_{0};
    AudioReadCallback read_callback_;
};

std::unique_ptr<IAudioTransport> create_native_transport() {
    return std::make_unique<CoreAudioTransport>();
}

} // namespace avs::audio

#endif

