"""Local benchmark evidence selection. Always recheck the backend during loading."""
import hashlib
import json
import math
import os
from pathlib import Path

from .hardware import inventory, runtime_probe, execution_identity
from .inference_supervisor import runtime_python
from .model_registry import ENGINE_ROOT, InferenceError, local_path, manifest, verify_model


def environment_fingerprint(host: dict, profile: str) -> str:
    policy = json.loads((ENGINE_ROOT / f"runtime-{profile}.json").read_text(encoding="utf-8"))
    identity = {"cpu": host.get("cpu_name"), "os": host.get("os_version"), "processors": host.get("logical_processors"),
                "gpus": host.get("gpu_devices"), "dxgi": host.get("dxgi_adapters"), "packages": policy["packages"]}
    return hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def choose_auto(model_id: str, settings=None, revision_id=None) -> dict:
    default = {"device": "cpu", "reason": "No matching verified local benchmark evidence; using CPU."}
    value = os.environ.get("AVS_BENCHMARK_REPORT")
    if not value: return default
    try:
        path = local_path(value, "benchmark report")
        if not path.is_file() or path.stat().st_size > 1024 * 1024: return default
        report = json.loads(path.read_text(encoding="utf-8"))
        model = manifest(model_id, revision_id)
        if report.get("schema_version") != 2:
            return {"device": "cpu", "reason": "Benchmark lacks current exact-identity schema 2 evidence; remeasure or select CPU."}
        if report.get("model_sha256") != model["sha256"] or report.get("model_id") != model_id:
            return default
        if report.get("processing_settings", {"thread_count": 4}) != (settings or {"thread_count": 4}): return default
        host = inventory()
        candidates = []
        for row in report.get("runs", []):
            device = row.get("effective_device")
            if device not in model["supported_devices"]:
                continue
            if device not in ("cpu", "cuda", "directml") or row.get("requested_device") != device or not row.get("output_verified"):
                continue
            if device != "cpu" and (not row.get("acceleration_verified") or host.get("issues")):
                continue
            elapsed = row.get("total_seconds")
            if type(elapsed) not in (float, int) or not math.isfinite(elapsed) or elapsed <= 0: continue
            if row.get("environment_fingerprint") != environment_fingerprint(host, device): continue
            python = runtime_python(device)
            runtime = runtime_probe(python, device)
            if runtime.get("version") != row.get("runtime_version"): continue
            expected_settings = {**model["settings"], **(settings or {"thread_count": 4}), "worker_count": 1, "precision": "fp32"}
            identity = execution_identity(runtime, host, expected_settings, model)
            if not identity or row.get("evidence_identity") != identity: continue
            checkpoint = local_path(row.get("checkpoint_path"), "benchmark checkpoint")
            if verify_model(model, checkpoint.parent) != checkpoint: continue
            candidates.append((elapsed, device))
        if candidates:
            _, device = min(candidates)
            return {"device": device, "reason": "Selected using matching local checkpoint/runtime/hardware/driver benchmark evidence; execution will be rechecked."}
    except (InferenceError, OSError, ValueError, TypeError, KeyError):
        pass
    return default
