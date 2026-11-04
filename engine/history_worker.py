"""Offline durable history/recovery API; no inference imports or model downloads."""
import json
from pathlib import Path
import re
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ai_vocal_engine.job_store import JobStore
from ai_vocal_engine.database import recover_copy
from ai_vocal_engine.inference_backend import deny_network
from ai_vocal_engine.model_registry import InferenceError
from ai_vocal_engine.publication import reconcile
from ai_vocal_engine.stem_contract import unique_object
from ai_vocal_engine.wire import MAX_LINE,VERSION,encode_response,error_payload
sys.addaudithook(deny_network)


def main():
    sys.stdout.reconfigure(encoding='utf-8');sys.stderr.reconfigure(encoding='utf-8',errors='backslashreplace')
    store=None;last=0
    for raw in iter(lambda:sys.stdin.buffer.readline(MAX_LINE+1),b''):
        request_id='invalid';method=None
        try:
            if len(raw)>MAX_LINE or not raw.endswith(b'\n'):raise InferenceError('INVALID_REQUEST','History request exceeds its bound.')
            request=json.loads(raw,object_pairs_hook=unique_object,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Non-finite JSON')))
            if not isinstance(request,dict):raise InferenceError('INVALID_REQUEST','History request must be an object.')
            request_id=request.get('id')
            if not isinstance(request_id,str) or not re.fullmatch('[1-9][0-9]{0,127}',request_id):request_id='invalid';raise InferenceError('INVALID_REQUEST','Ordered v2 IDs required.')
            if request.get('protocol_version')!=VERSION or int(request_id)<=last:raise InferenceError('STALE_REQUEST','Ordered protocol v2 required.')
            last=int(request_id);method=request.get('method');p=request.get('params',{})
            if not isinstance(p,dict):raise InferenceError('INVALID_REQUEST','History parameters must be an object.')
            if method=='hello':result={'history_schema_version':1,'database_schema_version':4,'protocol_version':2,'offline':True}
            elif method=='shutdown':result={'stopped':True}
            elif method=='recover_database_copy':result=recover_copy(Path(p['backup']),Path(p['destination']),p.get('confirmed'))
            else:
                if store is None:store=JobStore()
                if method.startswith('batch_'):
                    from ai_vocal_engine.batch_queue import BatchQueue
                    queue=BatchQueue(store)
                    if method=='batch_page':result=queue.page(**p)
                    elif method=='batch_enqueue':result=queue.enqueue(p['parameters'],p['configuration'],p.get('batch_id'))
                    elif method=='batch_control':result=queue.control(p['intent'],p.get('owner_pid'))
                    elif method=='batch_claim':result=queue.claim(p['owner_pid'])
                    elif method=='batch_detach':result=queue.detach(p['owner_pid'])
                    elif method=='batch_item':result=queue.item(p['job_id'])
                    elif method=='batch_release':result=queue.release(p['job_id'],p['claim_token'],p.get('code'),p.get('message'))
                    elif method=='batch_edit':result=queue.edit(p['job_ids'],p['action'],p.get('direction'))
                    elif method=='batch_edit_pending':result=queue.edit_pending(p['action'])
                    elif method=='batch_recover':result=queue.recover()
                    elif method=='batch_apply':result=queue.apply(p['job_ids'],p['parameters'],p['configuration'])
                    elif method=='batch_preflight':result=queue.preflight(p['job_id'],p['claim_token'])
                    else:raise InferenceError('UNKNOWN_METHOD','Unknown batch operation.')
                elif method.startswith('ensemble_'):
                    from ai_vocal_engine.ensemble_admission import save_draft, list_drafts, read_draft, delete_draft, execute
                    if method == 'ensemble_save_draft':result=save_draft(store,p['ensemble_id'],p['job_ids'],p['target'],p['weights'])
                    elif method == 'ensemble_list':result=list_drafts(store)
                    elif method == 'ensemble_read_draft':result=read_draft(store,p['ensemble_id'])
                    elif method == 'ensemble_delete_draft':result=delete_draft(store,p['ensemble_id'],p.get('confirmed'))
                    else:result=execute()
                elif method in ('preset_save', 'preset_delete', 'preset_resolve'):
                    from ai_vocal_engine.studio_presets import save, delete, resolve
                    if method == 'preset_save':result=save(store,p['preset'])
                    elif method == 'preset_delete':result=delete(store,p['preset_id'],p.get('confirmed'))
                    else:result=resolve(store,p['preset_id'])
                elif method=='query_history':result=store.history(**p)
                elif method=='job_details':result=store.details(p['job_id'],p.get('attempt_offset',0))
                elif method=='mixer_save_project':
                    from ai_vocal_engine.mixer_projects import save
                    result=save(store,p['project'])
                elif method=='mixer_delete_project':
                    from ai_vocal_engine.mixer_projects import delete
                    result=delete(store,p['project_id'],p.get('confirmed'))
                elif method=='attempt_runtime':result=store.attempt_runtime(p['attempt_id'])
                elif method=='validate_result':result=store.validate_output(p['job_id'])
                elif method=='prepare_job':result=store.prepare(p)
                elif method=='prepare_retry':result=store.prepare({'retry_job_id':p['job_id']})
                elif method=='forget_history':result=store.forget(p['job_id'],p.get('confirmed'))
                elif method=='cancel_pending_job':result=store.cancel_pending(p['job_id'])
                elif method=='reconcile':
                    result=reconcile(store,p.get('limit',50));result['event_retention']=store.retain_events()
                elif method=='retain_events':result=store.retain_events(p.get('days'))
                elif method=='retention_settings':
                    from ai_vocal_engine.staging_recovery import RecoveryStore
                    from ai_vocal_engine.database import connect
                    from contextlib import closing
                    with closing(connect(store.path)) as c:
                        row=c.execute("SELECT value FROM settings WHERE key='history.terminal_event_days'").fetchone()
                    result={'owned_temporary':RecoveryStore().retention(),'terminal_event_days':int(row[0]) if row else 90}
                elif method=='configure_retention':
                    from ai_vocal_engine.staging_recovery import RecoveryStore
                    if type(p.get('terminal_event_days')) is not int or not 1<=p['terminal_event_days']<=3650:raise InferenceError('RETENTION_POLICY','Terminal event days must be 1–3650.')
                    result={'owned_temporary':RecoveryStore().retention(p['owned_temporary']),**store.configure_event_retention(p['terminal_event_days'])}
                elif method=='retire_database_registration':result=store.registry.retire(Path(p['database']),p.get('confirmed'),p.get('release_unavailable',False))
                else:raise InferenceError('UNKNOWN_METHOD','Unknown durable history operation.')
            response={'protocol_version':VERSION,'id':request_id,'type':'result','payload':result}
        except Exception as exc:
            response={'protocol_version':VERSION,'id':request_id,'type':'error','payload':error_payload(getattr(exc,'code','DATABASE_ERROR' if isinstance(exc,sqlite3.Error) else 'HISTORY_ERROR'),str(exc))}
        sys.stdout.write(encode_response(response));sys.stdout.flush()
        if method=='shutdown' or len(raw)>MAX_LINE or not raw.endswith(b'\n'):return 0
    return 0


if __name__=='__main__':raise SystemExit(main())
