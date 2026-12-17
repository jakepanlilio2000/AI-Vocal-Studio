#pragma once

#include "avs/worker/worker_protocol.hpp"
#include <string>
#include <vector>

namespace avs::worker {

class HardwareQualification {
public:
    [[nodiscard]] static QualifyResponse qualify_separation();
    [[nodiscard]] static QualifyResponse qualify_asr();
    [[nodiscard]] static QualifyResponse qualify_video_encoding();

    [[nodiscard]] static bool is_cpu_baseline_ready() noexcept { return true; }
};

} // namespace avs::worker

