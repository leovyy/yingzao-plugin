"""Durable Meshy multi-view jobs: persist before POST, GET-only after task ID.

No automatic re-POST, provider change, quality downgrade or credential forwarding
to model download URLs. Production keeps the high-detail GLB as a master.
"""
import base64,hashlib,io,json,os,re,struct,time,uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote,urlsplit,urlunsplit
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError
from provider_config import PublicHTTPSHandler,_NoRedirect,_NoHTTP,validate_base_url
from open_source_jobs import write,load,failure,sha
from open_source_tools import digest

API='https://api.meshy.ai';CREATE='/openapi/v1/multi-image-to-3d';MAX_GLB=512*1024*1024

class RemoteRequestError(RuntimeError):
    def __init__(self,message,http_status=None):super().__init__(message);self.http_status=http_status

def api_request(settings,method,path,payload=None):
    if settings.get('provider')!='meshy' or settings.get('base_url')!=API:raise ValueError('未声明的3D服务。')
    if not ((method=='POST' and path==CREATE) or (method=='GET' and (path=='/openapi/v1/balance' or re.fullmatch(re.escape(CREATE)+r'/[A-Za-z0-9_-]{1,200}',path)))):raise ValueError('未声明的3D操作。')
    if '\n' in path or '?' in path or '#' in path:raise ValueError('3D任务路径无效。')
    request=Request(API+path,data=json.dumps(payload).encode() if payload is not None else None,headers={'Authorization':'Bearer '+settings['api_key'],'Content-Type':'application/json'},method=method)
    try:
        from provider_config import safe_opener
        with safe_opener().open(request,timeout=45) as response:
            raw=response.read(2*1024*1024+1)
            if len(raw)>2*1024*1024:raise RemoteRequestError('3D服务响应超过限制。')
            result=json.loads(raw)
            if not isinstance(result,dict):raise RemoteRequestError('3D服务响应格式无效。')
            return result
    except HTTPError as exc:raise RemoteRequestError('3D服务HTTP请求失败。',exc.code) from None
    except RemoteRequestError:raise
    except Exception:raise RemoteRequestError('3D服务网络或响应异常；不自动重试。') from None

def _file(workspace,value):
    from blender_command_queue import bounded_path
    return bounded_path(workspace,value)

def prepare_views(workspace,manifest,*,require_review=True):
    """Require explicitly reviewed individual views; never upload a board as one view."""
    from PIL import Image,ImageChops
    if not isinstance(manifest,dict) or set(manifest)!={'schema','views','review'} or manifest['schema']!=1:raise ValueError('专用3D服务需要单独分视图清单；三视拼板不能直接当单物体上传。')
    rows=manifest['views'];review=manifest['review']
    if not isinstance(rows,list) or not 1<=len(rows)<=4:raise ValueError('专用3D服务接受1至4张单物体视图。')
    result=[];seen=set()
    for row in rows:
        if not isinstance(row,dict) or set(row)-{'role','file','sha256','source'} or not {'role','file','sha256'}<=set(row):raise ValueError('分视图字段无效。')
        if row['role'] not in ('front','back','left','right') or row['role'] in seen:raise ValueError('分视图朝向须唯一，第一张必须为front。')
        seen.add(row['role']);path=_file(workspace,row['file'])
        if not path.is_file() or path.stat().st_size>20*1024*1024 or sha(path)!=row['sha256']:raise ValueError('分视图文件缺失、过大或指纹改变。')
        with Image.open(path) as image:
            if image.format not in ('PNG','JPEG','WEBP') or min(image.size)<32 or image.width*image.height>40_000_000:raise ValueError('分视图格式或尺寸不支持。')
            image.load();mime={'PNG':'image/png','JPEG':'image/jpeg','WEBP':'image/webp'}[image.format]
            frozen=dict(role=row['role'],file=row['file'],sha256=row['sha256'],width=image.width,height=image.height,mime=mime)
            if 'source' in row:
                source=row['source']
                if not isinstance(source,dict) or set(source)!={'file','sha256','crop'}:raise ValueError('裁切来源须记录原文件、指纹与原像素矩形。')
                original=_file(workspace,source['file']);crop=source['crop']
                if sha(original)!=source['sha256'] or not isinstance(crop,list) or len(crop)!=4 or any(type(v) is not int for v in crop):raise ValueError('裁切来源指纹或矩形无效。')
                x,y,w,h=crop
                with Image.open(original) as src:
                    if min(x,y)<0 or min(w,h)<32 or x+w>src.width or y+h>src.height or image.size!=(w,h):raise ValueError('分视图裁切越界或发生缩放。')
                    if ImageChops.difference(src.crop((x,y,x+w,y+h)).convert('RGBA'),image.convert('RGBA')).getbbox(alpha_only=False):raise ValueError('分视图并非记录的原像素裁切。')
                frozen['source']=source
        result.append(frozen)
    if result[0]['role']!='front':raise ValueError('第一张视图必须为front。')
    if require_review and (not isinstance(review,dict) or review.get('kind')!='agent' or review.get('status')!='approved' or not isinstance(review.get('reviewer'),str) or not review['reviewer'] or review.get('single_object_views') is not True or review.get('coherent_object') is not True or review.get('view_digest')!=digest(result)):raise ValueError('分视图需由审查智能体核对单物体、同身份及清单指纹后才能发送。')
    return result

def inspect_views(workspace,rows):
    """Non-network review packet; computes the digest without claiming approval."""
    views=prepare_views(workspace,dict(schema=1,views=rows,review={}),require_review=False)
    return dict(views=views,view_digest=digest(views),status='needs_agent_review',model_calls=0)

def request_spec(settings,views):
    return dict(schema=1,provider='meshy',endpoint=CREATE,views=views,parameters=dict(ai_model=settings['ai_model'],geometry_resolution=settings['geometry_resolution'],should_texture=True,texture_model=settings['texture_model'],enable_pbr=True,texture_resolution=settings['texture_resolution'],should_remesh=False,target_formats=['glb'],image_enhancement=False),quality_policy='high_detail_first_no_automatic_remote_downgrade')

@contextmanager
def job_lock(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    with (folder/'job.lock').open('a+b') as stream:
        try:
            stream.seek(0)
            if not stream.read(1):stream.write(b'0');stream.flush()
            stream.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:raise failure('原3D任务正在操作中；未重复派发。',code='model_job_busy') from None
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream,fcntl.LOCK_UN)

def _task_id(value):
    if not isinstance(value,str) or not 1<=len(value)<=200 or not re.fullmatch(r'[A-Za-z0-9_-]+',value):raise ValueError('3D服务未返回安全可查询的任务编号。')
    return value

def step(folder,workspace,settings,spec,*,transport=None):
    """Exactly one state transition. All POST uncertainty remains durable."""
    transport=transport or api_request;folder=Path(folder);fingerprint=digest(spec)
    with job_lock(folder):
        statefile=folder/'job.json'
        if statefile.exists():
            state=load(statefile)
            if state['input_digest']!=fingerprint:raise ValueError('同一3D作业不能换输入、视图顺序、模型或精度。')
            if state.get('task_id'):
                if state['state']=='completed':validate_master(folder/'master.glb',expected=state['master_sha256']);return state
                if state['state'] in ('failed','canceled'):return state
                tid=_task_id(state['task_id'])
                state['poll_requests']=state.get('poll_requests',0)+1;write(statefile,state)
                try:reply=transport(settings,'GET',CREATE+'/'+quote(tid,safe=''))
                except Exception:raise failure('原3D任务编号已保存；本次查询失败，下次只查询原任务，不重发生成。',code='model_poll_failed') from None
                if reply.get('id')!=tid or reply.get('status') not in ('PENDING','IN_PROGRESS','SUCCEEDED','FAILED','CANCELED'):raise failure('原3D任务查询身份或状态无效；不重发生成。',code='model_poll_invalid')
                state.update(state=reply['status'].lower(),progress=reply.get('progress'),checked_at=time.time(),consumed_credits=reply.get('consumed_credits'))
                if reply['status']=='SUCCEEDED':
                    state['model_urls']={'glb':reply.get('model_urls',{}).get('glb')}
                    write(folder/'provider-result.json',{key:reply[key] for key in ('id','type','status','progress','model_urls','texture_urls','consumed_credits','started_at','created_at','finished_at') if key in reply})
                elif reply['status']=='FAILED':state['error_category']='provider_task_failed'
                write(statefile,state);return state
            if state['state'] in ('creating','unknown'):raise failure('原3D创建请求结果未知且无任务编号；禁止重发、切服务或降低精度。',outcome='unknown',code='model_create_unknown')
            raise failure('原3D创建已拒绝，需显式新尝试；不会自动重发。',outcome='rejected',code='model_create_rejected')
        # Validate actual bytes again immediately before durable dispatch registration.
        images=[]
        for view in spec['views']:
            path=_file(workspace,view['file']);raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=view['sha256']:raise ValueError('发送前分视图内容改变。')
            images.append('data:'+view['mime']+';base64,'+base64.b64encode(raw).decode('ascii'))
        payload=dict(spec['parameters'],image_urls=images)
        state=dict(schema=1,state='creating',input_digest=fingerprint,request=spec,create_request_id=uuid.uuid4().hex,created_at=time.time(),task_id=None,consumed_credits=None,create_dispatches=1,poll_requests=0)
        write(folder/'request.json',spec);write(statefile,state)
        try:
            reply=transport(settings,'POST',CREATE,payload);state['task_id']=_task_id(reply.get('result'));state.update(state='accepted',accepted_at=time.time());write(statefile,state);return state
        except Exception as exc:
            code=getattr(exc,'http_status',None);known=code is not None and 400<=code<500
            state.update(state='rejected' if known else 'unknown',http_status=code,error_category='create_rejected' if known else 'create_result_unknown');write(statefile,state)
            raise failure('3D创建被拒绝；原记录保留，不自动重发。' if known else '3D创建结果未知；原记录保留，无任务编号时不会重发。',outcome='rejected' if known else 'unknown',code='model_create_rejected' if known else 'model_create_unknown') from None

class AssetHTTPSHandler(PublicHTTPSHandler):
    def https_open(self,req):
        parsed=urlsplit(req.full_url)
        if parsed.fragment or parsed.username or parsed.password or any(ord(c)<33 for c in req.full_url):raise ValueError('模型下载地址无效。')
        validate_base_url(urlunsplit((parsed.scheme,parsed.netloc,parsed.path,'','')))
        # PublicHTTPSConnection still pins a public IP with TLS verification.
        return self.do_open(__import__('provider_config').PublicHTTPSConnection,req,context=self._context)

def asset_url(value):
    if not isinstance(value,str):raise ValueError('原3D任务未返回GLB地址。')
    parsed=urlsplit(value)
    if parsed.fragment or parsed.username or parsed.password or any(ord(c)<33 for c in value):raise ValueError('模型下载地址无效。')
    validate_base_url(urlunsplit((parsed.scheme,parsed.netloc,parsed.path,'','')))
    return value

def validate_master(path,expected=None):
    # Bounded structural validation, not an artistic or game-runtime acceptance.
    import math
    path=Path(path)
    if path.stat().st_size>MAX_GLB:raise ValueError('GLB超过本机母版上限。')
    raw=path.read_bytes()
    if expected and hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('高精细母版指纹改变。')
    if len(raw)<28 or raw[:4]!=b'glTF' or struct.unpack_from('<II',raw,4)!=(2,len(raw)):raise ValueError('3D服务未返回完整GLB 2.0。')
    chunks=[];offset=12
    while offset<len(raw):
        if offset+8>len(raw):raise ValueError('GLB块头截断。')
        length,kind=struct.unpack_from('<II',raw,offset);offset+=8
        if length%4 or offset+length>len(raw):raise ValueError('GLB块长度无效。')
        chunks.append((kind,raw[offset:offset+length]));offset+=length
    if len(chunks)!=2 or chunks[0][0]!=0x4e4f534a or chunks[1][0]!=0x004e4942:raise ValueError('母版必须包含JSON和内嵌BIN，不接受外部依赖。')
    doc=json.loads(chunks[0][1]);binary=chunks[1][1];buffers=doc.get('buffers',[])
    if doc.get('asset',{}).get('version')!='2.0' or not doc.get('meshes'):raise ValueError('GLB没有可交付网格。')
    if len(buffers)!=1 or buffers[0].get('uri') or type(buffers[0].get('byteLength')) is not int or not 0<buffers[0]['byteLength']<=len(binary) or len(binary)-buffers[0]['byteLength']>3:raise ValueError('GLB内嵌缓冲区无效。')
    views=doc.get('bufferViews',[]);accessors=doc.get('accessors',[])
    for view in views:
        start=view.get('byteOffset',0);size=view.get('byteLength')
        if view.get('buffer')!=0 or type(start) is not int or type(size) is not int or start<0 or size<=0 or start+size>buffers[0]['byteLength']:raise ValueError('GLB缓冲视图越界。')
    sizes={5120:1,5121:1,5122:2,5123:2,5125:4,5126:4};dims={'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4}
    def accessor(index):
        if type(index) is not int or not 0<=index<len(accessors):raise ValueError('GLB访问器编号无效。')
        acc=accessors[index];vi=acc.get('bufferView');count=acc.get('count');component=acc.get('componentType');dim=acc.get('type')
        if type(vi) is not int or not 0<=vi<len(views) or type(count) is not int or count<=0 or component not in sizes or dim not in dims or acc.get('sparse'):raise ValueError('GLB访问器不受支持或无效。')
        view=views[vi];size=sizes[component]*dims[dim];stride=view.get('byteStride',size);start=acc.get('byteOffset',0)
        if type(stride) is not int or stride<size or stride%sizes[component] or type(start) is not int or start<0 or start%sizes[component] or start+(count-1)*stride+size>view['byteLength']:raise ValueError('GLB访问器超出缓冲视图。')
        return acc,view.get('byteOffset',0)+start,stride
    vertices=triangles=0
    for mesh in doc['meshes']:
        if not mesh.get('primitives'):raise ValueError('GLB含空网格。')
        for primitive in mesh['primitives']:
            acc,start,stride=accessor(primitive.get('attributes',{}).get('POSITION'))
            if acc['type']!='VEC3' or acc['componentType']!=5126 or primitive.get('mode',4)!=4:raise ValueError('母版需要浮点顶点与三角网格。')
            for i in range(acc['count']):
                if not all(math.isfinite(v) for v in struct.unpack_from('<fff',binary,start+i*stride)):raise ValueError('GLB顶点含非有限值。')
            vertices+=acc['count'];count=acc['count']
            if 'indices' in primitive:
                index,istart,istride=accessor(primitive['indices']);count=index['count']
                if index['type']!='SCALAR' or index['componentType'] not in (5121,5123,5125):raise ValueError('GLB索引格式无效。')
                fmt={5121:'<B',5123:'<H',5125:'<I'}[index['componentType']]
                if any(struct.unpack_from(fmt,binary,istart+i*istride)[0]>=acc['count'] for i in range(count)):raise ValueError('GLB三角索引越界。')
            if count%3:raise ValueError('GLB三角索引数量无效。')
            triangles+=count//3
    for image in doc.get('images',[]):
        vi=image.get('bufferView')
        if image.get('uri') or type(vi) is not int or not 0<=vi<len(views) or image.get('mimeType') not in ('image/png','image/jpeg','image/webp'):raise ValueError('母版纹理不是支持的内嵌图像。')
    if triangles<=0:raise ValueError('GLB没有三角网格。')
    return dict(glb_sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),meshes=len(doc['meshes']),vertices=vertices,triangles=triangles,materials=len(doc.get('materials',[])),embedded_images=len(doc.get('images',[])),source_version_hidden=True,game_verified=False)

def download_master(folder,*,opener=None):
    folder=Path(folder)
    with job_lock(folder):
        state=load(folder/'job.json')
        if state['state']=='completed':return validate_master(folder/'master.glb',state['master_sha256'])
        if state['state']!='succeeded' or not state.get('task_id'):raise ValueError('原3D任务尚未成功，不能下载母版。')
        url=state.get('model_urls',{}).get('glb')
        asset_url(url)
        if (folder/'master.glb').exists():
            # A crash after atomic rename but before receipt is reconciled, never overwritten.
            result=validate_master(folder/'master.glb');state.update(state='completed',master_sha256=result['glb_sha256'],download_recovered=True);write(folder/'job.json',state);return result
        temporary=folder/('master-'+uuid.uuid4().hex+'.partial')
        try:
            # Deliberately no API headers or cookies, even on same-origin URLs.
            request=Request(url,headers={'Accept':'model/gltf-binary'},method='GET')
            client=opener or build_opener(ProxyHandler({}),AssetHTTPSHandler(),_NoRedirect(),_NoHTTP())
            with client.open(request,timeout=120) as response,temporary.open('xb') as target:
                total=0
                while True:
                    part=response.read(1024*1024)
                    if not part:break
                    total+=len(part)
                    if total>MAX_GLB:raise ValueError('GLB超过本机母版下载上限，未自动购买更低精度。')
                    target.write(part)
            result=validate_master(temporary);temporary.replace(folder/'master.glb');write(folder/'master.json',result);state.update(state='completed',master_sha256=result['glb_sha256'],downloaded_at=time.time());write(folder/'job.json',state);return result
        except Exception:
            raise failure('原3D任务已成功但母版下载或校验失败；保留原任务编号，只重取产物，不重购网格。',code='model_download_failed') from None
        finally:
            if temporary.exists():temporary.unlink()
