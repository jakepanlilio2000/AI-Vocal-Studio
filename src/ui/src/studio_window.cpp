#include "avs/ui/studio_window.hpp"
#include "QVBoxLayout"

namespace avs::ui {

StudioWindow::StudioWindow(QWidget* parent)
    : QMainWindow(parent)
    , subtitle_renderer_(std::make_unique<avs::media::SubtitleRenderer>())
    , secret_store_(avs::pal::create_secret_store()) {
    setWindowTitle("AI-Vocal-Studio (Native C++20)");
    resize(1280, 800);

    auto* central = new QWidget(this);
    setCentralWidget(central);

    auto* layout = new QVBoxLayout();
    central->setLayout(layout);

    project_view_ = new ProjectIngestView(central);
    layout->addWidget(project_view_);

    mixer_view_ = new MixerWorkspaceView(central);
    layout->addWidget(mixer_view_);

    lyric_view_ = new LyricEditorView(central);
    layout->addWidget(lyric_view_);
}

StudioWindow::~StudioWindow() = default;

std::unique_ptr<ModelManagerDialog> StudioWindow::create_model_manager_dialog() {
    return std::make_unique<ModelManagerDialog>(this);
}

std::unique_ptr<PreviewExportDialog> StudioWindow::create_preview_export_dialog() {
    return std::make_unique<PreviewExportDialog>(*subtitle_renderer_, this);
}

std::unique_ptr<YouTubePublishDialog> StudioWindow::create_youtube_publish_dialog(
    const std::filesystem::path& export_mp4,
    const std::string& verified_sha256) {
    return std::make_unique<YouTubePublishDialog>(*secret_store_, export_mp4, verified_sha256, this);
}

} // namespace avs::ui

