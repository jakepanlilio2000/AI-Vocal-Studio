#pragma once

#include "avs/core/ndjson_v2.hpp"
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace avs::worker {

using ProgressFn = std::function<void(double fraction, const std::string& stage, const std::string& message)>;

struct SeparateRequest {
    std::string model_id;
    std::string model_path;
    std::string input_audio_path;
    std::string output_dir;
    int32_t stem_count{2};
    std::string provider{"cpu"};
};

struct SeparateResponse {
    std::map<std::string, std::string> stems; // stem_name -> file_path
    int64_t elapsed_ms{0};
};

struct TranscribeRequest {
    std::string model_id;
    std::string model_path;
    std::string input_audio_path;
    std::string output_transcript_path;
    std::string language{"en"};
    std::string provider{"cpu"};
};

struct WordTiming {
    std::string word_id;
    std::string text;
    int64_t start_us{0};
    int64_t end_us{0};
};

struct CueSegment {
    std::string cue_id;
    std::string text;
    int64_t start_us{0};
    int64_t end_us{0};
    std::vector<WordTiming> words;
};

struct TranscribeResponse {
    std::string output_transcript_path;
    size_t cue_count{0};
    size_t word_count{0};
    int64_t elapsed_ms{0};
};

struct QualifyRequest {
    std::string category;
};

struct QualifyResponse {
    std::vector<std::string> available_providers;
    std::string selected_provider;
    bool cpu_baseline_available{true};
};

class WorkerProtocolCodec {
public:
    [[nodiscard]] static SeparateRequest parse_separate_request(std::string_view params_json);
    [[nodiscard]] static std::string serialize_separate_response(const SeparateResponse& resp);

    [[nodiscard]] static TranscribeRequest parse_transcribe_request(std::string_view params_json);
    [[nodiscard]] static std::string serialize_transcribe_response(const TranscribeResponse& resp);

    [[nodiscard]] static QualifyRequest parse_qualify_request(std::string_view params_json);
    [[nodiscard]] static std::string serialize_qualify_response(const QualifyResponse& resp);
};

} // namespace avs::worker

