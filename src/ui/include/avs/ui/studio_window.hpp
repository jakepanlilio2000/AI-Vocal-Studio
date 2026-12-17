#pragma once

#include "QMainWindow"
#include "avs/ui/project_ingest_view.hpp"
#include "avs/ui/mixer_workspace_view.hpp"
#include "avs/ui/lyric_editor_view.hpp"
#include "avs/ui/model_manager_dialog.hpp"
#include "avs/ui/preview_export_dialog.hpp"
#include "avs/ui/youtube_publish_dialog.hpp"
#include "avs/media/subtitle_engine.hpp"
#include "avs/pal/secret_store.hpp"
#include <memory>

namespace avs::ui {

class StudioWindow : public QMainWindow {
public:
    explicit StudioWindow(QWidget* parent = nullptr);
    ~StudioWindow() override;

    [[nodiscard]] ProjectIngestView* project_view() const noexcept { return project_view_; }
    [[nodiscard]] MixerWorkspaceView* mixer_view() const noexcept { return mixer_view_; }
    [[nodiscard]] LyricEditorView* lyric_view() const noexcept { return lyric_view_; }

    [[nodiscard]] std::unique_ptr<ModelManagerDialog> create_model_manager_dialog();
    [[nodiscard]] std::unique_ptr<PreviewExportDialog> create_preview_export_dialog();
    [[nodiscard]] std::unique_ptr<YouTubePublishDialog> create_youtube_publish_dialog(
        const std::filesystem::path& export_mp4,
        const std::string& verified_sha256);

private:
    ProjectIngestView* project_view_{nullptr};
    MixerWorkspaceView* mixer_view_{nullptr};
    LyricEditorView* lyric_view_{nullptr};

    std::unique_ptr<avs::media::SubtitleRenderer> subtitle_renderer_;
    std::unique_ptr<avs::pal::SecretStore> secret_store_;
};

} // namespace avs::ui

