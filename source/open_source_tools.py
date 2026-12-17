"""Local open-source tool profiles. No keys, downloads or service launch on import."""
import copy
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
import uuid

IMAGE_BACKENDS={"api":"原有图片服务","sdcpp":"本机生图 · stable-diffusion.cpp","comfyui":"ComfyUI · API工作流"}
MODEL_BACKENDS={"meshy":"专用3D服务 · 高精细母版","blender":"Blender · 结构模型初稿","triposr":"TripoSR · 图片生成3D","qijimu_rock_golem":"QiJiMU · 岩甲魔像BMD骨骼配方"}
VFX_BACKENDS={"sprite":"二维贴图动画","blender_particles":"Blender · 粒子动画"}
CATALOG=[
 dict(id="restoration",name="OpenCV 原尺寸清晰化",url="https://github.com/opencv/opencv",
      license="Apache-2.0",scope="内置保守轻锐化；画布、原坐标、alpha保持；不生图、不重绘文字"),
 dict(id="sdcpp",name="stable-diffusion.cpp",url="https://github.com/leejet/stable-diffusion.cpp",
      license="MIT（程序）；SD1.5权重为CreativeML OpenRAIL-M",scope="文生图、单底图修改；逐件进程释放显存"),
 dict(id="comfyui",name="ComfyUI",url="https://github.com/Comfy-Org/ComfyUI",
      license="GPL-3.0（独立服务）；模型各有许可",scope="导入API格式工作流并显式绑定提示词、尺寸和参考图"),
 dict(id="triposr",name="TripoSR",url="https://github.com/VAST-AI-Research/TripoSR",
      license="MIT（代码与预训练权重）",scope="单视图生成带顶点色GLB；本机CPU保守档，不包含UV纹理烘焙、骨骼或动画"),
 dict(id="blender",name="Blender",url="https://github.com/blender/blender",
      license="GPL-3.0-or-later（独立程序）",scope="模型导入、BLEND工程、真实粒子仿真、透明序列渲染")]
DEFAULT={
 "schema":1,
 "sdcpp":{"executable":"","model":"","steps":20,"seed":42,"cfg":7.0,"strength":0.65,
          "backend":"clip=cpu,vae=cpu,diffusion=vulkan0","threads":6,"timeout":900},
 "comfyui":{"url":"http://127.0.0.1:8188","allow_remote":False,"workflow":"",
            "bindings":{"prompt":None,"width":None,"height":None,"seed":None,"references":[]},
            "output_node":"","timeout":900},
 "triposr":{"python":"","repository":"","model":"","dino_config":"","device":"cpu",
             "resolution":128,"chunk_size":1024,"threads":6,"timeout":900},
 "blender":{"executable":"","timeout":600}
}


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def endpoint(value,allow_remote=False):
    if not isinstance(value,str):raise ValueError("服务地址无效。")
    parsed=urlsplit(value)
    if (parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path.rstrip("/")):
        raise ValueError("填写服务根地址，不含账号、查询或路径。")
    if not allow_remote and parsed.hostname.lower() not in ("127.0.0.1","localhost","::1"):
        raise ValueError("远端服务会接收提示词与所选参考图；请明确勾选允许远端后再连接。")
    return value.rstrip("/")


def load(data_root):
    path=Path(data_root)/"open-source-tools.json"
    if not path.exists():return copy.deepcopy(DEFAULT)
    value=json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value,dict) or value.get("schema")!=1:raise ValueError("开源工具设置格式无效。")
    result=copy.deepcopy(DEFAULT)
    for key in ("sdcpp","comfyui","triposr","blender"):
        if key in value:
            if not isinstance(value[key],dict):raise ValueError("工具设置须为对象。")
            result[key].update(value[key])
    endpoint(result["comfyui"]["url"],result["comfyui"].get("allow_remote",False))
    return result


def save(data_root,value):
    root=Path(data_root);root.mkdir(parents=True,exist_ok=True)
    path=root/"open-source-tools.json";temp=root/("open-source-"+uuid.uuid4().hex+".tmp")
    if value.get("schema")!=1:raise ValueError("工具设置格式无效。")
    endpoint(value["comfyui"]["url"],value["comfyui"].get("allow_remote",False))
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")
    temp.replace(path)


def executable(value,label):
    p=Path(value).expanduser()
    if not p.is_absolute() or not p.is_file() or p.suffix.lower()!=".exe":
        raise ValueError("请先选择有效的"+label+"程序。")
    with p.open("rb") as f:
        if f.read(2)!=b"MZ":raise ValueError(label+"不是有效的Windows程序。")
    return p.resolve()


def doctor(data_root):
    config=load(data_root);status={}
    for name in ("sdcpp","blender"):
        try:
            executable(config[name]["executable"],name)
            if name=="sdcpp" and not Path(config[name]["model"]).is_file():raise ValueError("尚未选择本地生图权重。")
            status[name]={"ready":True,"message":"程序及输入文件存在；实际生成／渲染另验"}
        except (OSError,ValueError) as exc:status[name]={"ready":False,"message":str(exc)}
    p=config["triposr"]
    missing=[label for label,exists in [('Python 解释器',Path(p['python']).is_file()),('DINO 配置',Path(p['dino_config']).is_file()),('TripoSR 源码',(Path(p['repository'])/'tsr/system.py').is_file()),('离线模型权重',(Path(p['model'])/'model.ckpt').is_file())] if not exists]
    status["triposr"]={"ready":not missing,"message":'请配置：'+'、'.join(missing) if missing else '所需文件已找到；实际推理待验证。'}
    status["comfyui"]={"ready":bool(config["comfyui"]["workflow"] and Path(config["comfyui"]["workflow"]).is_file()),
                       "message":"需导入有效的 API 工作流文件，并启动、检测 ComfyUI 服务；映造不会自动安装该服务。"}
    import importlib.util
    status["restoration"]={"ready":importlib.util.find_spec('cv2') is not None,
                           "message":"内置原尺寸轻锐化；候选另存，内容与文字需对照检查"}
    return status
