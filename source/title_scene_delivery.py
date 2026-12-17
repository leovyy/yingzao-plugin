"""Package actual externally rendered frames through existing lossless checks.

This module never creates pictures, calls a model, or marks visual approval.
"""
import io,json,math,shutil,time,zipfile
from pathlib import Path
from PIL import Image
from title_animation import contract,_save_png,sha,inspect,runtime_package

def _same_visible_rgba(a,b):
    if a.size!=b.size:return False
    a=a.convert('RGBA');b=b.convert('RGBA');alpha=a.getchannel('A')
    if alpha.tobytes()!=b.getchannel('A').tobytes():return False
    mask=alpha.point(lambda v:255 if v else 0);black=Image.new('RGB',a.size)
    return Image.composite(a.convert('RGB'),black,mask).tobytes()==Image.composite(b.convert('RGB'),black,mask).tobytes()


def package(paths,folder,settings,*,source_sha256,provenance,source_files=(),steps=(),renderer='external-rendered-frames-1',base_source=None,resume_from=None,auxiliary_archive=True):
    c=contract(settings);paths=[Path(p) for p in paths];folder=Path(folder)
    if len(paths)!=c['frames']:raise ValueError('Actual rendered frame count differs from contract.')
    if folder.exists():raise ValueError('Refuse to overwrite an existing rendered delivery.')
    frames=[];size=None
    for p in paths:
        with Image.open(p) as raw:
            if 'A' not in raw.getbands():raise ValueError('Rendered frame has no true alpha channel.')
            image=raw.convert('RGBA')
        if size is None:size=image.size
        if image.size!=size:raise ValueError('Rendered canvas changed between frames.')
        if image.getchannel('A').getextrema()[0]!=0:raise ValueError('Rendered frame has no transparent exterior.')
        frames.append(image)
    folder.mkdir(parents=True);entries=[];compression={};w,h=size
    cache=Path(resume_from) if resume_from is not None else None
    def cached_png(name,image,source=None):
        old=cache/name if cache is not None else None
        if old is None or not old.is_file():return _save_png(image,folder/name)
        if old.is_symlink():raise ValueError('Checkpoint PNG must be a real file.')
        with Image.open(old) as saved:
            if saved.size!=image.size or saved.info.get('icc_profile')!=image.info.get('icc_profile'):raise ValueError('Checkpoint PNG differs from actual source pixels.')
            for top in range(0,image.height,64):
                box=(0,top,image.width,min(top+64,image.height))
                if saved.crop(box).convert('RGBA').tobytes()!=image.crop(box).convert('RGBA').tobytes():raise ValueError('Checkpoint PNG differs from actual source pixels.')
        shutil.copyfile(old,folder/name)
        return dict(engine='reused-verified-encoded-png',before_bytes=Path(source).stat().st_size if source else old.stat().st_size,after_bytes=old.stat().st_size,lossless=True,rgba_verified=True)
    for i,frame in enumerate(frames):
        name=f'frame-{i:04}.png';compression[name]=cached_png(name,frame,paths[i])
        entries.append(dict(index=i,file=name,sha256=sha(folder/name),duration_ms=round((i+1)*1000/c['fps'])-round(i*1000/c['fps'])))
    from title_atlas import build
    atlas=build(frames,entries,folder,cached_png,fps=c['fps'],loop=c['loop']);compression.update(atlas['compression'])
    from compression_pipeline import optimize_animation
    durations=[r['duration_ms'] for r in entries]
    previous=cache/'preview.webp' if cache is not None else None
    if previous is not None and previous.is_file():
        with Image.open(previous) as saved:
            if saved.n_frames!=len(frames) or saved.info.get('loop')!=(0 if c['loop'] else 1):raise ValueError('Checkpoint WebP timing contract differs.')
            for i,frame in enumerate(frames):
                saved.seek(i);decoded=saved.convert('RGBA')
                if not _same_visible_rgba(decoded,frame) or saved.info.get('duration',durations[i])!=durations[i]:raise ValueError('Checkpoint WebP frame differs.')
        shutil.copyfile(previous,folder/'preview.webp');compression['preview.webp']=dict(engine='reused-verified-animation',before_bytes=previous.stat().st_size,after_bytes=previous.stat().st_size,lossless=True,verification='exact alpha and RGB wherever alpha > 0; fully transparent preview RGB is not constrained; native PNG remains full-RGBA exact')
    else:
        buffer=io.BytesIO();frames[0].save(buffer,'WEBP',save_all=True,append_images=frames[1:],duration=durations,loop=0 if c['loop'] else 1,lossless=True,exact=True)
        data,compression['preview.webp']=optimize_animation(buffer.getvalue());(folder/'preview.webp').write_bytes(data)
    from title_apng import assemble
    compression['preview.png']=assemble([folder/e['file'] for e in entries],folder/'preview.png',durations,c['loop'])
    with Image.open(base_source) if base_source else frames[-1].copy() as locked:
        if locked.size!=size:raise ValueError('Locked source canvas differs from sequence')
        compression['base-locked.png']=_save_png(locked.convert('RGBA'),folder/'base-locked.png')
    (folder/'preview.html').write_text('<!doctype html><meta charset="utf-8"><title>称号序列动画</title><style>body{background:#101722;color:#eee;font:16px system-ui}img{max-width:95vw}</style><h2>真实序列帧播放</h2><img src="preview.webp"><p>'+str(c['frames'])+'帧 / '+str(c['fps'])+' FPS / '+('循环' if c['loop'] else '单次播放')+'；透明RGBA原生画布。</p>','utf8')
    extras={}
    for name,path in source_files:
        if Path(name).name!=name:raise ValueError('Source filename must be local to delivery.')
        shutil.copyfile(path,folder/name);extras[name]=sha(folder/name)
    (folder/'source-provenance.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),'utf8');extras['source-provenance.json']=sha(folder/'source-provenance.json')
    names=atlas['files']+['preview.webp','preview.png','base-locked.png','preview.html']
    if not isinstance(renderer,str) or not renderer.strip():raise ValueError('Actual renderer identifier is required.')
    manifest=dict(schema=1,renderer=renderer,contract=c,canvas=list(size),frames=entries,
        source_sha256=source_sha256,source_size=list(size),source_rect=[0,0,w,h],source_offset=[0,0],native_scale=1,
        duration_seconds=c['frames']/c['fps'],created_at=time.time(),human_approved=False,agent_approved=False,
        process_steps=list(steps),source_provenance=provenance,files={**{n:sha(folder/n) for n in names},**extras},
        compression=dict(lossless=True,files=compression,before_bytes=sum(x['before_bytes'] for x in compression.values()),after_bytes=sum(x['after_bytes'] for x in compression.values())))
    (folder/'animation.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),'utf8')
    proof=inspect(folder);runtime=runtime_package(folder)
    (folder/'technical-validation.json').write_text(json.dumps(proof,indent=2),'utf8')
    archive=folder/'称号动画.zip'
    if auxiliary_archive:
        with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as packet:
            for path in folder.iterdir():
                if path.is_file() and path.name!=archive.name:packet.write(path,path.name)
    return dict(folder=str(folder),manifest=str(folder/'animation.json'),archive=str(archive) if auxiliary_archive else None,sha256=sha(archive) if auxiliary_archive else None,
        kind='title_animation',renderer=manifest['renderer'],frames=c['frames'],fps=c['fps'],loop=c['loop'],canvas=list(size),
        source_sha256=source_sha256,technical=proof,compression=manifest['compression'],**runtime)
