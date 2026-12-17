#pragma once

#include <string>

namespace avs::pal {

struct HardwareCapabilities {
    bool has_avx2{false};
    bool has_avx512{false};
    bool has_neon{false};
    bool has_cuda{false};
    bool has_directml{false};
    bool has_coreml{false};
    bool has_metal{false};
};

[[nodiscard]] HardwareCapabilities detect_hardware_capabilities();

// Mandate: CPU execution is unconditionally qualified as the 100% independent studio baseline
[[nodiscard]] constexpr bool qualify_cpu_baseline() noexcept {
    return true;
}

// Decoupled qualification: tests synthetic workload before permitting GPU acceleration
[[nodiscard]] bool qualify_gpu_workload(const std::string& provider_name);

} // namespace avs::pal

