#include "avs/storage/sqlite_store.hpp"
#include "avs/storage/sqlite_raii.hpp"
#include "avs/core/sha256.hpp"
#include "sqlite3.h"

#include <chrono>
#include <fstream>
#include <iomanip>
#include <random>
#include <sstream>
#include <stdexcept>

namespace avs::storage {

namespace {

std::string generate_random_uuid() {
    auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    std::random_device rd;
    std::mt19937_64 gen(rd() ^ now);
    std::uniform_int_distribution<uint64_t> dis;
    std::ostringstream oss;
    oss << std::hex << dis(gen);
    return oss.str();
}

std::string current_iso_timestamp() {
    auto now = std::chrono::system_clock::now();
    auto time_t_now = std::chrono::system_clock::to_time_t(now);
    std::tm tm_buf{};
#if defined(_WIN32)
    gmtime_s(&tm_buf, &time_t_now);
#else
    gmtime_r(&time_t_now, &tm_buf);
#endif
    std::ostringstream oss;
    oss << std::put_time(&tm_buf, "%Y-%m-%dT%H:%M:%SZ");
    return oss.str();
}

} // namespace

SqliteStore::SqliteStore(const std::filesystem::path& db_path) : path_(db_path) {
    auto parent = path_.parent_path();
    if (!parent.empty()) {
        std::filesystem::create_directories(parent);
    }

    int rc = sqlite3_open_v2(
        path_.string().c_str(),
        &db_,
        SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE,
        nullptr
    );

    if (rc != SQLITE_OK || db_ == nullptr) {
        std::string err = db_ ? sqlite3_errmsg(db_) : "Failed to allocate sqlite3 handle";
        if (db_) {
            sqlite3_close(db_);
            db_ = nullptr;
        }
        throw std::runtime_error("sqlite3_open_v2 failed: " + err);
    }

    sqlite3_busy_timeout(db_, 5000);
    execute("PRAGMA journal_mode = WAL;");
    execute("PRAGMA foreign_keys = ON;");
    execute("PRAGMA synchronous = FULL;");
}

SqliteStore::~SqliteStore() {
    if (db_) {
        sqlite3_close_v2(db_);
        db_ = nullptr;
    }
}

SqliteStore::SqliteStore(SqliteStore&& other) noexcept
    : path_(std::move(other.path_)), db_(other.db_) {
    other.db_ = nullptr;
}

SqliteStore& SqliteStore::operator=(SqliteStore&& other) noexcept {
    if (this != &other) {
        if (db_) {
            sqlite3_close_v2(db_);
        }
        path_ = std::move(other.path_);
        db_ = other.db_;
        other.db_ = nullptr;
    }
    return *this;
}

void SqliteStore::execute(const std::string& sql) {
    char* err_msg = nullptr;
    int rc = sqlite3_exec(db_, sql.c_str(), nullptr, nullptr, &err_msg);
    if (rc != SQLITE_OK) {
        std::string err = err_msg ? err_msg : "Unknown error";
        sqlite3_free(err_msg);
        throw std::runtime_error("sqlite3_exec failed: " + err + " for SQL: " + sql);
    }
}

int32_t SqliteStore::get_user_version() {
    StatementGuard stmt;
    int rc = sqlite3_prepare_v2(db_, "PRAGMA user_version;", -1, stmt.address(), nullptr);
    if (rc != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare PRAGMA user_version: " + std::string(sqlite3_errmsg(db_)));
    }

    int32_t version = 0;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        version = sqlite3_column_int(stmt, 0);
    }
    return version;
}

void SqliteStore::set_user_version(int32_t version) {
    execute("PRAGMA user_version = " + std::to_string(version) + ";");
}

std::string SqliteStore::check_integrity() {
    StatementGuard stmt;
    int rc = sqlite3_prepare_v2(db_, "PRAGMA integrity_check;", -1, stmt.address(), nullptr);
    if (rc != SQLITE_OK) {
        throw std::runtime_error("Failed to prepare PRAGMA integrity_check: " + std::string(sqlite3_errmsg(db_)));
    }

    std::string result;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        const unsigned char* text = sqlite3_column_text(stmt, 0);
        result = text ? reinterpret_cast<const char*>(text) : "";
    }
    return result;
}

std::filesystem::path SqliteStore::create_verified_backup(const std::filesystem::path& backups_dir, const std::string& tag) {
    std::filesystem::create_directories(backups_dir);

    std::string db_stem = path_.stem().string();
    std::string tag_part = tag.empty() ? "" : ("." + tag);
    std::string backup_filename = db_stem + tag_part + "_" + generate_random_uuid() + ".sqlite";
    std::filesystem::path backup_path = backups_dir / backup_filename;

    sqlite3* backup_db = nullptr;
    int rc = sqlite3_open(backup_path.string().c_str(), &backup_db);
    if (rc != SQLITE_OK || !backup_db) {
        throw std::runtime_error("Failed to create backup target database: " + backup_path.string());
    }

    sqlite3_backup* backup = sqlite3_backup_init(backup_db, "main", db_, "main");
    if (!backup) {
        std::string err = sqlite3_errmsg(backup_db);
        sqlite3_close(backup_db);
        throw std::runtime_error("sqlite3_backup_init failed: " + err);
    }

    rc = sqlite3_backup_step(backup, -1);
    sqlite3_backup_finish(backup);
    sqlite3_close(backup_db);

    if (rc != SQLITE_DONE) {
        std::filesystem::remove(backup_path);
        throw std::runtime_error("sqlite3_backup_step failed to complete backup");
    }

    // Verify integrity of the backup file
    {
        SqliteStore verified_backup_store(backup_path);
        std::string integrity = verified_backup_store.check_integrity();
        if (integrity != "ok") {
            std::filesystem::remove(backup_path);
            throw std::runtime_error("Backup integrity check failed: " + integrity);
        }
    }

    // Compute SHA-256 digest of backup file
    std::string sha256 = avs::core::compute_sha256_file(backup_path);
    uintmax_t byte_size = std::filesystem::file_size(backup_path);

    // Save backup manifest
    std::filesystem::path manifest_path = backup_path;
    manifest_path += ".json";
    std::ofstream manifest(manifest_path);
    manifest << "{\n"
             << "  \"backup_file\": \"" << backup_filename << "\",\n"
             << "  \"source_db\": \"" << path_.filename().string() << "\",\n"
             << "  \"sha256\": \"" << sha256 << "\",\n"
             << "  \"byte_size\": " << byte_size << ",\n"
             << "  \"integrity\": \"ok\",\n"
             << "  \"created_at\": \"" << current_iso_timestamp() << "\"\n"
             << "}\n";

    return backup_path;
}

void SqliteStore::apply_migrations(const std::vector<Migration>& migrations, const std::filesystem::path& backups_dir) {
    execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "description TEXT NOT NULL, "
            "applied_at TEXT NOT NULL"
            ");");

    int32_t current_version = get_user_version();

    for (const auto& migration : migrations) {
        if (migration.version <= current_version) {
            continue;
        }

        // Mandatory pre-migration backup & verification
        (void)create_verified_backup(backups_dir, "pre_v" + std::to_string(migration.version));

        // Execute migration inside immediate transaction
        execute("BEGIN IMMEDIATE;");
        try {
            execute(migration.sql);

            const char* record_sql = "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?);";
            StatementGuard m_stmt;
            if (sqlite3_prepare_v2(db_, record_sql, -1, m_stmt.address(), nullptr) != SQLITE_OK) {
                throw std::runtime_error("Failed to prepare schema_migrations record stmt: " + std::string(sqlite3_errmsg(db_)));
            }
            std::string ts = current_iso_timestamp();
            sqlite3_bind_int(m_stmt, 1, migration.version);
            sqlite3_bind_text(m_stmt, 2, migration.description.c_str(), -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(m_stmt, 3, ts.c_str(), -1, SQLITE_TRANSIENT);
            int m_rc = sqlite3_step(m_stmt);
            if (m_rc != SQLITE_DONE) {
                throw std::runtime_error("Failed to insert schema_migrations record: " + std::string(sqlite3_errmsg(db_)));
            }

            set_user_version(migration.version);
            execute("COMMIT;");
            current_version = migration.version;
        } catch (...) {
            execute("ROLLBACK;");
            throw;
        }
    }
}

} // namespace avs::storage

