"""Versioned, signed stage ownership and bounded deliberate recovery. Never scan user output folders."""
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import hmac
import json
import itertools
import os
from pathlib import Path
import re
import secrets
import time
import uuid

from .model_registry import InferenceError
from .model_storage import atomic_json, promote, safe_path
from .ownership import DirectoryPins, FileLease, default_state_root, file_identity, identity_matches, process_identity, process_status, read_metadata, utc

PRODUCT = "AIVocalStudio.StageRecovery"
HEX = re.compile(r"^[0-9a-f]{32}$")
MAX_RECORDS = 64
MAX_FILES = 4096
MAX_BYTES = 512 * 1024**2
CLAIMS = {"schema_version", "product", "root_id", "job_id", "attempt_id", "session_id", "created_utc", "model_id",
          "revision_id", "manifest_sha256", "stage", "stage_identity", "output_root", "output_identity", "controller", "stem_names"}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class RecoveryStore:
    def __init__(self, root=None):
        self.root = safe_path(Path(root) if root else default_state_root())
        self.root.mkdir(parents=True, exist_ok=True)
        with FileLease(self.root / ".store.lock", 3):
            marker = self.root / "owner.json"
            if not marker.exists():
                if set(p.name for p in self.root.iterdir()) - {".store.lock"}:
                    raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery state root has unrelated contents and no ownership marker.")
                atomic_json(marker, {"schema_version": 1, "product": PRODUCT, "root_id": uuid.uuid4().hex,
                                     "identity": file_identity(self.root), "key": secrets.token_hex(32)})
            owner = read_metadata(marker)
            if set(owner) != {"schema_version", "product", "root_id", "identity", "key"} or type(owner["schema_version"]) is not int or owner["schema_version"] != 1 or owner["product"] != PRODUCT or not identity_matches(self.root,owner["identity"]) or not HEX.fullmatch(owner["root_id"]) or not re.fullmatch(r"[0-9a-f]{64}", owner["key"]):
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery root identity is invalid.")
            self.owner = owner
            for name in ("jobs", "leases", "diagnostics", "history", "native-jobs"):
                safe_path(self.root / name).mkdir(exist_ok=True)

    def sign(self, value):
        return hmac.new(bytes.fromhex(self.owner["key"]), canonical(value), hashlib.sha256).hexdigest()

    def retention(self, settings=None):
        """Only authenticated, known temporary resources are eligible; history is never aged out."""
        updating=settings is not None
        path = safe_path(self.root / '.retention-policy.json')
        if settings is None and path.exists():
            saved = read_metadata(path);signature=saved.pop('hmac',None)
            if not isinstance(signature,str) or not hmac.compare_digest(signature,self.sign(saved)) or saved.get('root_id')!=self.owner['root_id'] or saved.get('schema_version')!=1:
                raise InferenceError('RETENTION_POLICY','Retention policy authentication failed; automatic cleanup is refused.')
            settings=saved.get('settings')
        value = settings if settings is not None else {'max_records':64,'max_bytes':MAX_BYTES,'minimum_age_hours':0}
        bounds={'max_records':(1,256),'max_bytes':(1,2*1024**3),'minimum_age_hours':(0,8760)}
        if not isinstance(value,dict) or set(value)!=set(bounds) or any(type(value[k]) is not int or not bounds[k][0]<=value[k]<=bounds[k][1] for k in bounds):
            raise InferenceError('RETENTION_POLICY','Invalid bounded owned-temporary retention policy.')
        if updating:
            saved={'schema_version':1,'root_id':self.owner['root_id'],'settings':value};saved['hmac']=self.sign(saved)
            with FileLease(self.root / '.retention.lock',3):atomic_json(path,saved)
        return value

    def write(self, value):
        record = dict(value)
        record.pop("hmac", None)
        record["hmac"] = self.sign(record)
        active = self.root / "jobs" / (record["attempt_id"] + ".json")
        destination = self.root / "history" / active.name if record["state"] in ("published", "reclaimed") else active
        atomic_json(destination, record)
        if destination != active:
            active.unlink(missing_ok=True)
        return record

    def read(self, attempt):
        if not isinstance(attempt, str) or not HEX.fullmatch(attempt):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Invalid recovery identifier.")
        path = self.root / "jobs" / (attempt + ".json")
        value = read_metadata(path if path.exists() else self.root / "history" / path.name)
        signature = value.pop("hmac", None)
        if not isinstance(signature, str) or not hmac.compare_digest(signature, self.sign(value)):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery journal authentication failed.")
        if set(value) != CLAIMS | {"state", "writers", "updated_utc", "reclaimed_bytes"} or type(value["schema_version"]) is not int or value["schema_version"] != 1 or value["product"] != PRODUCT or value["root_id"] != self.owner["root_id"]:
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Unsupported recovery journal schema.")
        for name in ("job_id", "attempt_id", "session_id"):
            if not isinstance(value[name], str) or not HEX.fullmatch(value[name]):
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery identifiers are invalid.")
        if datetime.fromisoformat(value["created_utc"]).tzinfo is None or datetime.fromisoformat(value["updated_utc"]).tzinfo is None:
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery timestamps must identify their timezone.")
        from .model_registry import manifest
        from .catalog import revision_digest
        from .stem_contract import contract_for
        model = manifest(value["model_id"], value["revision_id"])
        if value["manifest_sha256"] != revision_digest(model) or canonical(value["stem_names"]) != canonical([s["export_basename"] for s in contract_for(model)["stems"]]):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery model identity differs from its sealed catalog revision.")
        if type(value["reclaimed_bytes"]) is not int or value["reclaimed_bytes"] < 0:
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery byte counter is invalid.")
        if value["attempt_id"] != attempt or value["state"] not in ("writing", "ready", "published", "failed", "reclaiming", "reclaimed") or not isinstance(value["writers"], list) or len(value["writers"]) > 8:
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Recovery state is invalid.")
        root, stage = safe_path(Path(value["output_root"])), safe_path(Path(value["stage"]))
        expected = ".avs-" + value["job_id"] + "-" + attempt + ".partial"
        if stage.parent != root or stage.name != expected or not identity_matches(root,value["output_identity"]) or root == self.root or root.is_relative_to(self.root):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Owned stage/output path identity changed.")
        return value

    def claims(self, value):
        return {k: value[k] for k in CLAIMS}

    def validate_stage(self, value, path=None):
        stage = safe_path(Path(path or value["stage"]))
        if not stage.is_dir() or not identity_matches(stage,value["stage_identity"]):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Owned stage filesystem identity changed.")
        marker = read_metadata(stage / ".avs-owner.json")
        expected = self.claims(value)
        if set(marker) != {"claims", "hmac"} or canonical(marker["claims"]) != canonical(expected) or not isinstance(marker["hmac"], str) or not hmac.compare_digest(marker["hmac"], self.sign(expected)):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Stage marker does not match authenticated ownership.")
        return stage

    def contents(self, value, byte_limit, pins):
        stage = self.validate_stage(value)
        allowed = {".avs-owner.json", ".avs-publication.json", ".avs-publication.pending", "source.json", "model.json"} | {s + "." + ext for s in value["stem_names"] for ext in ("wav", "flac", "mp3")}
        files, directories, total = [], [], 0
        for item in os.scandir(stage):
            entry = Path(item.path)
            safe_path(entry)
            if entry.is_dir():
                if not (entry.name.startswith(".decode-") or entry.name.startswith(".export-check-")):
                    raise InferenceError("OWNERSHIP_UNCERTAIN", "Unrecognized directory in owned stage; retained.")
                directories.append(entry)
                pins.acquire(entry)
                for child_item in os.scandir(entry):
                    child = Path(child_item.path)
                    safe_path(child)
                    if not child.is_file() or child.name not in ("input.wav", "decoded.wav"):
                        raise InferenceError("OWNERSHIP_UNCERTAIN", "Unexpected temporary contents; retained.")
                    files.append(child)
                    if len(files) > MAX_FILES:
                        raise InferenceError("RECOVERY_LIMIT", "Recovery file-count limit exceeded.")
            elif entry.is_file() and entry.name in allowed:
                files.append(entry)
            else:
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Unrelated or unrecognized stage contents; retained.")
            if len(files) > MAX_FILES:
                raise InferenceError("RECOVERY_LIMIT", "Recovery file-count limit exceeded.")
        for file in files:
            total += file.stat().st_size
            if total > byte_limit:
                raise InferenceError("RECOVERY_LIMIT", "Recovery byte limit exceeded; request deliberate bounded recovery.")
        return files, directories, total

    def reclaim(self, attempt, byte_limit=MAX_BYTES, own_session=None):
        with FileLease(self.root / ".store.lock", 3), ExitStack() as stack, DirectoryPins() as pins:
            value = self.read(attempt)
            if value["state"] in ("published", "reclaimed"):
                return {"attempt_id": attempt, "action": "already_" + value["state"], "bytes": 0}
            stack.enter_context(FileLease(self.root / "leases" / (attempt + ".controller.lock")))
            stack.enter_context(FileLease(self.root / "leases" / (attempt + ".writer.lock")))
            if own_session != value["session_id"]:
                if process_status(value["controller"]) not in ("dead", "reused"):
                    raise InferenceError("RESOURCE_IN_USE", "Owning controller is live or its identity is uncertain.")
                stack.enter_context(FileLease(self.root / "leases" / (value["session_id"] + ".session.lock")))
            if any(process_status(p) not in ("dead", "reused") for p in value["writers"]):
                raise InferenceError("RESOURCE_IN_USE", "An owning writer remains live or uncertain.")
            stage = Path(value["stage"])
            pins.acquire(stage.parent)
            if not stage.exists():
                final = stage.parent / ("separation-" + value["job_id"])
                if final.exists():
                    pins.acquire(final)
                    self.validate_stage(value, final)
                    value["state"], value["updated_utc"] = "published", utc()
                    self.write(value)
                    return {"attempt_id": attempt, "action": "publication_retained", "bytes": 0}
                value["state"], value["updated_utc"] = "reclaimed", utc()
                self.write(value)
                return {"attempt_id": attempt, "action": "already_absent", "bytes": 0}
            pins.acquire(stage)
            if value["state"] == "reclaiming" and not (stage / ".avs-owner.json").exists() and identity_matches(stage,value["stage_identity"]) and not any(os.scandir(stage)):
                pins.release(stage)
                stage.rmdir()
                value.update(state="reclaimed", updated_utc=utc())
                self.write(value)
                return {"attempt_id": attempt, "action": "reclaimed_empty_tail", "bytes": value["reclaimed_bytes"]}
            files, directories, total = self.contents(value, byte_limit, pins)
            value["state"], value["updated_utc"] = "reclaiming", utc()
            self.write(value)
            # Delete only the validated flat owned layout, retaining the marker
            # until last so a crash half way through remains recoverable.
            for file in files:
                if file.name != ".avs-owner.json":
                    length = file.stat().st_size
                    safe_path(file).unlink()
                    value["reclaimed_bytes"] += length
                    self.write(value)
            for directory in directories:
                pins.release(directory)
                safe_path(directory).rmdir()
            self.validate_stage(value)
            value["reclaimed_bytes"] += (stage / ".avs-owner.json").stat().st_size
            self.write(value)
            (stage / ".avs-owner.json").unlink()
            pins.release(stage)
            stage.rmdir()
            value.update(state="reclaimed", updated_utc=utc())
            self.write(value)
            return {"attempt_id": attempt, "action": "reclaimed", "bytes": value["reclaimed_bytes"]}

    def recover(self, limit=None, byte_limit=None, cancelled=None):
        policy=self.retention()
        limit=policy['max_records'] if limit is None else limit
        byte_limit=policy['max_bytes'] if byte_limit is None else byte_limit
        if type(limit) is not int or not 1 <= limit <= 256 or type(byte_limit) is not int or not 1 <= byte_limit <= 2 * 1024**3:
            raise InferenceError("INVALID_REQUEST", "Recovery limits are outside the deliberate bounds.")
        actions, reclaimed = [], 0
        records = itertools.islice((Path(p.path) for p in os.scandir(self.root / "jobs") if p.name.endswith(".json")), limit)
        for path in records:
            if cancelled is not None and cancelled.is_set():
                break
            try:
                saved=self.read(path.stem)
                if (datetime.now(timezone.utc)-datetime.fromisoformat(saved['created_utc'])).total_seconds()<policy['minimum_age_hours']*3600:
                    actions.append({'attempt_id':path.stem,'action':'retained_by_minimum_age','bytes':0});continue
                result = self.reclaim(path.stem, byte_limit - reclaimed)
                reclaimed += result["bytes"]
                actions.append(result)
            except (InferenceError, OSError, ValueError, TypeError, KeyError) as exc:
                actions.append({"attempt_id": path.stem[:64], "action": "retained", "code": getattr(exc, "code", "OWNERSHIP_UNCERTAIN"), "reason": str(exc)[:220], "bytes": 0})
        if len(actions) < limit and not (cancelled is not None and cancelled.is_set()):
            from .native_resources import NativeScratch
            records = itertools.islice((Path(p.path) for p in os.scandir(self.root / "native-jobs") if p.name.endswith(".native.json")), limit - len(actions))
            for path in records:
                try:
                    saved=NativeScratch.read(self,path.name.removesuffix('.native.json'))
                    if (datetime.now(timezone.utc)-datetime.fromisoformat(saved['created_utc'])).total_seconds()<policy['minimum_age_hours']*3600:
                        actions.append({'resource_id':saved['id'],'action':'retained_by_minimum_age','bytes':0});continue
                    result = NativeScratch.reclaim(self, path.name.removesuffix(".native.json"), byte_limit - reclaimed)
                    reclaimed += result["bytes"];actions.append(result)
                except (InferenceError, OSError, ValueError, TypeError, KeyError) as exc:
                    actions.append({"resource_id": path.stem[:64], "action": "retained", "code": getattr(exc, "code", "OWNERSHIP_UNCERTAIN"), "reason": str(exc)[:220], "bytes": 0})
        result = {"schema_version": 1, "created_utc": utc(), "records_examined": len(actions), "reclaimed_bytes": reclaimed, "actions": actions}
        if cancelled is not None and cancelled.is_set():
            result["cancelled"] = True
        atomic_json(self.root / "diagnostics" / (uuid.uuid4().hex + ".json"), result)
        return result


class RecoverySession:
    def __init__(self, root=None):
        self.store = RecoveryStore(root)
        self.id = uuid.uuid4().hex
        self.identity = process_identity()
        self.lease = FileLease(self.store.root / "leases" / (self.id + ".session.lock"))

    def begin(self, output_root, job_id, model):
        return StageTransaction(self, output_root, job_id, model)

    def close(self):
        self.lease.close()


class StageTransaction:
    def __init__(self, session, output_root, job_id, model):
        self.session, self.store = session, session.store
        root = safe_path(Path(output_root))
        root.mkdir(parents=True, exist_ok=True)
        attempt = uuid.uuid4().hex
        self.lease = FileLease(self.store.root / "leases" / (attempt + ".controller.lock"))
        stage = safe_path(root / (".avs-" + job_id + "-" + attempt + ".partial"))
        stage.mkdir(exist_ok=False)
        self.value = {"schema_version": 1, "product": PRODUCT, "root_id": self.store.owner["root_id"],
                      "job_id": job_id, "attempt_id": attempt, "session_id": session.id, "created_utc": utc(),
                      "model_id": model["model_id"], "revision_id": model["revision_id"], "stage": str(stage),
                      "manifest_sha256": model["manifest_sha256"],
                      "stage_identity": file_identity(stage), "output_root": str(root), "output_identity": file_identity(root),
                      "controller": session.identity, "stem_names": [s["export_basename"] for s in model["output_contract"]["stems"]],
                      "state": "writing", "writers": [], "updated_utc": utc(), "reclaimed_bytes": 0}
        claims = self.store.claims(self.value)
        atomic_json(stage / ".avs-owner.json", {"claims": claims, "hmac": self.store.sign(claims)})
        self.store.write(self.value)

    @property
    def path(self):
        return Path(self.value["stage"])

    @property
    def command(self):
        return {"state_root": str(self.store.root), "attempt_id": self.value["attempt_id"]}

    def publish(self):
        with FileLease(self.store.root / ".store.lock", 3):
            value = self.store.read(self.value["attempt_id"])
            self.store.validate_stage(value)
            value.update(state="ready", updated_utc=utc())
            self.store.write(value)
            final = self.path.parent / ("separation-" + value["job_id"])
            promote(self.path, final)
            value.update(state="published", updated_utc=utc())
            self.store.write(value)
            self.value = value
            return final

    def abort(self):
        self.lease.close()
        deadline = time.monotonic() + 3
        while True:
            try:
                return self.store.reclaim(self.value["attempt_id"], 2 * 1024**3, own_session=self.session.id)
            except InferenceError as exc:
                if exc.code != "RESOURCE_IN_USE" or time.monotonic() >= deadline:
                    raise
                time.sleep(.05)

    def close(self):
        self.lease.close()


class StageWriter:
    def __init__(self, command, stage, parent_pid):
        self.store = RecoveryStore(command["state_root"])
        self.lease = None
        with FileLease(self.store.root / ".store.lock", 3):
            value = self.store.read(command["attempt_id"])
            if canonical(value["controller"]) != canonical(process_identity(parent_pid)) or process_status(value["controller"]) != "live":
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Output stage belongs to a different/dead controller.")
            if Path(value["stage"]) != stage or value["state"] != "writing":
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Writer staging identity is invalid.")
            self.store.validate_stage(value)
            self.lease = FileLease(self.store.root / "leases" / (value["attempt_id"] + ".writer.lock"))
            value["writers"].append(process_identity())
            value["updated_utc"] = utc()
            self.store.write(value)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.lease:
            self.lease.close()
