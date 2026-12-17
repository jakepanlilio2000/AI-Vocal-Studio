#pragma once

#include "avs/worker/worker_protocol.hpp"
#include <filesystem>
#include <functional>

namespace avs::worker {

class WhisperTranscriber {
public:
    explicit WhisperTranscriber(std::string provider = "cpu");

    [[nodiscard]] const std::string& provider() const noexcept { return provider_; }
    void set_provider(std::string provider) { provider_ = std::move(provider); }

    [[nodiscard]] TranscribeResponse transcribe(
        const TranscribeRequest& req,
        ProgressFn progress = nullptr);

    static void write_raw_transcript_json(
        const std::filesystem::path& destination_path,
        const std::vector<CueSegment>& cues);

private:
    std::string provider_;
};

} // namespace avs::worker

