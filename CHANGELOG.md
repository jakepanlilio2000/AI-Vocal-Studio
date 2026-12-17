# Changelog — AI-Vocal-Studio

All notable changes to AI-Vocal-Studio are documented in this file.

## [2.0.0] — Native C++20 Cross-Platform Migration Release

### Architecture & Runtime
- **Retired .NET 10 WPF & Python Engine:** Replaced legacy Windows-only WPF UI and supervised Python worker with 100% native C++20, CMake, and Qt 6 Widgets across Windows x64 and macOS (Apple Silicon `arm64` & Intel `x86_64`).
- **Zero Runtime Bridges:** Completely eliminated Python, .NET, Node.js, and embedded browser runtime dependencies.
- **Platform Abstraction Layer (`avs_pal`):** Quarantined OS-specific APIs behind clean C++20 boundaries:
  - Audio: Native `WASAPI` on Windows; native `CoreAudio` (`AudioUnit`) on macOS.
  - Process Tree: Windows Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) on Windows; `posix_spawn` with process group `killpg` on macOS.
  - Secret Storage: Windows Credential Manager / DPAPI on Windows; macOS Keychain Services on macOS.
  - Cryptography: Windows CNG (`BCrypt`) on Windows; `CommonCrypto` on macOS.

### Audio & Mixing
- **Deterministic DSP Timeline:** Enforced 44.1 kHz stereo timeline with `mix-f64-hardclip-v1` float64 summation, 17-track cap, and ~30-minute frame limit (`79,380,000` frames).
- **Synchronized A/B RMS Energy Matching:** Attenuates louder signal to `<= 0.05 dB` RMS delta with `gain <= 1.0` without claiming LUFS normalization.
- **Single Transport Clock:** Real-time safe lock-free SPSC ring buffer driven directly by hardware device clock (WASAPI/CoreAudio) with zero audio-thread memory allocations.

### Storage & Persistence
- **Additive SQLite Migrations:** Integrated SQLite 3.46.1 amalgamation with automatic pre-migration online backups verified by `PRAGMA integrity_check` and SHA-256 digests.
- **Legacy Settings Isolation:** Isolated `KaraokeProject` and `LyricDocument` schemas outside the 32 KiB mixer settings budget.
- **Non-Destructive Lyric Revision Ledgers:** Maintained independent revisions (`raw_transcript`, `manually_corrected`, `reviewed_sync`) with signed 64-bit microsecond intervals `[start_us, end_us)` and stable cue IDs. ASR reruns never overwrite manual corrections.

### AI Inference & Media Subsystems
- **Auto-Download Model Manager (`avs_models`):** Governed by sealed manifest (`models/manifest.v1.json`). Supports resumable HTTPS downloads, atomic `.part` staging, and SHA-256 validation. Verified models run completely offline.
- **Out-of-Process Inference Worker (`avs_worker`):** Isolated ONNX Runtime (MDX 2-stem, UMX 4-stem) and `whisper.cpp` ASR behind Worker Protocol v2 NDJSON (`<= 65,536` bytes/line) with strict GPU capability isolation. CPU baseline execution guaranteed.
- **Shared Subtitle Engine (`avs_media`):** Unified `libass` compiler, styles, and pinned fonts (`avs_pinned_subtitle_font_v1.ttf`), guaranteeing bit-exact pixel parity between live preview and MP4 video export.

### Publishing & Security
- **YouTube OAuth2 PKCE S256 (`avs_publish`):** System browser authentication with ephemeral loopback callback listener (`127.0.0.1:0`). Zero embedded browser usage.
- **Secure Secret Persistence:** Quarantined OAuth refresh tokens and resumable session URIs to OS Secret Store. Zero tokens in SQLite, config files, or logs.
- **Upload Safety Invariants:** Enforced `privacyStatus="private"` default, export MP4 SHA-256 hash binding, and interrupted transfer reconciliation (`Content-Range: bytes */<total>`) prior to new inserts.

### Packaging
- **Cross-Platform Installers:** Configured CMake CPack for Windows x64 (NSIS installer + ZIP bundle) and macOS (.app bundle + DragNDrop DMG).

