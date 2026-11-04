"""Versioned mixer metadata in the existing settings table and exact reference gates. No AI imports/audio bytes."""
from contextlib import closing, nullcontext
import json
import math
from pathlib import Path
import re

from .database import connect, transaction
from .job_store import identity
from .model_registry import InferenceError, local_path, manifest
from .ownership import utc
from .staging_recovery import canonical

PREFIX = 'mixer.project.'


def validate(project):
    if not isinstance(project, dict) or len(canonical(project)) > 32768 or project.get('schema_version') != 2:
        raise InferenceError('PROJECT_FORMAT', 'Supported bounded mixer-project schema 2 is required.')
    identity(project.get('project_id'))
    name = project.get('name')
    tracks, mix = project.get('tracks'), project.get('mix')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or any(ord(c) < 32 for c in name) or not isinstance(tracks, list) or not 1 <= len(tracks) <= 17 or not isinstance(mix, dict):
        raise InferenceError('PROJECT_FORMAT', 'Project name/tracks/mixer are invalid.')
    ids = []
    for t in tracks:
        if not isinstance(t, dict) or not re.fullmatch('[a-z][a-z0-9_]{0,31}', t.get('id', '')) or not re.fullmatch('[0-9a-f]{64}', t.get('sha256', '')) or t.get('sample_rate') != 44100 or type(t.get('frames')) is not int or not 1 <= t['frames'] <= 79380000:
            raise InferenceError('PROJECT_FORMAT', 'Invalid track identity/hash/frame contract.')
        local_path(t.get('path'), 'project track')
        if type(t.get('is_original')) is not bool or type(t.get('allow_media_containers')) is not bool or type(t.get('downmix_multichannel')) is not bool or t.get('stream_index') is not None and (type(t['stream_index']) is not int or t['stream_index'] < 0):
            raise InferenceError('PROJECT_FORMAT', 'Invalid explicit stream/channel policy.')
        ids.append(t['id'])
    parameters = mix.get('tracks')
    if len(set(ids)) != len(ids) or sum(t['is_original'] for t in tracks) > 1 or not isinstance(parameters, list) or [t.get('id') for t in parameters] != ids or mix.get('policy') != 'mix-f64-hardclip-v1' or mix.get('audition') not in ['mix', *ids]:
        raise InferenceError('PROJECT_FORMAT', 'Project track order or mixing policy differs.')
    for gain in [mix.get('master_gain'), *(t.get('gain') for t in parameters)]:
        if type(gain) not in (int, float) or not math.isfinite(gain) or not 0 <= gain <= 4:raise InferenceError('PROJECT_FORMAT', 'Finite gains 0–4 are required.')
    if type(mix.get('master_muted')) is not bool or any(type(t.get(k)) is not bool for t in parameters for k in ('muted', 'solo', 'enabled')):
        raise InferenceError('PROJECT_FORMAT', 'Mixer mute/solo/enable values must be boolean.')
    if type(mix.get('source_only')) is not bool or mix['source_only'] != (project.get('job_id') is None):
        raise InferenceError('PROJECT_FORMAT', 'Original audio can enter the mix only for an explicit source-only project, never as a substitute for missing stems.')
    if any(type(project.get(k)) not in (int, float) or not math.isfinite(project[k]) or project[k] < 0 for k in ('position_seconds', 'zoom', 'pan')) or not 1 <= project['zoom'] <= 128 or project.get('output_format') not in ('wav', 'flac', 'mp3'):
        raise InferenceError('PROJECT_FORMAT', 'Project timeline/export settings are invalid.')
    return project


def save(store, project):
    project = validate(project)
    key = PREFIX + project['project_id']
    with closing(connect(store.path)) as c:
        old = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        old = json.loads(old[0]) if old else None
        count = c.execute("SELECT count(*) FROM settings WHERE key LIKE 'mixer.project.%'").fetchone()[0]
    if not old and count >= 200:raise InferenceError('PROJECT_LIMIT', 'At most 200 retained mixer projects; explicitly delete an unused project first.')
    if old and project.get('updated_utc') != old.get('updated_utc'):
        raise InferenceError('PROJECT_CONFLICT', 'Project was saved in another window. Reload before saving; no settings were overwritten.')
    if old and any(old.get(k) != project.get(k) for k in ('job_id', 'result_id', 'model_id', 'revision_id', 'manifest_sha256')):
        raise InferenceError('PROJECT_IDENTITY', 'A saved project cannot silently change its result/model identity. Create a new project.')
    if old:
        fields = ('id', 'is_original', 'sha256', 'frames', 'sample_rate', 'stream_index', 'allow_media_containers', 'downmix_multichannel')
        before = sorted(tuple(t.get(k) for k in fields) for t in old['tracks'])
        after = sorted(tuple(t.get(k) for k in fields) for t in project['tracks'])
        if before != after:raise InferenceError('PROJECT_IDENTITY', 'Saved audio identities cannot change silently; relink the same bytes or create a new project.')
    job_id = project.get('job_id')
    model = None
    if job_id:
        job = store.get_job(job_id)
        if job['state'] != 'completed' or job['retired_utc']:raise InferenceError('PROJECT_RESULT', 'Open a retained completed result before saving a model-bound project.')
        with closing(connect(store.path)) as c:row = c.execute('SELECT * FROM results WHERE job_id=?', (job_id,)).fetchone()
        if row is None:raise InferenceError('PROJECT_RESULT', 'Completed result metadata is missing.')
        result = json.loads(row['result_json']);model = manifest(job['model_id'], job['revision_id'])
        if any(project.get(k) != v for k, v in {'result_id': row['result_id'], 'model_id': job['model_id'], 'revision_id': job['revision_id'], 'manifest_sha256': job['manifest_sha256'], 'backend': row['actual_backend']}.items()):
            raise InferenceError('PROJECT_IDENTITY', 'Project differs from the exact committed result identity.')
        stems = {t['id']: t for t in project['tracks'] if not t['is_original']}
        if set(stems) != set(result['stems']):raise InferenceError('PROJECT_STEMS', 'Use exactly the model-declared stem set; no synthetic tracks.')
        for stem_id, t in stems.items():
            expected = result['stems'][stem_id]
            if any(t[k] != expected[k] for k in ('sha256', 'frames', 'sample_rate')):raise InferenceError('PROJECT_STEMS', 'Stem fingerprint/alignment differs from the committed result.')
        for t in project['tracks']:
            if t['is_original'] and (t['id'] != 'original' or t['sha256'] != job['source_sha256'] or t['frames'] != result['input']['normalized']['frames'] or any(t.get(k) != job['spec']['options'].get(k) for k in ('stream_index', 'allow_media_containers', 'downmix_multichannel'))):
                raise InferenceError('PROJECT_SOURCE', 'Original reference differs from the admitted source/stream contract.')
        if not old and not store.validate_output(job_id)['valid']:raise InferenceError('PROJECT_RESULT', 'Verify/restore signed result files before creating the project.')
    elif any(project.get(k) is not None for k in ('result_id', 'model_id', 'revision_id', 'manifest_sha256', 'backend')) or len(project['tracks']) != 1 or not project['tracks'][0]['is_original']:
        raise InferenceError('PROJECT_IDENTITY', 'Source-only projects have one original and no claimed model identity.')
    with (store.reference_gate(model) if model else nullcontext()), store.registry.admission(), transaction(store.path) as c:
        # Recheck limits under the same writer transaction, rather than trusting the earlier UI snapshot.
        current = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        if bool(current) != bool(old) or current and json.loads(current[0]) != old:raise InferenceError('PROJECT_CONFLICT', 'Project changed in another window; reload before saving.')
        if not old and c.execute("SELECT count(*) FROM settings WHERE key LIKE 'mixer.project.%'").fetchone()[0] >= 200:raise InferenceError('PROJECT_LIMIT', 'Project limit reached.')
        if not old and c.execute("SELECT 1 FROM model_references WHERE owner_type='project' AND owner_id=?", (project['project_id'],)).fetchone():
            raise InferenceError('PROJECT_RETIRED', 'This project UUID was explicitly released. Create a new project instead of resurrecting released references.')
        if job_id:
            retained = store._job(c, job_id)
            if retained['retired_utc']:raise InferenceError('PROJECT_RESULT', 'History was released before project reference admission; reload it.')
        project = {**project, 'created_utc': old['created_utc'] if old else utc(), 'updated_utc': utc()}
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, canonical(project).decode()))
        if model and not old:
            store._reference(c, 'project', project['project_id'], job['spec']['model'], result_id=row['result_id'])
    return {'project': project, 'reference_protected': bool(model)}


def delete(store, project_id, confirmed):
    identity(project_id)
    if confirmed is not True:raise InferenceError('CONFIRMATION_REQUIRED', 'Explicitly confirm deleting project metadata and releasing its references; audio remains.')
    key = PREFIX + project_id
    with closing(connect(store.path)) as c:row = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    if row is None:raise InferenceError('PROJECT_MISSING', 'Project is unavailable.')
    project = json.loads(row[0]);model = manifest(project['model_id'], project['revision_id']) if project.get('model_id') else None
    with (store.reference_gate(model) if model else nullcontext()), transaction(store.path) as c:
        c.execute("UPDATE model_references SET protected=0,released_utc=?,release_reason=? WHERE owner_type='project' AND owner_id=?", (utc(), 'Explicit mixer-project deletion; audio preserved', project_id))
        c.execute('DELETE FROM settings WHERE key=?', (key,))
    return {'deleted': True, 'audio_preserved': True}
