"""Reviewed immutable catalog metadata. Standard library only; no network/code loading."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from threading import Lock

ROOT = Path(__file__).resolve().parents[1] / "models"
FAMILIES = {"mdx_net", "bs_roformer", "melband_roformer", "vr", "demucs", "open_unmix"}
ADAPTERS = {
    ("audio-separator-mdx-cpu", "1"): ("mdx_net", True),
    ("open-unmix-umxhq-cpu", "1"): ("open_unmix", True),
    ("audio-separator-bs-roformer", "1"): ("bs_roformer", False),
    ("audio-separator-melband-roformer", "1"): ("melband_roformer", False),
    ("audio-separator-vr", "1"): ("vr", False),
    ("audio-separator-demucs", "1"): ("demucs", False),
}
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,95}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
STEM = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
REQUIRED = {"model_id", "revision_id", "display_name", "description", "family", "adapter_id", "adapter_version",
            "filename", "source_url", "source_attribution", "sha256", "size_bytes", "format", "license", "license_url",
            "license_review_id", "license_status", "redistribution_approved", "installation_approved", "verification_status",
            "output_stems", "sample_rates", "sample_rate", "supported_devices", "backend_compatibility", "cpu_support",
            "memory_requirements", "settings", "parameters", "runtime_profiles", "legacy_flat_layout"}


@dataclass(frozen=True)
class ModelIdentity:
    model_id: str
    revision_id: str


def revision_digest(model):
    return hashlib.sha256(json.dumps(model, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def safe_filename(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}", value):
        return False
    base = value.split(".")[0].upper()
    return value not in (".", "..") and not value.endswith((".", " ")) and base not in {
        "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def https_url(value, allow_fragment=False):
    if not isinstance(value, str) or len(value) > 2048:
        return False
    parts = urlsplit(value)
    return parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password and (allow_fragment or not parts.fragment) and not parts.query


def require(condition, message):
    if not condition:
        raise ValueError("Invalid model catalog: " + message)


def _validate_catalog(catalog, approved_sources, revision_locks=None, previous=None):
    require(isinstance(catalog, dict) and type(catalog.get("schema_version")) is int and catalog["schema_version"] == 2, "unsupported schema_version")
    require(type(catalog.get("catalog_version")) is int and catalog["catalog_version"] > 0, "catalog_version must be positive")
    models = catalog.get("models")
    require(isinstance(models, list) and 0 < len(models) <= 500, "models must contain 1..500 revisions")
    identities = set()
    old = { (x["model_id"], x["revision_id"]): revision_digest(x) for x in (previous or {}).get("models", []) }
    if previous:
        require(catalog["catalog_version"] >= previous["catalog_version"], "catalog rollback")
    for model in models:
        require(isinstance(model, dict) and REQUIRED <= model.keys(), "missing required manifest fields")
        for key in ("model_id", "revision_id"):
            require(isinstance(model[key], str) and SLUG.fullmatch(model[key]), "invalid " + key)
        identity = (model["model_id"], model["revision_id"])
        require(identity not in identities, "duplicate model/revision identity")
        identities.add(identity)
        require(model["family"] in FAMILIES, "unknown architecture")
        adapter = (model["adapter_id"], model["adapter_version"])
        require(adapter in ADAPTERS and ADAPTERS[adapter][0] == model["family"], "invalid adapter reference")
        for key, limit in (("display_name", 160), ("description", 1024), ("source_attribution", 512), ("license", 512)):
            require(isinstance(model[key], str) and 0 < len(model[key]) <= limit, "invalid " + key)
        require(model["verification_status"] in ("reviewed_development", "unreviewed"), "unknown verification status")
        require(model["license_status"] in ("development_reviewed", "unknown"), "unknown license status")
        for key in ("installation_approved", "redistribution_approved", "legacy_flat_layout"):
            require(type(model[key]) is bool, "invalid " + key)
        require(model["format"] in ("onnx", "safetensors", "torch_state_dict", "torch_state_dict_bundle"), "unknown checkpoint format")
        from .umx_policy import is_umx, validate_manifest
        if is_umx(model):
            validate_manifest(model)
            require(all(a["source_url"] in approved_sources for a in model["assets"]), "unapproved bundle asset source")
        else:
            require("assets" not in model and model["format"] != "torch_state_dict_bundle", "unreviewed bundle format/adapter")
        require(model["filename"] is None or safe_filename(model["filename"]), "unsafe checkpoint filename")
        require(model["sha256"] is None or isinstance(model["sha256"], str) and HASH.fullmatch(model["sha256"]), "malformed SHA256")
        require(model["size_bytes"] is None or type(model["size_bytes"]) is int and model["size_bytes"] > 0, "invalid size")
        require(model["source_url"] is None or https_url(model["source_url"]) and model["source_url"] in approved_sources, "unapproved download source")
        require(model["license_url"] is None or https_url(model["license_url"], allow_fragment=True), "invalid license URL")
        require(model["license_review_id"] is None or isinstance(model["license_review_id"], str) and 0 < len(model["license_review_id"]) <= 128, "invalid license review")
        reviewed = model["verification_status"] == "reviewed_development" and model["license_status"] == "development_reviewed"
        if model["installation_approved"]:
            require(reviewed and all(model[key] for key in ("filename", "sha256", "source_url", "license_url", "license_review_id")), "installation requires reviewed provenance/integrity/license")
        require(not model["redistribution_approved"] or reviewed, "redistribution requires review")
        stems = model["output_stems"]
        require(isinstance(stems, list) and 1 <= len(stems) <= 16 and all(isinstance(x, str) and STEM.fullmatch(x) for x in stems)
                and len(set(stems)) == len(stems), "invalid stem declarations")
        rates = model["sample_rates"]
        require(isinstance(rates, list) and 1 <= len(rates) <= 8 and all(type(x) is int and 8000 <= x <= 192000 for x in rates)
                and len(set(rates)) == len(rates) and type(model["sample_rate"]) is int and model["sample_rate"] in rates, "invalid sample rates")
        from .stem_contract import contract_for, legacy_contract
        output_contract = contract_for(model)
        require(isinstance(model["supported_devices"], list) and len(set(model["supported_devices"])) == len(model["supported_devices"])
                and set(model["supported_devices"]) <= {"cpu", "cuda", "directml"}, "invalid devices")
        require(model["cpu_support"] in ("verified", "untested", "unsupported"), "invalid CPU support")
        require(isinstance(model["backend_compatibility"], dict) and set(model["backend_compatibility"]) == {"cpu", "cuda", "directml"}, "missing backend compatibility")
        for backend in model["backend_compatibility"].values():
            require(isinstance(backend, dict) and backend.get("status") in ("verified", "experimental", "untested", "unsupported")
                    and isinstance(backend.get("evidence"), str) and 0 < len(backend["evidence"]) <= 1024, "invalid backend evidence")
        memory = model["memory_requirements"]
        require(isinstance(memory, dict) and set(memory) == {"estimated_ram_mb", "estimated_vram_mb", "measured_peak_ram_bytes", "measurement_scope"}, "invalid memory metadata")
        for key in ("estimated_ram_mb", "estimated_vram_mb", "measured_peak_ram_bytes"):
            require(memory[key] is None or type(memory[key]) is int and memory[key] > 0, "invalid memory amount")
        require(isinstance(memory["measurement_scope"], str) and 0 < len(memory["measurement_scope"]) <= 512, "missing memory scope")
        for key in ("settings", "parameters", "runtime_profiles"):
            require(isinstance(model[key], dict), "invalid " + key)
        # The one live adapter has an exact reviewed graph/config contract.
        if adapter == ("audio-separator-mdx-cpu", "1"):
            require(output_contract == legacy_contract(), "MDX output contract requires a separately validated adapter version")
            require(model["format"] == "onnx" and stems == ["vocals", "instrumental"] and rates == [44100], "MDX adapter contract mismatch")
            require(model["settings"] == {"hop_length": 1024, "segment_size": 256, "overlap": .25, "batch_size": 1, "enable_denoise": False}, "MDX settings require a separately validated adapter version")
            require(model["parameters"] == {"compensate": 1.022, "mdx_dim_f_set": 3072, "mdx_dim_t_set": 8,
                                            "mdx_n_fft_scale_set": 6144, "primary_stem": "Instrumental"}, "MDX parameter contract mismatch")
            require(model["runtime_profiles"] == {"cpu": "runtime-cpu.json", "cuda": "runtime-cuda.json", "directml": "runtime-directml.json"}, "MDX runtime policy mismatch")
        require(not model["legacy_flat_layout"] or identity == ("uvr-mdx-net-inst-hq-3", "uvr-hq3-20261031"), "only original MDX revision may use legacy flat layout")
        digest = revision_digest(model)
        require(len(json.dumps(model, ensure_ascii=True).encode()) <= 16384, "manifest exceeds size budget")
        if identity in old:
            require(old[identity] == digest, "immutable revision changed")
        if revision_locks is not None:
            require(revision_locks.get("@".join(identity)) == digest, "immutable revision seal missing or changed")
    default = catalog.get("default_selection")
    require(isinstance(default, dict) and (default.get("model_id"), default.get("revision_id")) in identities, "default selection must name an exact revision")
    return deepcopy(catalog)


def validate_catalog(catalog, approved_sources, revision_locks=None, previous=None):
    try:
        return _validate_catalog(catalog, approved_sources, revision_locks, previous)
    except (TypeError, KeyError, OverflowError, RecursionError) as exc:
        raise ValueError("Invalid model catalog: malformed metadata types or structure") from exc


def read_json(path):
    require(path.is_file() and path.stat().st_size <= 1024 * 1024, "missing or oversized catalog metadata")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique,
                      parse_constant=lambda _: require(False, "non-finite JSON"))


def catalog_files():
    policy = read_json(ROOT / "approved-sources.json")
    locks = read_json(ROOT / "revision-lock.json")
    require(isinstance(policy, dict) and isinstance(locks, dict), "source policy and revision locks must be objects")
    require(type(policy.get("schema_version")) is int and policy["schema_version"] == 1, "unsupported source policy version")
    require(type(locks.get("schema_version")) is int and locks["schema_version"] == 1, "unsupported revision lock version")
    urls = policy.get("approved_urls")
    require(isinstance(urls, list) and 0 < len(urls) <= 128 and all(https_url(x) for x in urls) and len(set(urls)) == len(urls), "invalid source approval policy")
    seals = locks.get("revisions")
    require(isinstance(seals, dict) and seals and all(isinstance(key, str) and len(key.split("@")) == 2
            and all(SLUG.fullmatch(part) for part in key.split("@")) and isinstance(value, str) and HASH.fullmatch(value)
            for key, value in seals.items()), "invalid immutable revision seals")
    return read_json(ROOT / "catalog.json"), urls, seals


def load_catalog():
    data, urls, seals = catalog_files()
    with _registry_lock:
        return _registry.accept(data, urls, seals)


class ImmutableCatalogRegistry:
    """Accept trusted bundle updates atomically; revision seals are append-only."""
    def __init__(self):
        self.previous = None
        self.seals = {}

    def accept(self, catalog, approved_sources, seals):
        require(all(seals.get(key) == value for key, value in self.seals.items()), "revision seal removed or replaced")
        result = validate_catalog(catalog, approved_sources, seals, self.previous)
        if self.previous and result != self.previous:
            require(result["catalog_version"] > self.previous["catalog_version"], "changed catalog requires a new version")
        self.previous, self.seals = result, dict(seals)
        return deepcopy(result)


_registry = ImmutableCatalogRegistry()
_registry_lock = Lock()
