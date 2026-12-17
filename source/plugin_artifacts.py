"""Local artifact locations; clients select saved IDs, never arbitrary paths."""
import hashlib
import os
from pathlib import Path


def _inside(path,root):
    root=Path(root).absolute();path=Path(path).absolute()
    canonical_root=root.resolve(strict=True);canonical_path=path.resolve(strict=True)
    if canonical_path!=canonical_root and canonical_root not in canonical_path.parents:raise ValueError('产物目录不在当前任务的保存范围内。')
    current=path
    while True:
        if not current.exists() or current.is_symlink() or bool(getattr(current.lstat(),'st_file_attributes',0)&0x400):
            raise ValueError('产物目录不存在或包含重解析链接。')
        if current.samefile(root):break
        if current.parent==current:raise ValueError('产物目录不在当前任务的保存范围内。')
        current=current.parent
    return path.resolve(strict=True)


def locations(app,pid):
    project=app.store.get(pid);base=app.store.directory(pid)
    result=dict(project_id=pid,project_folder=None,folders=[],artifacts=[])
    def folder(path,root,label,kind):
        path=_inside(path,root)
        if not path.is_dir():raise ValueError('保存位置不是文件夹。')
        ident=hashlib.sha256(str(path).encode('utf-8')).hexdigest()
        if not any(row['id']==ident for row in result['folders']):
            result['folders'].append(dict(id=ident,path=str(path),label=label,kind=kind))
        return ident,str(path)
    try:
        ident,path=folder(base,app.store.root,'任务保存文件夹','project')
        result['project_folder']=dict(id=ident,path=path)
    except (OSError,ValueError):return result
    rows=[('design',v) for v in project.get('design_versions',[]) if not v.get('demo')]
    rows += [('asset',v) for a in project['assets'] for v in a['versions'] if not v.get('demo')]
    rows += [('attachment',v) for v in project['attachments']]
    rows += [('design_input',v) for v in project.get('design_inputs',[])]
    for kind,row in rows:
        try:
            file=_inside(app.store.file(pid,row['file']),app.store.root)
            if not file.is_file():continue
            ident,path=folder(file.parent,app.store.root,'原始产物' if kind in ('design','asset') else '参考文件',kind)
            result['artifacts'].append(dict(kind=kind,id=row['id'],file_name=file.name,file_path=str(file),folder_id=ident,folder_path=path))
        except (OSError,ValueError,KeyError):continue
    for asset in project['assets']:
        for kind,key,fields in [('model','model_outputs',('blend','glb','preview')),('vfx','vfx_outputs',('manifest','preview'))]:
            for row in asset.get(key,[]):
                for field in (tuple(row.get('files',()))+('preview',) if kind=='model' and row.get('backend')=='qijimu_rock_golem' else fields):
                    try:
                        file=_inside(app.store.file(pid,row[field]),app.store.root)
                        if not file.is_file():continue
                        ident,path=folder(file.parent,app.store.root,'模型文件夹' if kind=='model' else '特效文件夹',kind)
                        result['artifacts'].append(dict(kind=kind,id=asset['id']+':'+field,file_name=file.name,file_path=str(file),folder_id=ident,folder_path=path))
                    except (OSError,ValueError,KeyError):continue
    candidates=[]
    progress=project.get('animation_progress',{})
    if progress.get('status')=='running':
        candidates.append((progress.get('folder'),app.root/'creative-delivery'/pid,'正在制作的序列帧文件夹','animation'))
    for row in project.get('title_animations',[]):
        candidates.append((row.get('archive'),app.root/'creative-delivery'/pid,'称号序列帧与精灵图集','animation'))
        if row.get('compact_runtime'):candidates.append((row['compact_runtime'].get('folder'),app.root/'creative-delivery'/pid,'称号运行时紧凑图集','animation'))
        if row.get('unity_game'):candidates.append((row['unity_game'].get('folder'),app.root/'creative-delivery'/pid,'本游戏Unity称号源资源','game_title'))
    for row in project.get('creative_deliveries',[]):
        candidates.append((row.get('archive'),app.root/'creative-delivery'/pid,'制作导出文件夹','delivery'))
    for row in project.get('layout_deliveries',[]):
        candidates.append((row.get('directory'),base/'layout-exports','布局与独立素材文件夹','layout'))
    final=project.get('task_review',{})
    if final.get('archive'):candidates.append((final['archive'],app.root/'exports','审查归档文件夹','review'))
    for value,root,label,kind in candidates:
        if not value:continue
        try:
            path=_inside(value,root);folder(path if path.is_dir() else path.parent,root,label,kind)
        except (OSError,ValueError):continue
    return result


def open_folder(app,pid,folder_id):
    if not isinstance(folder_id,str) or len(folder_id)!=64:raise ValueError('保存文件夹编号无效。')
    current=locations(app,pid)
    row=next((r for r in current['folders'] if r['id']==folder_id),None)
    if not row:raise ValueError('文件夹不属于当前任务或已不可读取。')
    if os.name!='nt':raise ValueError('当前系统没有已接入的本地文件夹打开方式；请复制保存路径。')
    os.startfile(row['path'])
    return dict(status='launch_accepted',folder_path=row['path'],shown=False,model_calls=0)
