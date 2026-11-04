"""Signed publication receipts bridge independent filesystem and SQLite commits."""
from contextlib import closing, ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import time

from .database import connect, transaction
from .model_registry import InferenceError, manifest, sha256
from .model_storage import promote, safe_path
from .ownership import DirectoryPins, FileLease, file_identity, verified_identity, process_status, read_metadata, utc
from .staging_recovery import RecoveryStore, canonical
from .stem_contract import contract_for, validate_result

RECEIPT = '.avs-publication.json'


def check_identity(job, result):
    spec = job['spec'];model = manifest(job['model_id'], job['revision_id'])
    if result.get('model_id') != job['model_id'] or result.get('revision_id') != job['revision_id'] or result.get('manifest_sha256') != job['manifest_sha256']:
        raise InferenceError('JOB_IDENTITY', 'Publication differs from the immutable selected revision.')
    if result.get('input', {}).get('sha256') != spec['source']['sha256'] or result.get('output_format') != spec['options']['output_format']:
        raise InferenceError('SOURCE_CHANGED', 'Publication source or export identity differs from the admitted job.')
    if 'media_tools' in spec and spec['media_tools'] != result.get('media_tools'):
        raise InferenceError('JOB_IDENTITY', 'Publication differs from the admitted media pair.')
    if 'batch' in spec and (result.get('origin')!='batch' or result.get('batch_id')!=spec['batch']['batch_id']):
        raise InferenceError('JOB_IDENTITY','Publication changed the admitted batch origin.')
    backend = result.get('effective_device')
    if result.get('identity_metadata_version') == 1:
        profile = result.get('runtime_profile')
        if not isinstance(profile,dict) or profile.get('schema_version')!=1 or profile.get('backend')!=backend or not profile.get('profile_id') or not profile.get('python_version') or not profile.get('interpreter') or not isinstance(profile.get('lock_sha256'),str) or len(profile['lock_sha256'])!=64:
            raise InferenceError('JOB_IDENTITY','Publication lacks the exact native runtime profile identity.')
        if result.get('processing_settings') != {**spec['processing_settings'],'thread_count':spec['options']['thread_count'],'worker_count':1,'precision':'fp32'}:
            raise InferenceError('JOB_IDENTITY','Publication processing settings differ from the immutable job.')
        execution = result.get('execution_identity')
        if execution is not None and (not isinstance(execution,dict) or execution.get('model_id')!=job['model_id'] or execution.get('revision_id')!=job['revision_id'] or execution.get('runtime',{}).get('profile')!=backend or execution.get('runtime',{}).get('python_version')!=profile['python_version'] or execution.get('runtime',{}).get('interpreter')!=profile['interpreter'] or execution.get('settings')!=result['processing_settings']):
            raise InferenceError('JOB_IDENTITY','Published execution identity differs from the model/runtime/settings snapshot.')
    provider = 'PyTorchCPU' if model['family'] == 'open_unmix' else 'CPUExecutionProvider'
    if backend == 'cpu':
        if result.get('providers') != [provider]:raise InferenceError('DEVICE_MISMATCH', 'CPU result provider differs from the selected model.')
        if spec['requested_backend'] in ('directml', 'cuda') and (not spec['options']['allow_cpu_fallback'] or not result.get('fallback_reason')):
            raise InferenceError('DEVICE_MISMATCH', 'CPU fallback was not admitted or explained.')
    elif backend in ('directml', 'cuda'):
        expected = 'DmlExecutionProvider' if backend == 'directml' else 'CUDAExecutionProvider'
        if backend not in model['supported_devices'] or spec['requested_backend'] not in ('auto', backend) or not result.get('acceleration_verified') or (result.get('execution_evidence') or {}).get('executed_provider_nodes', {}).get(expected, 0) < 1:
            raise InferenceError('ACCELERATION_UNVERIFIED', 'Publication lacks actual admitted provider computation.')
    else:raise InferenceError('DEVICE_MISMATCH', 'Publication has no recognized actual backend.')
    return model


def prepare_receipt(store, context, result, stage):
    job = store.get_job(context['job_id']);check_identity(job, result)
    stage.store.validate_stage(stage.value)
    final = stage.path.parent / ('separation-' + stage.value['job_id'])
    durable = deepcopy(result)
    durable.update(job_id=stage.value['job_id'], durable_job_id=job['job_id'], durable_attempt_id=context['attempt_id'], output_directory=str(final))
    for stem in durable['stems'].values():stem['path'] = str(final / stem['filename'])
    claims = {'schema_version': 1, 'product': 'AIVocalStudio.Publication', 'job_id': job['job_id'], 'attempt_id': context['attempt_id'],
              'spec_sha256': job['spec_sha256'], 'ownership_attempt_id': stage.value['attempt_id'], 'recovery_root': str(stage.store.root),
              'job_spec': job['spec'], 'job_created_utc': job['created_utc'],
              'output_directory': str(final), 'output_identity': file_identity(stage.path), 'completed_utc': utc(),
              'elapsed_total_seconds': time.monotonic() - store.active[context['attempt_id']]['started'], 'result': durable,
              'provenance': {name: {'sha256': sha256(stage.path / name), 'size': (stage.path / name).stat().st_size} for name in ('source.json', 'model.json')}}
    raw = canonical({'claims': claims, 'hmac': stage.store.sign(claims)})
    if len(raw) > 32768:raise InferenceError('PUBLICATION_METADATA', 'Durable publication receipt exceeds its bound.')
    target, temporary = safe_path(stage.path / RECEIPT), safe_path(stage.path / '.avs-publication.pending')
    if target.exists() or temporary.exists():raise InferenceError('PUBLICATION_COLLISION', 'Publication receipt already exists; nothing was overwritten.')
    with temporary.open('xb') as stream:
        import os
        stream.write(raw);stream.flush();os.fsync(stream.fileno())
    promote(temporary, target)
    return claims


def validate_receipt(store, attempt_id):
    with closing(connect(store.path)) as c:
        row = c.execute('SELECT * FROM job_attempts WHERE attempt_id=?', (attempt_id,)).fetchone()
        if row is None:raise InferenceError('UNKNOWN_ATTEMPT', 'Publication attempt does not exist.')
        row = dict(row);job = store._job(c, row['job_id'])
    if not row['publication_path'] or not row['recovery_root'] or not row['ownership_attempt_id']:
        raise InferenceError('PUBLICATION_MISSING', 'Attempt has no bound ownership/publication record.')
    recovery = RecoveryStore(Path(row['recovery_root']));ownership = recovery.read(row['ownership_attempt_id']);folder = safe_path(Path(row['publication_path']))
    with DirectoryPins() as pins:
        pins.acquire(folder.parent);pins.acquire(folder)
        recovery.validate_stage(ownership, folder)
        receipt = read_metadata(folder / RECEIPT)
        claims, signature = receipt.get('claims'), receipt.get('hmac')
        if set(receipt) != {'claims', 'hmac'} or not isinstance(claims, dict) or not isinstance(signature, str) or not hmac.compare_digest(signature, recovery.sign(claims)):
            raise InferenceError('PUBLICATION_UNCERTAIN', 'Publication receipt authentication failed. Files were retained.')
        expected = {'schema_version': 1, 'product': 'AIVocalStudio.Publication', 'job_id': job['job_id'], 'attempt_id': attempt_id,
                    'spec_sha256': job['spec_sha256'], 'ownership_attempt_id': row['ownership_attempt_id'], 'recovery_root': str(recovery.root),
                    'output_directory': str(folder), 'output_identity': verified_identity(folder,claims.get('output_identity'))}
        if set(claims) != set(expected) | {'completed_utc', 'elapsed_total_seconds', 'result', 'provenance', 'job_spec', 'job_created_utc'} or any(claims.get(k) != v for k, v in expected.items()):
            raise InferenceError('PUBLICATION_UNCERTAIN', 'Receipt identity differs from the exact job/attempt or owned directory.')
        if canonical(claims['job_spec']) != canonical(job['spec']) or claims['job_created_utc'] != job['created_utc']:
            raise InferenceError('JOB_IDENTITY', 'Receipt immutable request differs from the stored job identity.')
        result = claims['result'];model = check_identity(job, result)
        if result.get('identity_metadata_version')==1:
            runtime=json.loads(row['runtime_identity_json']) if row.get('runtime_identity_json') else {}
            current=runtime.get('current',{})
            if current.get('media_tools')!=result.get('media_tools') or current.get('runtime_profile')!=result.get('runtime_profile') or current.get('evidence_identity')!=result.get('execution_identity') or current.get('settings')!=result.get('processing_settings'):
                raise InferenceError('JOB_IDENTITY','Receipt runtime differs from the durable attempt identity.')
        if result.get('durable_job_id') != job['job_id'] or result.get('durable_attempt_id') != attempt_id or result.get('job_id') != ownership['job_id'] or Path(result.get('output_directory', '')) != folder:
            raise InferenceError('PUBLICATION_UNCERTAIN', 'Result correlation differs from its signed publication.')
        validate_result(contract_for(model), result, folder)
        if set(claims['provenance']) != {'source.json', 'model.json'}:raise InferenceError('PUBLICATION_UNCERTAIN', 'Incomplete provenance identity.')
        for name, saved in claims['provenance'].items():
            file = safe_path(folder / name)
            if file.stat().st_size != saved['size'] or sha256(file) != saved['sha256']:raise InferenceError('RESULT_CHANGED', 'Published provenance is missing or changed.')
        model_info = read_metadata(folder / 'model.json')
        if any(model_info.get(k) != job['spec']['model'][k] for k in ('model_id', 'revision_id', 'manifest_sha256', 'adapter_id', 'adapter_version')):
            raise InferenceError('RESULT_CHANGED', 'Model provenance does not match the immutable job identity.')
        digest = sha256(folder / RECEIPT)
    return job, row, claims, digest


def commit(store, attempt_id, fault=lambda _: None):
    job, row, claims, digest = validate_receipt(store, attempt_id)
    with transaction(store.path) as c:
        job = store._job(c, job['job_id'])
        if job['retired_utc']:raise InferenceError('HISTORY_RELEASED', 'History reference was explicitly released; receipt is not automatically resurrected.')
        previous = c.execute('SELECT * FROM results WHERE job_id=?', (job['job_id'],)).fetchone()
        if previous:
            if previous['attempt_id'] != attempt_id or previous['receipt_sha256'] != digest:raise InferenceError('RESULT_COLLISION', 'A different successful publication already owns this job.')
            store.close_attempt(attempt_id)
            return claims['result']
        current = c.execute('SELECT attempt_id FROM job_attempts WHERE job_id=? AND state IN (\'pending\',\'preparing\',\'processing\') AND attempt_id<>?', (job['job_id'], attempt_id)).fetchone()
        if current:raise InferenceError('ATTEMPT_CONFLICT', 'Another attempt is active; publication requires deliberate reconciliation.')
        result = claims['result'];now = utc()
        c.execute('INSERT INTO results(result_id,job_id,attempt_id,output_directory,receipt_sha256,result_json,stem_count,actual_backend,completed_utc,last_validated_utc) VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (attempt_id, job['job_id'], attempt_id, claims['output_directory'], digest, canonical(result).decode(), len(result['stems']), result['effective_device'], claims['completed_utc'], now))
        for name, stem in result['stems'].items():
            c.execute('INSERT INTO result_stems VALUES(?,?,?,?,?,?,?)', (attempt_id, name, stem['filename'], stem['sha256'], stem['frames'], stem['sample_rate'], stem['channels']))
        store._reference(c, 'result', attempt_id, job['spec']['model'], result_id=attempt_id)
        c.execute("UPDATE job_attempts SET state='completed',actual_backend=?,ended_utc=?,updated_utc=?,elapsed_seconds=?,error_code=NULL,error_message=NULL WHERE attempt_id=?", (result['effective_device'], claims['completed_utc'], now, claims['elapsed_total_seconds'], attempt_id))
        c.execute("UPDATE jobs SET state='completed',updated_utc=? WHERE job_id=?", (now, job['job_id']))
        store._event(c, attempt_id, 'completed', result['effective_device'], 'completed')
        c.execute('INSERT INTO recovery_records VALUES(?,?,?,?,?) ON CONFLICT(attempt_id) DO UPDATE SET action=excluded.action,status=excluded.status,detail=excluded.detail,updated_utc=excluded.updated_utc', (attempt_id, 'publication_committed', 'completed', 'Signed receipt and all declared hashes verified; filesystem/SQLite are separate commits.', now))
        fault('before_result_commit')
    store.close_attempt(attempt_id)
    return claims['result']


def _native_writers_stopped(recovery, owner):
    from .native_resources import NativeScratch
    if not (recovery.root / 'native-jobs').exists():return True
    count = 0
    for path in (recovery.root / 'native-jobs').glob('*.native.json'):
        count += 1
        if count > 256:return False
        value = NativeScratch.read(recovery, path.name.removesuffix('.native.json'))
        if value['controller'] == owner:
            if any(process_status(p) not in ('dead', 'reused') for p in value['writers']):return False
            with FileLease(recovery.root / 'leases' / (value['id'] + '.native-writer.lock')):pass
    return True


def reconcile(store, limit=50):
    if type(limit) is not int or not 1 <= limit <= 200:raise InferenceError('RECOVERY_LIMIT', 'Job reconciliation limit must be 1–200 attempts.')
    with closing(connect(store.path)) as c:
        rows = [dict(r) for r in c.execute("""SELECT a.* FROM job_attempts a JOIN jobs j USING(job_id)
            WHERE j.retired_utc IS NULL AND (a.state IN ('pending','preparing','processing') OR
            (a.state IN ('interrupted','canceled') AND a.error_code='SESSION_ENDED' AND a.publication_path IS NOT NULL
             AND NOT EXISTS(SELECT 1 FROM results r WHERE r.job_id=a.job_id)
             AND NOT EXISTS(SELECT 1 FROM recovery_records rr WHERE rr.attempt_id=a.attempt_id AND rr.action='legacy_publication_missing')))
            ORDER BY CASE WHEN a.state IN ('pending','preparing','processing') THEN 0 ELSE 1 END,a.started_utc LIMIT ?""", (limit,))]
    actions = []
    for row in rows:
        attempt = row['attempt_id']
        try:
            owner_status = process_status(json.loads(row['owner_json']))
            if owner_status == 'unknown':
                actions.append({'attempt_id': attempt, 'action': 'live_or_uncertain_owner_retained'});continue
            with FileLease(store.leases / (attempt + '.lock')):
                if owner_status == 'live' and not (row['publication_path'] and Path(row['publication_path']).exists()):
                    actions.append({'attempt_id': attempt, 'action': 'live_owner_retained'});continue
                recovery = RecoveryStore(Path(row['recovery_root'])) if row['recovery_root'] and Path(row['recovery_root']).exists() else None
                if recovery and not _native_writers_stopped(recovery, json.loads(row['owner_json'])):
                    actions.append({'attempt_id': attempt, 'action': 'live_native_writer_retained'});continue
                if recovery and row['ownership_attempt_id']:
                    ownership = recovery.read(row['ownership_attempt_id'])
                    if any(process_status(p) not in ('dead', 'reused') for p in ownership['writers']):
                        actions.append({'attempt_id': attempt, 'action': 'live_stage_writer_retained'});continue
                    with FileLease(recovery.root / 'leases' / (row['ownership_attempt_id'] + '.writer.lock')):pass
                if row['publication_path'] and Path(row['publication_path']).exists():
                    try:
                        commit(store, attempt)
                        actions.append({'attempt_id': attempt, 'action': 'verified_publication_restored'});continue
                    except (InferenceError, OSError, ValueError, KeyError) as exc:
                        store.terminal(attempt, 'interrupted', {'code': 'PUBLICATION_UNVERIFIED', 'message': str(exc)[:500] + ' Existing files were preserved; any retry uses a new attempt directory.'})
                        actions.append({'attempt_id': attempt, 'action': 'unverified_publication_retained', 'message': str(exc)[:300]})
                        continue
                if row['publication_path'] and not Path(Path(row['publication_path']).anchor).exists():
                    actions.append({'attempt_id': attempt, 'action': 'output_volume_unavailable_retained'});continue
                if row['state'] in ('interrupted','canceled'):
                    actions.append({'attempt_id': attempt, 'action': 'legacy_publication_missing', 'message': 'Known prior session-ended attempt has no publication; retained for explicit retry.'});continue
                if recovery and row['ownership_attempt_id']:
                    saved = recovery.read(row['ownership_attempt_id'])
                    if any(process_status(p) not in ('dead', 'reused') for p in saved['writers']):
                        actions.append({'attempt_id': attempt, 'action': 'live_stage_writer_retained'});continue
                    try:
                        minimum_age=recovery.retention()['minimum_age_hours']*3600
                        if (datetime.now(timezone.utc)-datetime.fromisoformat(saved['created_utc'])).total_seconds()>=minimum_age:
                            recovery.reclaim(row['ownership_attempt_id'])
                    except InferenceError as exc:
                        if exc.code == 'RESOURCE_IN_USE':raise
                        # Unknown external contents stay put; known dead owner
                        # can still be classified without deleting those files.
                store.terminal(attempt, 'interrupted', {'code': 'CONTROLLER_INTERRUPTED', 'message': 'Owning process ended before a verifiable publication. Retry is explicit and uses a new attempt/output directory.'})
                actions.append({'attempt_id': attempt, 'action': 'interrupted'})
        except (InferenceError, OSError, ValueError, KeyError) as exc:
            actions.append({'attempt_id': attempt, 'action': 'uncertain_retained', 'message': str(exc)[:300]})
        finally:
            if actions and actions[-1]['attempt_id'] == attempt:
                with transaction(store.path) as c:
                    c.execute('INSERT INTO recovery_records VALUES(?,?,?,?,?) ON CONFLICT(attempt_id) DO UPDATE SET action=excluded.action,status=excluded.status,detail=excluded.detail,updated_utc=excluded.updated_utc', (attempt, actions[-1]['action'], 'review' if 'retained' in actions[-1]['action'] else 'reconciled', actions[-1].get('message', 'No external file deletion; publication requires authenticated hashes.'), utc()))
    return {'schema_version': 1, 'attempts_examined': len(rows), 'actions': actions}
