"""One user-facing package; review snapshots remain separate local evidence."""
import hashlib,json,zipfile
from pathlib import Path

def write(app,pid,path,current,record,*,creative=None,bundle=None,layout=None):
    path=Path(path);audit=path.parent/'审查证据';audit.mkdir(exist_ok=True)
    from local_library import atomic_text
    evidence=[]
    for source in record.get('inspection',{}).get('sources',[]):
        if not source.get('file_id'):continue
        data=app.file(source['file_id']).read_bytes()
        if hashlib.sha256(data).hexdigest()!=source['sha256']:raise ValueError('归档时审查源发生变化。')
        name=source['sha256']+'.png';target=audit/name
        if target.exists() and target.read_bytes()!=data:raise ValueError('已有审查证据被修改。')
        if not target.exists():target.write_bytes(data)
        evidence.append(dict(source_id=source['source_id'],sha256=source['sha256'],file=name))
    atomic_text(audit/'审查记录.json',json.dumps(dict(review=record,evidence=evidence),ensure_ascii=False,indent=2))
    files=[];seen={};aliases=[]
    def add(zip,name,data):
        digest=hashlib.sha256(data).hexdigest()
        # Keep paths referenced by layout manifests; deduplicate identical source
        # artifacts only where no HTML/manifest path semantics are involved.
        if not (layout or bundle or creative) and digest in seen:
            aliases.append(dict(logical_file=name,file=seen[digest],sha256=digest));return
        if name in {r['file'] for r in files}:raise ValueError('交付文件名冲突。')
        zip.writestr(name,data);seen[digest]=name;files.append(dict(file=name,sha256=digest,bytes=len(data)))
    temporary=path.with_suffix('.zip.tmp')
    try:
        with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as zip:
            if layout or bundle:
                root=Path(layout['directory'] if layout else bundle)
                for file in sorted(root.rglob('*')):
                    if file.is_file() and file.suffix.lower()!='.zip':add(zip,('布局/' if layout else '素材/')+file.relative_to(root).as_posix(),file.read_bytes())
            elif creative:
                with zipfile.ZipFile(creative['archive']) as source:
                    for info in source.infolist():
                        if not info.is_dir() and not info.filename.endswith('.zip'):add(zip,'作品/'+info.filename,source.read(info))
            else:
                from task_review import _item_path
                for index,item in enumerate(current['items'],1):
                    source=_item_path(app,pid,item);data=source.read_bytes()
                    if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('候选文件发生变化。')
                    add(zip,f'{index:03d}-'+item['id']+source.suffix,data)
            manifest=dict(schema=2,project_id=pid,files=files,aliases=aliases,outcome=record['outcome'],human_accepted=False,
                review_fingerprint=current['fingerprint'],review=record,policy='单份交付文件；审查原图和局部证据保存在本机同级审查证据目录，不嵌套其他ZIP。')
            zip.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)
    return dict(files=len(files),aliases=len(aliases),audit=str(audit))
