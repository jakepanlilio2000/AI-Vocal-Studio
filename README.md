<p align="center">
  <img src="assets/readme/banner.svg" alt="AI Vocal Studio — a local audio separation workspace" width="1200">
</p>

# AI Vocal Studio

A Windows audio workspace for local vocal separation, four-stem processing and synchronized mixing. Built with C# / WPF and supervised Python inference, with exact model identities, protected source files and recoverable jobs.

<p>
  <img src="assets/readme/technologies.svg" alt="Windows x64 · .NET 10 · Python 3.11 / 3.12 / 3.13" width="510">
</p>

## A look inside

<table>
  <tr>
    <td><img src="assets/readme/vocal-remover.png" alt="Vocal Remover showing a real two-stem result"><br><strong>Vocal Remover</strong> — verified stems and processing details.</td>
    <td><img src="assets/readme/model-manager.png" alt="Model Manager showing the approved model revisions"><br><strong>Model Manager</strong> — exact revisions, integrity and storage.</td>
  </tr>
  <tr>
    <td><img src="assets/readme/studio.png" alt="Multi-Stem Studio with genuine model outputs and waveforms"><br><strong>Multi-Stem Studio</strong> — shared playback, waveforms and mixing.</td>
    <td><img src="assets/readme/batch.png" alt="Batch Processing showing actual completed jobs"><br><strong>Batch Processing</strong> — persistent jobs, attempts and progress.</td>
  </tr>
</table>

Screenshots show the actual WPF application using original demonstration audio. Separation quality depends on the recording and model; numeric integrity checks do not establish perceptual quality.

## Key features

- **Two-stem and four-stem separation:** approved MDX-Net and UMX-HQ checkpoints, with declared model-specific outputs.
- **A persistent workflow:** sequential batches, searchable History, explicit retry, crash reconciliation and exact model references.
- **An integrated Studio:** real stereo waveforms, one playback clock, synchronized gain/mute/solo, saved projects and verified custom mix exports.
- **Exact presets and comparisons:** immutable processing snapshots and synchronized A/B with optional RMS attenuation matching.
- **Transparent processing:** measured stage units when available, separate native/controller observations and diagnostic stall warnings. Unknown progress and ETA remain indeterminate.
- **Source protection:** read-only originals, SHA256 verification, unique output directories and no-replace publication after validation.
- **Local inference:** installed models and media tools process audio on the computer. Downloads are explicit Model Manager operations.

Ensemble component proposals can be saved and validated; ensemble processing is not admitted. No unreviewed model, fabricated stem or automatic model substitution is enabled.

## Supported models and hardware

| Model / exact revision | Outputs | CPU | Available GPU path |
|---|---|---|---|
| MDX-Net Inst HQ 3 · `uvr-hq3-20261031` | Vocals, instrumental | Validated on the exact profiles below | MDX-specific DirectML, verified on the RX 6700 XT |
| Open-Unmix UMX-HQ · `zenodo-3370489-v1` | Vocals, drums, bass, other | Validated on the exact profiles below | CPU only |

The [sealed catalog](engine/models/catalog.json) records complete filenames, SHA256 values, approved URLs, stems and adapter policies. The MDX asset is `UVR-MDX-NET-Inst_HQ_3.onnx`, SHA256 `317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc`. UMX-HQ uses four separate weight files; [its notice](licenses/OPEN-UNMIX-NOTICES.md) records every full hash and the author-published deposit.

GPU availability is not model execution evidence. DirectML qualification requires actual compute nodes, physical adapter/driver identity and verified outputs. Current native selection uses adapter index zero and checks its identity; explicit alternate-card selection is not implemented. NVIDIA and other Intel/AMD systems require their own qualification. Historical Intel UHD 730 results do not qualify every Intel device. CUDA recipes remain separate development inputs, without current physical NVIDIA validation.

CPU operation does not require a GPU environment. Auto defaults to CPU without matching current evidence. Explicit same-model CPU fallback is opt-in. DirectML does not make PyTorch UMX, Demucs or RoFormer accelerated.

## Audio formats

| Operation | Formats and behavior |
|---|---|
| Validated inputs | WAV, MP3, FLAC, M4A/AAC, raw AAC, OGG Vorbis, Opus, WMA, AIFF and ALAC, subject to actual codec/content validation |
| Exports | Float32 WAV, 24-bit FLAC and 320 kbit/s MP3 |
| Internal Studio timeline | 44.1 kHz, stereo float PCM; mono duplication and explicit supported multichannel downmix |

Multiple audio streams require selection. Audio from video containers requires explicit opt-in. Unsupported, damaged or encrypted streams can be refused even when an extension looks familiar. Stereo alignment and finite samples are checked before publication; lossy export remains lossy.

## Requirements

- Windows x64; the current hardware qualification used Windows 10. Other Windows/hardware combinations need validation.
- **.NET SDK 10.0.402**, as pinned in [global.json](global.json), and Git. Visual Studio is optional if using the command line.
- A qualified **64-bit CPython base**, isolated environments and the exact hash-locked dependencies below.
- A matching x64 **FFmpeg / FFprobe pair** and sufficient RAM/disk for resource admission. Checkpoints are not estimates of runtime memory.
- The Microsoft Visual C++ x64 runtime required by the selected native wheels, and an audio output device for playback.
- Approved, locally installed model assets and audio you own or are authorized to process.

Keep checkout/environment paths short. Native DLL loading on this host requires managed environment roots no longer than 150 UTF-16 code units; media executable paths at or above 260 characters are rejected with shorter-path advice. No global Python downgrade or system PATH change is required.

## Manual developer build

Run these standard toolchain commands in PowerShell. Review [third-party terms](THIRD_PARTY_NOTICES.md) before installing or using the runtime. The commands intentionally separate prerequisites, environment construction, dependency installation and compilation.

```powershell
git clone https://github.com/jakepanlilio2000/AI-Vocal-Studio.git
Set-Location AI-Vocal-Studio
dotnet --version   # must match global.json
```

### Python runtime

Only the following complete Windows x64 CPU profiles are qualified; this is not a promise for every patch in a minor release. Python 3.14 is unqualified.

| CPython | CPU lock |
|---|---|
| 3.11.18 — default | [requirements-cpu.lock](engine/requirements-cpu.lock) |
| 3.12.16 | [requirements-cpu-py312.lock](engine/requirements-cpu-py312.lock) |
| 3.13.18 | [requirements-cpu-py313.lock](engine/requirements-cpu-py313.lock) |

The reviewed portable bases come from the immutable [python-build-standalone release 20261026](https://github.com/astral-sh/python-build-standalone/releases/tag/20261026). The asset pattern is `cpython-<version>+20261026-x86_64-pc-windows-msvc-install_only_stripped.tar.gz`.

| Base | Archive SHA256 |
|---|---|
| 3.11.18 | `67215a7bf1643e33d01b17ee3f1e91a8b0b39163746855ee02594bf0608f68b4` |
| 3.12.16 | `1f2ab53880fc67ea323398c6388e05af28addc99a8e389209f08a51fdff4b149` |
| 3.13.18 | `7369f7a35f261222a6ac8b3a87c1c88eeebee8af945d85346202591a64038dd3` |

For example, manually obtain and verify the default base before extracting it:

```powershell
New-Item -ItemType Directory -Force .tools | Out-Null
curl.exe --fail --location --output .tools/python.tar.gz 'https://github.com/astral-sh/python-build-standalone/releases/download/20261026/cpython-3.11.18%2B20261026-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
(Get-FileHash .tools/python.tar.gz -Algorithm SHA256).Hash.ToLowerInvariant()
# Compare with the exact SHA256 above. Stop on any mismatch; do not extract it.
tar -xzf .tools/python.tar.gz -C .tools
& .tools/python/python.exe -I -c "import sys; assert sys.version_info[:3] == (3,11,18); assert sys.maxsize > 2**32"
& .tools/python/python.exe -m venv --copies .venv-cpu
& .venv-cpu/Scripts/python.exe -m pip --isolated install --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r engine/requirements-cpu.lock
& .venv-cpu/Scripts/python.exe -m pip check
& .venv-cpu/Scripts/python.exe -I -B engine/runtime_probe.py cpu
```

For 3.12.16 or 3.13.18, use that exact base and its matching lock in a **different environment**. Do not copy virtual environments from another computer or install these packages into global Python. Profiles validate exact patch/bitness, package versions, lock identity, conflicting distributions and native imports. Preserve lockfile bytes; the repository's Git attributes protect identity-sensitive engine files from line-ending conversion.

For optional MDX DirectML, keep the controller on CPU and create a separate **3.11.18** environment:

```powershell
& .tools/python/python.exe -m venv --copies .venv-directml
& .venv-directml/Scripts/python.exe -m pip --isolated install --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r engine/requirements-directml.lock
& .venv-directml/Scripts/python.exe -m pip check
$env:AVS_DIRECTML_PYTHON_PATH = (Resolve-Path .venv-directml/Scripts/python.exe).Path
```

This profile uses ONNX Runtime DirectML 1.24.4 with CPU PyTorch, not `torch-directml`. Installing the provider does not qualify hardware. [Optional runtime notices](licenses/optional-runtimes.md) remain applicable.

### FFmpeg and FFprobe

Install both executables from one matching x64 build. A reviewed development pair is [Gyan's 9.0.2 essentials build](https://github.com/GyanD/codexffmpeg/releases/download/9.0.2/ffmpeg-9.0.2-essentials_build.zip), linked through the [FFmpeg download sources](https://ffmpeg.org/download.html).

| File | SHA256 |
|---|---|
| `ffmpeg-9.0.2-essentials_build.zip` | `60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba` |
| `ffmpeg.exe` | `3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec` |
| `ffprobe.exe` | `f0d36ecbbdd3bcfac3efa078c96c7271c2e68b3810595552ac3b7f17e9a65c52` |

Verify the archive hash before manual extraction and then verify both executable hashes. For the reviewed archive, extraction under `.tools/ffmpeg-github` gives `.tools/ffmpeg-github/ffmpeg-9.0.2-essentials_build/bin`. Keep its accompanying license/source information. The build is GPL-enabled; external tools retain their own obligations.

Settings can detect or select another local pair. It verifies executable identity, matching versions and real decode/encode behavior using the included original [media fixtures](assets/media-validation/manifest.json). Listed and actually tested codecs are distinct. Select and validate both roles; do not mix unrelated builds. Bundled/managed candidates require reviewed hashes; arbitrary system choices are operationally checked, not publisher-certified.

### Restore and compile

```powershell
dotnet restore AI-Vocal-Studio.slnx --locked-mode
dotnet build AI-Vocal-Studio.slnx -c Debug --no-restore
dotnet build AI-Vocal-Studio.slnx -c Release --no-restore
```

Do not change pins to work around a restore failure. NuGet vulnerability-audit connectivity errors require fixing access to the configured official source, not disabling auditing. The solution contains three production projects; no private test project is needed to compile it.

### Configure and run

```powershell
$env:AVS_PYTHON_PATH = (Resolve-Path .venv-cpu/Scripts/python.exe).Path
$env:AVS_MODEL_DIRECTORY = Join-Path $PWD 'models-cache'
$env:AVS_OUTPUT_DIRECTORY = Join-Path $PWD 'outputs'
# Optional isolated application data; omit to use the usual saved profile.
$env:AVS_DATA_DIRECTORY = Join-Path $PWD 'local-data/source-run'
dotnet run --project src/AIVocalStudio.Desktop -c Release --no-build
```

Set media paths through Settings or `AVS_FFMPEG_PATH` / `AVS_FFPROBE_PATH` before launch. [.env.example](.env.example) documents process variables; the app does not load `.env` automatically. Saved valid choices normally take precedence; use Detect Again or an isolated data directory for a fresh selection.

## Model installation and application usage

1. In **Settings**, detect/select a qualified CPU interpreter and validate the FFmpeg/FFprobe pair. The shell and recovery controls remain accessible when dependencies are missing.
2. In **Model Manager**, choose an exact approved revision and inspect its sources/terms. Explicit Download verifies every asset's size, SHA256 and format before atomic installation. UMX-HQ requires the complete four-file set. Already installed checkpoints are reverified; inference does not silently download or replace a model.
3. Import authorized audio in **Vocal Remover** or **Multi-Stem Studio**, select the exact model/backend/export format and start. Preserve unknown progress rather than interpreting a heartbeat as GPU computation. Cancel waits for owned cleanup; History resolves an uncertain outcome after disconnection.
4. Open genuine results in **Studio** for shared-clock playback, waveform seek, gain/mute/solo, A/B comparison or custom WAV/FLAC/MP3 export. RMS matching attenuates the louder bus; it is not LUFS matching or a quality ranking. Save projects and exact presets as needed.
5. Use **Batch Processing** for a sequential queue. Pause After Current lets the active job finish; retry is explicit after failure/interruption. Restart restores metadata without automatically running pending jobs.
6. Use **Processing History** for provenance, verification, attempts and retry. Projects/presets/proposals/jobs can protect a model revision. Explicit metadata/reference release preserves recordings and completed audio; it is not secure erasure. Storage relocation copies and verifies before a settings switch and retains its source.

Model terms: [MDX and audio attribution](licenses/MODEL-NOTICES.md), [UMX-HQ deposit/code attribution](licenses/OPEN-UNMIX-NOTICES.md). Model weights are separate assets; an architecture's source license does not grant rights to every checkpoint. Demucs and other unapproved families remain disabled.

The public standalone inference CLI accepts your own authorized WAV and the same approved cache:

```powershell
& .venv-cpu/Scripts/python.exe -I -B engine/smoke_separation.py --input '<authorized.wav>' --model-dir models-cache --output-dir outputs
```

### Common recovery cases

| Symptom | Action |
|---|---|
| Wrong/stale Python or missing packages | Detect Again; select the exact isolated CPU profile. Inspect native-import diagnostics and the matching lock. |
| Native DLL/import error | Check x64 VC++ runtime, wheel/profile identity and short environment paths. Keep the previous working environment. |
| Missing or mismatched FFmpeg/FFprobe | Select a matching local pair, then Validate Environment; codec availability alone is insufficient. |
| GPU unavailable or unverified | Use CPU, or explicitly opt into same-model CPU fallback. Do not assume every adapter order/device is supported. |
| Missing/corrupt exact revision | Use Model Manager's reviewed verification/removal/reinstall workflow; never overwrite uncertain files or substitute another revision. |
| Changed source/result or interrupted publication | Retain the files and inspect History/recovery. Completion requires verified durable provenance, not a matching filename. |
| Potentially stalled | Inspect meaningful-work and native/controller observations separately. It is diagnostic, not automatic failure; Cancel and explicit recovery remain available. |

## Architecture and engineering boundaries

```text
WPF / MVVM  →  Core contracts  ←  Infrastructure services
                                      │
                           protocol-v2 Python controller
                                      │
                          supervised native inference
```

Desktop owns presentation; Infrastructure owns worker lifetime, media, transport, DSP, caches, exports and the single scheduler. Python owns model admission/inference, lifecycle and authenticated publication/recovery. Shared SQLite schema 4 retains settings/jobs/attempts/results/references; audio stays in files. Filesystem publication and SQL are separate commits with reconciliation.

See [engine contracts and resource policies](docs/ENGINE_CONTRACTS.md) for protocol, chunking, storage, ownership and diagnostic limits. Resource admission is conservative, not a reservation or guarantee for every long file. UMX retains 10-second chunks/two-second overlap; the normal mix retains ordered float64 accumulation and explicit hard clipping.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Preserve exact identities, locks, source protection and CPU operation. Document actual tests and label unavailable hardware/suites **NOT RUN**. Owner policy keeps dedicated historical/private tests and recordings outside public Git; public source checks do not certify UI, DSP, AI quality or GPU compatibility. Contributors can validate with original generated signals and their own authorized recordings.

## License

Original application source is [MIT licensed](LICENSE), copyright 2026 jakepanlilio2000. MIT permits modification, compilation and redistribution, including commercial copies of the original work, with its required notice. Dependencies, vendored code, fonts and model weights retain separate terms. In particular, the current Windows dependency graph contains **CC BY-NC 4.0 diffq-fixed**; do not interpret MIT as unrestricted permission for the complete installed runtime. Read [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). [TRADEMARKS.md](TRADEMARKS.md) addresses project identity separately from copyright rights.

## Acknowledgements

Thanks to Audio Separator, Ultimate Vocal Remover/MDX contributors, Open-Unmix/Inria, PyTorch, ONNX Runtime, NumPy/SciPy, librosa, SoundFile, FFmpeg, .NET/WPF, CommunityToolkit, NAudio, Serilog and SQLite/SQLitePCLRaw. Exact sources, captured licenses, author credits and unresolved component obligations are retained in [licenses](licenses/THIRD-PARTY-NOTICES.md).
