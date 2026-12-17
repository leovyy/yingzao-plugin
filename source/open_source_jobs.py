"""Durable external jobs: save before dispatch, reconcile outputs, never blind retry."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
from urllib.request import Request,build_opener,HTTPRedirectHandler


def sha(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8");temp.replace(path)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def failure(message,*,outcome="not_sent",code="open_source_tool"):
    from errors import ProviderError
    return ProviderError(message,code=code,stage="image",outcome=outcome)


def image_size(size,*,maximum=1024,multiple=64):
    if size=="auto":return 512,512
    try:w,h=map(int,size.lower().split("x"))
    except (TypeError,ValueError,AttributeError):raise failure("本机生图尺寸格式无效。")
    if any(n<64 or n>maximum or n%multiple for n in (w,h)):
        raise failure('当前后端生成宽高支持64～'+str(maximum)+'且为'+str(multiple)+'倍数；交付尺寸另行保留，不会静默缩放。')
    return w,h


def validate_png(data,expected=None):
    from PIL import Image
    if not isinstance(data,bytes) or len(data)>24*1024*1024:raise ValueError("图片超过24MiB。")
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        if image.format!="PNG" or image.width*image.height>40_000_000:raise ValueError("后端未返回有效PNG。")
        if expected and image.size!=tuple(expected):raise ValueError("后端返回像素不符合请求；原返保留，未缩放。")
    return data


def local_process(folder,argv,request,*,timeout=900,env=None,output_check=None):
    from code_assets import blender_argv
    argv=blender_argv(argv)
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);state_file=folder/"job.json"
    from open_source_tools import digest
    fingerprint=digest(request)
    if state_file.exists():
        state=load(state_file)
        if state["input_digest"]!=fingerprint:raise ValueError("同一作业目录不能替换输入。")
        if state["state"]=="completed":
            if output_check:output_check(folder)
            return state
        # Never read a producer's output while it may still be writing it.
        from production_store import _process_state
        alive,identity=_process_state(state.get('pid'))
        ended=alive is False or alive is True and identity is not None and state.get('process_identity') is not None and identity!=state['process_identity']
        owned=not ended
        if owned:raise failure('原本机进程仍在运行或暂无法核对，未重复启动。',outcome='unknown')
        # Completed files can be recovered from this exact owned directory.
        if output_check:
            try:
                output_check(folder)
                state.update(state="completed",recovered=True,ended_at=time.time());write(state_file,state)
                return state
            except (OSError,ValueError,KeyError,TypeError):pass
        raise failure("原本机作业尚未核对；先检查进程和产物，不会重复启动。",outcome="unknown")
    state=dict(schema=1,state="starting",input_digest=fingerprint,request=request,started_at=time.time(),
               executable=str(argv[0]),pid=None)
    write(state_file,state)
    options=dict(cwd=str(folder),stdin=subprocess.DEVNULL,env=env)
    if os.name=="nt":options["creationflags"]=subprocess.CREATE_NO_WINDOW
    try:
        with (folder/"process.log").open("ab") as log:
            process=subprocess.Popen([str(a) for a in argv],stdout=log,stderr=subprocess.STDOUT,**options)
            from production_store import _process_state
            state.update(state="running",pid=process.pid,process_identity=_process_state(process.pid)[1]);write(state_file,state)
            try:code=process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                state.update(state="uncertain",error="等待超时；进程未被强制结束。");write(state_file,state)
                raise failure("本机任务等待超时；已保留进程与目录，核对前不会重发。",outcome="unknown")
    except OSError as exc:
        state.update(state="failed",error=str(exc));write(state_file,state)
        raise failure("本机工具未能启动："+str(exc)) from None
    state.update(returncode=code,ended_at=time.time())
    if code:
        state.update(state="failed",error="本机工具返回失败，查看process.log");write(state_file,state)
        raise failure("本机工具失败，原目录已保留："+str(folder/"process.log"),outcome="rejected")
    try:
        if output_check:output_check(folder)
    except Exception as exc:
        state.update(state="failed",error=str(exc));write(state_file,state)
        raise failure("本机工具未产生符合规格的产物："+str(exc),outcome="rejected") from None
    state.update(state="completed");write(state_file,state)
    return state


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError("服务请求不跟随到其他地址。")


def http(url,*,payload=None,body=None,headers=None,timeout=30,limit=32*1024*1024):
    supplied={"Content-Type":"application/json"} if payload is not None else {}
    supplied.update(headers or {})
    data=json.dumps(payload).encode() if payload is not None else body
    request=Request(url,data=data,headers=supplied,method="POST" if data is not None else "GET")
    with build_opener(NoRedirect()).open(request,timeout=timeout) as response:
        content=response.read(limit+1)
        if len(content)>limit:raise ValueError("服务返回超过限制。")
        return content
