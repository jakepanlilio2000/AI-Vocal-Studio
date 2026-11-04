"""Isolated entry point: no site packages or GPU imports are needed."""
from pathlib import Path
import sys

# -I deliberately removes cwd/PYTHONPATH. Only this application's directory is added.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_vocal_engine.worker import main

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--inference-child":
        from ai_vocal_engine.inference_backend import main as inference_main
        raise SystemExit(inference_main())
    raise SystemExit(main())
