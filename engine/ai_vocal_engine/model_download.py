"""Single-file reviewed ONNX download/install. Runs only in the transfer process."""
from copy import deepcopy
from datetime import datetime, timezone
import errno
import hashlib
import http.client
from importlib import metadata
import json
import logging
import os
from pathlib import Path
import re
import shutil
import ssl
import time
import uuid
from urllib.parse import urlsplit

from .catalog import ADAPTERS, ROOT, read_json, revision_digest, validate_catalog
from .checkpoint_format import validate_isolated
from .download_transport import HttpsTransport
from .model_inventory import checkpoint_location
from .model_registry import InferenceError, sha256, verify_model
from .model_storage import RevisionLease, atomic_json, safe_path, promote

TERMINAL = {"installed", "failed", "canceled", "interrupted"}
STAGES = {"preparing", "connecting", "downloading", "verifying", "installing", *TERMINAL}
# Existing transitive CPU hash lock; the import is 'onnx', distribution is weekly.
FORMAT_PARSER = ("onnx-weekly", "1.24.0.dev20261026")


def policies():
    data = read_json(ROOT / "download-policy.json")
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("sources"), dict):
        raise InferenceError("DOWNLOAD_POLICY", "Invalid bundled download policy.")
    return data["sources"]


def eligible(model, sources):
    if "assets" in model or model.get("family") == "open_unmix":
        from .umx_bundle import bundle_policy
        return bundle_policy(model, sources)
    try:
        validate_catalog({"schema_version": 2, "catalog_version": 1, "models": [model],
                          "default_selection": {key: model[key] for key in ("model_id", "revision_id")}}, list(sources))
        policy = sources[model["source_url"]]
        hosts = policy["redirect_hosts"]
        if (not model["installation_approved"] or type(model["size_bytes"]) is not int or not 0 < model["size_bytes"] <= 512 * 1024 * 1024 or
                model["format"] != "onnx" or not ADAPTERS[(model["adapter_id"], model["adapter_version"])][1] or
                not isinstance(hosts, list) or not 1 <= len(hosts) <= 8 or
                any(not isinstance(x, str) or not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", x) for x in hosts) or
                urlsplit(model["source_url"]).hostname not in hosts or
                type(policy["max_redirects"]) is not int or not 0 <= policy["max_redirects"] <= 5):
            raise ValueError("Unsupported or incomplete reviewed single-file descriptor")
        if "assets" in model:
            raise ValueError("Multi-file assets require a separately validated bundle transaction contract")
        return deepcopy(policy)
    except (KeyError, TypeError, ValueError) as exc:
        raise InferenceError("DOWNLOAD_INELIGIBLE", "Download requires a reviewed, sealed single-file ONNX asset with known size/source/license/adapter and redirect policy.") from exc


def create_installer(model, root, cancelled, publish, sources=None, transport=None):
    if "assets" in model or model.get("family") == "open_unmix":
        from .umx_bundle import BundleInstaller
        return BundleInstaller(model, root, cancelled, publish, sources, transport)
    return ModelInstaller(model, root, cancelled, publish, sources, transport)


def transfer_folder(root, model):
    key = hashlib.sha256((model["model_id"] + "@" + model["revision_id"]).encode()).hexdigest()
    return root / ".avs-downloads" / key


def owner_identity(model):
    return {key: model[key] for key in ("model_id", "revision_id", "filename", "sha256", "size_bytes", "source_url")} | {"manifest_sha256": revision_digest(model)}


def saved_transfer(root, model):
    folder = transfer_folder(safe_path(root), model)
    safe_path(folder / "state.json")
    if not (folder / "state.json").is_file():
        return None
    data = read_json(folder / "state.json")
    if data.get("owner") != owner_identity(model) or not isinstance(data.get("status"), dict):
        raise InferenceError("TRANSFER_METADATA", "Partial transfer belongs to another immutable revision/configuration.")
    status = data["status"]
    if status.get("stage") not in TERMINAL:
        status.update(stage="interrupted", error={"code": "TRANSFER_INTERRUPTED", "message": "Previous transfer stopped before installation. Choose Retry to validate and resume."})
    return status


class ModelInstaller:
    def __init__(self, model, root, cancelled, publish, sources=None, transport=None):
        self.model = deepcopy(model)
        self.policy = eligible(model, sources if sources is not None else policies())
        self.root = safe_path(Path(root))
        self.cancelled, self.publish = cancelled, publish
        self.transport = transport or HttpsTransport()
        self.folder = transfer_folder(self.root, model)
        self.stage_dir = self.folder / "staging"
        self.partial = self.stage_dir / model["filename"]
        self.state_path = self.folder / "state.json"
        self.validator = None
        self.owns_journal = False
        self.last_modified = None
        self.started = time.monotonic()
        self.last_saved = 0
        self.rate_samples=0
        self.received = 0
        self.network_started = None
        self.status = {"event_schema_version": 1, "transfer_id": uuid.uuid4().hex,
                       "model_id": model["model_id"], "revision_id": model["revision_id"], "sequence": 0,
                       "stage": "preparing", "bytes_transferred": 0, "total_bytes": model["size_bytes"],
                       "elapsed_seconds": 0, "bytes_per_second": None, "eta_seconds": None,
                       "last_progress_utc": None, "error": None, "installed_path": None}

    def check_cancel(self):
        if self.cancelled.is_set():
            raise InferenceError("CANCELLED", "Transfer canceled; owned partial retained for explicit retry.")
        if time.monotonic() - self.started > 3600:
            raise InferenceError("DOWNLOAD_INTERRUPTED", "Transfer exceeded the one-hour attempt budget. Retry validates and resumes the partial.")

    def emit(self, stage=None, force=False, **values):
        now = time.monotonic()
        self.status.update(values)
        if stage and stage != self.status["stage"]:
            self.status["last_progress_utc"] = datetime.now(timezone.utc).isoformat()
        if stage:
            self.status["stage"] = stage
        self.status.update(sequence=self.status["sequence"] + 1, elapsed_seconds=round(now - self.started, 3))
        rate = self.received / (now - self.network_started) if self.network_started and now > self.network_started and self.received else None
        self.status["bytes_per_second"] = rate if self.status["stage"] == "downloading" else None
        self.status["eta_seconds"] = max(0, (self.model["size_bytes"] - self.status["bytes_transferred"]) / rate) if rate and self.status["stage"] == "downloading" and now-self.network_started>=2 and self.rate_samples>=4 else None
        self.publish(deepcopy(self.status))
        if self.owns_journal and (force or now - self.last_saved >= 1):
            atomic_json(self.state_path, {"owner": owner_identity(self.model), "validator": self.validator,
                                         "last_modified": self.last_modified, "status": self.status})
            self.last_saved = now

    def prepare(self):
        try:
            if metadata.version(FORMAT_PARSER[0]) != FORMAT_PARSER[1]:
                raise metadata.PackageNotFoundError("wrong ONNX version")
        except metadata.PackageNotFoundError as exc:
            raise InferenceError("DEPENDENCY_MISSING", "Select the installed CPU Python environment with its pinned ONNX parser before downloading.") from exc
        self.root.mkdir(parents=True, exist_ok=True)
        safe_path(self.root)
        base = self.folder.parent
        safe_path(base)
        marker = base / "owner.json"
        if not base.exists():
            base.mkdir()
            atomic_json(marker, {"owner": "AI-Vocal-Studio-downloads", "schema_version": 1})
        elif not marker.is_file() or read_json(marker) != {"owner": "AI-Vocal-Studio-downloads", "schema_version": 1}:
            raise InferenceError("TRANSFER_OWNERSHIP", "Existing transfer directory is not application-owned; it was left untouched.")
        safe_path(self.folder)
        if self.folder.exists():
            safe_path(self.state_path)
            data = read_json(self.state_path)
            if data.get("owner") != owner_identity(self.model):
                raise InferenceError("TRANSFER_METADATA", "Partial identity/configuration differs; no files were replaced.")
            self.owns_journal = True
            previous = data["status"]
            self.status["resumed_from_transfer_id"] = previous["transfer_id"]
            self.validator = data.get("validator")
            self.last_modified = data.get("last_modified")
            if (previous.get("error") or {}).get("code") in ("MODEL_INTEGRITY", "MODEL_FORMAT", "DOWNLOAD_LENGTH"):
                self.validator = None
                if self.partial.is_file():
                    safe_path(self.partial).unlink()
        else:
            self.folder.mkdir()
            self.owns_journal = True
            self.emit(force=True)
        safe_path(self.stage_dir)
        self.stage_dir.mkdir(exist_ok=True)
        safe_path(self.partial)
        size = self.partial.stat().st_size if self.partial.exists() else 0
        if size > self.model["size_bytes"] or size and size < self.model["size_bytes"] and not self.resume_validator():
            # Only this exact owned transaction's known partial can be truncated.
            self.partial.write_bytes(b"")
            size = 0
        required = self.model["size_bytes"] - size + 16 * 1024 * 1024
        if shutil.disk_usage(self.root).free < required:
            raise InferenceError("INSUFFICIENT_STORAGE", f"Need at least {required} additional bytes on the model volume (remaining payload plus 16 MiB transaction reserve).")
        # Access admission on the actual same-volume staging directory.
        with (self.stage_dir / (".write-" + self.status["transfer_id"])).open("xb") as stream:
            probe = Path(stream.name)
        probe.unlink()
        self.status["bytes_transferred"] = size
        self.emit(force=True)

    def resume_validator(self):
        value = self.validator
        return value if isinstance(value, str) and len(value) <= 256 and re.fullmatch(r'"[\x21\x23-\x7e]*"', value) else None

    def receive(self):
        expected = self.model["size_bytes"]
        offset = self.partial.stat().st_size if self.partial.exists() else 0
        if offset and not self.resume_validator():
            self.partial.write_bytes(b"")
            offset = 0
        headers = {}
        if offset:
            headers = {"Range": f"bytes={offset}-", "If-Range": self.resume_validator()}
        self.emit("connecting",resume_offset=self.partial.stat().st_size if self.partial.exists() else 0)
        with self.transport.open(self.model["source_url"], headers, self.policy, self.cancelled) as response:
            self.check_cancel()
            if response.status in (408, 429, 500, 502, 503, 504):
                raise ConnectionError(f"Retryable HTTP status {response.status}.")
            if response.status not in (200, 206):
                raise InferenceError("DOWNLOAD_HTTP", f"Server returned HTTP {response.status}.")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity" or response.headers.get("Transfer-Encoding"):
                raise InferenceError("DOWNLOAD_LENGTH", "Encoded/chunked responses are not admitted for this size-pinned asset.")
            lengths = response.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,20}", lengths[0]):
                raise InferenceError("DOWNLOAD_LENGTH", "One exact Content-Length is required.")
            etag = response.headers.get("ETag", "")
            if len(etag) > 256:
                etag = ""
            if response.status == 206:
                if (not offset or response.headers.get_all("Content-Range", []) != [f"bytes {offset}-{expected - 1}/{expected}"] or
                        not self.resume_validator() or etag != self.validator):
                    # Do not append bytes whose server-side identity/range is unproven.
                    self.validator = None
                    self.partial.write_bytes(b"")
                    self.status["bytes_transferred"] = 0
                    self.emit(force=True)
                    raise ConnectionError("Invalid/changed resume response; restarting from zero.")
            else:
                offset = 0  # HTTP 200 is ALWAYS a fresh body, never appended.
            if int(lengths[0]) != expected - offset:
                raise InferenceError("DOWNLOAD_LENGTH", "Response byte length differs from the immutable expected size/range.")
            self.validator = etag
            self.last_modified = (response.headers.get("Last-Modified") or "")[:128]
            self.status["bytes_transferred"] = offset
            if self.network_started is None:
                self.network_started = time.monotonic()
            with self.partial.open("ab" if offset else "wb") as stream:
                # Commit truncation before a new HTTP-200 validator. A crash must
                # never attach that validator to the previous partial's prefix.
                stream.flush()
                os.fsync(stream.fileno())
                self.emit("downloading", force=True)
                while True:
                    self.check_cancel()
                    block = response.read1(min(65536, expected - self.status["bytes_transferred"] + 1))
                    if not block:
                        break
                    if self.status["bytes_transferred"] + len(block) > expected:
                        raise InferenceError("DOWNLOAD_LENGTH", "Server exceeded the approved file size.")
                    stream.write(block)
                    stream.flush()
                    self.rate_samples=getattr(self,'rate_samples',0)+1
                    self.received += len(block)
                    self.status["bytes_transferred"] += len(block)
                    self.status["last_progress_utc"] = datetime.now(timezone.utc).isoformat()
                    self.emit()
                stream.flush()
                os.fsync(stream.fileno())
            if self.status["bytes_transferred"] != expected:
                raise ConnectionError("Truncated response; partial retained for validated retry.")

    def run(self):
        self.emit("preparing")
        self.check_cancel()
        current = checkpoint_location(self.model, self.root)
        target = self.root / self.model["model_id"] / self.model["revision_id"]
        if current.is_file():
            try:
                verify_model(self.model, current.parent)
            except InferenceError as exc:
                raise InferenceError("INSTALL_CONFLICT", "Existing checkpoint is corrupt; no overwrite/download was attempted. Review exact managed removal in Model Manager after releasing protected references, then download again. Unmarked data requires manual review.") from exc
            self.emit("installed", bytes_transferred=self.model["size_bytes"], installed_path=str(current), force=False)
            return
        if target.exists():
            raise InferenceError("INSTALL_CONFLICT", "Revision directory already exists but is incomplete; it was not overwritten.")
        self.prepare()
        for attempt in range(3):
            self.check_cancel()
            if self.partial.is_file() and self.partial.stat().st_size == self.model["size_bytes"]:
                break
            try:
                self.receive()
                break
            except ssl.SSLError as exc:
                raise InferenceError("DOWNLOAD_TLS", "TLS certificate/connection validation failed; no insecure retry is allowed.") from exc
            except (ConnectionError, TimeoutError, http.client.HTTPException, OSError) as exc:
                if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EACCES, errno.EPERM, errno.ENOENT):
                    raise
                self.check_cancel()
                self.emit("interrupted", error={"code": "DOWNLOAD_INTERRUPTED", "message": str(exc)[:512]}, force=True)
                if attempt == 2:
                    raise InferenceError("DOWNLOAD_INTERRUPTED", "Transfer interrupted after three bounded attempts. Check connectivity and Retry to resume.") from exc
                if self.cancelled.wait(2 ** attempt):
                    self.check_cancel()
        self.check_cancel()
        self.emit("verifying", error=None, force=True)
        if self.partial.stat().st_size != self.model["size_bytes"]:
            raise InferenceError("MODEL_INTEGRITY", "Downloaded size differs from the immutable revision.")
        digest = hashlib.sha256();hashed=0
        with self.partial.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                self.check_cancel()
                digest.update(block);hashed+=len(block)
                self.status["last_progress_utc"]=datetime.now(timezone.utc).isoformat()
                self.emit(hashed_bytes=hashed,activity="Computing checkpoint SHA256")
        if digest.hexdigest() != self.model["sha256"]:
            raise InferenceError("MODEL_INTEGRITY", "Complete SHA256 mismatch; nothing was installed.")
        self.emit(checksum_verified=True,activity="Checking checkpoint format",force=True)
        validate_isolated(self.partial, self.cancelled)
        self.check_cancel()
        self.emit("installing", force=True)
        # Publish only the reviewed single-file payload and our commit metadata.
        for index, entry in enumerate(self.stage_dir.iterdir()):
            safe_path(entry)
            if index >= 8 or entry.name not in (self.model["filename"], "install.json") or not entry.is_file():
                raise InferenceError("TRANSFER_OWNERSHIP", "Unexpected staging content; nothing was published or deleted.")
        atomic_json(self.stage_dir / "install.json", {"schema_version": 1, **owner_identity(self.model), "transfer_id": self.status["transfer_id"]})
        safe_path(target.parent).mkdir(exist_ok=True)
        safe_path(target)
        self.check_cancel()
        promote(self.stage_dir, target)
        # Commit won: late cancellation must not turn a published install into
        # canceled or remove valid weights. State persistence may still fail.
        self.emit("installed", installed_path=str(target / self.model["filename"]), bytes_transferred=self.model["size_bytes"], force=True)

    def execute(self):
        lease = None
        try:
            lease = RevisionLease(self.root, self.model)
            self.run()
        except Exception as exc:
            logging.exception("Transfer %s stopped", self.status["transfer_id"])
            code = getattr(exc, "code", "STORAGE_ERROR" if isinstance(exc, OSError) else "TRANSFER_FAILED")
            if isinstance(exc, OSError):
                code = {errno.ENOSPC: "INSUFFICIENT_STORAGE", errno.EACCES: "ACCESS_DENIED", errno.EPERM: "ACCESS_DENIED", errno.ENOENT: "STORAGE_MISSING"}.get(exc.errno, code)
            # A post-commit journal failure is a warning, not a failed install.
            if self.status["stage"] == "installed":
                self.status["warning"] = {"code": code, "message": str(exc)[:512]}
                self.publish(deepcopy(self.status))
                return
            stage = "canceled" if code == "CANCELLED" else "interrupted" if code == "DOWNLOAD_INTERRUPTED" else "failed"
            try:
                self.emit(stage, error={"code": code, "message": str(exc)[:1024]}, force=self.state_path.is_file())
            except Exception as secondary:
                self.status.update(stage=stage, error={"code": code, "message": str(exc)[:1024]},
                                   cleanup_error=str(secondary)[:512])
                self.publish(deepcopy(self.status))
        finally:
            if lease:
                lease.close()
