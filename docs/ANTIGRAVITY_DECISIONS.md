# AI-Vocal-Studio — Architectural Decision Records (ADRs)

---

## ADR-000: Governance & Single-Step Execution Discipline
- **Status:** Accepted
- **Context:** Migrating an active `.NET 10 WPF` karaoke/vocal studio to native C++20 across Windows x64 and macOS requires strict preservation of audio, timing, persistence, and worker contracts without regression.
- **Decision:** Enforce single-step phase/audit isolation via `AGENTS.md`, domain skills in `.agents/skills/`, bounded `ponytail` + `TokenEconomizer` + `headroom` reads, anti-hang timeouts, and deterministic checkpointing in `.agents/session-backup/`.
- **Consequences:** Every subsystem is built and audited independently with reproducible evidence in `.evidence/`.

---

## ADR-001: Native C++20, CMake & Qt 6 Widgets Architecture (Retiring .NET 10 WPF & Python)
- **Status:** Accepted
- **Context:** The legacy implementation relies on `.NET 10 WPF` (Windows-only) and a Python runtime sub-process (`ai_vocal_engine`), preventing macOS support and introducing heavy runtime dependencies.
- **Decision:** Migrate entirely to native C++20 using CMake (`>= 3.25`) and Qt 6.8+ Widgets (`avs_ui`). Eliminate all Python, .NET, Node.js, and embedded browser runtime bridges.
- **Consequences:** Provides a single, unified codebase that builds natively for Windows x64 and macOS (Apple Silicon `arm64` and Intel `x86_64`) with minimal memory footprint and zero external runtime installations required by end users.

---

## ADR-002: Platform Abstraction Layer (PAL) Boundaries
- **Status:** Accepted
- **Context:** Windows and macOS handle audio I/O, credential storage, and subprocess lifecycle using completely distinct OS-level APIs (`WASAPI` vs `CoreAudio`, `CredMan`/`DPAPI` vs `Keychain`, Windows Job Objects vs `posix_spawn`/`killpg`).
- **Decision:** Introduce `avs_pal` as a strict abstraction barrier between platform-agnostic domain code (`avs_core`, `avs_storage`, `avs_models`, `avs_media`) and OS APIs:
  - Audio: `WasapiTransport` (Windows) vs `CoreAudioTransport` (macOS), feeding a lock-free `std::atomic` SPSC ring buffer.
  - Secrets: `WinCredStore` (Windows) vs `MacKeychainStore` (macOS).
  - Process Tree: `WinJobSupervisor` (Windows) vs `PosixGroupSupervisor` (macOS).
- **Consequences:** Platform-specific headers (`windows.h`, `CoreAudio.h`, `Security.h`) are strictly quarantined within `avs_pal`. All domain logic remains 100% portable C++20.

---

## ADR-003: Native Resumable HTTPS Model Manager with Sealed SHA-256 Manifest
- **Status:** Accepted
- **Context:** Legacy model discovery relies on Python scripts, loose JSON files, and unverified local model caches, risking corrupt models and runtime conversion failures.
- **Decision:** Implement native C++20 auto-download model manager (`avs_models`) governed by a sealed manifest (`models/manifest.v1.json`). Downloads stream to `.part` staging files with HTTP `Range` resume support and fail-closed SHA-256 digest validation before atomic promotion. Verified local models run completely offline.
- **Consequences:** Eliminates runtime model conversion, prevents corrupted model executions, and enables deterministic offline performance.

---

## ADR-004: Out-of-Process Worker Architecture for GPU Isolation & CPU Baseline
- **Status:** Accepted
- **Context:** Loading GPU inference runtimes (DirectML, CUDA, CoreML) directly into the UI process risks UI thread freezes, GPU driver crashes, and cross-platform instability.
- **Decision:** Isolate heavy AI inference (ONNX Runtime for MDX/UMX, `whisper.cpp` for ASR) inside a standalone worker binary (`avs_worker`) communicating via Worker Protocol v2 NDJSON (`<= 65,536` bytes/line) over standard streams. Enforce a 100% independent CPU baseline that requires no hardware acceleration packs.
- **Consequences:** Host UI remains responsive at all times; GPU driver faults do not crash the studio UI; CPU execution is always guaranteed on any standard Windows or macOS machine.

---

## ADR-005: Shared Subtitle Rendering Engine (`libass` + Pinned Fonts)
- **Status:** Accepted
- **Context:** Rendering subtitles differently during real-time preview versus offline video export leads to layout discrepancies, font clipping, and timing drift.
- **Decision:** Enforce a single shared subtitle compilation engine in `avs_media` backed by `libass` and a sealed pinned font package (`avs_pinned_subtitle_font_v1.ttf`). The identical renderer is used for OpenGL/Qt preview canvases and FFmpeg video export.
- **Consequences:** Guarantees pixel-accurate and timing-accurate preview-to-export parity across both Windows and macOS.

---

## ADR-006: Cross-Platform Packaging, Legacy .NET Retirement & YouTube PKCE Publishing
- **Status:** Accepted
- **Context:** Migrating from `.NET 10 WPF` and Python subprocesses to native C++20 requires retiring obsolete C# project files, configuring cross-platform CPack installers, and establishing secure YouTube publishing.
- **Decision:** Remove all legacy `.csproj`, `.sln`, `.xaml`, and `.cs` files after full feature and contract parity is verified in C++20. Configure CMake CPack for Windows x64 (NSIS + ZIP) and macOS (App Bundle + DragNDrop DMG). Implement YouTube OAuth2 PKCE S256 with system default browser launch, ephemeral loopback redirect listener (`127.0.0.1:0`), OS Secret Store credential persistence (`CredMan`/`Keychain`), and strict `privacyStatus="private"` default.
- **Consequences:** The repository contains zero .NET, Python, or embedded browser runtime bridges. Shipped installers are fully self-contained with offline model management and CPU baseline execution.
