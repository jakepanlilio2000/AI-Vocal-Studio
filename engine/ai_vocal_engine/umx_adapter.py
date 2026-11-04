"""Reviewed UMX-HQ CPU adapter with bounded waveform overlap-add and upstream Wiener reconstruction."""
from contextlib import ExitStack
from copy import deepcopy
import gc
import json
import os
from pathlib import Path
import time

from .audio_pipeline import prepared_audio, validate_audio, export_stem
from .catalog import revision_digest
from .model_registry import InferenceError, manifest, runtime_health, verify_model
from .model_storage import RevisionLease
from .umx_policy import ADAPTER_ID, ADAPTER_VERSION, ASSETS, SOURCE_COMMIT, STEMS, validate_manifest


class UmxCpuProvider:
    adapter_id = ADAPTER_ID
    adapter_version = ADAPTER_VERSION
    supported_families = ("open_unmix",)

    def __init__(self):
        self.descriptor = {}
        self.separator = None
        self.revision_lease = None

    def load(self, model_id, directory, requested_device, scratch=None, processing_settings=None, revision_id=None):
        self.unload()
        started = time.monotonic()
        model = manifest(model_id, revision_id)
        validate_manifest(model)
        if not model["installation_approved"] or model["verification_status"] != "reviewed_development":
            raise InferenceError("MODEL_UNREVIEWED", "UMX-HQ revision is not admitted.")
        if requested_device not in ("cpu", "auto"):
            raise InferenceError("DEVICE_UNSUPPORTED", "This UMX-HQ adapter supports CPU only. MDX DirectML evidence does not apply.")
        settings = processing_settings or {"thread_count": 4}
        if set(settings) != {"thread_count"} or type(settings["thread_count"]) is not int or settings["thread_count"] not in (1, 2, 4):
            raise InferenceError("INVALID_CONFIGURATION", "Select 1, 2 or 4 DSP threads; reviewed UMX-HQ reconstruction settings stay fixed.")
        health = runtime_health()
        if not health["runtime_ready"]:
            raise InferenceError("DEPENDENCY_MISSING", "; ".join(health["issues"]))
        self.revision_lease = RevisionLease(directory, model)
        try:
            from .model_inventory import checkpoint_location
            marker = checkpoint_location(model, directory)
            verify_model(model, marker.parent)
            import torch
            from .umx_checkpoint import load_state
            from .vendor.umx.model import Separator
            torch.set_num_threads(min(settings["thread_count"], os.cpu_count() or 1))
            targets = {a["stem"]: load_state(marker.parent / a["filename"], a) for a in ASSETS}
            self.separator = Separator(targets, niter=1, softmask=False, residual=False, sample_rate=44100,
                                       n_fft=4096, n_hop=1024, nb_channels=2, wiener_win_len=300)
            self.separator.freeze()
            self.descriptor = deepcopy(model)
            self.marker = marker
            self.settings = {**model["settings"], **settings, "worker_count": 1, "precision": "fp32"}
            from .hardware import inventory, execution_identity
            from importlib import metadata
            import platform
            import sys
            runtime = {"profile": "cpu", "interpreter": str(Path(sys.executable).resolve()), "available": True,
                       "version": torch.__version__, "providers": ["PyTorchCPU"], "python_version": platform.python_version(),
                       "architecture": platform.machine(), "packages": dict(sorted(
                           (d.metadata["Name"].lower().replace("_", "-"), d.version) for d in metadata.distributions()))}
            self.evidence_identity = execution_identity(runtime, inventory(), self.settings, model)
            return {"model_id": model_id, "revision_id": model["revision_id"], "requested_device": requested_device,
                    "effective_device": "cpu", "providers": ["PyTorchCPU"], "execution_device": {"name": "CPU"},
                    "runtime_version": torch.__version__, "packages": health["packages"], "settings": self.settings,
                    "evidence_identity": self.evidence_identity, "model_path": str(marker), "assets": deepcopy(ASSETS),
                    "model_sha256": model["sha256"], "model_load_seconds": time.monotonic() - started,
                    "network_policy": "python-sockets-denied", "implementation_commit": SOURCE_COMMIT}
        except BaseException:
            self.unload()
            raise

    def unload(self):
        self.separator = None
        self.descriptor = {}
        if self.revision_lease:
            self.revision_lease.close()
            self.revision_lease = None
        gc.collect()

    def separate(self, input_path, staging, progress, options=None):
        if self.separator is None:
            raise InferenceError("MODEL_NOT_LOADED", "Load the selected UMX-HQ revision first.")
        import numpy as np
        import soundfile as sf
        import torch
        options = options or {}
        output_format = options.get("output_format", "wav")
        if output_format not in ("wav", "flac", "mp3"):
            raise InferenceError("INVALID_CONFIGURATION", "Choose WAV, FLAC or MP3 output.")
        verify_model(self.descriptor, self.marker.parent)
        progress({"stage": "validating_input"})
        peak_disk, chunks = 0, 0
        with prepared_audio(input_path, staging, 44100, options, resource_profile="umx") as (pcm, source):
            progress({"stage":"preparing_model_input"})
            started = time.monotonic()
            total = source["normalized"]["frames"]
            chunk, overlap = 441000, 88200
            hop = chunk - overlap
            total_chunks=max(1,(max(total-chunk,0)+hop-1)//hop+1)
            progress({"stage":"separating","completed_units":0,"total_units":total_chunks,"unit":"chunks","metric_key":"umx_chunks"})
            ramp = np.sin((np.arange(overlap, dtype=np.float32) + .5) * np.pi / (2 * overlap)) ** 2
            pending, pending_weight = None, None
            with ExitStack() as stack:
                audio = stack.enter_context(sf.SoundFile(pcm))
                writers = [stack.enter_context(sf.SoundFile(staging / (name + ".wav"), mode="w",
                           samplerate=44100, channels=2, subtype="FLOAT", format="WAV")) for name in STEMS]
                offset = 0
                while offset < total:
                    progress({"stage":"separating","completed_units":chunks,"total_units":total_chunks,"unit":"chunks","metric_key":"umx_chunks"})
                    audio.seek(offset)
                    data = audio.read(min(chunk, total - offset), dtype="float32", always_2d=True)
                    frames = len(data)
                    if frames < 1:
                        raise InferenceError("INVALID_AUDIO", "Decoded UMX-HQ source was truncated.")
                    tensor = torch.from_numpy(data.T.copy())[None]
                    if frames < 4096:
                        tensor = torch.nn.functional.pad(tensor, (0, 4096 - frames))
                    with torch.inference_mode():
                        prediction = self.separator(tensor)[0, :, :, :frames].cpu().numpy()
                    if prediction.shape != (4, 2, frames) or not np.isfinite(prediction).all():
                        raise InferenceError("INVALID_OUTPUT", "UMX-HQ returned invalid real model audio.")
                    progress({"stage":"reassembling_stems","completed_units":chunks,"total_units":total_chunks,"unit":"chunks","metric_key":"umx_chunks"})
                    last = offset + frames == total
                    weight = np.ones(frames, dtype=np.float32)
                    if offset:
                        weight[:overlap] = ramp[:min(overlap, frames)]
                    if not last:
                        weight[-overlap:] = 1 - ramp
                    weighted = prediction * weight[None, None, :]
                    if pending is not None:
                        length = pending.shape[-1]
                        weighted[:, :, :length] += pending
                        weight[:length] += pending_weight
                    commit = frames if last else hop
                    output = weighted[:, :, :commit] / weight[None, None, :commit]
                    if not np.isfinite(output).all():
                        raise InferenceError("INVALID_OUTPUT", "Overlap reconstruction contains non-finite samples.")
                    for index, writer in enumerate(writers):
                        writer.write(output[index].T)
                        writer.flush()
                    pending = weighted[:, :, commit:].copy() if not last else None
                    pending_weight = weight[commit:].copy() if not last else None
                    offset += commit
                    chunks += 1
                    progress({"stage":"separating","completed_units":chunks,"total_units":total_chunks,"unit":"chunks","metric_key":"umx_chunks","processed_frames":offset,"input_frames":total})
                    peak_disk = max(peak_disk, sum(p.stat().st_size for p in staging.rglob("*") if p.is_file()))
            inference_seconds = time.monotonic() - started
            progress({"stage": "validating_outputs"})
            stems = {}
            started = time.monotonic()
            for name in STEMS:
                path = staging / (name + ".wav")
                validate_audio(path, source["normalized"])
                progress({"stage": "exporting"})
                stems[name] = export_stem(path, output_format, source["normalized"])
            export_seconds = time.monotonic() - started
        (staging / "source.json").write_text(json.dumps(source, indent=2), encoding="utf-8")
        (staging / "model.json").write_text(json.dumps({"model_id": self.descriptor["model_id"],
            "revision_id": self.descriptor["revision_id"], "manifest_sha256": revision_digest(self.descriptor),
            "bundle_sha256": self.descriptor["sha256"], "assets": ASSETS, "adapter_id": self.adapter_id,
            "adapter_version": self.adapter_version, "implementation_commit": SOURCE_COMMIT, "settings": self.settings}, indent=2), encoding="utf-8")
        return {"model_id": self.descriptor["model_id"], "revision_id": self.descriptor["revision_id"],
                "effective_device": "cpu", "providers": ["PyTorchCPU"], "acceleration_verified": False,
                "execution_device": {"name": "CPU"}, "gpu_memory": None, "input": source,
                "stems": stems, "output_format": output_format, "assets": deepcopy(ASSETS),
                "timings": {"decode_seconds": source["decode_seconds"], "inference_seconds": inference_seconds,
                            "export_validation_seconds": export_seconds}, "chunks_processed": chunks,
                "observed_peak_staging_bytes": peak_disk,
                "temporary_disk_scope": "Observed staging bytes at chunk boundaries, including decoded PCM and generated WAVs; excludes model storage and transient export encoder buffers.",
                "mono_policy": source["channel_policy"]}
