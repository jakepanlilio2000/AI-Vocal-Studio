#pragma once

#include "sqlite3.h"

namespace avs::storage {

class StatementGuard {
public:
    StatementGuard() noexcept : stmt_(nullptr) {}
    explicit StatementGuard(sqlite3_stmt* stmt) noexcept : stmt_(stmt) {}

    ~StatementGuard() {
        if (stmt_) {
            sqlite3_finalize(stmt_);
            stmt_ = nullptr;
        }
    }

    StatementGuard(const StatementGuard&) = delete;
    StatementGuard& operator=(const StatementGuard&) = delete;

    StatementGuard(StatementGuard&& other) noexcept : stmt_(other.stmt_) {
        other.stmt_ = nullptr;
    }

    StatementGuard& operator=(StatementGuard&& other) noexcept {
        if (this != &other) {
            if (stmt_) {
                sqlite3_finalize(stmt_);
            }
            stmt_ = other.stmt_;
            other.stmt_ = nullptr;
        }
        return *this;
    }

    [[nodiscard]] sqlite3_stmt* get() const noexcept { return stmt_; }
    [[nodiscard]] sqlite3_stmt** address() noexcept { return &stmt_; }
    operator sqlite3_stmt*() const noexcept { return stmt_; }

private:
    sqlite3_stmt* stmt_{nullptr};
};

} // namespace avs::storage

