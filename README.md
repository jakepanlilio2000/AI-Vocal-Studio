# AI Vocal Studio

A native C++20 cross-platform audio workspace for vocal separation, multi-stem processing, synchronized mixing, subtitle editing, and YouTube publishing.

Built with C++20, CMake (`>= 3.25`), Qt 6 Widgets, SQLite 3, ONNX Runtime, `whisper.cpp`, `libass`, and FFmpeg. Runs natively on **Windows x64** and **macOS** (Apple Silicon `arm64` and Intel `x86_64`) with **zero** Python, .NET, Node.js, or embedded browser runtime bridges.

---

## Architectural Highlights

- **100% Native C++20:** Eliminates external runtime interpreters. Clean single-responsibility units compiled under strict warnings (`/W4 /WX` on MSVC, `-Wall -Wextra -Werror` on Clang).
- **Independent CPU Baseline:** 2-stem MDX separation, 4-stem UMX separation, `whisper.cpp` speech recognition, and `libass` + `libx264` video export run out of the box on standard CPUs with zero hardware acceleration packs required.
- **Hardware Isolation:** Heavy GPU execution providers (DirectML, CUDA, CoreML, Metal) run strictly out-of-process in `avs_worker` under OS process tree supervisor (Windows Job Objects / macOS `posix_spawn` + `killpg`). The host studio UI remains lightweight, responsive, and crash-resilient.
- **Single Device-Derived Transport Clock:** Real-time safe audio rendering driven by native `WASAPI` (Windows) or `CoreAudio` (macOS) via lock-free atomic SPSC ring buffer. Zero heap allocations or mutexes on the audio thread.
- **Deterministic 44.1 kHz Timeline:** Double-precision `mix-f64-hardclip-v1` summation across 17 studio tracks (~30-minute frame limit: `79,380,000` frames) with synchronized A/B RMS Attenuation Matching (`gain <= 1.0`, RMS delta `<= 0.05 dB`, no LUFS claim).
- **Sealed HTTPS Model Manager:** Native resumable HTTPS downloads from versioned manifest (`models/manifest.v1.json`) with HTTP `Range` resume, atomic `.part` staging, and SHA-256 digest validation. Local verified models execute completely offline with zero network calls.
- **Non-Destructive Lyric Revisions:** Microsecond intervals `[start_us, end_us)` with stable IDs. Preserves distinct layers: `raw_transcript`, `manually_corrected`, and `reviewed_sync`. Re-running ASR never overwrites manual edits.
- **Shared Subtitle Renderer:** Studio preview and MP4 export call the exact same `SubtitleRenderer` instance (`libass` compiler and pinned fonts), guaranteeing bit-exact RGBA pixel parity.
- **System-Browser YouTube OAuth2 PKCE:** Uses system default browser + PKCE S256 + ephemeral loopback listener (`127.0.0.1:0`). Refresh tokens and resumable upload sessions are stored exclusively in OS Secret Store (`CredMan`/`Keychain`)—never in SQLite or plaintext JSON. Always defaults `privacyStatus` to `"private"`.

---

## Subsystem Architecture

```
AI-Vocal-Studio (Native C++20)
├── src/core/      - Pure C++20 domain types, TimeSpan/TimeInterval, SHA-256, AtomicFile, NDJSON v2
├── src/pal/       - Platform Abstraction Layer (WASAPI/CoreAudio, CredMan/Keychain, JobObject/killpg)
├── src/storage/   - SQLite 3.46.1, pre-migration online backups, lyric revision ledgers
├── src/models/    - Manifest v1 validation, resumable HTTPS downloader, offline cache manager
├── src/audio/     - mix-f64-hardclip DSP accumulator, A/B RMS matcher, WASAPI/CoreAudio transport
├── src/worker/    - Out-of-process AI worker (avs_worker), Worker Protocol v2, ONNX + whisper.cpp
├── src/media/     - Shared libass SubtitleRenderer, atomic MP4 VideoExporter with SHA-256 receipt
├── src/publish/   - OAuth2 PKCE S256, loopback server, resumable YouTube uploader (private default)
└── src/ui/        - Native Qt 6 Widgets studio window, 17-track mixer, lyric editor, model dialogs
```

---

## Building and Testing

### Prerequisites
- **Compiler:** C++20 compliant compiler (MSVC `v143+` / Visual Studio 2022+ on Windows x64; Apple Clang on macOS).
- **Build System:** CMake `>= 3.25` and Ninja (or MSBuild / Xcode).
- **Libraries:** SQLite 3.46.1 (vendored amalgamation included in `vendor/sqlite3/`), Qt 6.8+ Widgets (optional headless fallback included).

### Windows x64
```powershell
# Configure
cmake -B build -S .

# Build Release targets
cmake --build build --config Release

# Run Full Test Suite (9 suites, 66 tests)
ctest --test-dir build -C Release --output-on-failure
```

### macOS (Apple Silicon & Intel)
```bash
# Configure
cmake -B build -S . -DCMAKE_BUILD_TYPE=Release

# Build
cmake --build build

# Test
ctest --test-dir build --output-on-failure

# Package DMG Bundle
cpack -G DragNDrop
```

---

## License

This project is licensed under the Mozilla Public License, Version 2.0 (MPL-2.0). See [LICENSE](LICENSE) for details.
