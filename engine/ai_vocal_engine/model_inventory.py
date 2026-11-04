"""Offline inventory with short-lived discovery cache. Native loads always rehash."""
from collections import OrderedDict
from copy import deepcopy
import json
from pathlib import Path
from threading import Lock
import time
import sys
from threading import Event

from .catalog import ADAPTERS, ImmutableCatalogRegistry, catalog_files, revision_digest
from .model_registry import InferenceError, runtime_health, sha256


def checkpoint_location(model, root):
    candidate = root / model["model_id"] / model["revision_id"] / (model["filename"] or "unreviewed")
    revision_directory = root / model["model_id"] / model["revision_id"]
    if model["legacy_flat_layout"] and not revision_directory.exists() and not revision_directory.is_symlink():
        candidate = root / model["filename"]
    for path in (candidate, *candidate.parents):
        if path == root:
            break
        if path.is_symlink() or path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            raise InferenceError("MODEL_INTEGRITY", "Checkpoint paths may not use symbolic links or reparse points.")
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise InferenceError("MODEL_INTEGRITY", "Checkpoint resolves outside its model root.")
    return candidate


class InstalledModelInventory:
    def __init__(self):
        self.registry = ImmutableCatalogRegistry()
        self.lock = Lock()
        self.cache = OrderedDict()
        self.backend_cache = None

    def backend_health(self, force=False):
        health = runtime_health()
        if not health["runtime_ready"]:
            return health
        signature = (str(Path(sys.executable).resolve()), health["packages"])
        with self.lock:
            cached = self.backend_cache
            if not force and cached and cached[0] == signature and time.monotonic() - cached[1] < 30:
                return deepcopy(cached[2])
        try:
            from .media import run_tool
            code = ("import sys; sys.path.insert(0,sys.argv[1]); from ai_vocal_engine.inference_backend import deny_network; sys.addaudithook(deny_network); "
                    "import torch,onnxruntime as o; from audio_separator.separator import Separator; o.disable_telemetry_events(); "
                    "assert 'CPUExecutionProvider' in o.get_available_providers(); print('cpu-backend-ready')")
            run_tool([sys.executable, "-I", "-c", code, str(Path(__file__).resolve().parents[1])], Event(), 10, output_limit=16384)
        except (InferenceError, OSError) as exc:
            health = {**health, "runtime_ready": False, "issues": ["CPU native backend probe failed: " + str(exc)]}
        with self.lock:
            self.backend_cache = (deepcopy(signature), time.monotonic(), deepcopy(health))
        return health

    def catalog(self):
        try:
            data, sources, seals = catalog_files()
            with self.lock:
                return self.registry.accept(data, sources, seals)
        except (ValueError, TypeError, KeyError, OSError, RecursionError) as exc:
            raise InferenceError("CATALOG_INVALID", str(exc)) from exc

    def verify(self, model, path, force=False):
        if "assets" in model:
            from .model_registry import verify_model
            verify_model(model, path.parent)
            return "sha256-verified"  # Rehash every asset; marker caching cannot hide missing/changed weights.
        before = path.stat()
        signature = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        key = (str(path), model["sha256"])
        now = time.monotonic()
        with self.lock:
            hit = self.cache.get(key)
            if not force and hit and hit[0] == signature and now - hit[1] < 30:
                self.cache.move_to_end(key)
                return "cached-sha256-verified"
        if model["size_bytes"] is not None and before.st_size != model["size_bytes"]:
            raise InferenceError("MODEL_INTEGRITY", "Checkpoint byte size differs from the immutable manifest.")
        if sha256(path) != model["sha256"]:
            raise InferenceError("MODEL_INTEGRITY", "Checkpoint SHA256 differs from the immutable revision.")
        after = path.stat()
        if signature != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise InferenceError("MODEL_INTEGRITY", "Checkpoint changed during verification.")
        with self.lock:
            self.cache[key] = (signature, now)
            self.cache.move_to_end(key)
            while len(self.cache) > 128:
                self.cache.popitem(last=False)
        return "sha256-verified"

    def describe(self, model, root, health, force=False):
        result = deepcopy(model)
        result["manifest_sha256"] = revision_digest(model)
        from .stem_contract import contract_for
        result["output_contract"] = contract_for(model)
        result.update(local_path="", inventory_state="missing", availability="missing", verification="not-verified",
                      availability_message="Model directory does not exist.")
        state, reason = "missing", result["availability_message"]
        try:
            path = checkpoint_location(model, root)
            result["local_path"] = str(path)
            if not model["installation_approved"] or model["verification_status"] == "unreviewed":
                state, reason = "unreviewed", "Required source/integrity/license facts are not approved; installation and loading are unavailable."
            elif not ADAPTERS[(model["adapter_id"], model["adapter_version"])][1]:
                state, reason = "unsupported", "This architecture has a declared adapter contract but no implemented inference adapter."
            elif not root.is_dir():
                state, reason = "missing", "Model storage directory does not exist; no files were created."
            elif not path.is_file():
                if "assets" in model and path.parent.exists():
                    state, reason = "corrupt", "Incomplete bundle revision: the complete-bundle marker is missing. No partial revision can be loaded."
                else:
                    state, reason = "available_for_download", "Reviewed checkpoint is not installed. Download explicitly in Model Manager; network access is required only for the transfer."
            else:
                result["verification"] = self.verify(model, path, force)
                if not health["runtime_ready"] or model["cpu_support"] == "unsupported":
                    state, reason = "installed_incompatible", "Checkpoint integrity verified, but the required CPU backend is unavailable: " + "; ".join(health["issues"])
                else:
                    state, reason = "installed_verified", "Installed immutable revision; checkpoint integrity and CPU package policy verified. Native execution is validated on load."
        except (InferenceError, OSError) as exc:
            state, reason = "corrupt", str(exc)
        reason = reason[:1024]
        from .inference_supervisor import runtime_python
        optional = []
        for backend in ("cuda", "directml"):
            try:
                runtime_python(backend)
                optional.append(backend + ": optional interpreter configured; native model execution remains unverified until explicitly run.")
            except InferenceError:
                optional.append(backend + ": optional runtime unavailable/unconfigured.")
        result.update(inventory_state=state, availability="installed" if state == "installed_verified" else "invalid" if state == "corrupt" else "missing",
                      availability_message=reason,
                      compatibility_summary=("Current CPU backend: " + ("ready" if health["runtime_ready"] else "unavailable") + ". Native checkpoint execution is checked on load.\n"
                          + "\n".join(optional) + "\nRecorded model evidence:\n"
                          + "\n".join(f"{key}: {value['status']} — {value['evidence']}" for key, value in model["backend_compatibility"].items())),
                      memory_summary=model["memory_requirements"]["measurement_scope"],
                      settings_summary=json.dumps(model["settings"], sort_keys=True),
                      required_adapter=f"{model['adapter_id']} / {model['adapter_version']}",
                      license_summary=f"{model['license']} — {model['license_status']}; redistribution {'approved' if model['redistribution_approved'] else 'NOT approved'}")
        return result

    def page(self, root, offset=0, force=False):
        if type(offset) is not int or offset < 0:
            raise InferenceError("INVALID_REQUEST", "Catalog cursor must be a nonnegative integer.")
        if type(force) is not bool:
            raise InferenceError("INVALID_REQUEST", "force_verify must be a boolean.")
        catalog = self.catalog()
        models = catalog["models"]
        if offset > len(models):
            raise InferenceError("INVALID_REQUEST", "Catalog cursor is outside this snapshot.")
        health = self.backend_health(force)
        items = []
        for model in models[offset:offset + 5]:
            item = self.describe(model, root, health, force)
            item["is_default"] = {"model_id": model["model_id"], "revision_id": model["revision_id"]} == catalog["default_selection"]
            if len(json.dumps(items + [item], ensure_ascii=True).encode()) > 56000:
                if items:
                    break
                raise InferenceError("CATALOG_INVALID", "Revision details exceed the catalog page byte budget; shorten metadata or storage path.")
            items.append(item)
        cursor = offset + len(items)
        return {"schema_version": 2, "catalog_version": catalog["catalog_version"], "models": items,
                "next_cursor": cursor if cursor < len(models) else None, "total_revisions": len(models)}
