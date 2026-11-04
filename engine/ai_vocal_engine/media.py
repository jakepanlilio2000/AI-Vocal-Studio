"""Local, bounded FFprobe execution and shared input policy. No AI imports."""
import ctypes
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import time

from .model_registry import ENGINE_ROOT, InferenceError, local_path

FORMATS = json.loads((ENGINE_ROOT / "audio-formats.json").read_text(encoding="utf-8"))
INPUT_FLAGS = ["-protocol_whitelist", "file,pipe", "-format_whitelist", ",".join(FORMATS["demuxers"])]


def source_file(value) -> Path:
    path = local_path(value, "input_path")
    if not path.is_file() or path.stat().st_size == 0:
        raise InferenceError("INVALID_INPUT", "Choose a nonempty, readable local audio file.")
    return path


def executable(name: str, configured=None) -> str:
    from .media_tools import executable as selected_executable
    return selected_executable(name, configured)


class _ProcessJob:
    """Windows kill-on-close job: decoder also stops if its Python parent dies."""
    def __init__(self, process):
        self.handle = None
        if os.name != "nt":
            return
        from ctypes import wintypes as w

        class Basic(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                        ("flags", w.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                        ("active", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]
        class Io(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ("read_ops", "write_ops", "other_ops", "read", "write", "other")]
        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", Io), ("process_memory", ctypes.c_size_t),
                        ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
        kernel.CreateJobObjectW.restype = w.HANDLE
        kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        kernel.CloseHandle.argtypes = [w.HANDLE]
        self.kernel = kernel
        self.handle = kernel.CreateJobObjectW(None, None)
        info = Extended()
        info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.handle or not kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)) or not kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
            self.close()
            raise InferenceError("MEDIA_PROCESS_FAILED", "Could not isolate the media process for safe cancellation.")

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def run_tool(args: list[str], cancelled: Event, timeout: float, output_limit=1024 * 1024) -> bytes:
    from .media_progress import observe
    with observe(args) as (observed,poll):
        return _run_tool(observed,cancelled,timeout,output_limit,poll)


def _run_tool(args: list[str], cancelled: Event, timeout: float, output_limit=1024 * 1024, progress_poll=lambda:None) -> bytes:
    # Disk-backed captures prevent unbounded communicate() buffers and pipe deadlocks.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        job = None
        try:
            job = _ProcessJob(process)
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                progress_poll()
                if cancelled.wait(0.05):
                    raise InferenceError("CANCELLED", "Media processing cancelled.")
                if time.monotonic() > deadline:
                    raise InferenceError("MEDIA_TIMEOUT", "Media processing exceeded its time limit.")
                if os.fstat(out.fileno()).st_size > output_limit or os.fstat(err.fileno()).st_size > output_limit:
                    raise InferenceError("MEDIA_LIMIT", "Media tool output exceeded its safety limit.")
            if cancelled.is_set():
                raise InferenceError("CANCELLED", "Media processing cancelled.")
            if os.fstat(out.fileno()).st_size > output_limit or os.fstat(err.fileno()).st_size > output_limit:
                raise InferenceError("MEDIA_LIMIT", "Media tool output exceeded its safety limit.")
            if process.returncode:
                raise InferenceError("INVALID_AUDIO", "FFmpeg could not read/decode this input. It may be corrupt, encrypted, or use an unsupported format/codec. DRM is not supported.")
            progress_poll()
            out.seek(0)
            return out.read(output_limit)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
            if job:
                job.close()


def _duration(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (ValueError, TypeError):
        return None


def probe_audio(path: Path, ffprobe=None, cancelled=None, allow_media=False) -> dict:
    if type(allow_media) is not bool:
        raise InferenceError("INVALID_INPUT", "allow_media_containers must be a boolean.")
    raw = run_tool([executable("ffprobe", ffprobe), "-v", "error", *INPUT_FLAGS,
                    "-show_entries", "stream=index,codec_type,codec_name,sample_rate,channels,channel_layout,duration:stream_disposition=attached_pic:stream_tags=language,title:format=format_name,duration:format_tags=title,artist,album,date",
                    "-of", "json", str(path)], cancelled or Event(), 20)
    try:
        data = json.loads(raw)
        streams = data.get("streams", [])
        if len(streams) > 32:
            raise InferenceError("MEDIA_LIMIT", "At most 32 media streams are supported.")
        if not allow_media and any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic") for s in streams):
            raise InferenceError("MEDIA_DISABLED", "This file contains video. Enable audio import from media containers explicitly.")
        fmt = data.get("format", {})
        audio = []
        for s in streams:
            if s.get("codec_type") != "audio":
                continue
            rate, channels = int(s["sample_rate"]), int(s["channels"])
            if not 8000 <= rate <= 384000 or not 1 <= channels <= 32:
                raise InferenceError("INVALID_AUDIO", "Unsupported sample rate or channel count.")
            audio.append({"index": int(s["index"]), "codec": str(s["codec_name"])[:80], "sample_rate": rate,
                          "channels": channels, "channel_layout": str(s.get("channel_layout", "unknown"))[:80],
                          "duration_seconds": _duration(s.get("duration")) or _duration(fmt.get("duration")),
                          "language": str(s.get("tags", {}).get("language", ""))[:80],
                          "title": str(s.get("tags", {}).get("title", ""))[:256]})
        if not audio:
            raise InferenceError("INVALID_AUDIO", "No readable audio stream was found.")
        return {"audio_streams": audio, "container": str(fmt.get("format_name", ""))[:128],
                "tags": {k: str(v)[:512] for k, v in fmt.get("tags", {}).items()},
                "size_bytes": path.stat().st_size}
    except (ValueError, KeyError, TypeError) as exc:
        raise InferenceError("INVALID_AUDIO", "FFprobe returned invalid or unreadable audio metadata.") from exc


def select_stream(metadata: dict, index=None) -> dict:
    streams = metadata["audio_streams"]
    if index is None:
        if len(streams) != 1:
            raise InferenceError("STREAM_SELECTION_REQUIRED", "This file has multiple audio streams. Inspect it and choose a stream.")
        return streams[0]
    if type(index) is not int or not any(s["index"] == index for s in streams):
        raise InferenceError("INVALID_STREAM", "The selected audio stream is not present in this file.")
    return next(s for s in streams if s["index"] == index)
