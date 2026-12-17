#include "avs/pal/paths.hpp"

namespace avs::pal {

std::filesystem::path get_models_dir() {
    auto dir = get_app_data_dir() / "models";
    std::filesystem::create_directories(dir);
    return dir;
}

std::filesystem::path get_backups_dir() {
    auto dir = get_app_data_dir() / "backups";
    std::filesystem::create_directories(dir);
    return dir;
}

std::filesystem::path get_scratch_dir() {
    auto dir = get_app_data_dir() / "scratch";
    std::filesystem::create_directories(dir);
    return dir;
}

std::filesystem::path get_logs_dir() {
    auto dir = get_app_data_dir() / "logs";
    std::filesystem::create_directories(dir);
    return dir;
}

} // namespace avs::pal

