from code_assets import code_asset
"""TripoSR generation plus Blender handoff through existing approvals and leases."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from open_source_tools import load,digest,executable
from open_source_jobs import local_process,sha,write

DESIGN_RULES="""为图片转3D准备一张单视图物件图：一个完整物件、正面偏45度、轮廓无遮挡、均匀光照、简洁透明底。
不要三视图拼板，不加文字、界面、参考尺寸或地面。保持身份、颜色与造型。
后续TripoSR生成归一比例的顶点色模型，UV、骨骼、动作、LOD不作为当前默认交付。"""


def check_glb(folder):
    path=Path(folder)/"model.glb";data=path.read_bytes()
    if len(data)<20 or data[:4]!=b"glTF" or int.from_bytes(data[8:12],"little")!=len(data):
        raise ValueError("模型不是完整GLB，不能凭后缀验收。")
    report=json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    if not report.get("ok") or report["glb_sha256"]!=sha(path) or report.get("faces",0)<=0:
        raise ValueError("模型推理报告或网格指纹不匹配。")


def run(runner,pid,aids):
    from model_workflow import approved,current_model
    from production_engine import selected_version
    store=runner.store;tools=load(store.root.parent);profile=tools["triposr"]
    python=executable(profile["python"],"TripoSR Python")
    blender=executable(tools["blender"]["executable"],"Blender")
    repository=Path(profile["repository"]).resolve()
    if not (repository/"tsr/system.py").is_file():raise ValueError("尚未部署TripoSR源码。")
    for aid in aids:
        if not runner.guard(pid):return
        project=store.get(pid);asset=store.asset(project,aid)
        if asset["locked"] or current_model(project,asset):continue
        if not approved(project,asset):raise ValueError("请先人工确认当前单视图设计。")
        approval=asset["model_approval"];version=selected_version(asset)
        source=store.file(pid,version["file"])
        if sha(source)!=approval["sha256"]:raise ValueError("设计图内容已改变，未启动推理。")
        key=digest({"source":approval["sha256"],"signature":approval["signature"],
                    "revision":approval["input_revision"],"inference":profile})[:24]
        base=store.directory(pid)/"models"/aid/("triposr-"+key)
        inference=base/"inference";inference.mkdir(parents=True,exist_ok=True)
        job=dict(repository=str(repository),model=profile["model"],dino_config=profile["dino_config"],
                 source=str(source.resolve()),source_sha256=approval["sha256"],
                 output=str((inference/"model.glb").resolve()),resolution=profile["resolution"],
                 chunk_size=profile["chunk_size"],device=profile["device"],threads=profile["threads"])
        write(inference/"input.json",job)
        rid=store.start(pid,"modeling_ai",aid,input_revision=project["input_revision"],asset_revision=asset["revision"])
        try:
            runner.notify(pid,"TripoSR正在由图片生成3D · "+asset["name"])
            env=dict(os.environ,HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1")
            local_process(inference,[python,code_asset('triposr_worker.py'),inference/"input.json"],
                          job,timeout=int(profile["timeout"]),env=env,output_check=check_glb)
            if not runner.guard(pid):
                store.finish(pid,rid,extra={'inference_retained':str(inference.relative_to(store.directory(pid)))})
                return
            handoff=base/("blender-"+digest(tools["blender"])[:12]);handoff.mkdir(exist_ok=True)
            imported=dict(mode="import_model",workspace=str(store.directory(pid).resolve()),
                          source=str((inference/"model.glb").resolve()),source_sha256=sha(inference/"model.glb"),
                          destination=str(handoff.resolve()),canvas=[512,512])
            write(handoff/"input.json",imported)
            def check(root):
                for name in ("model.blend","preview.png","blender-result.json"):
                    if not (root/name).is_file():raise ValueError("缺少Blender产物："+name)
                from PIL import Image
                with Image.open(root/"preview.png") as im:im.load()
                report=json.loads((root/"blender-result.json").read_text(encoding="utf-8"))
                if not report.get("ok") or report.get("meshes",0)<1:raise ValueError("Blender未确认网格。")
            runner.notify(pid,"Blender保存可编辑工程与真实模型预览 · "+asset["name"])
            local_process(handoff,[blender,"--background","--factory-startup","--disable-autoexec","--python-exit-code","1",
                "--python",code_asset('blender_pipeline_script.py'),"--",handoff/"input.json"],
                imported,timeout=int(tools["blender"]["timeout"]),output_check=check)
            shutil.copy2(inference/"model.glb",handoff/"model.glb")
            files={key:str((handoff/name).relative_to(store.directory(pid))).replace("\\","/")
                   for key,name in (("blend","model.blend"),("glb","model.glb"),("preview","preview.png"))}
            model=dict(files,source_version=version["id"],signature=approval["signature"],producer="TripoSR",
                input_revision=project["input_revision"],notes=["真实图片转3D；顶点色、归一比例，非UV烘焙。",
                 "骨骼、动作、LOD与美术质量另验；CPU网格提取使用skimage兼容层。"],
                at=time.time(),sha256={k:sha(store.file(pid,v)) for k,v in files.items()},
                inference_report=str((inference/"model.json").relative_to(store.directory(pid))).replace("\\","/"))
            write(store.file(pid,"model-receipts/"+rid+".json"),model)
            store.finish(pid,rid,extra={"model":model},delivery_output={"kind":"model3d","output":model})
        except Exception as exc:
            step=next(r for r in store.get(pid)["runs"] if r["id"]==rid)
            if step["status"]=="running":runner._failure(pid,rid,exc)
            raise
    if runner.guard(pid):store.change(pid,lambda doc:doc.update(phase="review"))


def recover_candidates(store,pid,only_asset=None):
    project=store.get(pid);known={a["id"] for a in project["assets"]}
    for step in project["runs"]:
        if (step["stage"]!="modeling_ai" or step["status"] not in ("failed","uncertain")
                or step["asset_id"] not in known or only_asset and step["asset_id"]!=only_asset):continue
        receipt=store.file(pid,"model-receipts/"+step["id"]+".json")
        if not receipt.is_file():continue
        model=json.loads(receipt.read_text(encoding="utf-8"))
        if any(sha(store.file(pid,model[k]))!=model["sha256"][k] for k in ("blend","glb","preview")):
            raise ValueError("待恢复的生成模型产物已改变。")
        def save(doc):
            run=next(r for r in doc["runs"] if r["id"]==step["id"])
            asset=store.asset(doc,run["asset_id"])
            current=(run["input_revision"]==doc["input_revision"] and run["asset_revision"]==asset["revision"] and not asset["locked"])
            value=copy.deepcopy(model);value["stale"]=not current
            if not any(m.get("sha256")==model["sha256"] for m in asset.setdefault("model_outputs",[])):
                asset["model_outputs"].append(value)
            run.update(status="completed",resolved="saved_generative_model",stale=not current,ended_at=time.time())
            if current:asset["state"]="review"
        store.change(pid,save)
