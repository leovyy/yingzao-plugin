"""Shared durable admission, including remote jobs awaiting return, across runs."""
import os,time
from production_store import _process_state

# Old clients may still call the concurrency endpoint. It now sets image slots.
def configure(app,value):
    from image_concurrency import configure as set_images
    set_images(app.store,0 if value in (None,'auto') else value)
    return snapshot(app)


def snapshot(app):
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS workflow_admission(key TEXT PRIMARY KEY,pid INTEGER,stamp TEXT,at REAL)')
        active=[dict(key=k,started_at=at) for k,at in db.execute('SELECT key,at FROM workflow_admission')]
    return dict(max_active=None,selection='unlimited',active=len(active),active_steps=active,queue_limit=None,scope='workflows_and_configured_jobs',policy='independent_tasks_concurrent_same_project_serial')


def acquire(app,key,limit=None):
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS workflow_admission(key TEXT PRIMARY KEY,pid INTEGER,stamp TEXT,at REAL)')
        db.execute('BEGIN IMMEDIATE')
        for name,pid,stamp in db.execute('SELECT key,pid,stamp FROM workflow_admission').fetchall():
            alive,current=_process_state(pid)
            if alive is False or (alive is True and current is not None and stamp not in (None,'None') and str(current)!=stamp):db.execute('DELETE FROM workflow_admission WHERE key=?',(name,))
        if db.execute('SELECT 1 FROM workflow_admission WHERE key=?',(key,)).fetchone():return True
        alive,stamp=_process_state(os.getpid())
        db.execute('INSERT INTO workflow_admission VALUES(?,?,?,?)',(key,os.getpid(),str(stamp),time.time()))
    return True


def release(app,key):
    with app.connection() as db:db.execute('DELETE FROM workflow_admission WHERE key=?',(key,))


def require_delegation(app,key,pid,operation_id):
    """Only the running generate node may delegate its existing permit."""
    import json
    try:run_id,node_id=key.split(':',1)
    except (AttributeError,ValueError):raise ValueError('父工作流执行许可无效。') from None
    with app.connection() as db:
        permit=db.execute('SELECT 1 FROM workflow_admission WHERE key=?',(key,)).fetchone()
        row=db.execute('SELECT document FROM workflow_runs WHERE id=?',(run_id,)).fetchone()
    run=json.loads(row[0]) if row else {}
    node=next((n for n in run.get('plan',{}).get('nodes',[]) if n['id']==node_id),{})
    if (not permit or run.get('status')!='running' or node.get('project_id')!=pid or node.get('unit')!='generate'
            or run.get('nodes',{}).get(node_id,{}).get('status') not in ('running','waiting') or operation_id!=run_id+'-'+node_id):
        raise ValueError('父工作流执行许可与当前任务不匹配，未派发。')
