#include "avs/worker/worker_protocol.hpp"
#include <sstream>
#include <stdexcept>

namespace avs::worker {

namespace {

std::string extract_json_string(std::string_view json, std::string_view key) {
    std::string needle = "\"" + std::string(key) + "\"";
    size_t pos = json.find(needle);
    if (pos == std::string::npos) return {};
    size_t colon = json.find(':', pos + needle.size());
    if (colon == std::string::npos) return {};
    size_t start = json.find('"', colon + 1);
    if (start == std::string::npos) return {};

    std::string result;
    size_t i = start + 1;
    while (i < json.size()) {
        char c = json[i++];
        if (c == '"') {
            return result;
        }
        if (c == '\\' && i < json.size()) {
            char esc = json[i++];
            switch (esc) {
                case '"': result += '"'; break;
                case '\\': result += '\\'; break;
                case '/': result += '/'; break;
                case 'n': result += '\n'; break;
                case 'r': result += '\r'; break;
                case 't': result += '\t'; break;
                default: result += esc; break;
            }
        } else {
            result += c;
        }
    }
    return result;
}

int64_t extract_json_int(std::string_view json, std::string_view key, int64_t default_val = 0) {
    std::string needle = "\"" + std::string(key) + "\"";
    size_t pos = json.find(needle);
    if (pos == std::string::npos) return default_val;
    size_t colon = json.find(':', pos + needle.size());
    if (colon == std::string::npos) return default_val;
    size_t val_start = json.find_first_of("0123456789-", colon + 1);
    if (val_start == std::string::npos) return default_val;
    size_t val_end = json.find_first_not_of("0123456789-", val_start);
    std::string num_str = std::string(json.substr(val_start, (val_end == std::string::npos) ? std::string::npos : (val_end - val_start)));
    try {
        return std::stoll(num_str);
    } catch (...) {
        return default_val;
    }
}

} // namespace

SeparateRequest WorkerProtocolCodec::parse_separate_request(std::string_view params_json) {
    SeparateRequest req;
    req.model_id = extract_json_string(params_json, "model_id");
    req.model_path = extract_json_string(params_json, "model_path");
    req.input_audio_path = extract_json_string(params_json, "input_audio_path");
    req.output_dir = extract_json_string(params_json, "output_dir");
    req.stem_count = static_cast<int32_t>(extract_json_int(params_json, "stem_count", 2));
    req.provider = extract_json_string(params_json, "provider");
    if (req.provider.empty()) req.provider = "cpu";
    return req;
}

std::string WorkerProtocolCodec::serialize_separate_response(const SeparateResponse& resp) {
    std::ostringstream ss;
    ss << "{\"stems\":{";
    bool first = true;
    for (const auto& [name, path] : resp.stems) {
        if (!first) ss << ",";
        first = false;
        // Escape backslashes for JSON
        std::string escaped_path;
        for (char c : path) {
            if (c == '\\') escaped_path += "\\\\";
            else escaped_path += c;
        }
        ss << "\"" << name << "\":\"" << escaped_path << "\"";
    }
    ss << "},\"elapsed_ms\":" << resp.elapsed_ms << "}";
    return ss.str();
}

TranscribeRequest WorkerProtocolCodec::parse_transcribe_request(std::string_view params_json) {
    TranscribeRequest req;
    req.model_id = extract_json_string(params_json, "model_id");
    req.model_path = extract_json_string(params_json, "model_path");
    req.input_audio_path = extract_json_string(params_json, "input_audio_path");
    req.output_transcript_path = extract_json_string(params_json, "output_transcript_path");
    req.language = extract_json_string(params_json, "language");
    if (req.language.empty()) req.language = "en";
    req.provider = extract_json_string(params_json, "provider");
    if (req.provider.empty()) req.provider = "cpu";
    return req;
}

std::string WorkerProtocolCodec::serialize_transcribe_response(const TranscribeResponse& resp) {
    std::ostringstream ss;
    std::string escaped_path;
    for (char c : resp.output_transcript_path) {
        if (c == '\\') escaped_path += "\\\\";
        else escaped_path += c;
    }
    ss << "{\"output_transcript_path\":\"" << escaped_path << "\","
       << "\"cue_count\":" << resp.cue_count << ","
       << "\"word_count\":" << resp.word_count << ","
       << "\"elapsed_ms\":" << resp.elapsed_ms << "}";
    return ss.str();
}

QualifyRequest WorkerProtocolCodec::parse_qualify_request(std::string_view params_json) {
    QualifyRequest req;
    req.category = extract_json_string(params_json, "category");
    return req;
}

std::string WorkerProtocolCodec::serialize_qualify_response(const QualifyResponse& resp) {
    std::ostringstream ss;
    ss << "{\"available_providers\":[";
    for (size_t i = 0; i < resp.available_providers.size(); ++i) {
        if (i > 0) ss << ",";
        ss << "\"" << resp.available_providers[i] << "\"";
    }
    ss << "],\"selected_provider\":\"" << resp.selected_provider << "\","
       << "\"cpu_baseline_available\":" << (resp.cpu_baseline_available ? "true" : "false") << "}";
    return ss.str();
}

} // namespace avs::worker

