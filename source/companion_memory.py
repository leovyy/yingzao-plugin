"""Local memory v2: scoped facts, provenance, revisions and indexed CJK recall.
No network or model is initialized here. Design references: Mem0 CRUD/history;
Graphiti temporal facts and provenance. Implementation is native SQLite.
"""
import hashlib
import json
import math
import re
import sqlite3
import time
import unicodedata
import uuid
from contextlib import contextmanager
from pathlib import Path

VERSION = 2
KINDS = ('preference', 'fact', 'project', 'procedure')
_UNSET = object()


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def tokens(text):
    result = set()
    for word in re.findall(r'[a-z0-9_]+|[\u3400-\u9fff]+', normalized(text)):
        if '\u3400' <= word[0] <= '\u9fff':
            result.update(word[i:i+2] for i in range(max(1, len(word)-1)))
        else:
            result.add(word)
    return sorted(result)


def _put(db, value):
    db.execute('INSERT OR REPLACE INTO memory_items VALUES (?,?,?,?,?,?,?,?)',
               (value['id'], value['scope'], normalized(value['text']), value['updated_at'],
                value['expires_at'], int(value['pinned']), value['revision'], json.dumps(value, ensure_ascii=False)))
    db.execute('DELETE FROM memory_terms WHERE memory_id=?', (value['id'],))
    db.executemany('INSERT INTO memory_terms VALUES (?,?)', ((value['id'], token) for token in tokens(value['text'])))


def _history(db, value):
    db.execute('INSERT INTO memory_history VALUES (?,?,?)',
               (value['id'], value['revision'], json.dumps(value, ensure_ascii=False)))


def _initialize(db):
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version > VERSION:
        raise ValueError('记忆库来自更新版本，请升级映造；未改写数据。')
    if version == VERSION:
        return
    db.execute('BEGIN IMMEDIATE')
    # Recheck after taking the lock: another process may have migrated first.
    if db.execute('PRAGMA user_version').fetchone()[0] == VERSION:
        db.commit();return
    db.execute('CREATE TABLE IF NOT EXISTS memory_items (id TEXT PRIMARY KEY,scope TEXT NOT NULL,normalized TEXT NOT NULL,updated REAL NOT NULL,expires REAL,pinned INTEGER NOT NULL,revision INTEGER NOT NULL,document TEXT NOT NULL)')
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS memory_dedup ON memory_items(scope,normalized)')
    db.execute('CREATE INDEX IF NOT EXISTS memory_scope_updated ON memory_items(scope,updated DESC)')
    db.execute('CREATE TABLE IF NOT EXISTS memory_terms (memory_id TEXT NOT NULL,token TEXT NOT NULL,PRIMARY KEY(memory_id,token))')
    db.execute('CREATE INDEX IF NOT EXISTS memory_token_lookup ON memory_terms(token,memory_id)')
    db.execute('CREATE TABLE IF NOT EXISTS memory_history (memory_id TEXT NOT NULL,revision INTEGER NOT NULL,document TEXT NOT NULL,PRIMARY KEY(memory_id,revision))')
    db.execute('CREATE TABLE IF NOT EXISTS memory_receipts (operation_id TEXT PRIMARY KEY,digest TEXT NOT NULL,memory_id TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS memory_tombstones (id TEXT PRIMARY KEY,revision INTEGER NOT NULL,deleted REAL NOT NULL)')
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='memories' AND type='table'").fetchone():
        for (raw,) in db.execute('SELECT document FROM memories'):
            value = json.loads(raw)
            value.update(updated_at=value['created_at'], expires_at=None, pinned=False,
                         revision=1, kind='fact', provenance='legacy', source_project_id=None)
            old = db.execute('SELECT document FROM memory_items WHERE scope=? AND normalized=?',
                             (value['scope'], normalized(value['text']))).fetchone()
            if old:
                existing=json.loads(old[0]);value['id']=existing['id'];value['revision']=existing['revision']+1
            _put(db, value);_history(db, value)
        db.execute('DROP TABLE memories')
    db.execute('PRAGMA user_version=2')
    db.commit()


@contextmanager
def database(root):
    folder = Path(root) / 'memory'
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / 'memory.sqlite3', timeout=15)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA secure_delete=ON')
        _initialize(db)
        with db:
            yield db
    finally:
        db.close()


def _scope(project_id):
    if project_id is not None and (not isinstance(project_id,str) or not 1<=len(project_id)<=128):
        raise ValueError('项目范围无效。')
    return project_id or 'global'


def list_memories(root, project_id=None, *, limit=500, offset=0, include_expired=False,
                  all_projects=False, query=''):
    if not isinstance(limit,int) or not 1<=limit<=10000 or not isinstance(offset,int) or offset<0:
        raise ValueError('记忆分页参数无效。')
    terms = list(dict.fromkeys(tokens(query)))[:64]
    match = ''
    if terms:
        placeholders = ','.join('?' for _ in terms)
        match = f' AND id IN (SELECT memory_id FROM memory_terms WHERE token IN ({placeholders}))'
    with database(root) as db:
        return [json.loads(raw) for (raw,) in db.execute(
            "SELECT document FROM memory_items WHERE (? OR scope IN ('global', ?)) "
            "AND (? OR expires IS NULL OR expires>?)" + match +
            " ORDER BY pinned DESC,updated DESC,id LIMIT ? OFFSET ?",
            (all_projects, _scope(project_id), int(include_expired), time.time(), *terms, limit, offset))]


def get(root, ident, project_id=None):
    with database(root) as db:
        row=db.execute("SELECT document FROM memory_items WHERE id=? AND scope IN ('global', ?)", (ident,_scope(project_id))).fetchone()
    if not row:raise ValueError('记忆不属于当前范围或已删除。')
    return json.loads(row[0])


def _metadata(kind, pinned, expires_at):
    if kind not in KINDS or not isinstance(pinned,bool):raise ValueError('记忆类型或置顶参数无效。')
    if expires_at is not None and (isinstance(expires_at,bool) or not isinstance(expires_at,(int,float)) or not math.isfinite(expires_at) or expires_at<=0):
        raise ValueError('记忆有效期必须为有效时间戳。')


def remember(root, text, *, project_id=None, source_message_id, ident=None,
             kind='fact', pinned=False, expires_at=None, source_project_id=None):
    from robot import safe_text
    text=safe_text(text,1000,'记忆');scope=_scope(project_id)
    if not isinstance(source_message_id,str) or not 1<=len(source_message_id)<=200:
        raise ValueError('记忆必须关联用户明确表达的原消息。')
    _metadata(kind,pinned,expires_at)
    ident=ident or uuid.uuid4().hex
    digest=hashlib.sha256(json.dumps([scope,normalized(text),source_message_id,kind,pinned,expires_at,source_project_id],ensure_ascii=False).encode()).hexdigest()
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        receipt=db.execute('SELECT digest,memory_id FROM memory_receipts WHERE operation_id=?',(ident,)).fetchone()
        if receipt:
            if receipt[0]!=digest:raise ValueError('记忆操作编号已用于另一内容。')
            old=db.execute('SELECT document FROM memory_items WHERE id=?',(receipt[1],)).fetchone()
            if not old:raise ValueError('此记忆已被删除，不重放旧请求恢复它。')
            return json.loads(old[0])
        if db.execute('SELECT 1 FROM memory_items WHERE id=?',(ident,)).fetchone() or db.execute('SELECT 1 FROM memory_tombstones WHERE id=?',(ident,)).fetchone():
            raise ValueError('记忆编号已使用，请核对原记录。')
        old=db.execute('SELECT document FROM memory_items WHERE scope=? AND normalized=?',(scope,normalized(text))).fetchone()
        if old:
            value=json.loads(old[0])
        else:
            now=time.time()
            value=dict(id=ident,scope=scope,text=text,kind=kind,pinned=pinned,expires_at=expires_at,
                       source_message_id=source_message_id,source_project_id=source_project_id,
                       created_at=now,updated_at=now,revision=1,provenance='explicit')
            _put(db,value);_history(db,value)
        db.execute('INSERT INTO memory_receipts VALUES (?,?,?)',(ident,digest,value['id']))
        return value


def update(root, ident, text, *, expected_revision, project_id=None, source_message_id,
           kind=None, pinned=None, expires_at=_UNSET):
    from robot import safe_text
    text=safe_text(text,1000,'记忆')
    if not isinstance(source_message_id,str) or not 1<=len(source_message_id)<=200:raise ValueError('缺少修改来源。')
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT document FROM memory_items WHERE id=? AND scope IN ('global', ?)",(ident,_scope(project_id))).fetchone()
        if not row:raise ValueError('记忆不属于当前范围或已删除。')
        value=json.loads(row[0])
        if value['revision']!=expected_revision:raise ValueError('记忆已在另一处修改，请刷新后继续。')
        kind=value['kind'] if kind is None else kind;pinned=value['pinned'] if pinned is None else pinned
        if expires_at is _UNSET:expires_at=value['expires_at']
        _metadata(kind,pinned,expires_at)
        value.update(text=text,kind=kind,pinned=pinned,expires_at=expires_at,updated_at=time.time(),
                     revision=value['revision']+1,source_message_id=source_message_id)
        duplicate=db.execute('SELECT id FROM memory_items WHERE scope=? AND normalized=? AND id!=?',(value['scope'],normalized(text),ident)).fetchone()
        if duplicate:raise ValueError('已有相同记忆，请保留原条目或明确删除重复条目。')
        _put(db,value);_history(db,value)
        return value


def history(root, ident, project_id=None):
    get(root,ident,project_id)
    with database(root) as db:
        return [json.loads(raw) for (raw,) in db.execute('SELECT document FROM memory_history WHERE memory_id=? ORDER BY revision',(ident,))]


def forget(root, ident, *, project_id=None, expected_revision=None):
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT revision FROM memory_items WHERE id=? AND scope IN ('global', ?)",(ident,_scope(project_id))).fetchone()
        if not row:return dict(deleted=False,id=ident)
        if expected_revision is not None and row[0]!=expected_revision:raise ValueError('记忆已更新，请刷新后删除。')
        db.execute('INSERT OR REPLACE INTO memory_tombstones VALUES (?,?,?)',(ident,row[0]+1,time.time()))
        for table,column in (('memory_items','id'),('memory_terms','memory_id'),('memory_history','memory_id')):
            db.execute(f'DELETE FROM {table} WHERE {column}=?',(ident,))
    return dict(deleted=True,id=ident)


def recall(root, query='', project_id=None, *, limit=12, max_chars=6000):
    if not isinstance(query,str) or not 1<=limit<=100 or not 1<=max_chars<=24000:raise ValueError('记忆检索参数无效。')
    # A short follow-up can have its previous topic on a later line.
    terms=list(dict.fromkeys(term for line in query.splitlines() for term in tokens(line)))[:64]
    scope=_scope(project_id);now=time.time()
    with database(root) as db:
        if terms:
            placeholders=','.join('?' for _ in terms)
            sql=f"""SELECT m.document,COUNT(*) AS hits FROM memory_terms t
              JOIN memory_items m ON m.id=t.memory_id WHERE t.token IN ({placeholders})
              AND m.scope IN ('global', ?) AND (m.expires IS NULL OR m.expires>?)
              GROUP BY m.id ORDER BY hits DESC,(m.scope=?) DESC,m.updated DESC LIMIT ?"""
            matches=[json.loads(r[0]) for r in db.execute(sql,(*terms,scope,now,scope,limit))]
        else:matches=[]
        pinned=[json.loads(r[0]) for r in db.execute("SELECT document FROM memory_items WHERE scope IN ('global', ?) AND pinned=1 AND (expires IS NULL OR expires>?) ORDER BY (scope=?) DESC,updated DESC LIMIT ?",(scope,now,scope,limit))]
        recent=[json.loads(r[0]) for r in db.execute("SELECT document FROM memory_items WHERE scope IN ('global', ?) AND (expires IS NULL OR expires>?) ORDER BY (scope=?) DESC,updated DESC LIMIT ?",(scope,now,scope,limit))] if not terms else []
    result=[];seen=set();used=2
    project_pins=[row for row in pinned if project_id and row['scope']==scope]
    for row in project_pins+matches+pinned+recent:
        key=normalized(row['text'])
        if key in seen:continue
        cost=len(json.dumps(row,ensure_ascii=False))+(2 if result else 0)
        if used+cost>max_chars:continue
        seen.add(key)
        result.append(row);used+=cost
        if len(result)>=limit:break
    return result


def export_memories(root, project_id=None, *, all_projects=False):
    with database(root) as db:
        items=[json.loads(r[0]) for r in db.execute("SELECT document FROM memory_items WHERE ? OR scope IN ('global', ?) ORDER BY id",(all_projects,_scope(project_id)))]
    return dict(schema=VERSION,exported_at=time.time(),project_id=project_id,all_projects=all_projects,memories=items)


def stats(root, project_id=None, *, all_projects=False):
    with database(root) as db:
        count,expired=db.execute("SELECT COUNT(*),COALESCE(SUM(expires<=?),0) FROM memory_items WHERE ? OR scope IN ('global', ?)",(time.time(),all_projects,_scope(project_id))).fetchone()
    return dict(schema=VERSION,total=count,expired=expired,active=count-expired,storage='local',cloud_connected=False,
                retrieval='indexed_keywords_cjk_bigrams',model_calls=0)
