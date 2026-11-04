"""Conservative host RAM/storage admission for the measured C.3 processing policies.

These are budgets, not memory measurements or guarantees against competing processes.
No checkpoint-size or VRAM estimate is used. See docs/ENGINE_CONTRACTS.md.
"""
import ctypes
from ctypes import wintypes
import math
import os
from pathlib import Path
import shutil

from .model_registry import InferenceError

POLICY_ID = "c3-resource-admission-v1"
MIB = 1024 ** 2
GIB = 1024 ** 3
RAM_RESERVE = 2 * GIB
DISK_RESERVE = 256 * MIB


def physical_memory():
    """Return available physical RAM and this native process's resident bytes."""
    if os.name != "nt":
        raise InferenceError("RESOURCE_UNAVAILABLE", "Resource admission currently requires Windows memory inventory.")

    class Memory(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
            (name, ctypes.c_uint64) for name in ("total", "available", "page_total", "page_available",
                                               "virtual_total", "virtual_available", "extended")]

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in ("peak", "working", "peak_paged", "paged", "peak_nonpaged",
                                                "nonpaged", "pagefile", "peak_pagefile")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(Memory)]
    kernel.GlobalMemoryStatusEx.restype = wintypes.BOOL
    memory = Memory()
    memory.length = ctypes.sizeof(memory)
    if not kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise InferenceError("RESOURCE_UNAVAILABLE", "Available physical RAM could not be measured. Retry after checking Windows resources.")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    # Zero resident credit is conservative if process inventory fails.
    resident = counters.working if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb) else 0
    return memory.available, resident


def admit_resources(staging: Path, duration, sample_rate: int, profile: str, output_format: str):
    """Admit before decoding, including all stems and a simultaneous export check.

    Missing duration uses the existing 30-minute decode ceiling, rather than zero.
    Model loading has its own isolated-process OOM recovery; this guard covers jobs.
    """
    if profile not in ("mdx", "umx") or output_format not in ("wav", "flac", "mp3"):
        raise InferenceError("INVALID_CONFIGURATION", "Unknown resource admission profile or export format.")
    if type(sample_rate) is not int or sample_rate not in (44100, 48000):
        raise InferenceError("INVALID_CONFIGURATION", "Unknown resource admission sample rate.")
    if duration is None:
        seconds = 1800
    elif type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise InferenceError("INVALID_AUDIO", "Audio duration must be finite and positive.")
    elif duration > 1800:
        raise InferenceError("AUDIO_TOO_LONG", "This adapter currently accepts at most 30 minutes per job.")
    else:
        seconds = duration
    # Cover the decoder's one-percent duration tolerance, plus per-file headers.
    pcm_bytes = math.ceil((seconds + max(1, seconds * .01)) * sample_rate) * 8 + MIB
    stems = 4 if profile == "umx" else 2
    # Decoded input + all float stems + export/verification scratch, on this volume.
    disk_required = (stems + 3) * pcm_bytes + DISK_RESERVE
    disk_free = shutil.disk_usage(staging).free
    if disk_free < disk_required:
        raise InferenceError("INSUFFICIENT_STORAGE",
                             f"This job needs a conservative {disk_required // MIB} MiB of free output/temp storage; "
                             f"{disk_free // MIB} MiB is available. Free space or choose another output volume.")
    # UMX holds one 10-second/2-second-overlap chunk. MDX additionally holds
    # whole-track NumPy arrays; its envelope includes 16 decoded PCM equivalents.
    # C.3 observed ~0.81 GB UMX and 3.33/3.65 GB MDX at 60/180 seconds.
    ram_budget = 2 * GIB if profile == "umx" else 4 * GIB + 16 * pcm_bytes
    available, resident = physical_memory()
    additional = max(0, ram_budget - resident)
    if available < additional + RAM_RESERVE:
        raise InferenceError("INSUFFICIENT_MEMORY",
                             f"This job needs {additional // MIB} MiB of additional physical RAM plus a 2048 MiB reserve; "
                             f"{available // MIB} MiB is available. Close other applications or use a shorter recording.")
    return {"policy_id": POLICY_ID, "profile": profile, "duration_budget_seconds": seconds,
            "normalized_pcm_budget_bytes": pcm_bytes,
            "disk_required_bytes": disk_required, "disk_available_bytes": disk_free,
            "native_process_ram_budget_bytes": ram_budget, "available_physical_ram_bytes": available,
            "resident_process_bytes_at_admission": resident, "additional_ram_budget_bytes": additional,
            "physical_ram_reserve_bytes": RAM_RESERVE,
            "scope": "Conservative host budgets for one job; excludes model loading, other processes, and GPU memory. "
                     "A snapshot cannot reserve resources or guarantee completion."}
