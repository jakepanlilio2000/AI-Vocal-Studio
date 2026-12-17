#pragma once

#include "QWidget"
#include "QTabWidget"
#include "QPushButton"
#include "QLabel"
#include <cstdint>
#include <string>
#include <vector>

namespace avs::ui {

struct LyricCueItem {
    std::string cue_id;
    std::string text;
    int64_t start_us{0};
    int64_t end_us{0};
};

class LyricEditorView : public QWidget {
public:
    explicit LyricEditorView(QWidget* parent = nullptr);

    void load_raw_transcript(std::vector<LyricCueItem> cues);
    void set_manual_correction(size_t cue_idx, const std::string& corrected_text);
    void set_reviewed_sync(size_t cue_idx, int64_t start_us, int64_t end_us);

    void rerun_asr(const std::vector<LyricCueItem>& new_asr_cues);

    [[nodiscard]] const std::vector<LyricCueItem>& raw_transcript_cues() const noexcept { return raw_cues_; }
    [[nodiscard]] const std::vector<LyricCueItem>& manually_corrected_cues() const noexcept { return corrected_cues_; }
    [[nodiscard]] const std::vector<LyricCueItem>& reviewed_sync_cues() const noexcept { return sync_cues_; }

    [[nodiscard]] QTabWidget* tabs() const noexcept { return tabs_; }
    [[nodiscard]] QPushButton* rerun_asr_btn() const noexcept { return rerun_asr_btn_; }

private:
    QTabWidget* tabs_{nullptr};
    QPushButton* rerun_asr_btn_{nullptr};

    std::vector<LyricCueItem> raw_cues_;
    std::vector<LyricCueItem> corrected_cues_;
    std::vector<LyricCueItem> sync_cues_;
};

} // namespace avs::ui

