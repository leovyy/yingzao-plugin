"""Version-bound local animation production using the existing project leases."""
import copy
import hashlib
import json
import re
from pathlib import Path
import time
from sprite_animation import contract, render, inspect, sha

DESIGN_RULES = """制作这一件特效的独立透明纹理设计，不是整页场景或图集。保留完整光晕和透明边缘，不加文字。
后续由本机制作二维贴图呼吸／旋转／扩散消散序列；本张是静态设计，不能算已完成动画。
依据后续枢轴点、运动方向与最大扩张范围安排轮廓和留白。核心、内晕和外晕有可辨层次；过渡平顺，避免白边、锐化外圈和弱光区的随机噪点。不要混入地面、角色、武器、相框或不透明背景。"""


def design_rules(asset):
    if contract(asset.get('animation'))['blend_mode']=='additive':
        if asset.get('transparent'):
            raise ValueError('加法特效须明确使用不透明黑底RGB设计，先修订素材规格；不自动抠图。')
        return ('制作独立特效光纹，不是场景或图集。输出全不透明RGB，纯黑为加法混合的无光区域；'
                '不画棋盘格、透明示意、地面、角色、武器或文字。按枢轴和最大运动范围留白；辉光自然衰减到纯黑，弱光区避免随机亮点、光圈断阶或锐化白边。'
                '本张是静态设计，之后本机制作旋转／扩散序列；不得声称已经完成动画。')
    return DESIGN_RULES


def wants_vfx(project):
    from delivery_decision import decide_delivery
    return decide_delivery(project)["type"] == "vfx"


def ensure_supported(project,asset=None):
    request=project["requirement"]+"\n"+(asset or {}).get("prompt","")
    particles=project.get('settings',{}).get('vfx_backend')=='blender_particles'
    for match in re.finditer(r"粒子仿真|粒子系统|流体模拟|流体仿真|骨骼驱动|骨骼动画|三维特效|3D特效|引擎原生|(?:Unity|Unreal|UE[45]).{0,12}特效",request,re.I):
        if re.search(r"(?:不要|无需|不用|不含|不做).{0,8}$",request[max(0,match.start()-16):match.start()]):
            continue
        if particles and match.group() in ("粒子仿真","粒子系统","三维特效","3D特效"):continue
        raise ValueError("当前已选后端缺少“"+match.group()+"”制作适配器。未改成交付静态图或擅自切换后端，请选择实际支持的交付路线。")


def signature(asset):
    keys = ("name", "prompt", "size", "kind", "transparent", "requirements", "reference_ids")
    value = {k: asset[k] for k in keys}
    value["animation"] = contract(asset.get("animation"))
    if 'particles' in asset:
        from blender_particle_backend import contract as particle_contract
        value['particles']=particle_contract(asset['particles'])
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def current_output(project, asset):
    return next((o for o in reversed(asset.get("vfx_outputs", []))
                 if not o.get("stale") and o["source_version"] == asset["current_version"] and o["signature"] == signature(asset)
                 and (asset["locked"] or o["input_revision"] == project["input_revision"])), None)


def approve(store, pid, aids, reviewer=None):
    def change(doc):
        ensure_supported(doc)
        if any(r["status"] == "running" or r["status"] == "uncertain" and not r.get("resolved") for r in doc["runs"]):
            raise ValueError("请先等待当前步骤完成并核对未知结果。")
        if not aids:
            raise ValueError("先选择特效设计。")
        for aid in aids:
            asset = store.asset(doc, aid)
            ensure_supported(doc,asset)
            version = next((v for v in asset["versions"] if v["id"] == asset["current_version"]), None)
            if not version or version.get("demo") or asset["state"] in ("draft", "uncertain"):
                raise ValueError("先生成或导入真实、有效的特效设计：" + asset["name"])
            actual = sha(store.file(pid, version["file"]))
            if version.get("sha256") and version["sha256"] != actual:
                raise ValueError("特效设计已被外部修改，请重新导入。")
            asset["animation_approval"] = dict(version=version["id"], sha256=actual,
                signature=signature(asset), input_revision=doc["input_revision"], at=time.time())
            if reviewer:asset['animation_approval']['reviewer']=dict(reviewer)
        doc["pause_requested"] = False
        store.event(doc, "已确认特效设计与时序，开始本机序列帧制作；不新增模型调用。")
    return store.change(pid, change)


def approved(project, asset):
    a = asset.get("animation_approval", {})
    return (a.get("version") == asset["current_version"] and a.get("signature") == signature(asset)
            and a.get("input_revision") == project["input_revision"])


def run_animations(runner, pid, aids):
    from production_batch import run_items
    return run_items(runner,pid,aids,_run_animations)


def _run_animations(runner, pid, aids):
    from production_engine import selected_version
    store = runner.store
    for aid in aids:
        if not runner.guard(pid):
            return
        recover_candidates(store,pid,aid)
        project = store.get(pid)
        asset = store.asset(project, aid)
        if asset["locked"]:
            continue
        old = current_output(project, asset)
        if old:
            inspect(store.file(pid, old["manifest"]).parent)
            continue
        if not approved(project, asset):
            raise ValueError("特效设计或时序尚未确认／已经改变，不开始制作。")
        source = store.file(pid, selected_version(asset)["file"])
        if sha(source) != asset["animation_approval"]["sha256"]:
            raise ValueError("已确认的设计图文件变了。")
        rid = store.start(pid, "animating", aid, input_revision=project["input_revision"], asset_revision=asset["revision"])
        try:
            runner.notify(pid, "本机制作特效序列帧 · " + asset["name"])
            if project['settings'].get('vfx_backend')=='blender_particles':
                from open_source_tools import load
                from blender_particle_backend import render as render_particles
                folder=render_particles(source,store.directory(pid)/'animations'/aid,asset.get('animation'),
                    asset.get('particles'),load(store.root.parent)['blender'],store.directory(pid))
            else:
                def progress(value):
                    def save(doc):
                        row=next(r for r in doc['runs'] if r['id']==rid)
                        labels={'animation_prepare':'锁定特效纹理与画布','animation_frames':'制作特效序列帧',
                            'animation_preview':'保存实际播放预览','animation_atlas':'拼装特效精灵图集',
                            'animation_validate':'核验特效像素与时长','animation_completed':'特效本机制作完成'}
                        row['local_progress']=dict(stage=labels.get(value['stage'],value['stage']),completed=value['completed'],
                            total=value['total'],at=value['updated_at'],source='local sprite renderer')
                        row['frame_progress']=dict(value,asset_id=aid)
                    store.change(pid,save)
                    runner.notify(pid,'特效实际保存帧 '+str(value['completed'])+' / '+str(value['total']))
                folder = render(source, store.directory(pid) / "animations" / aid, asset.get("animation"),on_progress=progress)
            relative = str((folder / "animation.json").relative_to(store.directory(pid))).replace("\\", "/")
            output = dict(manifest=relative, manifest_sha256=sha(folder / "animation.json"),
                          preview=str((folder / "preview.webp").relative_to(store.directory(pid))).replace("\\", "/"),
                          source_version=asset["current_version"], signature=signature(asset),
                          input_revision=project["input_revision"], at=time.time(),
                          delivery_kind='offline_vfx_assets',engine_acceptance=False,
                          engine_integration='not_verified')
            # The receipt survives a failed database commit; the transaction below
            # publishes the candidate and closes its internal step atomically.
            receipt=store.file(pid,"animation-receipts/"+rid+".json")
            receipt.parent.mkdir(parents=True,exist_ok=True)
            receipt.write_text(json.dumps(output,ensure_ascii=False),encoding="utf-8")
            store.finish(pid, rid, extra={"animation": output}, delivery_output={"kind":"vfx","output":output})
        except Exception as exc:
            step=next(r for r in store.get(pid)['runs'] if r['id']==rid)
            if step['status']=='running':runner._failure(pid,rid,exc)
            raise
    if runner.guard(pid):
        store.change(pid, lambda doc: doc.update(phase="review"))


def delivery_check(store, project, asset):
    output = current_output(project, asset)
    if not output:
        raise ValueError("只有静态设计，尚未完成特效动画。")
    manifest = store.file(project["id"], output["manifest"])
    if sha(manifest) != output["manifest_sha256"]:
        raise ValueError("特效时序清单已修改。")
    return inspect(manifest.parent), output


def recover_candidates(store,pid,only_asset=None):
    """Recover completed local files; never re-render or resolve external calls."""
    project=store.get(pid)
    recovered=[]
    known={a["id"] for a in project["assets"]}
    for run in project["runs"]:
        if (run["stage"]!="animating" or run["status"] not in ("failed","uncertain")
                or run.get("asset_id") not in known or (only_asset and run.get("asset_id")!=only_asset)):
            continue
        receipt=store.file(pid,"animation-receipts/"+run["id"]+".json")
        if not receipt.is_file():continue
        output=json.loads(receipt.read_text(encoding="utf-8"))
        manifest=store.file(pid,output["manifest"])
        if sha(manifest)!=output["manifest_sha256"]:
            raise ValueError("本机动画恢复清单已修改，未重新制作。")
        inspect(manifest.parent)
        def save(doc):
            step=next(r for r in doc["runs"] if r["id"]==run["id"])
            asset=store.asset(doc,step["asset_id"])
            current=(step["input_revision"]==doc["input_revision"] and step["asset_revision"]==asset["revision"]
                     and asset["current_version"]==output["source_version"] and not asset["locked"])
            history=asset.setdefault("vfx_outputs",[])
            if not any(o["manifest_sha256"]==output["manifest_sha256"] for o in history):
                history.append(copy.deepcopy(output))
            if step["status"] in ("uncertain","failed"):
                step.update(status="completed",resolved="local_animation_candidate",stale=not current,ended_at=time.time())
                if current:asset["state"]="review"
                step.setdefault("result",{})["animation"]=copy.deepcopy(output)
                store.event(doc,"已找回本机特效候选；没有重新生图或重制序列。")
        store.change(pid,save)
        recovered.append(run["id"])
    return recovered
