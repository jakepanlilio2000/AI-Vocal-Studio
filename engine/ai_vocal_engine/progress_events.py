"""Additive status snapshots. Monotonic work clocks, bounded replay, independent health; no terminal authority."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import math
import os
import json
import time
import uuid


def utc():return datetime.now(timezone.utc).isoformat()


class ProgressTracker:
    def __init__(self, operation_id, job_id, attempt_id, session_id, model_id, revision_id, requested_backend, clock=time.monotonic, operation_kind="processing"):
        self.clock=clock;self.started=clock();self.entered=self.started;self.meaningful=self.started;self.last_write=0
        self.native_expected=False;self.sequence=0;self.stage='starting';self.metric=None;self.completed=None;self.total=None;self.unit=None
        self.samples=deque(maxlen=12);self.events=deque(maxlen=16);self.metrics={};self.actual=None;self.activity='Preparing operation'
        self.last_meaningful_utc=utc();self.stage_utc=self.last_meaningful_utc;self.warning=None
        self.identity=dict(event_schema_version=1,operation_id=operation_id,job_id=job_id,attempt_id=attempt_id,
                           worker_session_id=session_id,model_id=model_id,revision_id=revision_id,requested_backend=requested_backend,operation_kind=operation_kind,operation_started_utc=utc())
        self.thresholds={'default':(45,900),'loading_model':(60,900),'separating':(90,1800),'separating_directml':(120,1800)}
        try:
            custom=json.loads(os.environ.get('AVS_PROGRESS_THRESHOLDS_JSON','{}'))
            if not isinstance(custom,dict) or len(custom)>32:raise ValueError()
            for k,v in custom.items():
                if not isinstance(k,str) or len(k)>80 or not isinstance(v,list) or len(v)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) for x in v) or not 1<=v[0]<v[1]<=7200:raise ValueError()
                self.thresholds[k]=tuple(v)
        except (ValueError,TypeError):self.warning='INVALID_PROGRESS_THRESHOLDS'
        self.update({'stage':'starting'},force=True)

    def update(self,payload,backend=None,force=False):
        now=self.clock();stage=str(payload.get('stage',self.stage))[:80]
        completed=payload.get('completed_units',payload.get('processed_frames',payload.get('completed_bytes')))
        total=payload.get('total_units',payload.get('input_frames',payload.get('total_bytes')))
        unit=payload.get('unit','frames' if 'processed_frames' in payload else 'bytes' if 'completed_bytes' in payload else None)
        valid=lambda x:type(x) in (int,float) and math.isfinite(x) and 0<=x<=2**53
        if not valid(completed):completed=None
        if not valid(total) or total==0 or completed is not None and completed>total:total=None
        if unit is not None:unit=str(unit)[:32]
        metric=(str(payload.get('metric_key',stage))[:96],unit,total)
        if metric==self.metric and completed is not None and self.completed is not None and completed<self.completed:return False
        changed=stage!=self.stage or metric!=self.metric
        advanced=completed is not None and (metric!=self.metric or self.completed is None or completed>self.completed)
        if not force and not changed and now-self.last_write<.25 and completed!=total:return False
        if metric!=self.metric:self.samples.clear()
        if advanced:self.samples.append((now,completed))
        if changed or advanced:self.meaningful=now;self.last_meaningful_utc=utc()
        if stage!=self.stage:self.entered=now;self.stage_utc=utc()
        self.native_expected=payload.get('native_work_expected',self.native_expected or stage.startswith('separating'))
        self.stage=stage;self.metric=metric;self.completed=completed;self.total=total;self.unit=unit
        self.activity=str(payload.get('activity',stage.replace('_',' ')))[:240]
        if 'actual_backend' in payload:self.actual=payload['actual_backend'] if payload['actual_backend'] in ('cpu','directml','cuda') else None
        elif stage=='fallback_cpu':self.actual=None
        elif backend in ('cpu','directml','cuda'):self.actual=backend
        self.sequence+=1;self.last_write=now
        self.events.append(dict(sequence=self.sequence,timestamp_utc=utc(),stage=stage,activity=self.activity,
            completed_units=completed,total_units=total,unit=unit,metric_id=metric[0],actual_backend=self.actual))
        if completed is not None:
            if metric[0] not in self.metrics and len(self.metrics)>=16:self.metrics.pop(next(iter(self.metrics)))
            self.metrics[metric[0]]=deepcopy(self.events[-1])
        return True

    def snapshot(self,state,health=None,error=None):
        now=self.clock();health=dict(health or {});health["native_work_expected"]=bool(self.native_expected);quiet=max(0,now-self.meaningful)
        slow,stall=self.thresholds.get("separating_directml" if self.stage=="separating" and self.actual=="directml" else self.stage,self.thresholds['default'])
        terminal={'completed':'Completed','failed':'Failed','cancelled':'Canceled','canceled':'Canceled'}
        category=terminal.get(state)
        if state=="completed" and self.identity["operation_kind"]=="load_model":category="Model ready · job not completed"
        if category is None:
            if self.native_expected and health.get('process_alive') is False:category='Worker disconnected'
            elif self.stage in ('waiting_resources','preparing_resources','waiting'):category='Waiting'
            elif quiet>=stall:category='Potentially stalled'
            elif quiet>=slow:category='Slow but responsive' if not self.native_expected or (health.get('native_heartbeat_age_seconds') if health.get('native_heartbeat_age_seconds') is not None else 1e9)<5 or health.get('cpu_activity_age_seconds',1e9)<10 else 'Potentially stalled'
            else:category='Active'
        eta=None;rate=None
        if len(self.samples)>=4 and self.total is not None:
            elapsed=self.samples[-1][0]-self.samples[0][0];work=self.samples[-1][1]-self.samples[0][1]
            if elapsed>=2 and work>0 and quiet<10:
                rate=work/elapsed;eta=max(0,(self.total-(self.completed or 0))/rate)
        pct=100*self.completed/self.total if self.completed is not None and self.total else None
        result={**self.identity,'sequence':self.sequence,'timestamp_utc':utc(),'stage':self.stage,
            'stage_status':state,'activity':self.activity,'metric_id':self.metric[0] if self.metric else None,
            'completed_units':self.completed,'total_units':self.total,'unit':self.unit,'stage_percent':pct,
            'overall_percent':None,'elapsed_stage_seconds':max(0,now-self.entered),'elapsed_seconds':max(0,now-self.started),
            'stage_entered_utc':self.stage_utc,'last_meaningful_progress_utc':self.last_meaningful_utc,
            'last_measurable_work_utc':max((e for e in self.metrics.values() if (e.get('completed_units') or 0)>0),key=lambda e:e['sequence'],default={}).get('timestamp_utc'),
            'seconds_since_meaningful_progress':quiet,'controller_heartbeat_utc':utc(),'last_control_utc':utc(),
            'actual_backend':self.actual,'health_state':category,'health':deepcopy(health),
            'eta_seconds':eta,'units_per_second':rate,'eta_scope':'current metric only',
            'eta_status':'Estimate' if eta is not None else 'Calculating…' if self.total else 'Unknown',
            'warning_codes':[self.warning] if self.warning else ['NO_MEASURABLE_PROGRESS'] if category=='Potentially stalled' else [],
            'terminal_identity':self.identity['attempt_id'] or self.identity['operation_id'] if state in terminal else None,
            'error_code':error.get('code') if isinstance(error,dict) else None,
            'metric_summaries':list(self.metrics.values()),'events':list(self.events),'oldest_sequence':self.events[0]['sequence'] if self.events else self.sequence,
            'retention_limit':16}

        # Budget the escaped representation used by protocol v2, leaving room for the outer status/error envelope.
        result['details_truncated']=False
        while len(json.dumps(result,ensure_ascii=True,allow_nan=False).encode('utf-8'))>32768:
            if result['events']:result['events'].pop(0)
            elif result['metric_summaries']:result['metric_summaries'].pop(0)
            else:break
            result['details_truncated']=True
        result['oldest_sequence']=result['events'][0]['sequence'] if result['events'] else self.sequence
        return result
