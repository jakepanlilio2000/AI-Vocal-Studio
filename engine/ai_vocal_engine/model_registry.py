"""Curated, local-only discovery. No AI imports at startup."""
from copy import deepcopy
import hashlib
from importlib import metadata
import json
from pathlib import Path
import sys

ENGINE_ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "uvr-mdx-net-inst-hq-3"
MODEL_REVISION = "uvr-hq3-20261031"


class InferenceError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def local_path(value, label: str) -> Path:
    if not isinstance(value, str) or not value or len(value) > 4096 or value.startswith(("\\\\", "//")):
        raise InferenceError("INVALID_PATH", f"{label} must be an absolute local path.")
    path = Path(value)
    if not path.is_absolute() or "://" in value:
        raise InferenceError("INVALID_PATH", f"{label} must be an absolute local path.")
    resolved = path.resolve()
    if str(resolved).startswith(("\\\\", "//")):
        raise InferenceError("INVALID_PATH", f"{label} cannot resolve to a network path.")
    return resolved


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest(model_id=MODEL_ID, revision_id=None) -> dict:
    from .catalog import load_catalog
    # Legacy v2 callers without a revision retain exactly the original checkpoint.
    # An ID alone must never mean 'latest' when another revision is added.
    if revision_id is None:
        if model_id != MODEL_ID:
            raise InferenceError("REVISION_REQUIRED", "Select an exact model revision. No model was substituted.")
        revision_id = MODEL_REVISION
    try:
        catalog = load_catalog()
    except (ValueError, TypeError, KeyError, OSError, RecursionError) as exc:
        raise InferenceError("CATALOG_INVALID", str(exc)) from exc
    for model in catalog["models"]:
        if model["model_id"] == model_id and model["revision_id"] == revision_id:
            return deepcopy(model)
    raise InferenceError("UNKNOWN_MODEL", "The exact model ID/revision is unavailable. No checkpoint was substituted.")


def verify_model(model: dict, directory: Path) -> Path:
    if "assets" in model:
        from .umx_checkpoint import verify_bundle
        return verify_bundle(model, directory)
    from .catalog import safe_filename
    if not safe_filename(model.get("filename")):
        raise InferenceError("MODEL_FORMAT", "Unsafe or unreviewed checkpoint filename.")
    path = directory / model["filename"]
    if not path.is_file():
        raise InferenceError("MODEL_MISSING", "Install the exact approved revision through Model Manager; see README.md.")
    if path.is_symlink() or model["size_bytes"] is not None and path.stat().st_size != model["size_bytes"] or sha256(path) != model["sha256"]:
        raise InferenceError("MODEL_INTEGRITY", "Checkpoint size/SHA256 mismatch. Reinstall the reviewed checkpoint.")
    return path


def describe_model(directory: Path) -> dict:
    model = manifest()
    model["local_path"] = str(directory / model["filename"])
    try:
        verify_model(model, directory)
        model.update(availability="installed", verification="sha256-verified")
    except (InferenceError, OSError) as exc:
        model.update(availability="missing" if getattr(exc, "code", "") == "MODEL_MISSING" else "invalid",
                     verification="not-verified", availability_message=str(exc))
    return model


def runtime_health(profile="cpu") -> dict:
    if profile not in ("cpu", "cuda", "directml"):
        raise InferenceError("DEVICE_UNSUPPORTED", "Unknown runtime profile.")
    policy = json.loads((ENGINE_ROOT / f"runtime-{profile}.json").read_text(encoding="utf-8"))
    from .runtime_capability import validate
    capability = validate(profile)
    issues, installed = list(capability["issues"]), {}
    # Keep the compact legacy health presentation while the versioned capability
    # profile validates the complete distribution set and conflicting runtimes.
    installed = {name: capability["packages"].get(name) for name in policy["packages"]}
    return {"runtime_ready": not issues, "packages": installed, "issues": issues,
            "runtime_capability": {k: capability[k] for k in ("schema_version", "profile_id", "python_version", "architecture_bits", "environment_type")},
            "remedy": ("Follow the manual CPU environment instructions in README.md; then Detect Again in Settings." if profile == "cpu" else
                       f"Follow the reviewed {profile} profile instructions in README.md in a separate environment.") if issues else None}


def select_device(requested: str) -> str:
    """Legacy CPU-baseline resolver; optional adapters are verified by the native runtime boundary."""
    if requested not in ("auto", "cpu"):
        raise InferenceError("DEVICE_UNSUPPORTED", "DirectML is unvalidated for this checkpoint. Select CPU or Auto; the model will not change.")
    return "cpu"
