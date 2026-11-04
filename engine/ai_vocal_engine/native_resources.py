"""Journaled native-runtime scratch, distinct from outputs and model transfers."""
from contextlib import ExitStack
import hmac
import os
from pathlib import Path
import re
import time
import uuid

from .model_registry import InferenceError
from .model_storage import atomic_json, safe_path
from .ownership import DirectoryPins, FileLease, file_identity, identity_matches, process_identity, process_status, read_metadata, utc
from .staging_recovery import RecoveryStore, canonical, HEX


class NativeScratch:
    def __init__(self, root=None):
        self.store = RecoveryStore(root)
        self.id = uuid.uuid4().hex
        self.directory = safe_path(self.store.root / "native-scratch")
        self.directory.mkdir(exist_ok=True)
        self.records = safe_path(self.store.root / "native-jobs")
        self.records.mkdir(exist_ok=True)
        path = safe_path(self.directory / self.id)
        self.lease = FileLease(self.store.root / "leases" / (self.id + ".native-controller.lock"))
        path.mkdir()
        self.value = {"schema_version": 1, "product": "AIVocalStudio.NativeScratch", "id": self.id,
                      "root_id": self.store.owner["root_id"], "path": str(path), "identity": file_identity(path),
                      "controller": process_identity(), "writers": [], "state": "active", "created_utc": utc()}
        claims = {k: v for k, v in self.value.items() if k not in ("writers", "state")}
        atomic_json(path / "owner.json", {"claims": claims, "hmac": self.store.sign(claims)})
        self.write(self.store, self.value)
        self.name = str(path)

    @staticmethod
    def write(store, value):
        raw = dict(value);raw.pop("hmac", None)
        destination = store.root / ("history" if raw["state"] == "reclaimed" else "native-jobs") / (raw["id"] + ".native.json")
        atomic_json(destination, {**raw, "hmac": store.sign(raw)})
        if raw["state"] == "reclaimed":
            (store.root / "native-jobs" / destination.name).unlink(missing_ok=True)

    @staticmethod
    def read(store, identity):
        if not isinstance(identity, str) or not HEX.fullmatch(identity):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Invalid native resource identity.")
        value = read_metadata(store.root / "native-jobs" / (identity + ".native.json"))
        signature = value.pop("hmac", None)
        expected = {"schema_version", "product", "id", "root_id", "path", "identity", "controller", "writers", "state", "created_utc"}
        if set(value) != expected or type(value["schema_version"]) is not int or value["schema_version"] != 1 or value["product"] != "AIVocalStudio.NativeScratch" or value["root_id"] != store.owner["root_id"] or value["id"] != identity or value["state"] not in ("active", "reclaiming") or not isinstance(signature, str) or not hmac.compare_digest(signature, store.sign(value)):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Native resource journal failed authentication/schema validation.")
        if Path(value["path"]) != store.root / "native-scratch" / identity or not isinstance(value["writers"], list) or len(value["writers"]) > 1:
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Native resource path/writer metadata is invalid.")
        return value

    @staticmethod
    def reclaim(store, identity, byte_limit, own=False):
        with FileLease(store.root / ".store.lock", 3), ExitStack() as leases, DirectoryPins() as pins:
            value = NativeScratch.read(store, identity)
            leases.enter_context(FileLease(store.root / "leases" / (identity + ".native-controller.lock")))
            leases.enter_context(FileLease(store.root / "leases" / (identity + ".native-writer.lock")))
            if not own and process_status(value["controller"]) not in ("dead", "reused") or any(process_status(p) not in ("dead", "reused") for p in value["writers"]):
                raise InferenceError("RESOURCE_IN_USE", "Native scratch owner is still live or uncertain.")
            path = safe_path(Path(value["path"]))
            pins.acquire(path.parent)
            if not path.exists():
                value["state"] = "reclaimed";NativeScratch.write(store, value)
                return {"resource_id": identity, "action": "native_already_absent", "bytes": 0}
            pins.acquire(path)
            if not identity_matches(path,value["identity"]):
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Native scratch directory identity changed.")
            owner = path / "owner.json"
            if value["state"] == "reclaiming" and not owner.exists() and not any(os.scandir(path)):
                pins.release(path);path.rmdir();value["state"] = "reclaimed";NativeScratch.write(store, value)
                return {"resource_id": identity, "action": "native_empty_tail_reclaimed", "bytes": 0}
            marker = read_metadata(owner);claims = {k: v for k, v in value.items() if k not in ("writers", "state")}
            if set(marker) != {"claims", "hmac"} or canonical(marker["claims"]) != canonical(claims) or not isinstance(marker["hmac"], str) or not hmac.compare_digest(marker["hmac"], store.sign(claims)):
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Native scratch marker changed.")
            files, total = [], 0
            for entry in os.scandir(path):
                file = safe_path(Path(entry.path))
                if not file.is_file() or file.name != "owner.json" and not re.fullmatch(r"ort-[0-9a-f]{32}[^/\\]*\.json", file.name):
                    raise InferenceError("OWNERSHIP_UNCERTAIN", "Unrecognized native scratch contents retained.")
                files.append(file);total += file.stat().st_size
                if len(files) > 128 or total > byte_limit:
                    raise InferenceError("RECOVERY_LIMIT", "Native scratch recovery limit exceeded.")
            value["state"] = "reclaiming";NativeScratch.write(store, value)
            for file in files:
                if file.name != "owner.json":safe_path(file).unlink()
            owner.unlink();pins.release(path);path.rmdir();value["state"] = "reclaimed";NativeScratch.write(store, value)
            return {"resource_id": identity, "action": "native_scratch_reclaimed", "bytes": total}

    def cleanup(self):
        self.lease.close();deadline = time.monotonic() + 3
        while True:
            try:return self.reclaim(self.store, self.id, 64 * 1024**2, own=True)
            except InferenceError as exc:
                if exc.code != "RESOURCE_IN_USE" or time.monotonic() >= deadline:raise
                time.sleep(.05)


class NativeScratchWriter:
    def __init__(self, root, identity, parent_pid):
        self.store = RecoveryStore(root)
        with FileLease(self.store.root / ".store.lock", 3):
            value = NativeScratch.read(self.store, identity)
            if canonical(value["controller"]) != canonical(process_identity(parent_pid)) or process_status(value["controller"]) != "live":
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Native scratch belongs to a different/dead controller.")
            path = safe_path(Path(value["path"]))
            if not identity_matches(path,value["identity"]):
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Native writer scratch identity changed.")
            marker = read_metadata(path / "owner.json");claims = {k: v for k, v in value.items() if k not in ("writers", "state")}
            if set(marker) != {"claims", "hmac"} or canonical(marker["claims"]) != canonical(claims) or not isinstance(marker["hmac"], str) or not hmac.compare_digest(marker["hmac"], self.store.sign(claims)):
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Native writer scratch marker changed.")
            self.lease = FileLease(self.store.root / "leases" / (identity + ".native-writer.lock"))
            value["writers"] = [process_identity()]
            NativeScratch.write(self.store, value)

    def close(self):
        self.lease.close()
