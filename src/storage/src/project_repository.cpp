#include "avs/storage/project_repository.hpp"
#include "avs/storage/sqlite_raii.hpp"
#include "avs/core/sha256.hpp"

#include <stdexcept>

namespace avs::storage {

ProjectRepository::ProjectRepository(SqliteStore& store) : store_(store) {
    initialize_tables();
}

void ProjectRepository::initialize_tables() {
    store_.execute(
        "CREATE TABLE IF NOT EXISTS settings ("
        "  key TEXT PRIMARY KEY,"
        "  value TEXT NOT NULL"
        ");"
    );

    store_.execute(
        "CREATE TABLE IF NOT EXISTS karaoke_projects ("
        "  project_id TEXT PRIMARY KEY,"
        "  title TEXT NOT NULL,"
        "  source_audio_path TEXT NOT NULL,"
        "  source_audio_sha256 TEXT NOT NULL,"
        "  source_audio_bytes INTEGER NOT NULL,"
        "  sample_rate INTEGER NOT NULL DEFAULT 44100,"
        "  channels INTEGER NOT NULL DEFAULT 2,"
        "  created_at TEXT NOT NULL,"
        "  updated_at TEXT NOT NULL"
        ");"
    );

    store_.execute(
        "CREATE TABLE IF NOT EXISTS karaoke_project_tracks ("
        "  track_id TEXT PRIMARY KEY,"
        "  project_id TEXT NOT NULL REFERENCES karaoke_projects(project_id) ON DELETE CASCADE,"
        "  name TEXT NOT NULL,"
        "  gain REAL NOT NULL DEFAULT 1.0,"
        "  pan REAL NOT NULL DEFAULT 0.0,"
        "  mute INTEGER NOT NULL DEFAULT 0,"
        "  solo INTEGER NOT NULL DEFAULT 0,"
        "  audio_file_path TEXT NOT NULL,"
        "  audio_sha256 TEXT NOT NULL"
        ");"
    );
}

void ProjectRepository::create_project(const KaraokeProject& project) {
    if (project.tracks.size() > MAX_MIXER_TRACKS) {
        throw std::invalid_argument("Project exceeds maximum allowed 17-track cap");
    }

    StatementGuard stmt;
    const char* sql = "INSERT INTO karaoke_projects "
                      "(project_id, title, source_audio_path, source_audio_sha256, source_audio_bytes, sample_rate, channels, created_at, updated_at) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);";

    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare create_project stmt");
    }

    sqlite3_bind_text(stmt, 1, project.project_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, project.title.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, project.source_audio_path.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, project.source_audio_sha256.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 5, static_cast<sqlite3_int64>(project.source_audio_bytes));
    sqlite3_bind_int(stmt, 6, project.sample_rate);
    sqlite3_bind_int(stmt, 7, project.channels);
    sqlite3_bind_text(stmt, 8, project.created_at.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 9, project.updated_at.c_str(), -1, SQLITE_TRANSIENT);

    int rc = sqlite3_step(stmt);
    if (rc != SQLITE_DONE) {
        throw std::runtime_error("create_project insert failed: " + std::string(sqlite3_errmsg(store_.handle())));
    }

    // Insert tracks
    for (const auto& track : project.tracks) {
        const char* track_sql = "INSERT INTO karaoke_project_tracks "
                                "(track_id, project_id, name, gain, pan, mute, solo, audio_file_path, audio_sha256) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);";
        StatementGuard t_stmt;
        if (sqlite3_prepare_v2(store_.handle(), track_sql, -1, t_stmt.address(), nullptr) != SQLITE_OK) {
            throw std::runtime_error("Failed to prepare track stmt");
        }

        sqlite3_bind_text(t_stmt, 1, track.track_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(t_stmt, 2, project.project_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(t_stmt, 3, track.name.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_double(t_stmt, 4, track.gain);
        sqlite3_bind_double(t_stmt, 5, track.pan);
        sqlite3_bind_int(t_stmt, 6, track.mute ? 1 : 0);
        sqlite3_bind_int(t_stmt, 7, track.solo ? 1 : 0);
        sqlite3_bind_text(t_stmt, 8, track.audio_file_path.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(t_stmt, 9, track.audio_sha256.c_str(), -1, SQLITE_TRANSIENT);

        rc = sqlite3_step(t_stmt);
        if (rc != SQLITE_DONE) {
            throw std::runtime_error("Failed to insert track: " + std::string(sqlite3_errmsg(store_.handle())));
        }
    }
}

std::optional<KaraokeProject> ProjectRepository::get_project(const std::string& project_id) {
    StatementGuard stmt;
    const char* sql = "SELECT project_id, title, source_audio_path, source_audio_sha256, source_audio_bytes, sample_rate, channels, created_at, updated_at "
                      "FROM karaoke_projects WHERE project_id = ?;";

    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare get_project stmt");
    }

    sqlite3_bind_text(stmt, 1, project_id.c_str(), -1, SQLITE_TRANSIENT);

    if (sqlite3_step(stmt) != SQLITE_ROW) {
        return std::nullopt;
    }

    KaraokeProject p;
    p.project_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
    p.title = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
    p.source_audio_path = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
    p.source_audio_sha256 = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
    p.source_audio_bytes = static_cast<uint64_t>(sqlite3_column_int64(stmt, 4));
    p.sample_rate = sqlite3_column_int(stmt, 5);
    p.channels = sqlite3_column_int(stmt, 6);
    p.created_at = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 7));
    p.updated_at = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 8));

    // Load tracks
    const char* t_sql = "SELECT track_id, project_id, name, gain, pan, mute, solo, audio_file_path, audio_sha256 "
                        "FROM karaoke_project_tracks WHERE project_id = ?;";
    StatementGuard t_stmt;
    if (sqlite3_prepare_v2(store_.handle(), t_sql, -1, t_stmt.address(), nullptr) == SQLITE_OK) {
        sqlite3_bind_text(t_stmt, 1, project_id.c_str(), -1, SQLITE_TRANSIENT);
        while (sqlite3_step(t_stmt) == SQLITE_ROW) {
            ProjectTrack t;
            t.track_id = reinterpret_cast<const char*>(sqlite3_column_text(t_stmt, 0));
            t.project_id = reinterpret_cast<const char*>(sqlite3_column_text(t_stmt, 1));
            t.name = reinterpret_cast<const char*>(sqlite3_column_text(t_stmt, 2));
            t.gain = sqlite3_column_double(t_stmt, 3);
            t.pan = sqlite3_column_double(t_stmt, 4);
            t.mute = sqlite3_column_int(t_stmt, 5) != 0;
            t.solo = sqlite3_column_int(t_stmt, 6) != 0;
            t.audio_file_path = reinterpret_cast<const char*>(sqlite3_column_text(t_stmt, 7));
            t.audio_sha256 = reinterpret_cast<const char*>(sqlite3_column_text(t_stmt, 8));
            p.tracks.push_back(t);
        }
    }

    return p;
}

bool ProjectRepository::verify_source_audio(const std::string& project_id, const std::filesystem::path& current_file_path) {
    auto proj = get_project(project_id);
    if (!proj.has_value()) {
        throw std::runtime_error("Project not found: " + project_id);
    }

    if (!std::filesystem::exists(current_file_path)) {
        return false;
    }

    std::string current_hash = avs::core::compute_sha256_file(current_file_path);
    return (current_hash == proj->source_audio_sha256);
}

void ProjectRepository::save_legacy_mixer_settings(const std::string& project_id, const std::string& settings_json, size_t track_count) {
    if (settings_json.size() > MAX_LEGACY_SETTINGS_BYTES) {
        throw std::length_error("Mixer settings exceed legacy 32 KiB budget limit (actual: " + std::to_string(settings_json.size()) + " bytes)");
    }
    if (track_count > MAX_MIXER_TRACKS) {
        throw std::invalid_argument("Track count exceeds 17-track cap");
    }

    std::string key = "mixer.project." + project_id;
    StatementGuard stmt;
    const char* sql = "INSERT INTO settings (key, value) VALUES (?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = excluded.value;";

    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare save_legacy_mixer_settings");
    }

    sqlite3_bind_text(stmt, 1, key.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, settings_json.c_str(), -1, SQLITE_TRANSIENT);

    int rc = sqlite3_step(stmt);
    if (rc != SQLITE_DONE) {
        throw std::runtime_error("Failed to save legacy mixer settings: " + std::string(sqlite3_errmsg(store_.handle())));
    }
}

std::optional<std::string> ProjectRepository::get_legacy_mixer_settings(const std::string& project_id) {
    std::string key = "mixer.project." + project_id;
    StatementGuard stmt;
    const char* sql = "SELECT value FROM settings WHERE key = ?;";

    if (sqlite3_prepare_v2(store_.handle(), sql, -1, stmt.address(), nullptr) != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare get_legacy_mixer_settings");
    }

    sqlite3_bind_text(stmt, 1, key.c_str(), -1, SQLITE_TRANSIENT);

    if (sqlite3_step(stmt) != SQLITE_ROW) {
        return std::nullopt;
    }

    std::string val = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
    return val;
}

} // namespace avs::storage
