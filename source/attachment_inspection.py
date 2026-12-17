"""Read uploaded model structure and local previews without executing file scripts."""
import hashlib,json,struct,shutil
from pathlib import Path,PurePosixPath


def dependency_names(path):
    """Only declared file references; never execute scripts embedded in models."""
    suffix=path.suffix.lower()
    if suffix not in ('.gltf','.glb','.obj','.mtl'):return []
    with path.open('rb') as handle:
        if suffix=='.glb':
            magic,version,size=struct.unpack('<4sII',handle.read(12))
            if magic!=b'glTF' or version!=2 or size!=path.stat().st_size:raise ValueError('GLB头或文件长度无效。')
            length,kind=struct.unpack('<I4s',handle.read(8))
            if kind!=b'JSON' or length>4_000_000:raise ValueError('GLB结构清单无效或过大。')
            data=handle.read(length)
        else:data=handle.read(4_000_001)
    if len(data)>4_000_000:raise ValueError('模型依赖清单超过4MB。')
    if suffix in ('.gltf','.glb'):
        doc=json.loads(data)
        return [r['uri'] for key in ('buffers','images') for r in doc.get(key,[]) if isinstance(r.get('uri'),str) and not r['uri'].startswith('data:')]
    import shlex
    names=[]
    for line in data.decode('utf-8-sig','replace').splitlines():
        parts=line.strip().split(None,1)
        if len(parts)!=2:continue
        if suffix=='.obj' and parts[0]=='mtllib':names.extend(shlex.split(parts[1],posix=True))
        elif suffix=='.mtl' and (parts[0].lower().startswith('map_') or parts[0].lower() in ('bump','disp','decal','norm')):
            if parts[1].startswith('-'):raise ValueError('带选项的MTL贴图引用需先转换为GLB，不能省略材质依赖。')
            names.append(parts[1].strip('"'))
    return names


def inspect_model(app,message,index):
    from chat_attachments import download,relative_name
    path,_=download(app,message['id'],index);suffix=path.suffix.lower()
    rows=message['attachments'];row=rows[index]
    info=dict(format=suffix[1:],filename=row['name'],sha256=row.get('sha256'),visual_inspection=False)
    dependencies=[]
    if suffix in ('.glb','.gltf'):
        with path.open('rb') as handle:
            if suffix=='.glb':
                magic,version,size=struct.unpack('<4sII',handle.read(12))
                if magic!=b'glTF' or version!=2 or size!=path.stat().st_size:raise ValueError('GLB头或文件长度无效。')
                length,kind=struct.unpack('<I4s',handle.read(8))
                if kind!=b'JSON' or length>4_000_000:raise ValueError('GLB结构清单无效或过大。')
                data=handle.read(length)
            else:data=handle.read(4_000_001)
        if len(data)>4_000_000:raise ValueError('模型结构清单超过4MB。')
        doc=json.loads(data)
        info.update(structure={key:len(doc.get(key,[])) for key in ('scenes','nodes','meshes','materials','skins','animations')},
                    node_names=[str(n.get('name',''))[:120] for n in doc.get('nodes',[])[:80]])
        dependencies=[r['uri'] for key in ('buffers','images') for r in doc.get(key,[]) if isinstance(r.get('uri'),str) and not r['uri'].startswith('data:')]
    elif suffix=='.obj':
        with path.open('rb') as handle:data=handle.read(2_000_001)
        lines=data[:2_000_000].decode('utf-8','replace').splitlines()
        info.update(vertices_observed=sum(l.startswith('v ') for l in lines),faces_observed=sum(l.startswith('f ') for l in lines),
                    object_names=[l[2:122] for l in lines if l.startswith(('o ','g '))][:80],truncated=len(data)>2_000_000)
        dependencies=[l[7:].strip() for l in lines if l.startswith('mtllib ')]
    else:
        with path.open('rb') as handle:header=handle.read(32)
        info['header_hex']=header.hex();info['inspection']='已读取文件头；几何与材质须通过本机模型预览检查。'
    names={r['name']:i for i,r in enumerate(rows) if not r.get('directory')}
    base=PurePosixPath(row['name']).parent
    selected={row['name']:index}
    pending=[row['name']]
    while pending:
        current=pending.pop();source,_=download(app,message['id'],names[current])
        for name in dependency_names(source):
            relative_name(name)
            full=(PurePosixPath(current).parent/name).as_posix()
            if full not in names:raise ValueError('缺少模型依赖附件：'+full+'；请连同所属文件夹放入。')
            if full not in selected:selected[full]=names[full];pending.append(full)
    info['dependencies']=[name for name in selected if name!=row['name']]
    # Keep the uploaded folder layout, including explicitly supplied OBJ textures.
    if suffix in ('.obj','.fbx'):
        for name,i in names.items():
            if PurePosixPath(name).parent==base and Path(name).suffix.lower() in ('.mtl','.png','.jpg','.jpeg','.webp','.tga'):selected[name]=i
    from builtin_mcp import find_software
    config=app.store.root/'builtin-tools.json'
    software=json.loads(config.read_text('utf-8')).get('software',{}) if config.is_file() else find_software()
    blender=software.get('blender')
    if not blender:
        info['preview_unavailable']='本机未配置Blender；已读取结构，未声称看过模型外观。';return info,[]
    key=hashlib.sha256(json.dumps([(name,rows[i].get('sha256')) for name,i in selected.items()],sort_keys=True).encode()).hexdigest()
    workspace=app.root/'attachment-previews';folder=workspace/'model-references'/key
    folder.mkdir(parents=True,exist_ok=True)
    for name,i in selected.items():
        relative_name(name);target=folder/name;target.parent.mkdir(parents=True,exist_ok=True)
        source,_=download(app,message['id'],i)
        if not target.exists():shutil.copyfile(source,target)
    source=folder/row['name'];views=[source.parent/'views'/(n+'.png') for n in ('正面','侧面','背面')]
    if not all(p.is_file() for p in views):
        from model_references import render
        render(blender,workspace,source,[app.root])
    info['visual_inspection']=True;info['views']=['正面','侧面','背面']
    return info,[p.read_bytes() for p in views]
