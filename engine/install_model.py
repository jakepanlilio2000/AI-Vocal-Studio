"""Explicit reviewed installation CLI, shared with the desktop transfer worker."""
import argparse
import json
from pathlib import Path
import signal
import sys
from threading import Event
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_vocal_engine.model_download import create_installer
from ai_vocal_engine.model_registry import MODEL_ID, MODEL_REVISION, manifest


def main():
    parser = argparse.ArgumentParser(description="Explicit HTTPS installation of a reviewed immutable model revision.")
    parser.add_argument("--model-directory", required=True)
    parser.add_argument("--model-id", default=MODEL_ID)
    parser.add_argument("--revision-id", default=MODEL_REVISION)
    args = parser.parse_args()
    cancel = Event()
    signal.signal(signal.SIGINT, lambda *_: cancel.set())
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: cancel.set())
    previous = None
    last_time = 0

    def publish(status):
        nonlocal previous, last_time
        now = time.monotonic()
        if status["stage"] != previous or now - last_time >= .2:
            print(json.dumps(status, ensure_ascii=True), flush=True)
            previous, last_time = status["stage"], now
    try:
        installer = create_installer(manifest(args.model_id, args.revision_id), Path(args.model_directory).absolute(), cancel, publish)
        installer.execute()
        print(json.dumps(installer.status, ensure_ascii=True), flush=True)
        return 0 if installer.status["stage"] == "installed" else 130 if installer.status["stage"] == "canceled" else 1
    except Exception as exc:
        print(json.dumps({"error": {"code": getattr(exc, "code", "INSTALL_FAILED"), "message": str(exc)[:1024]}}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
