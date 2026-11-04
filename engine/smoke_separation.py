"""Standalone v2 protocol client. Uses the same worker contract as desktop clients."""
import argparse
import json
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import sys
from threading import Thread
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_vocal_engine.wire import MAX_LINE, VERSION, encode_request


class WorkerClient:
    def __init__(self, log_path: Path, python: str = sys.executable):
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log = log_path.open("wb")
        try:
            self.process = subprocess.Popen([python, "-I", "-u", str(Path(__file__).with_name("worker.py"))],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log)
        except Exception:
            self.log.close()
            raise
        self.responses = Queue(maxsize=32)
        self.sequence = 0

        def read():
            try:
                while line := self.process.stdout.readline(MAX_LINE + 1):
                    if len(line) > MAX_LINE or not line.endswith(b"\n"):
                        raise ValueError("Oversized or incomplete worker response.")
                    self.responses.put(json.loads(line), timeout=2)
            except Exception as exc:
                try:
                    self.responses.put(exc, timeout=1)
                except Full:
                    pass  # Bounded reader; client timeout/close terminates the session.
        self.reader = Thread(target=read, daemon=True)
        self.reader.start()

    def request(self, method: str, params=None):
        self.sequence += 1
        request_id = str(self.sequence)
        self.process.stdin.write(encode_request({"protocol_version": VERSION, "id": request_id,
                                                "method": method, "params": params or {}}))
        self.process.stdin.flush()
        try:
            response = self.responses.get(timeout=120 if method == "prepare_job" else 45 if method == "get_hardware_capabilities" else 15)
        except Empty as exc:
            raise RuntimeError(f"Worker unavailable or response timed out (exit={self.process.poll()}). See log.") from exc
        if isinstance(response, Exception):
            raise response
        if response["id"] != request_id or response["protocol_version"] != VERSION:
            raise RuntimeError("Protocol correlation/version mismatch.")
        if response["type"] == "error":
            raise RuntimeError(f"{response['payload']['code']}: {response['payload']['message']}")
        if response["type"] != "result":
            raise RuntimeError("Unexpected response type.")
        return response["payload"]

    def await_job(self, job_id, timeout=7300):
        deadline, previous = time.monotonic() + timeout, None
        while time.monotonic() < deadline:
            status = self.request("get_job_status", {"job_id": job_id})
            if status["stage"] != previous:
                print(json.dumps(status), file=sys.stderr, flush=True)
                previous = status["stage"]
            if status["state"] in ("completed", "failed", "cancelled"):
                return self.request("get_result", {"job_id": job_id})
            time.sleep(0.2)
        self.request("cancel_job", {"job_id": job_id})
        raise TimeoutError("Smoke test deadline exceeded.")

    def close(self):
        try:
            if self.process.poll() is None:
                self.request("shutdown")
                self.process.wait(timeout=20)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=10)
            self.reader.join(timeout=3)
            self.process.stdin.close()
            self.process.stdout.close()
            self.log.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        try:
            self.close()
        except Exception:
            if not args or args[0] is None:
                raise
            print("Secondary worker shutdown failure; original operation error retained.", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Real reviewed-model inference through the v2 worker. No downloads.")
    parser.add_argument("--model-id", default="uvr-mdx-net-inst-hq-3")
    parser.add_argument("--revision-id")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda", "directml"), default="cpu")
    parser.add_argument("--log", type=Path, default=Path("artifacts/inference-smoke.jsonl"))
    parser.add_argument("--stream-index", type=int)
    parser.add_argument("--allow-media-containers", action="store_true")
    parser.add_argument("--downmix-multichannel", action="store_true")
    parser.add_argument("--output-format", choices=("wav", "flac", "mp3"), default="wav")
    parser.add_argument("--allow-cpu-fallback", action="store_true")
    parser.add_argument('--media-tools', type=Path, help='Validated media-tools-v1 JSON (configuration or discovery report). Uses the same explicit pair as the desktop.')
    args = parser.parse_args()
    if args.media_tools:
        import os
        value = json.loads(args.media_tools.read_text(encoding='utf-8'))
        os.environ['AVS_MEDIA_TOOLS_JSON'] = json.dumps(value.get('selected', value))
        from ai_vocal_engine.media_tools import snapshot
        snapshot()
    try:
        with WorkerClient(args.log.resolve()) as client:
            health = client.request("health_check")
            if not health["runtime_ready"]:
                raise RuntimeError("; ".join(health["issues"]) + ". " + health["remedy"])
            pending = client.request("prepare_job", {"model_id": args.model_id, "revision_id": args.revision_id,
                "model_directory": str(args.model_dir.resolve()), "device": args.device, "allow_cpu_fallback": args.allow_cpu_fallback,
                "input_path": str(args.input.resolve()), "output_directory": str(args.output_dir.resolve()), "stream_index": args.stream_index,
                "allow_media_containers": args.allow_media_containers, "downmix_multichannel": args.downmix_multichannel, "output_format": args.output_format})
            load = client.request("load_model", {"durable_job_id": pending["job_id"], "model_id": args.model_id, "revision_id": args.revision_id,
                                                "model_directory": str(args.model_dir.resolve()), "device": args.device,
                                                "allow_cpu_fallback": args.allow_cpu_fallback})
            client.await_job(load["job_id"], timeout=330)
            job = client.request("start_separation", {"durable_job_id": pending["job_id"], "durable_attempt_id": load["durable_attempt_id"], "input_path": str(args.input.resolve()),
                                                       "output_directory": str(args.output_dir.resolve()), "stream_index": args.stream_index,
                                                       "allow_media_containers": args.allow_media_containers,
                                                       "downmix_multichannel": args.downmix_multichannel, "output_format": args.output_format})
            result = client.await_job(job["job_id"])
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
    except (RuntimeError, OSError, TimeoutError, KeyboardInterrupt) as exc:
        print(f"Separation failed: {exc}. Diagnostics: {args.log.resolve()}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
