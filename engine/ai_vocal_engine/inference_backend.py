"""Private subprocess host. stdout contains only bounded internal JSON messages."""
from contextlib import redirect_stdout
import ctypes
import json
import logging
import os
from pathlib import Path
import sys
import traceback
import time
from threading import Thread, Lock, Event

from .model_registry import InferenceError
from .wire import MAX_LINE, encode_response, error_payload


def deny_network(event, args):
    if event in ("socket.connect", "socket.connect_ex", "socket.getaddrinfo", "socket.bind", "socket.sendto"):
        raise PermissionError("Inference is offline: Python socket network access is disabled.")


def peak_memory_bytes():
    if os.name != "nt":
        return None
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    handle = ctypes.windll.kernel32.GetCurrentProcess
    handle.restype = wintypes.HANDLE
    get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    get_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    return counters.PeakWorkingSetSize if get_memory(handle(), ctypes.byref(counters), counters.cb) else None


def main() -> int:
    # Parent crash/forced termination must not leave an orphan consuming CPU.
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        parent = kernel.OpenProcess(0x00100000, False, int(sys.argv[2]))
        if not parent:
            return 3

        def watch_parent():
            kernel.WaitForSingleObject(parent, 0xFFFFFFFF)
            os._exit(3)

        Thread(target=watch_parent, daemon=True).start()
    sys.addaudithook(deny_network)
    from .native_resources import NativeScratchWriter
    native_ownership = NativeScratchWriter(Path(sys.argv[3]), sys.argv[4], int(sys.argv[2]))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    protocol_output = sys.stdout

    send_lock=Lock();command_id=None;active_backend=None;heartbeat_stop=Event();last_progress=(None,0)

    def send(kind, payload):
        nonlocal last_progress
        if kind=="progress":
            payload={**payload,"actual_backend":active_backend,"native_work_expected":True}
            key=(payload.get("stage"),payload.get("metric_key"));now=time.monotonic()
            if key==last_progress[0] and now-last_progress[1]<.25 and payload.get("completed_units",-1)!=payload.get("total_units",-2):return
            last_progress=(key,now)
        if kind == "error":
            payload = error_payload(payload.get("code"), payload.get("message"))
        with send_lock:
            protocol_output.write(encode_response({"type": kind, "payload": payload, "command_id":command_id}))
            protocol_output.flush()

    def heartbeat():
        from .progress_events import utc
        while not heartbeat_stop.wait(1):
            if command_id is not None:
                try:send("heartbeat",{"timestamp_utc":utc(),"native_pid":os.getpid()})
                except (OSError,ValueError):return
    Thread(target=heartbeat,daemon=True).start()
    from .native_progress import reporting
    from .worker import JsonFormatter
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    from .mdx_adapter import MdxCpuProvider
    from .contracts import ModelProvider
    provider: ModelProvider = MdxCpuProvider()
    # Library prints/progress can never corrupt protocol stdout.
    with redirect_stdout(sys.stderr), reporting(lambda p:send("progress",p)):
        while True:
            raw = sys.stdin.buffer.readline(MAX_LINE + 1)
            if not raw:
                break
            try:
                if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
                    send("error", error_payload("CHILD_PROTOCOL", "Invalid or oversized native command; stopping child."))
                    break
                command = json.loads(raw)
                command_id=command.get("command_id")
                if command["method"] == "load":
                    active_backend=None
                    send("progress", {"stage": "loading_model"})
                    from .model_registry import manifest
                    from .umx_policy import is_umx
                    selected = manifest(command["model_id"], command.get("revision_id"))
                    if is_umx(selected):
                        from .umx_adapter import UmxCpuProvider
                        if not isinstance(provider, UmxCpuProvider):
                            provider.unload()
                            provider = UmxCpuProvider()
                    elif not isinstance(provider, MdxCpuProvider):
                        provider.unload()
                        provider = MdxCpuProvider()
                    from .media_tools import executable, snapshot
                    executable('ffmpeg'); executable('ffprobe')
                    result = provider.load(command["model_id"], Path(command["model_directory"]), command["device"], Path(command["scratch_directory"]), command.get("processing_settings"), command.get("revision_id"))
                    active_backend=result["effective_device"]
                    send("progress",{"stage":"initializing_backend","activity":"Runtime initialized; model compute is verified separately"})
                    from .runtime_capability import validate, matrix
                    qualified=validate(result['effective_device'])
                    if not qualified['runtime_ready'] or not qualified['interpreter_compatible']:
                        raise InferenceError('RUNTIME_PROFILE','The native runtime does not match its admitted profile.')
                    policy=next(p for p in matrix()['profiles'] if p['id']==qualified['profile_id'])
                    result['runtime_profile']={k:qualified[k] for k in ('schema_version','profile_id','backend','python_version','architecture_bits','interpreter','packages')}
                    result['runtime_profile']['lock_sha256']=policy['lock_sha256']

                elif command["method"] == "separate":
                    from .staging_recovery import StageWriter
                    with StageWriter(command["stage_ownership"], Path(command["staging"]), int(sys.argv[2])):
                        result = provider.separate(Path(command["input_path"]), Path(command["staging"]), lambda p: send("progress", p), command.get("options"))
                else:
                    raise InferenceError("INVALID_REQUEST", "Unsupported internal operation.")
                from .media_tools import snapshot
                if snapshot() is not None: result["media_tools"] = snapshot()
                result["peak_process_working_set_bytes"] = peak_memory_bytes()
                send("result", result)
                command_id=None
            except InferenceError as exc:
                send("error", {"code": exc.code, "message": str(exc)})
            except MemoryError:
                send("error", {"code": "OUT_OF_MEMORY", "message": "The inference process exhausted memory. Retry with a lower-memory configuration or CPU."})
            except (ImportError, OSError) as exc:
                logging.error("Native dependency or file failure: %s", traceback.format_exc())
                send("error", {"code": "RUNTIME_ERROR", "message": str(exc) + " Check CPU setup, paths, permissions and native DLLs."})
            except Exception:
                logging.error("Inference failure: %s", traceback.format_exc())
                detail = str(sys.exc_info()[1]).lower()
                memory_failure = any(token in detail for token in ("out of memory", "outofmemory", "bad_alloc", "failed to allocate memory"))
                send("error", {"code": "OUT_OF_MEMORY" if memory_failure else "INFERENCE_FAILED", "message": "Inference exhausted memory." if memory_failure else "Inference failed. See the local structured diagnostic log."})
    heartbeat_stop.set()
    provider.unload()
    native_ownership.close()
    return 0
