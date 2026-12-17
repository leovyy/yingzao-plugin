"""Export verified title frames into an existing Unity Sprite/Animator profile.

Only templates supplied by the caller are used. Native masters are immutable;
the explicitly sized game derivative has its own pixel and import manifest.
This exports source resources, not a built AssetBundle or gameplay activation.
"""
import hashlib,json,math,re,uuid,zipfile
from pathlib import Path
from PIL import Image
from title_animation import sha,_save_png,inspect as inspect_animation

IDENT=re.compile(r'[A-Za-z][A-Za-z0-9_]{0,79}\Z')


def _guid(text):
    match=re.search(r'^guid: ([a-f0-9]{32})$',text,re.M)
    if not match:raise ValueError('Unity模板缺少GUID。')
    return match[1]


def _field(text,name):
    matches=re.findall(r'^\s*'+re.escape(name)+r': (\S+)\s*$',text,re.M)
    if len(matches)!=1:raise ValueError('Unity模板字段不唯一：'+name)
    return matches[0]


def _set(text,name,value):
    text,n=re.subn(r'^(\s*'+re.escape(name)+r':) [^\r\n]*',lambda m:m[1]+' '+str(value),text,flags=re.M)
    if n!=1:raise ValueError('Unity字段不唯一：'+name)
    return text


def profile(resource_root,reference_folder='01',reference_prefab='Py_ChengHao27'):
    root=Path(resource_root).resolve();art=root/'Art/Model/Prop/chenghao'/reference_folder
    prefab=root/'Res/Model/Chenghao'/(reference_prefab+'.prefab')
    paths=dict(texture=art/'image1.png.meta',clip=art/'NewAnimation.anim',
        clip_meta=art/'NewAnimation.anim.meta',controller=art/'image1.controller',
        controller_meta=art/'image1.controller.meta',folder=art.with_suffix('.meta'),
        prefab=prefab,prefab_meta=prefab.with_suffix('.prefab.meta'))
    texts={key:path.read_text('utf-8-sig') for key,path in paths.items()}
    if (_field(texts['texture'],'spriteMode')!='1' or _field(texts['texture'],'textureType')!='8'
            or '    attribute: m_Sprite\n    path: \n    classID: 212' not in texts['clip']
            or _field(texts['clip'],'m_LoopTime')!='1'):
        raise ValueError('模板不是受支持的单Sprite循环动画。')
    if _guid(texts['controller_meta']) not in texts['prefab'] or _guid(texts['clip_meta']) not in texts['controller']:
        raise ValueError('模板Prefab/Controller/Clip引用不一致。')
    with Image.open(art/'image1.png') as im:size=list(im.size)
    return dict(root=str(root),texts=texts,hashes={key:sha(p) for key,p in paths.items()},
        sprite_size=size,ppu=float(_field(texts['texture'],'spritePixelsToUnits')),
        references=dict(sprite=_guid(texts['texture']),controller=_guid(texts['controller_meta']),clip=_guid(texts['clip_meta'])))


def export(animation_folder,resource_root,*,name,folder_name,game_width=376):
    if not IDENT.fullmatch(name) or not IDENT.fullmatch(folder_name):raise ValueError('需要安全的独立资源名称。')
    if type(game_width) is not int or not 32<=game_width<=2048:raise ValueError('游戏导出宽度无效。')
    source=Path(animation_folder).resolve();inspect_animation(source)
    m=json.loads((source/'animation.json').read_text('utf-8'));p=profile(resource_root)
    binding=dict(animation_sha256=sha(source/'animation.json'),profile_hashes=p['hashes'],name=name,
                 folder_name=folder_name,game_width=game_width,schema=1)
    digest=hashlib.sha256(json.dumps(binding,sort_keys=True).encode()).hexdigest()
    output=source/('unity-'+name)
    if output.exists():
        receipt=json.loads((output/'export.json').read_text('utf-8'))
        if receipt['digest']!=digest:raise ValueError('已有游戏导出绑定其他输入，不覆盖。')
        validate(output)
        archive=source/('游戏称号-'+name+'.zip')
        if not archive.is_file():raise ValueError('已登记游戏导出的归档缺失，请核对原文件。')
        return dict(folder=str(output),archive=str(archive),archive_sha256=sha(archive),reused=True,**receipt)
    def guid(label):return uuid.uuid5(uuid.NAMESPACE_URL,'yingzao-unity:'+digest+':'+label).hex
    output.mkdir();art=output/'Art/Model/Prop/chenghao'/folder_name
    res=output/'Res/Model/Chenghao';art.mkdir(parents=True);res.mkdir(parents=True)
    native_w,native_h=m['canvas'];scale=game_width/native_w
    height=max(1,round(native_h*scale));ppu=p['ppu']*game_width/p['sprite_size'][0]
    frame_guids=[];files={};compression=[]
    for i,row in enumerate(m['frames']):
        if sha(source/row['file'])!=row['sha256']:raise ValueError('原动画帧已变化。')
        filename='image'+str(i+1)+'.png';frame_guids.append(guid(filename))
        with Image.open(source/row['file']) as im:
            # Premultiply before explicit downsampling, avoiding dark alpha fringes.
            image=im.convert('RGBA')
            if image.size!=(game_width,height):
                image=image.convert('RGBa').resize((game_width,height),Image.Resampling.LANCZOS).convert('RGBA')
            compression.append(_save_png(image,art/filename))
        meta=p['texts']['texture'].replace(p['references']['sprite'],frame_guids[-1])
        meta=_set(meta,'spritePixelsToUnits',format(ppu,'.12g'))
        meta=_set(meta,'spriteID',guid('sprite-id-'+filename))
        # PNG is lossless and this derivative must not be silently reduced by import.
        meta=re.sub(r'(^\s*textureCompression:) \d+',r'\g<1> 0',meta,flags=re.M)
        meta=re.sub(r'(^    textureFormat:) -?\d+',r'\g<1> -1',meta,flags=re.M)
        meta=re.sub(r'(^\s*overridden:) \d+',r'\g<1> 0',meta,flags=re.M)
        (art/(filename+'.meta')).write_text(meta,encoding='utf-8')
    clip=p['texts']['clip'];clip=_set(clip,'m_Name',name);fps=m['contract']['fps']
    keys=''.join('    - time: '+format(i/fps,'.9g')+'\n      value: {fileID: 21300000, guid: '+g+', type: 3}\n' for i,g in enumerate(frame_guids))
    clip,n=re.subn(r'(?<=    curve:\n).*?(?=    attribute: m_Sprite)',lambda _:keys,clip,count=1,flags=re.S)
    if n!=1:raise ValueError('无法定位原动画Sprite轨道。')
    mapping=''.join('    - {fileID: 21300000, guid: '+g+', type: 3}\n' for g in frame_guids)
    clip,n=re.subn(r'(?<=    pptrCurveMapping:\n).*?(?=  m_AnimationClipSettings:)',lambda _:mapping,clip,count=1,flags=re.S)
    if n!=1:raise ValueError('无法定位动画Sprite映射。')
    clip=_set(_set(clip,'m_SampleRate',fps),'m_StopTime',format(len(frame_guids)/fps,'.9g'))
    clip=_set(clip,'m_LoopTime','1' if m['contract'].get('loop',True) else '0')
    (art/'NewAnimation.anim').write_text(clip,encoding='utf-8')
    (art/'NewAnimation.anim.meta').write_text(p['texts']['clip_meta'].replace(p['references']['clip'],guid('clip')),encoding='utf-8')
    controller=p['texts']['controller'].replace(p['references']['clip'],guid('clip'))
    controller=controller.replace('m_Name: New Animation','m_Name: '+name).replace('m_Name: image1','m_Name: '+name)
    (art/'image1.controller').write_text(controller,encoding='utf-8')
    (art/'image1.controller.meta').write_text(p['texts']['controller_meta'].replace(p['references']['controller'],guid('controller')),encoding='utf-8')
    (art.with_suffix('.meta')).write_text(p['texts']['folder'].replace(_guid(p['texts']['folder']),guid('folder')),encoding='utf-8')
    prefab=p['texts']['prefab'].replace(p['references']['sprite'],frame_guids[0]).replace(p['references']['controller'],guid('controller'))
    prefab=_set(prefab,'m_Name',name) if len(re.findall(r'^  m_Name:',prefab,re.M))==1 else prefab.replace('m_Name: Py_ChengHao27','m_Name: '+name,1)
    prefab=_set(prefab,'m_Size','{x: '+format(game_width/ppu,'.9g')+', y: '+format(height/ppu,'.9g')+'}')
    (res/(name+'.prefab')).write_text(prefab,encoding='utf-8')
    (res/(name+'.prefab.meta')).write_text(p['texts']['prefab_meta'].replace(_guid(p['texts']['prefab_meta']),guid('prefab')),encoding='utf-8')
    for path in sorted(output.rglob('*')):
        if path.is_file():files[path.relative_to(output).as_posix()]=sha(path)
    internal={_guid(path.read_text('utf-8')) for path in output.rglob('*.meta')}
    refs=set(re.findall(r'guid: ([a-f0-9]{32})',prefab+controller+clip))
    receipt=dict(digest=digest,binding=binding,files=files,loop=m['contract'].get('loop',True),frames=len(frame_guids),fps=fps,duration_seconds=len(frame_guids)/fps,
        canvas=[game_width,height],native_canvas=m['canvas'],adaptation=dict(method='identity_copy_no_resize' if [game_width,height]==m['canvas'] else 'explicit_premultiplied_lanczos',ideal_uniform_scale=scale,pixel_rounding=[game_width,height]!=m['canvas'],source_preserved=True),
        pixels_per_unit=ppu,world_width=game_width/ppu,reference_world_width=p['sprite_size'][0]/p['ppu'],frame_guids=frame_guids,
        prefab='Res/Model/Chenghao/'+name+'.prefab',art_folder='Art/Model/Prop/chenghao/'+folder_name,
        resource_path='Model/Chenghao/'+name,external_inherited_guids=sorted(refs-internal),
        compression=dict(lossless_png=True,before_bytes=sum(c['before_bytes'] for c in compression),after_bytes=sum(c['after_bytes'] for c in compression)),
        built_asset_bundle=False,gameplay_configuration_changed=False,engine_acceptance=False)
    (output/'export.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'接入说明.txt').write_text(name+'：'+str(len(frame_guids))+'帧称号动画\n将本包Art与Res合并到同一资源根目录，保留.meta。不要覆盖原01。\n资源路径：'+receipt['resource_path']+'\nPrefab已引用Animator、Clip与'+str(len(frame_guids))+'张Sprite；材质及Shader脚本沿用原01对应Prefab。\n原图不变，游戏版为显式等比缩小派生，PPU调整后显示宽度与原01相同。\n这是Unity源资源，不是AssetBundle；还需通过现有资源工具导入/打包，并在目标称号的模型资源配置中关联该路径。未改动服务器/称号发放配置，未执行游戏内验收。\n',encoding='utf-8')
    validate(output)
    archive=source/('游戏称号-'+name+'.zip')
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for path in sorted(output.rglob('*')):
            if path.is_file():z.write(path,path.relative_to(output).as_posix())
    return dict(folder=str(output),archive=str(archive),archive_sha256=sha(archive),**receipt)


def validate(output):
    output=Path(output).resolve();r=json.loads((output/'export.json').read_text('utf-8'))
    for name,value in r['files'].items():
        p=(output/name).resolve()
        if not p.is_relative_to(output) or sha(p)!=value:raise ValueError('游戏资源指纹或路径不符。')
    metas=[_guid(p.read_text('utf-8')) for p in output.rglob('*.meta')]
    if len(metas)!=len(set(metas)):raise ValueError('游戏资源GUID重复。')
    art=output/r['art_folder'];clip=(art/'NewAnimation.anim').read_text('utf-8')
    track=clip.split('    curve:\n',1)[1].split('    attribute:',1)[0]
    keys=re.findall(r'- time: ([0-9.eE+-]+)\n      value: \{fileID: 21300000, guid: ([a-f0-9]{32}), type: 3\}',track)
    if len(keys)!=r['frames'] or [g for _,g in keys]!=r['frame_guids']:raise ValueError('Unity动画帧序不符。')
    if any(abs(float(t)-i/r['fps'])>1e-7 for i,(t,_) in enumerate(keys)):raise ValueError('Unity动画时间不符。')
    if float(_field(clip,'m_StopTime'))!=r['duration_seconds'] or _field(clip,'m_LoopTime')!=('1' if r.get('loop',True) else '0'):raise ValueError('Unity循环设置或时长不符。')
    distinct=set()
    for i,g in enumerate(r['frame_guids']):
        p=art/('image'+str(i+1)+'.png');meta=Path(str(p)+'.meta').read_text('utf-8')
        if _guid(meta)!=g or not math.isclose(float(_field(meta,'spritePixelsToUnits')),r['pixels_per_unit'],rel_tol=1e-10):raise ValueError('Sprite引用或PPU不符。')
        with Image.open(p) as im:
            if im.mode!='RGBA' or list(im.size)!=r['canvas'] or im.getchannel('A').getextrema()[0]!=0:raise ValueError('游戏帧尺寸或透明信息不符。')
            distinct.add(hashlib.sha256(im.tobytes()).hexdigest())
    if len(distinct)<2:raise ValueError('游戏缩小后全部静态，不能当作动画。')
    texts='\n'.join(p.read_text('utf-8') for p in output.rglob('*') if p.suffix in ('.prefab','.anim','.controller'))
    if set(re.findall(r'guid: ([a-f0-9]{32})',texts))-set(metas)-set(r['external_inherited_guids']):raise ValueError('Unity资源存在未声明引用。')
    if not math.isclose(r['world_width'],r['reference_world_width']):raise ValueError('游戏称号显示宽度变化。')
    return dict(ok=True,frames=r['frames'],canvas=r['canvas'],unique_guids=len(metas),unique_frames=len(distinct),reference_graph=True,loop_seconds=r['duration_seconds'],engine_acceptance=False)


def install_new(output,resource_root):
    """Add exactly two new resource roots; never overwrite an existing title."""
    import shutil
    output=Path(output).resolve();root=Path(resource_root).resolve();proof=validate(output)
    r=json.loads((output/'export.json').read_text('utf-8'))
    names=[r['art_folder'],r['art_folder']+'.meta',r['prefab'],r['prefab']+'.meta']
    targets=[root/name for name in names]
    if any(p.exists() for p in targets):raise ValueError('目标称号资源已存在，不覆盖；请核对原安装。')
    if any(p.is_symlink() for p in [root,root/'Art',root/'Res',targets[0].parent,targets[2].parent]):raise ValueError('目标含链接。')
    for name,target in zip(names,targets):
        source=output/name
        if source.is_dir():shutil.copytree(source,target)
        else:
            with target.open('xb') as out:out.write(source.read_bytes())
    for name,value in r['files'].items():
        if sha(root/name)!=value:raise ValueError('复制后的游戏资源指纹不符，保留现场。')
    return dict(installed=[str(p) for p in targets],resource_path=r['resource_path'],validation=proof,gameplay_configuration_changed=False,built_asset_bundle=False)


def export_task(app,pid,resource_root,*,name,folder_name,request_id,game_width=376,install=False,use_compact=False):
    """Version-bound local task step. A duplicate request never reinstalls files."""
    from title_animation import contract
    from production_budget import ProjectBudget
    if not isinstance(request_id,str) or not 1<=len(request_id)<=160:raise ValueError('需要稳定的游戏导出编号。')
    owner='title-unity:'+hashlib.sha256(request_id.encode()).hexdigest()
    app.store.acquire_execution(pid,owner,'configured_api')
    try:
        with app.store.execution_scope(owner):
            project=app.store.get(pid)
            design=next(v for v in project['design_versions'] if v['id']==project['design_version'])
            matching=[v for v in project.get('title_animations',[]) if v['input_revision']==project['input_revision'] and v['source_sha256']==design['sha256'] and
                      contract(json.loads(Path(v['manifest']).read_text('utf-8'))['contract'])==contract(project['settings']['title_animation'])]
            if not matching:raise ValueError('缺少与当前输入一致的称号动画。')
            native=matching[-1]
            source_folder=native['folder']
            if use_compact:
                compact=native.get('compact_runtime')
                if not compact or compact['canvas'][0]!=game_width:raise ValueError('Requested game width must match the verified compact runtime.')
                compact_path=Path(compact['folder']).resolve()
                if not compact_path.is_relative_to(Path(native['folder']).resolve()) or sha(compact_path/'animation.json')!=compact['sha256']:
                    raise ValueError('Compact animation provenance changed.')
                inspect_animation(compact_path);source_folder=str(compact_path)
            if ProjectBudget(app.store,pid).snapshot()['reserved']:raise ValueError('还有在途请求，不能并行改写交付。')
            binding=dict(animation_key=native['key'],resource_root=str(Path(resource_root).resolve()),name=name,folder_name=folder_name,game_width=game_width,install=install)
            if use_compact:binding['compact_animation_sha256']=sha(Path(source_folder)/'animation.json')
            fingerprint=hashlib.sha256(json.dumps(binding,sort_keys=True).encode()).hexdigest()
            previous=next((v for v in project.get('title_game_exports',[]) if v['request_id']==request_id),None)
            if previous:
                if previous['fingerprint']!=fingerprint:raise ValueError('游戏导出编号已绑定其他输入。')
                validate(previous['folder'])
                if sha(previous['archive'])!=previous['archive_sha256']:raise ValueError('游戏归档已变化。')
                return dict(previous,reused=True)
            rid=app.store.start(pid,'title_unity_export',input_revision=project['input_revision'])
            try:
                game=export(source_folder,resource_root,name=name,folder_name=folder_name,game_width=game_width)
                fresh=app.store.get(pid)
                if fresh['input_revision']!=project['input_revision'] or fresh['design_version']!=project['design_version']:raise ValueError('输入变化，未发布游戏资源。')
                if install:game['installation']=install_new(game['folder'],resource_root)
                result=dict(game,request_id=request_id,fingerprint=fingerprint,input_revision=project['input_revision'],animation_key=native['key'],model_calls=0)
                def publish(doc):
                    if doc['input_revision']!=project['input_revision'] or doc['design_version']!=project['design_version']:raise ValueError('输入变化，未替换当前游戏交付。')
                    doc.setdefault('title_game_exports',[]).append(result)
                    next(v for v in doc['title_animations'] if v['key']==native['key'])['unity_game']={k:result[k] for k in ('folder','archive','archive_sha256','resource_path','frames','fps','canvas','pixels_per_unit','engine_acceptance')}
                    app.store.event(doc,'Unity称号源资源已核对'+('并新增入库' if install else '并归档')+'；Prefab、Controller、Clip与Sprite引用一致；未打包发布或改发放配置。')
                app.store.change(pid,publish)
                app.store.finish(pid,rid,extra=dict(delivery=result,model_calls=0))
                app.store.change(pid,lambda d:d.update(phase='production_complete'))
                return result
            except Exception as exc:
                app.store.finish(pid,rid,error=str(exc));raise
    finally:app.store.release_execution(pid,owner,force=True)
