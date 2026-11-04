"""Bounded immutable model identities and editable named settings in the existing metadata/reference store."""
from contextlib import closing
from copy import deepcopy
import json
import hashlib
from pathlib import Path

from .catalog import revision_digest
from .database import connect, transaction
from .job_store import identity
from .model_registry import InferenceError, manifest
from .ownership import utc
from .staging_recovery import canonical

PREFIX = 'studio.preset.'


def defaults():
    return json.loads((Path(__file__).resolve().parents[1] / 'studio-preset-defaults.json').read_text(encoding='utf-8'))


def validate(value):
    required = {'schema_version', 'preset_id', 'name', 'category', 'model_id', 'revision_id', 'manifest_sha256',
                'checkpoint_sha256', 'adapter_id', 'adapter_version', 'backend', 'thread_count', 'model_settings',
                'output_format', 'export_policy_sha256', 'allow_cpu_fallback', 'quality_status', 'evidence', 'created_utc', 'updated_utc'}
    if not isinstance(value, dict) or set(value) != required or len(canonical(value)) > 16384 or value.get('schema_version') != 1:
        raise InferenceError('PRESET_FORMAT', 'Exact bounded preset schema 1 is required; future/unknown fields are preserved by refusal.')
    identity(value['preset_id'])
    if not isinstance(value['name'], str) or not 1 <= len(value['name'].strip()) <= 120 or any(ord(c) < 32 for c in value['name']):
        raise InferenceError('PRESET_NAME', 'Use a nonempty preset name up to 120 characters.')
    if value['category'] not in ('Fast', 'Balanced', 'Custom') or value['quality_status'] != 'provisional':
        raise InferenceError('PRESET_QUALITY', 'High Quality and Max Vocal Removal remain unavailable without comparative quality evidence.')
    model = manifest(value['model_id'], value['revision_id'])
    expected = {'export_policy_sha256': hashlib.sha256((Path(__file__).resolve().parents[1] / 'audio-export-policy.json').read_bytes()).hexdigest(), 'manifest_sha256': revision_digest(model), 'checkpoint_sha256': model['sha256'],
                'adapter_id': model['adapter_id'], 'adapter_version': model['adapter_version'], 'model_settings': model['settings']}
    if not model.get('installation_approved') or any(value[k] != v for k, v in expected.items()):
        raise InferenceError('PRESET_IDENTITY', 'Preset must match the exact approved checkpoint, adapter and fixed reconstruction settings; no substitution.')
    if value['backend'] not in ('cpu', 'directml') or value['backend'] not in model['supported_devices'] or value['backend'] == 'directml' and model['family'] != 'mdx_net':
        raise InferenceError('PRESET_BACKEND', 'Only the reviewed model/backend combinations are eligible; compute qualification is still required.')
    if type(value['thread_count']) is not int or value['thread_count'] not in (1, 2, 4) or type(value['allow_cpu_fallback']) is not bool or value['output_format'] not in ('wav', 'flac', 'mp3'):
        raise InferenceError('PRESET_OPTIONS', 'Use 1/2/4 threads, explicit fallback and a supported export format.')
    if not isinstance(value['evidence'], list) or len(value['evidence']) > 8 or any(not isinstance(x, str) or len(x) > 300 for x in value['evidence']):
        raise InferenceError('PRESET_EVIDENCE', 'Evidence must be bounded references, not invented scores.')
    if any(not isinstance(value[k], str) or len(value[k]) > 64 for k in ('created_utc', 'updated_utc')):
        raise InferenceError('PRESET_FORMAT', 'Invalid concurrency timestamps.')
    return {**model, "manifest_sha256": revision_digest(model)}


def resolve(store, preset_id):
    identity(preset_id)
    with closing(connect(store.path)) as c:
        row = c.execute('SELECT value FROM settings WHERE key=?', (PREFIX + preset_id,)).fetchone()
    if row is None:raise InferenceError('PRESET_MISSING', 'Preset was removed. Refresh; no default was substituted.')
    value = json.loads(row[0]);validate(value)
    return {'preset': value}


def save(store, value):
    value = deepcopy(value);model = validate(value);key = PREFIX + value['preset_id']
    with store.reference_gate(model), store.registry.admission(), transaction(store.path) as c:
        row = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone();old = json.loads(row[0]) if row else None
        if old and value['updated_utc'] != old.get('updated_utc'):
            raise InferenceError('PRESET_CONFLICT', 'Preset changed in another window; reload before saving.')
        if old and any(value[k] != old[k] for k in ('model_id', 'revision_id', 'manifest_sha256', 'checkpoint_sha256', 'adapter_id', 'adapter_version', 'model_settings', 'export_policy_sha256')):
            raise InferenceError('PRESET_IDENTITY', 'Duplicate as a new UUID before changing the model identity.')
        if not old:
            if c.execute("SELECT count(*) FROM settings WHERE key LIKE 'studio.preset.%'").fetchone()[0] >= 200:
                raise InferenceError('PRESET_LIMIT', 'Explicitly delete an unused preset before exceeding 200.')
            if c.execute("SELECT 1 FROM model_references WHERE owner_type='preset' AND owner_id=?", (value['preset_id'],)).fetchone():
                raise InferenceError('PRESET_RETIRED', 'A released preset UUID cannot be resurrected. Save a new copy.')
            store._reference(c, 'preset', value['preset_id'], model)
        value['created_utc'] = old['created_utc'] if old else utc();value['updated_utc'] = utc()
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, canonical(value).decode()))
    return {'preset': value}


def delete(store, preset_id, confirmed):
    if confirmed is not True:raise InferenceError('CONFIRM_REQUIRED', 'Confirm preset metadata deletion; job specifications and audio remain.')
    value = resolve(store, preset_id)['preset'];model = manifest(value['model_id'], value['revision_id'])
    with store.reference_gate(model), transaction(store.path) as c:
        c.execute("UPDATE model_references SET protected=0,released_utc=?,release_reason=? WHERE owner_type='preset' AND owner_id=? AND protected=1", (utc(), 'Explicit preset deletion', preset_id))
        c.execute('DELETE FROM settings WHERE key=?', (PREFIX + preset_id,))
    return {'deleted': True, 'audio_preserved': True}
