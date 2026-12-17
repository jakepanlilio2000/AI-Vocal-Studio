#include "avs/models/model_manifest.hpp"
#include <algorithm>
#include <cctype>
#include <fstream>
#include <sstream>
#include <stdexcept>

namespace avs::models {

namespace {

class JsonParser {
public:
    explicit JsonParser(std::string_view input) : input_(input), pos_(0) {}

    void parse_manifest(ModelManifest& manifest,
                        int32_t& schema_version,
                        std::string& manifest_id,
                        bool& sealed,
                        std::string& notes,
                        std::vector<ModelDescriptor>& models) {
        (void)manifest;
        skip_whitespace();
        expect('{');

        while (true) {
            skip_whitespace();
            if (peek() == '}') {
                get();
                break;
            }

            std::string key = parse_string();
            skip_whitespace();
            expect(':');
            skip_whitespace();

            if (key == "schema_version") {
                schema_version = static_cast<int32_t>(parse_integer());
            } else if (key == "manifest_id") {
                manifest_id = parse_string();
            } else if (key == "sealed") {
                sealed = parse_boolean();
            } else if (key == "notes") {
                notes = parse_string();
            } else if (key == "models") {
                models = parse_models_array();
            } else {
                skip_value();
            }

            skip_whitespace();
            if (peek() == ',') {
                get();
            } else if (peek() == '}') {
                get();
                break;
            } else {
                throw std::invalid_argument("Expected ',' or '}' in manifest JSON object");
            }
        }
    }

private:
    std::string_view input_;
    size_t pos_;

    void skip_whitespace() {
        while (pos_ < input_.size() && std::isspace(static_cast<unsigned char>(input_[pos_]))) {
            ++pos_;
        }
    }

    char peek() {
        skip_whitespace();
        if (pos_ >= input_.size()) {
            throw std::invalid_argument("Unexpected end of JSON input");
        }
        return input_[pos_];
    }

    char get() {
        char c = peek();
        ++pos_;
        return c;
    }

    void expect(char expected) {
        char c = get();
        if (c != expected) {
            std::string msg = "Expected '";
            msg += expected;
            msg += "' but found '";
            msg += c;
            msg += "'";
            throw std::invalid_argument(msg);
        }
    }

    std::string parse_string() {
        expect('"');
        std::string result;
        while (pos_ < input_.size()) {
            char c = input_[pos_++];
            if (c == '"') {
                return result;
            }
            if (c == '\\') {
                if (pos_ >= input_.size()) {
                    throw std::invalid_argument("Unterminated escape sequence in JSON string");
                }
                char esc = input_[pos_++];
                switch (esc) {
                    case '"': result += '"'; break;
                    case '\\': result += '\\'; break;
                    case '/': result += '/'; break;
                    case 'b': result += '\b'; break;
                    case 'f': result += '\f'; break;
                    case 'n': result += '\n'; break;
                    case 'r': result += '\r'; break;
                    case 't': result += '\t'; break;
                    case 'u': {
                        if (pos_ + 4 > input_.size()) {
                            throw std::invalid_argument("Truncated Unicode escape in JSON string");
                        }
                        pos_ += 4;
                        result += '?';
                        break;
                    }
                    default:
                        result += esc;
                        break;
                }
            } else {
                result += c;
            }
        }
        throw std::invalid_argument("Unterminated string in JSON");
    }

    int64_t parse_integer() {
        skip_whitespace();
        bool negative = false;
        if (pos_ < input_.size() && input_[pos_] == '-') {
            negative = true;
            ++pos_;
        }
        if (pos_ >= input_.size() || !std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
            throw std::invalid_argument("Expected integer in JSON");
        }
        int64_t val = 0;
        while (pos_ < input_.size() && std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
            val = val * 10 + (input_[pos_] - '0');
            ++pos_;
        }
        return negative ? -val : val;
    }

    bool parse_boolean() {
        skip_whitespace();
        if (pos_ + 4 <= input_.size() && input_.substr(pos_, 4) == "true") {
            pos_ += 4;
            return true;
        }
        if (pos_ + 5 <= input_.size() && input_.substr(pos_, 5) == "false") {
            pos_ += 5;
            return false;
        }
        throw std::invalid_argument("Expected boolean 'true' or 'false' in JSON");
    }

    void skip_value() {
        skip_whitespace();
        char c = peek();
        if (c == '{') {
            get();
            int depth = 1;
            while (depth > 0 && pos_ < input_.size()) {
                char ch = get();
                if (ch == '{') ++depth;
                else if (ch == '}') --depth;
                else if (ch == '"') { --pos_; parse_string(); }
            }
        } else if (c == '[') {
            get();
            int depth = 1;
            while (depth > 0 && pos_ < input_.size()) {
                char ch = get();
                if (ch == '[') ++depth;
                else if (ch == ']') --depth;
                else if (ch == '"') { --pos_; parse_string(); }
            }
        } else if (c == '"') {
            parse_string();
        } else {
            while (pos_ < input_.size() && input_[pos_] != ',' && input_[pos_] != '}' && input_[pos_] != ']') {
                ++pos_;
            }
        }
    }

    std::vector<ModelDescriptor> parse_models_array() {
        expect('[');
        std::vector<ModelDescriptor> models;

        while (true) {
            skip_whitespace();
            if (peek() == ']') {
                get();
                break;
            }

            models.push_back(parse_model_descriptor());

            skip_whitespace();
            if (peek() == ',') {
                get();
            } else if (peek() == ']') {
                get();
                break;
            } else {
                throw std::invalid_argument("Expected ',' or ']' in models array");
            }
        }

        return models;
    }

    ModelDescriptor parse_model_descriptor() {
        expect('{');
        ModelDescriptor desc;

        while (true) {
            skip_whitespace();
            if (peek() == '}') {
                get();
                break;
            }

            std::string key = parse_string();
            skip_whitespace();
            expect(':');
            skip_whitespace();

            if (key == "model_id") {
                desc.model_id = parse_string();
            } else if (key == "display_name") {
                desc.display_name = parse_string();
            } else if (key == "category") {
                desc.category = parse_string();
            } else if (key == "version") {
                desc.version = parse_string();
            } else if (key == "filename") {
                desc.filename = parse_string();
            } else if (key == "expected_bytes") {
                desc.expected_bytes = static_cast<uint64_t>(parse_integer());
            } else if (key == "sha256") {
                desc.sha256 = parse_string();
            } else if (key == "urls") {
                desc.urls = parse_string_array();
            } else if (key == "required_for_cpu_baseline") {
                desc.required_for_cpu_baseline = parse_boolean();
            } else {
                skip_value();
            }

            skip_whitespace();
            if (peek() == ',') {
                get();
            } else if (peek() == '}') {
                get();
                break;
            } else {
                throw std::invalid_argument("Expected ',' or '}' in model descriptor object");
            }
        }

        validate_descriptor(desc);
        return desc;
    }

    std::vector<std::string> parse_string_array() {
        expect('[');
        std::vector<std::string> strings;

        while (true) {
            skip_whitespace();
            if (peek() == ']') {
                get();
                break;
            }

            strings.push_back(parse_string());

            skip_whitespace();
            if (peek() == ',') {
                get();
            } else if (peek() == ']') {
                get();
                break;
            } else {
                throw std::invalid_argument("Expected ',' or ']' in string array");
            }
        }

        return strings;
    }

    void validate_descriptor(const ModelDescriptor& desc) {
        if (desc.model_id.empty()) {
            throw std::invalid_argument("ModelDescriptor model_id cannot be empty");
        }
        if (desc.filename.empty()) {
            throw std::invalid_argument("ModelDescriptor filename cannot be empty");
        }
        if (desc.filename.find('/') != std::string::npos ||
            desc.filename.find('\\') != std::string::npos ||
            desc.filename.find("..") != std::string::npos ||
            desc.filename.find(':') != std::string::npos) {
            throw std::invalid_argument("ModelDescriptor filename contains invalid path characters or traversal: " + desc.filename);
        }
        if (desc.expected_bytes == 0) {
            throw std::invalid_argument("ModelDescriptor expected_bytes must be > 0: " + desc.model_id);
        }
        if (desc.sha256.size() != 64) {
            throw std::invalid_argument("ModelDescriptor sha256 must be exactly 64 hex characters: " + desc.model_id);
        }
        for (char c : desc.sha256) {
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'))) {
                throw std::invalid_argument("ModelDescriptor sha256 contains non-hex character: " + desc.model_id);
            }
        }
        if (desc.urls.empty()) {
            throw std::invalid_argument("ModelDescriptor urls cannot be empty: " + desc.model_id);
        }
        for (const auto& url : desc.urls) {
            if (url.rfind("http://", 0) != 0 && url.rfind("https://", 0) != 0) {
                throw std::invalid_argument("ModelDescriptor url must start with http:// or https://: " + url);
            }
        }
    }
};

} // namespace

ModelManifest ModelManifest::load_from_json(std::string_view json_content) {
    ModelManifest manifest;
    JsonParser parser(json_content);
    parser.parse_manifest(manifest,
                          manifest.schema_version_,
                          manifest.manifest_id_,
                          manifest.sealed_,
                          manifest.notes_,
                          manifest.models_);

    if (manifest.schema_version_ != 1) {
        throw std::invalid_argument("Unsupported manifest schema version: " + std::to_string(manifest.schema_version_));
    }
    if (manifest.manifest_id_.empty()) {
        throw std::invalid_argument("Manifest manifest_id cannot be empty");
    }
    return manifest;
}

ModelManifest ModelManifest::load_from_file(const std::filesystem::path& manifest_path) {
    std::ifstream file(manifest_path, std::ios::in | std::ios::binary);
    if (!file.is_open()) {
        throw std::runtime_error("Failed to open manifest file: " + manifest_path.string());
    }

    std::ostringstream ss;
    ss << file.rdbuf();
    return load_from_json(ss.str());
}

ModelManifest ModelManifest::load_default(const std::filesystem::path& repo_root) {
    std::vector<std::filesystem::path> candidates;
    if (!repo_root.empty()) {
        candidates.push_back(repo_root / "models" / "manifest.v1.json");
    }
    candidates.push_back("models/manifest.v1.json");
    candidates.push_back("../models/manifest.v1.json");
    candidates.push_back("../../models/manifest.v1.json");

    for (const auto& candidate : candidates) {
        if (std::filesystem::exists(candidate)) {
            return load_from_file(candidate);
        }
    }

    throw std::runtime_error("Could not find default models/manifest.v1.json");
}

std::optional<ModelDescriptor> ModelManifest::find_model(const std::string& model_id) const {
    for (const auto& model : models_) {
        if (model.model_id == model_id) {
            return model;
        }
    }
    return std::nullopt;
}

std::vector<ModelDescriptor> ModelManifest::get_cpu_baseline_models() const {
    std::vector<ModelDescriptor> baseline;
    for (const auto& model : models_) {
        if (model.required_for_cpu_baseline) {
            baseline.push_back(model);
        }
    }
    return baseline;
}

} // namespace avs::models

