"""Windows same-session revision lease and owned installation storage helpers."""
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import uuid

from .model_registry import InferenceError


def safe_path(path):
    path = Path(path)
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise InferenceError("INVALID_PATH", "Model storage must be an absolute local path.")
    for part in (path, *path.parents):
        if part.is_symlink() or part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & 0x400:
            raise InferenceError("INVALID_PATH", "Model storage cannot use symlinks or reparse points.")
        if part.is_file() and part.stat().st_nlink > 1:
            raise InferenceError("INVALID_PATH", "Owned transfer files cannot be hard links.")
    return path


def atomic_json(path, value):
    safe_path(path)
    raw = json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True).encode()
    if len(raw) > 32768:
        raise InferenceError("TRANSFER_METADATA", "Transfer metadata exceeds its bound.")
    temporary = path.with_name(".state-" + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


class RevisionLease:
    """OS releases ownership on process death; no write access to weights needed."""
    def __init__(self, root, model):
        if os.name != "nt":
            raise InferenceError("PLATFORM_UNSUPPORTED", "Model installation leases require Windows.")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        key = str(Path(root).resolve()).casefold() + "@" + model["model_id"] + "@" + model["revision_id"]
        handle = kernel.CreateMutexW(None, False, "Global\\AIVocalStudio-Model-" + hashlib.sha256(key.encode()).hexdigest())
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self.kernel, self.handle = kernel, handle
        if kernel.WaitForSingleObject(handle, 0) not in (0, 0x80):
            kernel.CloseHandle(handle)
            self.handle = None
            raise InferenceError("MODEL_IN_USE", "This revision is in use by inference or another installer. Finish it and retry.")

    def close(self):
        if self.handle:
            self.kernel.ReleaseMutex(self.handle)
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def promote(source, target):
    safe_path(source)
    safe_path(target)
    if os.name != "nt":
        raise InferenceError("PLATFORM_UNSUPPORTED", "Atomic installation requires Windows.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    # Zero flags: same-volume rename, no replacement/copy fallback.
    if not kernel.MoveFileExW(str(source), str(target), 0):
        raise ctypes.WinError(ctypes.get_last_error())
