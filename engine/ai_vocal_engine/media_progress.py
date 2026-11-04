"""FFmpeg's own media clock, read through an independent sidecar handle. No stdout parsing/log scraping."""
from contextlib import contextmanager
from pathlib import Path
import tempfile

from .native_progress import media_context, emit


@contextmanager
def observe(args):
    context=media_context()
    if context is None or not Path(args[0]).name.lower().startswith('ffmpeg'):
        yield args,lambda:None
        return
    stage,total,key=context
    with tempfile.TemporaryDirectory(prefix='avs-media-progress-') as folder:
        path=Path(folder)/'progress.txt';offset=0;pending=b'';values={}
        def poll():
            nonlocal offset,pending,values
            if not path.exists():return
            if path.stat().st_size>1048576:return
            with path.open('rb') as stream:
                stream.seek(offset);block=stream.read(16384);offset+=len(block)
            pending+=block
            while b'\n' in pending:
                line,pending=pending.split(b'\n',1)
                k,sep,v=line.strip().partition(b'=')
                if sep:values[k]=v
                if k==b'progress':
                    try:done=int(values.get(b'out_time_us',b'-1'))
                    except ValueError:done=-1
                    if done>=0:emit({'stage':stage,'completed_units':done,'total_units':total,'unit':'media_us','metric_key':key,'activity':stage.replace('_',' ')+' · FFmpeg media clock'})
                    values={}
            if len(pending)>4096:pending=b''
        yield [args[0],'-progress',str(path),'-stats_period','1','-nostats',*args[1:]],poll
