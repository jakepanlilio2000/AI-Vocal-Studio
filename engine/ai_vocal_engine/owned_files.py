"""Handle-bound NTFS rename/deletion, with no replacement and no path-following recursion."""
import ctypes
from ctypes import wintypes as w
import hashlib
import os
from pathlib import Path

from .model_registry import InferenceError
from .model_storage import safe_path
from .ownership import kernel


class Info(ctypes.Structure):
    _fields_ = [("attributes", w.DWORD), ("creation", w.FILETIME), ("access", w.FILETIME), ("write", w.FILETIME)] + [
        (n, w.DWORD) for n in ("volume", "size_high", "size_low", "links", "index_high", "index_low")]


class OwnedHandle:
    def __init__(self, path, directory=False, read_only=False):
        self.path, self.k, self.handle = safe_path(Path(path)), kernel(), None
        flags = 0x00200000 | (0x02000000 if directory else 0)
        access = 0x10080 if directory else 0x80010080  # DELETE/read attributes, plus read file data
        if read_only:access &= ~0x10000
        handle = self.k.CreateFileW(str(self.path), access, 3 if directory else 1, None, 3, flags, None)
        if handle == ctypes.c_void_p(-1).value:
            raise InferenceError("STORAGE_IN_USE", "Owned file/directory is busy, read-only or inaccessible.")
        self.handle = handle
        self.k.GetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.POINTER(Info)]
        self.k.SetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        info = Info()
        if not self.k.GetFileInformationByHandle(handle, ctypes.byref(info)) or info.attributes & 0x400 or bool(info.attributes & 0x10) != directory or not directory and info.links != 1:
            self.close()
            raise InferenceError("OWNERSHIP_UNCERTAIN", "Owned handle has a reparse point, alias or incorrect type.")
        self.identity = f"{info.volume}:{(info.index_high << 32) | info.index_low}"
        self.size = (info.size_high << 32) | info.size_low
        self.directory = directory
        self.read_only = read_only

    def digest(self):
        if self.directory:
            raise ValueError("Cannot hash a directory handle.")
        self.k.ReadFile.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
        digest, buffer, length = hashlib.sha256(), ctypes.create_string_buffer(1024 * 1024), w.DWORD()
        while True:
            if not self.k.ReadFile(self.handle, buffer, len(buffer), ctypes.byref(length), None):
                raise InferenceError("STORAGE_READ", "Owned checkpoint could not be read.")
            if not length.value:
                break
            digest.update(buffer.raw[:length.value])
        return digest.hexdigest()

    def rename(self, target):
        if self.read_only:raise InferenceError('STORAGE_ACCESS','Read-only inspection cannot rename owned files.')
        target = safe_path(Path(target))
        if target.exists():
            raise InferenceError("STORAGE_COLLISION", "Destination exists; nothing was overwritten.")
        class Rename(ctypes.Structure):
            _fields_ = [("flags", w.DWORD), ("root", w.HANDLE), ("length", w.DWORD), ("name", w.WCHAR * (len(str(target)) + 1))]
        value = Rename()
        value.flags, value.root, value.length, value.name = 0, None, len(str(target).encode("utf-16-le")), str(target)
        if not self.k.SetFileInformationByHandle(self.handle, 3, ctypes.byref(value), ctypes.sizeof(value)):
            raise InferenceError("STORAGE_RENAME", "Atomic owned rename failed; source was retained.")
        self.path = target

    def delete(self):
        if self.read_only:raise InferenceError('STORAGE_ACCESS','Read-only inspection cannot delete owned files.')
        class Disposition(ctypes.Structure):
            _fields_ = [("delete", w.BOOL)]
        value = Disposition(True)
        if not self.k.SetFileInformationByHandle(self.handle, 4, ctypes.byref(value), ctypes.sizeof(value)):
            raise InferenceError("STORAGE_DELETE", "Confirmed owned deletion failed; retry the journaled operation.")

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
