#include "avs/ui/mixer_workspace_view.hpp"
#include "avs/audio/ab_rms_matcher.hpp"
#include "QVBoxLayout"
#include "QHBoxLayout"
#include <cmath>
#include <iomanip>
#include <sstream>
#include <vector>

namespace avs::ui {

MixerWorkspaceView::MixerWorkspaceView(QWidget* parent)
    : QWidget(parent) {
    setWindowTitle("17-Track Studio Mixer & Transport");

    auto* root_layout = new QVBoxLayout();
    setLayout(root_layout);

    // Transport bar
    auto* transport_layout = new QHBoxLayout();
    play_btn_ = new QPushButton("Play", this);
    pause_btn_ = new QPushButton("Pause", this);
    stop_btn_ = new QPushButton("Stop", this);
    transport_layout->addWidget(play_btn_);
    transport_layout->addWidget(pause_btn_);
    transport_layout->addWidget(stop_btn_);

    // Timeline seek slider (0 to 79,380,000 frames at 44.1 kHz, ~30 mins limit)
    timeline_slider_ = new QSlider(Qt::Horizontal, this);
    timeline_slider_->setRange(0, 79380000);
    transport_layout->addWidget(timeline_slider_);

    // A/B RMS Matcher button
    ab_match_btn_ = new QPushButton("A/B RMS Match: Off", this);
    ab_match_btn_->setCheckable(true);
    ab_match_btn_->set_clicked_handler([this]() {
        toggle_ab_rms_matcher(!ab_rms_matched_);
    });
    transport_layout->addWidget(ab_match_btn_);

    // Status badges
    hardware_badge_ = new QLabel("Hardware Backend: CPU Baseline (Active)", this);
    ab_status_label_ = new QLabel("RMS Calibration: Direct (Gain 1.0x)", this);
    transport_layout->addWidget(hardware_badge_);
    transport_layout->addWidget(ab_status_label_);

    root_layout->addWidget(new QWidget(this)); // Spacer placeholder

    // 17-Track faders
    for (size_t i = 0; i < MAX_STUDIO_TRACKS; ++i) {
        tracks_[i].gain = 1.0f;
        tracks_[i].mute = false;
        tracks_[i].solo = false;

        std::string name = (i == 0) ? "Track 0 (Master)" : ("Track " + std::to_string(i));
        gain_sliders_[i] = new QSlider(Qt::Vertical, this);
        gain_sliders_[i]->setRange(0, 400); // 0.0x to 4.0x
        gain_sliders_[i]->setValue(100);

        mute_buttons_[i] = new QPushButton("M", this);
        mute_buttons_[i]->setCheckable(true);

        solo_buttons_[i] = new QPushButton("S", this);
        solo_buttons_[i]->setCheckable(true);
    }
}

void MixerWorkspaceView::set_track_gain(size_t track_idx, float gain) {
    if (track_idx < MAX_STUDIO_TRACKS) {
        tracks_[track_idx].gain = gain;
        if (gain_sliders_[track_idx]) {
            gain_sliders_[track_idx]->setValue(static_cast<int>(gain * 100.0f));
        }
    }
}

float MixerWorkspaceView::track_gain(size_t track_idx) const {
    if (track_idx < MAX_STUDIO_TRACKS) {
        return tracks_[track_idx].gain;
    }
    return 1.0f;
}

void MixerWorkspaceView::set_track_mute(size_t track_idx, bool mute) {
    if (track_idx < MAX_STUDIO_TRACKS) {
        tracks_[track_idx].mute = mute;
        if (mute_buttons_[track_idx]) {
            mute_buttons_[track_idx]->setChecked(mute);
        }
    }
}

bool MixerWorkspaceView::track_mute(size_t track_idx) const {
    if (track_idx < MAX_STUDIO_TRACKS) {
        return tracks_[track_idx].mute;
    }
    return false;
}

void MixerWorkspaceView::set_track_solo(size_t track_idx, bool solo) {
    if (track_idx < MAX_STUDIO_TRACKS) {
        tracks_[track_idx].solo = solo;
        if (solo_buttons_[track_idx]) {
            solo_buttons_[track_idx]->setChecked(solo);
        }
    }
}

bool MixerWorkspaceView::track_solo(size_t track_idx) const {
    if (track_idx < MAX_STUDIO_TRACKS) {
        return tracks_[track_idx].solo;
    }
    return false;
}

void MixerWorkspaceView::toggle_ab_rms_matcher(bool enable) {
    ab_rms_matched_ = enable;
    if (ab_match_btn_) {
        ab_match_btn_->setChecked(enable);
        ab_match_btn_->setText(enable ? "A/B RMS Match: ON" : "A/B RMS Match: Off");
    }

    if (enable) {
        // Evaluate energy matching via AbRmsMatcher (e.g. Reference RMS 0.5 vs Audition RMS 0.7)
        std::vector<float> sig_a(2000, 0.5f);
        std::vector<float> sig_b(2000, 0.7f);
        auto levels = avs::audio::AbRmsMatcher::calculate_levels(sig_a.data(), sig_b.data(), 1000);
        double matched_gain = levels.gain_b;
        double delta_db = (levels.a.rms > 0.0)
            ? (20.0 * std::log10((levels.b.rms * levels.gain_b) / levels.a.rms))
            : 0.0;
        ab_attenuation_db_ = static_cast<float>(delta_db);

        std::ostringstream ss;
        ss << std::fixed << std::setprecision(2);
        ss << "RMS Calibration: Attenuated (Gain " << matched_gain << "x, Delta " << delta_db << " dB)";
        if (ab_status_label_) {
            ab_status_label_->setText(ss.str());
        }
    } else {
        ab_attenuation_db_ = 0.0f;
        if (ab_status_label_) {
            ab_status_label_->setText("RMS Calibration: Direct (Gain 1.0x)");
        }
    }
}

void MixerWorkspaceView::set_hardware_backend(const std::string& provider) {
    hardware_backend_ = provider;
    if (hardware_badge_) {
        hardware_badge_->setText("Hardware Backend: " + provider + " (Active)");
    }
}

} // namespace avs::ui

