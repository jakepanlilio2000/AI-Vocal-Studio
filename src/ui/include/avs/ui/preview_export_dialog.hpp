#pragma once

#include "QDialog"
#include "QPushButton"
#include "QProgressBar"
#include "QLabel"
#include "avs/media/subtitle_engine.hpp"
#include "avs/media/video_exporter.hpp"
#include <filesystem>
#include <string>

namespace avs::ui {

class PreviewExportDialog : public QDialog {
public:
    explicit PreviewExportDialog(
        const avs::media::SubtitleRenderer& subtitle_renderer,
        QWidget* parent = nullptr);

    void start_export(const std::filesystem::path& destination_path);

    [[nodiscard]] bool export_succeeded() const noexcept { return export_success_; }
    [[nodiscard]] const std::string& verified_export_sha256() const noexcept { return verified_sha256_; }
    [[nodiscard]] const std::filesystem::path& exported_file_path() const noexcept { return export_path_; }

    QPushButton* export_btn() const noexcept { return export_btn_; }
    QProgressBar* progress_bar() const noexcept { return progress_bar_; }
    QLabel* status_label() const noexcept { return status_label_; }

private:
    const avs::media::SubtitleRenderer& subtitle_renderer_;
    bool export_success_{false};
    std::string verified_sha256_;
    std::filesystem::path export_path_;

    QPushButton* export_btn_{nullptr};
    QProgressBar* progress_bar_{nullptr};
    QLabel* status_label_{nullptr};
};

} // namespace avs::ui

