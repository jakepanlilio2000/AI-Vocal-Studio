"""Parse reviewed ONNX as data, never import checkpoint code or external tensors."""
import json
from pathlib import Path
import sys

from .model_registry import InferenceError


def validate_onnx(path):
    import onnx
    graph = onnx.load(str(path), load_external_data=False)
    if graph.functions or graph.training_info:
        raise ValueError("Local functions/training graphs are not admitted by this adapter.")

    def inspect(message):
        if isinstance(message, onnx.TensorProto) and (message.external_data or message.data_location == onnx.TensorProto.EXTERNAL):
            raise ValueError("External tensor data is not allowed.")
        if isinstance(message, (onnx.NodeProto, onnx.OperatorSetIdProto)) and message.domain not in ("", "ai.onnx"):
            raise ValueError("Custom ONNX domains are not allowed.")
        for field, value in message.ListFields():
            if field.message_type:
                for item in value if field.is_repeated else (value,):
                    inspect(item)
    inspect(graph)
    onnx.checker.check_model(graph)


def validate_isolated(path, cancelled):
    from .media import run_tool
    code = ("import sys;sys.path.insert(0,sys.argv[1]);from ai_vocal_engine.inference_backend import deny_network;"
            "sys.addaudithook(deny_network);from ai_vocal_engine.checkpoint_format import child;child(sys.argv[2])")
    try:
        result = json.loads(run_tool([sys.executable, "-I", "-c", code, str(Path(__file__).resolve().parents[1]), str(path)],
                                     cancelled, 45, output_limit=16384))
        if not result["valid"]:
            raise InferenceError("MODEL_FORMAT", result["error"])
    except InferenceError as exc:
        if exc.code == "CANCELLED":
            raise
        raise InferenceError("MODEL_FORMAT", "Checkpoint format validation failed: " + str(exc)[:1024]) from exc


def child(path):
    try:
        validate_onnx(path)
        result = {"valid": True}
    except Exception as exc:
        result = {"valid": False, "error": str(exc)[:1024]}
    print(json.dumps(result, ensure_ascii=True))
