"""Versioned output declarations and publication checks; standard library only.

No model is admitted here. Declarations come from the sealed catalog, never from
an inference result. Future providers must also decode/check finite audio before
returning, as the MDX provider does with audio_pipeline.validate_audio.
"""
from copy import deepcopy
import math
from pathlib import Path
import re

ID = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
LEGACY = ("uvr-mdx-net-inst-hq-3", "uvr-hq3-20261031")


def _check(condition, message):
    if not condition:
        raise ValueError("Invalid output contract: " + message)


def legacy_contract():
    """Fixed semantics of the original immutable revision, without resealing it."""
    return {"schema_version": 1, "output_count": 2, "sample_rate": 44100,
            "alignment": {"reference": "normalized_input", "start_frame": 0, "max_frame_delta": 1},
            "stems": [{"id": name, "display_name": name.title(), "channels": 2, "export_basename": name}
                      for name in ("vocals", "instrumental")]}


def validate_contract(contract):
    from .catalog import safe_filename
    _check(isinstance(contract, dict) and set(contract) == {"schema_version", "output_count", "sample_rate", "alignment", "stems"}, "fields")
    _check(type(contract["schema_version"]) is int and contract["schema_version"] == 1, "schema version")
    _check(type(contract["sample_rate"]) is int and 8000 <= contract["sample_rate"] <= 192000, "sample rate")
    alignment = contract["alignment"]
    _check(isinstance(alignment, dict) and set(alignment) == {"reference", "start_frame", "max_frame_delta"}, "alignment fields")
    _check(alignment["reference"] == "normalized_input" and type(alignment["start_frame"]) is int
           and alignment["start_frame"] == 0 and type(alignment["max_frame_delta"]) is int
           and 0 <= alignment["max_frame_delta"] <= 1, "alignment policy")
    stems = contract["stems"]
    _check(isinstance(stems, list) and 1 <= len(stems) <= 16 and type(contract["output_count"]) is int
           and contract["output_count"] == len(stems), "output count")
    ids, names = set(), set()
    for stem in stems:
        _check(isinstance(stem, dict) and set(stem) == {"id", "display_name", "channels", "export_basename"}, "stem fields")
        identifier, label, basename = stem["id"], stem["display_name"], stem["export_basename"]
        _check(isinstance(identifier, str) and ID.fullmatch(identifier) and identifier not in ids, "duplicate or invalid stem ID")
        # Use the same UTF-16 length budget as .NET, including supplementary
        # Unicode characters; encoding also rejects unpaired surrogates.
        _check(isinstance(label, str) and bool(label.strip()) and len(label.encode("utf-16-le")) <= 160
               and not any(ord(x) < 32 or 127 <= ord(x) <= 159 for x in label), "display name")
        _check(type(stem["channels"]) is int and stem["channels"] in (1, 2), "channel requirement")
        _check(isinstance(basename, str) and ID.fullmatch(basename) and safe_filename(basename)
               and basename.casefold() not in names, "unsafe or colliding export name")
        ids.add(identifier)
        names.add(basename.casefold())
    return deepcopy(contract)


def contract_for(model):
    if "output_contract" in model:
        contract = validate_contract(model["output_contract"])
    else:
        _check((model.get("model_id"), model.get("revision_id")) == LEGACY, "new revisions must declare outputs")
        contract = legacy_contract()
    _check([x["id"] for x in contract["stems"]] == model["output_stems"]
           and contract["sample_rate"] == model["sample_rate"], "manifest stem/rate mismatch")
    return contract


def validate_result(contract, result, directory):
    """Check exact metadata, names, paths and actual hashes before/after publication.

    Called outside the controller lock. This checks alignment of decoded frame
    metadata; detecting algorithmic latency/content alignment requires adapter DSP
    tests and cannot be inferred from equal file durations.
    """
    from .model_registry import InferenceError, sha256
    try:
        contract = validate_contract(contract)
        stems = result["stems"]
        _check(isinstance(stems, dict) and set(stems) == {x["id"] for x in contract["stems"]}, "result stem set")
        reference = result["input"]["normalized"]
        rate, frames = contract["sample_rate"], reference["frames"]
        _check(type(frames) is int and frames > 0 and type(reference["sample_rate"]) is int
               and reference["sample_rate"] == rate, "normalized input")
        output_format = result["output_format"]
        _check(output_format in ("wav", "flac", "mp3"), "export format")
        root = Path(directory).resolve()
        identities, lengths = set(), []
        for declaration in contract["stems"]:
            stem = stems[declaration["id"]]
            filename = declaration["export_basename"] + "." + output_format
            _check(stem["filename"] == filename, "export filename")
            path = Path(directory) / filename
            _check(path.is_file() and not path.is_symlink() and not getattr(path.lstat(), "st_file_attributes", 0) & 0x400
                   and path.resolve().parent == root, "output path")
            if "path" in stem:
                _check(Path(stem["path"]) == path, "reported path")
            stat = path.stat()
            identity = (stat.st_dev, stat.st_ino)
            _check(stat.st_nlink == 1 and identity not in identities, "aliased output")
            identities.add(identity)
            _check(type(stem["frames"]) is int and stem["frames"] > 0
                   and abs(stem["frames"] - frames) <= contract["alignment"]["max_frame_delta"], "frame alignment")
            _check(type(stem["channels"]) is int and stem["channels"] == declaration["channels"]
                   and type(stem["sample_rate"]) is int and stem["sample_rate"] == rate, "output channels/rate")
            duration = stem["duration_seconds"]
            _check(type(duration) in (int, float) and math.isfinite(duration)
                   and abs(duration - stem["frames"] / rate) <= 1e-9, "duration metadata")
            _check(isinstance(stem["sha256"], str) and HASH.fullmatch(stem["sha256"])
                   and sha256(path) == stem["sha256"], "output SHA256")
            lengths.append(stem["frames"])
        _check(max(lengths) - min(lengths) <= contract["alignment"]["max_frame_delta"], "inter-stem alignment")
    except (ValueError, KeyError, TypeError, OSError, OverflowError) as exc:
        raise InferenceError("INVALID_OUTPUT", "Declared output verification failed: " + str(exc)[:1000]) from exc


def unique_object(pairs):
    """Reject duplicate JSON keys before dictionaries can silently discard stems."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key in native response.")
        result[key] = value
    return result
