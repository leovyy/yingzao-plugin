"""Read-only discovery of user-named local resources, with explicit provenance."""
import hashlib,json,os,re,stat,time,uuid,struct
from pathlib import Path

EXTENSIONS={'.bmd','.glb','.gltf','.obj','.fbx','.blend','.dae','.3ds','.smd','.md5mesh','.md5anim','.png','.jpg','.jpeg','.tga','.dds','.ozj','.ozt','.json','.txt','.xml','.csv','.md'}
SKIP={'.git','.svn','.codex','.aws','.ssh','node_modules','obj','bin','latest','environment'}
PRIVATE={'auth.json','credentials.json','api-settings.json','chat-model.json','cloud-sync-settings.json','builtin-tools.json','config.toml'}


def safe_file(root,relative):
    from chat_attachments import relative_name
    relative_name(relative)
    path=root
    for part in Path(relative).parts:
        if part.casefold() in SKIP|PRIVATE or part.casefold().startswith('.env'):
            raise ValueError('此路径不是可读取的资源文件。')
        path=path/part
        if path.is_symlink() or getattr(path.lstat(),'st_file_attributes',0)&0x400:raise ValueError('不读取链接或重解析资源。')
    path=path.resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size>500_000_000:raise ValueError('资源越界、缺失或超过500MB。')
    return path


def authorize(app,scope,root):
    """A model cannot grant itself a directory through tool arguments."""
    original=Path(root).absolute()
    for component in (original,*original.parents):
        if component.is_symlink() or getattr(component.lstat(),'st_file_attributes',0)&0x400:raise ValueError('不检索链接或重解析目录。')
    path=original.resolve(strict=True)
    if not path.is_dir() or path==Path(path.anchor) or str(path).startswith('\\\\'):raise ValueError('请指定本机资源文件夹，不能检索整个磁盘或网络共享。')
    from task_conversation import initialize
    with app.connection() as db:
        initialize(db)
        rows=[json.loads(r[0]) for r in db.execute("SELECT document FROM task_messages WHERE (project_id=? OR json_extract(document,'$.linked_project_id')=?) AND json_extract(document,'$.role')='user'",(scope or '',scope or ''))]
        texts=[]
        for row in rows:
            if row.get('purpose') in ('resource_reference','production_receipt'):continue
            if row.get('purpose')=='project_brief':
                op=db.execute('SELECT document FROM operations WHERE id=?',(row['id'],)).fetchone()
                if not op or json.loads(op[0]).get('actor',{}).get('kind')!='user':continue
            elif row.get('origin') not in ('configured_api','connected_model','host_session'):continue
            texts.append(row.get('text',''))
    # Windows resolves 8.3 spellings (e.g. RUNNER~1) to long names. Both
    # spellings identify this already checked directory, not a broader scope.
    spellings={str(p).replace('\\','/').casefold().rstrip('/') for p in (original,path)}
    patterns=[re.compile(r'(?<![\w/])'+re.escape(name)+r'/?(?=$|[\s，。；：、"\'`<>])') for name in spellings]
    if not any(pattern.search(text.replace('\\','/').casefold()) for text in texts for pattern in patterns):
        raise ValueError('这个目录尚未在本会话的用户需求中指定；请让用户明确提供资源目录。')
    if path.is_symlink() or getattr(path.stat(),'st_file_attributes',0)&0x400:raise ValueError('不检索链接或重解析目录。')
    return path


def search(app,scope,root,query='',offset=0,limit=80):
    root=authorize(app,scope,root)
    if type(offset)is not int or offset<0 or type(limit)is not int or not 1<=limit<=150:raise ValueError('检索分页无效。')
    query=str(query)[:120].casefold();terms=[t for t in re.split(r'\s+',query) if t]
    if any(t in query for t in ('怪物','boss','monster')):terms+=['monster','boss','怪物']
    rows=[];visited=0;truncated=False
    for directory,dirs,files in os.walk(root,followlinks=False):
        dirs[:]=sorted(d for d in dirs if d.casefold() not in SKIP and not (Path(directory)/d).is_symlink() and not getattr((Path(directory)/d).stat(),'st_file_attributes',0)&0x400)
        for name in sorted(files):
            visited+=1
            if visited>100000:truncated=True;break
            path=Path(directory)/name
            if path.suffix.lower() not in EXTENSIONS or path.is_symlink() or name.casefold() in PRIVATE or name.casefold().startswith('.env'):continue
            relative=path.relative_to(root).as_posix()
            if terms and not any(t in relative.casefold() for t in terms):continue
            info=path.stat()
            if getattr(info,'st_file_attributes',0)&0x400 or not stat.S_ISREG(info.st_mode):continue
            rows.append(dict(path=relative,bytes=info.st_size,format=path.suffix.lower()[1:]))
        if truncated:break
    return dict(root=str(root),query=query,total=len(rows),offset=offset,items=rows[offset:offset+limit],next_offset=offset+limit if len(rows)>offset+limit else None,
                truncated=truncated,read_only=True,note='只列出真实文件；未看过模型外观。目录名搜索不等于怪物语义识别。需要时继续读取配置映射和模型原件。')


def read(app,scope,root,relative,*,project_id=None):
    root=authorize(app,scope,root)
    path=safe_file(root,relative)
    with path.open('rb') as handle:digest=hashlib.file_digest(handle,'sha256').hexdigest()
    result=dict(root=str(root),path=relative,bytes=path.stat().st_size,sha256=digest,visual_inspection=False)
    if path.suffix.lower()=='.bmd':
        with path.open('rb') as handle:header=handle.read(64)
        if header[:3]!=b'BMD':result.update(format='BMD数据表或其他格式',status='needs_format_adapter')
        else:
            result.update(format='MU BMD模型',version=header[3],status='needs_bmd_preview_adapter')
            try:
                from bmd_reference import preview
                result=preview(app,root,path,result)
            except (OSError,ValueError,struct.error) as exc:result['inspection_error']=str(exc)
        if result.get('preview_files'):
            import shutil
            from chat_attachments import _folder,_slot
            from task_conversation import save
            ident=uuid.uuid5(uuid.NAMESPACE_URL,json.dumps([str(path),digest,scope,result.get('texture_sources')],sort_keys=True)).hex
            folder=_folder(app.root,ident);folder.mkdir(exist_ok=True);attachments=[]
            for i,filename in enumerate(result['preview_files']):
                image=Path(filename);shutil.copyfile(image,_slot(folder,i,image.name))
                attachments.append(dict(name=image.name,size=image.stat().st_size,sha256=hashlib.sha256(image.read_bytes()).hexdigest(),directory=False))
            with app.connection() as db:save(db,dict(id=ident,project_id=scope,role='user',text='资源模型真实参考视图：'+relative,origin='resource_catalog',purpose='resource_reference',status='completed',created_at=time.time(),attachments=attachments,resource_source=result))
            result.update(message_id=ident,indices=list(range(1,len(attachments)+1)),next_step='用bind_reference把已选择的参考视图绑定到制作项目；原模型和纹理未修改。')
        return result
    if path.suffix.lower() in ('.txt','.json','.xml','.csv','.md'):
        with path.open('rb') as handle:data=handle.read(32001)
        result.update(excerpt=data[:32000].decode('utf-8-sig','replace'),truncated=len(data)>32000);return result
    # Import only selected references. The source resource tree remains untouched.
    ident=uuid.uuid5(uuid.NAMESPACE_URL,'resource:'+str(path)+':'+digest+':'+str(scope)).hex
    from task_conversation import find_message,save
    if not find_message(app,ident):
        import shutil
        from chat_attachments import _folder,_slot
        folder=_folder(app.root,ident);folder.mkdir(exist_ok=True)
        from attachment_inspection import dependency_names
        selected={relative:path}
        pending=[relative]
        while pending:
            name=pending.pop();source=selected[name]
            for dependency in dependency_names(source):
                from pathlib import PurePosixPath
                from chat_attachments import relative_name
                relative_name(dependency)
                key=(PurePosixPath(name).parent/dependency).as_posix()
                if key not in selected:
                    selected[key]=safe_file(root,key);pending.append(key)
                if len(selected)>100 or sum(p.stat().st_size for p in selected.values())>500_000_000:raise ValueError('模型及依赖超过100个文件或500MB，请缩小参考范围。')
        attachments=[]
        for i,(name,source) in enumerate(selected.items()):
            with source.open('rb') as handle:sha256=hashlib.file_digest(handle,'sha256').hexdigest()
            shutil.copyfile(source,_slot(folder,i,name))
            attachments.append(dict(name=name,size=source.stat().st_size,sha256=sha256,directory=False))
        message=dict(id=ident,project_id=scope,role='user',text='用户指定目录中的参考资源：'+relative,origin='resource_catalog',purpose='resource_reference',status='completed',created_at=time.time(),
                     attachments=attachments,resource_source=result)
        with app.connection() as db:save(db,message)
    result.update(message_id=ident,index=1,next_step='read_attachment读取真实图像或模型结构；模型依赖缺失时将所属文件夹作为附件导入。')
    if project_id or scope:
        def remember(doc):
            refs=doc.setdefault('resource_references',[])
            if not any(r['sha256']==digest and r['path']==relative for r in refs):refs.append(result)
        app.store.change(project_id or scope,remember)
    return result
