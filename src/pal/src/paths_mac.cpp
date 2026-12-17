#if defined(__APPLE__)

#include "avs/pal/paths.hpp"
#include <cstdlib>
#include <stdexcept>

namespace avs::pal {

std::filesystem::path get_app_data_dir() {
    const char* home = std::getenv("HOME");
    if (home == nullptr) {
        throw std::runtime_error("HOME environment variable not set on macOS");
    }
    std::filesystem::path app_data = std::filesystem::path(home) / "Library" / "Application Support" / "AI-Vocal-Studio";
    std::filesystem::create_directories(app_data);
    return app_data;
}

} // namespace avs::pal

#endif

