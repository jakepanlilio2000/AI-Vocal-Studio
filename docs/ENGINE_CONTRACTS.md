# Engine and reliability contracts

This guide documents current production boundaries. [README](../README.md) covers manual setup and usage; the source and shipped policies define exact field/limit details. Historical qualification reports are retained in the maintainer's external recovery archive. Paths naming those reports inside immutable catalog metadata, qualified runtime descriptions or preset evidence are historical citations, not runtime file dependencies. Do not edit sealed model metadata merely to update prose.

## Components and trust

WPF/MVVM is in `src/AIVocalStudio.Desktop`, immutable contracts in Core, supervised processes/SQLite/audio services in Infrastructure. `engine/ai_vocal_engine` owns local admission and isolated inference. Production workers, JSON policies, exact dependency locks, SQL migrations and `vendor/umx` source/provenance are required build content. `repair_runtime.py` is the Settings-managed repair worker, not an optional developer setup wrapper.

The schema-2 [catalog](../engine/models/catalog.json), [revision seals](../engine/models/revision-lock.json) and source/download policies admit exact tuples. A model ID without a revision resolves only the original legacy MDX revision, never latest. No unreviewed model can execute because a descriptor exists. MDX ONNX parsing is bounded and verified; UMX loading validates each exact hash and tensor structure and uses restricted loading. Keep [model notices](../licenses/MODEL-NOTICES.md), [UMX notices](../licenses/OPEN-UNMIX-NOTICES.md) and vendor MIT/provenance intact.

Runtime profiles enforce exact CPython patches/bitness, package/lock identities and native imports. CPU remains independent of optional GPU environments. Auto requires matching evidence or chooses CPU. Explicit fallback preserves the same model revision and records its reason. Provider availability, driver listing and heartbeat are not compute evidence. UMX is CPU only; DirectML qualification requires actual MDX execution nodes and matching physical adapter/driver identity. No universal adapter-order support is asserted.

## Protocol v2 and dynamic stems

Workers use newline-delimited UTF-8 JSON on stdin/stdout. Each request contains `protocol_version: 2`, increasing positive decimal string `id`, `method`, and object `params`. Responses correlate the ID with `type: result|error|cancelled` and bounded object payload/error fields. The 65,536-byte line limit includes the newline; unknown versions, duplicate keys, replay and malformed data fail explicitly. Startup hello is negotiation, not a model result. Diagnostics stay on stderr.

Inference operations include hello/health/device/audio inspection, paged exact catalog inventory, acknowledged load/start, read-only status polling, cancellation, verified result retrieval, unload and shutdown. Loading is not separation completion. The host pins model/revision, canonical manifest digest, adapter, provider and the declared stem contract before execution. Results must contain exactly those stems, distinct safe paths, matching aligned frames/channels/rate, finite decoded samples, hashes and requested encoding. Missing/extra/aliased outputs fail. Legacy compatibility is limited to the exact original MDX two-stem contract. Changed published outputs fail revalidation.

The controller remains responsive while a native child performs AI work. Native command IDs reject stale messages; shutdown/cancellation is bounded and owned processes are reaped. A broken child does not become a success or silently substitute a checkpoint. Explicit retry creates a distinct attempt. See the production [protocol controller](../engine/ai_vocal_engine/inference_protocol.py) and [typed client](../src/AIVocalStudio.Infrastructure/PythonWorkerClient.cs).

## Audio and reconstruction

Media tools are an explicitly selected, identity-validated FFmpeg/FFprobe pair. Shipped original tone fixtures check actual decode/encode behavior. Extension recognition is insufficient. Multiple streams, media-container opt-in and multichannel downmix are explicit. Normalization uses stereo float PCM, with original hash and selected-stream/conversion provenance. Source files are never replaced. Complete verified exports are published into unique destinations with no replacement.

UMX policy version 1 uses 10-second chunks and two-second overlap, one Wiener iteration and bounded 300-frame Wiener windows. It produces genuine vocals/drums/bass/other; chunking is not equivalent to whole-track inference. Current defaults are provisional quality settings, not a listening-based superiority claim. MDX uses its exact declared settings. A material reconstruction change requires adapter-policy versioning and measured boundary/alignment/quality/resource evidence.

Resource policy `c3-resource-admission-v1` uses available physical RAM and free output/temp storage, never checkpoint size as runtime memory. The normalized stereo PCM budget includes duration tolerance; disk covers input, all stems and verification scratch plus 256 MiB reserve. UMX uses a 2 GiB process RAM budget; MDX uses 4 GiB plus sixteen PCM equivalents; both reserve 2 GiB physical RAM, crediting already resident process memory conservatively. Unknown duration uses the existing 30-minute ceiling. Earlier host observations were about 0.81 GB UMX and 3.33/3.65 GB MDX at 60/180 seconds, not maximum guarantees. Admission snapshots cannot reserve resources or predict VRAM. Native load has separate failure/restart handling. See [resource admission](../engine/ai_vocal_engine/resource_admission.py).

## Durable jobs, queue and recovery

SQLite schema 4 uses additive migrations and verified pre-migration backups with preserved settings. Keep all [schema](../engine/persistence-schema.sql) and migration files. Job specifications freeze source identity, exact model tuple/seal, options, output and runtime/media identity; attempts retain their actual execution/fallback provenance. Retry is explicit. Batch execution is sequential, restart restores metadata without automatically running pending work, and history reads can remain available without Python. Hash/retry/maintenance needs a compatible existing interpreter.

Success requires verified publication and a durable reconciled result. A post-publication database failure stays pending for reconciliation. HMAC ownership, exact path/volume identities, bounded traversal and active leases constrain scratch/recovery; uncertain files are retained rather than deleted. Metadata/reference release does not erase recordings or completed stems. Projects, jobs, presets, proposals and registered stores protect exact revisions. Model removal checks references and active use; relocation copies/verifies before a settings switch, requires acknowledgment and retains its source. Missing stores require explicit recovery/release decisions.

## Download and lifecycle workers

Network downloads are explicit separate transfer-worker operations. Inference/startup does not download. Callers select catalog tuples, never arbitrary URL/hash/CA strings. HTTPS/source/redirect rules, exact sizes/hashes/format, disk and ownership checks precede atomic no-replace installation. UMX requires the entire four-file set. Cancel waits for terminal status; an atomic commit can win a late cancellation. Authenticated partials restore as interrupted for explicit retry, never automatic execution/resume.

Offline History/lifecycle workers use the same v2 envelope with separately versioned payloads. Lifecycle schema 1 supports bounded inventory, reference-aware removal, relocation and authenticated recovery. Transfer schema 1 reports meaningful bytes/stages and explicit absent status objects. No lifecycle or download operation changes model admission, licensing approval or hardware qualification.

## Progress, audio transport and limits

Progress schema 1 is optional inside v2. Snapshots identify operation/session/job/attempt, monotonic sequence, exact model/backend, actual stage units, work/controller/native timestamps and terminal/error identity. MDX segments, committed UMX chunks, media timestamps, verification frames and bytes are real measurements. Overall percent stays null; current-metric ETA requires sustained recent samples and resets on metric changes. About-one-second native heartbeats do not advance work. Bounded event/metric history and explicit truncation avoid an unbounded replay promise. Duplicate snapshots may refresh health; stale/foreign/late-running updates are rejected.

Slow/waiting/stall classifications are diagnostic and cannot terminalize a durable job. Native process response is separate from computation and actual GPU nodes. The WAL database journal retains bounded events/attempts; ordinary same-stage polling creates no event writes.

Studio decodes verified audio off the dispatcher, renders real waveforms and mixes aligned tracks on one WASAPI clock. Gain/mute/solo and A/B preserve the common timeline; device resets/seeks flush buffered audio. RMS matching attenuates the louder bus and is not LUFS or perceptual quality ranking. Mix export renders actual frames then verifies WAV/FLAC/MP3 under the pinned encoder policy. Missing/changed project tracks require explicit exact-hash relink; incomplete mixes cannot silently export.

Presets freeze supported processing settings and reference exact revisions. Ensemble component proposals can be persisted/validated, but execution is not admitted. There is no claim of UMX GPU, Python 3.14, physical NVIDIA, universal Intel/AMD support, human listening quality, power-loss certification or release readiness.

## Public source checks

Run the standard commands in [CONTRIBUTING](../CONTRIBUTING.md). The permanent source validator does not build or install anything. Dedicated private test projects/fixtures and temporary regression harnesses are intentionally excluded. Their absence is NOT RUN; build/readiness success alone cannot prove DSP/UI/inference correctness. Use real authorized audio and hardware for those claims. Keep diagnostics, recordings, weights, runtimes and user databases outside commits. All dependencies/weights retain [separate terms](../THIRD_PARTY_NOTICES.md).
