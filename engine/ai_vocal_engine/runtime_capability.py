"""Versioned runtime capability policy. Discovery never equates imports with model execution."""
import hashlib
from importlib import metadata
import json
from pathlib import Path
import platform
import struct
import sys

ENGINE = Path(__file__).resolve().parents[1]


def matrix():
    value = json.loads((ENGINE / "runtime-profiles.json").read_text(encoding="utf-8"))
    if value.get("schema_version") != 1:
        raise ValueError("Unsupported runtime capability schema.")
    return value


def validate(profile="cpu", native=False):
    policy = matrix()
    candidates = [p for p in policy["profiles"] if p["backend"] == profile
                  and (p["status"] == "verified" or profile != "cpu" and p["status"] == "experimental")]
    selected = next((p for p in candidates if p["python_version"] == platform.python_version()
                     and p["implementation"] == platform.python_implementation() and p["bits"] == struct.calcsize("P") * 8
                     and p["platform"] == sys.platform), None)
    interpreter_compatible = selected is not None
    issues, installed, providers = [], {}, []
    if selected is None:
        issues.append("No verified " + profile + " runtime profile matches this interpreter version/architecture/platform.")
        selected = candidates[0] if candidates else None
    if selected:
        lock = ENGINE / selected["lock_file"]
        if hashlib.sha256(lock.read_bytes()).hexdigest() != selected["lock_sha256"]:
            issues.append("Runtime dependency lock differs from its reviewed profile.")
        for name, expected in selected["packages"].items():
            try:
                actual = metadata.version(name)
            except metadata.PackageNotFoundError:
                actual = None
            installed[name] = actual
            if actual != expected:
                issues.append(f"{name}: expected {expected}, installed {actual or 'missing'}")
        for name in selected["forbidden_packages"]:
            try:
                metadata.version(name)
                issues.append(f"Conflicting distribution {name} is installed in the {profile} environment.")
            except metadata.PackageNotFoundError:
                pass
    if native and not issues:
        try:
            import torch
            import torchvision
            import onnxruntime as ort
            import onnx
            import soundfile
            import samplerate
            import numba
            from numba.core.runtime import _nrt_python
            import librosa
            from audio_separator.separator import Separator
            ort.disable_telemetry_events()
            providers = ort.get_available_providers()
            expected = {"directml": "DmlExecutionProvider", "cuda": "CUDAExecutionProvider", "cpu": "CPUExecutionProvider"}[profile]
            if expected not in providers:
                issues.append("Required execution provider is unavailable: " + expected)
            if profile == "cpu" and torch.version.cuda is not None:
                issues.append("The CPU baseline requires the CPU PyTorch distribution.")
        except Exception as exc:
            issues.append("Native package import failed: " + type(exc).__name__ + ": " + str(exc)[:600])
    return {"schema_version": 1, "profile_id": selected["id"] if selected else None,
            "backend": profile, "runtime_ready": not issues, "python_version": platform.python_version(),
            "profile_status": selected["status"] if selected else "unsupported",
            "implementation": platform.python_implementation(), "architecture_bits": struct.calcsize("P") * 8,
            "environment_type": "venv" if sys.prefix != sys.base_prefix else "base",
            "interpreter": sys.executable, "base_interpreter": getattr(sys, "_base_executable", sys.executable),
            "packages": installed, "issues": issues, "providers": providers,
            "native_imports_checked": native and not issues,
            "interpreter_compatible": interpreter_compatible,
            "model_execution_verified": False,
            "adapter_compatibility": selected.get("models", {}) if selected and not issues else {}}


def contract():
    return {"schema_version": 1, "policy_version": matrix()["policy_version"],
            "inspection_protocol": 2, "validated_runtime": validate("cpu")["runtime_ready"]}
