"""One immutable, explicitly selected media pair per desktop worker; no AI imports."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
from copy import deepcopy
from threading import RLock

from .model_registry import InferenceError, local_path

_lock = RLock()
_profile = None
_loaded = False
_verified = {}
_legacy = None


def _error(message):
    return InferenceError('MEDIA_CONFIGURATION', message + ' Open Settings, Detect Again or select and validate both media tools.')


def configuration():
    global _profile, _loaded
    with _lock:
        if not _loaded:
            raw = os.environ.get('AVS_MEDIA_TOOLS_JSON')
            if raw is not None:
                try:
                    value = json.loads(raw)
                    if len(raw) > 65536 or value.get('schema_version') != 1 or value.get('policy_id') != 'media-tools-v1' or not isinstance(value.get('configuration_id'), str):
                        raise ValueError()
                    for name in ('ffmpeg', 'ffprobe'):
                        item = value[name]
                        path = local_path(item['path'], name).resolve(strict=True)
                        if not path.is_file() or item['architecture'] != 'x64' or len(item['sha256']) != 64 or item['size_bytes'] <= 0:
                            raise ValueError()
                        item['path'] = str(path)
                    _profile = value
                except (ValueError, TypeError, KeyError, OSError) as exc:
                    raise _error('No valid shared FFmpeg/FFprobe configuration is available.') from exc
            _loaded = True
        return _profile


def _verify(item):
    path = Path(item['path'])
    try:
        stat = path.stat()
        signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        if _verified.get(str(path)) == signature:
            return
        if stat.st_size != item['size_bytes']:
            raise ValueError()
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            header = stream.read(64)
            if header[:2] != b'MZ':
                raise ValueError()
            offset = struct.unpack_from('<I', header, 60)[0]
            if offset > stat.st_size - 6:
                raise ValueError()
            stream.seek(offset)
            if stream.read(6) != b'PE\0\0d\x86':
                raise ValueError()
            stream.seek(0)
            while block := stream.read(1024 * 1024):
                digest.update(block)
        after = path.stat()
        if digest.hexdigest() != item['sha256'] or (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) != signature:
            raise ValueError()
        _verified[str(path)] = signature
    except (ValueError, OSError, struct.error) as exc:
        raise _error('A selected media executable changed or failed its x64/SHA256 identity check.') from exc


def executable(name, configured=None):
    global _legacy
    if name not in ('ffmpeg', 'ffprobe'):
        raise _error('Unknown media executable role.')
    with _lock:
        profile = configuration()
        if profile is not None:
            item = profile[name]
            if configured is not None and local_path(configured, name).resolve() != Path(item['path']):
                raise _error('The requested media path differs from the selected shared pair.')
            _verify(item)
            if os.name == 'nt' and len(item['path']) >= 260:
                raise _error('Select media executables with paths shorter than 260 characters.')
            return item['path']
        # Compatibility for older standalone protocol/CLI clients. The desktop always
        # supplies a profile (or an unavailable sentinel), so cannot enter this branch.
        if _legacy is None:
            found = str(local_path(configured, name)) if configured is not None else shutil.which('ffmpeg')
            if not found:
                raise _error(f'{name} was not found in supported locations.')
            directory = Path(found).resolve().parent
            suffix = '.exe' if os.name == 'nt' else ''
            pair = {role: str(directory / (role + suffix)) for role in ('ffmpeg', 'ffprobe')}
            if not all(Path(path).is_file() for path in pair.values()):
                raise _error('A matching FFmpeg/FFprobe pair was not found beside the standalone selection.')
            _legacy = pair
        if configured is not None and local_path(configured, name).resolve() != Path(_legacy[name]):
            raise _error('Standalone media configuration changed; restart with the required shared pair.')
        return _legacy[name]


def snapshot():
    profile = configuration()
    if profile is None:
        return None
    for name in ('ffmpeg', 'ffprobe'):
        executable(name)
    return deepcopy({key: profile[key] for key in ('schema_version', 'policy_id', 'configuration_id', 'ffmpeg', 'ffprobe')})


def require_encoder(output_format):
    profile = configuration()
    if profile is not None and not any(c.get('output_format') == output_format and c.get('encoder_tested') for c in profile.get('codecs', [])):
        raise InferenceError('MEDIA_ENCODER_UNAVAILABLE', f'The selected FFmpeg build has no validated {output_format.upper()} encoder. Validate Environment or choose a supported export.')
