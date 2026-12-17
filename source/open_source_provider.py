"""Image-only backend selection; existing text/vision provider stays authoritative."""
from contextlib import contextmanager
import copy
import hashlib
import json
from pathlib import Path
import threading
from open_source_tools import load,digest


class OpenSourceImageProvider:
    backend="configured_api"
    def __init__(self,base,config,data_root,selection):
        self.base=base;self.config=config;self.data_root=Path(data_root);self.selection=selection
        self.profile=load(data_root)[selection]
        self.profile_digest=digest(self.profile)
        self.local=threading.local()
    def __getattr__(self,name):return getattr(self.base,name)
    def call(self,path,payload):
        if path.startswith("images/"):
            from open_source_jobs import failure
            raise failure("开源生图任务须走已选后端，不会旁路调用原图片API。")
        return self.base.call(path,payload)
    def expand(self,prompt,search_query=None):
        from robot import Provider
        return Provider.expand(self,prompt,search_query)
    def prompt_target(self):
        configured=self.profile.get('model') or self.profile.get('workflow','')
        if not configured or not Path(configured).is_file():
            return dict(backend=self.selection,available=False,configured_file=Path(configured).name if configured else '',profile_digest=self.profile_digest,
                prompt_channel='single_positive_text',separate_negative_prompt=False,models=[])
        path=Path(configured).resolve(strict=True)
        stat=path.stat();target=dict(backend=self.selection,profile_digest=self.profile_digest,
            available=True,
            configured_file=path.name,file_bytes=stat.st_size,file_mtime_ns=stat.st_mtime_ns,
            prompt_channel='single_positive_text',separate_negative_prompt=False,models=[])
        if self.selection=='sdcpp':target['models']=[dict(kind='configured_weights',name=path.name)]
        else:
            if stat.st_size>2*1024*1024:raise ValueError('Comfy工作流过大，无法冻结提示词目标。')
            data=path.read_bytes();target['workflow_sha256']=hashlib.sha256(data).hexdigest();graph=json.loads(data)
            keys={'CheckpointLoaderSimple':('ckpt_name',),'UNETLoader':('unet_name',),'CLIPLoader':('clip_name',),
                  'DualCLIPLoader':('clip_name1','clip_name2'),'TripleCLIPLoader':('clip_name1','clip_name2','clip_name3'),'VAELoader':('vae_name',)}
            if isinstance(graph,dict):
                for node in graph.values():
                    if not isinstance(node,dict):continue
                    kind=node.get('class_type');inputs=node.get('inputs',{})
                    if not isinstance(inputs,dict):continue
                    for key in keys.get(kind,()):
                        value=inputs.get(key)
                        if isinstance(value,str):target['models'].append(dict(kind=kind,field=key,name=Path(value).name))
        return target
    def preflight_image(self):
        if not self.prompt_target().get('available'):
            from open_source_jobs import failure
            raise failure('所选本机生图后端缺少有效模型或工作流；未调用提示词优化或生图。',outcome='not_sent')
    @contextmanager
    def image_task_context(self,robot,task):
        expected=task.get('prompt_engine_context',{}).get('image_target')
        if expected and expected!=self.prompt_target():
            from open_source_jobs import failure
            raise failure('提示词优化后模型或工作流已改变，未提交生图；请核对本轮目标。',outcome='not_sent')
        previous=getattr(self.local,"folder",None)
        number=len(task.get("calls",[]))
        folder=robot.path(task["id"])/"open-source-jobs"/("image-"+str(number))
        task["open_source_image_job"]={"backend":self.selection,"folder":str(folder),
            "profile_digest":self.profile_digest,"call_index":number-1}
        robot.save(task)
        self.local.folder=folder
        try:yield
        finally:self.local.folder=previous
    def _generate(self,prompt,size,images=(),roles=()):
        folder=getattr(self.local,"folder",None)
        if folder is None:raise ValueError("缺少已保存的图片任务上下文，未派发。")
        if self.selection=="sdcpp":
            from sdcpp_backend import generate
        else:
            from comfy_backend import generate
        try:return generate(self.profile,folder,prompt,size,images,roles)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            from open_source_jobs import failure
            outcome='unknown' if (folder/'job.json').is_file() else 'not_sent'
            raise failure('开源生图配置或产物检查未通过：'+str(exc),outcome=outcome) from None
    def image(self,prompt,size,*,on_partial=None):
        return self._generate(prompt,size)
    def image_with_roles(self,prompt,size,images,roles):
        return self._generate(prompt,size,images,roles)
    def execute_image_edit(self,prompt,size,image_bytes,reference_images=None,*,on_partial=None):
        images=[image_bytes,*(reference_images or [])]
        roles=[["target"],*[["reference"] for _ in (reference_images or [])]]
        return self._generate(prompt,size,images,roles)


def apply(robot,project,data_root):
    selection=project["settings"].get("image_backend","api")
    if selection=="api":return
    if robot.config.get("execution_backend")=="host_session":
        raise ValueError("宿主控制项目不能切换为本机生图；先在原执行核对并释放。")
    provider=OpenSourceImageProvider(robot.provider,robot.config,data_root,selection)
    robot.config.update(live_available=True,image_stream=False,
                        open_source_image_backend=selection,open_source_image_profile=provider.profile_digest)
    if selection=='sdcpp':robot.config['image_reserve']=0.0
    if selection=='comfyui':robot.config['open_source_image_url']=provider.profile['url']
    robot.config["models"]=copy.deepcopy(robot.config["models"])
    robot.config["models"]["image"]=selection+":"+Path(provider.profile.get("model") or provider.profile.get("workflow","")).name
    robot.config['image_target']=provider.prompt_target()
    robot.provider=provider


def recover_image(robot,task):
    """Only recover a saved local return, never submit another generation request."""
    record=task.get("open_source_image_job")
    if not record or any(a.get('open_source_image_job')==record for a in task.get('artifacts',[])):return False
    from open_source_jobs import load as read,validate_png
    folder=Path(record["folder"]).resolve()
    if not folder.is_relative_to(robot.path(task["id"]).resolve()/"open-source-jobs"):raise ValueError("本机图片恢复目录越界。")
    state_path=folder/"job.json"
    if not state_path.is_file():return False
    state=read(state_path)
    if state['state']!='completed' and record['backend']=='comfyui':
        profile=load(robot.root)['comfyui']
        if digest(profile)!=record['profile_digest']:return False
        from comfy_backend import collect
        if not collect(profile,folder,state):return False
        state=read(state_path)
    if state['state']!='completed' and record['backend']=='sdcpp':
        from production_store import _process_state
        alive,identity=_process_state(state.get('pid'))
        ended=alive is False or alive is True and identity is not None and state.get('process_identity') is not None and identity!=state['process_identity']
        if not ended:return False
        outputs=list(folder.glob('output*.png'))
        if len(outputs)!=1:return False
        validate_png(outputs[0].read_bytes(),state['request']['size'])
        state.update(state='completed',recovered=True)
        from open_source_jobs import write
        write(state_path,state)
    if state["state"]!="completed":return False
    if record["backend"]=="sdcpp":
        outputs=list(folder.glob("output*.png"))
        if len(outputs)!=1:return False
        path=outputs[0]
    else:path=folder/"output.png"
    data=validate_png(path.read_bytes(),state['request']['size'])
    if record['backend']=='comfyui' and hashlib.sha256(data).hexdigest()!=state['sha256']:raise ValueError('原返图片指纹变化。')
    if record['backend']=='sdcpp' and (folder/'result.json').is_file():
        receipt=read(folder/'result.json')
        if hashlib.sha256(data).hexdigest()!=receipt['sha256']:raise ValueError('原返图片指纹变化。')
    import time,uuid
    aid=uuid.uuid4().hex
    (robot.path(task["id"])/(aid+".png")).write_bytes(data)
    parent=task["artifacts"][-1]["id"] if task.get("artifacts") else None
    artifact=dict(id=aid,url="/assets/"+task["id"]+"/"+aid+".png",kind="generated",
                  sha256=hashlib.sha256(data).hexdigest(),prompt=task.get("brief",""),
                  parent_id=parent,created_at=time.time(),recovered_open_source=True,
                  requested_size=task["spec"]["size"],open_source_image_job=copy.deepcopy(record),pixel_size=[int.from_bytes(data[16:20],"big"),int.from_bytes(data[20:24],"big")])
    task.setdefault("artifacts",[]).append(artifact)
    call=task["calls"][record["call_index"]];call.update(status="returned",usage={"backend":record["backend"],"recovered":True},returned_at=time.time())
    task.update(status="awaiting_review")
    robot.save(task)
    return True
