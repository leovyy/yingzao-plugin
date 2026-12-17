"""Package cases stay immutable; personal choices and hides are local overlays."""
import copy,hashlib,io,json,re,sqlite3,time
from pathlib import Path
from contextlib import contextmanager
from PIL import Image

@contextmanager
def database(root):
    path=Path(root)/'memory/aesthetics/bundle-overrides.sqlite3';path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=15)
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS choices(id TEXT PRIMARY KEY,revision INTEGER,hidden INTEGER,preference TEXT,source TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS analysis_overrides(id TEXT PRIMARY KEY,source_sha TEXT,analysis TEXT,job_id TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS feature_choices(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
            yield db
    finally:db.close()

def visible(root,ident):
    with database(root) as db:
        row=db.execute('SELECT hidden,preference FROM choices WHERE id=?',(ident,)).fetchone()
    return not row or (not row[0] and row[1]!='disliked')

def _entry(ident):
    from aesthetic_catalog import entries
    if not re.fullmatch('bundle:[a-f0-9]{64}',ident):raise ValueError('包体案例编号无效。')
    entry=next((r for r in entries() if r['record_id']==ident[7:]),None)
    if not entry:raise ValueError('包体案例不存在。')
    return entry

def image(ident):
    from aesthetic_catalog import media_path
    entry=_entry(ident)
    asset=next((r for r in entry['value'].get('media',[]) if r['kind']=='image'),None)
    if not asset:raise ValueError('包体案例没有图片。')
    return media_path(ident[7:],asset['sha256'])

def rows(root,include_hidden=False):
    from aesthetic_catalog import entries
    with database(root) as db:overrides={r[0]:r[1:] for r in db.execute('SELECT id,revision,hidden,preference,source FROM choices')}
    result=[]
    for entry in entries():
        if entry.get('kind')!='aesthetic':continue
        key=entry['record_id'];revision,hidden,preference,source=overrides.get(key,(0,0,'unknown',None))
        if hidden and not include_hidden:continue
        value=copy.deepcopy(entry['value']);ident='bundle:'+key
        media=next((r for r in value.get('media',[]) if r['kind']=='image'),None)
        if not media:continue
        value=analysis_value(root,entry)
        value.update(id=ident,scope='global',sha256=media['sha256'],revision=revision,library_source='bundled',
            user_preference=dict(value=preference,basis='local_overlay' if revision else 'package_reference',source_message_id=source),
            status='analyzed' if value.get('analysis') else 'saved',provenance=dict(kind='bundled_read_only'),hidden=bool(hidden),
            created_at=0,updated_at=0)
        result.append(value)
    return result

def public(row,include_images=False):
    value=dict(row,read_only=True,preference_options=detail_options(row),analysis_status='analyzed' if row.get('analysis') else 'not_analyzed',
        image_url='api/plugin/aesthetic-image/global/'+row['id']+'/preview',
        original_url='api/plugin/aesthetic-image/global/'+row['id']+'/original')
    if include_images:
        import base64
        with Image.open(image(row['id'])) as pic:
            pic.thumbnail((640,640));out=io.BytesIO();pic.convert('RGBA').save(out,'WEBP',quality=85)
        value['embedded_preview']='data:image/webp;base64,'+base64.b64encode(out.getvalue()).decode()
    return value

def operate(app,action,ident,expected_revision=None,source_id=None,include_images=False,option_id=None,choice=None,expected_choice=None):
    _entry(ident)
    if action in ('feature_choice','all_features'):
        if choice not in ('liked','disliked',None):raise ValueError('细节偏好无效。')
        row=next(r for r in rows(app.root) if r['id']==ident)
        options=detail_options(row);selected={o['id']:o['choice'] for o in options}
        if action=='feature_choice':
            if option_id not in selected or selected[option_id]!=expected_choice:raise ValueError('细节选项已变化，请刷新。')
            selected[option_id]=choice
        else:
            if expected_revision!=row['revision']:raise ValueError('案例版本变化，请刷新。')
            selected={o['id']:choice for o in options}
        with database(app.root) as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT revision FROM choices WHERE id=?',(ident[7:],)).fetchone()
            if (old[0] if old else 0)!=row['revision']:raise ValueError('细节偏好已变化，请刷新。')
            old=db.execute('SELECT revision FROM choices WHERE id=?',(ident[7:],)).fetchone() or (0,)
            if old[0]!=row['revision']:raise ValueError('细节设置已变化，请刷新。')
            db.execute('INSERT OR REPLACE INTO feature_choices VALUES(?,?)',(ident[7:],json.dumps(selected)))
            db.execute('INSERT OR REPLACE INTO choices VALUES(?,?,?,?,?)',(ident[7:],old[0]+1,0,'unknown',source_id))
            db.execute('INSERT OR REPLACE INTO choices VALUES(?,?,?,?,?)',(ident[7:],row['revision']+1,0,'unknown',source_id))
    elif action in ('like','dislike','delete','restore'):
        if type(expected_revision)is not int:raise ValueError('操作需要当前案例版本。')
        if action in ('like','dislike') and not source_id:raise ValueError('需要明确用户操作来源。')
        with database(app.root) as db:
            db.execute('BEGIN IMMEDIATE');old=db.execute('SELECT revision,hidden,preference,source FROM choices WHERE id=?',(ident[7:],)).fetchone() or (0,0,'unknown',None)
            if old[0]!=expected_revision:raise ValueError('个人案例设置已变化，请刷新。')
            preference='liked' if action=='like' else 'disliked' if action=='dislike' else old[2]
            db.execute('INSERT OR REPLACE INTO choices VALUES(?,?,?,?,?)',(ident[7:],old[0]+1,int(action=='delete'),preference,source_id or old[3]))
        if action=='delete':return dict(deleted=True,package_unchanged=True,local_hide=True,model_calls=0)
    elif action!='detail':raise ValueError('包体资料只读；可以本地喜欢、不喜欢、隐藏或恢复。')
    row=next(r for r in rows(app.root,include_hidden=True) if r['id']==ident)
    return dict(case=public(row,include_images),model_calls=0,cloud_uploads=0)


def analysis_value(root,entry):
    value=copy.deepcopy(entry['value'])
    with database(root) as db:
        row=db.execute('SELECT source_sha,analysis,job_id FROM analysis_overrides WHERE id=?',(entry['record_id'],)).fetchone()
        saved=db.execute('SELECT document FROM feature_choices WHERE id=?',(entry['record_id'],)).fetchone()
    if row and any(m.get('sha256')==row[0] for m in value.get('media',[])):
        from reference_reanalysis import completed_at
        value['analysis']=json.loads(row[1])
        value['analyzed_at']=completed_at(root,row[2])
    value['preference_choices']=json.loads(saved[0]) if saved else {}
    value['case_feature_choices']=[dict(text=o['text'],choice=o['choice']) for o in detail_options(value) if o['choice'] in ('liked','disliked')]
    return value

def detail_options(row):
    values=(row.get('analysis') or {}).get('preference_hypotheses',[])
    if not values:values=[dict(text=r['principle']) for r in (row.get('analysis') or {}).get('recognition',{}).get('transfer_rules',[])]
    choices=row.get('preference_choices',{})
    return [dict(id=hashlib.sha256(v['text'].encode()).hexdigest(),text=v['text'],choice=choices.get(hashlib.sha256(v['text'].encode()).hexdigest())) for v in values]
