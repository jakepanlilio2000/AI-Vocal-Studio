"""Optional native GPU adapters. Availability and successful execution are distinct."""
from collections import Counter
import json
from pathlib import Path
import uuid

from .model_registry import InferenceError


def profile_evidence(events: list, expected_provider: str) -> dict:
    counts = Counter(event.get("args", {}).get("provider") for event in events
                     if event.get("cat") == "Node" and event.get("args", {}).get("provider")
                     and "Memcpy" not in event.get("name", ""))
    if counts.get(expected_provider, 0) == 0:
        raise InferenceError("ACCELERATION_UNVERIFIED", "No model compute execution on the requested GPU provider was recorded. The attempt is not GPU success.")
    return {"acceleration_verified": True, "executed_provider_nodes": dict(counts),
            "evidence_scope": "First actual model call in this session; fixed graph and runtime fallback disabled for subsequent calls."}


class VerifiedSession:
    def __init__(self, session, provider):
        self.session = session
        self.provider = provider
        self.evidence = None
        self.calls = 0

    def run(self, outputs, inputs):
        result = self.session.run(outputs, inputs)
        self.calls += 1
        if self.evidence is None:
            profile = Path(self.session.end_profiling())
            try:
                if profile.stat().st_size > 32 * 1024 * 1024:
                    raise InferenceError("ACCELERATION_UNVERIFIED", "Execution trace exceeded the validation limit.")
                self.evidence = profile_evidence(json.loads(profile.read_text(encoding="utf-8")), self.provider)
            finally:
                profile.unlink(missing_ok=True)
        return result


class CudaRuntimeAdapter:
    device = "cuda"
    provider = "CUDAExecutionProvider"

    def prepare_torch(self):
        import torch
        if not torch.cuda.is_available() or torch.version.cuda is None:
            raise InferenceError("DEVICE_UNAVAILABLE", "PyTorch cannot initialize CUDA. Check the NVIDIA GPU, driver and isolated CUDA runtime.")
        try:
            # Actual allocation, kernel and synchronized read-back validate driver/runtime access.
            tensor = torch.ones((2, 2), device="cuda", dtype=torch.float32)
            product = tensor @ tensor
            torch.cuda.synchronize()
            if not torch.equal(product.cpu(), torch.full((2, 2), 2.0)):
                raise InferenceError("DEVICE_MISMATCH", "CUDA tensor smoke test returned unexpected output.")
            properties = torch.cuda.get_device_properties(0)
            self.device_info = {"name": properties.name, "device_index": 0, "total_memory_bytes": properties.total_memory,
                                "cuda_version": torch.version.cuda, "compute_capability": list(torch.cuda.get_device_capability(0)),
                                "uuid": str(getattr(properties, "uuid", ""))}
            return torch.device("cuda:0")
        except RuntimeError as exc:
            raise InferenceError("GPU_RUNTIME_ERROR", "CUDA allocation/kernel check failed. Verify driver compatibility and available memory.") from exc

    def session_options(self, ort):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        return options

    def create_session(self, model: Path, scratch: Path):
        import onnxruntime as ort
        if self.provider not in ort.get_available_providers():
            raise InferenceError("DEVICE_UNAVAILABLE", f"{self.provider} is not installed in the selected runtime.")
        if self.device == "cuda" and hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        options = self.session_options(ort)
        options.enable_profiling = True
        options.profile_file_prefix = str(scratch / ("ort-" + uuid.uuid4().hex))
        provider_options = {"device_id": "0"}
        if self.device == "cuda":
            provider_options.update(gpu_mem_limit=str(6 * 1024**3), arena_extend_strategy="kSameAsRequested")
        try:
            session = ort.InferenceSession(str(model), sess_options=options,
                                          providers=[(self.provider, provider_options), "CPUExecutionProvider"])
            session.disable_fallback()
        except Exception as exc:
            raise InferenceError("GPU_RUNTIME_ERROR", f"Could not create the {self.provider} session. Check runtime, driver, model operators and memory.") from exc
        if self.provider not in session.get_providers():
            raise InferenceError("DEVICE_MISMATCH", f"The requested {self.provider} did not activate; CPU-only execution is not reported as GPU success.")
        return VerifiedSession(session, self.provider)

    def model_smoke(self, session: VerifiedSession):
        import numpy as np
        spec = session.session.get_inputs()[0]
        shape = [1 if not isinstance(dimension, int) else dimension for dimension in spec.shape]
        if shape != [1, 4, 3072, 256] or spec.type != "tensor(float)":
            raise InferenceError("MODEL_FORMAT", "Unexpected MDX input tensor contract.")
        outputs = session.run(None, {spec.name: np.zeros(shape, dtype=np.float32)})
        if not outputs or outputs[0].shape != tuple(shape) or not np.isfinite(outputs[0]).all():
            raise InferenceError("INVALID_OUTPUT", "GPU model compatibility smoke output is invalid.")
        return session.evidence


class DirectMlRuntimeAdapter(CudaRuntimeAdapter):
    device = "directml"
    provider = "DmlExecutionProvider"

    def prepare_torch(self):
        import torch
        from .hardware import dxgi_adapters
        adapters = dxgi_adapters()
        if not adapters or adapters[0]["software"]:
            raise InferenceError("DEVICE_UNAVAILABLE", "DirectML adapter 0 is unavailable or a software adapter; it is not reported as hardware acceleration.")
        self.device_info = adapters[0]
        # DirectML accelerates this reviewed ONNX graph, not arbitrary PyTorch models.
        return torch.device("cpu")

    def session_options(self, ort):
        options = super().session_options(ort)
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        return options


def gpu_adapter(device: str):
    if device == "cuda": return CudaRuntimeAdapter()
    if device == "directml": return DirectMlRuntimeAdapter()
    raise InferenceError("DEVICE_UNSUPPORTED", "No optional GPU adapter for this device.")
