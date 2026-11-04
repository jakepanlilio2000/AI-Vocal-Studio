"""Exact reviewed UMX-HQ bundle contract. Standard library; no model imports."""
from copy import deepcopy
import hashlib
import json

MODEL_ID = "open-unmix-umxhq"
REVISION_ID = "zenodo-3370489-v1"
ADAPTER_ID = "open-unmix-umxhq-cpu"
ADAPTER_VERSION = "1"
SOURCE_COMMIT = "fb672c9584997c2b05e148eeaa65b4c23ed4693b"
STEMS = ("vocals", "drums", "bass", "other")
ASSETS = [
    {"stem": stem, "filename": name, "size_bytes": 35637796, "sha256": digest,
     "source_url": f"https://zenodo.org/api/records/3370489/files/{name}/content", "format": "torch_state_dict"}
    for stem, name, digest in (
        ("vocals", "vocals-b62c91ce.pth", "b62c91cedbc7a066f1778ead5b5cecb377aa3a46a31af1cce7c5c8769339d083"),
        ("drums", "drums-9619578f.pth", "9619578f885c54737cb0234f9f9a4a679ee4f31438fd77fd1dbe02bb16c2da0a"),
        ("bass", "bass-8d85a5bd.pth", "8d85a5bd3f996a8867fca0e8442e077e5a3f5ec747a6112742452a8f347b39c8"),
        ("other", "other-b52fbbf7.pth", "b52fbbf76479e752bd72e02304c602ac7802aa5bfbfb9cd12054b2695d5093ab"),
    )
]
BUNDLE_SHA256 = hashlib.sha256(json.dumps(ASSETS, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
SETTINGS = {"chunk_seconds": 10, "overlap_seconds": 2, "wiener_iterations": 1,
            "wiener_window_frames": 300, "softmask": False, "residual": False}
PARAMETERS = {"nb_bins": 2049, "nb_channels": 2, "hidden_size": 512, "max_bin": 1487,
              "n_fft": 4096, "n_hop": 1024, "source_commit": SOURCE_COMMIT}
OUTPUT_CONTRACT = {"schema_version": 1, "output_count": 4, "sample_rate": 44100,
                   "alignment": {"reference": "normalized_input", "start_frame": 0, "max_frame_delta": 1},
                   "stems": [{"id": s, "display_name": s.title(), "channels": 2, "export_basename": s} for s in STEMS]}


def is_umx(model):
    return (model.get("adapter_id"), model.get("adapter_version")) == (ADAPTER_ID, ADAPTER_VERSION)


def validate_manifest(model):
    expected = {"model_id": MODEL_ID, "revision_id": REVISION_ID, "adapter_id": ADAPTER_ID,
                "adapter_version": ADAPTER_VERSION, "family": "open_unmix", "assets": ASSETS,
                "filename": "install.json", "format": "torch_state_dict_bundle", "sha256": BUNDLE_SHA256,
                "size_bytes": sum(a["size_bytes"] for a in ASSETS), "source_url": ASSETS[0]["source_url"],
                "output_stems": list(STEMS), "output_contract": OUTPUT_CONTRACT,
                "sample_rate": 44100, "sample_rates": [44100], "supported_devices": ["cpu"],
                "settings": SETTINGS, "parameters": PARAMETERS, "runtime_profiles": {"cpu": "runtime-cpu.json"},
                "legacy_flat_layout": False}
    if any(json.dumps(model.get(k), sort_keys=True, allow_nan=False, separators=(",", ":")) !=
           json.dumps(v, sort_keys=True, allow_nan=False, separators=(",", ":")) for k, v in expected.items()):
        raise ValueError("UMX-HQ requires the exact reviewed four-asset identity, settings and CPU contract.")
    return deepcopy(ASSETS)
