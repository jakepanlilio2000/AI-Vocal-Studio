#include "avs/ui/preview_export_dialog.hpp"
#include "QVBoxLayout"
#include "QHBoxLayout"

namespace avs::ui {

PreviewExportDialog::PreviewExportDialog(
    const avs::media::SubtitleRenderer& subtitle_renderer,
    QWidget* parent)
    : QDialog(parent)
    , subtitle_renderer_(subtitle_renderer) {
    setWindowTitle("Shared libass Preview & MP4 Video Export");
    resize(640, 360);

    auto* layout = new QVBoxLayout();
    setLayout(layout);

    status_label_ = new QLabel("Ready to export video with shared libass renderer", this);
    layout->addWidget(status_label_);

    progress_bar_ = new QProgressBar(this);
    progress_bar_->setRange(0, 100);
    progress_bar_->setValue(0);
    layout->addWidget(progress_bar_);

    export_btn_ = new QPushButton("Export MP4 (Atomic .part Promotion)", this);
    layout->addWidget(export_btn_);
}

void PreviewExportDialog::start_export(const std::filesystem::path& destination_path) {
    avs::media::VideoExportSettings settings;
    settings.width = 1920;
    settings.height = 1080;
    settings.fps = 30;
    settings.duration_us = 3000000; // 3 seconds

    avs::media::VideoExporter exporter;
    auto res = exporter.export_video(
        "mock_audio.wav",
        subtitle_renderer_,
        destination_path,
        settings,
        [this](double frac, const std::string& stage) {
            if (progress_bar_) progress_bar_->setValue(static_cast<int>(frac * 100.0));
            if (status_label_) status_label_->setText("Export Stage: " + stage);
        });

    export_success_ = res.success;
    if (res.success) {
        verified_sha256_ = res.sha256;
        export_path_ = res.output_path;
        status_label_->setText("Export Complete! Verified SHA-256: " + verified_sha256_);
    } else {
        status_label_->setText("Export Failed: " + res.error_message);
    }
}

} // namespace avs::ui

