"""Explicit model transfer entry point; never starts with the inference worker."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_vocal_engine.transfer_worker import main

if __name__ == "__main__":
    raise SystemExit(main())
