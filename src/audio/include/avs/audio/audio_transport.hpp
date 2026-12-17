#pragma once

#include "avs/audio/audio_types.hpp"
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace avs::audio {

enum class TransportState {
    Empty,
    Stopped,
    Playing,
    Paused
};

[[nodiscard]] const char* to_string(TransportState state) noexcept;

struct AudioDeviceInfo {
    std::string id;
    std::string name;
    bool is_default{false};
};

struct TransportSnapshot {
    TransportState state{TransportState::Empty};
    int64_t position_frames{0};
    int64_t total_frames{0};
    uint32_t sample_rate{PROJECT_SAMPLE_RATE};
    std::string device_id;
    std::string diagnosis;
    uint64_t underruns{0};
};

using AudioReadCallback = std::function<int64_t(int64_t start_frame, float* output_interleaved, int64_t frame_count)>;

class IAudioTransport {
public:
    virtual ~IAudioTransport() = default;

    virtual std::vector<AudioDeviceInfo> list_devices() = 0;
    virtual void select_device(const std::string& device_id) = 0;

    virtual void load_source(int64_t total_frames, AudioReadCallback read_callback) = 0;
    virtual void unload_source() = 0;

    virtual void play() = 0;
    virtual void pause() = 0;
    virtual void stop() = 0;
    virtual void seek(int64_t frame) = 0;

    [[nodiscard]] virtual TransportSnapshot snapshot() = 0;
};

std::unique_ptr<IAudioTransport> create_null_clock_transport();
std::unique_ptr<IAudioTransport> create_native_transport();

} // namespace avs::audio

