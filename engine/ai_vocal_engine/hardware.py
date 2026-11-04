"""Hardware inventory is descriptive; it never grants model compatibility."""
import json
import os
import platform
import subprocess
import sys
import hashlib
from copy import deepcopy
from pathlib import Path
from threading import Event

from .model_registry import ENGINE_ROOT, runtime_health, local_path, InferenceError, manifest, verify_model


def dxgi_adapters() -> list[dict]:
    """DXGI indices match DirectML device_id; 64-bit memory values avoid CIM truncation."""
    if os.name != "nt": return []
    import ctypes as c
    from ctypes import wintypes as w
    import uuid
    class Guid(c.Structure):
        _fields_ = [("data", c.c_ubyte * 16)]
    class Luid(c.Structure):
        _fields_ = [("low", w.DWORD), ("high", w.LONG)]
    class Desc(c.Structure):
        _fields_ = [("description", w.WCHAR * 128), ("vendor", w.UINT), ("device", w.UINT),
                    ("subsystem", w.UINT), ("revision", w.UINT), ("video", c.c_size_t),
                    ("system", c.c_size_t), ("shared", c.c_size_t), ("luid", Luid), ("flags", w.UINT)]
    def method(pointer, index, result, *args):
        table = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(result, c.c_void_p, *args)(table[index])
    factory = c.c_void_p()
    dxgi = c.WinDLL("dxgi")
    dxgi.CreateDXGIFactory1.argtypes = [c.POINTER(Guid), c.POINTER(c.c_void_p)]
    dxgi.CreateDXGIFactory1.restype = w.LONG
    iid = Guid((c.c_ubyte * 16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le))
    if dxgi.CreateDXGIFactory1(c.byref(iid), c.byref(factory)) != 0:
        return []
    devices = []
    try:
        for index in range(32):
            adapter = c.c_void_p()
            if method(factory, 12, w.LONG, w.UINT, c.POINTER(c.c_void_p))(factory, index, c.byref(adapter)) != 0:
                break
            try:
                desc = Desc()
                if method(adapter, 10, w.LONG, c.POINTER(Desc))(adapter, c.byref(desc)) == 0:
                    devices.append({"adapter_index": index, "name": desc.description, "vendor_id": desc.vendor,
                                    "device_id": desc.device, "dedicated_video_memory_bytes": desc.video,
                                    "shared_system_memory_bytes": desc.shared, "software": bool(desc.flags & 2),
                                    "luid": f"{desc.luid.high}:{desc.luid.low}"})
            finally: method(adapter, 2, w.ULONG)(adapter)
    finally: method(factory, 2, w.ULONG)(factory)
    return devices


def inventory() -> dict:
    result = {"cpu_name": platform.processor() or "Unknown", "logical_processors": os.cpu_count() or 1,
              "ram_bytes": None, "os_version": platform.platform(), "gpu_devices": [], "dxgi_adapters": [], "issues": []}
    if os.name != "nt":
        result["issues"].append("Detailed inventory is currently implemented for Windows only.")
        return result
    import ctypes
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            result["cpu_name"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    except OSError:
        pass

    class Memory(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_uint64) for name in ("total", "available", "page_total", "page_available", "virtual_total", "virtual_available", "extended")]
    memory = Memory(); memory.length = ctypes.sizeof(memory)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        result["ram_bytes"] = memory.total
    try:
        result["dxgi_adapters"] = dxgi_adapters()
    except (OSError, ValueError) as exc:
        result["issues"].append(f"DXGI inventory unavailable: {exc}")
    script = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new(); @(Get-CimInstance Win32_VideoController | Select-Object Name,AdapterCompatibility,AdapterRAM,DriverVersion,PNPDeviceID) | ConvertTo-Json -Compress"
    try:
        # Inventory must also work when the media/Python environment has no PATH
        # entries. Resolve the Windows-owned tool independently of user tools.
        directory = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory))
        if not 0 < length < len(directory):
            raise OSError("Windows system directory is unavailable.")
        powershell = str(Path(directory.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe")
        response = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                  capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
        if response.returncode:
            raise RuntimeError("Graphics inventory unavailable (CIM access denied or unavailable).")
        data = json.loads(response.stdout.decode("utf-8-sig")) if response.stdout.strip() else []
        if isinstance(data, dict): data = [data]
        result["gpu_devices"] = [{"name": x.get("Name"), "manufacturer": x.get("AdapterCompatibility"),
                                  "driver_version": x.get("DriverVersion"), "device_identifier": x.get("PNPDeviceID"),
                                  "reported_memory_bytes": x.get("AdapterRAM"),
                                  "memory_note": "CIM AdapterRAM is a 32-bit reported value, not reliable dedicated VRAM; unknown for allocation decisions."}
                                 for x in data]
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
        result["issues"].append(str(exc))
    return result


def runtime_probe(python: str, profile: str) -> dict:
    """Native imports happen in a short-lived isolated process, never the controller."""
    try:
        python = str(local_path(python, "runtime interpreter"))
    except InferenceError:
        return {"profile": profile, "available": False, "providers": [], "issue": "An absolute local interpreter is required."}
    if not Path(python).is_file():
        return {"profile": profile, "available": False, "providers": [], "issue": "Interpreter is not installed."}
    code = ("import json,sys,platform,importlib.metadata as m,onnxruntime as o; o.disable_telemetry_events(); "
            "data={'version':o.__version__,'providers':o.get_available_providers(),"
            "'python_version':platform.python_version(),'architecture':platform.machine(),"
            "'packages':dict(sorted((d.metadata['Name'].lower().replace('_','-'),d.version) for d in m.distributions()))}; ")
    if profile == "cuda":
        code += ("import torch; p=torch.cuda.get_device_properties(0); "
                 "data['selected_device']={'name':p.name,'device_index':0,'total_memory_bytes':p.total_memory,"
                 "'cuda_version':torch.version.cuda,'compute_capability':list(torch.cuda.get_device_capability(0)),"
                 "'uuid':str(getattr(p,'uuid',''))}; ")
    code += "print(json.dumps(data))"
    try:
        from .media import run_tool
        data = json.loads(run_tool([python, "-I", "-c", code], Event(), 8, output_limit=65536))
        return {"profile": profile, "interpreter": python, "available": True, **data, "issue": "Provider enumeration is not execution evidence."}
    except (OSError, ValueError, subprocess.SubprocessError, InferenceError) as exc:
        return {"profile": profile, "available": False, "providers": [], "issue": str(exc)}


def execution_identity(runtime: dict, host: dict, settings: dict, model=None):
    """Fail closed when a dependency cannot be identified; no native GPU imports."""
    model = model or manifest()
    profile = runtime["profile"]
    required = ("version", "interpreter", "python_version", "architecture", "packages")
    if not runtime.get("available") or any(not runtime.get(key) for key in required):
        return None
    if not host.get("cpu_name") or not host.get("os_version"):
        return None
    device = {"cpu_name": host["cpu_name"], "logical_processors": host.get("logical_processors"),
              "os_version": host["os_version"], "driver": "not-applicable"}
    if profile != "cpu":
        selected = runtime.get("selected_device")
        if profile == "cuda" and (not selected or not selected.get("uuid")):
            return None
        adapter = next((x for x in host.get("dxgi_adapters", []) if not x.get("software") and
                        (x.get("name") == selected.get("name") if profile == "cuda" else x.get("adapter_index") == 0)), None)
        if not adapter:
            return None
        marker = f"VEN_{adapter['vendor_id']:04X}&DEV_{adapter['device_id']:04X}"
        driver = next((x for x in host.get("gpu_devices", []) if marker in (x.get("device_identifier") or "").upper()
                       and x.get("driver_version")), None)
        if driver is None or not adapter.get("luid"):
            return None
        if profile == "directml" and selected is not None and selected != adapter:
            return None
        device.update(adapter=adapter, driver=driver, selected_device=selected if profile == "cuda" else adapter)
    code = hashlib.sha256()
    code_files = ("mdx_adapter.py", "runtime_adapters.py", "audio_pipeline.py", "media.py", "media_tools.py", "resource_admission.py", "stem_contract.py")
    if model.get("family") == "open_unmix":
        code_files = ("umx_adapter.py", "umx_checkpoint.py", "umx_policy.py", "audio_pipeline.py", "media.py", "media_tools.py", "resource_admission.py", "stem_contract.py",
                      "vendor/umx/model.py", "vendor/umx/filtering.py", "vendor/umx/transforms.py")
    code_files += ("progress_events.py", "native_progress.py", "media_progress.py", "hardware.py", "runtime_capability.py", "ownership.py", "staging_recovery.py", "native_resources.py", "model_storage.py",
                   "inference_protocol.py", "inference_supervisor.py", "inference_backend.py",
                   "database.py", "job_store.py", "publication.py", "model_references.py")
    for name in code_files:
        code.update((ENGINE_ROOT / "ai_vocal_engine" / name).read_bytes())
    code.update((ENGINE_ROOT / "runtime-profiles.json").read_bytes())
    code.update((ENGINE_ROOT / "persistence-schema.sql").read_bytes())
    code.update((ENGINE_ROOT / "persistence-migration-3.sql").read_bytes())
    code.update((ENGINE_ROOT / "persistence-migration-4.sql").read_bytes())
    code.update((ENGINE_ROOT / "audio-export-policy.json").read_bytes())
    revision = hashlib.sha256(json.dumps(model, sort_keys=True).encode()).hexdigest()
    return deepcopy({"schema_version": 1, "model_id": model["model_id"], "revision_id": model["revision_id"], "model_revision": revision,
            "checkpoint_sha256": model["sha256"], "adapter_id": model["adapter_id"], "adapter_version": model["adapter_version"],
            "adapter_code_sha256": code.hexdigest(),
            "runtime": {**{key: runtime[key] for key in required}, "profile": profile, "providers": sorted(runtime.get("providers", []))},
            "device": device, "settings": settings})


def compatibility_rows(runtimes: list[dict], actual: dict | None = None, host=None, settings=None) -> list[dict]:
    if actual and actual.get("model_id") == "open-unmix-umxhq":
        from importlib import metadata
        runtime = {}
        try:
            model = manifest(actual["model_id"], actual.get("revision_id"))
            runtime = deepcopy(next(x for x in runtimes if x["profile"] == "cpu"))
            runtime.update(version=metadata.version("torch"), providers=["PyTorchCPU"])
            identity = execution_identity(runtime, host or {}, settings or {}, model)
            verified = bool(identity and actual.get("identity") == identity and actual.get("checkpoint_verified")
                            and actual.get("output_verified") and actual.get("effective_device") == "cpu")
        except (InferenceError, metadata.PackageNotFoundError, StopIteration):
            verified = False
        return [{"model_id": actual["model_id"], "architecture": "open_unmix", "runtime": "pytorch", "device": device,
                 "status": "verified" if device == "cpu" and verified else "unsupported" if device != "cpu" else "unverified",
                 "runtime_version": runtime.get("version") if device == "cpu" else None,
                 "tested_status": "Actual four-stem CPU output and exact identity verified." if device == "cpu" and verified else "No enabled GPU adapter; MDX evidence does not apply.",
                 "experimental": False, "provider": "PyTorchCPU" if device == "cpu" else None}
                for device in ("cpu", "cuda", "directml")]
    rows = []
    for runtime in runtimes:
        device = runtime["profile"]
        provider = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider", "directml": "DmlExecutionProvider"}[device]
        available = runtime["available"] and provider in runtime["providers"]
        try:
            model = manifest(actual["model_id"], actual.get("revision_id")) if actual and actual.get("model_id") else manifest()
            current = execution_identity(runtime, host or {}, settings or {}, model)
        except InferenceError:
            current = None
        verified = bool(available and current and actual and actual.get("model_id") == current["model_id"]
                        and actual.get("effective_device") == device and actual.get("output_verified")
                        and actual.get("checkpoint_verified")
                        and provider in actual.get("providers", []) and actual.get("identity") == current
                        and (device == "cpu" or actual.get("acceleration_verified")))
        rows.append({"model_id": "uvr-mdx-net-inst-hq-3", "architecture": "mdx_net", "runtime": "onnxruntime",
                     "device": device, "runtime_version": runtime.get("version"),
                     "status": "verified" if verified else "available_but_untested" if available else "unavailable",
                     "tested_status": "Actual output verified in this session." if verified else "No successful model execution evidence for this runtime in this session.",
                     "experimental": device != "cpu", "provider": provider})
    return rows


def capabilities(actual=None, settings=None) -> dict:
    # Hardware refresh is explicit and is not a prerequisite for startup or CPU inference.
    actual = deepcopy(actual)
    if actual:
        actual["checkpoint_verified"] = False
        try:
            checkpoint = local_path(actual.get("checkpoint_path"), "checkpoint_path")
            actual["checkpoint_verified"] = verify_model(manifest(actual.get("model_id"), actual.get("revision_id")), checkpoint.parent) == checkpoint
        except (InferenceError, OSError):
            pass  # Preserve historical evidence, but never verify a changed/missing asset.
    info = inventory()
    runtimes = [runtime_probe(sys.executable, "cpu")]
    for profile in ("cuda", "directml"):
        path = os.environ.get("AVS_" + profile.upper() + "_PYTHON_PATH")
        runtimes.append(runtime_probe(path, profile) if path else
                        {"profile": profile, "available": False, "providers": [], "issue": "Optional isolated interpreter not configured."})
    return {**info, "runtimes": runtimes, "compatibility": compatibility_rows(runtimes, actual, info, settings),
            "actual_execution": actual, "cpu_package_health": runtime_health(),
            "selection_note": "Inventory/provider availability does not prove model execution. GPU environments remain optional and experimental."}
