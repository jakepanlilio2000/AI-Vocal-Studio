#pragma once

#include "QWidget"
#include "QLineEdit"
#include "QPushButton"
#include "QLabel"
#include <filesystem>
#include <string>

namespace avs::ui {

class ProjectIngestView : public QWidget {
public:
    explicit ProjectIngestView(QWidget* parent = nullptr);

    void load_source_audio(const std::filesystem::path& audio_path);
    void open_sqlite_project(const std::filesystem::path& db_path);

    [[nodiscard]] const std::string& source_audio_path() const noexcept { return source_audio_path_; }
    [[nodiscard]] const std::string& immutable_sha256() const noexcept { return immutable_sha256_; }
    [[nodiscard]] uint64_t audio_byte_size() const noexcept { return audio_byte_size_; }
    [[nodiscard]] const std::string& backup_status() const noexcept { return backup_status_; }
    [[nodiscard]] bool is_source_verified() const noexcept { return source_verified_; }

    QLineEdit* audio_path_edit() const noexcept { return audio_path_edit_; }
    QLabel* sha256_label() const noexcept { return sha256_label_; }
    QLabel* size_label() const noexcept { return size_label_; }
    QLabel* backup_label() const noexcept { return backup_label_; }
    QLabel* status_label() const noexcept { return status_label_; }

private:
    std::string source_audio_path_;
    std::string immutable_sha256_;
    uint64_t audio_byte_size_{0};
    std::string backup_status_;
    bool source_verified_{false};

    QLineEdit* audio_path_edit_{nullptr};
    QLabel* sha256_label_{nullptr};
    QLabel* size_label_{nullptr};
    QLabel* backup_label_{nullptr};
    QLabel* status_label_{nullptr};
};

} // namespace avs::ui

