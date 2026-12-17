# AI-Vocal-Studio — C++20 Cross-Platform Architecture & Migration Blueprint

**Document Version:** 1.0.0  
**Target Specification:** Native C++20, CMake (>= 3.25), Qt 6 Widgets, SQLite3, ONNX Runtime, whisper.cpp, libass, FFmpeg  
**Target Platforms:** Windows x64 (MSVC v143+ / Clang-cl) & macOS (Apple Silicon arm64 + Intel x86_64, Apple Clang)  
**Governance Invariant:** Zero Python / .NET / Node.js / embedded browser runtime bridges; 100% independent CPU baseline.

---

## 1. Repository & CMake Target Topology

The native C++20 system is partitioned into eight modular, single-responsibility CMake targets. Circular dependencies are strictly forbidden. UI and OS headers are prohibited from domain libraries.

```mermaid
graph TD
    UI[avs_ui: AI-Vocal-Studio App] --> Core[avs_core]
    UI --> PAL[avs_pal]
    UI --> Storage[avs_storage]
    UI --> Models[avs_models]
    UI --> Media[avs_media]
    
    Media --> Core
    Media --> PAL
    
    Models --> Core
    Models --> PAL
    
    Storage --> Core
    Storage --> PAL
    
    Worker[avs_worker: AI Subprocess] --> Core
    Worker --> PAL
    
    PAL --> Core
```

### 1.1 `avs_core` (Static Library)
- **Role:** Pure domain logic, memory models, deterministic audio math, and protocol codecs.
- **Constraints:** Zero OS-specific headers (`windows.h`, `CoreAudio.h`), zero Qt headers, zero file I/O or network dependencies.
- **Key Components:**
  - `TimeSpan` & `TimeInterval`: Signed 64-bit microsecond intervals `[start_us, end_us)` with strict `start_us < end_us` invariant.
  - `AudioMixer`: Deterministic `mix-f64-hardclip-v1` accumulator (double-precision accumulation across ascending track indices with symmetric `[-1.0, 1.0]` clamp, compiled without `-ffast-math`).
  - `RmsEvaluator`: Synchronized A/B RMS energy attenuation matching (`target_gain = min(1.0, ref_rms / aud_rms)`).
  - `NdjsonCodec`: Worker Protocol v2 serializer/deserializer enforcing `<=` 65,536 bytes/line, monotonic request IDs, and duplicate key rejection.
  - `CryptoDigest`: Pure interface for SHA-256 byte digest comparison.
  - `ManifestParser`: Sealed model manifest descriptor parser (`models/manifest.v1.json`).

### 1.2 `avs_pal` (Static Library)
- **Role:** Platform Abstraction Layer isolating all platform-coupled OS APIs between Windows x64 and macOS (`arm64` + `x86_64`).
- **Sub-Modules:**
  - **Audio Transport (`avs_pal::AudioTransport`):**
    - Windows: `WasapiTransport` using `WASAPI` render client in shared/exclusive mode, device clock derived via `IAudioClock::GetPosition()`.
    - macOS: `CoreAudioTransport` using `AudioUnit` / `CoreAudio HAL` output callback, device clock derived via `AudioTimeStamp::mSampleTime`.
    - Real-Time Queue: Lock-free `std::atomic` SPSC `FloatRingBuffer<float>` (32,768 stereo frames) ensuring zero allocations, zero mutexes, zero syscalls in the audio callback.
  - **Secure Secret Store (`avs_pal::SecretStore`):**
    - Windows: `WinCredStore` using Windows Credential Manager (`CredReadW` / `CredWriteW`) and DPAPI (`CryptProtectData`).
    - macOS: `MacKeychainStore` using Apple `Security.framework` (`SecItemAdd`, `SecItemCopyMatching`).
    - Zero secrets stored in SQLite or plaintext files.
  - **Process Tree Supervisor (`avs_pal::ProcessSupervisor`):**
    - Windows: `WinJobSupervisor` using Windows Job Objects (`CreateJobObject`, `SetInformationJobObject` with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, `AssignProcessToJobObject`).
    - macOS: `PosixGroupSupervisor` using `posix_spawn`, `setpgid`, and `killpg(SIGKILL)` on exit.
  - **App Storage & Cache Paths (`avs_pal::Paths`):**
    - Windows: `%LOCALAPPDATA%\AI-Vocal-Studio` (models, databases, scratch).
    - macOS: `~/Library/Application Support/AI-Vocal-Studio`.
  - **Hardware Capability & Qualification (`avs_pal::Hardware`):**
    - Probes DirectML, CUDA, CoreML, Metal, NVENC, AMF, VideoToolbox.
    - Qualification isolation: Probing never blocks the UI; worker falls back to `CpuBaselineProvider` if hardware is unqualified.

### 1.3 `avs_storage` (Static Library)
- **Role:** Durable SQLite3 storage, additive schema migrations, and project persistence.
- **Key Components:**
  - `Database`: SQLite3 connection manager with WAL mode (`PRAGMA journal_mode=WAL`), foreign key enforcement (`PRAGMA foreign_keys=ON`), and integrity checks (`PRAGMA quick_check`).
  - `BackupRunner`: Verified pre-migration backup via `sqlite3_backup` to `<db>.backups/pre-v<current>-<uuid>.sqlite` with verified SHA-256 calculation before executing DDL.
  - `MigrationManager`: Additive migration runner applying v1 through v5 schemas deterministically.
  - `KaraokeRepository`: Manages `KaraokeProject` and `LyricDocument` relational tables completely isolated from the legacy 32 KiB `settings` table.
  - `Publisher`: Atomic no-replace file publication with durable disk sync (`FlushFileBuffers` / `fsync`).

### 1.4 `avs_models` (Static Library)
- **Role:** Resumable native HTTPS auto-download model manager.
- **Key Components:**
  - `ModelManager`: Resolves model status against sealed `models/manifest.v1.json`.
  - `HttpDownloader`: Native C++ resumable HTTPS client with HTTP `Range` header support.
  - `AtomicStaging`: Downloads to `.part` files in an owned scratch directory; verifies exact byte length and SHA-256 before atomic promotion to platform model directory.
  - `OfflineMode`: Completely bypasses network requests when all required models match verified on-disk hashes.

### 1.5 `avs_media` (Static Library)
- **Role:** Shared subtitle rendering engine and FFmpeg pipeline manager.
- **Key Components:**
  - `SubtitleRenderer`: Shared `libass` compiler with pinned font resolver (`avs_pinned_subtitle_font_v1.ttf`). Shared identically between real-time studio preview and video export.
  - `FfmpegPipeline`: Audio and video muxing/encoding pipelines using `libavformat`, `libavcodec`, `libswresample`, `libswscale`, and `libavfilter` (or bounded CLI under PAL supervisor).

### 1.6 `avs_worker` (Executable)
- **Role:** Standalone out-of-process AI inference worker process.
- **Constraints:** Executed as an isolated child process managed by `avs_pal::ProcessSupervisor`. Zero Qt dependency; communicates via stdin/stdout speaking Worker Protocol v2 NDJSON.
- **Engines:**
  - `MdxInference`: ONNX Runtime C++ API running 2-stem MDX (`mdx_2stem_vocal_v1.onnx`).
  - `UmxInference`: ONNX Runtime C++ API running 4-stem UMX (`umx_4stem_studio_v1.onnx`).
  - `WhisperInference`: Native `whisper.cpp` C++ engine running GGML ASR (`ggml-whisper-base-v1.bin`) producing word-level `[start_us, end_us)` intervals.
  - Execution guarantee: 100% CPU baseline always available; optional GPU execution providers isolated from UI.

### 1.7 `avs_ui` (`AI-Vocal-Studio` Executable)
- **Role:** Cross-platform desktop application built on Qt 6.8+ Widgets.
- **Key Components:**
  - `StudioWindow`: Main application shell with navigation sidebar and workspace container.
  - `TimelineCanvas`: Waveform drawing widget using `QWidget::paintEvent`, `QPainter`, and cached `QPixmap` buckets (replacing WPF `WaveformView`).
  - `MixerWorkspace`: 17-track DSP mixer UI with faders (0–4x gain), peak meters, clipping indicators, and A/B RMS auditioning.
  - `LyricEditor`: 3-layer non-destructive subtitle synchronization canvas.
  - `ModelManagerDialog`: Downloader UI with progress bars, pause/resume, and SHA-256 validation badges.
  - `YouTubePublishDialog`: OAuth2 PKCE login, metadata editor (default `privacyStatus="private"`), verified export SHA-256 badge, and resumable uploader.

---

## 2. Dependency Version Pinning Table

| Component | Pinned Version | Windows x64 Integration | macOS Integration | Rationale |
| :--- | :--- | :--- | :--- | :--- |
| **C++ Standard** | C++20 | MSVC v143+ (`/std:c++20`) | Apple Clang (`-std=c++20`) | Concepts, ranges, `<chrono>`, `<format>`, `<span`> |
| **Qt Framework** | Qt 6.8+ | `find_package(Qt6 COMPONENTS Widgets Network)` | Homebrew / Official Qt 6.8+ SDK | Native widgets, zero embedded browser engine |
| **SQLite3** | 3.46.1+ | Amalgamation (`sqlite3.c`/`.h`) or vcpkg | Amalgamation or system libsqlite3 | WAL mode, online backup API, quick_check |
| **ONNX Runtime** | 1.20.1+ | Official native NuGet / vcpkg (`onnxruntime`) | Official tgz release (`libonnxruntime.dylib`) | CPU baseline + DirectML/CoreML providers |
| **whisper.cpp** | 1.7.4+ | CMake `FetchContent` / static library | CMake `FetchContent` / static library | Native C++ GGML speech recognition |
| **libass** | 0.17.3+ | vcpkg / CMake submodule (`libass`) | Homebrew / CMake (`libass`) | Pinned subtitle styling and layout parity |
| **FreeType / HarfBuzz** | 2.13+ / 9.0+ | vcpkg dependencies for libass | System / Homebrew dependencies | Pinned font rasterization and shaping |
| **FFmpeg** | 7.1+ | Pinned shared binaries / vcpkg `ffmpeg` | Pinned bottles / vcpkg `ffmpeg` | Audio/video encoding and muxing |
| **nlohmann/json** | 3.11.3 | Single-header / `FetchContent` | Single-header / `FetchContent` | Configured with duplicate-key rejection hook |
| **Crypto SHA-256** | OS Native | Windows `BCrypt` (`BCryptCreateHash`) | Apple `CommonCrypto` (`CC_SHA256`) | Zero third-party crypto bloat, FIPS certified |
| **Testing** | GoogleTest 1.15.0 | CMake `FetchContent` (`googletest`) | CMake `FetchContent` (`googletest`) | Unit and integration test suites |

---

## 3. Sealed Model Manifest Schema (`models/manifest.v1.json`)

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "AIVocalStudioModelManifest",
  "type": "object",
  "required": ["schema_version", "manifest_id", "sealed", "models"],
  "properties": {
    "schema_version": { "type": "integer", "enum": [1] },
    "manifest_id": { "type": "string" },
    "sealed": { "type": "boolean", "enum": [true] },
    "models": {
      "type": "array",
      "items": {
        "type": "object",
        "required": [
          "model_id", "display_name", "category", "version",
          "filename", "expected_bytes", "sha256", "urls",
          "required_for_cpu_baseline"
        ],
        "properties": {
          "model_id": { "type": "string" },
          "display_name": { "type": "string" },
          "category": { "type": "string", "enum": ["separation_2stem", "separation_4stem", "asr_whisper", "pinned_font"] },
          "version": { "type": "string" },
          "filename": { "type": "string" },
          "expected_bytes": { "type": "integer", "minimum": 1 },
          "sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
          "urls": { "type": "array", "items": { "type": "string", "format": "uri" }, "minItems": 1 },
          "required_for_cpu_baseline": { "type": "boolean" }
        }
      }
    }
  }
}
```

---

## 4. Phase-by-Phase Execution & Verification Matrix

| Phase | Deliverables | Unit / Integration Tests | Windows x64 Verification | macOS Verification |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 3: CMake Scaffold & PAL** | Root `CMakeLists.txt`, `avs_core`, `avs_pal` (`WasapiTransport`, `CoreAudioTransport`, `WinJob`, `PosixGroup`, `WinCred`, `MacKeychain`) | `test_core_math`, `test_pal_paths`, `test_pal_secrets` | MSVC compile (`cl /std:c++20`), `ctest` PASS | Cross-compile / compile clean, PAL headers validated |
| **Audit Gate 3** | Build audit, compiler warnings, static analysis | Clean build with zero warnings (`/W4 /WX`) | Evidence logs in `.evidence/audit-gate-3/` | Review and code compliance PASS |
| **Phase 4: SQLite Persistence** | `avs_storage`, v1–v5 additive migrations, `KaraokeProject` & `LyricDocument` schemas, backup engine | `test_storage_backup`, `test_storage_migrations`, `test_storage_bounds` | Real SQLite online backup, quick_check PASS | Real SQLite online backup, quick_check PASS |
| **Audit Gate 4** | Database resilience, 32 KiB boundary checks | Verify legacy boundary enforcement & schema sanity | Evidence logs in `.evidence/audit-gate-4/` | Review and schema verification PASS |
| **Phase 5: Auto-Download Model Manager** | `avs_models`, HTTP Range resume state machine, `.part` staging, sealed manifest validator | `test_models_manifest`, `test_models_sha256`, `test_models_resume` | Test download mock, byte & SHA-256 match, offline cache PASS | Offline cache resolution PASS |
| **Audit Gate 5** | Model manager security & fail-closed tests | Corrupt `.part` quarantine test, hash mismatch rejection | Evidence logs in `.evidence/audit-gate-5/` | Review and hash verification PASS |
| **Phase 6: Audio & DSP Engine** | 44.1 kHz stereo timeline, `mix-f64-hardclip-v1`, transport clock, lock-free ring buffer, A/B RMS matcher | `test_audio_mixer_deterministic`, `test_rms_matching`, `test_ring_buffer_threadsafe` | Bit-exact mix accumulation verification, device clock sync PASS | Bit-exact mix accumulation verification, device clock sync PASS |
| **Audit Gate 6** | Real-time audio safety audit | Zero alloc/lock in audio callback, 17-track summation PASS | Evidence logs in `.evidence/audit-gate-6/` | Review and real-time safety PASS |
| **Phase 7: AI Workers & Shared libass** | `avs_worker` (MDX, UMX, whisper.cpp), `avs_media` (`libass` + pinned font + FFmpeg) | `test_worker_ndjson`, `test_libass_renderer`, `test_whisper_timing` | Out-of-process NDJSON v2, CPU baseline verified PASS | Out-of-process NDJSON v2, CPU baseline verified PASS |
| **Audit Gate 7** | Worker process tree isolation & font styling | Job Object cleanup test, subtitle preview/export hash parity PASS | Evidence logs in `.evidence/audit-gate-7/` | Review and process isolation PASS |
| **Phase 8: Qt 6 UI & YouTube PKCE** | `avs_ui` (Qt 6 studio, waveform canvas, mixer faders, lyric editor, YouTube OAuth2 PKCE) | `test_oauth_pkce_challenge`, `test_export_hash_binding` | UI launch, PKCE S256 verification, private default PASS | UI launch, PKCE S256 verification, private default PASS |
| **Audit Gate 8** | Publishing security & UI usability | Secret store credential test, export hash binding PASS | Evidence logs in `.evidence/audit-gate-8/` | Review and security audit PASS |
| **Phase 9: Packaging & Release** | CPack installers (Windows NSIS/MSI, macOS `.app` bundle & `.dmg`), legacy `.NET` cleanup | Package installation tests, offline standalone launch test | Windows installer build & smoke test PASS | macOS `.app`/`.dmg` packaging rules verified |

