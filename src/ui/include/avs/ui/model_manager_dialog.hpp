#pragma once

#include "QDialog"
#include "QPushButton"
#include "QLabel"
#include <string>
#include <vector>

namespace avs::ui {

struct ModelItemState {
    std::string model_id;
    std::string filename;
    uint64_t byte_size{0};
    std::string status; // Ready [SHA-256 Verified], Not Downloaded, Downloading XX%, Error
    bool verified_offline{false};
};

class ModelManagerDialog : public QDialog {
public:
    explicit ModelManagerDialog(QWidget* parent = nullptr);

    void refresh_model_list();
    void download_model(const std::string& model_id);
    void pause_resume_download(const std::string& model_id);
    void cancel_download(const std::string& model_id);
    void verify_offline_cache();

    [[nodiscard]] const std::vector<ModelItemState>& models() const noexcept { return models_; }
    [[nodiscard]] bool all_offline_verified() const noexcept { return all_verified_; }

    QPushButton* verify_btn() const noexcept { return verify_btn_; }
    QLabel* status_label() const noexcept { return status_label_; }

private:
    std::vector<ModelItemState> models_;
    bool all_verified_{false};

    QPushButton* verify_btn_{nullptr};
    QLabel* status_label_{nullptr};
};

} // namespace avs::ui

