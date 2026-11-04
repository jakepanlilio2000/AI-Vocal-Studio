import json
import logging
import platform
import sys
from threading import Event, Lock, Thread, BoundedSemaphore, current_thread
import traceback

from . import __version__
from .inspection import Cancelled, InspectionError, inspect_audio
from .inference_protocol import InferenceProtocol, OPERATIONS
from .model_registry import InferenceError
from .wire import VERSION, MAX_LINE, encode_response, error_payload

READ_OPERATIONS = {"list_models", "get_result", "get_hardware_capabilities", "unload_model", "prepare_job", "start_separation"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"level": record.levelname, "component": "engine", "message": record.getMessage()}, ensure_ascii=True)


class Worker:
    def __init__(self):
        self.output_lock = Lock()
        self.state_lock = Lock()
        self.job_id: str | None = None
        self.cancelled = Event()
        self.thread: Thread | None = None
        # Ordered pipe writes use increasing canonical decimal IDs. One high-water
        # mark rejects every replay, including ancient requests, without a ledger.
        self.last_request_id = 0
        self.inference = InferenceProtocol()
        self.read_slots = BoundedSemaphore(2)
        self.read_threads = set()
        self.closing = Event()
        self.pending_reads = set()
        self.shutdown_requested = False

    def send(self, request_id: str, kind: str, payload: dict) -> None:
        with self.output_lock:
            if self.closing.is_set():
                return
            if kind in ("result", "error", "cancelled"):
                self.pending_reads.discard(request_id)
            sys.stdout.write(encode_response({"protocol_version": VERSION, "id": request_id,
                                              "type": kind, "payload": payload}))
            sys.stdout.flush()

    def error(self, request_id: str, code: str, message: str) -> None:
        self.send(request_id, "error", error_payload(code, message))

    def read_operation(self, request_id, method, params):
        try:
            self.send(request_id, "result", self.inference.handle(method, params))
        except InferenceError as exc:
            self.error(request_id, exc.code, str(exc))
        except OSError as exc:
            self.error(request_id, "IO_ERROR", str(exc))
        except Exception:
            logging.exception("Read/maintenance operation failed: %s", method)
            self.error(request_id, "INTERNAL_ERROR", "Operation failed; see local diagnostics.")
        finally:
            with self.state_lock:
                self.read_threads.discard(current_thread())
            self.read_slots.release()

    def run_job(self, request_id: str, params: dict) -> None:
        try:
            result = inspect_audio(params, self.cancelled, lambda p: self.send(request_id, "progress", p))
            terminal = ("result", result)
        except Cancelled:
            terminal = ("cancelled", {"message": "Inspection cancelled."})
        except InspectionError as exc:
            terminal = ("error", {"code": exc.code, "message": str(exc)})
        except OSError:
            terminal = ("error", {"code": "INVALID_INPUT", "message": "Cannot read the input or start FFprobe. Check paths and permissions."})
        except Exception:
            logging.error("Unexpected inspection failure: %s", traceback.format_exc())
            terminal = ("error", {"code": "INTERNAL_ERROR", "message": "Inspection failed. See local diagnostic logs."})
        # State transition and terminal send are atomic relative to new jobs/cancel.
        with self.state_lock:
            self.job_id = None
            self.send(request_id, *terminal)

    def handle(self, raw: bytes) -> bool:
        request_id = "invalid"
        try:
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError("Request must be an object.")
            candidate = request.get("id")
            if not isinstance(candidate, str) or not candidate or len(candidate) > 128:
                raise ValueError("id must be a nonempty string of at most 128 characters.")
            request_id = candidate
            if type(request.get("protocol_version")) is not int or request["protocol_version"] != VERSION:
                self.error(request_id, "PROTOCOL_MISMATCH", "Expected protocol_version 2 with increasing positive decimal request IDs.")
                return True
            method, params = request.get("method"), request.get("params")
            if not isinstance(method, str) or not isinstance(params, dict):
                raise ValueError("method must be a string and params must be an object.")
            if not request_id.isascii() or not request_id.isdecimal() or request_id.startswith("0"):
                raise ValueError("id must be a canonical positive decimal string in protocol v2.")
            sequence = int(request_id)
            if sequence <= self.last_request_id:
                self.error(request_id, "STALE_REQUEST", "Duplicate or stale request ID; requests must increase in pipe order.")
                return True
            self.last_request_id = sequence
            if method == "hello":
                from .runtime_capability import contract
                self.send(request_id, "result", {"engine_version": __version__, "python_version": platform.python_version(),
                          "runtime_contract": contract(), "progress_event_schema_versions":[1],
                          "devices": ["cpu"], "inference_available": self.inference.loaded is not None,
                          "models": [self.inference.loaded["model_id"]] if self.inference.loaded else [],
                          "operations": ["inspect_audio", *OPERATIONS]})
            elif method in OPERATIONS:
                if method in ("prepare_job", "load_model", "start_separation") and self.job_id is not None:
                    self.error(request_id, "BUSY", "An inspection is already running.")
                elif method in READ_OPERATIONS:
                    if not self.read_slots.acquire(blocking=False):
                        self.error(request_id, "BUSY", "Two verification/discovery operations are already in progress.")
                    else:
                        thread = Thread(target=self.read_operation, args=(request_id, method, params), daemon=True)
                        with self.output_lock:
                            self.pending_reads.add(request_id)
                        with self.state_lock:
                            self.read_threads.add(thread)
                        try:
                            thread.start()
                        except Exception as exc:
                            with self.state_lock:
                                self.read_threads.discard(thread)
                            self.read_slots.release()
                            self.error(request_id, "START_FAILED", str(exc))
                else:
                    self.send(request_id, "result", self.inference.handle(method, params))
            elif method == "inspect_audio":
                with self.state_lock:
                    if self.job_id is not None or self.inference.busy:
                        self.error(request_id, "BUSY", "One processing operation is already running.")
                    else:
                        self.job_id = request_id
                        self.cancelled = Event()
                        self.thread = Thread(target=self.run_job, args=(request_id, params), daemon=True)
                        try:
                            self.thread.start()
                        except Exception as exc:
                            self.job_id = None
                            self.thread = None
                            self.error(request_id, "START_FAILED", str(exc))
            elif method == "cancel":
                with self.state_lock:
                    accepted = self.job_id is not None and params.get("job_id") == self.job_id
                    if accepted:
                        self.cancelled.set()
                self.send(request_id, "result", {"accepted": accepted})
            elif method == "shutdown":
                self.shutdown_requested = True
                self.send(request_id, "result", {"stopping": True})
                return False
            else:
                self.error(request_id, "UNKNOWN_METHOD", "This worker does not support that method.")
        except InferenceError as exc:
            self.error(request_id, exc.code, str(exc))
        except OSError as exc:
            self.error(request_id, "IO_ERROR", str(exc))
        except (ValueError, UnicodeError, TypeError, RecursionError) as exc:
            self.error(request_id, "INVALID_REQUEST", str(exc))
        return True

    def run(self) -> None:
        try:
            while True:
                raw = sys.stdin.buffer.readline(MAX_LINE + 1)
                if not raw:
                    break
                if len(raw) > MAX_LINE:
                    while raw and not raw.endswith(b"\n"):
                        raw = sys.stdin.buffer.readline(MAX_LINE + 1)
                    self.error("invalid", "INVALID_REQUEST", "Request exceeds the 65536 byte limit.")
                    continue
                if not raw.endswith(b"\n"):
                    self.error("invalid", "INVALID_REQUEST", "Request is missing its newline terminator.")
                    break
                if not self.handle(raw):
                    break
        finally:
            self.cancelled.set()
            self.inference.close(interrupted=not self.shutdown_requested)
            if self.thread:
                self.thread.join(timeout=3)
            with self.output_lock:
                for request_id in self.pending_reads:
                    sys.stdout.write(encode_response({"protocol_version": VERSION, "id": request_id, "type": "cancelled",
                                                      "payload": {"message": "Worker is shutting down."}}))
                sys.stdout.flush()
                self.pending_reads.clear()
                self.closing.set()


def main() -> int:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    if sys.version_info < (3, 11):
        logging.error("This protocol host requires Python 3.11 or newer; inference requires an admitted runtime profile.")
        return 2
    # Protocol UTF-8 is explicit, including non-ASCII Windows paths.
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    logging.info("CPU controller starting; AI libraries load only on explicit load_model.")
    Worker().run()
    logging.info("Worker stopped.")
    return 0
