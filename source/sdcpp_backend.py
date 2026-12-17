"""Pinned stable-diffusion.cpp CLI adapter. One owned process per image."""
import hashlib
from pathlib import Path
from open_source_jobs import image_size,validate_png,local_process,sha,failure,write
from open_source_tools import executable


def generate(profile,folder,prompt,size,images=(),roles=()):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    exe=executable(profile.get("executable",""),"stable-diffusion.cpp")
    model=Path(profile.get("model",""))
    if not model.is_file():raise failure("尚未配置本机生图权重。")
    width,height=image_size(size)
    if len(images)>1:
        raise failure("SD1.5本机档不支持多参考图；请明确选择ComfyUI工作流或原图片服务，不会丢掉参考。")
    if images and (not roles or "target" not in roles[0]):
        raise failure("本机图生图只支持明确的待修改底图；风格／身份参考须用对应ComfyUI工作流或原服务。")
    for key,low,high in (("steps",1,80),("threads",1,32),("seed",-1,2**63-1)):
        if type(profile.get(key)) is not int or not low<=profile[key]<=high:raise failure("本机生图参数无效："+key)
    cfg=float(profile.get("cfg",7));strength=float(profile.get("strength",.65))
    if not 0<=cfg<=30 or not 0<strength<=1:raise failure("CFG或修改强度无效。")
    backend=profile.get("backend","clip=cpu,vae=cpu,diffusion=vulkan0")
    if backend not in ("cpu","clip=cpu,vae=cpu,diffusion=vulkan0"):raise failure("不支持的本机计算设备设置。")
    request=dict(backend="sdcpp",model=str(model.resolve()),model_bytes=model.stat().st_size,
                 model_mtime_ns=model.stat().st_mtime_ns,prompt=prompt,size=[width,height],
                 steps=profile["steps"],seed=profile["seed"],cfg=cfg,strength=strength,
                 reference_hashes=[hashlib.sha256(i).hexdigest() for i in images],roles=list(roles),
                 device=backend)
    args=[exe,"--mode","img_gen","--model",str(model.resolve()),"--type","f16","--mmap",
          "--backend",backend,"--offload-to-cpu","--vae-tiling","--threads",str(profile["threads"]),
          "--prompt",prompt,"--width",str(width),"--height",str(height),"--steps",str(profile["steps"]),
          "--seed",str(profile["seed"]),"--cfg-scale",str(cfg),"--sampling-method","euler_a",
          "--output",str((folder/"output.png").resolve())]
    if images:
        validate_png(images[0])
        path=folder/"input.png"
        if path.exists() and path.read_bytes()!=images[0]:raise failure("作业参考文件已变化。")
        path.write_bytes(images[0])
        args+=["--init-img",str(path.resolve()),"--strength",str(strength)]
    def check(root):
        found=list(root.glob("output*.png"))
        if len(found)!=1:raise ValueError("本件必须生成且保留一张PNG，实际："+str(len(found)))
        validate_png(found[0].read_bytes(),(width,height))
        from open_source_jobs import load
        receipt=root/'result.json'
        if receipt.exists() and load(receipt)['sha256']!=sha(found[0]):raise ValueError('本机生图原返指纹变化。')
        if not receipt.exists():write(receipt,dict(backend='sdcpp',file=found[0].name,sha256=sha(found[0]),request=request))
    state=local_process(folder,args,request,timeout=int(profile.get("timeout",900)),output_check=check)
    path=next(folder.glob("output*.png"))
    data=path.read_bytes()
    receipt=dict(backend="sdcpp",file=path.name,sha256=sha(path),request=request,job_state=state["state"],
                 license="stable-diffusion.cpp MIT; loaded model has its own license")
    if not (folder/'result.json').is_file():write(folder/"result.json",receipt)
    return data,{"local":True,"backend":"sdcpp","job_directory":str(folder),"model":model.name,"image_count":1}
