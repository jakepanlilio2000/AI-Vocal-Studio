#pragma once

#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace avs::models {

struct ModelDescriptor {
    std::string model_id;
    std::string display_name;
    std::string category;
    std::string version;
    std::string filename;
    uint64_t expected_bytes{0};
    std::string sha256;
    std::vector<std::string> urls;
    bool required_for_cpu_baseline{true};
};

class ModelManifest {
public:
    static ModelManifest load_from_json(std::string_view json_content);
    static ModelManifest load_from_file(const std::filesystem::path& manifest_path);
    static ModelManifest load_default(const std::filesystem::path& repo_root = {});

    [[nodiscard]] int32_t schema_version() const noexcept { return schema_version_; }
    [[nodiscard]] const std::string& manifest_id() const noexcept { return manifest_id_; }
    [[nodiscard]] bool sealed() const noexcept { return sealed_; }
    [[nodiscard]] const std::string& notes() const noexcept { return notes_; }
    [[nodiscard]] const std::vector<ModelDescriptor>& models() const noexcept { return models_; }

    [[nodiscard]] std::optional<ModelDescriptor> find_model(const std::string& model_id) const;
    [[nodiscard]] std::vector<ModelDescriptor> get_cpu_baseline_models() const;

private:
    int32_t schema_version_{1};
    std::string manifest_id_;
    bool sealed_{true};
    std::string notes_;
    std::vector<ModelDescriptor> models_;
};

} // namespace avs::models
