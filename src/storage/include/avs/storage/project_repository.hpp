#pragma once

#include "avs/storage/sqlite_store.hpp"
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace avs::storage {

constexpr size_t MAX_LEGACY_SETTINGS_BYTES = 32768; // 32 KiB
constexpr size_t MAX_MIXER_TRACKS = 17;
constexpr int64_t MAX_TIMELINE_FRAMES = 79380000; // 30 minutes at 44.1 kHz

struct ProjectTrack {
    std::string track_id;
    std::string project_id;
    std::string name;
    double gain{1.0};
    double pan{0.0};
    bool mute{false};
    bool solo{false};
    std::string audio_file_path;
    std::string audio_sha256;
};

struct KaraokeProject {
    std::string project_id;
    std::string title;
    std::string source_audio_path;
    std::string source_audio_sha256;
    uint64_t source_audio_bytes{0};
    int32_t sample_rate{44100};
    int32_t channels{2};
    std::string created_at;
    std::string updated_at;
    std::vector<ProjectTrack> tracks;
};

class ProjectRepository {
public:
    explicit ProjectRepository(SqliteStore& store);

    void initialize_tables();

    void create_project(const KaraokeProject& project);
    [[nodiscard]] std::optional<KaraokeProject> get_project(const std::string& project_id);

    // Source SHA-256 Immutability Check
    [[nodiscard]] bool verify_source_audio(const std::string& project_id, const std::filesystem::path& current_file_path);

    // Legacy Settings Budget (<= 32,768 bytes, 1-17 tracks)
    void save_legacy_mixer_settings(const std::string& project_id, const std::string& settings_json, size_t track_count);
    [[nodiscard]] std::optional<std::string> get_legacy_mixer_settings(const std::string& project_id);

private:
    SqliteStore& store_;
};

} // namespace avs::storage

