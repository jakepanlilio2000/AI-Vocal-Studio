"""Durable immutable jobs, transactional attempts/events and exact revision references."""
from contextlib import closing, nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from .catalog import revision_digest
from .database import connect, default_database, migrate, transaction
from .model_registry import InferenceError, local_path, manifest, sha256
from .model_storage import RevisionLease, safe_path
from .ownership import FileLease, default_state_root, process_identity, utc, file_identity, identity_matches
from .staging_recovery import canonical

HEX = re.compile(r'^[0-9a-f]{32}$')
TERMINAL = {'completed', 'failed', 'canceled', 'interrupted'}
ACTIVE = {'pending', 'preparing', 'processing'}
REFERENCE_TYPES = frozenset({'job', 'result', 'preset', 'project', 'ensemble'})


def identity(value):
    if not isinstance(value, str) or not HEX.fullmatch(value):raise InferenceError('JOB_IDENTITY', 'Expected a canonical UUID identity.')
    return value


def fingerprint(path, cancelled=None):
    path = local_path(str(path), 'source_path')
    before = path.stat();digest = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(1024 * 1024):
            if cancelled is not None and cancelled.is_set():raise InferenceError('CANCELLED', 'Source admission canceled; no processing started.')
            digest.update(block)
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise InferenceError('SOURCE_CHANGED', 'Source changed during fingerprinting; no job was admitted.')
    return {'path': str(path), 'size': before.st_size, 'sha256': digest.hexdigest(), 'file_identity': file_identity(path), 'modified_ns': before.st_mtime_ns}


def same_source(expected, actual):
    return all(expected[k] == actual[k] for k in ('size', 'sha256')) and Path(expected['path']) == Path(actual['path']) and identity_matches(Path(actual['path']), expected['file_identity']) and identity_matches(Path(actual['path']), actual['file_identity'])


def specification(params, cancelled=None):
    model = manifest(params.get('model_id'), params.get('revision_id'))
    if not model['installation_approved']:raise InferenceError('MODEL_UNREVIEWED', 'Only an admitted exact model revision may be referenced by a job.')
    backend = params.get('device', 'cpu')
    if backend not in ('cpu', 'auto', 'directml', 'cuda') or backend != 'auto' and backend not in model['supported_devices']:
        raise InferenceError('DEVICE_UNSUPPORTED', 'The exact revision does not support the selected backend.')
    options = {'stream_index': params.get('stream_index'), 'allow_media_containers': params.get('allow_media_containers', False),
               'downmix_multichannel': params.get('downmix_multichannel', False), 'ffprobe_path': params.get('ffprobe_path'),
               'output_format': params.get('output_format', 'wav'), 'allow_cpu_fallback': params.get('allow_cpu_fallback', False),
               'thread_count': params.get('thread_count', params.get('processing_settings', {}).get('thread_count', 4))}
    if options['output_format'] not in ('wav', 'flac', 'mp3') or type(options['thread_count']) is not int or options['thread_count'] not in (1, 2, 4):
        raise InferenceError('INVALID_CONFIGURATION', 'Unsupported export or thread policy.')
    if any(type(options[k]) is not bool for k in ('allow_media_containers', 'downmix_multichannel', 'allow_cpu_fallback')) or options['stream_index'] is not None and (type(options['stream_index']) is not int or options['stream_index'] < 0):
        raise InferenceError('INVALID_CONFIGURATION', 'Invalid explicit audio processing options.')
    if options['ffprobe_path'] is not None:options['ffprobe_path'] = str(local_path(options['ffprobe_path'], 'ffprobe_path'))
    assets = [{k: a[k] for k in ('filename', 'sha256', 'size_bytes')} for a in model['assets']] if 'assets' in model else [{'filename': model['filename'], 'sha256': model['sha256'], 'size_bytes': model['size_bytes']}]
    from .media_tools import snapshot, require_encoder
    media = snapshot()
    if media is not None: require_encoder(options['output_format'])
    return {**({'media_tools':media} if media is not None else {}), 'schema_version': 1, 'source': fingerprint(params['input_path'], cancelled),
            'model': {'model_id': model['model_id'], 'revision_id': model['revision_id'], 'manifest_sha256': revision_digest(model),
                      'checkpoint_assets': assets, 'adapter_id': model['adapter_id'], 'adapter_version': model['adapter_version']},
            'requested_backend': backend, 'processing_settings': deepcopy(model['settings']), 'options': options,
            'output_root': str(local_path(params['output_directory'], 'output_directory')),
            'initial_model_directory': str(local_path(params['model_directory'], 'model_directory'))}


class JobStore:
    def __init__(self, path=None):
        database = Path(path) if path else default_database()
        if database.parent == default_state_root():
            # Standalone defaults share this owned directory. Establish its
            # ownership before SQLite creates files; never adopt unrelated data.
            from .staging_recovery import RecoveryStore
            RecoveryStore(database.parent)
        self.path = migrate(database)
        self.leases = safe_path(self.path.with_name(self.path.name + '.attempt-leases'))
        self.leases.mkdir(exist_ok=True)
        self.active = {}
        from .model_references import ReferenceRegistry
        # Explicit data/state locations are isolated unless their caller supplies
        # the shared registry. Normal desktop/CLI defaults share the current user.
        isolated = path is not None or os.environ.get('AVS_DATABASE_PATH') or os.environ.get('AVS_STATE_DIRECTORY')
        registry = Path(os.environ['AVS_REFERENCE_REGISTRY_ROOT']) if os.environ.get('AVS_REFERENCE_REGISTRY_ROOT') else self.path.parent / '.avs-reference-registry' if isolated else None
        self.registry = ReferenceRegistry(self.path,registry)

    def reference_gate(self, model):
        return self.registry.gate(model)

    def references(self, model_id, revision_id):
        return self.registry.summary(model_id, revision_id)[1]

    def require_unreferenced(self, model):
        count = self.reference_count(model['model_id'], model['revision_id'])
        if count:raise InferenceError('MODEL_REFERENCED', f"Exact revision is protected by {count} retained job/result/preset/project/ensemble reference(s). Explicitly release the applicable history, preset, mixer project or ensemble proposal; output files are preserved.")

    def reference_count(self, model_id, revision_id):
        return self.registry.summary(model_id, revision_id)[0]

    @staticmethod
    def _reference(c, owner_type, owner_id, model, job_id=None, result_id=None):
        if owner_type not in REFERENCE_TYPES:raise InferenceError('REFERENCE_TYPE', 'Unknown model-reference extension contract.')
        c.execute('INSERT INTO model_references(reference_id,owner_type,owner_id,model_id,revision_id,manifest_sha256,job_id,result_id,protected,created_utc) VALUES(?,?,?,?,?,?,?,?,1,?)',
                  (owner_type + ':' + owner_id + ':' + hashlib.sha256((model['model_id'] + '@' + model['revision_id']).encode()).hexdigest()[:16], owner_type, owner_id, model['model_id'], model['revision_id'], model['manifest_sha256'], job_id, result_id, utc()))

    @staticmethod
    def _job(c, job_id):
        row = c.execute('SELECT * FROM jobs WHERE job_id=?', (identity(job_id),)).fetchone()
        if row is None:raise InferenceError('UNKNOWN_JOB', 'Durable job does not exist.')
        value = dict(row);spec = json.loads(value['spec_json'])
        if hashlib.sha256(canonical(spec)).hexdigest() != value['spec_sha256']:raise InferenceError('JOB_IDENTITY', 'Stored immutable job identity failed validation.')
        value['spec'] = spec
        return value

    def get_job(self, job_id):
        with closing(connect(self.path)) as c:return self._job(c, job_id)

    def prepare(self, params, cancelled=None, native_lease_held=False, batch_spec=None, on_admitted=None):
        retry = params.get('retry_job_id')
        if retry:
            job = self.get_job(retry)
            if job['retired_utc'] or job['state'] not in ('pending', 'failed', 'canceled', 'interrupted'):
                raise InferenceError('JOB_NOT_RETRYABLE', 'Only retained pending/failed/canceled/interrupted jobs can be explicitly retried. Completed jobs cannot publish twice.')
            if not same_source(job['spec']['source'], fingerprint(job['spec']['source']['path'], cancelled)):
                raise InferenceError('SOURCE_CHANGED', 'Original source identity/content changed. Retry was refused; create a new job explicitly for a different source.')
            return {'job_id': job['job_id'], 'spec_sha256': job['spec_sha256'], 'spec': job['spec'], 'state': job['state']}
        spec = specification(params, cancelled)
        if batch_spec is not None:spec["batch"] = deepcopy(batch_spec)
        if len(canonical(spec)) > 16384:raise InferenceError('JOB_METADATA', 'Immutable job metadata exceeds its admission bound.')
        job_id = identity(params.get('job_id', uuid.uuid4().hex));now = utc();digest = hashlib.sha256(canonical(spec)).hexdigest()
        model = manifest(spec['model']['model_id'], spec['model']['revision_id'])
        with self.reference_gate(model), (nullcontext() if native_lease_held else RevisionLease(Path(spec['initial_model_directory']), model)), self.registry.admission(), transaction(self.path) as c:
            existing = c.execute('SELECT spec_sha256 FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if existing:
                if existing[0] != digest:raise InferenceError('JOB_COLLISION', 'Job UUID is already bound to a different immutable request.')
                job = self._job(c, job_id)
                if job['retired_utc'] or job['state'] != 'pending':raise InferenceError('JOB_NOT_RETRYABLE', 'Existing admission is no longer pending.')
                return {'job_id': job_id, 'state': 'pending', 'spec_sha256': digest, 'spec': spec}
            c.execute('INSERT INTO jobs(job_id,spec_json,spec_sha256,display_name,source_path,source_size,source_sha256,model_id,revision_id,manifest_sha256,requested_backend,export_format,output_root,state,created_utc,updated_utc) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      (job_id, canonical(spec).decode(), digest, Path(spec['source']['path']).name, spec['source']['path'], spec['source']['size'], spec['source']['sha256'], model['model_id'], model['revision_id'], revision_digest(model), spec['requested_backend'], spec['options']['output_format'], spec['output_root'], 'pending', now, now))
            self._reference(c, 'job', job_id, spec['model'], job_id=job_id)
            if on_admitted is not None:on_admitted(c,job_id,spec,digest,now)
        return {'job_id': job_id, 'state': 'pending', 'spec_sha256': digest, 'spec': spec}

    def begin(self, job_id, model_directory, requested=None, batch_claim_token=None):
        job = self.get_job(job_id);model = manifest(job['model_id'], job['revision_id']);attempt = uuid.uuid4().hex
        lease = FileLease(self.leases / (attempt + '.lock'))
        try:
            with self.reference_gate(model), self.registry.admission(), transaction(self.path) as c:
                job = self._job(c, job_id)
                queued = c.execute('SELECT claim_token,claim_owner_json,cancel_requested FROM batch_items WHERE job_id=?',(job_id,)).fetchone()
                if queued is not None:
                    from .ownership import process_status
                    if not queued['claim_token'] or batch_claim_token != queued['claim_token'] or process_status(json.loads(queued['claim_owner_json'])) != 'live' or queued['cancel_requested']:
                        raise InferenceError('BATCH_CLAIM','A live scheduler claim is required; canceled work cannot start.')
                if c.execute("SELECT 1 FROM job_attempts WHERE state IN ('pending','preparing','processing') AND job_id<>?",(job_id,)).fetchone():
                    raise InferenceError('DATABASE_BUSY','Another job is preparing or processing in this database. Wait for completion or reconcile the dead attempt.')
                if job['retired_utc'] or job['state'] not in ('pending', 'failed', 'canceled', 'interrupted'):
                    raise InferenceError('ATTEMPT_CONFLICT', 'Job already has active or successful work; duplicate attempt refused.')
                if requested is not None and requested != job['spec']['requested_backend']:raise InferenceError('JOB_IDENTITY', 'Retry backend differs from immutable job settings.')
                ordinal = c.execute('SELECT coalesce(max(ordinal),0)+1 FROM job_attempts WHERE job_id=?', (job_id,)).fetchone()[0];now = utc()
                c.execute('INSERT INTO job_attempts(attempt_id,job_id,ordinal,state,owner_json,model_directory,stage,started_utc,updated_utc,last_meaningful_utc) VALUES(?,?,?,\'preparing\',?,?,\'loading_model\',?,?,?)',
                          (attempt, job_id, ordinal, canonical(process_identity()).decode(), str(model_directory), now, now, now))
                c.execute('UPDATE job_attempts SET recovery_root=? WHERE attempt_id=?', (str(default_state_root()), attempt))
                c.execute("UPDATE jobs SET state='preparing',current_attempt=?,updated_utc=? WHERE job_id=?", (attempt, now, job_id))
                self._event(c, attempt, 'loading_model')
            self.active[attempt] = {'lease': lease, 'started': time.monotonic(), 'last_write': 0}
            return {'job_id': job_id, 'attempt_id': attempt, 'spec': job['spec'], 'spec_sha256': job['spec_sha256']}
        except BaseException:lease.close();raise

    @staticmethod
    def _event(c, attempt_id, stage, backend=None, terminal=None, units=None, total=None, unit_name=None):
        row = c.execute('SELECT job_id,last_sequence FROM job_attempts WHERE attempt_id=?', (attempt_id,)).fetchone()
        if row is None:raise InferenceError('UNKNOWN_ATTEMPT', 'Attempt does not exist.')
        now = utc();sequence = row['last_sequence'] + 1
        c.execute('UPDATE job_attempts SET last_sequence=?,last_meaningful_utc=?,updated_utc=?,stage=? WHERE attempt_id=?', (sequence, now, now, stage, attempt_id))
        c.execute('INSERT INTO job_events(attempt_id,sequence,job_id,stage,timestamp_utc,measured_units,total_units,unit_name,actual_backend,terminal_state) VALUES(?,?,?,?,?,?,?,?,?,?)', (attempt_id, sequence, row['job_id'], stage, now, units, total, unit_name, backend, terminal))
        c.execute('DELETE FROM job_events WHERE attempt_id=? AND sequence<=?', (attempt_id, sequence - 64))

    def progress(self, attempt_id, payload, backend=None):
        stage = str(payload['stage'])[:80]
        frames = 'processed_frames' in payload
        units = payload.get('completed_units',payload.get('processed_frames' if frames else 'completed_bytes'));total = payload.get('total_units',payload.get('input_frames' if frames else 'total_bytes'))
        with closing(connect(self.path)) as c:
            previous = c.execute('SELECT stage,state FROM job_attempts WHERE attempt_id=?', (attempt_id,)).fetchone()
        if previous is None or previous['state'] in TERMINAL:return
        cached = self.active.get(attempt_id, {})
        metric=payload.get('metric_key');metric_changed=metric is not None and metric!=cached.get('last_metric')
        measurable = type(units) in (int, float) and units >= 0 and (metric_changed or units > cached.get('last_units', -1))
        if previous['stage'] == stage and not metric_changed and (not measurable or time.monotonic() - cached.get('last_write', 0) < 2):return
        with transaction(self.path) as c:
            self._event(c, attempt_id, stage, backend, units=units, total=total, unit_name=(str(payload.get('unit',('frames' if frames else 'bytes')))[:32]+('#'+hashlib.sha256(str(metric).encode()).hexdigest()[:12] if metric is not None else '')) if units is not None else None)
            if backend in ('cpu', 'directml', 'cuda'):c.execute('UPDATE job_attempts SET actual_backend=? WHERE attempt_id=?', (backend, attempt_id))
        cached.update(last_write=time.monotonic(), last_units=units if measurable else -1,last_metric=metric)

    def processing(self, attempt_id, backend):
        with transaction(self.path) as c:
            row = c.execute('SELECT job_id,state FROM job_attempts WHERE attempt_id=?', (attempt_id,)).fetchone()
            if row is None or row['state'] != 'preparing':raise InferenceError('ATTEMPT_CONFLICT', 'Attempt must be preparing before processing.')
            c.execute("UPDATE job_attempts SET state='processing',actual_backend=? WHERE attempt_id=?", (backend, attempt_id))
            c.execute("UPDATE jobs SET state='processing',updated_utc=? WHERE job_id=?", (utc(), row['job_id']))
            self._event(c, attempt_id, 'preparing_audio', backend)

    def bind_stage(self, attempt_id, stage):
        with transaction(self.path) as c:
            c.execute('UPDATE job_attempts SET ownership_attempt_id=?,recovery_root=?,publication_path=?,updated_utc=? WHERE attempt_id=? AND state=\'processing\'',
                      (stage.value['attempt_id'], str(stage.store.root), str(stage.path.parent / ('separation-' + stage.value['job_id'])), utc(), attempt_id))

    def close_attempt(self, attempt_id):
        active = self.active.pop(attempt_id, None)
        if active:active['lease'].close()

    def record_runtime(self, attempt_id, loaded):
        current = {key:deepcopy(loaded.get(key)) for key in ('runtime_profile','evidence_identity','settings','media_tools')}
        profile = current['runtime_profile']
        if not isinstance(profile,dict) or profile.get('backend')!=loaded.get('effective_device') or not profile.get('profile_id'):
            raise InferenceError('RUNTIME_PROFILE','Native load has no exact qualified runtime profile.')
        with transaction(self.path) as c:
            row=c.execute('SELECT state,runtime_identity_json FROM job_attempts WHERE attempt_id=?',(attempt_id,)).fetchone()
            if row is None or row['state'] not in ACTIVE:raise InferenceError('ATTEMPT_CONFLICT','Runtime identity can only update an active attempt.')
            previous=json.loads(row['runtime_identity_json']) if row['runtime_identity_json'] else {}
            if previous.get('current')==current:return
            loads=previous.get('loads',[])
            loads.append({**{k:profile[k] for k in ('profile_id','backend','python_version','interpreter','lock_sha256')},'recorded_utc':utc()})
            value={'schema_version':1,'current':current,'loads':loads[-8:]}
            raw=canonical(value)
            if len(raw)>32768:raise InferenceError('RUNTIME_PROFILE','Attempt runtime metadata exceeds its bound.')
            c.execute('UPDATE job_attempts SET runtime_identity_json=?,actual_backend=? WHERE attempt_id=?',(raw.decode(),profile['backend'],attempt_id))
            self._event(c,attempt_id,'runtime_ready',profile['backend'])

    def attempt_runtime(self, attempt_id):
        with closing(connect(self.path)) as c:
            row=c.execute('SELECT runtime_identity_json FROM job_attempts WHERE attempt_id=?',(identity(attempt_id),)).fetchone()
            if row is None:raise InferenceError('UNKNOWN_ATTEMPT','Attempt does not exist.')
        return {'attempt_id':attempt_id,'runtime_identity':json.loads(row[0]) if row[0] else None}

    def terminal(self, attempt_id, state, error=None):
        if state not in {'failed', 'canceled', 'interrupted'}:raise ValueError('Completion requires a verified publication receipt.')
        try:
            with transaction(self.path) as c:
                row = c.execute('SELECT * FROM job_attempts WHERE attempt_id=?', (attempt_id,)).fetchone()
                if row is None or row['state'] in TERMINAL:return
                now = utc();elapsed = time.monotonic() - self.active[attempt_id]['started'] if attempt_id in self.active else None
                c.execute('UPDATE job_attempts SET state=?,ended_utc=?,updated_utc=?,elapsed_seconds=?,error_code=?,error_message=? WHERE attempt_id=?',
                          (state, now, now, elapsed, (error or {}).get('code'), str((error or {}).get('message', ''))[:1000], attempt_id))
                c.execute('UPDATE jobs SET state=?,updated_utc=? WHERE job_id=?', (state, now, row['job_id']))
                self._event(c, attempt_id, state, row['actual_backend'], state)
        finally:self.close_attempt(attempt_id)

    def forget(self, job_id, confirmed=False):
        if confirmed is not True:raise InferenceError('CONFIRMATION_REQUIRED', 'Confirm forgetting terminal history and releasing its exact revision references. Files are preserved.')
        job = self.get_job(job_id);model = manifest(job['model_id'], job['revision_id'])
        with self.reference_gate(model), transaction(self.path) as c:
            job = self._job(c, job_id)
            if job['state'] not in TERMINAL:raise InferenceError('JOB_ACTIVE', 'Pending or active jobs cannot be forgotten. Cancel or reconcile first.')
            if c.execute("SELECT 1 FROM model_references WHERE owner_type='project' AND protected=1 AND result_id IN (SELECT result_id FROM results WHERE job_id=?)", (job_id,)).fetchone():
                raise InferenceError('PROJECT_REFERENCE', 'A saved mixer project protects this result/model. Explicitly delete its project metadata first; audio files are preserved.')
            if c.execute("SELECT 1 FROM model_references WHERE owner_type='ensemble' AND protected=1 AND result_id IN (SELECT result_id FROM results WHERE job_id=?)", (job_id,)).fetchone():
                raise InferenceError('ENSEMBLE_REFERENCE', 'An ensemble proposal protects this component. Explicitly delete its proposal metadata first; audio is preserved.')
            c.execute('UPDATE model_references SET protected=0,released_utc=?,release_reason=? WHERE job_id=? OR result_id IN (SELECT result_id FROM results WHERE job_id=?)', (utc(), 'Explicit terminal history release; external files preserved', job_id, job_id))
            c.execute('UPDATE jobs SET retired_utc=coalesce(retired_utc,?),updated_utc=? WHERE job_id=?', (utc(), utc(), job_id))
        return {'job_id': job_id, 'forgotten': True, 'external_files_preserved': True}

    def cancel_pending(self, job_id):
        with transaction(self.path) as c:
            job = self._job(c, job_id)
            if c.execute('SELECT 1 FROM batch_items WHERE job_id=? AND claim_token IS NOT NULL',(job_id,)).fetchone():raise InferenceError('BATCH_CLAIM','Cancel claimed work through Batch Processing.')
            if job['state'] != 'pending':raise InferenceError('JOB_ACTIVE', 'Only an unstarted pending job can be canceled through History.')
            c.execute("UPDATE jobs SET state='canceled',updated_utc=? WHERE job_id=?", (utc(), job_id))
        return {'job_id': job_id, 'state': 'canceled'}

    def configure_event_retention(self, days):
        if type(days) is not int or not 1 <= days <= 3650:raise InferenceError('RETENTION_POLICY','Terminal event retention must be 1–3650 days.')
        with transaction(self.path) as c:c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('history.terminal_event_days',str(days)))
        return {'terminal_event_days':days}

    def retain_events(self, days=None):
        if days is None:
            with closing(connect(self.path)) as c:
                saved=c.execute("SELECT value FROM settings WHERE key='history.terminal_event_days'").fetchone()
                days=int(saved[0]) if saved else 90
        if type(days) is not int or not 1 <= days <= 3650:raise InferenceError('RETENTION_POLICY', 'Terminal event retention must be 1–3650 days.')
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with transaction(self.path) as c:
            deleted = c.execute('DELETE FROM job_events WHERE timestamp_utc<? AND attempt_id IN (SELECT attempt_id FROM job_attempts WHERE state IN (\'completed\',\'failed\',\'canceled\',\'interrupted\'))', (cutoff,)).rowcount
        return {'removed_event_rows': deleted, 'results_and_files_preserved': True}

    def history(self, search='', state='', backend='', offset=0, limit=25):
        if not isinstance(search, str) or len(search)>200 or state not in ('', *TERMINAL, *ACTIVE) or backend not in ('', 'cpu', 'directml', 'cuda') or type(offset) is not int or not 0<=offset<=1000000 or type(limit) is not int or not 1<=limit<=50:
            raise InferenceError('HISTORY_QUERY', 'Invalid bounded history filter/page.')
        with closing(connect(self.path)) as c:
            rows = [dict(r) for r in c.execute('''SELECT j.job_id,j.display_name,j.source_path,j.source_size,j.model_id,j.revision_id,j.requested_backend,j.export_format,j.state,j.created_utc,j.updated_utc,
                a.attempt_id,a.actual_backend,a.elapsed_seconds,a.error_code,a.error_message,r.output_directory,r.stem_count,r.validation_status,r.validation_message,r.last_validated_utc,
                json_extract(r.result_json,'$.fallback_reason') AS fallback_reason,CASE WHEN EXISTS(SELECT 1 FROM batch_items b WHERE b.job_id=j.job_id) THEN 'batch' ELSE 'individual' END AS origin
                FROM jobs j LEFT JOIN job_attempts a ON a.attempt_id=j.current_attempt LEFT JOIN results r ON r.job_id=j.job_id
                WHERE j.retired_utc IS NULL AND (?='' OR instr(lower(j.display_name||' '||j.model_id||' '||j.revision_id),lower(?))>0)
                AND (?='' OR j.state=?) AND (?='' OR coalesce(r.actual_backend,a.actual_backend)=?)
                ORDER BY j.created_utc DESC,j.job_id DESC LIMIT ? OFFSET ?''', (search,search,state,state,backend,backend,limit+1,offset))]
        return {'schema_version':1,'items':rows[:limit],'has_more':len(rows)>limit,'offset':offset,'limit':limit}

    def details(self, job_id, attempt_offset=0):
        if type(attempt_offset) is not int or not 0<=attempt_offset<=1000000:raise InferenceError('HISTORY_QUERY','Invalid bounded attempt cursor.')
        with closing(connect(self.path)) as c:
            job = self._job(c, job_id)
            attempts = [dict(r) for r in c.execute("SELECT attempt_id,ordinal,state,actual_backend,stage,started_utc,ended_utc,elapsed_seconds,error_code,error_message,last_sequence,last_meaningful_utc,json_extract(runtime_identity_json,'$.current.runtime_profile.profile_id') AS runtime_profile_id FROM job_attempts WHERE job_id=? ORDER BY ordinal DESC LIMIT 6 OFFSET ?",(job_id,attempt_offset))]
            row = c.execute('SELECT result_json FROM results WHERE job_id=?',(job_id,)).fetchone()
        return {'job_id':job_id,'origin':'batch' if 'batch' in job['spec'] else 'individual','spec':job['spec'],'state':job['state'],'retired':job['retired_utc'] is not None,'attempts':attempts[:5],'next_attempt_offset':attempt_offset+5 if len(attempts)>5 else None,'result':json.loads(row[0]) if row else None}

    def validate_output(self, job_id):
        from .publication import validate_receipt
        job = self.get_job(job_id)
        with closing(connect(self.path)) as c:
            row = c.execute('SELECT * FROM results WHERE job_id=?',(job_id,)).fetchone()
            if row is None:raise InferenceError('RESULT_MISSING','No completed durable result exists for this job.')
            row = dict(row)
        try:
            _,_,claims,digest = validate_receipt(self,row['attempt_id'])
            if digest!=row['receipt_sha256'] or canonical(claims['result'])!=canonical(json.loads(row['result_json'])):
                raise InferenceError('RESULT_CHANGED','Publication receipt differs from its committed result identity.')
            status,message,result='verified','All declared files and signed provenance were rehashed.',claims['result']
        except (InferenceError,OSError,ValueError,KeyError) as exc:
            status,message,result='changed_or_missing',str(exc)[:600],None
        with transaction(self.path) as c:
            c.execute('UPDATE results SET validation_status=?,validation_message=?,last_validated_utc=? WHERE job_id=?',(status,message,utc(),job_id))
        return {'job_id':job_id,'valid':status=='verified','message':message,'result':result}
