#include "avs/worker/qualification.hpp"

namespace avs::worker {

QualifyResponse HardwareQualification::qualify_separation() {
    QualifyResponse resp;
    resp.cpu_baseline_available = true;
    resp.available_providers = {"cpu"};

#ifdef _WIN32
    // On Windows, CPU is standard baseline; DirectML is optional
    resp.available_providers.push_back("directml");
#elif defined(__APPLE__)
    resp.available_providers.push_back("coreml");
#endif

    resp.selected_provider = "cpu"; // CPU baseline guaranteed
    return resp;
}

QualifyResponse HardwareQualification::qualify_asr() {
    QualifyResponse resp;
    resp.cpu_baseline_available = true;
    resp.available_providers = {"cpu"};

#ifdef _WIN32
    resp.available_providers.push_back("cuda");
#elif defined(__APPLE__)
    resp.available_providers.push_back("metal");
#endif

    resp.selected_provider = "cpu";
    return resp;
}

QualifyResponse HardwareQualification::qualify_video_encoding() {
    QualifyResponse resp;
    resp.cpu_baseline_available = true;
    resp.available_providers = {"libx264"};

#ifdef _WIN32
    resp.available_providers.push_back("nvenc");
    resp.available_providers.push_back("amf");
#elif defined(__APPLE__)
    resp.available_providers.push_back("videotoolbox");
#endif

    resp.selected_provider = "libx264";
    return resp;
}

} // namespace avs::worker

