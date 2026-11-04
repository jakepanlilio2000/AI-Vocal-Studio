"""Dedicated explicit network worker. Inference controller imports none of this."""
from copy import deepcopy
import json
import logging
import re
import sys
import time
import uuid
from .progress_events import utc
from threading import Event, Lock, Thread

from .model_download import create_installer, saved_transfer, TERMINAL
from .model_registry import InferenceError, manifest, local_path
from .wire import VERSION, MAX_LINE, encode_response, error_payload


class TransferWorker:
    def __init__(self):
        self.session_id=uuid.uuid4().hex
        self.lock = Lock()
        self.cancelled = Event()
        self.thread = None
        self.snapshot = None
        self.last_id = 0
        self.published_at = time.monotonic()

    def publish(self, status):
        with self.lock:
            self.snapshot = deepcopy(status)
            self.published_at = time.monotonic()

    def status(self):
        with self.lock:
            status = deepcopy(self.snapshot)
            if status and self.thread and self.thread.is_alive():
                status["elapsed_seconds"] += time.monotonic() - self.published_at
            return status

    def handle(self, method, params):
        if method == "hello":
            return {"protocol_version": VERSION, "event_schema_version": 1, "operations": ["start_download", "get_transfer_status", "cancel_transfer", "inspect_transfer", "shutdown"]}
        if method == "get_transfer_status":
            status = self.status()
            return {**status,"worker_session_id":self.session_id,"worker_heartbeat_utc":utc(), "running": bool(self.thread and self.thread.is_alive())} if status else {"transfer": None, "running": False}
        if method in ("cancel_transfer", "shutdown"):
            self.cancelled.set()
            return {"accepted": bool(self.thread and self.thread.is_alive())}
        if method in ("start_download", "inspect_transfer"):
            if self.thread and self.thread.is_alive():
                raise InferenceError("BUSY", "A transfer is already active in this process.")
            if not params.get("revision_id"):
                raise InferenceError("REVISION_REQUIRED", "An exact immutable revision is required.")
            model = manifest(params.get("model_id"), params["revision_id"])
            root = local_path(params.get("model_directory"), "model_directory")
            from .model_storage import safe_path
            from pathlib import Path
            safe_path(Path(params["model_directory"]))  # Check links before canonicalization too.
            if method == "inspect_transfer":
                return saved_transfer(root, model) or {"transfer": None}
            # Metadata/control operations must remain usable in the stdlib-only
            # maintenance runtime. Actual parsing/install still requires the
            # reviewed CPU dependency profile, before creating a transfer stage.
            from .runtime_capability import validate
            if not validate("cpu")["runtime_ready"]:
                raise InferenceError("DEPENDENCY_MISSING", "Configure a qualified CPU runtime before starting a model download.")
            self.cancelled = Event()
            installer = create_installer(model, root, self.cancelled, self.publish)
            self.publish(installer.status)
            self.thread = Thread(target=installer.execute, daemon=True)
            self.thread.start()
            return {"transfer_id": installer.status["transfer_id"]}
        raise InferenceError("UNKNOWN_METHOD", "Unsupported transfer operation.")

    def run(self):
        try:
            while True:
                raw = sys.stdin.buffer.readline(MAX_LINE + 1)
                if not raw:
                    break
                request_id = "invalid"
                method = None
                try:
                    if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
                        while raw and not raw.endswith(b"\n"):
                            raw = sys.stdin.buffer.readline(MAX_LINE + 1)
                        raise InferenceError("INVALID_REQUEST", "Invalid transfer request byte boundary.")
                    message = json.loads(raw)
                    request_id = message.get("id", "invalid")
                    if not isinstance(request_id, str) or not re.fullmatch(r"[1-9][0-9]{0,127}", request_id):
                        request_id = "invalid"  # Never echo an oversized/untrusted ID into the error envelope.
                        raise InferenceError("INVALID_REQUEST", "Protocol v2 and ordered decimal IDs required.")
                    if message.get("protocol_version") != VERSION:
                        raise InferenceError("INVALID_REQUEST", "Protocol v2 and ordered decimal IDs required.")
                    if int(request_id) <= self.last_id:
                        raise InferenceError("STALE_REQUEST", "Request ID was already admitted.")
                    self.last_id = int(request_id)
                    method = message.get("method")
                    params = message.get("params", {})
                    if not isinstance(params, dict):
                        raise InferenceError("INVALID_REQUEST", "params must be an object.")
                    payload = self.handle(method, params)
                    kind = "result"
                except Exception as exc:
                    kind, payload = "error", error_payload(getattr(exc, "code", "TRANSFER_ERROR"), str(exc))
                sys.stdout.write(encode_response({"protocol_version": VERSION, "id": request_id, "type": kind, "payload": payload}))
                sys.stdout.flush()
                if method == "shutdown" and kind == "result":
                    break
        finally:
            self.cancelled.set()
            if self.thread:
                self.thread.join(timeout=4)


def main():
    from .worker import JsonFormatter
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    TransferWorker().run()
    return 0
