"""Sequential, local real-inference measurements. No quality scores or uploads."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

from smoke_separation import WorkerClient
from ai_vocal_engine.hardware import inventory
from ai_vocal_engine.model_registry import MODEL_ID, manifest, sha256, local_path, InferenceError
from ai_vocal_engine.media import source_file
from ai_vocal_engine.performance import environment_fingerprint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("benchmarks"))
    parser.add_argument("--devices", nargs="+", choices=("cpu", "cuda", "directml"), default=["cpu"])
    parser.add_argument("--repeat", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--thread-count", type=int, choices=(1, 2, 4), default=4)
    parser.add_argument("--stream-index", type=int)
    parser.add_argument("--allow-media-containers", action="store_true")
    parser.add_argument("--downmix-multichannel", action="store_true")
    parser.add_argument('--media-tools', type=Path, help='Validated media-tools-v1 JSON (configuration or discovery report). Uses the same explicit pair as the desktop.')
    args = parser.parse_args()
    if args.media_tools:
        import os
        value = json.loads(args.media_tools.read_text(encoding='utf-8'))
        os.environ['AVS_MEDIA_TOOLS_JSON'] = json.dumps(value.get('selected', value))
        from ai_vocal_engine.media_tools import snapshot
        snapshot()
    root = local_path(str(args.output_dir.resolve()), "output directory") / ("run-" + uuid.uuid4().hex)
    root.mkdir(parents=True, exist_ok=False)
    source = source_file(str(args.input.resolve()))
    digest = sha256(source)
    host = inventory()
    settings = {"thread_count": args.thread_count}
    report = {"schema_version": 2, "timestamp_utc": datetime.now(timezone.utc).isoformat(), "model_id": MODEL_ID,
              "model_sha256": manifest()["sha256"], "input_sha256": digest, "hardware": host,
              "processing_settings": settings, "runs": [],
              "measurement_notes": "Sequential fresh native processes. OS disk caches are not flushed. Peak RAM is native-process lifetime working set; GPU allocator-wide memory is unavailable. Inference includes DSP and raw stem writes, not only GPU kernels."}
    failed = False
    for device in dict.fromkeys(args.devices):
        for repetition in range(args.repeat):
            started = time.monotonic()
            row = {"requested_device": device, "repetition": repetition + 1, "output_verified": False,
                   "gpu_memory_bytes": None, "gpu_memory_note": "No complete ORT/DirectML per-job GPU allocator metric is exposed by this adapter."}
            try:
                with WorkerClient(root / f"{device}-{repetition + 1}.jsonl") as client:
                    load_started = time.monotonic()
                    job = client.request("load_model", {"model_id": MODEL_ID, "model_directory": str(args.model_dir.resolve()),
                                                       "device": device, "allow_cpu_fallback": False, "processing_settings": settings})
                    loaded = client.await_job(job["job_id"], 330)
                    load_seconds = time.monotonic() - load_started
                    job = client.request("start_separation", {"input_path": str(source), "output_directory": str(root / "stems"),
                                                              "stream_index": args.stream_index, "allow_media_containers": args.allow_media_containers,
                                                              "downmix_multichannel": args.downmix_multichannel})
                    result = client.await_job(job["job_id"])
                    total = time.monotonic() - started
                    if sha256(source) != digest: raise RuntimeError("Original source changed.")
                    row.update(effective_device=result["effective_device"], providers=result["providers"],
                               acceleration_verified=result.get("acceleration_verified", False), execution_evidence=result.get("execution_evidence"),
                               execution_device=result.get("execution_device"), runtime_version=loaded["runtime_version"], packages=loaded["packages"],
                               evidence_identity=loaded.get("evidence_identity"), checkpoint_path=loaded.get("model_path"),
                               environment_fingerprint=environment_fingerprint(host, device), model_load_seconds=load_seconds,
                               **result["timings"], total_seconds=total, input_duration_seconds=result["input"]["duration_seconds"],
                               input_sample_rate=result["input"]["selected_stream"]["sample_rate"], input_channels=result["input"]["selected_stream"]["channels"],
                               audio_seconds_per_processing_second=result["input"]["duration_seconds"] / total,
                               peak_ram_bytes=result["peak_process_working_set_bytes"], output_verified=True, settings=loaded["settings"],
                               gpu_memory=result.get("gpu_memory"),
                               output_directory=result["output_directory"])
            except (RuntimeError, OSError, TimeoutError) as exc:
                failed = True
                row.update(error=str(exc), total_seconds=time.monotonic() - started)
            report["runs"].append(row)
            (root / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=True), encoding="utf-8")
    print(root / "report.json")
    return 1 if failed else 0


if __name__ == "__main__":
    try: raise SystemExit(main())
    except (InferenceError, OSError) as exc:
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
