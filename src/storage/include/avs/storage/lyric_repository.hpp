#pragma once

#include "avs/core/time_types.hpp"
#include "avs/storage/sqlite_store.hpp"
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace avs::storage {

enum class LyricRevisionType {
    RawTranscript,
    ManuallyCorrected,
    ReviewedSync
};

struct LyricWord {
    std::string word_id;
    std::string cue_id;
    std::string text;
    avs::core::TimeInterval interval;
};

struct LyricCue {
    std::string cue_id;
    std::string revision_id;
    std::string text;
    avs::core::TimeInterval interval;
    std::vector<LyricWord> words;
};

struct LyricRevision {
    std::string revision_id;
    std::string document_id;
    LyricRevisionType revision_type;
    std::string created_at;
    std::vector<LyricCue> cues;
};

struct LyricDocument {
    std::string document_id;
    std::string project_id;
    std::string title;
};

class LyricRepository {
public:
    explicit LyricRepository(SqliteStore& store);

    void initialize_tables();

    void create_document(const LyricDocument& doc);
    [[nodiscard]] std::optional<LyricDocument> get_document(const std::string& document_id);

    // Non-destructive revision addition.
    // Inserting a new RawTranscript revision never overwrites or deletes existing ManuallyCorrected or ReviewedSync revisions.
    void add_revision(const LyricRevision& revision);

    [[nodiscard]] std::vector<LyricRevision> get_revisions(const std::string& document_id);
    [[nodiscard]] std::optional<LyricRevision> get_latest_revision(const std::string& document_id, std::optional<LyricRevisionType> type = std::nullopt);

private:
    SqliteStore& store_;
};

} // namespace avs::storage

