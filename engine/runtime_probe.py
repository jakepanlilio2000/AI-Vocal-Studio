"""Isolated, bounded by the host, read-only runtime probe. No package installation."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

def deny_network(event, args):
    if event in ("socket.connect", "socket.connect_ex", "socket.getaddrinfo", "socket.bind", "socket.sendto"):
        raise PermissionError("Runtime detection is offline.")

sys.addaudithook(deny_network)
try:
    from ai_vocal_engine.runtime_capability import validate
    result = validate(sys.argv[1] if len(sys.argv) > 1 else "cpu", native=True)
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
except BaseException as exc:
    print(json.dumps({"schema_version": 1, "runtime_ready": False, "issues": [type(exc).__name__ + ": " + str(exc)[:1000]]}))
    raise SystemExit(2)
