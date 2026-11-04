"""Curated UVR MDX provider with isolated, explicitly checked ORT backends."""
import gc
import logging
import os
from pathlib import Path
import subprocess

from .model_registry import InferenceError, manifest, runtime_health, sha256, verify_model


from .audio_pipeline import prepared_audio, validate_audio, export_stem
from .stem_contract import contract_for
import json
import time


class MdxCpuProvider:
    adapter_id = "audio-separator-mdx-cpu"
    adapter_version = "1"
    supported_families = ("mdx_net",)

    def __init__(self):
        self.descriptor = {}
        self.separator = None
        self.device = "cpu"
        self.backend = None
        self.native_session = None
        self.scratch = None
        self.evidence_identity = None
        self.revision_lease = None

    def load(self, model_id: str, directory: Path, requested_device: str, scratch: Path | None = None, processing_settings=None, revision_id=None) -> dict:
        from .model_storage import RevisionLease
        self.unload()
        model = manifest(model_id, revision_id)
        self.revision_lease = RevisionLease(directory, model)
        try:
            return self._load(model_id, directory, requested_device, scratch, processing_settings, revision_id)
        except BaseException:
            self.unload()
            raise

    def _load(self, model_id: str, directory: Path, requested_device: str, scratch: Path | None = None, processing_settings=None, revision_id=None) -> dict:
        processing_settings = processing_settings or {"thread_count": 4}
        if not isinstance(processing_settings, dict) or set(processing_settings) != {"thread_count"} or type(processing_settings["thread_count"]) is not int or processing_settings["thread_count"] not in (1, 2, 4):
            raise InferenceError("INVALID_CONFIGURATION", "This MDX adapter supports thread_count 1, 2 or 4; segment 256, batch 1, one worker and FP32 stay fixed.")
        self.device = "cpu" if requested_device in ("auto", "cpu") else requested_device
        if self.device not in ("cpu", "cuda", "directml"):
            raise InferenceError("DEVICE_UNSUPPORTED", "Unknown device preference.")
        model = manifest(model_id, revision_id)
        from .catalog import revision_digest
        self.manifest_sha256 = revision_digest(model)
        if not model["installation_approved"] or model["verification_status"] != "reviewed_development":
            raise InferenceError("MODEL_UNREVIEWED", "The selected revision is not approved for loading.")
        if (model["adapter_id"], model["adapter_version"]) != ("audio-separator-mdx-cpu", "1") or model["family"] != "mdx_net":
            raise InferenceError("MODEL_UNSUPPORTED", "This revision has no implemented adapter. No model was substituted.")
        from .model_inventory import checkpoint_location
        path = checkpoint_location(model, directory)
        path = verify_model(model, path.parent)
        health = runtime_health(self.device)
        if not health["runtime_ready"]:
            raise InferenceError("DEPENDENCY_MISSING", "; ".join(health["issues"]) + ". " + health["remedy"])
        from .media import executable, run_tool
        from threading import Event
        ffmpeg = executable('ffmpeg')
        run_tool([ffmpeg, '-version'], Event(), 10)
        import torch
        import onnx
        import onnxruntime as ort
        ort.disable_telemetry_events()
        from audio_separator.separator import Separator
        backend = None
        torch_device = torch.device("cpu")
        if self.device != "cpu":
            from .runtime_adapters import gpu_adapter
            backend = gpu_adapter(self.device)
            torch_device = backend.prepare_torch()
            if scratch is None or not scratch.is_dir():
                raise InferenceError("INVALID_CONFIGURATION", "GPU runtime requires an owned scratch directory.")
        self.backend, self.scratch = backend, scratch

        # No external tensors, custom operator domains or downloaded executable code.
        graph = onnx.load(str(path), load_external_data=False)
        if any(t.external_data for t in graph.graph.initializer) or any(
                op.domain not in ("", "ai.onnx") for op in graph.opset_import):
            raise InferenceError("MODEL_FORMAT", "External tensor data and custom ONNX operator domains are not allowed.")
        onnx.checker.check_model(graph)
        del graph
        torch.set_num_threads(min(processing_settings["thread_count"], os.cpu_count() or 1))
        os.environ.pop("AUDIO_SEPARATOR_MODEL_DIR", None)

        class LocalCpuSeparator(Separator):
            def check_ffmpeg_installed(self):
                # The selected absolute executable was already checked above. The
                # pinned upstream method only logs a bare-PATH version probe.
                return None

            def setup_accelerated_inferencing_device(self):
                self.torch_device = torch_device
                self.torch_device_cpu = torch.device("cpu")
                self.torch_device_mps = None
                self.onnx_execution_provider = [backend.provider, "CPUExecutionProvider"] if backend else ["CPUExecutionProvider"]

            def download_model_files(self, model_filename):
                if model_filename != model["filename"]:
                    raise InferenceError("UNKNOWN_MODEL", "Unreviewed model request rejected.")
                return model_filename, "MDX", model["display_name"], str(path), None

            def load_model_data_using_hash(self, model_path):
                return dict(model["parameters"])

        self.separator = LocalCpuSeparator(model_file_dir=str(directory), output_format="WAV",
                                           use_soundfile=True, use_autocast=False, use_directml=False,
                                           log_level=logging.WARNING, mdx_params=dict(model["settings"]))
        if backend:
            # Pinned upstream dynamically looks up its MDX class. Replace only that
            # class during construction in this single-job native child, then restore.
            from audio_separator.separator.architectures import mdx_separator
            original = mdx_separator.MDXSeparator
            owner = self
            class ExplicitMdx(original):
                def load_model(instance):
                    instance.uses_pytorch_inference = False
                    owner.native_session = backend.create_session(path, scratch)
                    instance.model_run = lambda spectrum: owner.native_session.run(None, {"input": spectrum.cpu().numpy()})[0]
            mdx_separator.MDXSeparator = ExplicitMdx
            try:
                self.separator.load_model(model_filename=model["filename"])
            finally:
                mdx_separator.MDXSeparator = original
            smoke_evidence = backend.model_smoke(self.native_session)
            providers = self.native_session.session.get_providers()
            self.native_session = None  # Release compatibility session before the actual job.
        else:
            self.separator.load_model(model_filename=model["filename"])
            smoke_evidence = None
        # Pinned Audio Separator captures its ORT session in model_run. Assert the
        # actual native session, rather than claiming CPU from the requested mode.
        closure = self.separator.model_instance.model_run.__closure__ or ()
        sessions = [cell.cell_contents for cell in closure if isinstance(cell.cell_contents, ort.InferenceSession)]
        if not backend and (len(sessions) != 1 or sessions[0].get_providers() != ["CPUExecutionProvider"]):
            self.unload()
            raise InferenceError("DEVICE_MISMATCH", "Could not verify an exclusive CPUExecutionProvider session.")
        self.descriptor = {**model, "local_path": str(path), "availability": "loaded", "verification": "sha256-verified"}
        if not backend: providers = sessions[0].get_providers()
        logging.info("Loaded model=%s device=%s providers=%s", model_id, self.device, providers)
        from .hardware import inventory, execution_identity
        from importlib import metadata
        import platform
        import sys
        runtime = {"profile": self.device, "interpreter": str(Path(sys.executable).resolve()), "available": True,
                   "version": ort.__version__, "providers": ort.get_available_providers(),
                   "python_version": platform.python_version(), "architecture": platform.machine(),
                   "packages": dict(sorted((d.metadata["Name"].lower().replace("_", "-"), d.version) for d in metadata.distributions()))}
        runtime["selected_device"] = backend.device_info if backend else {"name": "CPU"}
        settings = {**model["settings"], **processing_settings, "worker_count": 1, "precision": "fp32"}
        self.evidence_identity = execution_identity(runtime, inventory(), settings, model)
        return {"model_id": model_id, "revision_id": model["revision_id"], "requested_device": requested_device, "effective_device": self.device,
                "providers": providers, "execution_device": backend.device_info if backend else {"name": "CPU"},
                "runtime_version": ort.__version__, "model_smoke_evidence": smoke_evidence, "network_policy": "python-sockets-denied",
                "settings": settings, "evidence_identity": self.evidence_identity,
                "packages": health["packages"], "model_sha256": model["sha256"], "model_path": str(path)}

    def unload(self) -> None:
        self.native_session = None
        self.backend = None
        self.separator = None
        self.descriptor = {}
        if self.revision_lease:
            self.revision_lease.close()
            self.revision_lease = None
        gc.collect()

    def separate(self, input_path: Path, staging: Path, progress, options=None) -> dict:
        if self.separator is None:
            raise InferenceError("MODEL_NOT_LOADED", "Call load_model and await its completion first.")
        options = options or {}
        output_format = options.get("output_format", "wav")
        if output_format not in ("wav", "flac", "mp3"):
            raise InferenceError("INVALID_CONFIGURATION", "Choose WAV, FLAC or MP3 output.")
        progress({"stage": "validating_input"})
        with prepared_audio(input_path, staging, self.descriptor["sample_rate"], options, resource_profile="mdx") as (pcm, source):
            progress({"stage":"preparing_model_input"})
            if self.backend:
                progress({"stage":"initializing_backend","activity":"Initializing inference session; compute verification remains separate"})
                self.native_session = self.backend.create_session(Path(self.descriptor["local_path"]), self.scratch)
            self.separator.output_dir = str(staging)
            self.separator.model_instance.output_dir = str(staging)
            progress({"stage": "separating" if self.device == "cpu" else "separating_" + self.device})
            started = time.monotonic()
            from .native_progress import mdx_iterations
            with mdx_iterations():
                self.separator.separate(str(pcm), custom_output_names={"Vocals": "vocals", "Instrumental": "instrumental"})
            inference_seconds = time.monotonic() - started
            progress({"stage": "validating_outputs"})
            stems = {}
            started = time.monotonic()
            for declaration in contract_for(self.descriptor)["stems"]:
                name = declaration["id"]
                output = staging / (declaration["export_basename"] + ".wav")
                if not output.is_file() or output.is_symlink():
                    raise InferenceError("INVALID_OUTPUT", f"Expected {name}.wav was not created.")
                validate_audio(output, source["normalized"])
                progress({"stage": "exporting"})
                stems[name] = export_stem(output, output_format, source["normalized"])
            export_seconds = time.monotonic() - started
        (staging / "source.json").write_text(json.dumps(source, ensure_ascii=True, indent=2), encoding="utf-8")
        (staging / "model.json").write_text(json.dumps({"model_id": self.descriptor["model_id"], "revision_id": self.descriptor["revision_id"],
            "checkpoint_sha256": self.descriptor["sha256"], "manifest_sha256": self.manifest_sha256,
            "adapter_id": self.descriptor["adapter_id"], "adapter_version": self.descriptor["adapter_version"]}, indent=2), encoding="utf-8")
        providers = self.native_session.session.get_providers() if self.native_session else ["CPUExecutionProvider"]
        evidence = self.native_session.evidence if self.native_session else None
        if self.backend and not evidence:
            raise InferenceError("ACCELERATION_UNVERIFIED", "No actual GPU model execution was observed for this job.")
        self.native_session = None
        gpu_memory = None
        if self.device == "cuda":
            import torch
            gpu_memory = {"torch_peak_allocated_bytes": torch.cuda.max_memory_allocated(),
                          "scope": "PyTorch allocator only; excludes ONNX Runtime and driver allocations."}
        return {"model_id": self.descriptor["model_id"], "revision_id": self.descriptor["revision_id"], "effective_device": self.device, "providers": providers,
                "acceleration_verified": bool(evidence), "execution_evidence": evidence,
                "execution_device": self.backend.device_info if self.backend else {"name": "CPU"},
                "gpu_memory": gpu_memory,
                "input": source, "stems": stems, "output_format": output_format,
                "timings": {"decode_seconds": source["decode_seconds"], "inference_seconds": inference_seconds,
                            "export_validation_seconds": export_seconds}, "mono_policy": source["channel_policy"]}
