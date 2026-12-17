#include "avs/ui/lyric_editor_view.hpp"
#include "QVBoxLayout"
#include "QHBoxLayout"

namespace avs::ui {

LyricEditorView::LyricEditorView(QWidget* parent)
    : QWidget(parent) {
    setWindowTitle("Non-Destructive Lyric Revision & Sync Editor");

    auto* layout = new QVBoxLayout();
    setLayout(layout);

    tabs_ = new QTabWidget(this);
    tabs_->addTab(new QWidget(this), "1. Raw Transcript (ASR)");
    tabs_->addTab(new QWidget(this), "2. Manually Corrected");
    tabs_->addTab(new QWidget(this), "3. Reviewed Sync [start_us, end_us)");
    layout->addWidget(tabs_);

    rerun_asr_btn_ = new QPushButton("Re-run ASR (Non-Destructive New Layer)", this);
    layout->addWidget(rerun_asr_btn_);
}

void LyricEditorView::load_raw_transcript(std::vector<LyricCueItem> cues) {
    raw_cues_ = std::move(cues);

    // Initial default populate to manual and sync layers if they were empty
    if (corrected_cues_.empty()) {
        corrected_cues_ = raw_cues_;
    }
    if (sync_cues_.empty()) {
        sync_cues_ = raw_cues_;
    }
}

void LyricEditorView::set_manual_correction(size_t cue_idx, const std::string& corrected_text) {
    if (cue_idx < corrected_cues_.size()) {
        corrected_cues_[cue_idx].text = corrected_text;
    }
}

void LyricEditorView::set_reviewed_sync(size_t cue_idx, int64_t start_us, int64_t end_us) {
    if (cue_idx < sync_cues_.size()) {
        sync_cues_[cue_idx].start_us = start_us;
        sync_cues_[cue_idx].end_us = end_us;
    }
}

void LyricEditorView::rerun_asr(const std::vector<LyricCueItem>& new_asr_cues) {
    // Non-destructive invariant: ASR rerun creates/updates the raw_transcript layer,
    // but NEVER overwrites manually corrected lyrics or reviewed sync intervals!
    raw_cues_ = new_asr_cues;
}

} // namespace avs::ui

