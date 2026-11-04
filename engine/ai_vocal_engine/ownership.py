"""Windows ownership primitives; shared file leases survive PID reuse and cross-session discovery."""
import ctypes
from ctypes import wintypes as w
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

from .model_registry import InferenceError
from .model_storage import safe_path
from .stem_contract import unique_object


def utc():
    return datetime.now(timezone.utc).isoformat()


def file_identity(path):
    return _file_identities(path)[0]


def _file_identities(path):
    """Use Win32 identity, independent of CPython's changed Windows st_dev.

    New records retain the original 3.11 volume-DWORD/file-index contract.
    A legacy 3.12/3.13 identity is accepted only when FileIdInfo independently
    proves its full 64-bit volume serial and 128-bit file ID for this same handle.
    Signed records and keys are never rewritten to normalize their representation.
    """
    safe_path(path)
    if os.name != 'nt':
        value = Path(path).stat()
        return (f"{value.st_dev}:{value.st_ino}",)
    class Info(ctypes.Structure):
        _fields_ = [('attributes', w.DWORD), ('created', w.FILETIME), ('accessed', w.FILETIME),
                    ('written', w.FILETIME), ('volume', w.DWORD), ('size_high', w.DWORD),
                    ('size_low', w.DWORD), ('links', w.DWORD), ('index_high', w.DWORD), ('index_low', w.DWORD)]
    class Extended(ctypes.Structure):
        _fields_ = [('volume', ctypes.c_uint64), ('identifier', ctypes.c_ubyte * 16)]
    k = kernel()
    handle = k.CreateFileW(str(path), 0x80, 7, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:raise InferenceError('OWNERSHIP_UNCERTAIN', 'File identity could not be opened safely.')
    try:
        k.GetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.POINTER(Info)]
        info = Info()
        if not k.GetFileInformationByHandle(handle, ctypes.byref(info)) or info.attributes & 0x400:
            raise InferenceError('OWNERSHIP_UNCERTAIN', 'File identity is unavailable or a reparse point.')
        values = [f'{info.volume}:{(info.index_high << 32) | info.index_low}']
        k.GetFileInformationByHandleEx.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        extended = Extended()
        if k.GetFileInformationByHandleEx(handle, 18, ctypes.byref(extended), ctypes.sizeof(extended)):
            values.append(f'{extended.volume}:{int.from_bytes(bytes(extended.identifier), "little")}')
        return tuple(values)
    finally:k.CloseHandle(handle)


def identity_matches(path, expected):
    return isinstance(expected, str) and expected in _file_identities(path)


def verified_identity(path, expected):
    if not identity_matches(path, expected):
        raise InferenceError('OWNERSHIP_UNCERTAIN', 'Recorded filesystem identity differs from the actual object; files were retained.')
    return expected


def read_metadata(path, limit=32768):
    safe_path(path)
    if path.stat().st_size > limit:
        raise InferenceError("OWNERSHIP_UNCERTAIN", "Ownership metadata exceeds its limit.")
    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Non-finite metadata")))
    if not isinstance(value, dict):
        raise InferenceError("OWNERSHIP_UNCERTAIN", "Ownership metadata is not an object.")
    return value


def kernel():
    if os.name != "nt":
        raise InferenceError("PLATFORM_UNSUPPORTED", "Ownership leases require Windows.")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k.CreateFileW.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    return k


class FileLease:
    """A kernel share-deny lease; acquisition never truncates the lock file."""
    def __init__(self, path, timeout=0):
        safe_path(path)
        self.k, self.handle = kernel(), None
        deadline = time.monotonic() + timeout
        while True:
            handle = self.k.CreateFileW(str(path), 0xC0000000, 0, None, 4, 0x80, None)  # OPEN_ALWAYS
            if handle != ctypes.c_void_p(-1).value:
                self.handle = handle
                break
            error = ctypes.get_last_error()
            if error not in (32, 33) or time.monotonic() >= deadline:
                raise InferenceError("RESOURCE_IN_USE" if error in (32, 33) else "OWNERSHIP_UNCERTAIN",
                                     "Ownership lease is busy or could not be acquired safely.")
            time.sleep(.025)

    def close(self):
        if self.handle is not None:
            self.k.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def process_identity(pid=None):
    pid = os.getpid() if pid is None else pid
    k = kernel()
    handle = k.OpenProcess(0x1000 | 0x100000, False, pid)
    if not handle:
        raise InferenceError("OWNERSHIP_UNCERTAIN", "Process identity cannot be read.")
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle, *[ctypes.byref(v) for v in times]):
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Process creation time cannot be read.")
        return {"pid": pid, "created_filetime": str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)}
    finally:
        k.CloseHandle(handle)


def process_status(identity):
    """dead/reused are distinguishable from unknown; unknown must retain data."""
    if not isinstance(identity, dict) or set(identity) != {"pid", "created_filetime"}:
        return "unknown"
    if type(identity["pid"]) is not int or not 0 < identity["pid"] < 2**32:
        return "unknown"
    if not isinstance(identity["created_filetime"], str) or not identity["created_filetime"].isdigit():
        return "unknown"
    k = kernel()
    handle = k.OpenProcess(0x1000 | 0x100000, False, identity["pid"])
    if not handle:
        return "dead" if ctypes.get_last_error() == 87 else "unknown"
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle, *[ctypes.byref(v) for v in times]):
            return "unknown"
        created = str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        if created != identity["created_filetime"]:
            return "reused"
        wait = k.WaitForSingleObject(handle, 0)
        return "dead" if wait == 0 else "live" if wait == 0x102 else "unknown"
    finally:
        k.CloseHandle(handle)


def default_state_root():
    value = os.environ.get("AVS_STATE_DIRECTORY")
    return safe_path(Path(value) if value else Path(os.environ["LOCALAPPDATA"]) / "AIVocalStudio" / "Recovery")


class DirectoryPins:
    """Pin owned roots/children without FILE_SHARE_DELETE; never lock the user's whole home."""
    def __init__(self):
        self.k, self.handles = kernel(), {}

    def acquire(self, path):
        path = safe_path(Path(path))
        class Info(ctypes.Structure):
            _fields_ = [("attributes", w.DWORD), ("creation", w.FILETIME), ("access", w.FILETIME),
                        ("write", w.FILETIME)] + [(n, w.DWORD) for n in ("volume", "high", "low", "links", "index_high", "index_low")]
        self.k.GetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.POINTER(Info)]
        for directory in [path]:
            key = str(directory).casefold()
            if key in self.handles:
                continue
            handle = self.k.CreateFileW(str(directory), 0x80, 3, None, 3, 0x02200000, None)
            if handle == ctypes.c_void_p(-1).value:
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Directory identity could not be pinned safely.")
            info = Info()
            if not self.k.GetFileInformationByHandle(handle, ctypes.byref(info)) or info.attributes & 0x400 or not info.attributes & 0x10:
                self.k.CloseHandle(handle)
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Pinned directory is a reparse point or invalid.")
            self.k.GetFinalPathNameByHandleW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD]
            buffer = ctypes.create_unicode_buffer(32768)
            length = self.k.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
            actual = buffer.value.removeprefix("\\\\?\\")
            if not length or length >= len(buffer) or os.path.normcase(os.path.normpath(actual)) != os.path.normcase(os.path.normpath(str(directory))):
                self.k.CloseHandle(handle)
                raise InferenceError("OWNERSHIP_UNCERTAIN", "Pinned directory resolved to another path.")
            self.handles[key] = handle

    def release(self, path):
        handle = self.handles.pop(str(path).casefold(), None)
        if handle is not None:
            self.k.CloseHandle(handle)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        for handle in reversed(list(self.handles.values())):
            self.k.CloseHandle(handle)
        self.handles.clear()
