"""Local desktop preferences, separate from plugin/API authorization."""
import json,os,threading,uuid
from pathlib import Path
DEFAULTS=dict(visible=True,size=170,opacity=100,topmost=True,locked=False,feed_enabled=True,auto_analyze=True,analysis_backend='codex_agent',analysis_concurrency=3,open_after_feed=True)
_LOCK=threading.RLock()

def read(root):
    path=Path(root)/'desktop-settings.json'
    if not path.is_file():return dict(DEFAULTS,revision=0)
    if path.is_symlink() or path.stat().st_size>8192:raise ValueError('丫鸭设置文件无效。')
    value=json.loads(path.read_text(encoding='utf-8'))
    return dict(DEFAULTS,**value)

def validate(values):
    if not isinstance(values,dict) or not values or set(values)-set(DEFAULTS):raise ValueError('丫鸭设置项无效。')
    for key,value in values.items():
        if key=='analysis_backend':
            if value not in ('codex_agent','internal_api'):raise ValueError('请选择 Codex Agent 或映造内部 API。')
        elif key=='analysis_concurrency':
            if type(value)is not int or not 1<=value<=8:raise ValueError('分析并发数为1～8。')
        elif key in ('size','opacity'):
            low,high=(96,320) if key=='size' else (30,100)
            if type(value)is not int or not low<=value<=high:raise ValueError('大小为96～320px，透明度为30～100%。')
        elif type(value)is not bool:raise ValueError('丫鸭开关须为布尔值。')


def update(root,values,expected_revision=None):
    validate(values)
    with _LOCK:
        current=read(root)
        if expected_revision is not None and current['revision']!=expected_revision:raise ValueError('丫鸭设置已变化，请刷新。')
        current.update(values);current['revision']+=1
        path=Path(root)/'desktop-settings.json';path.parent.mkdir(parents=True,exist_ok=True)
        temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        with temp.open('x',encoding='utf-8') as out:
            json.dump(current,out,ensure_ascii=False);out.flush();os.fsync(out.fileno())
        temp.replace(path)
    return current

def operate(app,action='read',values=None,expected_revision=None):
    if action=='read':return read(app.root)
    if action=='update':return update(app.root,values,expected_revision)
    if action=='reset_position':
        path=Path(app.root)/'desktop-position.json'
        path.unlink(missing_ok=True)
        return dict(read(app.root),position_reset=True)
    raise ValueError('丫鸭设置操作无效。')
