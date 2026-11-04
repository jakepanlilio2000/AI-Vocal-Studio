"""Shared lossless internal decode and explicit channel conversion for all clients."""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import tempfile
from threading import Event
import time
import uuid
from .native_progress import media_operation, emit

from .media import INPUT_FLAGS, executable, probe_audio, select_stream, run_tool, source_file
from .model_registry import ENGINE_ROOT, InferenceError, sha256

MAX_DURATION = 1800  # Current whole-song MDX adapter is bounded by an explicit 30-minute guard.
MAX_PCM_BYTES = 1024 * 1024 * 1024
EXPORT_POLICY = json.loads((ENGINE_ROOT / 'audio-export-policy.json').read_text(encoding='utf-8'))


def channel_filter(stream: dict, allow_downmix: bool) -> tuple[str, str]:
    channels, layout = stream["channels"], stream["channel_layout"]
    if channels == 1:
        return "pan=stereo|c0=c0|c1=c0", "Mono duplicated to left and right at unchanged gain."
    if channels == 2:
        return "anull", "Stereo left/right preserved."
    if not allow_downmix:
        raise InferenceError("DOWNMIX_REQUIRED", "Multichannel input requires explicit stereo downmix approval.")
    # Normalize coefficient sums per output; intentionally omit LFE.
    layouts = {
        "5.1": "pan=stereo|FL<FL+0.707*FC+0.707*BL|FR<FR+0.707*FC+0.707*BR",
        "5.1(side)": "pan=stereo|FL<FL+0.707*FC+0.707*SL|FR<FR+0.707*FC+0.707*SR",
        "7.1": "pan=stereo|FL<FL+0.707*FC+0.5*BL+0.5*SL|FR<FR+0.707*FC+0.5*BR+0.5*SR"}
    if layout not in layouts:
        raise InferenceError("CHANNEL_LAYOUT_UNSUPPORTED", f"No reviewed downmix rule for channel layout {layout}.")
    return layouts[layout], f"{layout} downmixed with normalized L/R + center/surround coefficients; LFE omitted."


def decode_pcm(source: Path, destination: Path, stream: dict, sample_rate: int, ffmpeg: str,
               downmix=False, cancelled=None) -> str:
    if sample_rate not in (44100, 48000):
        raise InferenceError("INVALID_CONFIGURATION", "The pipeline currently validates 44.1/48 kHz model targets.")
    duration = stream["duration_seconds"]
    if duration and duration > MAX_DURATION:
        raise InferenceError("AUDIO_TOO_LONG", "This adapter currently accepts at most 30 minutes per job.")
    estimate = int((duration or MAX_DURATION) * sample_rate * 8) + 1024 * 1024
    if estimate > MAX_PCM_BYTES or shutil.disk_usage(destination.parent).free < estimate + 64 * 1024 * 1024:
        raise InferenceError("INSUFFICIENT_STORAGE", "Insufficient temporary storage for decoded PCM audio.")
    pan, policy = channel_filter(stream, downmix)
    run_tool([ffmpeg, "-v", "error", "-nostdin", "-n", "-xerror", *INPUT_FLAGS, "-i", str(source),
              "-map", f"0:{stream['index']}", "-vn", "-sn", "-dn", "-map_metadata", "-1",
              "-af", f"{pan},aresample={sample_rate}:resampler=swr", "-ac", "2", "-ar", str(sample_rate),
              "-t", str(MAX_DURATION + 0.1), "-fs", str(MAX_PCM_BYTES), "-c:a", "pcm_f32le", "-f", "wav", str(destination)],
             cancelled or Event(), 3600)
    return policy


@contextmanager
def prepared_audio(source: Path, staging: Path, sample_rate: int, options: dict | None = None, *, resource_profile=None):
    options = options or {}
    allow_media = options.get("allow_media_containers", False)
    downmix = options.get("downmix_multichannel", False)
    if type(downmix) is not bool:
        raise InferenceError("INVALID_CONFIGURATION", "downmix_multichannel must be a boolean.")
    started = time.monotonic()
    emit({"stage":"validating_input","activity":"Validating source fingerprint"})
    source = source_file(str(source))
    before_stat = source.stat()
    original_hash = sha256(source)
    emit({"stage":"probing_audio"})
    metadata = probe_audio(source, options.get("ffprobe_path"), allow_media=allow_media)
    stream = select_stream(metadata, options.get("stream_index"))
    ffmpeg = executable("ffmpeg")
    admission = None
    if resource_profile is not None:
        from .resource_admission import admit_resources
        admission = admit_resources(staging, stream["duration_seconds"], sample_rate, resource_profile,
                                    options.get("output_format", "wav"))
    with tempfile.TemporaryDirectory(prefix=".decode-", dir=staging) as temporary:
        pcm = Path(temporary) / "input.wav"
        decode_started = time.monotonic()
        with media_operation("decoding_audio",int(duration*1000000) if (duration:=stream.get("duration_seconds")) else None):
            policy = decode_pcm(source, pcm, stream, sample_rate, ffmpeg, downmix)
        decode_seconds = time.monotonic() - decode_started
        decoded = validate_audio(pcm)
        if decoded["duration_seconds"] > MAX_DURATION:
            raise InferenceError("AUDIO_TOO_LONG", "Decoded audio exceeds the 30-minute job limit.")
        duration = stream["duration_seconds"]
        if duration and abs(decoded["duration_seconds"] - duration) > max(0.5, duration * 0.01):
            raise InferenceError("DURATION_MISMATCH", "Decoded audio duration differs substantially from the selected stream.")
        if decoded["channels"] != 2 or decoded["sample_rate"] != sample_rate:
            raise InferenceError("INVALID_AUDIO", "PCM conversion did not produce the required model format.")
        after = source.stat()
        if (before_stat.st_size, before_stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or sha256(source) != original_hash:
            raise InferenceError("INPUT_CHANGED", "Source changed during decoding; results were discarded.")
        info = {**decoded, "path": str(source), "sha256": original_hash, "source_metadata": metadata, "selected_stream": stream,
                "normalized": decoded, "channel_policy": policy, "decode_seconds": decode_seconds,
                "input_preparation_seconds": time.monotonic() - started}
        if admission is not None:
            info["resource_admission"] = admission
        yield pcm, info
        if sha256(source) != original_hash:
            raise InferenceError("INPUT_CHANGED", "Source changed during separation; results were discarded.")


def export_stem(wav: Path, output_format: str, expected: dict) -> dict:
    from .media_tools import require_encoder
    require_encoder(output_format)
    if output_format == "wav":
        return {"filename": wav.name, "format": "wav", **validate_audio(wav, expected)}
    if output_format not in ("flac", "mp3"):
        raise InferenceError("INVALID_CONFIGURATION", "Choose WAV, FLAC or MP3 output.")
    target = wav.with_suffix("." + output_format)
    ffmpeg = executable("ffmpeg")
    encoding = EXPORT_POLICY['formats'][output_format]
    with media_operation("encoding_outputs",int(expected["frames"]*1000000/expected["sample_rate"])):
        run_tool([ffmpeg, "-v", "error", "-nostdin", "-n", *INPUT_FLAGS, "-i", str(wav), "-map", "0:a:0",
                  "-map_metadata", "-1", *encoding, str(target)], Event(), 3600)
    # Validate actual decoded export, including gapless MP3 duration, before publication.
    with tempfile.TemporaryDirectory(prefix=".export-check-", dir=wav.parent) as temporary:
        check = Path(temporary) / "decoded.wav"
        stream = select_stream(probe_audio(target))
        decode_pcm(target, check, stream, expected["sample_rate"], ffmpeg)
        verified = validate_audio(check, expected)
    verified["sha256"] = sha256(target)
    verified["subtype"] = "PCM_24" if output_format == "flac" else "MPEG_LAYER_III_320K"
    wav.unlink()  # Only the generated, verified intermediate inside our unique staging folder.
    return {"filename": target.name, "format": output_format, **verified}


def validate_audio(path: Path, expected: dict | None = None) -> dict:
    import numpy as np
    import soundfile as sf

    try:
        with sf.SoundFile(str(path)) as audio:
            if audio.format not in ("WAV", "WAVEX") or audio.channels not in (1, 2) or audio.frames < 1:
                raise ValueError("Expected nonempty mono/stereo WAV audio.")
            if not 8000 <= audio.samplerate <= 192000:
                raise ValueError("Sample rate must be between 8000 and 192000 Hz.")
            info = {"frames": audio.frames, "channels": audio.channels, "sample_rate": audio.samplerate,
                    "duration_seconds": audio.frames / audio.samplerate, "subtype": audio.subtype}
            frames, peak, energy = 0, 0.0, 0.0
            metric=uuid.uuid4().hex
            emit({"stage":"verifying_integrity","completed_units":0,"total_units":audio.frames,"unit":"frames","metric_key":metric})
            for block in audio.blocks(blocksize=65536, dtype="float32", always_2d=True):
                if not np.isfinite(block).all():
                    raise ValueError("Audio contains non-finite samples.")
                frames += len(block)
                emit({"stage":"verifying_integrity","completed_units":frames,"total_units":audio.frames,"unit":"frames","metric_key":metric})
                peak = max(peak, float(np.abs(block).max()))
                energy += float(np.square(block.astype(np.float64)).sum())
            if frames != audio.frames:
                raise ValueError("Truncated audio data.")
            info.update(peak=peak, rms=(energy / (frames * audio.channels)) ** 0.5)
        if expected and (info["channels"] != expected.get("channels", 2) or info["sample_rate"] != expected["sample_rate"]
                         or abs(info["frames"] - expected["frames"]) > 1):
            raise ValueError("Output channel count, rate or duration differs from the expected result.")
        info["sha256"] = sha256(path)
        return info
    except (OSError, RuntimeError, ValueError) as exc:
        raise InferenceError("INVALID_OUTPUT" if expected else "INVALID_AUDIO", str(exc)) from exc

