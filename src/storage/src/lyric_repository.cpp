#include "avs/storage/lyric_repository.hpp"
#include "avs/storage/sqlite_raii.hpp"

#include <stdexcept>

namespace avs::storage {

namespace {

std::string revision_type_to_string(LyricRevisionType type) {
    switch (type) {
        case LyricRevisionType::RawTranscript: return "raw_transcript";
        case LyricRevisionType::ManuallyCorrected: return "manually_corrected";
        case LyricRevisionType::ReviewedSync: return "reviewed_sync";
    }
    return "raw_transcript";
}

LyricRevisionType string_to_revision_type(const std::string& str) {
    if (str == "manually_corrected") return LyricRevisionType::ManuallyCorrected;
    if (str == "reviewed_sync") return LyricRevisionType::ReviewedSync;
    return LyricRevisionType::RawTranscript;
}

} // namespace

LyricRepository::LyricRepository(SqliteStore& store) : store_(store) {
    initialize_tables();
}

void LyricRepository::initialize_tables() {
    store_.execute(
        "CREATE TABLE IF NOT EXISTS lyric_documents ("
        "  document_id TEXT PRIMARY KEY,"
        "  project_id TEXT NOT NULL,"
        "  title TEXT NOT NULL"
        ");"
    );

    store_.execute(
        "CREATE TABLE IF NOT EXISTS lyric_revisions ("
        "  revision_id TEXT PRIMARY KEY,"
        "  document_id TEXT NOT NULL REFERENCES lyric_documents(document_id) ON DELETE CASCADE,"
        "  revision_type TEXT NOT NULL,"
        "  created_at TEXT NOT NULL"
        ");"
    );

    store_.execute(
        "CREATE TABLE IF NOT EXISTS lyric_cues ("
        "  cue_id TEXT PRIMARY KEY,"
        "  revision_id TEXT NOT NULL REFERENCES lyric_revisions(revision_id) ON DELETE CASCADE,"
        "  text TEXT NOT NULL,"
        "  start_us INTEGER NOT NULL,"
        "  end_us INTEGER NOT NULL"
        ");"
    );

    store_.execute(
        "CREATE TABLE IF NOT EXISTS lyric_words ("
        "  word_id TEXT PRIMARY KEY,"
        "  cue_id TEXT NOT NULL REFERENCES lyric_cues(cue_id) ON DELETE CASCADE,"
        "  text TEXT NOT NULL,"
        "  start_us INTEGER NOT NULL,"
        "  end_us INTEGER NOT NULL"
        ");"
    );
}

void LyricRepository::create_document(const LyricDocument& doc) {
    StatementGuard stmt;
    const char* sql = "INSERT INTO lyric_documents (document_id, project_id, title) VALUES (?, ?, ?);";
    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare create_document stmt");
    }

    sqlite3_bind_text(stmt, 1, doc.document_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, doc.project_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, doc.title.c_str(), -1, SQLITE_TRANSIENT);

    int rc = sqlite3_step(stmt);
    if (rc != SQLITE_DONE) {
        throw std::runtime_error("Failed to insert lyric_document: " + std::string(sqlite3_errmsg(store_.handle())));
    }
}

std::optional<LyricDocument> LyricRepository::get_document(const std::string& document_id) {
    StatementGuard stmt;
    const char* sql = "SELECT document_id, project_id, title FROM lyric_documents WHERE document_id = ?;";
    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare get_document stmt");
    }

    sqlite3_bind_text(stmt, 1, document_id.c_str(), -1, SQLITE_TRANSIENT);

    if (sqlite3_step(stmt) != SQLITE_ROW) {
        return std::nullopt;
    }

    LyricDocument doc;
    doc.document_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
    doc.project_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
    doc.title = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
    return doc;
}

void LyricRepository::add_revision(const LyricRevision& revision) {
    StatementGuard stmt;
    const char* sql = "INSERT INTO lyric_revisions (revision_id, document_id, revision_type, created_at) "
                      "VALUES (?, ?, ?, ?);";

    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare add_revision stmt");
    }

    std::string type_str = revision_type_to_string(revision.revision_type);
    sqlite3_bind_text(stmt, 1, revision.revision_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, revision.document_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, type_str.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, revision.created_at.c_str(), -1, SQLITE_TRANSIENT);

    int rc = sqlite3_step(stmt);
    if (rc != SQLITE_DONE) {
        throw std::runtime_error("Failed to insert lyric_revision: " + std::string(sqlite3_errmsg(store_.handle())));
    }

    // Insert cues and words
    for (const auto& cue : revision.cues) {
        const char* cue_sql = "INSERT INTO lyric_cues (cue_id, revision_id, text, start_us, end_us) "
                              "VALUES (?, ?, ?, ?, ?);";
        StatementGuard c_stmt;
        if (sqlite3_prepare_v2(store_.handle(), cue_sql, -1, c_stmt.address(), nullptr) != SQLITE_OK) {
            throw std::runtime_error("Failed to prepare cue stmt");
        }

        sqlite3_bind_text(c_stmt, 1, cue.cue_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(c_stmt, 2, revision.revision_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(c_stmt, 3, cue.text.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(c_stmt, 4, cue.interval.start().microseconds());
        sqlite3_bind_int64(c_stmt, 5, cue.interval.end().microseconds());

        rc = sqlite3_step(c_stmt);
        if (rc != SQLITE_DONE) {
            throw std::runtime_error("Failed to insert lyric_cue: " + std::string(sqlite3_errmsg(store_.handle())));
        }

        for (const auto& word : cue.words) {
            const char* w_sql = "INSERT INTO lyric_words (word_id, cue_id, text, start_us, end_us) "
                                "VALUES (?, ?, ?, ?, ?);";
            StatementGuard w_stmt;
            if (sqlite3_prepare_v2(store_.handle(), w_sql, -1, w_stmt.address(), nullptr) != SQLITE_OK) {
                throw std::runtime_error("Failed to prepare word stmt");
            }

            sqlite3_bind_text(w_stmt, 1, word.word_id.c_str(), -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(w_stmt, 2, cue.cue_id.c_str(), -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(w_stmt, 3, word.text.c_str(), -1, SQLITE_TRANSIENT);
            sqlite3_bind_int64(w_stmt, 4, word.interval.start().microseconds());
            sqlite3_bind_int64(w_stmt, 5, word.interval.end().microseconds());

            rc = sqlite3_step(w_stmt);
            if (rc != SQLITE_DONE) {
                throw std::runtime_error("Failed to insert lyric_word: " + std::string(sqlite3_errmsg(store_.handle())));
            }
        }
    }
}

std::vector<LyricRevision> LyricRepository::get_revisions(const std::string& document_id) {
    std::vector<LyricRevision> revs;

    StatementGuard stmt;
    const char* sql = "SELECT revision_id, document_id, revision_type, created_at "
                      "FROM lyric_revisions WHERE document_id = ? ORDER BY rowid ASC;";

    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare get_revisions stmt");
    }

    sqlite3_bind_text(stmt, 1, document_id.c_str(), -1, SQLITE_TRANSIENT);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        LyricRevision r;
        r.revision_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
        r.document_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
        r.revision_type = string_to_revision_type(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2)));
        r.created_at = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
        revs.push_back(r);
    }

    return revs;
}

std::optional<LyricRevision> LyricRepository::get_latest_revision(const std::string& document_id, std::optional<LyricRevisionType> type) {
    StatementGuard stmt;
    std::string sql;
    if (type.has_value()) {
        sql = "SELECT revision_id, document_id, revision_type, created_at "
              "FROM lyric_revisions WHERE document_id = ? AND revision_type = ? ORDER BY rowid DESC LIMIT 1;";
    } else {
        sql = "SELECT revision_id, document_id, revision_type, created_at "
              "FROM lyric_revisions WHERE document_id = ? ORDER BY rowid DESC LIMIT 1;";
    }

    if (sqlite3_prepare_v2(store_.handle(), sql.c_str(), -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare get_latest_revision stmt");
    }

    sqlite3_bind_text(stmt, 1, document_id.c_str(), -1, SQLITE_TRANSIENT);
    if (type.has_value()) {
        std::string type_str = revision_type_to_string(type.value());
        sqlite3_bind_text(stmt, 2, type_str.c_str(), -1, SQLITE_TRANSIENT);
    }

    if (sqlite3_step(stmt) != SQLITE_ROW) {
        return std::nullopt;
    }

    LyricRevision r;
    r.revision_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
    r.document_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
    r.revision_type = string_to_revision_type(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2)));
    r.created_at = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
    return r;
}

} // namespace avs::storage
