"""Declared host identity, current-model routing and immutable result provenance."""
import copy
from pathlib import Path


def normalize(host=None,models=None,client_info=None,output_roots=None):
    client_info=client_info or {};host=host or {};models=models or {}
    if not isinstance(host,dict) or set(host)-{'id','name','version'}:raise ValueError('宿主身份字段无效。')
    if not isinstance(models,dict) or set(models)-{'text','vision','image'}:raise ValueError('模型仅声明text、vision、image。')
    name=host.get('name') or client_info.get('name') or '未声明宿主'
    low=name.lower();kind=host.get('id') or ('workbuddy' if 'workbuddy' in low or 'codebuddy' in low else 'claude' if 'claude' in low else 'codex' if 'codex' in low else 'unknown')
    if kind not in ('codex','workbuddy','claude','custom','unknown'):raise ValueError('宿主类型无效。')
    def label(value):
        if not isinstance(value,str) or not value.strip() or len(value)>160 or any(ord(c)<32 for c in value):raise ValueError('宿主或模型名称无效。')
        if value.lower().startswith(('sk-','bearer ')):raise ValueError('模型声明不能包含凭据。')
        return value.strip()
    selected={}
    for key in ('text','vision','image'):
        value=models.get(key)
        if value is None:selected[key]={'model':None,'tool':None,'reported':False};continue
        if isinstance(value,str):value={'model':value}
        if not isinstance(value,dict) or set(value)-{'model','tool'}:raise ValueError('模型声明须为名称或model/tool对象。')
        selected[key]={k:label(value[k]) if value.get(k) else None for k in ('model','tool')}
        selected[key]['reported']=bool(selected[key]['model'] or selected[key]['tool'])
    roots=[]
    for raw in output_roots or []:
        path=Path(raw).expanduser()
        if not path.is_absolute() or not path.is_dir():raise ValueError('宿主输出根目录须为已存在的绝对目录。')
        roots.append(str(path.resolve()))
    if len(roots)>16:raise ValueError('最多声明16个宿主输出目录。')
    return dict(schema=1,id=kind,name=label(name),version=label(host.get('version') or client_info.get('version') or 'unknown'),
                models=selected,output_roots=sorted(set(roots)),model_policy='connected_host_current',fallback_policy='never')


def result_provenance(profile,kind,value=None,*,model_role=None):
    """Host reports are provenance, not independently attested model identities."""
    if value is None:return dict(host=profile['id'],reported=False,model=None,tool=None,source='not_reported')
    if not isinstance(value,dict) or set(value)-{'host','model','tool','request_id'}:raise ValueError('实际模型来源字段无效。')
    if value.get('host',profile['id'])!=profile['id']:raise ValueError('返回来自另一宿主，不能接入本次执行。')
    key=model_role or ('image' if kind=='image' else 'vision' if kind=='review' else 'text')
    if key not in ('image','vision','text'):raise ValueError('模型职责无效。')
    expected=profile['models'][key]
    for field in ('model','tool','request_id'):
        text=value.get(field)
        if text is not None and (not isinstance(text,str) or len(text)>160 or any(ord(c)<32 for c in text)):raise ValueError('模型来源标识无效。')
        if field in expected and expected[field] and text!=expected[field]:raise ValueError('本次实际'+field+'与连接时声明不同；不能静默换模型。')
    return dict(copy.deepcopy(value),host=profile['id'],reported=True,source='host_reported')


def import_output(bridge,path):
    """One direct import from explicitly registered host output roots, unchanged PNG."""
    from open_source_jobs import validate_png,sha
    import hashlib
    source=Path(path).resolve(strict=True)
    roots=[bridge.inbox,*map(Path,bridge.host_profile['output_roots'])]
    if not source.is_file() or not any(source.is_relative_to(root.resolve()) for root in roots):
        raise ValueError('图片须位于连接时声明的宿主输出目录；可在连接设置选择输出目录，不读取任意本机文件。')
    if source.stat().st_size>24*1024*1024:raise ValueError('宿主图片超过24MiB。')
    data=validate_png(source.read_bytes());digest=hashlib.sha256(data).hexdigest()
    target=bridge.inbox/('host-'+digest+'.png')
    if not target.exists():
        temp=target.with_suffix('.tmp');temp.write_bytes(data);temp.replace(target)
    if sha(target)!=digest:raise ValueError('已导入原图指纹变化。')
    return target
