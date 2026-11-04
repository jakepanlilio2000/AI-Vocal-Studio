"""Queue metadata over JobStore; no second database, inference engine or downloader."""
from contextlib import closing, ExitStack
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import shutil
import tempfile
from threading import Event
import uuid

from .database import connect, transaction
from .job_store import JobStore, identity, specification, same_source, fingerprint
from .media import INPUT_FLAGS, executable, probe_audio, run_tool, select_stream, source_file
from .media_tools import snapshot
from .model_registry import InferenceError, local_path, manifest
from .ownership import process_identity, process_status, utc
from .staging_recovery import canonical
from .stem_contract import contract_for


class BatchQueue:
    def __init__(self, store=None):
        self.store = store or JobStore()

    @staticmethod
    def configuration(value):
        if not isinstance(value, dict) or len(canonical(value)) > 60000:
            raise InferenceError('BATCH_CONFIGURATION', 'Batch configuration exceeds its bounded contract.')
        value = deepcopy(value)
        if value.get('schema_version') != 1 or value.get('naming_policy') not in ('source-model-job', 'job'):
            raise InferenceError('BATCH_CONFIGURATION', 'Select a supported batch configuration and naming policy.')
        local_path(value.get('python_path'), 'python_path')
        local_path(value.get('model_directory'), 'model_directory')
        cpu = value.get('runtime_profile', {})
        from .runtime_capability import matrix
        admitted = next((p for p in matrix()['profiles'] if p['id'] == cpu.get('profile_id') and p['backend'] == 'cpu' and p['status'] == 'verified'), None)
        if not admitted or cpu.get('python_version') != admitted['python_version'] or not cpu.get('runtime_ready') or not cpu.get('native_imports_checked'):
            raise InferenceError('RUNTIME_PROFILE', 'A complete already-validated CPU profile is required for queued work.')
        if local_path(value['python_path'], 'python_path').resolve() != local_path(cpu.get('interpreter'), 'runtime interpreter').resolve():
            raise InferenceError('RUNTIME_PROFILE', 'The frozen Python path must match the interpreter that was validated.')
        media = value.get('media_tools', {})
        if media.get('schema_version') != 1 or not media.get('configuration_id') or media.get('policy_id') != 'media-tools-v1':
            raise InferenceError('MEDIA_CONFIGURATION', 'Validate the shared media pair in Settings before importing batch jobs.')
        return value, hashlib.sha256(canonical(value)).hexdigest()

    @staticmethod
    def _naming(params, configuration, job_id):
        base = local_path(params['output_directory'], 'output_directory')
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', Path(params['input_path']).stem).strip(' .')[:48] or 'audio'
        model = manifest(params.get('model_id'), params.get('revision_id'))
        name = job_id if configuration['naming_policy'] == 'job' else f"{stem}-{model['model_id'][:40]}-{job_id}"
        return str(base / name)

    def enqueue(self, params, configuration, batch_id=None):
        configuration, key = self.configuration(configuration)
        params = {**params, 'ffprobe_path': params.get('ffprobe_path') or configuration['media_tools']['ffprobe']['path']}
        if snapshot() is None or snapshot()['configuration_id'] != configuration['media_tools']['configuration_id']:
            raise InferenceError('MEDIA_CONFIGURATION', 'Import worker does not use the frozen validated media pair.')
        source = source_file(params.get('input_path'))
        metadata = probe_audio(source, params.get('ffprobe_path'), allow_media=params.get('allow_media_containers', False))
        stream = select_stream(metadata, params.get('stream_index'))
        if stream['channels'] > 2 and not params.get('downmix_multichannel', False):
            raise InferenceError('DOWNMIX_REQUIRED', 'Explicitly approve stereo downmix before importing this multichannel file.')
        # Bounded content check, not a claim to have decoded the entire recording.
        pcm = run_tool([executable('ffmpeg'), '-v', 'error', '-nostdin', '-xerror', *INPUT_FLAGS,
                        '-i', str(source), '-map', f"0:{stream['index']}", '-vn', '-sn', '-dn',
                        '-t', '1', '-ac', '2', '-ar', '44100', '-f', 'f32le', 'pipe:1'], Event(), 20)
        if not pcm or len(pcm) % 8 or any(not math.isfinite(v[0]) for v in struct.iter_unpack('<f', pcm)):
            raise InferenceError('INVALID_AUDIO', 'A bounded content decode did not produce finite stereo audio.')
        job_id = uuid.uuid4().hex
        params = {**params, 'job_id': job_id, 'model_directory': configuration['model_directory'],
                  'output_directory': self._naming(params, configuration, job_id)}
        model = manifest(params.get('model_id'), params.get('revision_id'))
        batch = {'schema_version': 1, 'batch_id': identity(batch_id or uuid.uuid4().hex), 'configuration_id': key,
                 'runtime_profile': configuration['runtime_profile'], 'python_path': configuration['python_path'],
                 'optional_runtime_profiles': configuration.get('optional_runtime_profiles', {}),
                 'output_contract': contract_for(model), 'naming_policy': configuration['naming_policy'],
                 'created_utc': utc(), 'content_validation': {'probe': stream, 'decoded_prefix_seconds': 1}}
        def enroll(c, job, spec, digest, now):
            if c.execute("SELECT count(*) FROM batch_items b JOIN jobs j USING(job_id) WHERE b.removed_utc IS NULL AND j.retired_utc IS NULL AND j.state IN ('pending','preparing','processing')").fetchone()[0] >= 500:
                raise InferenceError('IMPORT_LIMIT', 'At most 500 outstanding batch jobs are admitted; terminal history remains paged and retained.')
            duplicate = c.execute("""SELECT j.job_id FROM batch_items b JOIN jobs j USING(job_id)
                WHERE b.removed_utc IS NULL AND j.retired_utc IS NULL AND j.state IN ('pending','preparing','processing')
                AND json_extract(j.spec_json,'$.source.file_identity')=? AND j.source_sha256=?
                AND j.model_id=? AND j.revision_id=? AND j.export_format=? AND j.requested_backend=?
                AND b.configuration_id=? AND json_extract(j.spec_json,'$.options')=json_extract(?,'$.options') LIMIT 1""",
                (spec['source']['file_identity'], spec['source']['sha256'], model['model_id'], model['revision_id'], spec['options']['output_format'], spec['requested_backend'], key, canonical(spec).decode())).fetchone()
            if duplicate:raise InferenceError('DUPLICATE_IMPORT', 'The same source/configuration is already queued as ' + duplicate[0] + '.')
            self._configuration(c, key, configuration)
            position = c.execute('SELECT coalesce(max(position),0)+1024 FROM batch_items').fetchone()[0]
            c.execute('INSERT INTO batch_items(job_id,batch_id,position,configuration_id,added_utc) VALUES(?,?,?,?,?)', (job, batch['batch_id'], position, key, now))
            c.execute('INSERT INTO batch_spec_versions VALUES(?,1,?,?,?,?)', (job, canonical(spec).decode(), digest, key, now))
        # Queue admission adds metadata/references only; it does not read or mutate
        # model files. The logical reference gate still serializes model removal.
        result = self.store.prepare(params, native_lease_held=True, batch_spec=batch, on_admitted=enroll)
        return {'job_id': result['job_id'], 'state': 'pending', 'batch_id': batch['batch_id']}

    @staticmethod
    def _configuration(c, key, configuration):
        c.execute('INSERT OR IGNORE INTO batch_configurations VALUES(?,?)', (key, canonical(configuration).decode()))
        if c.execute('SELECT value_json FROM batch_configurations WHERE configuration_id=?', (key,)).fetchone()[0] != canonical(configuration).decode():
            raise InferenceError('BATCH_CONFIGURATION', 'Stored frozen configuration failed its identity check.')

    def page(self, search='', state='', offset=0, limit=25):
        states = ('', 'pending', 'preparing', 'processing', 'completed', 'failed', 'canceled', 'interrupted', 'blocked')
        if not isinstance(search, str) or len(search) > 200 or state not in states or type(offset) is not int or not 0 <= offset <= 1000000 or type(limit) is not int or not 1 <= limit <= 50:
            raise InferenceError('BATCH_QUERY', 'Invalid bounded queue filter/page.')
        with closing(connect(self.store.path)) as c:
            rows = [dict(row) for row in c.execute("""SELECT * FROM batch_queue_view
                WHERE (?='' OR instr(lower(display_name||' '||model_id||' '||revision_id),lower(?))>0)
                AND (?='' OR state=?) ORDER BY position,job_id LIMIT ? OFFSET ?""", (search,search,state,state,limit+1,offset))]
            counts = {row[0]:row[1] for row in c.execute('SELECT state,count(*) FROM batch_queue_view GROUP BY state')}
            control = dict(c.execute('SELECT * FROM batch_control WHERE singleton=1').fetchone())
        for row in rows:
            row['state'] = 'preparing' if row['state'] == 'pending' and row['claimed_utc'] else row['state']
        return {'schema_version': 1, 'items': rows[:limit], 'has_more': len(rows)>limit, 'offset': offset,
                'counts': counts, 'total': sum(counts.values()), 'control': control}

    def control(self, intent, owner_pid=None):
        if intent not in ('running', 'paused', 'stopped'):raise InferenceError('BATCH_CONTROL', 'Unknown scheduling intent.')
        owner = process_identity(owner_pid) if intent == 'running' else None
        with transaction(self.store.path) as c:
            old = c.execute('SELECT owner_json FROM batch_control WHERE singleton=1').fetchone()[0]
            if owner is not None and old and json.loads(old) != owner and process_status(json.loads(old)) not in ('dead', 'reused'):
                raise InferenceError('SCHEDULER_IN_USE', 'Another live or uncertain scheduler owns this queue.')
            c.execute('UPDATE batch_control SET intent=?,owner_json=coalesce(?,owner_json),updated_utc=? WHERE singleton=1', (intent, canonical(owner).decode() if owner else None, utc()))
        return {'intent': intent}

    def claim(self, owner_pid):
        owner = process_identity(owner_pid)
        with transaction(self.store.path) as c:
            control = c.execute('SELECT * FROM batch_control WHERE singleton=1').fetchone()
            if control['intent'] != 'running' or not control['owner_json'] or json.loads(control['owner_json']) != owner:
                return {'job_id': None, 'reason': 'Scheduling is stopped, paused or owned by another process.'}
            if c.execute('SELECT 1 FROM batch_items WHERE claim_token IS NOT NULL').fetchone() or c.execute("SELECT 1 FROM job_attempts WHERE state IN ('pending','preparing','processing')").fetchone():
                return {'job_id': None, 'reason': 'Existing claimed or active work must finish or reconcile first.', 'busy': True}
            row = c.execute("""SELECT b.job_id FROM batch_items b JOIN jobs j USING(job_id) WHERE b.removed_utc IS NULL
                AND j.retired_utc IS NULL AND j.state='pending' AND b.blocked_code IS NULL ORDER BY b.position,b.job_id LIMIT 1""").fetchone()
            if row is None:return {'job_id': None, 'reason': 'No eligible pending jobs; blocked work requires explicit recheck.'}
            token = uuid.uuid4().hex
            c.execute('UPDATE batch_items SET claim_token=?,claim_owner_json=?,claimed_utc=? WHERE job_id=? AND claim_token IS NULL', (token, canonical(owner).decode(), utc(), row[0]))
        return {**self.item(row[0]), 'claim_token': token}

    def detach(self, owner_pid):
        owner = process_identity(owner_pid)
        with transaction(self.store.path) as c:
            row = c.execute('SELECT owner_json FROM batch_control WHERE singleton=1').fetchone()
            if row[0] and json.loads(row[0]) == owner and not c.execute('SELECT 1 FROM batch_items WHERE claim_token IS NOT NULL').fetchone():
                c.execute("UPDATE batch_control SET intent=CASE WHEN intent='running' THEN 'stopped' ELSE intent END,owner_json=NULL,updated_utc=? WHERE singleton=1", (utc(),))
        return {'detached': True}

    def item(self, job_id):
        with closing(connect(self.store.path)) as c:
            job = self.store._job(c, job_id)
            row = c.execute('SELECT b.*,f.value_json FROM batch_items b JOIN batch_configurations f USING(configuration_id) WHERE b.job_id=?', (job_id,)).fetchone()
            if row is None:raise InferenceError('BATCH_UNKNOWN', 'This job is not in the persistent queue.')
            configuration = json.loads(row['value_json'])
            _, key = self.configuration(configuration)
            if key != row['configuration_id'] or key != job['spec']['batch']['configuration_id']:
                raise InferenceError('BATCH_CONFIGURATION', 'Queued configuration differs from the immutable job.')
            return {'job_id': job_id, 'spec': job['spec'], 'configuration': configuration, 'state': job['state'], 'cancel_requested': bool(row['cancel_requested'])}

    def release(self, job_id, claim_token, code=None, message=None):
        with transaction(self.store.path) as c:
            job = self.store._job(c, job_id)
            if job['state'] in ('preparing', 'processing'):raise InferenceError('JOB_ACTIVE', 'Reconcile or stop the actual attempt before releasing its scheduler claim.')
            if code == 'CANCELLED' and job['state']=='pending':
                c.execute("UPDATE jobs SET state='canceled',updated_utc=? WHERE job_id=?",(utc(),job_id));job['state']='canceled'
            changed = c.execute('UPDATE batch_items SET claim_token=NULL,claim_owner_json=NULL,claimed_utc=NULL,blocked_code=?,blocked_message=? WHERE job_id=? AND claim_token=?',
                                (str(code)[:80] if code and job['state']=='pending' else None, str(message)[:600] if message and job['state']=='pending' else None, job_id, identity(claim_token))).rowcount
            if not changed:raise InferenceError('BATCH_CLAIM', 'Scheduler claim no longer matches; no queue state was replaced.')
        return {'job_id': job_id, 'released': True}

    def recover(self):
        from .publication import reconcile
        recovery = reconcile(self.store, 200)
        actions = []
        with transaction(self.store.path) as c:
            for row in c.execute('SELECT b.*,j.state FROM batch_items b JOIN jobs j USING(job_id) WHERE b.claim_token IS NOT NULL').fetchall():
                if process_status(json.loads(row['claim_owner_json'])) not in ('dead', 'reused'):
                    actions.append({'job_id': row['job_id'], 'action': 'live_or_uncertain_claim_retained'});continue
                if row['state'] in ('preparing', 'processing'):
                    actions.append({'job_id': row['job_id'], 'action': 'writer_reconciliation_required'});continue
                if row['state'] == 'pending':
                    c.execute("UPDATE jobs SET state='interrupted',updated_utc=? WHERE job_id=?", (utc(), row['job_id']))
                    c.execute("UPDATE batch_items SET blocked_code='SCHEDULER_INTERRUPTED',blocked_message='The scheduling owner ended after claiming this job, before a processing attempt began. Explicit Retry preserves the job identity.' WHERE job_id=?", (row['job_id'],))
                c.execute('UPDATE batch_items SET claim_token=NULL,claim_owner_json=NULL,claimed_utc=NULL WHERE job_id=?', (row['job_id'],))
                actions.append({'job_id': row['job_id'], 'action': 'reconciled_explicit_retry_only'})
            control = c.execute('SELECT * FROM batch_control WHERE singleton=1').fetchone()
            if control['owner_json'] and process_status(json.loads(control['owner_json'])) in ('dead', 'reused'):
                c.execute("UPDATE batch_control SET intent='paused',owner_json=NULL,updated_utc=? WHERE singleton=1", (utc(),))
        return {'schema_version': 1, 'publication_recovery': recovery, 'claims': actions}

    def edit(self, job_ids, action, direction=None):
        if not isinstance(job_ids, list) or not 1 <= len(job_ids) <= 500 or len(set(job_ids)) != len(job_ids):
            raise InferenceError('BATCH_SELECTION', 'Select 1–500 distinct jobs.')
        with transaction(self.store.path) as c:
            for job_id in job_ids:
                job = self.store._job(c, job_id)
                row = c.execute('SELECT * FROM batch_items WHERE job_id=?', (job_id,)).fetchone()
                if job['retired_utc'] or row is None or row['removed_utc'] and action != 'retry':raise InferenceError('BATCH_CLAIM', 'A selected item is removed or retired; selection was not changed.')
                if row['claim_token']:
                    if action == 'cancel':
                        c.execute('UPDATE batch_items SET cancel_requested=1 WHERE job_id=?', (job_id,));continue
                    raise InferenceError('BATCH_CLAIM', 'Claimed work cannot be edited or reordered.')
                if action == 'retry':
                    if job['state'] not in ('failed', 'interrupted', 'canceled'):raise InferenceError('JOB_NOT_RETRYABLE', 'Select failed, interrupted or canceled jobs for explicit retry.')
                    c.execute("UPDATE jobs SET state='pending',updated_utc=? WHERE job_id=?", (utc(), job_id))
                    c.execute('UPDATE batch_items SET blocked_code=NULL,blocked_message=NULL,cancel_requested=0,removed_utc=NULL WHERE job_id=?', (job_id,))
                elif job['state'] != 'pending':raise InferenceError('JOB_ACTIVE', 'Only pending/blocked items may be reordered, removed or canceled.')
                elif action in ('cancel', 'remove'):
                    c.execute("UPDATE jobs SET state='canceled',updated_utc=? WHERE job_id=?", (utc(), job_id))
                    c.execute('UPDATE batch_items SET blocked_code=NULL,blocked_message=NULL,removed_utc=? WHERE job_id=?', (utc() if action=='remove' else None, job_id))
                elif action == 'recheck':c.execute('UPDATE batch_items SET blocked_code=NULL,blocked_message=NULL WHERE job_id=?', (job_id,))
                elif action == 'move':
                    if len(job_ids) != 1 or direction not in ('up', 'down'):raise InferenceError('BATCH_ORDER', 'Move one pending job up or down.')
                    operator, order = ('<', 'DESC') if direction == 'up' else ('>', 'ASC')
                    other = c.execute(f"SELECT b.job_id,b.position FROM batch_items b JOIN jobs j USING(job_id) WHERE b.position{operator}? AND b.removed_utc IS NULL AND b.claim_token IS NULL AND j.state='pending' ORDER BY b.position {order},b.job_id LIMIT 1", (row['position'],)).fetchone()
                    if other:
                        c.execute('UPDATE batch_items SET position=? WHERE job_id=?', (other['position'], job_id))
                        c.execute('UPDATE batch_items SET position=? WHERE job_id=?', (row['position'], other['job_id']))
                else:raise InferenceError('BATCH_ACTION', 'Unknown batch edit action.')
        return {'changed': len(job_ids), 'action': action, 'source_and_output_files_preserved': True}

    def apply(self, job_ids, parameters, configuration):
        if not isinstance(job_ids, list) or not 1 <= len(job_ids) <= 500 or len(set(job_ids)) != len(job_ids):
            raise InferenceError('BATCH_SELECTION', 'Select 1–500 distinct unstarted jobs.')
        configuration, key = self.configuration(configuration)
        parameters = {**parameters, 'ffprobe_path': parameters.get('ffprobe_path') or configuration['media_tools']['ffprobe']['path']}
        if snapshot() is None or snapshot()['configuration_id'] != configuration['media_tools']['configuration_id']:
            raise InferenceError('MEDIA_CONFIGURATION', 'Apply settings using the newly validated shared pair.')
        prepared = []
        models = {}
        for job_id in job_ids:
            job = self.store.get_job(job_id)
            model = manifest(parameters['model_id'], parameters['revision_id'])
            old = manifest(job['model_id'], job['revision_id'])
            models[(old['model_id'], old['revision_id'])] = old
            models[(model['model_id'], model['revision_id'])] = model
            params = {**parameters, 'input_path': job['source_path'], 'model_directory': configuration['model_directory']}
            params['output_directory'] = self._naming(params, configuration, job_id)
            spec = specification(params)
            if not same_source(job['spec']['source'], spec['source']):
                raise InferenceError('SOURCE_CHANGED', 'Selected source changed; configuration was not applied to any job.')
            spec['source']=deepcopy(job['spec']['source'])
            metadata = probe_audio(Path(job['source_path']), params.get('ffprobe_path'), allow_media=params.get('allow_media_containers', False))
            stream = select_stream(metadata, params.get('stream_index'))
            if stream['channels'] > 2 and not params.get('downmix_multichannel', False):raise InferenceError('DOWNMIX_REQUIRED', 'Approve multichannel downmix explicitly.')
            spec['batch'] = {**job['spec']['batch'], 'configuration_id': key, 'runtime_profile': configuration['runtime_profile'],
                             'python_path': configuration['python_path'], 'optional_runtime_profiles': configuration.get('optional_runtime_profiles', {}),
                             'output_contract': contract_for(model), 'naming_policy': configuration['naming_policy'],
                             'content_validation': {'probe': stream, 'decoded_prefix_seconds': 0}}
            raw = canonical(spec)
            if len(raw) > 16384:raise InferenceError('JOB_METADATA', 'Configuration exceeds the immutable job metadata limit.')
            prepared.append((job, spec, raw.decode(), hashlib.sha256(raw).hexdigest()))
        with ExitStack() as stack:
            for model_key in sorted(models):stack.enter_context(self.store.reference_gate(models[model_key]))
            stack.enter_context(self.store.registry.admission())
            c = stack.enter_context(transaction(self.store.path))
            self._configuration(c, key, configuration)
            for previous, spec, raw, digest in prepared:
                job = self.store._job(c, previous['job_id'])
                entry = c.execute('SELECT * FROM batch_items WHERE job_id=?', (job['job_id'],)).fetchone()
                if job['state'] != 'pending' or job['current_attempt'] or job['retired_utc'] or not entry or entry['removed_utc'] or entry['claim_token'] or job['spec_sha256'] != previous['spec_sha256']:
                    raise InferenceError('BATCH_IMMUTABLE', 'Settings apply only to unstarted unclaimed jobs. No selected job was modified.')
                if digest == previous['spec_sha256']:continue
                version = c.execute('SELECT max(version)+1 FROM batch_spec_versions WHERE job_id=?', (job['job_id'],)).fetchone()[0]
                c.execute('INSERT INTO batch_spec_versions VALUES(?,?,?,?,?,?)', (job['job_id'], version, raw, digest, key, utc()))
                c.execute('UPDATE jobs SET spec_json=?,spec_sha256=?,model_id=?,revision_id=?,manifest_sha256=?,requested_backend=?,export_format=?,output_root=?,updated_utc=? WHERE job_id=?',
                          (raw, digest, spec['model']['model_id'], spec['model']['revision_id'], spec['model']['manifest_sha256'], spec['requested_backend'], spec['options']['output_format'], spec['output_root'], utc(), job['job_id']))
                c.execute('UPDATE batch_items SET configuration_id=?,blocked_code=NULL,blocked_message=NULL,cancel_requested=0 WHERE job_id=?', (key, job['job_id']))
                c.execute("UPDATE model_references SET protected=0,released_utc=?,release_reason='Explicit unstarted batch configuration version' WHERE owner_type='job' AND job_id=?", (utc(), job['job_id']))
                existing = c.execute("SELECT reference_id FROM model_references WHERE owner_type='job' AND owner_id=? AND model_id=? AND revision_id=?", (job['job_id'], spec['model']['model_id'], spec['model']['revision_id'])).fetchone()
                if existing:c.execute('UPDATE model_references SET protected=1,released_utc=NULL,release_reason=NULL WHERE reference_id=?', (existing[0],))
                else:self.store._reference(c, 'job', job['job_id'], spec['model'], job_id=job['job_id'])
        return {'changed': len(prepared), 'versions_retained': True}

    def edit_pending(self, action):
        if action not in ('cancel', 'remove', 'recheck'):raise InferenceError('BATCH_ACTION', 'Unknown pending-work action.')
        with closing(connect(self.store.path)) as c:
            jobs = [row[0] for row in c.execute("SELECT b.job_id FROM batch_items b JOIN jobs j USING(job_id) WHERE j.state='pending' AND j.retired_utc IS NULL AND b.removed_utc IS NULL AND b.claim_token IS NULL ORDER BY b.position LIMIT 500")]
        return self.edit(jobs, action) if jobs else {'changed': 0, 'action': action}

    def preflight(self, job_id, claim_token):
        from .ownership import FileLease
        with FileLease(self.store.path.with_name(self.store.path.name+'.native-execution.lock')):pass
        item = self.item(job_id)
        spec, configuration = item['spec'], item['configuration']
        with closing(connect(self.store.path)) as c:
            row = c.execute('SELECT claim_token,cancel_requested FROM batch_items WHERE job_id=?', (job_id,)).fetchone()
        if row['claim_token'] != identity(claim_token):raise InferenceError('BATCH_CLAIM', 'Preflight requires the current scheduler claim.')
        if row['cancel_requested']:raise InferenceError('CANCELLED', 'Cancellation was requested before processing.')
        if snapshot() != spec.get('media_tools'):raise InferenceError('MEDIA_CONFIGURATION', 'Frozen media executables changed or differ from this job. Restore them or explicitly reconfigure this unstarted job.')
        if not same_source(spec['source'], fingerprint(spec['source']['path'])):raise InferenceError('SOURCE_CHANGED', 'Source identity/content changed. Restore it or import a new job.')
        from .model_registry import ENGINE_ROOT
        from .runtime_capability import matrix
        def runtime(profile, expected, path):
            actual = json.loads(run_tool([str(local_path(path, 'runtime interpreter')), '-I', '-B', str(ENGINE_ROOT/'runtime_probe.py'), profile], Event(), 30, 65536))
            if not actual.get('runtime_ready') or any(actual.get(k) != expected.get(k) for k in ('profile_id', 'python_version', 'architecture_bits', 'packages')):
                raise InferenceError('RUNTIME_PROFILE', 'The frozen '+profile+' interpreter no longer matches its validated dependency profile. Restore it or explicitly reconfigure the unstarted job.')
            return actual
        runtime('cpu', configuration['runtime_profile'], configuration['python_path'])
        requested = spec['requested_backend']
        if requested in ('directml', 'cuda'):
            expected = (configuration.get('optional_runtime_profiles') or {}).get(requested)
            try:
                if not expected:raise InferenceError('DEVICE_UNAVAILABLE', 'The frozen optional runtime is unavailable.')
                runtime(requested, expected, expected['interpreter'])
            except (InferenceError, OSError):
                if not spec['options']['allow_cpu_fallback']:raise
        model = manifest(spec['model']['model_id'], spec['model']['revision_id'])
        from .catalog import revision_digest
        if revision_digest(model) != spec['model']['manifest_sha256'] or contract_for(model) != spec['batch']['output_contract']:
            raise InferenceError('MODEL_IDENTITY', 'The exact model/adapter/stem contract changed; no substitution is allowed.')
        from .model_lifecycle import revision_files
        try:revision_files(Path(configuration['model_directory']), model)
        except (InferenceError, OSError) as exc:
            raise InferenceError('MODEL_UNAVAILABLE', f"Install/verify exact {model['model_id']} / {model['revision_id']} in Model Manager. No automatic download was attempted. {exc}") from exc
        destination = local_path(spec['output_root'], 'output root')
        try:destination.mkdir(parents=True, exist_ok=True)
        except OSError as exc:raise InferenceError('OUTPUT_UNAVAILABLE','The frozen output location is unavailable or not writable. Restore its volume/permissions or explicitly reconfigure this unstarted job.') from exc
        from .resource_admission import admit_resources, DISK_RESERVE
        from .ownership import default_state_root
        scratch = default_state_root()
        while not scratch.exists():scratch = scratch.parent
        temporary_free = {str(path):shutil.disk_usage(path).free for path in {Path(tempfile.gettempdir()),scratch}}
        if any(free < DISK_RESERVE for free in temporary_free.values()):
            raise InferenceError('INSUFFICIENT_STORAGE','Runtime temporary/recovery storage is below the existing C.3 256 MiB reserve. Free space before scheduling this job.')
        resource = admit_resources(destination, spec['batch']['content_validation']['probe']['duration_seconds'], 44100,
                                   'umx' if model['family']=='open_unmix' else 'mdx', spec['options']['output_format'])
        resource['temporary_volume_free_bytes']=temporary_free
        return {'ready': True, 'resources': resource, 'job_id': job_id}
