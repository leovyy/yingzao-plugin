"""Cross-process image dispatch slots in the project store's SQLite transaction."""
import os
import sys
from functools import lru_cache


@lru_cache(maxsize=1)
def hardware():
    cpus = os.cpu_count()
    memory = None
    try:
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes
            class MemoryStatus(ctypes.Structure):
                _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD)] + [
                    (name, ctypes.c_ulonglong) for name in
                    ('physical', 'available', 'page', 'available_page', 'virtual', 'available_virtual', 'extended')]
            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                memory = status.physical
        elif hasattr(os, 'sysconf'):
            memory = os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    except (OSError, AttributeError, ValueError):
        pass
    gib = round(memory / (1024 ** 3), 1) if memory and memory > 0 else None
    recommended = max(1, min(8, (cpus or 4) // 2, int((gib or 8) // 4)))
    return dict(logical_cpus=cpus, memory_gib=gib, recommended=recommended)


def settings(db):
    table = db.execute("SELECT 1 FROM sqlite_master WHERE name='host_image_limit'").fetchone()
    row = db.execute('SELECT selection FROM host_image_limit WHERE id=1').fetchone() if table else None
    selection = row[0] if row else 0
    profile = hardware()
    return dict(**profile, selection=selection, effective=selection or profile['recommended'])


def configure(store, selection):
    if type(selection) is not int or not 0 <= selection <= 64:
        raise ValueError('生图并发须为 0 至 64 的整数，0 为自动。')
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS host_image_limit(id INTEGER PRIMARY KEY, selection INTEGER NOT NULL)')
        db.execute('INSERT OR REPLACE INTO host_image_limit VALUES(1,?)', (selection,))


def active_internal(db):
    from production_store import _process_state
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='internal_image_calls'").fetchone():
        return []
    owners={}
    active=[]
    for project,pid,stamp in db.execute('SELECT project,pid,stamp FROM internal_image_calls'):
        if pid not in owners:owners[pid]=_process_state(pid)
        alive,current=owners[pid]
        if alive is False or (current is not None and stamp not in ('None',str(current))):
            continue
        active.append(project)
    return active


def occupied(db, now):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='host_image_slots'").fetchone()
    hosts=db.execute('SELECT COUNT(*) FROM host_image_slots WHERE deadline>?',(now,)).fetchone()[0] if exists else 0
    return hosts+len(active_internal(db))


from contextlib import contextmanager


@contextmanager
def internal_slot(root, project, checkpoint):
    import time,uuid
    from production_store import ProductionStore,_process_state
    store=ProductionStore(root)
    token=uuid.uuid4().hex
    pid=os.getpid()
    stamp=str(_process_state(pid)[1])
    while True:
        checkpoint()
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS internal_image_calls(token TEXT PRIMARY KEY, project TEXT, pid INTEGER, stamp TEXT)')
            if occupied(db,time.time())<settings(db)['effective']:
                db.execute('INSERT INTO internal_image_calls VALUES(?,?,?,?)',(token,project,pid,stamp))
                break
        time.sleep(.2)
    try:
        checkpoint()
        yield
    finally:
        with store.connect() as db:
            db.execute('DELETE FROM internal_image_calls WHERE token=?',(token,))


def reserve(db, project, step, deadline, now):
    # Caller holds BEGIN IMMEDIATE across this check and the external-step update.
    db.execute('CREATE TABLE IF NOT EXISTS host_image_slots(project TEXT, step TEXT, deadline REAL NOT NULL, PRIMARY KEY(project,step))')
    db.execute('DELETE FROM host_image_slots WHERE deadline<=?', (now,))
    if not db.execute('SELECT 1 FROM host_image_slots WHERE project=? AND step=?', (project,step)).fetchone():
        count = occupied(db, now)
        if count >= settings(db)['effective']:
            return False
    db.execute('INSERT OR REPLACE INTO host_image_slots VALUES(?,?,?)', (project,step,deadline))
    return True


def update_slot(db, project, step, deadline=None):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='host_image_slots'").fetchone():
        if deadline is None:
            db.execute('DELETE FROM host_image_slots WHERE project=? AND step=?', (project,step))
        else:
            db.execute('UPDATE host_image_slots SET deadline=? WHERE project=? AND step=?', (deadline,project,step))
