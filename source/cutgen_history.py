"""Transactional edit history. Restores whole candidates, never model jobs/budgets."""
import copy,json,time
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from PIL import Image
from open_source_jobs import sha


def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS edit_history (seq INTEGER PRIMARY KEY AUTOINCREMENT,label TEXT NOT NULL,state TEXT NOT NULL,source_sha TEXT NOT NULL,before_doc TEXT NOT NULL,after_doc TEXT NOT NULL,created REAL NOT NULL)')


def record(db,before,after,label):
    if before['regions']==after['regions']:return
    initialize(db)
    db.execute("UPDATE edit_history SET state='abandoned' WHERE state='undone'")
    db.execute('INSERT INTO edit_history(label,state,source_sha,before_doc,after_doc,created) VALUES (?,?,?,?,?,?)',
        (label,'applied',before['source_sha256'],json.dumps(before['regions'],ensure_ascii=False),json.dumps(after['regions'],ensure_ascii=False),time.time()))
    active=[r[0] for r in db.execute("SELECT seq FROM edit_history WHERE state='applied' ORDER BY seq DESC")]
    if len(active)>50:db.executemany("UPDATE edit_history SET state='archived' WHERE seq=?",[(n,) for n in active[50:]])


@contextmanager
def group(session,label,expected_revision=None):
    if getattr(session._edit_local,'db',None) is not None:
        yield
        return
    with session.connection() as db:
        db.execute('BEGIN IMMEDIATE');revision,raw=db.execute('SELECT revision,document FROM session WHERE id=1').fetchone()
        if expected_revision is not None and revision!=expected_revision:raise ValueError('切图会话已在另一窗口更新，请刷新后重试。')
        before=json.loads(raw);session._edit_local.db=db
        try:
            yield
            after=session.read();record(db,before,after,label)
        finally:session._edit_local.db=None


def status(session):
    with session.connection() as db:
        return _status(db)


def _status(db):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='edit_history'").fetchone()
    undo=db.execute("SELECT label FROM edit_history WHERE state='applied' ORDER BY seq DESC LIMIT 1").fetchone() if exists else None
    redo=db.execute("SELECT label FROM edit_history WHERE state='undone' ORDER BY seq LIMIT 1").fetchone() if exists else None
    return dict(can_undo=bool(undo),can_redo=bool(redo),undo_label=undo[0] if undo else '',redo_label=redo[0] if redo else '')


def status_file(path):
    db=sqlite3.connect('file:'+Path(path).resolve().as_posix()+'?mode=ro',uri=True,timeout=2)
    try:return _status(db)
    finally:db.close()


def _validate(session,regions,source_size):
    for row in regions:
        box=row['box']
        if len(box)!=4 or any(type(v) is not int for v in box) or not 0<=box[0]<box[2]<=source_size[0] or not 0<=box[1]<box[3]<=source_size[1]:raise ValueError('历史素材范围无效，未恢复。')
        files=[]
        if row.get('mask_file'):files.append((row['mask_file'],row['mask_sha256'],[box[2]-box[0],box[3]-box[1]]))
        for output in [row.get('output'),*row.get('history',[])]:
            if isinstance(output,dict) and output.get('file'):files.append((output['file'],output['sha256'],output.get('size')))
        for name,fingerprint,size in files:
            path=(session.folder/name).resolve(strict=True)
            if not path.is_relative_to(session.folder) or sha(path)!=fingerprint:raise ValueError('历史素材或蒙版指纹变化，未覆盖当前结果。')
            with Image.open(path) as image:
                image.load()
                if size and list(image.size)!=size:raise ValueError('历史素材尺寸不符，未恢复。')


def restore(session,expected_revision,redo=False):
    session.check_source()
    with session.connection() as db:
        db.execute('BEGIN IMMEDIATE');revision,raw=db.execute('SELECT revision,document FROM session WHERE id=1').fetchone()
        if revision!=expected_revision:raise ValueError('会话已在另一窗口更新，未撤销其他人的修改。')
        direction='undone' if redo else 'applied';order='ASC' if redo else 'DESC'
        row=db.execute('SELECT seq,label,source_sha,before_doc,after_doc FROM edit_history WHERE state=? ORDER BY seq '+order+' LIMIT 1',(direction,)).fetchone()
        if not row:raise ValueError('没有可以'+('重做' if redo else '撤销')+'的操作。')
        doc=json.loads(raw)
        if row[2]!=doc['source_sha256']:raise ValueError('历史操作属于另一设计图，未恢复。')
        current=json.loads(row[3] if redo else row[4])
        if current!=doc['regions']:raise ValueError('当前素材与历史基准不同，未覆盖未登记的修改。')
        regions=json.loads(row[4] if redo else row[3]);_validate(session,regions,doc['source_size'])
        doc.update(regions=regions,revision=revision+1,updated_at=time.time())
        db.execute('UPDATE session SET revision=?,document=? WHERE id=1',(revision+1,json.dumps(doc,ensure_ascii=False)))
        db.execute('UPDATE edit_history SET state=? WHERE seq=?',('applied' if redo else 'undone',row[0]))
    session.reconstruction()
    return dict(revision=revision+1,label=row[1],model_calls=0,source_unchanged=True,history=status(session))
