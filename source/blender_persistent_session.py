from code_assets import code_asset
"""Start once, then reuse the owned Blender JSON authoring window."""
import csv
import json
import subprocess
import sys
from pathlib import Path
import time

from blender_command_queue import submit
from blender_live_session import active_sessions,launch,LiveSessionOpen
from blender_recovery import recovery_file


def blender_pids():
    result=subprocess.run(['tasklist','/FI','IMAGENAME eq blender.exe','/FO','CSV','/NH'],
        capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=True)
    # tasklist writes the Windows code page even when Python uses -X utf8.
    output=result.stdout.decode('mbcs' if sys.platform=='win32' else 'utf-8',errors='replace')
    return [int(row[1]) for row in csv.reader(output.splitlines()) if len(row)>1 and row[0].lower()=='blender.exe']


def connect(workspace,executable):
    workspace=Path(workspace).resolve();root=workspace/'models'/'_live-session'
    sessions=active_sessions(workspace)
    if sessions:
        session=sessions[-1]
        if Path(session['directory']).resolve()!=root or session['ownership']!='verified':raise LiveSessionOpen(session)
        ready=root/'runtime-ready.json'
        if not ready.is_file() or json.loads(ready.read_text()).get('pid')!=session['pid']:
            raise ValueError('Existing Blender session has no command-channel receipt; no duplicate started')
        value=json.loads(ready.read_text(encoding='utf-8'))
        import hashlib
        implementation=hashlib.sha256(code_asset('blender_scene_runtime.py').read_bytes()).hexdigest()
        if value.get('protocol')!=1 or value.get('implementation_sha256')!=implementation:raise ValueError('原Blender运行协议/实现已过期；保留原窗口与检查点，不能伪称热载成功。')
        return root,session
    others=blender_pids()
    if others:raise ValueError('Other Blender work is open; cannot safely attach or start a second window: '+str(others))
    root.mkdir(parents=True,exist_ok=True)
    script=code_asset('blender_scene_runtime.py')
    recovery=recovery_file(root)
    command=[str(executable),'--disable-autoexec','--window-maximized']
    command.extend([recovery['blend']] if recovery else ['--factory-startup'])
    command.extend(['--python',str(script),'--',str(root)])
    with (root/'blender.log').open('ab') as log:
        process=launch(command,workspace,root,visible=True,stdout=log,scene_file=recovery['blend'] if recovery else None)
    return root,dict(pid=process.pid,directory=str(root),new=True)


def wait(root,identity,timeout=180):
    path=Path(root)/'receipts'/(identity+'.json');started=time.monotonic()
    while time.monotonic()-started<timeout:
        if path.is_file():
            try:value=json.loads(path.read_text(encoding='utf-8'))
            except (OSError,ValueError):value={}
            if value.get('status') in ('completed','failed'):return value
        time.sleep(.15)
    raise TimeoutError('Command has no confirmed completion; inspect original receipt, do not resubmit under another ID: '+identity)


__all__=['connect','submit','wait']
