"""Separate offline lifecycle worker, protocol v2. No AI or download operations."""
import json
from pathlib import Path
import sys
from threading import Event, Lock, Thread
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_vocal_engine.model_lifecycle import ModelLifecycle
from ai_vocal_engine.model_registry import InferenceError
from ai_vocal_engine.stem_contract import unique_object
from ai_vocal_engine.wire import MAX_LINE, VERSION, encode_response
from ai_vocal_engine.inference_backend import deny_network
sys.addaudithook(deny_network)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    lifecycle = ModelLifecycle()
    lock, cancelled, thread = Lock(), Event(), None
    status = None
    last = 0

    def execute(method, params):
        nonlocal status
        def progress(value):
            with lock:
                status["progress"] = value
        try:
            if method == "relocate":
                result = lifecycle.relocate(params["operation_id"], cancelled, progress)
            elif method == "remove":
                result = lifecycle.remove(params["operation_id"], params["confirmation_token"], params.get("confirmed"))
            elif method == "recover":
                result = lifecycle.store.recover(params.get("limit"), params.get("byte_limit"), cancelled)
                if result.get("cancelled"):
                    raise InferenceError("CANCELLED", "Recovery paused between stages. Diagnostics retain completed reclamation actions.")
            else:
                raise InferenceError("INVALID_REQUEST", "Unknown lifecycle operation.")
            with lock:
                status.update(state="completed", result=result)
        except BaseException as exc:
            with lock:
                status.update(state="cancelled" if getattr(exc, "code", None) == "CANCELLED" else "failed",
                              error={"code": getattr(exc, "code", "LIFECYCLE_FAILED"), "message": str(exc)[:1800]})

    while True:
        raw = sys.stdin.buffer.readline(MAX_LINE + 1)
        if not raw:
            break
        request_id = "invalid"
        request = {}
        try:
            if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
                raise InferenceError("INVALID_REQUEST", "Lifecycle request exceeds its bound.")
            request = json.loads(raw, object_pairs_hook=unique_object, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Non-finite JSON")))
            if not isinstance(request, dict):
                request = {}
                raise InferenceError("INVALID_REQUEST", "Lifecycle request must be an object.")
            request_id = request.get("id", "invalid")
            if request.get("protocol_version") != VERSION or not isinstance(request_id, str) or not request_id.isdigit() or int(request_id) <= last:
                raise InferenceError("INVALID_REQUEST", "Protocol version or request sequence is invalid.")
            last = int(request_id)
            method, params = request["method"], request.get("params", {})
            if not isinstance(params, dict):
                raise InferenceError("INVALID_REQUEST", "Lifecycle parameters must be an object.")
            active = status is not None and status["state"] == "running"
            if method == "hello":
                result = {"protocol_version": 2, "lifecycle_schema_version": 1, "network": "offline-only", "operations": ["storage_summary", "describe", "plan_removal", "prepare_relocation", "start_operation", "get_status", "cancel_operation", "acknowledge_relocation", "operation_details", "shutdown"]}
            elif method == "get_status":
                with lock:
                    if status is None or params.get("job_id") != status["job_id"]:
                        raise InferenceError("UNKNOWN_JOB", "Lifecycle job is unknown.")
                    result = dict(status)
            elif method == "cancel_operation":
                if active and status["kind"] in ("relocate", "recover"):
                    cancelled.set()
                result = {"accepted": active and status["kind"] in ("relocate", "recover"), "notice": "Confirmed removal finishes its journaled commit; it is not silently undone."}
            elif method == "shutdown":
                cancelled.set()
                if thread:
                    thread.join(timeout=15)
                result = {"stopped": True}
            elif active:
                raise InferenceError("BUSY", "Finish or pause the current lifecycle operation first.")
            elif method == "storage_summary":
                result = lifecycle.storage_summary(Path(params["model_directory"]))
            elif method == "describe":
                result = lifecycle.describe(Path(params["model_directory"]), params["model_id"], params["revision_id"])
            elif method == "plan_removal":
                result = lifecycle.plan_removal(Path(params["model_directory"]), params["model_id"], params["revision_id"])
            elif method == "prepare_relocation":
                result = lifecycle.prepare_relocation(Path(params["source_root"]), Path(params["destination_root"]))
            elif method == "acknowledge_relocation":
                result = lifecycle.acknowledge_relocation(params["operation_id"], Path(params["configured_root"]))
            elif method == "operation_details":
                value = lifecycle.read(params["operation_id"])
                result = {key: value[key] for key in ("operation_id", "kind", "state", "model_id", "revision_id", "source_root", "destination_root", "total_bytes", "removed_bytes", "source_preserved", "configuration_committed") if key in value}
                if value["kind"] == "remove":
                    result["confirmation_token"] = lifecycle.store.sign({k: value[k] for k in ("operation_id", "model_id", "revision_id", "source_identity", "revision_identity", "confirmation_nonce")})
            elif method == "start_operation":
                kind = params.get("kind")
                if kind not in ("remove", "relocate", "recover"):
                    raise InferenceError("INVALID_REQUEST", "Unknown lifecycle operation kind.")
                cancelled = Event()
                status = {"schema_version": 1, "job_id": uuid.uuid4().hex, "operation_id": params.get("operation_id"), "kind": kind,
                          "state": "running", "progress": {"stage": "starting", "bytes": 0, "total_bytes": 0}}
                thread = Thread(target=execute, args=(kind, params), daemon=False)
                thread.start()
                result = {"job_id": status["job_id"], "state": "running"}
            else:
                raise InferenceError("UNKNOWN_METHOD", "Unknown lifecycle command.")
            response = {"protocol_version": 2, "id": request_id, "type": "result", "payload": result}
        except BaseException as exc:
            response = {"protocol_version": 2, "id": request_id, "type": "error", "payload": {"code": getattr(exc, "code", "INVALID_REQUEST"), "message": str(exc)[:1800]}}
        sys.stdout.write(encode_response(response));sys.stdout.flush()
        if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
            break
        if request.get("method") == "shutdown":
            return 0
    cancelled.set()
    if thread:
        thread.join(timeout=15)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
