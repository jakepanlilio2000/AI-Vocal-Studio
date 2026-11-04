"""Permanent public-repository hygiene, documentation and worker-readiness tooling.

Uses no dedicated tests, private audio fixtures, models or third-party Python packages.
This is not a replacement for the excluded regression suites or inference validation.
"""
import json
import hashlib
from contextlib import closing
import os
import sqlite3
import tempfile
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ("tests/", "engine/tests/", "engine/integration_tests/", "internal/ai-notes/", ".tools/", ".venv", "artifacts/", "models-cache/")
PRIVATE_FILES = ("scripts/test.ps1", "scripts/test-cpu-inference.ps1", "scripts/test-studio-inference.ps1")


def git(*args):
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True)
    return result.stdout.decode("utf-8").split("\0")[:-1]


def public_paths():
    return sorted(set(git("ls-files", "-z", "--cached") + git("ls-files", "-z", "--others", "--exclude-standard")))


def main():
    if sys.version_info[:2] != (3, 11):
        raise RuntimeError("Select the documented Python 3.11 interpreter.")
    paths = public_paths()
    eligible = set(paths)
    failures = []
    secret_patterns = [
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[A-Z0-9]{16}|ASIA[A-Z0-9]{16})\b"),
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
        re.compile(r"https?://[^/\s:@]+:[^@\s/]+@"),
    ]
    home_path = re.compile(r"(?i)(?:\b[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"'<>]+|/(?:home|Users)/[a-zA-Z0-9_.-]+/)")
    risky_extensions = {".onnx", ".pth", ".pt", ".ckpt", ".safetensors", ".exe", ".dll", ".db", ".sqlite", ".pfx", ".p12", ".key", ".jsonl"}
    for relative in paths:
        path = ROOT / relative
        if relative.startswith(PRIVATE) or relative in PRIVATE_FILES:
            failures.append(f"Private/generated path is tracked or eligible: {relative}")
        if path.suffix.lower() in risky_extensions:
            failures.append(f"Review unexpected runtime/model/database/key asset: {relative}")
        if path.suffix.lower() in {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aiff"} and not relative.startswith("assets/"):
            failures.append(f"Review audio outside intentional production assets: {relative}")
        if path.stat().st_size > 5 * 1024 * 1024:
            failures.append(f"Review large public file (>5 MiB): {relative}")
        if path.suffix.lower() in {".py", ".ps1", ".cs", ".xaml", ".md", ".txt", ".json", ".yml", ".yaml", ".props", ".slnx", ".config", ".example"} or path.name in {"LICENSE", ".gitignore", ".gitattributes"}:
            contents = path.read_text(encoding="utf-8-sig")
            if any(pattern.search(contents) for pattern in secret_patterns):
                failures.append(f"Potential credential/private-key pattern (value omitted): {relative}")
            if home_path.search(contents):
                failures.append(f"Review machine-specific home path: {relative}")
            if path.suffix == ".py":
                compile(contents, str(path), "exec")
            if path.suffix == ".md":
                targets = re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", contents)
                targets += re.findall(r'<img\b[^>]*\bsrc=[\"\']([^\"\']+)[\"\']', contents, re.I)
                for target in targets:
                    target = target.strip().removeprefix("<").removesuffix(">")
                    parts = urlsplit(target)
                    if parts.scheme or not parts.path:
                        continue
                    linked = (path.parent / unquote(parts.path)).resolve()
                    if not linked.is_relative_to(ROOT) or not linked.exists() or linked.relative_to(ROOT).as_posix() not in eligible:
                        failures.append(f"Broken/nonpublic relative link: {relative} -> {target}")
    for relative in ("tests/AIVocalStudio.Tests/AIVocalStudio.Tests.csproj", "engine/tests/test_worker.py", *PRIVATE_FILES,
                     "internal/ai-notes/private.md", ".venv-cpu/pyvenv.cfg", "artifacts/song.wav", "models-cache/model.safetensors", ".env", "signing.pfx"):
        result = subprocess.run(["git", "check-ignore", "--no-index", "-q", relative], cwd=ROOT)
        if result.returncode != 0:
            failures.append(f"Private path is not ignored: {relative}")
    for relative in ("engine/models/catalog.json", "engine/requirements-cpu.lock", "src/AIVocalStudio.Desktop/App.xaml",
                     "assets/audio/intentional-ui-sound.wav", "assets/images/logo.png", ".env.example", "LICENSE"):
        result = subprocess.run(["git", "check-ignore", "--no-index", "-q", relative], cwd=ROOT)
        if result.returncode != 1:
            failures.append(f"Required source/example/intentional asset is unexpectedly ignored: {relative}")
    solution = ET.parse(ROOT / "AI-Vocal-Studio.slnx").getroot()
    projects = [node.attrib["Path"] for node in solution.iter("Project")]
    if len(projects) != 3 or any(path not in eligible for path in projects):
        failures.append("The public solution must reference only the three public production projects.")
    if failures:
        for failure in failures:
            print(failure, file=sys.stderr)
        return 1
    # Public readiness validates shipped trust metadata without AI packages or weights.
    sys.path.insert(0, str(ROOT / "engine"))
    from ai_vocal_engine.catalog import load_catalog
    catalog = load_catalog()
    from ai_vocal_engine.model_download import eligible, policies, FORMAT_PARSER
    if not re.search(r"(?m)^" + re.escape(FORMAT_PARSER[0] + "==" + FORMAT_PARSER[1]) + r"(?:\s|$)",
                     (ROOT / "engine/requirements-cpu.lock").read_text(encoding="utf-8")):
        raise RuntimeError("Download parser policy differs from the existing CPU dependency lock.")
    download_policy = policies()
    for model in catalog["models"]:
        if model["installation_approved"] and model["source_url"] in download_policy:
            eligible(model, download_policy)
    # These are shipped operational media assets, not private recordings.
    fixture_root = ROOT / "assets/media-validation"
    fixture_manifest = json.loads((fixture_root / "manifest.json").read_text(encoding="utf-8"))
    for fixture in fixture_manifest["fixtures"]:
        path = fixture_root / fixture["filename"]
        if path.parent != fixture_root or hashlib.sha256(path.read_bytes()).hexdigest() != fixture["sha256"]:
            raise RuntimeError("Operational media asset identity differs from its manifest.")
    print(f"Validated catalog schema {catalog['schema_version']}, version {catalog['catalog_version']}, {len(catalog['models'])} immutable revision(s).")
    requests = [{"protocol_version": 2, "id": str(index), "method": method, "params": {}}
                for index, method in enumerate(("hello", "health_check", "list_devices", "shutdown"), 1)]
    # Readiness must never migrate or reconcile the user's real history/stages.
    with tempfile.TemporaryDirectory(prefix="avs-readiness-") as scratch:
        # Verify the shipped additive migrations and their preserved-settings
        # backup using a disposable v1 store; never touch real application data.
        from ai_vocal_engine.database import migrate, VERSION as DATABASE_VERSION
        schema_path = Path(scratch) / "migration-readiness.db"
        with closing(sqlite3.connect(schema_path)) as connection:
            with connection:
                connection.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                connection.execute("INSERT INTO settings VALUES('readiness','preserved')")
                connection.execute("PRAGMA user_version=1")
        migrate(schema_path)
        with closing(sqlite3.connect(schema_path)) as connection:
            if (connection.execute("PRAGMA user_version").fetchone()[0] != DATABASE_VERSION
                    or connection.execute("SELECT value FROM settings WHERE key='readiness'").fetchone()[0] != "preserved"
                    or connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or connection.execute("PRAGMA foreign_key_check").fetchone() is not None):
                raise RuntimeError("Disposable schema/settings migration readiness failed.")
        backups = list(schema_path.with_name(schema_path.name + ".backups").glob("*.sqlite"))
        if len(backups) != 1:
            raise RuntimeError("Verified pre-migration backup was not retained.")
        backup = backups[0]
        recorded = json.loads(backup.with_suffix(".json").read_text(encoding="utf-8"))
        if hashlib.sha256(backup.read_bytes()).hexdigest() != recorded["sha256"]:
            raise RuntimeError("Pre-migration backup identity failed.")
        with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as connection:
            if (connection.execute("PRAGMA user_version").fetchone()[0] != 1
                    or connection.execute("SELECT value FROM settings WHERE key='readiness'").fetchone()[0] != "preserved"
                    or connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok"):
                raise RuntimeError("Pre-migration backup contents were not preserved.")
        readiness_environment = {**os.environ, "AVS_STATE_DIRECTORY": str(Path(scratch)/"Recovery"),
            "AVS_DATABASE_PATH": str(Path(scratch)/"studio.db"), "AVS_REFERENCE_REGISTRY_ROOT": str(Path(scratch)/"registry")}
        worker = subprocess.run([sys.executable, "-I", "-B", "-u", str(ROOT / "engine/worker.py")],
                                input="".join(json.dumps(request) + "\n" for request in requests),
                                text=True, encoding="utf-8", capture_output=True, timeout=20, check=True, env=readiness_environment)
        responses = [json.loads(line) for line in worker.stdout.splitlines()]
        if len(responses) != len(requests) or any(response.get("id") != request["id"] or response.get("type") != "result"
                or response.get("protocol_version") != 2 for response, request in zip(responses, requests)):
            raise RuntimeError("Worker readiness/protocol negotiation failed.")
        if responses[0]["payload"]["inference_available"] or responses[0]["payload"]["models"]:
            raise RuntimeError("Worker unexpectedly loaded a model during startup.")
        transfer = subprocess.run([sys.executable, "-I", "-B", "-u", str(ROOT / "engine/transfer_worker.py")],
            input='{"protocol_version":2,"id":"1","method":"hello","params":{}}\n{"protocol_version":2,"id":"2","method":"shutdown","params":{}}\n',
            text=True, encoding="utf-8", capture_output=True, timeout=15, check=True, env=readiness_environment)
        transfer_responses = [json.loads(line) for line in transfer.stdout.splitlines()]
        if len(transfer_responses) != 2 or any(value.get("type") != "result" for value in transfer_responses):
            raise RuntimeError("Isolated transfer worker readiness failed.")
    print("Bundled download admission policy and transfer worker v2 hello/shutdown passed; no network request issued.")
    print(f"Disposable v1-to-v{DATABASE_VERSION} migration/settings/backup and {len(fixture_manifest['fixtures'])} operational media asset hashes passed; codecs/DSP/inference are separate gates.")
    print(f"Validated {len(paths)} public paths, local Markdown targets, ignore policy and Python syntax.")
    print("Worker negotiation/health/device/shutdown passed; CPU packages ready:", responses[1]["payload"]["runtime_ready"])
    print("Credential-pattern review is limited; it is not a complete secret/security scan. External links and audio hardware are not checked here.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
