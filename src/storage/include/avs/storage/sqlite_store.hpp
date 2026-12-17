#pragma once

#include <filesystem>
#include <functional>
#include <memory>
#include <string>
#include <vector>

struct sqlite3;

namespace avs::storage {

struct Migration {
    int32_t version{0};
    std::string description;
    std::string sql;
};

class SqliteStore {
public:
    explicit SqliteStore(const std::filesystem::path& db_path);
    ~SqliteStore();

    SqliteStore(const SqliteStore&) = delete;
    SqliteStore& operator=(const SqliteStore&) = delete;

    SqliteStore(SqliteStore&& other) noexcept;
    SqliteStore& operator=(SqliteStore&& other) noexcept;

    [[nodiscard]] sqlite3* handle() const noexcept { return db_; }
    [[nodiscard]] const std::filesystem::path& path() const noexcept { return path_; }

    void execute(const std::string& sql);
    [[nodiscard]] int32_t get_user_version();
    void set_user_version(int32_t version);

    // Creates an online backup using sqlite3_backup API, verifies integrity via PRAGMA integrity_check,
    // computes SHA-256 digest, and writes <backup>.json manifest.
    [[nodiscard]] std::filesystem::path create_verified_backup(const std::filesystem::path& backups_dir, const std::string& tag = "");

    // Applies pending migrations. Before each migration, runs a verified online backup.
    // If backup verification fails, migration is aborted immediately.
    void apply_migrations(const std::vector<Migration>& migrations, const std::filesystem::path& backups_dir);

    // Runs PRAGMA quick_check or PRAGMA integrity_check; returns "ok" or error string.
    [[nodiscard]] std::string check_integrity();

private:
    std::filesystem::path path_;
    sqlite3* db_{nullptr};
};

} // namespace avs::storage

