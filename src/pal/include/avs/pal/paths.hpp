#pragma once

#include <filesystem>

namespace avs::pal {

[[nodiscard]] std::filesystem::path get_app_data_dir();
[[nodiscard]] std::filesystem::path get_models_dir();
[[nodiscard]] std::filesystem::path get_backups_dir();
[[nodiscard]] std::filesystem::path get_scratch_dir();
[[nodiscard]] std::filesystem::path get_logs_dir();

} // namespace avs::pal

