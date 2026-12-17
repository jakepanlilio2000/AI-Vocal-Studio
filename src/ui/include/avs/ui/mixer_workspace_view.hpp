#pragma once

#include "QWidget"
#include "QSlider"
#include "QPushButton"
#include "QLabel"
#include <array>
#include <string>

namespace avs::ui {

constexpr size_t MAX_STUDIO_TRACKS = 17; // 1 Master + 16 Vocal/Stems

struct TrackControlState {
    float gain{1.0f}; // 0.0 to 4.0
    bool mute{false};
    bool solo{false};
};

class MixerWorkspaceView : public QWidget {
public:
    explicit MixerWorkspaceView(QWidget* parent = nullptr);

    void set_track_gain(size_t track_idx, float gain);
    [[nodiscard]] float track_gain(size_t track_idx) const;

    void set_track_mute(size_t track_idx, bool mute);
    [[nodiscard]] bool track_mute(size_t track_idx) const;

    void set_track_solo(size_t track_idx, bool solo);
    [[nodiscard]] bool track_solo(size_t track_idx) const;

    void toggle_ab_rms_matcher(bool enable);
    [[nodiscard]] bool is_ab_rms_matched() const noexcept { return ab_rms_matched_; }
    [[nodiscard]] float ab_attenuation_db() const noexcept { return ab_attenuation_db_; }

    void set_hardware_backend(const std::string& provider);
    [[nodiscard]] const std::string& hardware_backend() const noexcept { return hardware_backend_; }

    [[nodiscard]] QPushButton* ab_match_button() const noexcept { return ab_match_btn_; }
    [[nodiscard]] QLabel* hardware_badge() const noexcept { return hardware_badge_; }
    [[nodiscard]] QSlider* timeline_slider() const noexcept { return timeline_slider_; }

private:
    std::array<TrackControlState, MAX_STUDIO_TRACKS> tracks_{};
    std::array<QSlider*, MAX_STUDIO_TRACKS> gain_sliders_{};
    std::array<QPushButton*, MAX_STUDIO_TRACKS> mute_buttons_{};
    std::array<QPushButton*, MAX_STUDIO_TRACKS> solo_buttons_{};

    bool ab_rms_matched_{false};
    float ab_attenuation_db_{0.0f};
    std::string hardware_backend_{"CPU Baseline"};

    QPushButton* play_btn_{nullptr};
    QPushButton* pause_btn_{nullptr};
    QPushButton* stop_btn_{nullptr};
    QPushButton* ab_match_btn_{nullptr};
    QLabel* hardware_badge_{nullptr};
    QLabel* ab_status_label_{nullptr};
    QSlider* timeline_slider_{nullptr};
};

} // namespace avs::ui

