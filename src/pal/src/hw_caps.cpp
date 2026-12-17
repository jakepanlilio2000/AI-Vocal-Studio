#include "avs/pal/hw_caps.hpp"

#if defined(_WIN32)
    #include <intrin.h>
#elif defined(__APPLE__)
    #include <sys/sysctl.h>
#endif

namespace avs::pal {

HardwareCapabilities detect_hardware_capabilities() {
    HardwareCapabilities caps;

#if defined(_WIN32)
    int cpu_info[4] = {0};
    __cpuid(cpu_info, 0);
    int num_ids = cpu_info[0];

    if (num_ids >= 7) {
        __cpuidex(cpu_info, 7, 0);
        caps.has_avx2 = (cpu_info[1] & (1 << 5)) != 0;
        caps.has_avx512 = (cpu_info[1] & (1 << 16)) != 0;
    }
#elif defined(__APPLE__)
    #if defined(__arm64__) || defined(__aarch64__)
        caps.has_neon = true;
        caps.has_metal = true;
        caps.has_coreml = true;
    #else
        int val = 0;
        size_t len = sizeof(val);
        if (sysctlbyname("hw.optional.avx2_0", &val, &len, nullptr, 0) == 0 && val != 0) {
            caps.has_avx2 = true;
        }
    #endif
#endif

    return caps;
}

bool qualify_gpu_workload(const std::string& provider_name) {
    auto caps = detect_hardware_capabilities();
    if (provider_name == "cuda") {
        return caps.has_cuda;
    } else if (provider_name == "directml") {
        return caps.has_directml;
    } else if (provider_name == "coreml") {
        return caps.has_coreml;
    } else if (provider_name == "metal") {
        return caps.has_metal;
    }
    return false;
}

} // namespace avs::pal

