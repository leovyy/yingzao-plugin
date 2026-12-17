"""ComfyUI API-format graph adapter with exact bindings and durable prompt IDs."""
import copy
import hashlib
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.error import HTTPError
import uuid
from open_source_jobs import http,load,write,validate_png,image_size,failure
from open_source_tools import endpoint,digest


def _json(url,**kw):return json.loads(http(url,**kw))


def probe(profile):
    base=endpoint(profile["url"],profile.get("allow_remote",False))
    result=_json(base+"/system_stats",timeout=5)
    if not isinstance(result,dict) or "system" not in result:raise ValueError("该地址不是已识别的ComfyUI服务。")
    return result


def _bind(graph,binding,value,label):
    if not isinstance(binding,dict) or set(binding)!={"node","input"}:raise failure("工作流缺少明确绑定："+label)
    node=graph.get(str(binding["node"]))
    if not isinstance(node,dict) or binding["input"] not in node.get("inputs",{}):raise failure("工作流绑定目标不存在："+label)
    node["inputs"][binding["input"]]=value


def generate(profile,folder,prompt,size,images=(),roles=()):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    base=endpoint(profile["url"],profile.get("allow_remote",False))
    path=Path(profile["workflow"])
    if not path.is_file() or path.stat().st_size>2*1024*1024:raise failure("请先导入ComfyUI API格式工作流。")
    original=json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(original,dict) or not original or any(not isinstance(n,dict) or "class_type" not in n or not isinstance(n.get("inputs"),dict) for n in original.values())):
        raise failure("需要API格式工作流，不是含nodes/links的界面布局JSON。")
    graph=copy.deepcopy(original);bindings=profile["bindings"]
    # API graphs decide their own model limits; do not apply SD1.5 limits.
    width,height=image_size(size,maximum=4096,multiple=16)
    _bind(graph,bindings.get("prompt"),prompt,"提示词")
    _bind(graph,bindings.get("width"),width,"生成宽")
    _bind(graph,bindings.get("height"),height,"生成高")
    if bindings.get("seed"):_bind(graph,bindings["seed"],profile.get("seed",42),"随机种子")
    if str(profile["output_node"]) not in graph:raise failure("请指定输出图片节点。")
    for node in graph.values():
        if node["class_type"]=="EmptyLatentImage" and node["inputs"].get("batch_size",1)!=1:
            raise failure("逐件工作流的batch_size必须为1，避免超出本件范围。")
    if len(images)!=len(roles):raise failure("参考图用途与文件不匹配。")
    spec=dict(backend="comfyui",url=base,workflow_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
              bindings=bindings,output_node=profile["output_node"],prompt=prompt,size=[width,height],
              reference_hashes=[hashlib.sha256(i).hexdigest() for i in images],roles=list(roles),seed=profile.get('seed',42))
    state_path=folder/"job.json"
    if state_path.exists():
        state=load(state_path)
        if state["input_digest"]!=digest(spec):raise failure("同一工作流作业不能更换输入。")
        if state["state"]=="completed":
            data=validate_png((folder/"output.png").read_bytes(),(width,height))
            if hashlib.sha256(data).hexdigest()!=state['sha256']:raise failure('已保存的ComfyUI输出指纹变化。',outcome='rejected')
            return data,state["usage"]
        if not state.get("prompt_id"):raise failure("原提交结果未知，未取得作业ID；不会重复POST。",outcome="unknown")
    else:
        classes=_json(base+"/object_info",timeout=10)
        absent={n["class_type"] for n in graph.values()}-set(classes)
        if absent:raise failure("ComfyUI缺少工作流节点："+",".join(sorted(absent)))
        ref_bindings=bindings.get("references",[])
        assignments=[];slots={}
        for index,image in enumerate(images):
            validate_png(image)
            matches=[b for b in ref_bindings if b.get("role") in roles[index] and (b.get('index') is None or b['index']==index+1)]
            covered={b.get("role") for b in matches}
            required=set(roles[index])-{"reference"}
            if not matches or not required<=covered:raise failure("工作流未完整绑定第"+str(index+1)+"张参考的用途；未提交。")
            for binding in matches:
                slot=(str(binding['node']),binding['input']);key=hashlib.sha256(image).hexdigest()
                if slot in slots and slots[slot]!=key:raise failure('不同参考图会覆盖同一输入；请逐张绑定独立节点，未提交。')
                slots[slot]=key
                _bind(graph,{k:binding[k] for k in ('node','input')},'preflight','参考图')
            assignments.append(matches)
        uploaded={}
        for image,matches in zip(images,assignments):
            key=hashlib.sha256(image).hexdigest()
            if key not in uploaded:
                boundary="xiaoying"+uuid.uuid4().hex;name="xiaoying-"+key+".png"
                body=(f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\nContent-Type: image/png\r\n\r\n".encode()+image+
                      f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\nfalse\r\n--{boundary}--\r\n".encode())
                result=_json(base+"/upload/image",body=body,headers={"Content-Type":"multipart/form-data; boundary="+boundary},timeout=30)
                uploaded[key]="/".join(filter(None,(result.get("subfolder"),result["name"])))
            for binding in matches:_bind(graph,{k:binding[k] for k in ("node","input")},uploaded[key],"参考图")
        client_id=str(uuid.uuid4());planned_id=str(uuid.uuid4())
        state=dict(schema=1,state="submitting",input_digest=digest(spec),request=spec,prompt_id=planned_id,
                   client_id=client_id,planned_id=planned_id,prompt_id_confirmed=False,created_at=time.time())
        write(state_path,state)
        try:
            response=_json(base+"/prompt",payload={"prompt":graph,"client_id":client_id,"prompt_id":planned_id},timeout=30)
        except HTTPError as exc:
            if exc.code==400:
                try:response=json.loads(exc.read(1024*1024))
                except (ValueError,OSError):response={'error':'HTTP 400'}
                state.update(state='rejected',response=response);write(state_path,state)
                raise failure('ComfyUI验证拒绝工作流；原错误已保存。',outcome='rejected') from None
            state.update(state='uncertain',error='HTTP '+str(exc.code));write(state_path,state)
            raise failure('ComfyUI提交响应未确认；保留客户端ID与拟定ID，不会重复POST。',outcome='unknown') from None
        except Exception as exc:
            state.update(state="uncertain",error="提交响应未知，按已记录ID核对，未重发");write(state_path,state)
            raise failure("ComfyUI提交结果未知；已保存ID，请核对后恢复。",outcome="unknown") from None
        if "prompt_id" not in response:
            state.update(state="rejected",response=response);write(state_path,state)
            raise failure("ComfyUI拒绝工作流："+str(response.get("error","未知错误"))[:500],outcome="rejected")
        state.update(state="queued",prompt_id=response["prompt_id"],prompt_id_confirmed=True);write(state_path,state)
    deadline=time.monotonic()+int(profile.get("timeout",900))
    while time.monotonic()<deadline:
        try:result=collect(profile,folder,state)
        except Exception as exc:
            if getattr(exc,'outcome',None)=='rejected':raise
            state.update(state="uncertain");write(state_path,state)
            raise failure("ComfyUI状态查询中断；保留原作业ID，不重新提交。",outcome="unknown") from None
        if result:return result
        time.sleep(.3)
    state.update(state="uncertain");write(state_path,state)
    raise failure("ComfyUI等待超时；保留原作业ID，未取消或重复提交。",outcome="unknown")


def collect(profile,folder,state):
    """Read one saved job only. Never POST, cancel, or assume a proposed ID was accepted."""
    folder=Path(folder);base=endpoint(profile['url'],profile.get('allow_remote',False))
    if not state.get('prompt_id_confirmed',True):
        # Older servers ignore client-supplied IDs. Find the unique saved client
        # in bounded history/queue; this is reconciliation, not idempotent POST.
        recent=_json(base+'/history?max_items=200',timeout=15)
        queued=_json(base+'/queue',timeout=15)
        records=[v.get('prompt',[]) for v in recent.values() if isinstance(v,dict)]
        records+=queued.get('queue_running',[])+queued.get('queue_pending',[])
        matches={r[1] for r in records if isinstance(r,list) and len(r)>3 and isinstance(r[3],dict) and r[3].get('client_id')==state['client_id']}
        if len(matches)!=1:return None
        state.update(prompt_id=next(iter(matches)),prompt_id_confirmed=True,reconciled_by_client=True);write(folder/'job.json',state)
    history=_json(base+'/history/'+state['prompt_id'],timeout=15)
    item=history.get(state['prompt_id'])
    if not item:return None
    write(folder/'history.json',item)
    status=item.get('status',{})
    if status.get('status_str')=='error':
        state.update(state='failed',error=status);write(folder/'job.json',state)
        raise failure('ComfyUI作业失败；执行记录已保存。',outcome='rejected')
    if not status.get('completed'):return None
    outputs=item.get('outputs',{}).get(str(profile['output_node']),{}).get('images',[])
    try:
        if len(outputs)!=1:raise ValueError('本件应输出1张图片，实际数量：'+str(len(outputs)))
        data=http(base+'/view?'+urlencode({k:outputs[0].get(k,'') for k in ('filename','subfolder','type')}),timeout=30,limit=24*1024*1024)
        (folder/'provider-return.png').write_bytes(data)
        validate_png(data,state['request']['size'])
    except ValueError as exc:
        state.update(state='failed',error=str(exc));write(folder/'job.json',state)
        raise failure('ComfyUI返回规格不符，原返保留：'+str(exc),outcome='rejected') from None
    (folder/'output.png').write_bytes(data)
    usage=dict(backend='comfyui',prompt_id=state['prompt_id'],image_count=1)
    state.update(state='completed',usage=usage,sha256=hashlib.sha256(data).hexdigest(),ended_at=time.time());write(folder/'job.json',state)
    return data,usage
