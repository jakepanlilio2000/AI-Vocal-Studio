"""Thread-local instrumentation bridge; absent outside native work. No model/audio algorithm changes."""
from contextlib import contextmanager
from threading import local
import time
import uuid

_state=local()


@contextmanager
def reporting(callback):
    old=getattr(_state,'callback',None);_state.callback=callback
    try:yield
    finally:_state.callback=old


def available():return getattr(_state,'callback',None) is not None


def emit(payload):
    callback=getattr(_state,'callback',None)
    if callback:callback(payload)


@contextmanager
def media_operation(stage,total_us=None):
    old=getattr(_state,'media',None);_state.media=(stage,total_us,uuid.uuid4().hex)
    emit({'stage':stage,'completed_units':0,'total_units':total_us,'unit':'media_us','metric_key':_state.media[2]})
    try:yield
    finally:_state.media=old


def media_context():return getattr(_state,'media',None) if available() else None


@contextmanager
def mdx_iterations():
    # Scope the pinned library's existing iterator; count only after its loop body returns.
    import importlib
    module=importlib.import_module('audio_separator.separator.architectures.mdx_separator')
    original=module.tqdm;passes=0
    def measured(iterable,*args,**kwargs):
        nonlocal passes
        passes+=1;key='mdx-pass-'+str(passes);total=len(iterable);done=0
        emit({'stage':'separating','completed_units':0,'total_units':total,'unit':'segments','metric_key':key})
        for value in original(iterable,*args,**kwargs):
            yield value
            done+=1;emit({'stage':'separating','completed_units':done,'total_units':total,'unit':'segments','metric_key':key})
    module.tqdm=measured
    try:yield
    finally:module.tqdm=original
