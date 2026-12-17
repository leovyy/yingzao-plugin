from code_assets import code_asset
"""Portable local drawing MCP server. Runs inside Yingzao.exe, no Python install.

Only fixed local-art operations and read-only Blender scene inspection are
exposed. Generic external MCP profiles remain a separate, explicit choice.
"""
import io,json,os,socket,subprocess,sys,time
from pathlib import Path

PROCESS_SCHEMA={'type':'object','properties':{'workspace':{'type':'string'},'source':{'type':'string'},'operation':{'type':'string','enum':['editable','resize','layers']},'width':{'type':'integer'},'height':{'type':'integer'},'layers':{'type':'array','items':{'type':'object'}}},'required':['workspace','source'],'additionalProperties':False}
NAMES=('yingzao_connection_status','art__art_status','art__gimp_process','art__krita_process','yingzao_start_blender','blender__get_scene_info','yingzao_build_model','yingzao_preview_model')
MODEL_SCHEMA={'type':'object','properties':{'workspace':{'type':'string'},'job':{'type':'string'},'visible':{'type':'boolean','default':True}},'required':['workspace','job'],'additionalProperties':False}
REFERENCE_SCHEMA={'type':'object','properties':{'workspace':{'type':'string'},'source':{'type':'string'}},'required':['workspace','source'],'additionalProperties':False}

def find_software():
    bases=[Path(os.environ.get('PROGRAMFILES','C:/Program Files')),Path('D:/')]
    candidates={
        'gimp':[Path('D:/GIMP/bin/gimp-console-3.2.exe'),*[p for root in bases for p in root.glob('GIMP*/bin/gimp-console-3*.exe')]],
        'krita':[Path('D:/Krita/bin/krita.exe'),*[root/'Krita/bin/krita.exe' for root in bases]],
        'blender':[Path('D:/Blender/blender.exe'),*Path('D:/Yingzao-tools/apps').glob('blender*/blender.exe'),*[p for root in bases for p in root.glob('Blender Foundation/Blender */blender.exe')]]}
    return {name:next((str(p.resolve()) for p in paths if p.is_file()),'') for name,paths in candidates.items()}

def validate_config(config):
    if not isinstance(config,dict):raise ValueError('本机工具配置格式无效。')
    roots=config.get('roots');paths=config.get('software',{})
    if not isinstance(roots,list) or not roots or len(roots)>8:raise ValueError('缺少已授权项目目录。')
    result={'roots':[],'software':{}}
    for root in roots:
        path=Path(root).resolve(strict=True)
        if not path.is_dir():raise ValueError('项目目录不存在。')
        result['roots'].append(str(path))
    for key in ('gimp','krita','blender'):
        value=paths.get(key,'')
        if not value:result['software'][key]='';continue
        path=Path(value)
        valid=path.name.lower().startswith('gimp-console-3') if key=='gimp' else path.name.lower()==key+'.exe'
        if not path.is_absolute() or not path.is_file() or path.suffix.lower()!='.exe' or not valid:raise ValueError(key+' 程序路径无效，请重新选择。')
        result['software'][key]=str(path.resolve())
    return result

def profile_for(config_path):
    root=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
    args=['--local-art-mcp',str(Path(config_path).resolve())]
    if not getattr(sys,'frozen',False):args.insert(0,str(root/'launcher.py'))
    return {'name':'映造内置本机绘图工具','command':str(Path(sys.executable).resolve()),'args':args,'cwd':str(root)}

def tools():
    descriptions=['查看本机绘图工具路径和实际可用状态，不启动软件。','查看 GIMP/Krita 路径。','真实 GIMP 创建 XCF/PNG，或按明确尺寸缩放，或组装现有图层。','真实 Krita 创建 KRA/PNG 或组装现有图层。','打开 Blender 本机桥接工作区，不覆盖已有文件。','只读查看 Blender 当前场景，不修改内容。','仅按已确认设计图和固定结构JSON制作静态模型初稿，保存BLEND、GLB和预览；不执行任意代码。','本机模型参考生成正侧背预览，保留原模型，不执行模型内脚本。']
    return [dict(name=name,description=desc,inputSchema=REFERENCE_SCHEMA if name=='yingzao_preview_model' else MODEL_SCHEMA if name=='yingzao_build_model' else PROCESS_SCHEMA if name in NAMES[2:4] else {'type':'object','properties':{},'additionalProperties':False}) for name,desc in zip(NAMES,descriptions)]

class LocalTools:
    def __init__(self,config):self.config=validate_config(config);self.process=None;self.progress=None
    def call(self,name,args):
        if name not in NAMES or not isinstance(args,dict):raise ValueError('未知工具或参数格式无效。')
        if name in NAMES[:2]:return dict(software=self.config['software'],allowed_roots=self.config['roots'],adapter='ready',software_verified=False)
        if name=='yingzao_preview_model':
            if set(args)!=set(REFERENCE_SCHEMA['properties']):raise ValueError('模型预览需要workspace和source。')
            if not self.config['software']['blender']:raise ValueError('请先选择Blender生成模型参考预览。')
            from model_references import render
            return render(self.config['software']['blender'],allowed_roots=self.config['roots'],**args)
        if name=='yingzao_build_model':
            if set(args)-set(MODEL_SCHEMA['properties']) or not {'workspace','job'}<=set(args):raise ValueError('建模工具需要workspace和job。')
            if not self.config['software']['blender']:raise ValueError('请先在工具连接的新机设置中选择Blender。')
            from blender_model_job import execute
            return execute(self.config['software']['blender'],allowed_roots=self.config['roots'],on_stage=self.progress,**args)
        if name in NAMES[2:4]:
            if set(args)-set(PROCESS_SCHEMA['properties']):raise ValueError('存在不支持的工具参数。')
            import local_art_tools as art
            kind='gimp' if name==NAMES[2] else 'krita';path=self.config['software'][kind]
            if not path:raise ValueError('尚未安装或选择 '+kind+'。请打开“新机设置 / 检测软件”。')
            if kind=='gimp':art.GIMP=Path(path)
            else:art.KRITA=Path(path)
            return art.execute(kind,allowed_roots=self.config['roots'],**args)
        if args:raise ValueError('这个工具不接受额外参数。')
        if name=='blender__get_scene_info':return self.scene()
        if self.listening():return {'ok':True,'message':'Blender 桥接端口已就绪；请点查看场景验证。'}
        path=self.config['software']['blender']
        if not path:raise ValueError('未找到 Blender。请先安装并在新机设置中选择程序。')
        resource=code_asset('blender_local_bridge.py')
        state=Path(self.config['roots'][0])/'.blender-bridge';state.mkdir(exist_ok=True)
        env=dict(os.environ,BLENDER_USER_CONFIG=str(state/'config'),BLENDER_USER_SCRIPTS=str(state/'scripts'))
        with (state/'launch.log').open('ab') as log:
            from code_assets import blender_argv
            self.process=subprocess.Popen(blender_argv([path,'--factory-startup','--python',str(resource)]),cwd=state,env=env,stdout=log,stderr=log)
        for _ in range(60):
            if self.listening():return {'ok':True,'pid':self.process.pid,'message':'Blender 桥接已就绪，可查看场景。'}
            if self.process.poll() is not None:raise ValueError('Blender 启动未完成，请查看 '+str(state/'launch.log'))
            time.sleep(.25)
        return {'ok':False,'outcome':'unknown','pid':self.process.pid,'error':'Blender 已启动但桥接尚未就绪；请查看场景，不自动重复启动。'}
    def listening(self):
        try:
            with socket.create_connection(('127.0.0.1',19876),timeout=.25):return True
        except OSError:return False
    def scene(self):
        with socket.create_connection(('127.0.0.1',19876),timeout=3) as connection:
            connection.settimeout(10);connection.sendall(b'{"type":"get_scene_info","params":{}}');data=b''
            while len(data)<1024*1024:
                part=connection.recv(65536)
                if not part:break
                data+=part
                try:response=json.loads(data);break
                except ValueError:continue
            else:raise ValueError('Blender 场景信息过大。')
        response=json.loads(data)
        if response.get('status')=='error':raise ValueError(str(response.get('message','Blender 查询失败')))
        return response.get('result',response)

def rpc(server,message,notify=None):
    ident=message.get('id');method=message.get('method');params=message.get('params',{})
    if ident is None:return None
    response={'jsonrpc':'2.0','id':ident}
    try:
        if method=='initialize':response['result']={'protocolVersion':'2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'Yingzao built-in local tools','version':'1.0'}}
        elif method=='ping':response['result']={}
        elif method=='tools/list':response['result']={'tools':tools()}
        elif method=='tools/call':
            try:
                token=params.get('_meta',{}).get('progressToken');count=[0]
                def progress(text):
                    count[0]+=1
                    if notify and token is not None:notify({'jsonrpc':'2.0','method':'notifications/progress','params':{'progressToken':token,'progress':count[0],'message':text}})
                server.progress=progress
                result=server.call(params.get('name'),params.get('arguments',{}));failed=result.get('ok') is False
                response['result']={'content':[{'type':'text','text':json.dumps(result,ensure_ascii=False)}],'structuredContent':result,'isError':failed}
            except Exception as exc:
                from local_art_tools import ArtToolUncertain
                result={'ok':False,'error':str(exc),'outcome':'unknown' if isinstance(exc,ArtToolUncertain) else 'failed'}
                response['result']={'content':[{'type':'text','text':json.dumps(result,ensure_ascii=False)}],'structuredContent':result,'isError':True}
            finally:server.progress=None
        else:response['error']={'code':-32601,'message':'Unsupported method'}
    except Exception as exc:response['error']={'code':-32602,'message':str(exc)}
    return response

def streams():
    if sys.stdin is not None and sys.stdout is not None:return sys.stdin.buffer,sys.stdout.buffer
    # PyInstaller GUI executables set sys.std* to None even with inherited pipes.
    import ctypes as C,msvcrt
    kernel=C.WinDLL('kernel32');kernel.GetStdHandle.argtypes=[C.c_ulong];kernel.GetStdHandle.restype=C.c_void_p
    read=msvcrt.open_osfhandle(kernel.GetStdHandle(-10 & 0xffffffff),os.O_RDONLY|os.O_BINARY)
    write=msvcrt.open_osfhandle(kernel.GetStdHandle(-11 & 0xffffffff),os.O_WRONLY|os.O_BINARY)
    return os.fdopen(read,'rb'),os.fdopen(write,'wb')

def run(config_path):
    path=Path(config_path)
    if not path.is_absolute() or path.stat().st_size>32768:raise ValueError('本机工具配置路径无效。')
    server=LocalTools(json.loads(path.read_text(encoding='utf-8')));reader,writer=streams()
    from process_lifetime import Lifetime
    from app_paths import data_root
    lifetime=Lifetime(data_root(),'local-art-mcp')
    try:
        for line in lifetime.lines(reader,8*1024*1024+1):
            if len(line)>8*1024*1024:return 1
            try:
                message=json.loads(line)
                if not isinstance(message,dict):continue
                def notify(value):writer.write((json.dumps(value,ensure_ascii=False)+'\n').encode('utf-8'));writer.flush()
                response=rpc(server,message,notify)
            except ValueError:response={'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error'}}
            if response is not None:writer.write((json.dumps(response,ensure_ascii=False)+'\n').encode('utf-8'));writer.flush()
    finally:
        if server.process and server.process.poll() is None:
            server.process.terminate()
            try:server.process.wait(3)
            except subprocess.TimeoutExpired:server.process.kill();server.process.wait(3)
        lifetime.close()
    return 0
