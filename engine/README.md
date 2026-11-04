# Local inference engine

Follow the root [manual setup](../README.md#manual-developer-build). The controller starts with `python -I -B -u engine/worker.py`; its UTF-8 NDJSON stdout is reserved for protocol v2 and diagnostics use stderr. Startup/inspection does not load a model. AI dependencies, media tools and checkpoints are installed separately.

[Engine contracts](../docs/ENGINE_CONTRACTS.md) describe controller/native isolation, trust, durable jobs, progress, reconstruction and recovery. Production entry points include the inference, History, lifecycle and transfer workers, runtime probe and managed repair worker. They must remain with their policies, locks, migrations and vendored notices.

`smoke_separation.py` is the standalone real-inference CLI for authorized local audio. `install_model.py` uses the same reviewed explicit installer as Model Manager. `benchmark.py` records evidence for exact model/runtime/device selection; it is not a generic GPU capability claim. None is a full compilation/setup wrapper. See each command's `--help` and [third-party restrictions](../THIRD_PARTY_NOTICES.md).
