"""Bounded, idempotent local JSON commands for an owned Blender session.

No sockets, executable snippets, arbitrary paths, or Blender installation changes.
The same queue survives authoring batches and keeps a single visible window alive.
"""
import hashlib
import json
import re
from pathlib import Path

SCHEMA=1
KINDS={'import_model','mesh','material','rig','preview','checkpoint','inspect','export_native','play_action','native_actions','texture_capture','texture_project','texture_bake'}


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()


def bounded_path(root,value):
    if not isinstance(value,str) or not value or '\\' in value:
        raise ValueError('Queue paths must be relative forward-slash paths')
    path=(Path(root)/value).resolve()
    if Path(value).is_absolute() or not path.is_relative_to(Path(root).resolve()):
        raise ValueError('Queue file leaves owned session')
    return path


def validate(command):
    if not isinstance(command,dict) or set(command)!={'schema','id','kind','data','sha256'}:
        raise ValueError('Invalid command fields')
    if command['schema']!=SCHEMA or not re.fullmatch('[a-zA-Z0-9_-]{1,80}',str(command['id'])):
        raise ValueError('Invalid command identity')
    if command['kind'] not in KINDS or not isinstance(command['data'],dict):
        raise ValueError('Unsupported command')
    raw={k:v for k,v in command.items() if k!='sha256'}
    if hashlib.sha256(canonical(raw)).hexdigest()!=command['sha256']:
        raise ValueError('Command changed after submission')
    if len(canonical(command))>20*1024*1024:raise ValueError('Command too large')
    return command


def submit(root,identity,kind,data):
    root=Path(root);raw=dict(schema=SCHEMA,id=identity,kind=kind,data=data)
    command=dict(raw,sha256=hashlib.sha256(canonical(raw)).hexdigest());validate(command)
    queue=root/'commands';queue.mkdir(parents=True,exist_ok=True)
    target=queue/(identity+'.json')
    if target.exists():
        if target.read_bytes()!=canonical(command):raise ValueError('Command ID reused with different input')
        return command
    temporary=queue/(identity+'.tmp');temporary.write_bytes(canonical(command));temporary.replace(target)
    return command


def pending(root,verified=None):
    """Cache only completed immutable inputs, invalidated by either file stamp.

    The caller owns the process-local cache. A running/failed record is never
    treated as pending, and changed files still traverse the full hash checks.
    """
    root=Path(root)
    for path in sorted((root/'commands').glob('*.json')):
        result=root/'receipts'/(path.stem+'.json')
        def stamp(file):
            stat=file.stat();return stat.st_mtime_ns,stat.st_size,stat.st_ino
        pair=(stamp(path),stamp(result) if result.is_file() else None)
        if verified is not None and verified.get(path.name)==pair:continue
        if path.stat().st_size>20*1024*1024:raise ValueError('Command too large')
        command=validate(json.loads(path.read_text(encoding='utf-8')))
        if path.stem!=command['id']:raise ValueError('Command filename identity mismatch')
        if result.exists():
            prior=json.loads(result.read_text(encoding='utf-8'))
            if prior.get('sha256')!=command['sha256']:raise ValueError('Receipt input mismatch')
            if prior.get('status')=='running':
                # A process interruption after dispatch is uncertain. Never
                # repeat partially-applied geometry or export automatically.
                raise ValueError('Interrupted command needs reconciliation: '+command['id'])
            if prior.get('status')=='completed' and verified is not None:verified[path.name]=pair
            continue
        yield command


def acknowledge_failure(root,identity):
    """Resume later steps only; never replay or relabel a failed command."""
    root=Path(root);blocked=root/'blocked-command.json'
    value=json.loads(blocked.read_text(encoding='utf-8'))
    prior=json.loads((root/'receipts'/(identity+'.json')).read_text(encoding='utf-8'))
    if value.get('id')!=identity or prior.get('status')!='failed' or value.get('sha256')!=prior.get('sha256'):
        raise ValueError('Failure acknowledgement does not match original receipt')
    target=root/'failure-acknowledgements';target.mkdir(exist_ok=True)
    (target/(identity+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    blocked.unlink()
    return prior


def receipt(root,command,status,**fields):
    folder=Path(root)/'receipts';folder.mkdir(parents=True,exist_ok=True)
    target=folder/(command['id']+'.json');temporary=target.with_suffix('.tmp')
    if target.exists() and 'started' not in fields:
        prior=json.loads(target.read_text(encoding='utf-8'))
        if prior.get('sha256')!=command['sha256']:raise ValueError('Receipt input mismatch')
        if 'started' in prior:fields['started']=prior['started']
    value=dict(id=command['id'],sha256=command['sha256'],kind=command['kind'],status=status,**fields)
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target)
    return value
