"""Exact immutable model lifecycle. No catalog downloads, inference algorithms or global installs."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
from pathlib import Path
import shutil
import uuid

from .catalog import ROOT, load_catalog, revision_digest
from .model_download import owner_identity, transfer_folder
from .model_registry import InferenceError, manifest, sha256, verify_model
from .model_storage import RevisionLease, atomic_json, promote, safe_path
from .ownership import DirectoryPins, FileLease, file_identity, identity_matches, verified_identity, read_metadata, utc
from .owned_files import OwnedHandle
from .staging_recovery import RecoveryStore, canonical, HEX

REFERENCE_BOUNDARY = "Active inference/installer leases, pending owned transfers, retained durable jobs and completed results are protected. Explicitly forget terminal history to release durable references; external files remain. Saved presets, mixer projects and unqualified ensemble proposals protect their declared exact revisions; proposal processing remains disabled."


def approved_updates(model, policy=None, catalog=None):
    policy = read_metadata(ROOT / "update-policy.json") if policy is None else policy
    catalog = load_catalog() if catalog is None else catalog
    if type(policy.get("schema_version")) is not int or policy["schema_version"] != 1 or type(policy.get("policy_version")) is not int or not isinstance(policy.get("revisions"), list) or len(policy["revisions"]) > 500:
        raise InferenceError("UPDATE_POLICY", "Unrecognized local update policy.")
    admitted = {(m["model_id"], m["revision_id"]): m for m in catalog["models"]}
    entries = {}
    for row in policy["revisions"]:
        if not isinstance(row, dict) or set(row) != {"model_id", "revision_id", "manifest_sha256", "supersedes"}:
            raise InferenceError("UPDATE_POLICY", "Invalid update entry.")
        key = (row["model_id"], row["revision_id"])
        if key in entries or key not in admitted or revision_digest(admitted[key]) != row["manifest_sha256"] or not admitted[key]["installation_approved"]:
            raise InferenceError("UPDATE_POLICY", "Update is not an exact locally admitted immutable revision.")
        entries[key] = row
    for key, row in entries.items():
        seen = {key[1]}; parent = row["supersedes"]
        while parent is not None:
            if not isinstance(parent, str) or parent in seen or (key[0], parent) not in entries:
                raise InferenceError("UPDATE_POLICY", "Update ancestry is missing or cyclic.")
            seen.add(parent); parent = entries[(key[0], parent)]["supersedes"]
    updates = []
    for key, row in entries.items():
        if key[0] != model["model_id"] or key[1] == model["revision_id"]:
            continue
        parent = row["supersedes"]
        while parent is not None:
            if parent == model["revision_id"]:
                updates.append({"model_id": key[0], "revision_id": key[1], "manifest_sha256": row["manifest_sha256"]})
                break
            parent = entries[(key[0], parent)]["supersedes"]
    return updates


def pending_transfer(root, model):
    folder = safe_path(transfer_folder(root, model))
    state = folder / "state.json"
    if not folder.exists():
        return False
    if not state.is_file():
        raise InferenceError("TRANSFER_OWNERSHIP", "An incomplete transfer has uncertain ownership; lifecycle changes are refused.")
    data = read_metadata(state)
    if canonical(data.get("owner")) != canonical(owner_identity(model)):
        raise InferenceError("TRANSFER_OWNERSHIP", "Transfer identity differs from the selected revision.")
    stage = safe_path(folder / "staging")
    return data.get("status", {}).get("stage") != "installed" or stage.exists() and any(os.scandir(stage))


def revision_files(root, model, verify_integrity=True):
    root = safe_path(Path(root))
    directory = safe_path(root / model["model_id"] / model["revision_id"])
    if not directory.is_dir():
        raise InferenceError("MODEL_MISSING", "The exact managed revision is missing. Legacy flat checkpoints require explicit managed installation before lifecycle removal.")
    names = {"install.json"} | ({a["filename"] for a in model["assets"]} if "assets" in model else {model["filename"]})
    actual = list(directory.iterdir())
    if {p.name for p in actual} != names or any(not safe_path(p).is_file() for p in actual):
        raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Revision contains missing or unrelated files. Nothing was deleted.")
    marker = read_metadata(directory / "install.json")
    expected = owner_identity(model)
    if any(canonical(marker.get(k)) != canonical(v) for k, v in expected.items()) or type(marker.get("schema_version")) is not int or marker["schema_version"] != (2 if "assets" in model else 1):
        raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Installation ownership/manifest marker is invalid.")
    if verify_integrity:verify_model(model, directory)
    files = []
    for path in sorted(actual):
        with OwnedHandle(path, read_only=True) as handle:
            files.append({'name':path.name,'size':handle.size,'sha256':handle.digest(),'identity':handle.identity})
    return directory, files


def removal_snapshot(root, model):
    try:
        directory, files = revision_files(root, model)
        return directory, files, False
    except InferenceError as exc:
        if exc.code != 'MODEL_INTEGRITY':raise
        # Only the exact managed names plus a valid installation ownership
        # marker qualify. Unknown, missing, linked or unmarked data is retained.
        directory, files = revision_files(root, model, verify_integrity=False)
        return directory, files, True


class ModelLifecycle:
    def __init__(self, state_root=None, database_path=None):
        self.store = RecoveryStore(state_root)
        from .job_store import JobStore
        self.references = JobStore(database_path or (Path(state_root) / 'studio.db' if state_root is not None else None))
        self.directory = self.store.root / "lifecycle"
        safe_path(self.directory).mkdir(exist_ok=True)
        for name in ("operations", "storage"):
            safe_path(self.directory / name).mkdir(exist_ok=True)

    def write(self, value):
        value = dict(value)
        value.pop("hmac", None)
        value.update(schema_version=1, product="AIVocalStudio.ModelLifecycle", recovery_root_id=self.store.owner["root_id"], updated_utc=utc())
        value["hmac"] = self.store.sign(value)
        atomic_json(self.directory / "operations" / (value["operation_id"] + ".json"), value)
        return value

    def read(self, identity, kind=None):
        if not isinstance(identity, str) or not HEX.fullmatch(identity):
            raise InferenceError("LIFECYCLE_METADATA", "Invalid operation identifier.")
        value = read_metadata(self.directory / "operations" / (identity + ".json"))
        signature = value.pop("hmac", None)
        if not isinstance(signature, str) or not hmac.compare_digest(signature, self.store.sign(value)) or type(value.get("schema_version")) is not int or value["schema_version"] != 1 or value.get("product") != "AIVocalStudio.ModelLifecycle" or value.get("recovery_root_id") != self.store.owner["root_id"] or value.get("operation_id") != identity or kind and value.get("kind") != kind:
            raise InferenceError("LIFECYCLE_METADATA", "Lifecycle journal authentication/schema failed.")
        return value

    def register(self, root):
        root = safe_path(Path(root))
        if not root.is_dir():
            raise InferenceError("MODEL_MISSING", "Model storage root does not exist.")
        key = hashlib.sha256(str(root).casefold().encode()).hexdigest()
        path = self.directory / "storage" / (key + ".json")
        expected = {"schema_version": 1, "product": "AIVocalStudio.ModelStorage", "path": str(root), "identity": file_identity(root)}
        if path.exists():
            marker = read_metadata(path)
            signature = marker.pop("hmac", None)
            expected["identity"]=verified_identity(root,marker.get("identity"))
            if canonical(marker) != canonical(expected) or not isinstance(signature, str) or not hmac.compare_digest(signature, self.store.sign(marker)):
                raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Registered storage root identity changed.")
        else:
            atomic_json(path, {**expected, "hmac": self.store.sign(expected)})
        return root

    def describe(self, root, model_id, revision_id):
        root, model = safe_path(Path(root)), manifest(model_id, revision_id)
        updates = approved_updates(model)
        try:
            directory, files, corrupt = removal_snapshot(root, model)
            size, installed, removable = sum(f["size"] for f in files), not corrupt, True
            notice = "Corrupt managed revision. Explicit snapshot removal is available after references are released; then download the approved revision again." if corrupt else "Verified managed revision."
        except InferenceError as exc:
            size, installed, removable, corrupt, notice = 0, False, False, False, str(exc)
        in_use = False
        with self.references.reference_gate(model):
            reference_count = self.references.reference_count(model_id, revision_id)
            references = self.references.references(model_id, revision_id)[:5]
        if reference_count:notice += f" Protected by {reference_count} retained job/result/preset/project/ensemble reference(s). Explicitly release the applicable history, preset, mixer project or ensemble proposal; files remain."
        try:
            with RevisionLease(root, model):
                try:pending = pending_transfer(root, model)
                except InferenceError as exc:pending = True;notice += " Transfer ownership is uncertain: " + str(exc)
        except InferenceError as exc:
            in_use, pending = True, False
            notice += " " + str(exc) + " Transfer state was not inspected while this revision is leased."
        return {"schema_version": 1, "model_id": model_id, "revision_id": revision_id, "installed": installed,
                "installed_bytes": size, "free_storage_bytes": shutil.disk_usage(root).free if root.exists() else None,
                "in_use": in_use, "pending_transfer": pending, "can_remove": removable and not in_use and not pending and not reference_count,
                "corrupt_managed_snapshot": corrupt,
                "durable_reference_count": reference_count, "durable_references": references,
                "approved_updates": updates, "update_message": "Approved newer revisions are available; select one explicitly." if updates else "No verified update is available for this exact revision.",
                "notice": notice, "reference_protection": REFERENCE_BOUNDARY}

    def storage_summary(self, root):
        root = safe_path(Path(root));verified = corrupt = unknown = verified_bytes = corrupt_bytes = 0
        for model in load_catalog()['models']:
            if not (root / model['model_id'] / model['revision_id']).exists():continue
            try:
                with RevisionLease(root, model):
                    _, files, invalid = removal_snapshot(root, model)
                    size = sum(f['size'] for f in files)
                if invalid:corrupt += 1;corrupt_bytes += size
                else:verified += 1;verified_bytes += size
            except (InferenceError, OSError):unknown += 1
        existing = next((p for p in (root,*root.parents) if p.is_dir()),None)
        return {'schema_version':1,'model_directory':str(root),'root_exists':root.is_dir(),
                'verified_revisions':verified,'verified_bytes':verified_bytes,'corrupt_revisions':corrupt,'corrupt_bytes':corrupt_bytes,
                'unmeasured_revisions':unknown,'free_storage_bytes':shutil.disk_usage(existing).free if existing else None,
                'scope':'Catalog-managed revision files and install markers only; downloads, unknown contents and duplicate caches elsewhere are excluded.'}

    def plan_removal(self, root, model_id, revision_id):
        root, model = safe_path(Path(root)), manifest(model_id, revision_id)
        with self.references.reference_gate(model), RevisionLease(root, model), DirectoryPins() as pins:
            pins.acquire(root)
            self.references.require_unreferenced(model)
            if pending_transfer(root, model):
                raise InferenceError("MODEL_TRANSFER_PENDING", "Finish or retain the pending transfer; removal is refused.")
            directory, files, corrupt = removal_snapshot(root, model)
            self.register(root)
            value = {"operation_id": uuid.uuid4().hex, "kind": "remove", "state": "planned", "created_utc": utc(),
                     "expires_utc": (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
                     "model_id": model_id, "revision_id": revision_id, "manifest_sha256": revision_digest(model),
                     "source_root": str(root), "source_identity": file_identity(root), "revision_path": str(directory),
                     "revision_identity": file_identity(directory), "files": files, "total_bytes": sum(f["size"] for f in files),
                     "removed_bytes": 0, "confirmation_nonce": uuid.uuid4().hex, "reference_protection": REFERENCE_BOUNDARY,
                     "corrupt_managed_snapshot": corrupt}
            token = self.store.sign({k: value[k] for k in ("operation_id", "model_id", "revision_id", "source_identity", "revision_identity", "confirmation_nonce")})
            self.write(value)
            return {"schema_version": 1, "operation_id": value["operation_id"], "confirmation_token": token,
                    "model_id": model_id, "revision_id": revision_id, "bytes": value["total_bytes"],
                    "reference_protection": REFERENCE_BOUNDARY, "corrupt_managed_snapshot":corrupt,
                    "notice": ("Corrupt managed files will be removed using their reviewed actual snapshot. " if corrupt else "") + "Explicit confirmation required. Source audio/results are preserved; saved selection remains exact but unavailable until reinstalled."}

    def remove(self, operation_id, confirmation_token, confirmed):
        if confirmed is not True:
            raise InferenceError("CONFIRMATION_REQUIRED", "Confirm the exact model revision before removal.")
        value = self.read(operation_id, "remove")
        expected = self.store.sign({k: value[k] for k in ("operation_id", "model_id", "revision_id", "source_identity", "revision_identity", "confirmation_nonce")})
        if not isinstance(confirmation_token, str) or not hmac.compare_digest(confirmation_token, expected):
            raise InferenceError("CONFIRMATION_REQUIRED", "Removal confirmation does not match this operation.")
        if value["state"] == "removed":
            return {"schema_version": 1, "operation_id": operation_id, "state": "removed", "removed_bytes": value["removed_bytes"], "idempotent": True}
        root, model = self.register(Path(value["source_root"])), manifest(value["model_id"], value["revision_id"])
        if not identity_matches(root,value["source_identity"]) or revision_digest(model) != value["manifest_sha256"]:
            raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Removal identity changed; request a new plan.")
        with self.references.reference_gate(model), RevisionLease(root, model), FileLease(self.directory / (operation_id + ".lock")), DirectoryPins() as pins:
            pins.acquire(root)
            self.references.require_unreferenced(model)
            if pending_transfer(root, model):
                raise InferenceError("MODEL_TRANSFER_PENDING", "A transfer for this revision is pending.")
            trash = safe_path(root / ".avs-lifecycle-trash")
            marker = trash / "owner.json"
            if not trash.exists():
                trash.mkdir()
                claim = {"schema_version": 1, "root": str(root), "root_identity": file_identity(root), "identity": file_identity(trash), "recovery_root_id": self.store.owner["root_id"]}
                atomic_json(marker, {**claim, "hmac": self.store.sign(claim)})
            saved = read_metadata(marker);signature = saved.pop("hmac", None)
            if canonical(saved) != canonical({"schema_version": 1, "root": str(root), "root_identity": verified_identity(root,saved.get("root_identity")), "identity": verified_identity(trash,saved.get("identity")), "recovery_root_id": self.store.owner["root_id"]}) or not isinstance(signature, str) or not hmac.compare_digest(signature, self.store.sign(saved)):
                raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Removal quarantine ownership is uncertain.")
            pins.acquire(trash)
            target = trash / operation_id
            source = Path(value["revision_path"])
            if value["state"] == "planned":
                if datetime.fromisoformat(value["expires_utc"]) < datetime.now(timezone.utc):
                    raise InferenceError("CONFIRMATION_EXPIRED", "Removal plan expired; review it again.")
                directory, files = revision_files(root, model, verify_integrity=not value.get('corrupt_managed_snapshot',False))
                if not identity_matches(directory,value["revision_identity"]) or canonical(files) != canonical(value["files"]):
                    raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Model changed after confirmation planning.")
                with OwnedHandle(source, True) as handle:
                    if handle.identity != value["revision_identity"]:
                        raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Revision directory identity changed.")
                    value.update(state="quarantining", quarantine=str(target))
                    self.write(value)
                    handle.rename(target)
                value["state"] = "deleting"
                self.write(value)
            elif value["state"] == "quarantining" and not target.exists() and source.exists():
                # Interruption occurred before the atomic rename; next explicit
                # retry still requires the same confirmation and unchanged files.
                value["state"] = "planned"
                self.write(value)
                raise InferenceError("REMOVAL_RETRY", "Rename was not committed. Retry the confirmed operation.")
            if not target.exists():
                if value["state"] not in ("deleting", "quarantining"):
                    raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Removal target is missing unexpectedly.")
                value.update(state="removed", removed_bytes=value["total_bytes"])
                self.write(value)
                return {"schema_version": 1, "operation_id": operation_id, "state": "removed", "removed_bytes": value["removed_bytes"]}
            with OwnedHandle(target, True) as directory_handle:
                if directory_handle.identity != value["revision_identity"] or set(p.name for p in target.iterdir()) - {f["name"] for f in value["files"]}:
                    raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Quarantine identity/contents changed; retained.")
                for file in value["files"]:
                    path = target / file["name"]
                    if not path.exists():
                        continue
                    with OwnedHandle(path) as handle:
                        if handle.identity != file["identity"] or handle.size != file["size"] or handle.digest() != file["sha256"]:
                            raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Quarantine file changed; nothing else was deleted.")
                        handle.delete()
                    value["removed_bytes"] += file["size"]
                    self.write(value)
                directory_handle.delete()
            value.update(state="removed", removed_bytes=value["total_bytes"])
            self.write(value)
            return {"schema_version": 1, "operation_id": operation_id, "state": "removed", "removed_bytes": value["removed_bytes"],
                    "space_scope": "Logical bytes removed, including installation marker; filesystem free-space changes may differ.", "reference_protection": REFERENCE_BOUNDARY}

    def prepare_relocation(self, source_root, destination_root):
        source, destination = safe_path(Path(source_root)), safe_path(Path(destination_root))
        if source == destination or source.is_relative_to(destination) or destination.is_relative_to(source) or destination == self.store.root or destination.is_relative_to(self.store.root):
            raise InferenceError("RELOCATION_PATH", "Choose separate, non-nested model storage outside recovery state.")
        if not source.is_dir():
            raise InferenceError("MODEL_MISSING", "Source model storage does not exist.")
        models = [m for m in load_catalog()["models"] if m["installation_approved"]]
        revisions = []
        with ExitStack() as leases, DirectoryPins() as pins:
            pins.acquire(source)
            for model in sorted(models, key=lambda m: (m["model_id"], m["revision_id"])):
                leases.enter_context(RevisionLease(source, model))
                if pending_transfer(source, model):
                    raise InferenceError("MODEL_TRANSFER_PENDING", "Source contains a pending/resumable transfer. Finish it before relocation; transfers are not moved or deleted.")
                directory = source / model["model_id"] / model["revision_id"]
                if directory.exists():
                    directory, files = revision_files(source, model)
                    revisions.append({"model_id": model["model_id"], "revision_id": model["revision_id"], "manifest_sha256": revision_digest(model),
                                      "source_identity": file_identity(directory), "files": files})
            if not revisions:
                raise InferenceError("MODEL_MISSING", "No complete managed revisions are available to relocate.")
            total = sum(f["size"] for r in revisions for f in r["files"])
            destination.mkdir(parents=True, exist_ok=True)
            pins.acquire(destination)
            marker = destination / ".avs-model-storage.json"
            claims = {"schema_version": 1, "product": "AIVocalStudio.RelocatedStorage", "identity": file_identity(destination), "recovery_root_id": self.store.owner["root_id"]}
            if not marker.exists():
                if any(os.scandir(destination)):
                    raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Destination is not empty or registered relocation storage. Unrelated contents were preserved.")
                atomic_json(marker, {**claims, "hmac": self.store.sign(claims)})
            saved = read_metadata(marker);signature = saved.pop("hmac", None)
            if canonical(saved) != canonical(claims) or not isinstance(signature, str) or not hmac.compare_digest(signature, self.store.sign(saved)):
                raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Destination storage ownership is uncertain.")
            if shutil.disk_usage(destination).free < total + 64 * 1024**2:
                raise InferenceError("INSUFFICIENT_STORAGE", "Destination lacks space for a verified staged copy and reserve.")
            # Actual create/fsync/unlink proves permission on the chosen volume.
            probe = destination / (".permission-" + uuid.uuid4().hex)
            with probe.open("xb") as stream:
                stream.write(b"AIVocalStudio relocation permission probe");stream.flush();os.fsync(stream.fileno())
            probe.unlink()
            self.register(source);self.register(destination)
            operation = {"operation_id": uuid.uuid4().hex, "kind": "relocate", "state": "prepared", "created_utc": utc(),
                         "source_root": str(source), "source_identity": file_identity(source), "destination_root": str(destination),
                         "destination_identity": file_identity(destination), "revisions": revisions, "total_bytes": total,
                         "copied_bytes": 0, "source_preserved": True, "configuration_committed": False}
            self.write(operation)
            return {"schema_version": 1, "operation_id": operation["operation_id"], "state": "prepared", "total_bytes": total,
                    "destination_root": str(destination), "source_preserved": True}

    def _relocation_roots(self, value):
        source, destination = self.register(Path(value["source_root"])), self.register(Path(value["destination_root"]))
        if not identity_matches(source,value["source_identity"]) or not identity_matches(destination,value["destination_identity"]) or source == destination or source.is_relative_to(destination) or destination.is_relative_to(source):
            raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Relocation roots changed after planning.")
        marker = read_metadata(destination / ".avs-model-storage.json");signature = marker.pop("hmac", None)
        expected = {"schema_version": 1, "product": "AIVocalStudio.RelocatedStorage", "identity": verified_identity(destination,marker.get("identity")), "recovery_root_id": self.store.owner["root_id"]}
        if canonical(marker) != canonical(expected) or not isinstance(signature, str) or not hmac.compare_digest(signature, self.store.sign(marker)):
            raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Relocation destination ownership changed.")
        return source, destination

    def relocate(self, operation_id, cancelled=None, progress=lambda _: None):
        value = self.read(operation_id, "relocate")
        source, destination = self._relocation_roots(value)
        with FileLease(self.directory / (operation_id + ".lock")), ExitStack() as leases, DirectoryPins() as pins:
            pins.acquire(source);pins.acquire(destination)
            models = [manifest(r["model_id"], r["revision_id"]) for r in value["revisions"]]
            # Both roots stay protected during copying/publication. Configuration
            # commit later reacquires/revalidates; source is retained for rollback.
            for root in sorted([source, destination], key=lambda p: str(p).casefold()):
                for model in sorted(load_catalog()["models"], key=lambda m: (m["model_id"], m["revision_id"])):
                    if model["installation_approved"]:
                        leases.enter_context(RevisionLease(root, model))
                        if pending_transfer(root, model):
                            raise InferenceError("MODEL_TRANSFER_PENDING", "A source or destination transfer is pending; relocation is refused.")
            work = safe_path(destination / ".avs-relocations")
            if not work.exists():
                work.mkdir()
                claims = {"schema_version": 1, "identity": file_identity(work), "destination_identity": value["destination_identity"], "recovery_root_id": self.store.owner["root_id"]}
                atomic_json(work / "owner.json", {**claims, "hmac": self.store.sign(claims)})
            marker = read_metadata(work / "owner.json");signature = marker.pop("hmac", None)
            expected = {"schema_version": 1, "identity": verified_identity(work,marker.get("identity")), "destination_identity": value["destination_identity"], "recovery_root_id": self.store.owner["root_id"]}
            if canonical(marker) != canonical(expected) or not isinstance(signature, str) or not hmac.compare_digest(signature, self.store.sign(marker)):
                raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Relocation work area is not owned.")
            pins.acquire(work)
            staging = safe_path(work / operation_id)
            claims = {"schema_version": 1, "operation_id": operation_id, "source_identity": value["source_identity"],
                      "destination_identity": value["destination_identity"], "revisions": [{k: r[k] for k in ("model_id", "revision_id", "manifest_sha256")} for r in value["revisions"]]}
            if not staging.exists():
                staging.mkdir()
                claims["identity"] = file_identity(staging)
                atomic_json(staging / "owner.json", {**claims, "hmac": self.store.sign(claims)})
            claims["identity"] = file_identity(staging)
            marker = read_metadata(staging / "owner.json");signature = marker.pop("hmac", None)
            if canonical(marker) != canonical(claims) or not isinstance(signature, str) or not hmac.compare_digest(signature, self.store.sign(marker)):
                raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Relocation stage identity changed.")
            if set(p.name for p in staging.iterdir()) - {"owner.json", *(r["model_id"] for r in value["revisions"])}:
                raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Relocation stage contains unrelated files.")
            pins.acquire(staging)
            value.update(state="copying", copied_bytes=0)
            self.write(value)
            def check_cancel():
                if cancelled is not None and cancelled.is_set():
                    value["state"] = "paused";self.write(value)
                    raise InferenceError("CANCELLED", "Relocation paused. Source and verified copies remain intact; resume this operation.")
            for revision, model in zip(value["revisions"], models):
                check_cancel()
                directory, current = revision_files(source, model)
                if not identity_matches(directory,revision["source_identity"]) or canonical(current) != canonical(revision["files"]) or revision_digest(model) != revision["manifest_sha256"]:
                    raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Source revision changed during relocation.")
                final = safe_path(destination / model["model_id"] / model["revision_id"])
                if final.exists():
                    _, existing = revision_files(destination, model)
                    if {f["name"]: (f["size"], f["sha256"]) for f in existing} != {f["name"]: (f["size"], f["sha256"]) for f in revision["files"]}:
                        raise InferenceError("MODEL_INTEGRITY", "Existing destination is not the exact verified revision; no overwrite occurred.")
                    value["copied_bytes"] += sum(f["size"] for f in existing)
                    continue
                target = safe_path(staging / model["model_id"] / model["revision_id"])
                target.mkdir(parents=True, exist_ok=True)
                pins.acquire(target)
                if set(p.name for p in target.iterdir()) - {f["name"] for f in revision["files"]} - {f["name"] + ".part" for f in revision["files"]}:
                    raise InferenceError("MODEL_STORAGE_UNCERTAIN", "Relocation revision stage has unrelated contents.")
                for file in revision["files"]:
                    check_cancel()
                    src, dst = directory / file["name"], target / file["name"]
                    if dst.exists():
                        safe_path(dst)
                        if dst.stat().st_size != file["size"] or sha256(dst) != file["sha256"]:
                            raise InferenceError("MODEL_INTEGRITY", "Completed staged copy changed; it was preserved for diagnosis.")
                        value["copied_bytes"] += file["size"]
                        continue
                    partial = safe_path(target / (file["name"] + ".part"))
                    if partial.exists():
                        # Only a signed operation's exact known incomplete file.
                        safe_path(partial).unlink()
                    with src.open("rb") as incoming, partial.open("xb") as outgoing:
                        while block := incoming.read(1024 * 1024):
                            check_cancel()
                            outgoing.write(block)
                            progress({"stage": "copying", "bytes": value["copied_bytes"] + outgoing.tell(), "total_bytes": value["total_bytes"], "operation_id": operation_id})
                        outgoing.flush();os.fsync(outgoing.fileno())
                    if partial.stat().st_size != file["size"] or sha256(partial) != file["sha256"] or not identity_matches(src,file["identity"]) or sha256(src) != file["sha256"]:
                        raise InferenceError("MODEL_INTEGRITY", "Copy hash/source identity mismatch; source retained and destination unpublished.")
                    promote(partial, dst)
                    value["copied_bytes"] += file["size"]
                    self.write(value)
                verify_model(model, target)
                check_cancel()
                safe_path(final.parent).mkdir(parents=True, exist_ok=True)
                pins.acquire(final.parent)
                pins.release(target)
                with OwnedHandle(target, True) as handle:
                    handle.rename(final)
                revision_files(destination, model)  # Full rehash after publication.
                progress({"stage": "verified_revision", "bytes": value["copied_bytes"], "total_bytes": value["total_bytes"], "operation_id": operation_id})
            value.update(state="verified", configuration_committed=False)
            self.write(value)
            return {"schema_version": 1, "operation_id": operation_id, "state": "verified", "destination_root": str(destination),
                    "copied_bytes": value["copied_bytes"], "source_preserved": True,
                    "notice": "Every revision was rehashed. Atomically save the destination configuration, then acknowledge it. Source remains for rollback/explicit later removal."}

    def acknowledge_relocation(self, operation_id, configured_root):
        value = self.read(operation_id, "relocate")
        if value["state"] not in ("verified", "active") or Path(configured_root) != Path(value["destination_root"]):
            raise InferenceError("RELOCATION_CONFIGURATION", "Only the verified exact destination can be acknowledged.")
        source, destination = self._relocation_roots(value)
        with FileLease(self.directory / (operation_id + ".lock")), ExitStack() as leases:
            for revision in value["revisions"]:
                model = manifest(revision["model_id"], revision["revision_id"])
                leases.enter_context(RevisionLease(destination, model))
                revision_files(destination, model)
                revision_files(source, model)
            value.update(state="active", configuration_committed=True, source_preserved=True)
            self.write(value)
            return {"schema_version": 1, "operation_id": operation_id, "state": "active", "source_preserved": True,
                    "notice": "Configuration acknowledged after revalidation. Source cache remains available; remove revisions there only with separate explicit confirmation."}
