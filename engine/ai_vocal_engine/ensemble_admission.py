"""Persist reviewed component proposals only. No ensemble execution/publication strategy is admitted."""
from contextlib import ExitStack, closing
import json
import math
import uuid

from .database import connect, transaction
from .job_store import identity
from .model_registry import InferenceError, manifest
from .ownership import utc
from .staging_recovery import canonical

PREFIX = 'studio.ensemble.'


def compatibility(store, job_ids, target):
    if not isinstance(job_ids, list) or len(job_ids) != 2 or len(set(job_ids)) != 2 or target != 'vocals':
        raise InferenceError('ENSEMBLE_COMPONENTS', 'Select distinct retained MDX and UMX results for the common vocals target. Other targets are unqualified.')
    components=[];source=None;frames=None;families=set()
    for job_id in job_ids:
        identity(job_id);job=store.get_job(job_id)
        if job['state'] != 'completed' or job['retired_utc']:raise InferenceError('ENSEMBLE_RESULT', 'Both components must be retained completed results; no model is silently rerun.')
        proof=store.validate_output(job_id)
        if not proof['valid']:raise InferenceError('ENSEMBLE_CORRUPT', 'Restore the exact signed component outputs before saving a proposal.')
        result=proof['result'];model=manifest(job['model_id'], job['revision_id']);families.add(model['family'])
        s=job['spec'];fingerprint=(s['source']['sha256'],s['options']['stream_index'],s['options']['allow_media_containers'],s['options']['downmix_multichannel'])
        stem=result['stems'].get(target)
        if stem is None or stem['sample_rate'] != 44100 or stem['channels'] != 2 or stem['frames'] != result['input']['normalized']['frames']:
            raise InferenceError('ENSEMBLE_ALIGNMENT', 'Exact normalized stereo frame-zero stem timing is required; no auto-offset or resampling is inferred.')
        if source is not None and (fingerprint != source or frames != stem['frames']):raise InferenceError('ENSEMBLE_SOURCE', 'Same source SHA256/stream/channel policy and exact frame count are required. Length alone is insufficient.')
        source=fingerprint;frames=stem['frames']
        components.append({'job_id':job_id,'result_id':result['durable_attempt_id'],'model':s['model'],
            'adapter_id':model['adapter_id'],'adapter_version':model['adapter_version'],'processing_settings':result['processing_settings'],
            'backend':result['effective_device'],'stem':stem})
    if families != {'mdx_net','open_unmix'}:raise InferenceError('ENSEMBLE_SEMANTICS', 'Only the reviewed MDX residual-vocals / UMX direct-vocals pairing is a candidate; equivalence and a benefit are not established.')
    return {'components':components,'source_sha256':source[0],'stream_index':source[1],'allow_media_containers':source[2],
            'downmix_multichannel':source[3],'frames':frames,'sample_rate':44100,'channels':2,
            'alignment_policy':'exact-source-stream-frame-zero-v1','sequential_components':True,
            'admission':'proposal-only','processing_enabled':False,
            'blockers':['No qualified real-audio combination strategy or quality improvement evidence.',
                        'MDX vocals are compensated-mixture residual; UMX vocals use direct Wiener reconstruction.',
                        'Phase/polarity/gain behavior requires evaluation before publication and durable ensemble execution.']}


def save_draft(store, ensemble_id, job_ids, target, weights):
    identity(ensemble_id)
    if not isinstance(weights,list) or len(weights)!=2 or any(type(w) not in (int,float) or not math.isfinite(w) or not 0<=w<=1 for w in weights) or abs(sum(weights)-1)>1e-9:
        raise InferenceError('ENSEMBLE_WEIGHTS','Two finite nonnegative weights summing to one are required even for proposals.')
    plan=compatibility(store,job_ids,target)
    plan.update(schema_version=1,ensemble_id=ensemble_id,target=target,weights=weights,created_utc=utc(),
                combination_policy='weighted-time-domain-v1-unqualified',export_format='wav',
                resource_budget={'maximum_active_components':1,'maximum_duration_seconds':1800,'normalized_pcm_bytes':plan['frames']*8*2,
                                 'minimum_free_reserve_bytes':268435456,'runtime_memory_admission':'existing measured per-model admission; not checkpoint file size'})
    if len(canonical(plan))>32768:raise InferenceError('ENSEMBLE_METADATA','Proposal exceeds the metadata bound.')
    with ExitStack() as stack:
        for model in sorted((c['model'] for c in plan['components']),key=lambda m:(m['model_id'],m['revision_id'])):stack.enter_context(store.reference_gate(model))
        stack.enter_context(store.registry.admission());c=stack.enter_context(transaction(store.path))
        if c.execute('SELECT 1 FROM settings WHERE key=?',(PREFIX+ensemble_id,)).fetchone() or c.execute("SELECT 1 FROM model_references WHERE owner_type='ensemble' AND owner_id=?",(ensemble_id,)).fetchone():
            raise InferenceError('ENSEMBLE_IMMUTABLE','Proposal UUID is immutable; use a new UUID, never replace or resurrect it.')
        if c.execute("SELECT count(*) FROM settings WHERE key LIKE 'studio.ensemble.%'").fetchone()[0]>=100:raise InferenceError('ENSEMBLE_LIMIT','Delete an unused proposal before exceeding 100.')
        for component in plan['components']:
            current=store._job(c,component['job_id'])
            if current['retired_utc'] or current['state']!='completed':raise InferenceError('ENSEMBLE_RESULT','A component was released before proposal admission.')
            store._reference(c,'ensemble',ensemble_id,component['model'],result_id=component['result_id'])
        c.execute('INSERT INTO settings(key,value) VALUES(?,?)',(PREFIX+ensemble_id,canonical(plan).decode()))
    return {'plan':plan,'reference_protected':True,'processing_enabled':False}


def list_drafts(store):
    with closing(connect(store.path)) as c:
        plans=[]
        for row in c.execute("SELECT value FROM settings WHERE key LIKE 'studio.ensemble.%' ORDER BY json_extract(value,'$.created_utc') DESC LIMIT 100"):
            plan=json.loads(row[0]);identity(plan.get('ensemble_id'))
            if plan.get('schema_version')!=1 or plan.get('target')!='vocals' or plan.get('processing_enabled') is not False or not isinstance(plan.get('created_utc'),str) or len(plan['created_utc'])>64:
                raise InferenceError('ENSEMBLE_FORMAT','Unsupported proposal metadata retained for compatible recovery.')
            plans.append({k:plan[k] for k in ('ensemble_id','target','created_utc','processing_enabled')})
        return {'plans':plans}


def read_draft(store,ensemble_id):
    identity(ensemble_id)
    with closing(connect(store.path)) as c:row=c.execute('SELECT value FROM settings WHERE key=?',(PREFIX+ensemble_id,)).fetchone()
    if row is None:raise InferenceError('ENSEMBLE_MISSING','Proposal metadata is unavailable.')
    plan=json.loads(row[0])
    if plan.get('schema_version')!=1 or len(canonical(plan))>32768:raise InferenceError('ENSEMBLE_FORMAT','Unsupported or oversized proposal retained for compatible recovery.')
    return {'plan':plan}


def delete_draft(store,ensemble_id,confirmed):
    identity(ensemble_id)
    if confirmed is not True:raise InferenceError('CONFIRM_REQUIRED','Confirm proposal deletion and reference release; component audio remains.')
    with closing(connect(store.path)) as c:row=c.execute('SELECT value FROM settings WHERE key=?',(PREFIX+ensemble_id,)).fetchone()
    if row is None:raise InferenceError('ENSEMBLE_MISSING','Proposal metadata is missing; no reference was silently released.')
    plan=json.loads(row[0])
    if plan.get('schema_version')!=1:raise InferenceError('ENSEMBLE_FORMAT','Future proposal metadata retained for compatible recovery.')
    with ExitStack() as stack:
        for model in sorted((x['model'] for x in plan['components']),key=lambda m:(m['model_id'],m['revision_id'])):stack.enter_context(store.reference_gate(model))
        c=stack.enter_context(transaction(store.path))
        c.execute("UPDATE model_references SET protected=0,released_utc=?,release_reason=? WHERE owner_type='ensemble' AND owner_id=?",(utc(),'Explicit unqualified proposal deletion; component audio retained',ensemble_id))
        c.execute('DELETE FROM settings WHERE key=?',(PREFIX+ensemble_id,))
    return {'deleted':True,'audio_preserved':True}


def execute(*args,**kwargs):
    raise InferenceError('ENSEMBLE_UNQUALIFIED','No strategy is admitted for processing, batch execution or signed publication. Existing component results are retained; no false ensemble success.')
