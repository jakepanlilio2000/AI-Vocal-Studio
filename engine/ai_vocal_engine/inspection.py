"""Real, read-only CPU file inspection. No separation is simulated."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from threading import Event
import time
from typing import Callable
from .media import source_file, probe_audio
from .model_registry import InferenceError


class InspectionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Cancelled(Exception):
    pass


def check_cancel(cancelled: Event) -> None:
    if cancelled.is_set():
        raise Cancelled()


def local_file(value: object) -> Path:
    try:
        return source_file(value)
    except InferenceError as exc:
        raise InspectionError(exc.code, str(exc)) from exc


def probe(path: Path, executable: object, cancelled: Event, allow_media=False) -> dict:
    try:
        metadata = probe_audio(path, executable, cancelled, allow_media)
        first = metadata["audio_streams"][0]
        return {**metadata, **{key: first[key] for key in ("duration_seconds", "sample_rate", "channels", "codec")},
                "metadata_note": "Select an audio stream before separation." if len(metadata["audio_streams"]) > 1
                else "Stream metadata verified by FFprobe; full decode is validated before separation."}
    except InferenceError as exc:
        if exc.code == "CANCELLED":
            raise Cancelled() from exc
        raise InspectionError(exc.code, str(exc)) from exc


def inspect_audio(params: dict, cancelled: Event, progress: Callable[[dict], None]) -> dict:
    path = local_file(params.get("input_path"))
    before = path.stat()
    if before.st_size == 0:
        raise InspectionError("INVALID_INPUT", "The audio file is empty.")
    check_cancel(cancelled)
    metadata = probe(path, params.get("ffprobe_path"), cancelled, params.get("allow_media_containers", False))
    digest = hashlib.sha256()
    completed = 0
    last_report = 0.0
    progress({"stage": "hashing", "completed_bytes": 0, "total_bytes": before.st_size, "fraction": 0.0})
    with path.open("rb") as stream:
        while True:
            check_cancel(cancelled)
            block = stream.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
            completed += len(block)
            now = time.monotonic()
            if now - last_report >= 0.1:
                progress({"stage": "hashing", "completed_bytes": completed,
                          "total_bytes": before.st_size, "fraction": min(1.0, completed / before.st_size)})
                last_report = now
    check_cancel(cancelled)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino) or completed != before.st_size:
        raise InspectionError("FILE_CHANGED", "The input changed during inspection. Retry when it is no longer being written.")
    progress({"stage": "hashing", "completed_bytes": completed, "total_bytes": completed, "fraction": 1.0})
    return {"file_name": path.name, "size_bytes": completed, "sha256": digest.hexdigest(), **metadata}
