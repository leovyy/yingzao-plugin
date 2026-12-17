"""Read-only shared aesthetics shipped with an authorized installer."""
import hashlib,json,re
from functools import lru_cache
from pathlib import Path

from app_paths import application_root


def folder():return application_root()/'SharedAesthetics'


@lru_cache(maxsize=4)
def _records(path,stamp,size):
    if size>8*1024*1024:raise ValueError('安装包审美资料目录过大。')
    value=json.loads(path.read_text(encoding='utf-8'))
    if value.get('schema')!=1 or not isinstance(value.get('entries'),list):raise ValueError('安装包审美资料无效。')
    return value['entries']


def entries(directory=None):
    path=(directory or folder())/'catalog.json'
    if not path.is_file():return []
    stat=path.stat();return _records(path,stat.st_mtime_ns,stat.st_size)


def search(query='',limit=20,*,analyzed_only=False,root=None):
    from companion_memory import tokens
    terms=set(tokens(query));result=[]
    for original in entries():
        row=original
        if root is not None:
            from bundled_preferences import analysis_value
            row=dict(original,value=analysis_value(root,original))
        if analyzed_only and not row['value'].get('analysis'):continue
        if not terms:result.append((0,row));continue
        text=row['value'];score=len(terms.intersection(tokens(json.dumps(text,ensure_ascii=False))))
        if score:result.append((score,row))
    return [row for _,row in sorted(result,key=lambda pair:pair[0],reverse=True)[:limit]]


def media_path(ident,digest,directory=None):
    root=directory or folder()
    if not re.fullmatch('[a-f0-9]{64}',ident) or not re.fullmatch('[a-f0-9]{64}',digest):raise ValueError('素材编号无效。')
    row=next((item for item in entries(root) if item['record_id']==ident),None)
    asset=next((item for item in row['value']['media'] if item['sha256']==digest),None) if row else None
    if asset is None:raise ValueError('安装包中没有此素材。')
    suffix=Path(asset['name']).suffix.lower()
    if not re.fullmatch(r'\.[a-z0-9]{1,8}',suffix):raise ValueError('素材格式无效。')
    path=root/'media'/(digest+suffix)
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()) or path.stat().st_size!=asset['bytes']:
        raise ValueError('安装包素材缺失或大小不符。')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=digest:raise ValueError('安装包素材指纹不符。')
    return path


def record_key(kind,ident):return hashlib.sha256((kind+':'+ident).encode()).hexdigest()

def publish_value(row):
    """Maintainer build export fields; no personal paths, credentials or memories."""
    import copy
    from aesthetic_library import analysis_completed_at,analysis_reference,confirmed_choices
    value={k:copy.deepcopy(row[k]) for k in ('id','name','collection','feedback','revision')}
    value['analysis']=analysis_reference(row.get('analysis'))
    stamp=analysis_completed_at(row)
    if stamp is not None:
        value['analyzed_at']=stamp
    value['case_feature_choices']=confirmed_choices(row)
    return value
