"""Explicit isolated CPU repair. Never installs into an existing or global interpreter."""
import argparse
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_vocal_engine.model_storage import atomic_json, safe_path
from ai_vocal_engine.ownership import FileLease, file_identity, read_metadata, utc
from ai_vocal_engine.runtime_capability import matrix


def repair(root, wheelhouse=None):
    profile = next((p for p in matrix()["profiles"] if p["backend"] == "cpu" and p["status"] == "verified"
                    and p["python_version"] == platform.python_version() and p["implementation"] == platform.python_implementation()
                    and p["bits"] == struct.calcsize("P") * 8 and p["platform"] == sys.platform), None)
    if profile is None:
        raise RuntimeError("Repair needs a base matching a verified CPU runtime profile. The selected/global Python is not modified.")
    root = safe_path(root)
    root.mkdir(parents=True, exist_ok=True)
    with FileLease(root / ".repair.lock", 3):
        owner = root / "runtime-owner.json"
        if not owner.exists():
            # Discovery diagnostics may already occupy this dedicated app root.
            if set(p.name for p in root.iterdir()) - {".repair.lock", "diagnostics"}:
                raise RuntimeError("Managed runtime root has unrelated files and no ownership marker.")
            atomic_json(owner, {"schema_version": 1, "product": "AIVocalStudio.ManagedRuntimes", "identity": file_identity(root)})
        if read_metadata(owner) != {"schema_version": 1, "product": "AIVocalStudio.ManagedRuntimes", "identity": file_identity(root)}:
            raise RuntimeError("Managed runtime root identity is invalid.")
        environments = safe_path(root / "environments")
        environments.mkdir(exist_ok=True)
        attempt = uuid.uuid4().hex
        # Keep native DLL dependency paths below legacy Windows loader limits.
        # The full immutable profile/patch stays in the journal and ready marker.
        target = safe_path(environments / ("py" + profile["python_version"].split(".")[0] + profile["python_version"].split(".")[1] + "-" + attempt))
        if len(str(target).encode("utf-16-le")) // 2 > 150:
            raise RuntimeError("Managed runtime path is too long for native DLL dependencies. Choose a shorter --root; existing runtimes are preserved.")
        receipt = root / ("repair-" + attempt + ".json")
        state = {"schema_version": 1, "attempt_id": attempt, "profile_id": profile["id"], "created_utc": utc(),
                 "environment": str(target), "state": "creating", "previous_runtime_preserved": True}
        atomic_json(receipt, state)
        try:
            subprocess.run([sys.executable, "-I", "-m", "venv", str(target)], check=True, timeout=120)
            python = target / "Scripts" / "python.exe"
            engine = Path(__file__).resolve().parent
            lock = engine / profile["lock_file"]
            if hashlib.sha256(lock.read_bytes()).hexdigest() != profile["lock_sha256"]:
                raise RuntimeError("Dependency lock no longer matches the approved runtime profile.")
            args = [str(python), "-I", "-m", "pip", "install", "--require-hashes", "--only-binary=:all:", "--no-input", "--disable-pip-version-check"]
            args += ["--cache-dir", str(root / "pip-cache")]
            if wheelhouse:
                wheelhouse = safe_path(wheelhouse)
                # Resolve reviewed direct URLs only inside the explicitly supplied
                # offline wheelhouse. Preserve every admitted version and hash.
                text = lock.read_text(encoding="utf-8")
                for name, version in profile["packages"].items():
                    text = re.sub(r"^" + re.escape(name) + r" @ https://[^\s\\]+", name + "==" + version, text, flags=re.M)
                local_lock = target / "offline-requirements.lock"
                local_lock.write_text(text, encoding="utf-8")
                args += ["--no-index", "--find-links", str(wheelhouse), "-r", str(local_lock)]
            else:
                args += ["--index-url", "https://pypi.org/simple", "-r", str(lock)]
            state["state"] = "installing"
            atomic_json(receipt, state)
            environment = {k: v for k, v in os.environ.items() if not k.startswith("PIP_")}
            environment["PIP_CONFIG_FILE"] = os.devnull
            subprocess.run(args, check=True, timeout=1800, env=environment)
            subprocess.run([str(python), "-I", "-m", "pip", "check"], check=True, timeout=60)
            probe = subprocess.run([str(python), "-I", "-B", str(engine / "runtime_probe.py"), "cpu"], capture_output=True, timeout=60, check=True)
            result = json.loads(probe.stdout)
            if not result["runtime_ready"] or not result["native_imports_checked"] or result["profile_id"] != profile["id"]:
                raise RuntimeError("Replacement runtime failed full dependency/native validation.")
            atomic_json(target / "runtime-ready.json", {"schema_version": 1, "profile_id": profile["id"], "lock_sha256": profile["lock_sha256"], "validated_utc": utc(), "identity": file_identity(target)})
            state.update(state="verified", interpreter=str(python), validation=result)
            atomic_json(receipt, state)
            return state
        except BaseException as exc:
            state.update(state="failed", error=type(exc).__name__ + ": " + str(exc)[:1000])
            atomic_json(receipt, state)
            raise


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--wheelhouse", type=Path)
    p.add_argument("--confirmed", action="store_true", required=True)
    a = p.parse_args()
    try:
        with redirect_stdout(sys.stderr):
            result = repair(a.root, a.wheelhouse)
        print(json.dumps(result, ensure_ascii=True))
    except BaseException as exc:
        print(json.dumps({"schema_version": 1, "state": "failed", "error": str(exc)[:1000], "previous_runtime_preserved": True}))
        raise SystemExit(1)
