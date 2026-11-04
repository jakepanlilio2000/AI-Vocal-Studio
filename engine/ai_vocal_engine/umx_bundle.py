"""Reviewed four-file transaction. Reuses the bounded MDX HTTPS receiver unchanged."""
from copy import deepcopy
import errno
import http.client
import os
import shutil
import ssl
import time

from .model_download import ModelInstaller, owner_identity
from .model_registry import InferenceError, sha256
from .model_storage import atomic_json, safe_path, promote
from .umx_policy import validate_manifest


def bundle_policy(model, sources):
    from .catalog import validate_catalog
    try:
        assets = validate_manifest(model)
        validate_catalog({"schema_version": 2, "catalog_version": 1, "models": [model],
                          "default_selection": {k: model[k] for k in ("model_id", "revision_id")}}, list(sources))
        if not model["installation_approved"]:
            raise ValueError("Bundle installation is not approved.")
        for asset in assets:
            if sources[asset["source_url"]] != {"redirect_hosts": ["zenodo.org"], "max_redirects": 0}:
                raise ValueError("UMX-HQ requires the exact reviewed Zenodo no-redirect policy.")
        return deepcopy(sources[model["source_url"]])
    except (KeyError, TypeError, ValueError) as exc:
        raise InferenceError("DOWNLOAD_INELIGIBLE", "Only the exact reviewed UMX-HQ four-file bundle is admitted.") from exc


class _AssetReceiver(ModelInstaller):
    """Internal receiver context; only BundleInstaller supplies already admitted assets."""
    def __init__(self, owner, asset):
        self.owner = owner
        self.asset = asset
        self.model = {**owner.model, **asset}
        self.policy = owner.sources[asset["source_url"]]
        self.partial = owner.stage_dir / asset["filename"]
        self.cancelled = owner.cancelled
        self.transport = owner.transport
        self.started = owner.started
        self.status = {"bytes_transferred": self.partial.stat().st_size if self.partial.exists() else 0}
        self.validator = owner.validators.get(asset["filename"])
        self.last_modified = None
        self.received = 0
        self.network_started = None
        self.samples_before=getattr(owner,"rate_samples",0)
        self.received_before = owner.received

    def emit(self, stage=None, force=False, **values):
        self.status.update(values)
        self.owner.validators[self.asset["filename"]] = self.validator
        self.owner.received = self.received_before + self.received
        self.owner.rate_samples=self.samples_before+getattr(self,"rate_samples",0)
        if self.network_started and self.owner.network_started is None:
            self.owner.network_started = self.network_started
        count = sum(min((self.owner.stage_dir / a["filename"]).stat().st_size, a["size_bytes"])
                    for a in self.owner.assets if (self.owner.stage_dir / a["filename"]).is_file())
        self.owner.emit(stage, force=force, bytes_transferred=count,
                        current_asset=self.asset["filename"], error=values.get("error"),
                        last_progress_utc=self.status.get("last_progress_utc", self.owner.status["last_progress_utc"]))


class BundleInstaller(ModelInstaller):
    def __init__(self, model, root, cancelled, publish, sources=None, transport=None):
        from .model_download import policies
        self.sources = sources if sources is not None else policies()
        self.assets = validate_manifest(model)
        self.validators = {}
        super().__init__(model, root, cancelled, publish, self.sources, transport)

    def emit(self, stage=None, force=False, **values):
        owns = self.owns_journal
        self.owns_journal = False
        try:
            super().emit(stage, force=False, **values)
        finally:
            self.owns_journal = owns
        now = time.monotonic()
        if owns and (force or now - self.last_saved >= 1):
            atomic_json(self.state_path, {"owner": owner_identity(self.model), "status": self.status,
                                         "asset_validators": self.validators})
            self.last_saved = now

    def prepare(self):
        from .catalog import read_json
        self.root.mkdir(parents=True, exist_ok=True)
        safe_path(self.root)
        base = safe_path(self.folder.parent)
        marker = base / "owner.json"
        if not base.exists():
            base.mkdir()
            atomic_json(marker, {"owner": "AI-Vocal-Studio-downloads", "schema_version": 1})
        elif not marker.is_file() or read_json(marker) != {"owner": "AI-Vocal-Studio-downloads", "schema_version": 1}:
            raise InferenceError("TRANSFER_OWNERSHIP", "Transfer root is not application-owned.")
        safe_path(self.folder)
        if self.folder.exists():
            safe_path(self.state_path)
            data = read_json(self.state_path)
            if data.get("owner") != owner_identity(self.model):
                raise InferenceError("TRANSFER_METADATA", "Partial bundle belongs to a different immutable manifest.")
            validators = data.get("asset_validators", {})
            if not isinstance(validators, dict) or not set(validators) <= {a["filename"] for a in self.assets} or any(
                    value is not None and (not isinstance(value, str) or len(value) > 256) for value in validators.values()):
                raise InferenceError("TRANSFER_METADATA", "Malformed bundle resume validators.")
            self.validators = validators
            self.status["resumed_from_transfer_id"] = data["status"]["transfer_id"]
        else:
            self.folder.mkdir()
        self.owns_journal = True
        safe_path(self.stage_dir).mkdir(exist_ok=True)
        allowed = {"install.json", *(a["filename"] for a in self.assets)}
        for entry in self.stage_dir.iterdir():
            safe_path(entry)
            if not entry.is_file() or entry.name not in allowed:
                raise InferenceError("TRANSFER_OWNERSHIP", "Unexpected staging entry; nothing was deleted or published.")
        retained = 0
        for asset in self.assets:
            path = self.stage_dir / asset["filename"]
            if path.exists():
                safe_path(path)
                if path.stat().st_size > asset["size_bytes"]:
                    raise InferenceError("TRANSFER_METADATA", "Oversized owned asset; review before retry.")
                retained += path.stat().st_size
        required = self.model["size_bytes"] - retained + 16 * 1024 * 1024
        if shutil.disk_usage(self.root).free < required:
            raise InferenceError("INSUFFICIENT_STORAGE", f"Need {required} additional bundle bytes including transaction reserve.")
        self.emit("preparing", bytes_transferred=retained, force=True)

    def receive_asset(self, asset):
        receiver = _AssetReceiver(self, asset)
        for attempt in range(3):
            self.check_cancel()
            try:
                receiver.receive()
                return
            except ssl.SSLError as exc:
                raise InferenceError("DOWNLOAD_TLS", "TLS validation failed; no insecure retry is allowed.") from exc
            except (ConnectionError, TimeoutError, http.client.HTTPException, OSError) as exc:
                if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EACCES, errno.EPERM, errno.ENOENT):
                    raise
                self.check_cancel()
                receiver.emit("interrupted", force=True, error={"code": "DOWNLOAD_INTERRUPTED", "message": str(exc)[:512]})
                if attempt == 2:
                    raise InferenceError("DOWNLOAD_INTERRUPTED", "Bundle transfer interrupted after three bounded attempts; explicit Retry revalidates it.") from exc
                if self.cancelled.wait(2 ** attempt):
                    self.check_cancel()

    def run(self):
        from .umx_checkpoint import verify_bundle, validate_isolated
        target = safe_path(self.root / self.model["model_id"] / self.model["revision_id"])
        if target.exists():
            try:
                current = verify_bundle(self.model, target)
            except Exception as exc:
                raise InferenceError("INSTALL_CONFLICT", "Existing bundle revision is incomplete/corrupt; no overwrite was attempted. Review exact managed removal after releasing protected references, then retry installation. Unknown or unmarked data is retained.") from exc
            self.emit("installed", bytes_transferred=self.model["size_bytes"], installed_path=str(current))
            return
        self.prepare()
        for asset in self.assets:
            self.check_cancel()
            path = self.stage_dir / asset["filename"]
            safe_path(path)
            if path.is_file() and path.stat().st_size == asset["size_bytes"]:
                if sha256(path) != asset["sha256"]:
                    path.unlink()  # Exact owned, rejected staging payload only.
                    self.validators.pop(asset["filename"], None)
            if not path.is_file() or path.stat().st_size != asset["size_bytes"]:
                self.receive_asset(asset)
            self.emit("verifying", force=True, current_asset=asset["filename"])
            if path.stat().st_size != asset["size_bytes"] or sha256(path) != asset["sha256"]:
                raise InferenceError("MODEL_INTEGRITY", "Bundle artifact SHA256/size mismatch; no revision installed.")
            validate_isolated(path, asset, self.cancelled)
        self.check_cancel()
        self.emit("verifying",force=True,hashed_bytes=self.model["size_bytes"],checksum_verified=True,activity="All four bundle checksums and formats verified")
        self.emit("installing", force=True)
        # Keep JSON writer temporaries outside the directory that will be committed.
        # A crash during the marker write must not strand an unexpected staging file.
        commit = self.folder / "bundle-commit.json"
        atomic_json(commit, {"schema_version": 2, **owner_identity(self.model),
                    "assets": self.assets, "transfer_id": self.status["transfer_id"]})
        safe_path(self.stage_dir / "install.json")
        os.replace(commit, self.stage_dir / "install.json")
        verify_bundle(self.model, self.stage_dir)
        safe_path(target.parent).mkdir(exist_ok=True)
        self.check_cancel()
        promote(self.stage_dir, target)
        self.emit("installed", installed_path=str(target / "install.json"),
                  bytes_transferred=self.model["size_bytes"], force=True)
