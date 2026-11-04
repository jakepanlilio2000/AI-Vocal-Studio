"""One native inference process, interruptible from a lightweight controller."""
import json
import logging
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Event, Thread, RLock
import time
import tempfile
import uuid

from .model_registry import ENGINE_ROOT, InferenceError
from .wire import MAX_LINE, encode_request
from .stem_contract import unique_object


class InferenceSupervisor:
    def __init__(self):
        self.process = None
        self.readers = []
        self.messages = Queue(maxsize=32)
        self.python = sys.executable
        self.scratch = None
        self.cleanup_lock = RLock()
        self.execution_lease = None
        self.native_heartbeat = None
        self.native_heartbeat_utc = None

    def start(self):
        if self.process is not None and self.process.poll() is None:
            return
        errors = self.stop()
        if self.process is not None or self.scratch is not None:
            error = InferenceError("CLEANUP_BLOCKED", "Previous native resources could not be released. Retry cleanup before starting another process.")
            error.cleanup_errors = errors
            raise error
        self.messages = Queue(maxsize=32)
        env = dict(os.environ, PYTHONUTF8="1", HF_HUB_OFFLINE="1", NUMBA_NUM_THREADS="4")
        env.pop("AUDIO_SEPARATOR_MODEL_DIR", None)
        from .native_resources import NativeScratch
        from .ownership import FileLease
        from .database import default_database
        database = default_database()
        self.execution_lease = FileLease(database.with_name(database.name + '.native-execution.lock'))
        self.scratch = NativeScratch()
        startup = None
        if os.name == 'nt':
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {'handle_list': [self.execution_lease.handle]}
            os.set_handle_inheritable(self.execution_lease.handle, True)
        try:
            self.process = subprocess.Popen([self.python, "-I", "-u", str(ENGINE_ROOT / "worker.py"),
                                         "--inference-child", str(os.getpid()), str(self.scratch.store.root), self.scratch.id],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env=env, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                                        startupinfo=startup, close_fds=True)
        finally:
            if os.name == 'nt':os.set_handle_inheritable(self.execution_lease.handle, False)
        self.native_pid=None
        process, messages = self.process, self.messages

        def read_output():
            try:
                while raw := process.stdout.readline(MAX_LINE + 1):
                    if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
                        raise ValueError("Oversized inference response.")
                    messages.put(json.loads(raw, object_pairs_hook=unique_object,
                                            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Non-finite JSON"))), timeout=2)
            except Exception as exc:
                try:
                    messages.put({"type": "error", "payload": {"code": "CHILD_PROTOCOL", "message": str(exc)}}, timeout=1)
                except Exception:
                    pass

        def read_log():
            for raw in iter(lambda: process.stderr.readline(4096), b""):
                logging.info("inference_child: %s", raw.decode("utf-8", "replace").rstrip())

        self.readers = [Thread(target=read_output, daemon=True), Thread(target=read_log, daemon=True)]
        for reader in self.readers:
            reader.start()

    def call(self, command: dict, cancelled: Event, progress, timeout: float) -> dict:
        if command["method"] == "load":
            target = runtime_python(command["device"])
            if self.python != target:
                errors = self.stop()
                if self.process is not None or self.scratch is not None:
                    failure = InferenceError("CLEANUP_BLOCKED", "The previous native runtime still owns resources; retry cleanup.")
                    failure.cleanup_errors = errors
                    raise failure
                self.python = target
        self.start()
        command = dict(command, scratch_directory=self.scratch.name, command_id=uuid.uuid4().hex)
        self.native_heartbeat = None;self.native_heartbeat_utc = None
        started = time.monotonic()
        try:
            self.process.stdin.write(encode_request(command))
            self.process.stdin.flush()
            while True:
                if cancelled.is_set():
                    raise InferenceError("CANCELLED", "Inference cancelled; the model was unloaded. Load it again to continue.")
                if time.monotonic() - started > timeout:
                    raise InferenceError("INFERENCE_TIMEOUT", "Inference time limit exceeded; the child was stopped. Reload the model to retry.")
                try:
                    response = self.messages.get(timeout=0.1)
                except Empty:
                    if self.process.poll() is not None:
                        raise InferenceError("CHILD_CRASH", f"Inference process exited ({self.process.returncode}). Reload the model to retry.")
                    continue
                if response.get("command_id", command["command_id"]) != command["command_id"]:continue
                if response["type"] == "heartbeat":
                    self.native_heartbeat=time.monotonic();self.native_heartbeat_utc=response["payload"].get("timestamp_utc");self.native_pid=response["payload"].get("native_pid")
                    continue
                if response["type"] == "progress":
                    payload=response["payload"]
                    progress({**payload,"metric_key":command["command_id"][:12]+"/"+str(payload.get("metric_key",payload.get("stage","unknown")))})
                elif response["type"] == "error":
                    raise InferenceError(response["payload"]["code"], response["payload"]["message"])
                elif response["type"] == "result":
                    return response["payload"]
                else:
                    raise InferenceError("CHILD_PROTOCOL", "Unexpected inference response.")
        except (BrokenPipeError, OSError) as exc:
            failure = InferenceError("CHILD_CRASH", "Inference process stopped. Reload the model to retry.")
            failure.cleanup_errors = self._cleanup_after_failure()
            raise failure from exc
        except Exception as exc:
            # Preserve the processing exception even when cleanup also fails.
            exc.cleanup_errors = list(getattr(exc, "cleanup_errors", [])) + self._cleanup_after_failure()
            raise

    def health(self):
        process=self.process
        cpu=None
        if process is not None and os.name=='nt':
            try:
                import ctypes
                from ctypes import wintypes
                values=[ctypes.c_ulonglong() for _ in range(4)]
                function=ctypes.windll.kernel32.GetProcessTimes
                function.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(ctypes.c_ulonglong)]*4
                if function(int(process._handle),*[ctypes.byref(v) for v in values]):
                    cpu=(values[2].value+values[3].value)/10000000
                    if getattr(self,'_cpu_pid',None)!=process.pid or cpu>getattr(self,'_cpu_last',-1):self._cpu_changed=time.monotonic()
                    self._cpu_pid=process.pid;self._cpu_last=cpu
            except (OSError,ValueError,AttributeError):pass
        return {"native_pid":getattr(self,"native_pid",None),"process_alive":process.poll() is None if process is not None else None,
                "observed_process_cpu_seconds":cpu,
                "cpu_activity_age_seconds":time.monotonic()-getattr(self,"_cpu_changed",0) if cpu is not None else 1e9,
                "native_heartbeat_utc":self.native_heartbeat_utc,
                "native_heartbeat_age_seconds":max(0,time.monotonic()-self.native_heartbeat) if self.native_heartbeat is not None else None,
                "supervisor_observation_utc":__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),
                "observation":"PID existence and native heartbeat are liveness, not GPU/work advancement"}

    def _cleanup_after_failure(self):
        try:
            return self.stop()
        except Exception as exc:
            logging.exception("Unexpected cleanup failure; retaining processing exception")
            return [{"operation": "stop", "type": type(exc).__name__, "message": str(exc)[:1000]}]

    def stop(self):
        with self.cleanup_lock:
            return self._stop_owned()

    def _stop_owned(self):
        """Best-effort, repeatable cleanup; retain ownership until safely released.

        A failed kill/wait must not detach a living writer or delete its scratch.
        Callers inspect retained resources before starting another native process.
        """
        errors = []

        def attempt(action, operation):
            try:
                operation()
                return True
            except Exception as exc:
                errors.append({"operation": action, "type": type(exc).__name__, "message": str(exc)[:1000]})
                logging.exception("Native cleanup failed: %s", action)
                return False

        process = self.process
        if process is not None:
            try:
                alive = process.poll() is None
            except Exception as exc:
                errors.append({"operation": "poll", "type": type(exc).__name__, "message": str(exc)[:1000]})
                return errors
            if alive:
                attempt("terminate", process.kill)
            attempt("wait", lambda: process.wait(timeout=10))
            try:
                if process.poll() is None:
                    return errors  # Still owns the writer; retry or host tree-kill.
            except Exception as exc:
                errors.append({"operation": "poll", "type": type(exc).__name__, "message": str(exc)[:1000]})
                return errors
            released = True
            for reader in self.readers:
                released &= attempt("join_reader", lambda reader=reader: reader.join(timeout=3))
                if reader.is_alive():
                    released = False
                    errors.append({"operation": "join_reader", "type": "TimeoutError", "message": "Native reader remains active; cleanup must be retried."})
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    released &= attempt("close_stream", stream.close)
            if not released:
                return errors
            self.process = None
            self.readers = []
        if self.scratch is not None and attempt("remove_scratch", self.scratch.cleanup):
            self.scratch = None
        if self.process is None and self.scratch is None and self.execution_lease is not None:
            self.execution_lease.close();self.execution_lease = None
        return errors


def runtime_python(device: str) -> str:
    if device in ("cpu", "auto"):
        return sys.executable
    if device not in ("cuda", "directml"):
        raise InferenceError("DEVICE_UNSUPPORTED", "Unknown device preference.")
    value = os.environ.get("AVS_" + device.upper() + "_PYTHON_PATH")
    if not value:
        raise InferenceError("DEVICE_UNAVAILABLE", f"Configure the separate AVS_{device.upper()}_PYTHON_PATH environment before selecting {device}.")
    from .model_registry import local_path
    path = local_path(value, "optional Python interpreter")
    if not path.is_file() or path == Path(sys.executable).resolve():
        raise InferenceError("DEVICE_UNAVAILABLE", "An existing, separate optional interpreter is required; keep the controller on CPU.")
    return str(path)
