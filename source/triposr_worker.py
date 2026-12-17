"""Offline TripoSR worker; external MIT implementation and explicit CPU meshing."""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import time
import types

os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1")


def marching_cubes(volume,threshold):
    import numpy as np
    import torch
    from skimage.measure import marching_cubes as extract
    array=volume.detach().to("cpu",dtype=torch.float32).contiguous().numpy()
    verts,faces,_normals,_values=extract(array,level=float(threshold),spacing=(1,1,1),
        gradient_direction="ascent",step_size=1,allow_degenerate=False,method="lewiner")
    # TripoSR reverses XYZ once more after the torchmcubes interface.
    return (torch.from_numpy(verts[:,[2,1,0]].copy()).to(device=volume.device,dtype=torch.float32),
            torch.from_numpy(faces.astype(np.int32,copy=True)).to(volume.device))


def install_meshing():
    module=types.ModuleType("torchmcubes")
    module.marching_cubes=marching_cubes
    sys.modules["torchmcubes"]=module


def probe():
    import numpy as np
    import torch
    import trimesh
    x,y,z=np.meshgrid(np.linspace(-1,1,33),np.linspace(-1,1,33),np.linspace(-1,1,33),indexing="ij")
    density=1-((x-.15)/.65)**2-((y+.1)/.4)**2-(z/.22)**2
    vertices,faces=marching_cubes(torch.from_numpy(density.astype(np.float32)),0)
    vertices=vertices[:,[2,1,0]].numpy()/32*2-1
    mesh=trimesh.Trimesh(vertices,faces.numpy(),process=False)
    assert mesh.is_watertight and mesh.is_winding_consistent
    bounds=mesh.bounds
    spans=bounds[1]-bounds[0]
    assert spans[0]>spans[1]>spans[2],spans
    assert mesh.volume>0,mesh.volume
    return dict(ok=True,torch=torch.__version__,cuda_available=torch.cuda.is_available(),
                meshing="skimage-lewiner CPU; torchmcubes axis-compatible subset",
                volume=float(mesh.volume),bounds=bounds.tolist(),vertices=len(mesh.vertices),faces=len(mesh.faces))


def run(job_path):
    import numpy as np
    import torch
    import trimesh
    from PIL import Image
    from omegaconf import OmegaConf
    job=json.loads(Path(job_path).read_text(encoding="utf-8"))
    repository=Path(job["repository"]).resolve(strict=True)
    source=Path(job["source"]).resolve(strict=True)
    output=Path(job["output"]).resolve()
    expected=job["source_sha256"]
    if hashlib.sha256(source.read_bytes()).hexdigest()!=expected:raise ValueError("3D输入图指纹变化。")
    model_dir=Path(job["model"]).resolve(strict=True)
    if not all((model_dir/n).is_file() for n in ("config.yaml","model.ckpt")):raise ValueError("缺少本地TripoSR权重。")
    cfg=OmegaConf.load(model_dir/"config.yaml")
    for key,value in cfg.items():
        if key.endswith("_cls") and (not isinstance(value,str) or not value.startswith("tsr.models.")):
            raise ValueError("模型配置引用了未登记模块。")
    resolution=job.get("resolution",128);chunk=job.get("chunk_size",1024)
    if type(resolution) is not int or not 32<=resolution<=256 or type(chunk) is not int or not 128<=chunk<=8192:
        raise ValueError("3D分辨率或分块参数无效。")
    device=job.get("device","cpu")
    if device not in ("cpu","cuda:0") or device!="cpu" and not torch.cuda.is_available():
        raise ValueError("当前推理环境不具备所选计算设备。")
    threads=job.get("threads",6)
    if type(threads) is not int or not 1<=threads<=32:raise ValueError("CPU线程数无效。")
    torch.set_num_threads(threads)
    install_meshing();sys.path.insert(0,str(repository))
    from tsr.system import TSR
    tokenizer=importlib.import_module("tsr.models.tokenizers.image")
    dino=Path(job["dino_config"]).resolve(strict=True)
    def offline_config(repo_id,filename,**_kwargs):
        if repo_id!="facebook/dino-vitb16" or filename!="config.json":raise ValueError("未登记的在线模型依赖。")
        return str(dino)
    tokenizer.hf_hub_download=offline_config
    start=time.monotonic()
    model=TSR.from_pretrained(str(model_dir),config_name="config.yaml",weight_name="model.ckpt").to(device)
    model.eval();model.renderer.set_chunk_size(chunk)
    with Image.open(source) as original:
        rgba=original.convert("RGBA")
        background=Image.new("RGBA",rgba.size,(128,128,128,255));background.alpha_composite(rgba)
        image=background.convert("RGB")
    with torch.no_grad():
        scene=model([image],device=device)
        meshes=model.extract_mesh(scene,has_vertex_color=True,resolution=resolution)
    mesh=meshes[0]
    if not len(mesh.vertices) or not len(mesh.faces) or not np.isfinite(mesh.vertices).all():raise ValueError("3D输出为空或包含非法顶点。")
    # TripoSR is Z-up; glTF is Y-up. Blender's glTF importer converts back to Z-up.
    mesh.apply_transform(trimesh.transformations.rotation_matrix(-np.pi/2,[1,0,0]))
    output.parent.mkdir(parents=True,exist_ok=True)
    mesh.export(output,file_type="glb")
    data=output.read_bytes()
    if data[:4]!=b"glTF" or int.from_bytes(data[8:12],"little")!=len(data):raise ValueError("输出不是完整GLB。")
    check=trimesh.load(output,force="scene")
    if not check.geometry:raise ValueError("GLB未包含网格。")
    report=dict(ok=True,source_sha256=expected,glb_sha256=hashlib.sha256(data).hexdigest(),
        vertices=len(mesh.vertices),faces=len(mesh.faces),device=device,resolution=resolution,
        meshing="skimage-lewiner CPU compatibility adapter",vertex_colors=True,uv_baked=False,coordinate_space='glTF Y-up (TripoSR Z-up converted)',
        license="TripoSR code and pretrained weights MIT",wall_seconds=time.monotonic()-start)
    output.with_suffix(".json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("job",nargs="?")
    parser.add_argument("--probe",action="store_true")
    args=parser.parse_args()
    if args.probe:print(json.dumps(probe()),flush=True)
    elif args.job:run(args.job)
    else:parser.error("job or --probe required")
