# Third-party notices and licensing audit

Reviewed 2026-11-04. Scope: original source, the 62-distribution CPU graph, 11 production NuGet packages and separately installed runtime/model assets. This is not permission to redistribute a complete application/runtime/model bundle.

Separate optional runtime profiles have their own dependency records. The installed DirectML 1.24.4 wheel's supplied notices are retained; CUDA wheel/native-license review and hardware validation remain pending. See the [optional runtime inventory](licenses/optional-runtimes.md). The original-source MIT scope and runtime/model redistribution blockers are unchanged.

## Original code versus third-party material

The catalog admits the exact Open-Unmix **UMX-HQ** four-weight MIT deposit and vendors its pinned MIT inference/reconstruction code with full Inria/author attribution. See [checkpoint and implementation notice](licenses/OPEN-UNMIX-NOTICES.md) and [retained source license](engine/ai_vocal_engine/vendor/umx/LICENSE). No new pip package was added. This does not clear the existing restricted runtime or a complete application bundle for redistribution.

The root [MIT LICENSE](LICENSE) applies to original AI Vocal Studio source/documentation, copyright 2026 jakepanlilio2000, as confirmed by the project owner. It does not relicense dependencies, copied notices, model parameters/weights, Python/.NET runtimes, FFmpeg, system fonts or audio recordings. Those retain their own terms and attributions.

## Release blockers and recommended resolution

1. **Noncommercial AI dependency:** `audio-separator 0.48.0` unconditionally requires `diffq-fixed` on Windows; the locked/installed version is **0.2.4**, under **CC BY-NC 4.0**. Both its installed LICENSE and [versioned PyPI page](https://pypi.org/project/diffq-fixed/0.2.4/) confirm the restriction. Attribution does not remove the noncommercial condition. It is not an OSI open-source license. The MIT application source does not grant unrestricted use/distribution of that runtime. Recommended: obtain suitable permission or qualify a dependency arrangement that excludes/replaces restricted components, then rerun full inference/packaging validation. Merely changing the application to GPL would not remove this restriction. No dependency was removed or replaced during this repository-only preparation.
2. **Checkpoint terms:** the exact UVR MDX checkpoint has verified source/integrity and an author model-use statement, but complete checkpoint-specific redistribution clearance remains unresolved. The manifest retains `redistribution_approved: false`. Do not bundle it. See [model review](licenses/MODEL-NOTICES.md).
3. **Actual FFmpeg is GPL:** the reviewed external binary reports `9.0.2-essentials_build-www.gyan.dev`, `--enable-gpl --enable-version3 --enable-static`, x264/x265 and other optional components. `ffmpeg -L` reports **GPL-3.0-or-later**. It is not included in this repository. Before bundling any binary, select an exact reproducible build, preserve matching source/notices/build configuration and satisfy its obligations. A differently configured build needs a new audit; [FFmpeg's official guidance](https://ffmpeg.org/legal.html) explains the LGPL/GPL distinction. Invoking an external executable does not make its binary MIT, and no blanket legal conclusion about the whole application is asserted here.
4. **Native notices/source obligations:** SoundFile/libsndfile, soxr/libsoxr, LLVM, NumPy/SciPy/PyTorch native components and Python-build-standalone carry additional notices/terms. Some wheel texts are missing. Complete source/relinking/notice and exact binary provenance review before redistribution. An installed package's metadata license is evidence of a declaration, not full native-bundle clearance.

## Production .NET dependencies

The exact restored package nuspecs were reviewed; full per-package versions, original URLs, attributions and conditions are in [dotnet-dependencies.md](licenses/dotnet-dependencies.md). Available package texts and captured official upstream notices are in [dotnet-license-texts.txt](licenses/dotnet-license-texts.txt). Supplement provenance/hashes are in [sources.json](licenses/upstream/sources.json).

| Project/package | Version | Verified declared license | Attribution / conditions |
|---|---|---|---|
| [CommunityToolkit.Mvvm](https://github.com/CommunityToolkit/dotnet) | 8.4.2 | MIT | .NET Foundation and Contributors; retain supplied copyright/permission/disclaimer and third-party notices. |
| [Microsoft.Data.Sqlite and Core](https://github.com/dotnet/efcore) | 10.0.14 | MIT (nuspecs) | Microsoft Corporation; retain notices. Exact package repository commit is recorded in the inventory. |
| [Serilog](https://github.com/serilog/serilog) | 4.4.0 | Apache-2.0 | Serilog Contributors; retain license/NOTICE, changes and patent terms. |
| [Serilog.Sinks.File](https://github.com/serilog/serilog-sinks-file) | 7.0.0 | Apache-2.0 | Preserve upstream attributions; package has no copyright metadata field, so use the captured upstream notice. |
| [SQLitePCLRaw bundle/core/lib/provider](https://github.com/ericsink/SQLitePCL.raw) | 2.1.13 (four packages) | Apache-2.0 (nuspecs) | Copyright 2014–2024 SourceGear, LLC; preserve license and any applicable notices. |
| [SQLite engine](https://sqlite.org/copyright.html) | Exact native engine version not separately extracted | Public-domain dedication for SQLite deliverable code | Separate from SQLitePCLRaw's Apache package terms; preserve wrapper/native provenance. |
| [.NET / WPF](https://github.com/dotnet/wpf) | SDK 10.0.402; target net10.0-windows | Upstream MIT plus third-party/runtime distribution terms | SDK is a development prerequisite. No self-contained runtime is bundled; review exact runtime payload before packaging. |

MIT/BSD notices must be retained where required. Apache-2.0 includes notice/change/patent provisions. A permissive package declaration does not replace its bundled-component notices. Private xUnit/Test SDK packages are not part of the public source/build graph; this audit does not claim a test-runner distribution.

## Python CPU environment

All **62** exact runtime package versions, original project URLs, license evidence, attributions and redistribution notes are recorded in [python-dependencies.md](licenses/python-dependencies.md). Complete captured texts are in [python-license-texts.txt](licenses/python-license-texts.txt). Both are generated from the installed lock; do not treat the root MIT license as applying to them.

| Component | Version | Evidence and relevant conditions |
|---|---|---|
| [Audio Separator](https://github.com/nomadkaraoke/python-audio-separator) | 0.48.0 | MIT; installed notice credits copyright 2023 karaokenerds. Its noncommercial dependency and vendored code/weights remain separately governed. |
| [diffq-fixed](https://github.com/JackismyShephard/diffq) / [original DiffQ](https://github.com/facebookresearch/diffq) | 0.2.4 | CC BY-NC 4.0; Facebook, Inc. and affiliates attribution appears in installed source headers. Preserve full supplied LICENSE and notices; restrictive runtime blocker above. |
| [PyTorch](https://github.com/pytorch/pytorch) / [torchvision](https://github.com/pytorch/vision) | 2.8.0+cpu / 0.23.0+cpu | BSD-style project licenses plus native/third-party terms; preserve all captured attributions. CPU wheels come from the official PyTorch host. |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | 1.23.2 | MIT, Microsoft Corporation; captured installed license/ThirdPartyNotices. CPU package only. |
| [ONNX](https://github.com/onnx/onnx) | onnx-weekly 1.24.0.dev20261026 | Apache-2.0, captured LICENSE/NOTICE. Weekly distribution is pinned, not replaced with a stable package. |
| [onnx2torch](https://github.com/ENOT-AutoDL/onnx2torch) | onnx2torch-py313 1.6.0 | Apache-2.0 supplied by the installed fork/distribution; preserve its license and upstream attributions. |
| [NumPy](https://github.com/numpy/numpy) / [SciPy](https://github.com/scipy/scipy) | 2.2.6 / 1.17.1 | BSD-3-Clause projects plus bundled native notices, including compiler-runtime terms/exceptions; review exact wheel texts. |
| [librosa](https://github.com/librosa/librosa) | 0.11.0 | ISC; preserve supplied notices. Test-data recordings have independent licenses and are excluded. |
| [SoundFile](https://github.com/bastibe/python-soundfile) | 0.14.0 | BSD-3-Clause wrapper; bundled libsndfile has LGPL obligations. Captured COPYING/native notes require separate packaging review. |
| [python-soxr](https://github.com/dofuuz/python-soxr) | 1.1.0 | Installed declaration LGPL-2.1-or-later with libsoxr and PFFFT notices; review native linkage/source/replacement obligations. |
| [python-samplerate](https://github.com/tuxu/python-samplerate) | 0.1.0 | MIT declared; no shipped license text was captured. Embedded libsamplerate version/terms remain unverified. |
| [Cython](https://github.com/cython/cython) / [FlatBuffers](https://github.com/google/flatbuffers) | 3.3.0 / 25.12.19 | Apache-2.0 declared; installed wheels lacked captured notice files. Obtain version-appropriate attributions/texts before a runtime bundle. |
| [CPython](https://docs.python.org/3/license.html) / [python-build-standalone](https://github.com/astral-sh/python-build-standalone) | 3.11.18; build 20261026 | Python license/history and bundled dependency terms apply. Bootstrap downloads a hash-pinned development runtime; its entire native payload has not been cleared for redistribution. |

The remaining packages are individually listed in the 62-row inventory. MPL packages (for example certifi and parts of tqdm) have file-level obligations; Apache and BSD/MIT components retain their own notices; LLVM/compiler-runtime exceptions must be evaluated rather than relabeled as plain MIT. Full collected texts preserve attributions beyond the short inventory excerpts. Missing text is explicitly flagged, never guessed.

## UVR, model architectures and inactive integrations

| Component | Actual use / version | License status |
|---|---|---|
| [Ultimate Vocal Remover](https://github.com/Anjok07/ultimatevocalremovergui) / MDX | UVR-derived implementation arrives through Audio Separator 0.48.0; only the curated MDX checkpoint is exposed | Author README directs third-party model users to honor MIT/credit UVR, Anjok07/aufr33 and original MDX contributors. This is not complete clearance for every vendored file or individual checkpoint. |
| [Demucs](https://github.com/facebookresearch/demucs) | Code exists inside Audio Separator's vendored UVR tree; no Demucs adapter/checkpoint is activated | Original Demucs repository uses MIT, with Facebook/Meta and individual-file attributions. DiffQ and checkpoint licenses remain separate. Audit exact vendored provenance before bundling. |
| [BS-RoFormer](https://github.com/lucidrains/BS-RoFormer) | Planned family; no registered model or installed checkpoint | That implementation's upstream source uses MIT; this does not clear future weights, other implementations or unreviewed vendored copies. |
| MelBand RoFormer / VR / ensembles | Planned/unimplemented app adapters | No checkpoint-specific license/CPU/device approval. No family-wide license assumption. Review the selected implementation and each asset before integration. |
| [NAudio 2.2.1](https://github.com/naudio/NAudio/tree/v2.2.1) | NAudio.Wasapi 2.2.1 + NAudio.Core 2.2.1, exact NuGet content hashes in .NET lockfiles; shared WASAPI playback only | MIT; copyright Mark Heath. [Exact retained upstream notice](licenses/NAUDIO-LICENSE.txt). [Package source/license](https://github.com/naudio/NAudio/blob/v2.2.1/NAudio.Wasapi/NAudio.Wasapi.csproj). No inference dependencies changed. |

## Model weights and audio

`UVR-MDX-NET-Inst_HQ_3.onnx`, SHA256 `317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc`, is installed explicitly from the reviewed original source. Neither the MIT application license nor a source-code project's license automatically licenses this weight. The public catalog records identity/provenance, not a right to redistribute the checkpoint. The separately admitted UMX-HQ assets have their own MIT weight-deposit evidence and notice above; other weights remain unapproved/absent.

Local validation used Karissa Hobbs' *Let's Go Fishin'* under CC BY 3.0; audio/results remain excluded. [MODEL-NOTICES.md](licenses/MODEL-NOTICES.md) preserves attribution and adaptation details for those who retain local copies. User-imported music remains owned by its respective rights holders.

## Maintaining this audit

Separate development CPU locks support for CPython 3.12.16 and 3.13.18; it does not alter the baseline inventory/locks. Conditional additions are setuptools 84.2.1 (MIT), audioop-lts 0.2.2 and standard-aifc / standard-chunk / standard-sunau 3.13.0 (PSF-2.0). The new Python bases are publisher-hashed python-build-standalone development downloads, not redistributed application payloads. Exact sources, hashes, tested scope and remaining binary/notice obligations are in [manual runtime profiles](README.md#python-runtime). Existing diffq-fixed/noncommercial and native/checkpoint restrictions continue to apply to all profiles. No complete new binary redistribution audit is claimed.

After a deliberate lock update, reconstruct the exact environment and review installed distribution metadata/license files and restored NuGet nuspecs manually. Retain complete texts and versioned upstream provenance; a metadata declaration alone does not establish native-bundle permission. Re-review upstream changes and missing notices, model terms, native linkage, vulnerabilities and exact binary/source correspondence before distribution. This inventory is not a complete binary SBOM or a certification of legal/security compliance.
