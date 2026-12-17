"""Explicit compact-size adaptation for a title master; no model or project writes."""
import hashlib,io,json,math,time,zipfile
from pathlib import Path
from PIL import Image
from title_animation import _save_png,sha,inspect


def export(master,target=(188,88)):
    master=Path(master);original=json.loads((master/'animation.json').read_text('utf8'))
    if len(target)!=2 or any(type(n) is not int or not 1<=n<=4096 for n in target):raise ValueError('紧凑运行时画布无效。')
    for row in original['frames']:
        path=(master/row['file']).resolve()
        if path.parent!=master.resolve() or sha(path)!=row['sha256']:raise ValueError('母版帧已变化或路径越界；未生成紧凑产物。')
    master_sha=sha(master/'animation.json')
    from code_assets import code_asset
    implementation_sha=sha(code_asset('title_compact_runtime.py'))
    key=hashlib.sha256(json.dumps([master_sha,list(target),'compact-runtime-1',implementation_sha]).encode()).hexdigest()[:16]
    folder=master/('runtime-'+str(target[0])+'x'+str(target[1])+'-'+key)
    if folder.exists():
        proof=inspect(folder);m=json.loads((folder/'animation.json').read_text('utf8'));archive=folder/'精灵图集-运行时.zip'
        with zipfile.ZipFile(archive) as z:
            from title_atlas import artifacts
            for name in artifacts(folder):
                if hashlib.sha256(z.read(name)).hexdigest()!=m['files'][name]:raise ValueError('紧凑运行时包内图集已变化。')
        return dict(folder=str(folder),manifest=str(folder/'animation.json'),sha256=sha(folder/'animation.json'),preview=str(folder/'preview.webp'),archive=str(archive),archive_sha256=sha(archive),archive_bytes=archive.stat().st_size,canvas=list(target),adaptation=m['adaptation'],technical=proof)
    folder.mkdir();frames=[];entries=[];compression={};sw,sh=original['canvas'];scale=min(target[0]/sw,target[1]/sh)
    size=(round(sw*scale),round(sh*scale));offset=((target[0]-size[0])//2,(target[1]-size[1])//2)
    for i,row in enumerate(original['frames']):
        with Image.open(master/row['file']) as src:scaled=src.convert('RGBA').resize(size,Image.Resampling.LANCZOS)
        frame=Image.new('RGBA',target);frame.alpha_composite(scaled,offset);name=f'frame-{i:04d}.png';compression[name]=_save_png(frame,folder/name);frames.append(frame)
        entries.append(dict(index=i,file=name,sha256=sha(folder/name),duration_ms=row['duration_ms']))
    from title_atlas import build
    atlas=build(frames,entries,folder,lambda name,image:_save_png(image,folder/name),fps=original['contract']['fps'],loop=original['contract'].get('loop',True),columns=5);compression.update(atlas['compression'])
    from compression_pipeline import optimize_animation
    durations=[r['duration_ms'] for r in entries]
    for name,fmt,opts in [('preview.webp','WEBP',dict(lossless=True,exact=True)),('preview.png','PNG',dict(disposal=0,blend=0))]:
        b=io.BytesIO();frames[0].save(b,fmt,save_all=True,append_images=frames[1:],duration=durations,loop=0 if original['contract'].get('loop',True) else 1,**opts);data,compression[name]=optimize_animation(b.getvalue());(folder/name).write_bytes(data)
    compression['base-locked.png']=_save_png(frames[0],folder/'base-locked.png')
    (folder/'preview.html').write_text(f'<!doctype html><meta charset="utf-8"><style>body{{background:#171e29;color:white}}img{{image-rendering:auto}} .large{{width:{target[0]*2}px;height:{target[1]*2}px}}</style><h2>{target[0]}×{target[1]} actual delivery</h2><img src="preview.webp"><h2>2× inspection</h2><img class="large" src="preview.webp">','utf8')
    manifest=dict(original,renderer='compact-title-runtime-1',canvas=list(target),frames=entries,source_sha256=sha(master/'animation.json'),source_size=original['canvas'],source_rect=[0,0,sw,sh],source_offset=list(offset),native_scale=scale,created_at=time.time(),adaptation=dict(method='Lanczos uniform contain, explicit runtime sizing',source_master=str(master),source_manifest_sha256=sha(master/'animation.json'),scale=scale,scaled_size=list(size),offset=list(offset),pixels_per_unit=100,pivot=[.5,.5],reference_sprite_size=[188,88],parent_transform='not_verified',game_installed=False),compression=dict(lossless=True,files=compression,before_bytes=sum(r['before_bytes'] for r in compression.values()),after_bytes=sum(r['after_bytes'] for r in compression.values())),files={n:sha(folder/n) for n in atlas['files']+['preview.webp','preview.png','base-locked.png','preview.html']})
    if sha(master/'animation.json')!=master_sha or any(sha(master/r['file'])!=r['sha256'] for r in original['frames']):raise ValueError('母版在适配期间变化，未发布混合版本。')
    manifest['adaptation']['implementation_sha256']=implementation_sha
    (folder/'animation.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),'utf8');proof=inspect(folder)
    runtime=dict(schema=1,renderer=manifest['renderer'],canvas=list(target),frames=len(entries),fps=manifest['contract']['fps'],loop=manifest['contract'].get('loop',True),duration_seconds=manifest['duration_seconds'],pixels_per_unit=100,pivot=[.5,.5],base_world_size=[target[0]/100,target[1]/100],parent_transform='not_verified',game_installed=False,adaptation=manifest['adaptation'],files={n:sha(folder/n) for n in atlas['files']})
    with zipfile.ZipFile(folder/'精灵图集-运行时.zip','x',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for n in atlas['files']:z.write(folder/n,n)
        z.writestr('runtime.json',json.dumps(runtime,ensure_ascii=False,indent=2))
    return dict(folder=str(folder),manifest=str(folder/'animation.json'),sha256=sha(folder/'animation.json'),preview=str(folder/'preview.webp'),archive=str(folder/'精灵图集-运行时.zip'),archive_sha256=sha(folder/'精灵图集-运行时.zip'),archive_bytes=(folder/'精灵图集-运行时.zip').stat().st_size,canvas=list(target),adaptation=manifest['adaptation'],technical=proof)
