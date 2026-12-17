"""One owned Blender authoring window per project; never close user work."""
from contextlib import contextmanager
import json,os,subprocess,time
from pathlib import Path
from production_store import _process_state

class LiveSessionOpen(ValueError):
    def __init__(self,session):
        self.session=session
        super().__init__('本任务已有 Blender 制作窗口（PID '+str(session['pid'])+'）；未重复启动，也未覆盖其未保存内容。原目录：'+session['directory'])

def active_sessions(workspace):
    workspace=Path(workspace).resolve();rows=[];seen=set()
    paths=[workspace/'model-live-session.json',*(workspace/'models').rglob('local-process.json')]
    for path in paths:
        if not path.is_file() or path.stat().st_size>32768:continue
        try:value=json.loads(path.read_text(encoding='utf-8'))
        except (OSError,ValueError):continue
        if not (value.get('live') is True or value.get('visible') is True):continue
        pid=value.get('pid')
        if pid in seen:continue
        alive,stamp=_process_state(pid)
        if alive is False:continue
        expected=value.get('started')
        if expected is not None and stamp is not None and expected!=stamp:continue
        # Legacy receipts predate session identity. Exclude a recycled Windows PID.
        if expected is None and os.name=='nt' and isinstance(stamp,int):
            if stamp/10_000_000-11644473600>path.stat().st_mtime+2:continue
        directory=Path(value.get('directory',str(path.parent))).resolve()
        if not directory.is_relative_to(workspace/'models'):continue
        rows.append(dict(pid=pid,started=stamp,directory=str(directory),live=True,
            ownership='verified' if alive is True and stamp is not None else 'unknown',
            source=str(path),scene_file=value.get('scene_file')))
        seen.add(pid)
    return rows

@contextmanager
def startup_lock(workspace):
    workspace=Path(workspace);workspace.mkdir(parents=True,exist_ok=True)
    with (workspace/'model-live-session.lock').open('a+b') as stream:
        stream.seek(0)
        if not stream.read(1):stream.write(b'0');stream.flush()
        stream.seek(0)
        if os.name=='nt':
            import msvcrt
            try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise ValueError('本任务正在启动 Blender；未重复启动。') from None
        else:
            import fcntl
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream,fcntl.LOCK_UN)

def ensure_available(workspace):
    rows=active_sessions(workspace)
    if rows:raise LiveSessionOpen(rows[-1])

def launch(command,workspace,directory,*,visible,stdout,cwd=None,scene_file=None):
    workspace=Path(workspace).resolve();directory=Path(directory).resolve()
    if not directory.is_relative_to(workspace/'models'):raise ValueError('Blender输出目录不在当前任务中。')
    with startup_lock(workspace):
        if visible:ensure_available(workspace)
        from code_assets import blender_argv
        process=subprocess.Popen(blender_argv(command),cwd=cwd,stdout=stdout,stderr=subprocess.STDOUT,
            creationflags=0 if visible else getattr(subprocess,'CREATE_NO_WINDOW',0))
        _,stamp=_process_state(process.pid)
        value=dict(pid=process.pid,started=stamp,command=command,live=visible,visible=visible,
            directory=str(directory),scene_file=scene_file,registered_at=time.time())
        (directory/'local-process.json').write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
        if visible:
            target=workspace/'model-live-session.json';temporary=target.with_suffix('.tmp')
            temporary.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');temporary.replace(target)
        return process
