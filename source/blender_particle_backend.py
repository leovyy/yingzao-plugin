from code_assets import code_asset
"""Bounded Blender NEWTON particle jobs and lossless animation packaging."""
import hashlib
import json
import math
from pathlib import Path
import time
from open_source_jobs import local_process,sha,write
from open_source_tools import executable,digest

DEFAULT=dict(count=60,lifetime=24,speed=2.0,randomness=.7,gravity=.25,
             size=.045,seed=42,color=[1.0,.25,.03,1.0],emission=3.0,camera_size=3.0)


def contract(value=None):
    import math
    if value is None:value={}
    if not isinstance(value,dict) or set(value)-set(DEFAULT):raise ValueError("粒子参数无效。")
    c={**DEFAULT,**value}
    for key,low,high in (("count",1,400),("lifetime",1,240),("seed",0,2**31-1)):
        if type(c[key]) is not int or not low<=c[key]<=high:raise ValueError("粒子整数参数超出范围："+key)
    for key,low,high in (("speed",0,8),("randomness",0,2),("gravity",0,2),("size",.005,.25),("emission",0,10),("camera_size",1,10)):
        if type(c[key]) not in (int,float) or not math.isfinite(c[key]) or not low<=c[key]<=high:
            raise ValueError("粒子参数超出范围："+key)
    if not isinstance(c["color"],list) or len(c["color"])!=4 or any(type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<=1 for x in c["color"]):
        raise ValueError("粒子颜色为4个0～1的RGBA值。")
    return c


def animation_contract(value):
    from sprite_animation import contract as image_contract
    if not isinstance(value,dict) or value.get("motion")!="particles":raise ValueError("不是粒子动画合同。")
    accepted={"canvas","fps","frames","loop","pivot","blend_mode","motion"}
    if set(value)-accepted:raise ValueError("粒子动画合同包含未声明字段。")
    base=image_contract({k:v for k,v in value.items() if k!="motion"})
    if base["loop"]:raise ValueError("当前物理粒子不保证无缝循环，请使用一次播放。")
    return {k:base[k] for k in accepted if k!="motion"}|{"motion":"particles"}


def render(source,parent,animation,particles,profile,workspace):
    from PIL import Image
    from sprite_animation import contract as image_contract,inspect
    raw=image_contract(animation)
    if raw["loop"]:raise ValueError("Blender物理粒子暂不保证无缝循环；请在粒子设置中关闭循环。")
    c=animation_contract({k:raw[k] for k in ("canvas","fps","frames","loop","pivot","blend_mode")}|{"motion":"particles"})
    p=contract(particles);blender=executable(profile["executable"],"Blender")
    source=Path(source).resolve();workspace=Path(workspace).resolve()
    key=digest({"source":sha(source),"animation":c,"particles":p,"blender":profile})[:24]
    folder=Path(parent)/("particles-"+key);folder.mkdir(parents=True,exist_ok=True)
    manifest_file=folder/"animation.json"
    if manifest_file.exists():
        inspect(folder)
        return folder
    job=dict(mode="particles",workspace=str(workspace),source=str(source),source_sha256=sha(source),
             destination=str(folder.resolve()),canvas=c["canvas"],animation=c,particles=p)
    write(folder/"input.json",job)
    def check(root):
        result=json.loads((root/"blender-result.json").read_text(encoding="utf-8"))
        if not result.get("ok") or result.get("simulation")!="Blender EMITTER / NEWTON":raise ValueError("未确认真实粒子模拟。")
        if len(result["frames"])!=c["frames"] or not (root/"effect.blend").is_file():raise ValueError("粒子工程或序列不完整。")
        for name in result["frames"]:
            if (root/name).resolve().parent!=root.resolve():raise ValueError("粒子帧路径越界。")
            with Image.open(root/name) as image:
                image.load()
                if image.mode!="RGBA" or image.size!=tuple(c["canvas"]):raise ValueError("粒子帧像素或alpha不符。")
    local_process(folder,[blender,"--background","--factory-startup","--disable-autoexec","--python-exit-code","1",
        "--python",code_asset('blender_pipeline_script.py'),"--",folder/"input.json"],
        job,timeout=int(profile.get("timeout",600)),output_check=check)
    result=json.loads((folder/"blender-result.json").read_text(encoding="utf-8"))
    frames=[];entries=[]
    try:
        for i,name in enumerate(result["frames"]):
            with Image.open(folder/name) as image:frame=image.convert("RGBA")
            frames.append(frame)
            entries.append(dict(index=i,file=name,sha256=sha(folder/name),
                duration_ms=round((i+1)*1000/c["fps"])-round(i*1000/c["fps"]),time_seconds=i/c["fps"]))
        if len({hashlib.sha256(f.tobytes()).hexdigest() for f in frames})<2:raise ValueError("粒子没有产生可见变化。")
        frames[0].save(folder/"preview.webp",save_all=True,append_images=frames[1:],
            duration=[e["duration_ms"] for e in entries],loop=1,lossless=True,exact=True,method=2)
        width,height=c["canvas"];columns=min(math.ceil(math.sqrt(c["frames"])),8192//width);rows=math.ceil(c["frames"]/columns)
        atlas=Image.new("RGBA",(columns*width,rows*height))
        for i,f in enumerate(frames):atlas.paste(f,(i%columns*width,i//columns*height))
        atlas.save(folder/"atlas.png")
        manifest=dict(schema=1,renderer="blender-particles-v1",contract=c,particles=p,source_sha256=sha(source),
            duration_seconds=c["frames"]/c["fps"],frames=entries,created_at=time.time(),notes=result["notes"],
            blender_version=result["blender_version"],simulation=result["simulation"],
            pixel_semantics="straight-alpha RGBA; blend_mode is target playback metadata",
            atlas=dict(file="atlas.png",columns=columns,rows=rows,rectangles=[[i%columns*width,i//columns*height,width,height] for i in range(c["frames"])]),
            files={name:sha(folder/name) for name in ("preview.webp","atlas.png","effect.blend","blender-result.json")})
        write(manifest_file,manifest);inspect(folder)
        return folder
    finally:
        for frame in frames:frame.close()
