"""Read only actual owned Blender scene receipts and saved render candidates."""
import hashlib,json
from pathlib import Path
from blender_recovery import process_status
from blender_command_queue import bounded_path


def snapshot(store,pid):
    from blender_live_session import active_sessions
    root=store.directory(pid)/'models'/'_live-session'
    if not (root/'live-state.json').is_file():return None
    value=json.loads((root/'live-state.json').read_text(encoding='utf-8'))
    sessions=active_sessions(store.directory(pid));owned=next((r for r in sessions if Path(r['directory']).resolve()==root.resolve()),None)
    rows=[]
    for path in sorted((root/'receipts').glob('*.json')):
        try:rows.append(json.loads(path.read_text(encoding='utf-8')))
        except (OSError,ValueError):pass
    active=[r for r in rows if r.get('status')=='running'];failed=[r for r in rows if r.get('status')=='failed']
    completed=[r for r in rows if r.get('status')=='completed']
    known={r.get('id') for r in rows};queued=[p.stem for p in (root/'commands').glob('*.json') if p.stem not in known]
    images=[]
    for row in completed:
        if row.get('kind')!='preview' or not row.get('output_file'):continue
        try:
            path=bounded_path(root,row['output_file'])
            if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==row.get('output_sha256'):images.append(path)
        except (OSError,ValueError):pass
    images=sorted(set(images),key=lambda p:p.stat().st_mtime_ns)
    latest=images[-1] if images else None;events=value.get('events',[])
    blocked=root/'blocked-command.json'
    try:blocked_id=json.loads(blocked.read_text(encoding='utf-8')).get('id') if blocked.is_file() else None
    except (OSError,ValueError):blocked_id=None
    current_failures=[r for r in failed if r.get('id')==blocked_id] if blocked.is_file() else []
    return dict(status=process_status(owned,active,queued,current_failures,value.get('status')),
        pid=owned.get('pid') if owned else None,stage=value.get('stage'),last_event_at=value.get('at'),
        started_at=events[0]['at'] if events else None,objects=events[-1].get('objects') if events else None,
        mesh_vertices=events[-1].get('mesh_vertices') if events else None,completed_commands=len(completed),
        failed_commands=len(failed),active_commands=[r['id'] for r in active],events=events[-12:],
        queued_commands=len(queued),
        latest_saved_preview=str(latest) if latest else None,preview_saved_at=latest.stat().st_mtime if latest else None,
        folder=str(root),reference_consumption=str(root/'reference-consumption.json'),
        review_status='unreviewed_candidate',source='actual Blender timer and JSON command receipts')


def media(core,project):
    try:value=snapshot(core.store,project['id'])
    except (OSError,ValueError,KeyError):return []
    if not value or not value.get('latest_saved_preview'):return []
    path=Path(value['latest_saved_preview'])
    return [dict(id=project['id']+':live-model',kind='model_progress',name='Blender真实制作 · 尚未审查候选',
        preview_file=core.register_file(path),accepted=False,live_model=value,
        notes=['图像是最近实际渲染的候选；仅正在执行的命令标为执行中。','不是游戏内验收，也不是高保真自动重建。'])]
