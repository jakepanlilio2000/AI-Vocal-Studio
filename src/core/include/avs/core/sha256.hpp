#pragma once

#include <cstdint>
#include <filesystem>
#include <span>
#include <string>
#include <string_view>

namespace avs::core {

[[nodiscard]] std::string compute_sha256(std::span<const uint8_t> data);
[[nodiscard]] std::string compute_sha256(std::string_view data);
[[nodiscard]] std::string compute_sha256_file(const std::filesystem::path& file_path);

} // namespace avs::core

