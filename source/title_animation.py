from code_assets import code_asset
"""Fixed-glyph title lighting: native pixels, periodic effects, verified atlas."""
import hashlib,io,json,math,time,zipfile
from pathlib import Path
import numpy as np
from PIL import Image,ImageFilter

RENDERER='title-light-v7'
DEFAULT=dict(frames=16,fps=8,seed=17,padding=24,trim=True,flames=True,motion='surface_flow',
             glow_color=[1,.43,.06],shine_color=[1,.92,.55],effect_style='glitter',runtime_size=None,loop=True)
def contract(value=None):
    if not isinstance(value,dict) or set(value)-set(DEFAULT):raise ValueError('称号动画参数无效。')
    c={**DEFAULT,**value}
    if c['runtime_size'] is not None and (not isinstance(c['runtime_size'],list) or len(c['runtime_size'])!=2 or any(type(v) is not int or not 1<=v<=4096 for v in c['runtime_size'])):raise ValueError('运行时尺寸须为明确的正整数宽高。')
    for k,lo,hi in [('frames',8,64),('fps',1,60),('seed',0,2147483647),('padding',16,128)]:
        if type(c[k]) is not int or not lo<=c[k]<=hi:raise ValueError('称号动画参数越界：'+k)
    if type(c['trim']) is not bool:raise ValueError('trim须为布尔值。')
    if type(c['flames']) is not bool:raise ValueError('flames须为布尔值。')
    if c['motion'] not in ('surface_flow','legacy_overlay'):raise ValueError('不支持的称号材质运动。')
    if c['effect_style'] not in ('glitter','sword_gate','sword_thread'):raise ValueError('不支持的称号叙事动画。')
    if c['effect_style']=='sword_gate' and c['flames']:raise ValueError('剑开天门冷色时序不能同时叠加火焰。')
    if type(c['loop']) is not bool:raise ValueError('loop须为布尔值。')
    if c['effect_style']=='sword_thread' and c['flames']:raise ValueError('横贯冷色时序不叠加火焰。')
    for key in ('glow_color','shine_color'):
        value=c[key]
        if (not isinstance(value,list) or len(value)!=3 or
                any(type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=1 for n in value)):
            raise ValueError('光效颜色须为三个0～1的有限RGB数值：'+key)
        c[key]=list(value)
    return c

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _save_png(image,path):
    from compression_pipeline import optimize_png
    buffer=io.BytesIO();image.save(buffer,'PNG')
    data,proof=optimize_png(buffer.getvalue())
    Path(path).write_bytes(data)
    return proof


def _fire_setup(arr,rng):
    """Derive effect placement from warm pixels; never remove source pixels."""
    alpha=arr[:,:,3];h,w=alpha.shape;yy,xx=np.mgrid[:h,:w]
    red=(arr[:,:,0]>arr[:,:,1]*1.35)&(arr[:,:,0]>arr[:,:,2]*1.5)&(alpha>.15)
    glyph=(arr[:,:,0]>.65)&(arr[:,:,1]>.55)&(arr[:,:,2]>.23)&(alpha>.2)
    protect=np.array(Image.fromarray(np.uint8(glyph*255)).filter(ImageFilter.MaxFilter(9)),dtype=np.float32)/255
    mask=red*alpha
    points=np.argwhere(red)
    if not len(points):points=np.argwhere(alpha>.7)
    anchors=[]
    for start in np.linspace(0,w,19,dtype=int)[:-1]:
        candidates=points[(points[:,1]>=start)&(points[:,1]<start+w/18)]
        if len(candidates):
            sy,sx=candidates[np.argmin(candidates[:,0])]
            anchors.append((float(sy),float(sx),float(rng.random()),float(rng.uniform(14,38)),int(rng.integers(1,4))))
    embers=[(*points[rng.integers(len(points))],float(rng.random()),int(rng.integers(1,3))) for _ in range(24)]
    return dict(mask=mask,protect=protect,anchors=anchors,embers=embers,xx=xx,yy=yy)


def _fire_layer(arr,setup,t):
    h,w=arr.shape[:2];xx,yy=setup['xx'],setup['yy'];phase=2*math.pi*t
    # Periodic curl/advection affects the new fire layer only, never the lettering.
    dx=9*np.sin(yy*.045+phase)+4*np.sin(xx*.026-phase*2)
    dy=9+7*np.sin(xx*.037+phase*2)+3*np.cos(yy*.025-phase)
    sx=np.rint(xx-dx).astype(int);sy=np.rint(yy+dy).astype(int)
    valid=(sx>=0)&(sx<w)&(sy>=0)&(sy<h);sx=np.clip(sx,0,w-1);sy=np.clip(sy,0,h-1)
    energy=setup['mask'][sy,sx]*valid*.55
    for ay,ax,offset,length,freq in setup['anchors']:
        distance=(ay-yy)/length
        active=(distance>0)&(distance<1.6)
        center=ax+9*np.sin(distance*3.4+phase*freq+offset*6.28)*np.clip(distance,0,1)
        width=np.maximum(1.1,5*(1-distance*.62))
        tongue=np.exp(-((xx-center)/width)**2)*np.clip(1-distance/1.6,0,1)*active
        energy=np.maximum(energy,tongue*(.46+.19*np.sin(phase*freq+offset*6.28)))
    sparks=np.zeros((h,w),dtype=np.float32)
    for ay,ax,offset,freq in setup['embers']:
        life=(t*freq+offset)%1
        px=ax+11*math.sin(phase*freq+offset*6.28);py=ay-48*life
        fade=math.sin(math.pi*life)**2
        sparks=np.maximum(sparks,np.exp(-((xx-px)/1.3)**2-((yy-py)/2.2)**2)*fade*.8)
    energy=np.maximum(energy,sparks)*(1-setup['protect'])
    layer=np.zeros_like(arr);layer[:,:,0]=1;layer[:,:,1]=.16+.55*np.clip(energy,0,1);layer[:,:,2]=.018
    layer[:,:,3]=np.clip(energy,0,.85)
    return Image.fromarray(np.uint8(layer*255))

def render(source,folder,spec,*,on_progress=None,layer_sources=None,variant=None):
    c=contract(spec);folder=Path(folder)
    with Image.open(source) as im:base=im.convert('RGBA')
    layered=None
    if layer_sources:
        if c['effect_style']=='sword_thread':
            from title_thread_motion import load_layers
        elif 'sword' in layer_sources:
            from title_resonance_motion import load_layers
        else:
            from title_layer_motion import load_layers
        layered=load_layers(layer_sources,base.size)
        base=Image.alpha_composite(layered['gate'],layered['letters'])
    a=base.getchannel('A');bbox=a.getbbox()
    if not bbox or a.getextrema()[0]==255:raise ValueError('需要真实透明、非空称号底图；不按颜色抠图。')
    rect=list(bbox if c['trim'] and layered is None else (0,0,*base.size))
    # Explicit alpha-bound crop plus transparent padding; never resize the source.
    crop=base.crop(tuple(rect));p=c['padding'];w,h=crop.width+2*p,crop.height+2*p
    if w*h*c['frames']>64*1024*1024 or max(w,h)>4096:raise ValueError('称号序列超出本机像素预算。')
    folder.mkdir(parents=True,exist_ok=False)
    steps=[];entries=[]
    def notify(stage,completed=0):
        now=time.time()
        if not steps or steps[-1]['stage']!=stage:steps.append(dict(stage=stage,at=now))
        if on_progress:on_progress(dict(stage=stage,status='completed' if stage=='completed' else 'running',completed=completed,total=c['frames'],canvas=[w,h],frames=list(entries),steps=list(steps),updated_at=now))
    notify('animation_prepare')
    locked=Image.new('RGBA',(w,h));locked.paste(crop,(p,p))
    arr=np.array(locked,dtype=np.float32)/255;alpha=arr[:,:,3];yy,xx=np.mgrid[:h,:w]
    blurred=np.array(locked.getchannel('A').filter(ImageFilter.GaussianBlur(5)),dtype=np.float32)/255
    rng=np.random.default_rng(c['seed']);points=np.argwhere(alpha>.7)
    if not len(points):raise ValueError('称号缺少可见主体。')
    stars=[(*points[rng.integers(len(points))],float(rng.random()),int(rng.integers(2,5))) for _ in range(14)]
    fire=_fire_setup(arr,rng) if c['flames'] else None
    from title_surface_motion import setup as surface_setup,frame as surface_frame
    surface=surface_setup(arr) if c['flames'] and c['motion']=='surface_flow' else None
    frames=[];compression={}
    compression['base-locked.png']=_save_png(locked,folder/'base-locked.png')
    for i in range(c['frames']):
        t=i/c['frames'];wave=(1-math.cos(2*math.pi*t))/2
        if layered is not None:
            if c['effect_style']=='sword_thread':
                from title_thread_motion import frame as layer_frame
            elif 'sword' in layer_sources:
                from title_resonance_motion import frame as layer_frame
            else:
                from title_layer_motion import frame as layer_frame
            full=layer_frame(layered,t)
            frame=Image.new('RGBA',(w,h));frame.paste(full.crop(tuple(rect)),(p,p))
            name=f'frame-{i:04d}.png';compression[name]=_save_png(frame,folder/name)
            entries.append(dict(index=i,file=name,sha256=sha(folder/name),duration_ms=round((i+1)*1000/c['fps'])-round(i*1000/c['fps'])))
            frames.append(frame);notify('animation_frames',i+1)
            continue
        if c['effect_style']=='sword_gate':
            from title_sword_motion import layer,glyph_light,gate_material
            frame=Image.alpha_composite(gate_material(locked,t,rect,p,base.size),layer(arr.shape,t,rect,p,base.size))
            frame=Image.alpha_composite(frame,glyph_light(arr,t))
            name=f'frame-{i:04d}.png';compression[name]=_save_png(frame,folder/name)
            entries.append(dict(index=i,file=name,sha256=sha(folder/name),duration_ms=round((i+1)*1000/c['fps'])-round(i*1000/c['fps'])))
            frames.append(frame);notify('animation_frames',i+1)
            continue
        glow=np.zeros_like(arr);glow[:,:,:3]=c['glow_color'];glow[:,:,3]=blurred*(.18+.30*wave)
        material=surface_frame(arr,surface,t) if surface is not None else locked
        frame=Image.alpha_composite(Image.fromarray(np.uint8(np.clip(glow,0,1)*255)),material)
        if fire is not None and surface is None:frame=Image.alpha_composite(frame,_fire_layer(arr,fire,t))
        # Periodic shine exits entirely before wrapping; letters never translate/scale.
        center=-w*.3+t*w*1.6;band=np.exp(-((xx+yy*.25-center)/(max(12,w*.045)))**2)
        effect=np.zeros_like(arr);effect[:,:,:3]=c['shine_color'];effect[:,:,3]=band*alpha*(.12 if surface is not None else .72)
        spark=np.zeros((h,w),dtype=np.float32)
        for sy,sx,phase,freq in stars:
            strength=max(0,math.cos(2*math.pi*(t*freq+phase)))**12
            dx,dy=xx-sx,yy-sy
            cross=np.exp(-(dx/1.2)**2-(dy/9)**2)+np.exp(-(dy/1.2)**2-(dx/9)**2)
            spark=np.maximum(spark,cross*strength*.85)
        effect[:,:,3]=np.maximum(effect[:,:,3],np.clip(spark,0,1))
        frame=Image.alpha_composite(frame,Image.fromarray(np.uint8(np.clip(effect,0,1)*255)))
        name=f'frame-{i:04d}.png';compression[name]=_save_png(frame,folder/name)
        entries.append(dict(index=i,file=name,sha256=sha(folder/name),duration_ms=round((i+1)*1000/c['fps'])-round(i*1000/c['fps'])))
        frames.append(frame)
        notify('animation_frames',i+1)
    notify('animation_atlas',c['frames'])
    from title_atlas import build
    atlas=build(frames,entries,folder,lambda name,image:_save_png(image,folder/name),fps=c['fps'],loop=c['loop']);compression.update(atlas['compression'])
    durations=[e['duration_ms'] for e in entries]
    from compression_pipeline import optimize_animation
    for name,fmt,options in [('preview.webp','WEBP',dict(lossless=True,exact=True)),('preview.png','PNG',dict(disposal=0,blend=0))]:
        notify('animation_compress',c['frames'])
        buffer=io.BytesIO();frames[0].save(buffer,fmt,save_all=True,append_images=frames[1:],duration=durations,loop=0 if c['loop'] else 1,**options)
        data,compression[name]=optimize_animation(buffer.getvalue())
        (folder/name).write_bytes(data)
    (folder/'preview.html').write_text('<!doctype html><meta charset="utf-8"><title>称号序列预览</title><style>body{background:#111827;color:#eee;font:16px system-ui}img{max-width:100%;background:repeating-conic-gradient(#292d35 0 25%,#20242c 0 50%) 0/20px 20px}</style><h1>固定字形 · 流光 · 闪星</h1><img src="preview.webp"><p>透明 RGBA / '+str(c['fps'])+' FPS / 循环；atlas.json 含原尺寸坐标，不裁边、不旋转。</p>',encoding='utf-8')
    totals=dict(before_bytes=sum(r['before_bytes'] for r in compression.values()),after_bytes=sum(r['after_bytes'] for r in compression.values()))
    manifest=dict(schema=1,renderer=RENDERER,contract=c,canvas=[w,h],frames=entries,source_sha256=sha(source),source_size=list(base.size),source_rect=rect,source_offset=[p,p],native_scale=1,duration_seconds=c['frames']/c['fps'],created_at=time.time(),human_approved=False,compression=dict(lossless=True,files=compression,**totals),files={n:sha(folder/n) for n in atlas['files']+['preview.webp','preview.png','base-locked.png','preview.html']})
    if variant:
        if not isinstance(variant,dict) or not isinstance(variant.get('id'),str) or not isinstance(variant.get('name'),str):raise ValueError('动画版本标签需要真实编号与名称。')
        manifest.update(variant_id=variant['id'],variant_name=variant['name'])
    if layered is not None:
        manifest['renderer']='title-horizontal-sword-thread-1' if c['effect_style']=='sword_thread' else 'title-sword-glyph-resonance-1' if 'sword' in layer_sources else 'title-layered-sword-gate-1'
        manifest['layer_sources']={key:dict(file=str(path),sha256=sha(path)) for key,path in layer_sources.items()}
        manifest['layer_offsets']={'letters':layered['source_offset'],'gate':layered['gate_offset']}
        manifest['layer_choreography']=('Complete physical sword thrusts from left through the four frozen glyphs, each reacts on contact; decisive stop, one damped recoil and settled hold; gate explicitly excluded.' if c['effect_style']=='sword_thread' else 'Actual tip-down sword thrusts vertically with acceleration and impact hold; all four glyphs deform with ink-contour energy; split gate opens then recovers.' if 'sword' in layer_sources else 'Independent left/right gates translate apart and return; native lettering remains fixed; sword cleaves center.')
        if 'sword' in layer_sources:
            manifest['glyph_cuts']=layered['glyph_cuts']
            manifest['compact_layout']=dict(layered['layout'],runtime_target=list(c.get('runtime_size') or [188,88]),reference_native=[188,88])
            manifest['sword_transform']=dict(pivot='horizontal center, bottom tip of actual-alpha bounds',timeline='vertical: anticipation .10-.20; accelerated down-thrust .20-.35; impact .35-.52; withdraw .52-.74',perspective_scale=[.28,.28],letter_source_scale=layered['layout']['letters']['uniform_scale'],palette='measured ice-reference cyan-white; source alpha unchanged')
    if c['effect_style']=='sword_thread':
        manifest['excluded_layers']=['gate'];manifest['sword_transform']=dict(direction='left_to_right',pivot='rightmost physical tip',timeline='anticipation0-.15; accelerating thrust .15-.60; stop recoil .60-.82; settled hold .82-1',final_full_sword_inside=True);manifest['loop']=c['loop']
    notify('animation_validate',c['frames'])
    manifest['process_steps']=list(steps)
    (folder/'animation.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    inspect(folder)
    notify('animation_package',c['frames'])
    with zipfile.ZipFile(folder/'称号动画.zip','w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for path in sorted(folder.iterdir()):
            if path.suffix!='.zip':z.write(path,path.name)
    runtime_package(folder)
    notify('completed',c['frames'])
    return manifest

def inspect(folder):
    folder=Path(folder);m=json.loads((folder/'animation.json').read_text(encoding='utf-8'));c=contract(m['contract'])
    if len(m['frames'])!=c['frames'] or m['duration_seconds']!=c['frames']/c['fps']:raise ValueError('序列帧数或时长不符。')
    def file(name):
        p=(folder/name).resolve()
        if p.parent!=folder.resolve():raise ValueError('图集路径越界。')
        return p
    spec=json.loads(file('atlas.json').read_text(encoding='utf-8'));unique=set()
    visible_frames=[];differences=[];first=None;previous=None
    def visible_digest(image):
        pixels=np.array(image)
        pixels[pixels[:,:,3]==0]=0
        return hashlib.sha256(pixels).digest()
    atlas=None;atlas_name=None
    try:
        for i,e in enumerate(m['frames']):
            if i!=e['index'] or sha(file(e['file']))!=e['sha256']:raise ValueError('序列文件变更。')
            if e['duration_ms']!=round((i+1)*1000/c['fps'])-round(i*1000/c['fps']):raise ValueError('序列帧时长变化。')
            with Image.open(file(e['file'])) as im:
                # Lossless PNG optimizers may encode exact RGBA as a palette+tRNS.
                if list(im.size)!=m['canvas'] or ('A' not in im.getbands() and 'transparency' not in im.info):raise ValueError('帧尺寸或alpha不符。')
                im=im.convert('RGBA')
                region=spec['frames'][e['file']];name=region.get('image',spec['meta']['image'])
                allowed={p['image'] for p in spec['meta'].get('pages',[{'image':spec['meta']['image']}])}
                if name not in allowed:raise ValueError('Frame references an undeclared atlas page.')
                if name!=atlas_name:
                    if atlas is not None:atlas.close()
                    with Image.open(file(name)) as raw:atlas=raw.convert('RGBA')
                    atlas_name=name
                    if max(atlas.size)>8192:raise ValueError('Atlas page exceeds supported extent.')
                r=region['frame'];part=atlas.crop((r['x'],r['y'],r['x']+r['w'],r['y']+r['h']))
                if part.tobytes()!=im.tobytes():raise ValueError('图集回切像素不一致。')
                unique.add(hashlib.sha256(im.tobytes()).hexdigest())
                visible_frames.append(visible_digest(im))
                current=np.asarray(im).astype(np.int16)
                if previous is None:first=current
                else:differences.append(float(np.abs(current-previous).mean()))
                previous=current
    finally:
        if atlas is not None:atlas.close()
    if len(unique)<2:raise ValueError('所有帧完全相同，不能将静态图作为动画。')
    for n,h in m['files'].items():
        if sha(file(n))!=h:raise ValueError('产物指纹不符。')
    differences.append(float(np.abs(first-previous).mean()))
    from PIL import ImageSequence
    expected=[e['duration_ms'] for e in m['frames']]
    ends=np.cumsum(expected)
    for n in ('preview.webp','preview.png'):
        with Image.open(file(n)) as preview:
            if preview.info.get('loop')!=(0 if c['loop'] else 1):raise ValueError('预览循环设置变化。')
            elapsed=0
            for f in ImageSequence.Iterator(preview):
                if list(f.size)!=m['canvas']:raise ValueError('预览画布与序列尺寸不符。')
                signature=visible_digest(f.convert('RGBA'))
                delay=round(f.info.get('duration',0))
                if delay<=0 or elapsed+delay>ends[-1]:raise ValueError('预览实际帧时长不符。')
                start=ends.searchsorted(elapsed,side='right')
                last=ends.searchsorted(elapsed+delay,side='left')
                if any(h!=signature for h in visible_frames[start:last+1]):raise ValueError('预览可见像素不符。')
                elapsed+=delay
            if elapsed!=ends[-1]:raise ValueError('预览实际帧时长不符。')
    if c['loop'] and differences[-1]>max(differences[:-1])*1.25:raise ValueError('循环接缝异常。')
    redundant=[i for i in range(1,len(visible_frames)) if visible_frames[i]==visible_frames[i-1]]
    return dict(ok=True,frames=len(visible_frames),canvas=m['canvas'],atlas_roundtrip=True,preview_roundtrip=True,preview_timing=True,unique_frames=len(unique),consecutive_identical_visible_frames=redundant,loop_seam_mae=differences[-1],largest_adjacent_mae=max(differences),native_scale=m.get('native_scale',1))


def runtime_package(folder):
    """Small engine handoff; previews and redundant frame files stay in full ZIP."""
    folder=Path(folder);m=json.loads((folder/'animation.json').read_text('utf-8'))
    from title_atlas import artifacts
    files={name:sha(folder/name) for name in artifacts(folder)}
    if any(m['files'].get(name)!=value for name,value in files.items()):raise ValueError('图集已变化，不生成运行时包。')
    metadata=dict(schema=1,renderer=m['renderer'],frames=len(m['frames']),fps=m['contract']['fps'],duration_seconds=m['duration_seconds'],loop=m['contract'].get('loop',True),
        canvas=m['canvas'],source_sha256=m['source_sha256'],source_rect=m['source_rect'],source_offset=m['source_offset'],native_scale=1,files=files,human_approved=False,engine_acceptance=False)
    archive=folder/'精灵图集-运行时.zip'
    if archive.exists():
        with zipfile.ZipFile(archive) as z:
            if set(z.namelist())!=set(files)|{'runtime.json'} or json.loads(z.read('runtime.json'))!=metadata:raise ValueError('原运行时包与当前图集不一致，不覆盖。')
            if any(hashlib.sha256(z.read(name)).hexdigest()!=value for name,value in files.items()):raise ValueError('运行时包内图集指纹不符。')
    else:
        with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
            for name in files:z.write(folder/name,name)
            z.writestr('runtime.json',json.dumps(metadata,ensure_ascii=False,indent=2))
    return dict(runtime_archive=str(archive),runtime_sha256=sha(archive),runtime_bytes=archive.stat().st_size)

def prepare(app,pid):
    from creative_delivery import sources,_unchanged
    project,rows=sources(app,pid)
    composition=project.get('title_layer_composition')
    layer_sources=None
    if composition:
        if len(rows)!=(3 if composition.get('schema')==2 else 2) or set(composition[k] for k in (('letters','gate','sword') if composition.get('schema')==2 else ('letters','gate')))!={r['asset']['id'] for r in rows}:raise ValueError('分层称号需要已绑定的完整字标与天门两件素材。')
        layer_sources={key:next(r['path'] for r in rows if r['asset']['id']==composition[key]) for key in (('letters','gate','sword') if composition.get('schema')==2 else ('letters','gate'))}
    elif len(rows)!=1:raise ValueError('称号动画只接受一个固定底图或明确绑定的分层结构。')
    c=contract(project['settings']['title_animation']);row=rows[0]
    implementation=[sha(code_asset('title_animation.py'))]
    if c['runtime_size']:implementation.append(sha(code_asset('title_compact_runtime.py')))
    key=hashlib.sha256(json.dumps([RENDERER,project['input_revision'],[(r['version']['id'],r['version']['sha256']) for r in rows],c,composition,sha(code_asset('title_thread_motion.py' if c['effect_style']=='sword_thread' else 'title_resonance_motion.py' if composition.get('schema')==2 else 'title_layer_motion.py')) if composition else None,implementation],sort_keys=True).encode()).hexdigest()[:24]
    old=next((r for r in project.get('title_animations',[]) if r['key']==key),None)
    if old:inspect(old['folder']);return old
    folder=app.root/'creative-delivery'/pid/('title-'+key)
    if folder.exists():raise ValueError('原动画目录已存在但未登记，请核对而非覆盖。')
    rid=app.store.start(pid,'title_animation',input_revision=project['input_revision'])
    started=time.time()
    def progress(value):
        def save(doc):
            doc['animation_progress']=dict(value,key=key,folder=str(folder),input_revision=project['input_revision'],
                source_sha256=row['version']['sha256'],contract=c,started_at=started)
            run=next(r for r in doc['runs'] if r['id']==rid);run['activity_stage']=value['stage']
        app.store.change(pid,save)
    try:
        manifest=render(row['path'],folder,c,on_progress=progress,layer_sources=layer_sources,variant=project.get('active_title_variant'));_unchanged(app,pid,rows)
        fresh=app.store.get(pid)
        if fresh['input_revision']!=project['input_revision'] or contract(fresh['settings']['title_animation'])!=c:raise ValueError('动画参数在处理期间变化，未发布混合版本。')
        result=dict(key=key,folder=str(folder),archive=str(folder/'称号动画.zip'),sha256=sha(folder/'称号动画.zip'),manifest=str(folder/'animation.json'),kind='title_animation',source_sha256=row['version']['sha256'],input_revision=project['input_revision'],renderer=manifest['renderer'],frames=c['frames'],fps=c['fps'],compression={k:manifest['compression'][k] for k in ('before_bytes','after_bytes','lossless')},**runtime_package(folder))
        if project.get('active_title_variant'):
            variant=project['active_title_variant'];result.update(variant_id=variant['id'],variant_name=variant['name'],source_versions=[dict(asset_id=r['asset']['id'],version_id=r['version']['id'],sha256=r['version']['sha256']) for r in rows])
        if c['runtime_size']:
            from title_compact_runtime import export
            progress(dict(stage='animation_runtime',status='running',completed=c['frames'],total=c['frames'],canvas=manifest['canvas'],frames=manifest['frames'],steps=manifest.get('process_steps',[])+[dict(stage='animation_runtime',at=time.time())],updated_at=time.time()))
            result['compact_runtime']=export(folder,tuple(c['runtime_size']))
            progress(dict(stage='completed',status='completed',completed=c['frames'],total=c['frames'],canvas=manifest['canvas'],frames=manifest['frames'],steps=manifest.get('process_steps',[])+[dict(stage='animation_runtime',at=time.time()),dict(stage='completed',at=time.time())],updated_at=time.time()))
        def publish(doc):
            if doc['input_revision']!=project['input_revision'] or contract(doc['settings']['title_animation'])!=c:raise ValueError('需求在交付期间变化，未发布混合版本。')
            for item in rows:
                aid=item['asset']['id'];selected=doc['design_version'] if aid=='design' else app.store.asset(doc,aid)['current_version']
                if selected!=item['version']['id'] or sha(item['path'])!=item['version']['sha256']:raise ValueError('素材在交付期间变化，未发布混合版本。')
            doc.setdefault('title_animations',[]).append(result);doc.setdefault('creative_deliveries',[]).append(result)
            app.store.event(doc,'称号动作序列、精灵图集及动画预览已保存；原素材与alpha不变。')
        app.store.change(pid,publish)
        app.store.finish(pid,rid,extra=dict(delivery=result,model_calls=0))
    except Exception as exc:
        app.store.change(pid,lambda p:p.setdefault('animation_progress',{}).update(status='failed',error=str(exc),updated_at=time.time()))
        app.store.finish(pid,rid,error=str(exc));raise
    return result


def reprocess(app,pid,spec,request_id):
    """Explicit local-only revision, retaining original model/billing records."""
    from creative_delivery import sources
    from configured_production import tracked_job,save_job
    from production_budget import ProjectBudget
    if not isinstance(request_id,str) or not 1<=len(request_id)<=160:raise ValueError('需要稳定的本地处理编号。')
    c=contract(spec);owner='title-local:'+hashlib.sha256(request_id.encode()).hexdigest()
    app.store.acquire_execution(pid,owner,'configured_api')
    try:
        with app.store.execution_scope(owner):
            project,rows=sources(app,pid);job=tracked_job(app,pid) or {}
            from creation_workflows import resolve
            composition=project.get('title_layer_composition')
            if resolve(project)['kind']!='animation':raise ValueError('本地称号修订需要原动画任务。')
            if composition:
                keys=('letters','gate','sword') if composition.get('schema')==2 else ('letters','gate')
                if len(rows)!=len(keys) or {composition.get(k) for k in keys}!={r['asset']['id'] for r in rows}:raise ValueError('本地称号修订缺少完整绑定的独立源层。')
            elif len(rows)!=1:raise ValueError('多件称号修订须明确绑定字层、门和剑，不能猜测。')
            if job.get('status') in ('queued','running','needs_reconciliation') or ProjectBudget(app.store,pid).snapshot()['reserved']:
                raise ValueError('还有在途执行，不能开始本地动画处理。')
            binding=dict(renderer=RENDERER,project_id=pid,input_revision=project['input_revision'],source=rows[0]['version']['sha256'],contract=c)
            if composition:binding.update(composition=composition,sources=[dict(asset_id=r['asset']['id'],version_id=r['version']['id'],sha256=r['version']['sha256']) for r in rows])
            fingerprint=hashlib.sha256(json.dumps(binding,sort_keys=True).encode()).hexdigest()
            with app.connection() as db:
                db.execute('CREATE TABLE IF NOT EXISTS title_local_requests(id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,receipt TEXT)')
                old=db.execute('SELECT fingerprint,receipt FROM title_local_requests WHERE id=?',(request_id,)).fetchone()
                if old:
                    if old[0]!=fingerprint:raise ValueError('本地处理编号已绑定其他输入。')
                    if not old[1]:raise ValueError('本地处理已登记但未完成，请核对原目录，不重复执行。')
                    result=json.loads(old[1]);inspect(result['folder']);return dict(result,reused=True)
                db.execute('INSERT INTO title_local_requests VALUES(?,?,NULL)',(request_id,fingerprint))
            settings=dict(project['settings'],title_animation=c)
            app.store.update_input(pid,requirement=project['requirement'],title=project['title'],style=project['style'],settings=settings)
            result=prepare(app,pid)
            app.store.change(pid,lambda p:(p.update(phase='production_complete'),p.setdefault('local_animation_revisions',[]).append(dict(request_id=request_id,**binding,delivery_key=result['key'],model_calls=0,at=time.time())),app.store.event(p,'按用户新要求完成本地动画修订；未重发模型，旧未知请求与费用记录保持原样。')))
            if job:
                job.setdefault('local_delivery_history',[]).append(job.get('delivery'))
                job.update(delivery=result,status='production_complete',review_status='pending',technical_status='satisfied',local_revision=request_id)
                save_job(app,job)
            result=dict(result,model_calls=0,request_id=request_id)
            with app.connection() as db:db.execute('UPDATE title_local_requests SET receipt=? WHERE id=?',(json.dumps(result,ensure_ascii=False),request_id))
            return result
    finally:app.store.release_execution(pid,owner,force=True)
