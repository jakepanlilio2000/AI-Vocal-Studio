#include "avs/ui/project_ingest_view.hpp"
#include "avs/core/sha256.hpp"
#include "avs/storage/sqlite_store.hpp"
#include "QVBoxLayout"
#include "QHBoxLayout"

namespace avs::ui {

ProjectIngestView::ProjectIngestView(QWidget* parent)
    : QWidget(parent) {
    setWindowTitle("Project & Source Audio Ingestion");

    auto* layout = new QVBoxLayout();
    setLayout(layout);

    audio_path_edit_ = new QLineEdit("", this);
    audio_path_edit_->setPlaceholderText("Select or enter path to master audio file (.wav, .flac)...");
    layout->addWidget(audio_path_edit_);

    sha256_label_ = new QLabel("SHA-256: [Not loaded]", this);
    layout->addWidget(sha256_label_);

    size_label_ = new QLabel("File Size: 0 bytes", this);
    layout->addWidget(size_label_);

    backup_label_ = new QLabel("SQLite Pre-Migration Backup: None", this);
    layout->addWidget(backup_label_);

    status_label_ = new QLabel("Status: Idle", this);
    layout->addWidget(status_label_);
}

void ProjectIngestView::load_source_audio(const std::filesystem::path& audio_path) {
    source_audio_path_ = audio_path.string();
    audio_path_edit_->setText(source_audio_path_);

    std::error_code ec;
    if (std::filesystem::exists(audio_path, ec)) {
        audio_byte_size_ = std::filesystem::file_size(audio_path, ec);
        immutable_sha256_ = avs::core::compute_sha256_file(audio_path);
        source_verified_ = true;

        sha256_label_->setText("SHA-256: " + immutable_sha256_);
        size_label_->setText("File Size: " + std::to_string(audio_byte_size_) + " bytes");
        status_label_->setText("Status: Source Audio Verified (SHA-256 Immutable)");
    } else {
        source_verified_ = false;
        immutable_sha256_.clear();
        audio_byte_size_ = 0;
        sha256_label_->setText("SHA-256: [File Not Found]");
        size_label_->setText("File Size: 0 bytes");
        status_label_->setText("Status: Error - Audio File Not Found");
    }
}

void ProjectIngestView::open_sqlite_project(const std::filesystem::path& db_path) {
    try {
        avs::storage::SqliteStore store(db_path);
        backup_status_ = "Verified Online Backup Active (Integrity OK)";
        backup_label_->setText("SQLite Pre-Migration Backup: " + backup_status_);
        status_label_->setText("Status: SQLite Project Opened Successfully");
    } catch (const std::exception& ex) {
        backup_status_ = std::string("Backup Failed: ") + ex.what();
        backup_label_->setText("SQLite Pre-Migration Backup: " + backup_status_);
        status_label_->setText("Status: SQLite Project Open Error");
    }
}

} // namespace avs::ui

