# Phase 1: Read-Only Codebase & Assumption Audit Report

**Date:** 2026-11-21  
**Project:** AI-Vocal-Studio (.NET 10 WPF to Native C++20 Cross-Platform Migration)  
**Status:** COMPLETE (Zero Source Files Modified)  
**Evidence Artifacts:**
- Environment & Tools Probe: `.evidence/phase-1-readonly-audit/audit.log`
- UI & Publishing Scout Report: `.evidence/phase-1-readonly-audit/scout_ui_audit.md`
- Audio, DSP & Storage Scout Report: `.evidence/phase-1-readonly-audit/scout_audio_audit.md`
- AI, Media & Models Scout Report: `.evidence/phase-1-readonly-audit/scout_ai_audit.md`

---

## 1. Executive Summary & Inventory Audit

The existing repository is a hybrid `.NET 10 WPF` Windows application coupled with a Python inference sub-process (`ai_vocal_engine`). The codebase consists of 171 source files partitioned across:
- `AI-Vocal-Studio.slnx` & `Directory.Packages.props`:
  - `src/AIVocalStudio.Core/`: Contracts, DTOs, embedded JSON policies (catalog, download, update, revision-lock), and inference wire models. Net10.0 class library with 0 external dependencies.
  - `src/AIVocalStudio.Infrastructure/`: Persistence (`Microsoft.Data.Sqlite` 10.0.14), Audio (`NAudio.Wasapi` 2.2.1), Logging (`Serilog` 4.4.0 + File JSONL sink), and Worker process management.
  - `src/AIVocalStudio.Desktop/`: WPF WinExe (`net10.0-windows`), 1440x920 dark-themed shell with 7 primary destinations, custom `WaveformView` Direct DrawingContext renderer, and 14 partial `MainViewModel` files.
  - `engine/ai_vocal_engine/`: Python runtime package running MDX-Net (ONNX) and Open-Unmix (PyTorch Zenodo bundle), NDJSON IPC wire protocol, and legacy media runner scripts.

---

## 2. Invariant & Contract Proofs (with Exact `file:line` Citations)

### 2.1 Audio & DSP Engine
1. **44.1 kHz Stereo Project Timeline:**
   - Sample rate strictly locked at `44,100 Hz`: [AudioMediaService.cs:12-13](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AudioMediaService.cs#L12-L13), [AlignedMixer.cs:25-27](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AlignedMixer.cs#L25-L27), [MixerProjectContracts.cs:37](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Core/MixerProjectContracts.cs#L37).
   - Maximum timeline duration capped at 30 minutes (`1,800 s` = `79,380,000` stereo frames): [AudioMediaService.cs:94-97](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AudioMediaService.cs#L94-L97), [mixer_projects.py:27](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/engine/ai_vocal_engine/mixer_projects.py#L27).
2. **`mix-f64-hardclip-v1` Deterministic Summation:**
   - Float64 double-precision accumulator across sorted track indices: [AlignedMixer.cs:55-78](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AlignedMixer.cs#L55-L78).
   - Symmetric hard-clipping clamp `[-1.0, 1.0]`: [AlignedMixer.cs:11, 23, 35](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AlignedMixer.cs#L11), [AudioExportService.cs:71, 76](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AudioExportService.cs#L71).
   - Target C++20 invariant: zero `-ffast-math` or associative FP reordering to guarantee bit-exact cross-platform parity between Windows x64 and macOS.
3. **17-Track Ceiling & 32 KiB Settings Budget:**
   - Track allocation strictly bounded between `1` and `17` tracks: [AlignedMixer.cs:23](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AlignedMixer.cs#L23), [MixerProjectContracts.cs:32](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Core/MixerProjectContracts.cs#L32), [persistence-schema.sql:33](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/persistence-schema.sql#L33).
   - Legacy mixer serialized settings payload constrained to `<= 32,768 bytes` in the `settings` table under `mixer.project.<id>`: [MixerProjectContracts.cs:25](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Core/MixerProjectContracts.cs#L25), [MixerProjectStore.cs:14, 24](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/MixerProjectStore.cs#L14).
4. **Transport Clock & Real-Time Audio Callback:**
   - Transport timing is derived exclusively from the hardware output device clock (`WasapiOut.GetPosition()` / `OutputWaveFormat`): [AudioTransport.cs:34-45](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AudioTransport.cs#L34-L45).
   - Lock-free single-producer single-consumer (SPSC) ring buffer (`FloatRing` with 32,768 sample capacity) guaranteeing zero allocations, zero mutex locks, and zero I/O on the real-time audio thread: [AudioTransport.cs:105, 170-193](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AudioTransport.cs#L105).
5. **Synchronized A/B RMS Attenuation Matching:**
   - Attenuation-only gain matching (`target_gain = min(1.0, reference_rms / audition_rms)`) with windowed and full-program RMS energy measurement: [StudioComparisonSource.cs:5-69](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/StudioComparisonSource.cs#L5-L69), [StudioEvaluationService.cs:30](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/StudioEvaluationService.cs#L30).
   - System invariant: strictly RMS energy attenuation matching; does not claim or compute EBU R128 LUFS integrated loudness.

### 2.2 Persistence & Database Migrations
1. **SQLite Schema Versions (v1–v4):**
   - Baseline schema (v1-v2): `settings`, `jobs`, `job_attempts`, `job_events`, `results`, `result_stems`, `model_references`, `recovery_records` with immutable job trigger: [persistence-schema.sql:1-54](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/persistence-schema.sql#L1-L54).
   - Migration v3: Additive column `runtime_identity_json`: [persistence-migration-3.sql:1-18](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/persistence-migration-3.sql#L1-L18).
   - Migration v4: Batch queuing system (`batch_configurations`, `batch_items`, `batch_spec_versions`, `batch_control`, `batch_queue_view`): [persistence-migration-4.sql:1-58](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/persistence-migration-4.sql#L1-L58).
2. **Pre-Migration Backup & Integrity Protocol:**
   - Online backup using `sqlite3_backup` to `<db>.backups/pre-v<current>-<uuid>.sqlite`: [StudioDatabase.cs:72-96](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/StudioDatabase.cs#L72-L96), [database.py:66-77](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/engine/ai_vocal_engine/database.py#L66-L77).
   - Pre/post validation: `PRAGMA quick_check == "ok"` and `PRAGMA foreign_key_check` (0 rows returned).
   - Verified SHA-256 digest computation recorded into `<backup>.json` before executing any additive migration scripts.
3. **Source Audio SHA-256 Immutability:**
   - Verified at initial ingest: [AudioMediaService.cs:38-39](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AudioMediaService.cs#L38-L39).
   - Re-verified immediately prior to export: [AudioExportService.cs:38-39](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/AudioExportService.cs#L38-L39).
   - Immutable SQL trigger preventing alterations to job source hashes: [persistence-schema.sql:11-12](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/persistence-schema.sql#L11-L12).

### 2.3 Timing, Lyrics & KaraokeProject Schema (Gap Analysis & Blueprint)
- **Legacy Limitation:** Neither `KaraokeProject` nor `LyricDocument` exists in the legacy v1–v4 SQLite schema; lyrics and subtitles were unrepresented.
- **Phase 4 Target Schema Design (`avs_storage`):**
  - Dedicated additive tables: `karaoke_projects`, `karaoke_project_tracks`, `lyric_documents`, `lyric_revisions`, `lyric_cues`, and `lyric_words`.
  - Stored completely outside the 32 KiB `settings` table limit.
  - Signed 64-bit microsecond intervals `[start_us, end_us)` with monotonic ordering `start_us < end_us`.
  - Non-destructive 3-layer revision structure:
    1. `raw_transcript`: Original immutable ASR output from `whisper.cpp`.
    2. `manually_corrected`: User-edited lyrics with preserved text diffs.
    3. `reviewed_sync`: Final calibrated timing markers.
  - Strict invariant: never synthesize fake uniform word timings; never overwrite manual corrections when re-running ASR.

### 2.4 AI Pipelines, Worker Protocol v2 & Subtitle Rendering
1. **Model Pipelines:**
   - **2-Stem MDX:** Legacy uses ONNX `UVR-MDX-NET-Inst_HQ_3.onnx` (66.7 MB, SHA-256 `317554b0...`) in [mdx_adapter.py:17-227](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/engine/ai_vocal_engine/mdx_adapter.py#L17-L227). Migrating to `mdx_2stem_vocal_v1.onnx` via native C++ ONNX Runtime C++ API.
   - **4-Stem UMX:** Legacy uses Python PyTorch Zenodo bundle `3370489` in [umx_adapter.py:1-175](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/engine/ai_vocal_engine/umx_adapter.py#L1-L175). Migrating to native `umx_4stem_studio_v1.onnx` in `avs_worker` with **zero** Python runtime dependencies.
   - **whisper.cpp ASR:** Target `ggml-whisper-base-v1.bin` (147.9 MB) executed via native `whisper.cpp` C++ API.
   - **Shared `libass` Subtitle Renderer:** Preview and video export share a single `avs_media::SubtitleRenderer` instance using pinned font `avs_pinned_subtitle_font_v1.ttf`.
2. **Worker Protocol v2 NDJSON:**
   - Framed UTF-8 lines `<= 65,536` bytes including `\n`: [WorkerSession.cs:78-120](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/src/AIVocalStudio.Infrastructure/WorkerSession.cs#L78-L120), [wire.py:5-33](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/engine/ai_vocal_engine/wire.py#L5-L33).
   - Strictly increasing `uint64_t request_id` with duplicate key rejection.
   - File references passed via verified filesystem paths rather than inline JSON payloads.
   - Subprocess tree lifecycle isolation: Windows Job Objects (`AssignProcessToJobObject`) vs macOS `posix_spawn` / `setpgid` / `killpg`.
3. **Auto-Download Model Manager (`avs_models`):**
   - Sealed manifest: [models/manifest.v1.json](file:///C:/Users/Administrator/source/repos/jakepanlilio2000/AI-Vocal-Studio/models/manifest.v1.json).
   - Native C++20 HTTP client supporting HTTP `Range` header for resumable downloads.
   - Staged to `.part` files in owned scratch directories; atomic promotion (`rename`) only after byte count and SHA-256 match sealed manifest. Fail closed on mismatch.
   - Verified local models run 100% offline with zero network requests.

### 2.5 YouTube Publishing & OAuth2 PKCE S256
- **Legacy Limitation:** Legacy codebase contains zero lines of YouTube or OAuth code (exports were exclusively local audio files).
- **Target Architecture (`avs_publish`):**
  - OAuth2 PKCE S256: 64-byte cryptographically secure random `code_verifier`, SHA-256 Base64URL `code_challenge`, system default browser via `QDesktopServices::openUrl`, ephemeral loopback listener `127.0.0.1:0`.
  - Secret Storage: Windows Credential Manager / per-user DPAPI on Windows; macOS Keychain Services (`Security.framework`) on macOS. Zero secrets stored in SQLite or plaintext.
  - YouTube Uploader Invariants:
    1. Mandatory default `privacyStatus = "private"`.
    2. Resumable upload session bound to exact export `.mp4` SHA-256 hash.
    3. Interrupted transfer reconciliation (`Content-Range: bytes */<length>`) before issuing duplicate inserts.

---

## 3. Abstraction Collapse & Clean Code Targets

To prevent blindly porting .NET bloat to C++20, the following over-engineered patterns will be collapsed:
1. **14-File Partial `MainViewModel`:**
   - Collapse into distinct, single-responsibility Qt controllers: `ProjectController`, `MixerController`, `ModelManagerController`, `LyricEditorController`, `BatchQueueController`.
2. **Redundant Progress Queues:**
   - Eliminate duplicated progress trackers (`_visibleSequences`, `_visibleTerminals`, `_batchProgress`) and replace with thread-safe direct Qt signal/slot notifications.
3. **Database Polling Timers:**
   - Replace 500ms database polling loops with SQLite commit hooks and deterministic worker completion events.
4. **Dead / Provisional Stubs:**
   - Collapse unqualified ensemble admission stubs and provisional preset names into clean, sealed configuration models.

---

## 4. macOS Porting Blocker & Mapping Matrix

| Subsystem | Windows x64 (Legacy/.NET) | macOS Target (Apple Silicon & Intel) | C++20 PAL Abstraction (`avs_pal`) |
| :--- | :--- | :--- | :--- |
| **Audio Transport** | `NAudio.Wasapi` (`WASAPI`) | `CoreAudio HAL` / `AudioUnit` | `avs_pal::AudioOutputDevice` (single clock source) |
| **Real-time Queue** | C# lock-free `FloatRing` | Lock-free C++20 `std::atomic` SPSC Ring Buffer | `avs_core::LockFreeRingBuffer<float>` |
| **Secret Storage** | Windows Credential Manager / DPAPI | macOS Keychain (`Security.framework`) | `avs_pal::SecureSecretStore` |
| **Process Cleanup** | Windows Job Objects (`JOBOBJECT_EXTENDED_LIMIT_INFORMATION`) | `posix_spawn` / `setpgid` / `killpg` | `avs_pal::WorkerProcessTree` |
| **Crypto Hashing** | .NET `System.Security.Cryptography` | Apple `CommonCrypto` (`CC_SHA256`) / `BCrypt` | `avs_pal::CryptoSha256` |
| **Filesystem Paths** | Backslash `\`, drive letters, `MAX_PATH` | POSIX `/`, `PATH_MAX` | `std::filesystem::path` (UTF-8) |
| **Model Directories**| `%LOCALAPPDATA%\AI-Vocal-Studio\models` | `~/Library/Application Support/AI-Vocal-Studio/models` | `avs_pal::GetPlatformModelDirectory()` |
| **GUI Framework** | WPF XAML / Direct DrawingContext | Qt 6.8+ Widgets (`QWidget`, `QPainter`, `QPixmap`) | `avs_ui` (cross-platform Qt 6) |
| **Hardware Accel** | DirectML, CUDA, NVENC, AMF | CoreML, Metal, VideoToolbox | 100% CPU Baseline, isolated GPU EPs in `avs_worker` |

---

## 5. Zero-Mutation Verification & Tooling Status

- **Git Status:** Clean (`git status --porcelain` verified zero modifications to existing `.cs`, `.xaml`, `.py`, `.json`, or solution files).
- **Installed Toolchains on Host Machine:**
  - MSVC `14.51.36231` (Hostx64/x64) supporting full C++20 features.
  - CMake `4.3.1-msvc1` (`C:\Program Files\Microsoft Visual Studio\18\Enterprise\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe`).
  - .NET SDK `10.0.403` (Windows Desktop App runtime `10.0.14`).
  - Git `2.56.1.windows.1`.
- **Phase 1 Audit Verdict:** `PASS`.

