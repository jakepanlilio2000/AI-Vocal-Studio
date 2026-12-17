#pragma once

#include "QDialog"
#include "QPushButton"
#include "QLineEdit"
#include "QComboBox"
#include "QProgressBar"
#include "QLabel"
#include "avs/pal/secret_store.hpp"
#include "avs/publish/oauth_pkce.hpp"
#include "avs/publish/youtube_uploader.hpp"
#include <filesystem>
#include <string>

namespace avs::ui {

class YouTubePublishDialog : public QDialog {
public:
    explicit YouTubePublishDialog(
        avs::pal::SecretStore& secret_store,
        const std::filesystem::path& export_mp4_path,
        const std::string& verified_export_sha256,
        QWidget* parent = nullptr);

    void connect_account();
    void publish_video(avs::publish::HttpTransportFn mock_http = nullptr);

    [[nodiscard]] bool is_account_connected() const noexcept { return account_connected_; }
    [[nodiscard]] bool publish_succeeded() const noexcept { return publish_success_; }
    [[nodiscard]] const std::string& published_video_id() const noexcept { return video_id_; }
    [[nodiscard]] const std::string& published_video_url() const noexcept { return video_url_; }

    QPushButton* connect_btn() const noexcept { return connect_btn_; }
    QPushButton* publish_btn() const noexcept { return publish_btn_; }
    QLineEdit* title_edit() const noexcept { return title_edit_; }
    QLineEdit* desc_edit() const noexcept { return desc_edit_; }
    QComboBox* privacy_combo() const noexcept { return privacy_combo_; }
    QLabel* status_label() const noexcept { return status_label_; }
    QProgressBar* progress_bar() const noexcept { return progress_bar_; }

private:
    avs::pal::SecretStore& secret_store_;
    std::filesystem::path export_mp4_path_;
    std::string verified_export_sha256_;

    bool account_connected_{false};
    bool publish_success_{false};
    std::string video_id_;
    std::string video_url_;

    QPushButton* connect_btn_{nullptr};
    QPushButton* publish_btn_{nullptr};
    QLineEdit* title_edit_{nullptr};
    QLineEdit* desc_edit_{nullptr};
    QComboBox* privacy_combo_{nullptr};
    QLabel* sha256_badge_{nullptr};
    QLabel* status_label_{nullptr};
    QProgressBar* progress_bar_{nullptr};
};

} // namespace avs::ui

