"""Restricted tensor inspection for the four exact UMX-HQ artifacts only."""
from collections import OrderedDict
import json
from pathlib import Path
import re

from .model_registry import InferenceError, sha256
from .umx_policy import ASSETS


def load_state(path, asset):
    import torch
    from .vendor.umx.model import OpenUnmix
    from .model_storage import safe_path
    if asset not in ASSETS:
        raise InferenceError("MODEL_FORMAT", "Unreviewed UMX-HQ artifact.")
    path = safe_path(Path(path))
    before = path.stat()
    if not path.is_file() or before.st_size != asset["size_bytes"] or sha256(path) != asset["sha256"]:
        raise InferenceError("MODEL_INTEGRITY", "UMX-HQ artifact size/SHA256 mismatch.")
    # No custom globals, no package-selected class, no unsafe fallback.
    with path.open("rb") as stream:
        state = torch.load(stream, map_location="cpu", weights_only=True)
    model = OpenUnmix(nb_bins=2049, nb_channels=2, hidden_size=512, max_bin=1487)
    expected = model.state_dict()
    legacy = {"sample_rate", "stft.window", "transform.0.window"}
    if type(state) not in (dict, OrderedDict) or set(state) != set(expected) | legacy:
        raise InferenceError("MODEL_FORMAT", "Unexpected UMX-HQ state dictionary keys/container.")
    for key, value in state.items():
        reference = expected.get(key)
        shape = reference.shape if reference is not None else (() if key == "sample_rate" else (4096,))
        dtype = reference.dtype if reference is not None else (torch.int64 if key == "sample_rate" else torch.float32)
        if (type(value) is not torch.Tensor or value.device.type != "cpu" or value.layout != torch.strided
                or tuple(value.shape) != tuple(shape) or value.dtype != dtype or not torch.isfinite(value).all().item()):
            raise InferenceError("MODEL_FORMAT", "Unexpected UMX-HQ tensor shape/dtype/layout/value: " + key)
    if state["sample_rate"].item() != 44100 or any(
            not torch.equal(state[key], torch.hann_window(4096)) for key in ("stft.window", "transform.0.window")):
        raise InferenceError("MODEL_FORMAT", "Legacy UMX-HQ rate/window buffers differ from the reviewed reconstruction.")
    # Only these three audited 2019 preprocessing buffers are projected out.
    # Current core keys are then loaded strictly, not with upstream strict=False.
    model.load_state_dict({key: state[key] for key in expected}, strict=True)
    after = path.stat()
    if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_ino) !=
            (after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_ino) or sha256(path) != asset["sha256"]):
        raise InferenceError("MODEL_INTEGRITY", "UMX-HQ artifact changed during restricted loading.")
    model.freeze()
    return model


def validate_isolated(path, asset, cancelled):
    import json
    import sys
    from .media import run_tool
    code = ("import sys,json;sys.path.insert(0,sys.argv[1]);"
            "from ai_vocal_engine.inference_backend import deny_network;sys.addaudithook(deny_network);"
            "from ai_vocal_engine.umx_checkpoint import load_state;"
            "load_state(sys.argv[2],json.loads(sys.argv[3]));print('umxhq-tensor-contract-valid')")
    try:
        output = run_tool([sys.executable, "-I", "-B", "-c", code, str(Path(__file__).resolve().parents[1]),
                           str(path), json.dumps(asset)], cancelled, 45, output_limit=16384)
        if b"umxhq-tensor-contract-valid" not in output:
            raise ValueError("No restricted validation receipt.")
    except InferenceError as exc:
        if exc.code == "CANCELLED":
            raise
        raise InferenceError("MODEL_FORMAT", "Restricted UMX-HQ validation failed: " + str(exc)[:1024]) from exc


def verify_bundle(model, directory):
    from .catalog import read_json
    from .model_download import owner_identity
    from .model_storage import safe_path
    from .umx_policy import validate_manifest
    assets = validate_manifest(model)
    directory = safe_path(Path(directory))
    marker = directory / "install.json"
    if not directory.is_dir() or not marker.is_file():
        raise InferenceError("MODEL_MISSING", "Install the complete reviewed UMX-HQ bundle through Model Manager.")
    expected_files = {"install.json", *(a["filename"] for a in assets)}
    if {p.name for p in directory.iterdir()} != expected_files:
        raise InferenceError("MODEL_INTEGRITY", "UMX-HQ revision has missing or unexpected files.")
    for path in directory.iterdir():
        safe_path(path)
        if not path.is_file():
            raise InferenceError("MODEL_INTEGRITY", "UMX-HQ revision contains a nonregular file.")
    try:
        data = read_json(marker)
    except (ValueError, TypeError, RecursionError) as exc:
        raise InferenceError("MODEL_INTEGRITY", "UMX-HQ bundle marker is malformed.") from exc
    expected = {"schema_version": 2, **owner_identity(model), "assets": assets}
    if (not isinstance(data, dict) or set(data) != set(expected) | {"transfer_id"} or any(
            json.dumps(data.get(k), sort_keys=True, allow_nan=False, separators=(",", ":")) !=
            json.dumps(v, sort_keys=True, allow_nan=False, separators=(",", ":")) for k, v in expected.items())
            or not isinstance(data.get("transfer_id"), str) or not re.fullmatch(r"[0-9a-f]{32}", data["transfer_id"])):
        raise InferenceError("MODEL_INTEGRITY", "UMX-HQ complete-bundle commit marker differs from the selected revision.")
    for asset in assets:
        path = directory / asset["filename"]
        before = path.stat()
        if before.st_size != asset["size_bytes"] or sha256(path) != asset["sha256"]:
            raise InferenceError("MODEL_INTEGRITY", "UMX-HQ bundle artifact size/SHA256 mismatch.")
        after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_ino):
            raise InferenceError("MODEL_INTEGRITY", "UMX-HQ bundle changed during verification.")
    return marker
