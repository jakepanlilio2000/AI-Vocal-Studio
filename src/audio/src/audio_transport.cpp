#include "avs/audio/audio_transport.hpp"

namespace avs::audio {

const char* to_string(TransportState state) noexcept {
    switch (state) {
        case TransportState::Empty: return "empty";
        case TransportState::Stopped: return "stopped";
        case TransportState::Playing: return "playing";
        case TransportState::Paused: return "paused";
    }
    return "unknown";
}

#ifndef _WIN32
#ifndef __APPLE__
std::unique_ptr<IAudioTransport> create_native_transport() {
    return create_null_clock_transport();
}
#endif
#endif

} // namespace avs::audio

