"""Private loopback desktop workbench with live state and acknowledged UI actions."""
import hashlib,json,mimetypes,secrets,threading,time,re,os,socket
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,unquote,quote
from workbench_core import Workbench

class LoopbackHTTPServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR permits two live listeners, mixing runtime identities.
    allow_reuse_address=os.name!='nt'
    def server_bind(self):
        if os.name=='nt':self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

class WorkbenchServer:
    def __init__(self,data_root,*,assets=None,port=0,token=None,core=None,background_services=True,plugin_mode=False,automatic_analysis=False):
        if type(port) is not int or not 0<=port<=65535:raise ValueError('本机工作台端口无效。')
        if token is not None and not re.fullmatch('[A-Za-z0-9_-]{24,80}',token):raise ValueError('本机工作台会话无效。')
        self.port=port;self.core=core or Workbench(data_root);self.assets=Path(assets or Path(__file__).with_name('workbench_assets'));self.token=token or secrets.token_urlsafe(32);self.id=secrets.token_hex(16);self.closed=threading.Event();self.server=None;self.sequence=0;self.fingerprint=None
        self.background_services=background_services;self.plugin_mode=plugin_mode;self.automatic_analysis=automatic_analysis
        self.clipboard_lock=threading.Lock();self.clipboard_batches=[]
        self.model_check_lock=threading.Lock();self.plugin_clients={};self.plugin_presence_lock=threading.Lock()
    @property
    def origin(self):return 'http://127.0.0.1:'+str(self.server.server_port)
    @property
    def url(self):return self.origin+'/'+self.token+'/'
    def snapshot(self):
        from app_version import VERSION
        state=self.core.snapshot();state.update(version=VERSION,instance_id=self.id,frontend_revision=hashlib.sha256(b''.join((self.assets/name).read_bytes() for name in ('app.js','style.css','index.html','assistant-ui.js','assistant-ui.css','workflow-ui.js','workflow-ui.css','persona-ui.js','persona-ui.css','model-input-ui.js'))).hexdigest())
        digest=hashlib.sha256(json.dumps(state,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        if digest!=self.fingerprint:self.sequence+=1;self.fingerprint=digest
        return self.sequence,state
    def frontend_seen(self):
        with self.plugin_presence_lock:return any(t>time.monotonic()-5 for t in self.plugin_clients.values())
    def visible_projects(self):
        with self.plugin_presence_lock:
            return [pid for pid,stamp in getattr(self,'project_presence',{}).items() if stamp>time.monotonic()-6][:64]
    def start(self):
        app=self
        class Handler(BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*args):pass
            def setup(self):super().setup();self.connection.settimeout(12)
            def handle_one_request(self):
                try:super().handle_one_request()
                except (ConnectionAbortedError,ConnectionResetError,BrokenPipeError):
                    # 标签页关闭可打断 keep-alive 的下一次读取。只关闭连接，绝不重放已处理的请求。
                    self.close_connection=True
            def _headers(self,code,mime,length=None,download=None):
                self.send_response(code);self.send_header('Content-Type',mime);self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Content-Type-Options','nosniff')
                script_policy="'self'";style_policy="'self'"
                if getattr(self,'plugin_page',False):
                    import base64
                    html=Path(__file__).with_name('api_plugin.html').read_text(encoding='utf-8')
                    def hashes(tag):return ' '.join("'sha256-"+base64.b64encode(hashlib.sha256(block.encode()).digest()).decode()+"'" for block in re.findall('<'+tag+'>([\\s\\S]*?)</'+tag+'>',html))
                    script_policy+=' '+hashes('script');style_policy+=' '+hashes('style')
                self.send_header('Content-Security-Policy',f"default-src 'self'; script-src {script_policy}; style-src {style_policy}; img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
                if length is not None:self.send_header('Content-Length',str(length))
                if self.close_connection:self.send_header('Connection','close')
                if download is not None:self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(download,safe=''))
                self.end_headers()
            def reply(self,code,value):
                data=json.dumps(value,ensure_ascii=False).encode('utf-8');self._headers(code,'application/json; charset=utf-8',len(data));self.wfile.write(data)
            def route(self,write=False):
                if self.client_address[0]!='127.0.0.1' or self.headers.get_all('Host')!=[app.origin.removeprefix('http://')]:raise PermissionError('仅允许本机工作台访问。')
                origin=self.headers.get('Origin')
                if origin and origin!=app.origin or write and origin!=app.origin:raise PermissionError('工作台来源不匹配。')
                if self.headers.get('Sec-Fetch-Site')=='cross-site':raise PermissionError('不允许跨站操作。')
                path=urlsplit(self.path).path;prefix='/'+app.token+'/'
                if not path.startswith(prefix):raise PermissionError('工作台会话已失效，请从映造重新打开。')
                return path[len(prefix):]
            def body(self):
                if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('需要JSON格式的操作参数。')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=256*1024:raise ValueError('操作参数过大。')
                value=json.loads(self.rfile.read(size))
                if not isinstance(value,dict):raise ValueError('操作参数无效。')
                return value
            def send_file(self,path,download=None):
                size=path.stat().st_size
                if size>512*1024*1024:raise ValueError('素材超过工作台预览上限。')
                mime={'.webp':'image/webp','.mp4':'video/mp4'}.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
                self._headers(200,'application/octet-stream' if download is not None else mime or 'application/octet-stream',size,download)
                with path.open('rb') as stream:
                    while chunk:=stream.read(65536):self.wfile.write(chunk)
            def do_GET(self):
                try:
                    route=self.route()
                    if route=='api/plugin/identity':return self.reply(200,dict(runtime_version=__import__('runtime_identity').VERSION,runtime_protocol=__import__('runtime_identity').PROTOCOL,instance_id=app.id,mode='api_plugin' if app.plugin_mode else 'application',frontend_seen=app.frontend_seen(),visible_projects=app.visible_projects()))
                    # 同源界面只读明确登记的图像，禁止把整个素材目录映射成路由。
                    art_files=('first-flight.png', 'prima.png', 'dream.png', 'tide.png', 'archive.png', 'argent.png', 'sigil.png', 'theatre.png', 'bench.png', 'editkeys.png')
                    if app.plugin_mode:
                        allowed={'','workbench.html','plugin.html','plugin-workbench.js','animation-workbench.js','plugin-workbench.css','workbench-shell.css','api/plugin/icon','api/plugin','api/plugin/settings','api/plugin/state','api/plugin/project-update','api/plugin/workflows','composition-canvas.js','manual-canvas.js','api/model-settings','api/model-service-settings'}
                        # 画廊与对象关系页只使用工作台的同源静态资源与已登记图片。
                        allowed.update(('genesis-gallery.js','genesis-gallery.css','studio-layers.js','studio-layers.css','studio-scene.js','studio-scene.css','studio-cinema.js','studio-cinema.css',*art_files))
                        if route not in allowed and not route.startswith(('api/project-image/','api/file/','api/plugin/artifact/','api/plugin/layout/','api/plugin/animation/','api/plugin/aesthetic-image/','api/plugin/manual-canvas/','api/plugin/prompt/')):
                            return self.reply(404,dict(error='API 插件不提供应用内聊天、宿主绑定或连接向导。'))
                    if route.startswith('api/plugin/manual-canvas/'):
                        from workbench_graph_canvas import read, work_item, asset_path
                        parts = route.removeprefix('api/plugin/manual-canvas/').split('/')
                        if len(parts) == 2:
                            return self.reply(200,read(app.core.store,*parts))
                        if len(parts) == 4:
                            pid, work, kind, ident = parts
                            project, _ = work_item(app.core.store,pid,work)
                            return self.send_file(asset_path(app.core.store,pid,project,work,kind,ident))
                        raise ValueError('合成画布路径无效。')
                    if route.startswith('api/plugin/aesthetic-image/'):
                        from plugin_aesthetics import media
                        pieces=route.removeprefix('api/plugin/aesthetic-image/').split('/')
                        if len(pieces)!=3:raise ValueError('审美图片编号无效。')
                        return self.send_file(media(app.core,*pieces))
                    if route=='api/plugin/icon':
                        return self.send_file(Path(__file__).with_name('plugin_assets')/'yingzao.ico')
                    if route in art_files:return self.send_file(app.assets/route)
                    if route=='api/plugin/settings':
                        from plugin_surface import settings_read
                        return self.reply(200,settings_read(app.core))
                    if route=='api/plugin/state':
                        from plugin_surface import snapshot
                        from urllib.parse import parse_qs
                        query=parse_qs(urlsplit(self.path).query)
                        pid=query.get('project',[None])[0]
                        return self.reply(200,snapshot(app.core,pid,compact_prompts=query.get('compact_prompts')==['1']))
                    if route=='api/plugin/project-update':
                        from urllib.parse import parse_qs
                        from production_store import identifier
                        pid = identifier(parse_qs(urlsplit(self.path).query).get('project', [''])[0])
                        with app.core.store.connect() as db:
                            row = db.execute('SELECT updated FROM projects WHERE id=?', (pid,)).fetchone()
                        return self.reply(200,dict(updated_at=row[0] if row else None))
                    if route.startswith('api/plugin/prompt/'):
                        from plugin_surface import prompt_detail
                        pieces=route.removeprefix('api/plugin/prompt/').split('/')
                        if len(pieces)!=2:raise ValueError('提示词编号无效。')
                        return self.reply(200,prompt_detail(app.core,*pieces))
                    if route=='api/plugin/workflows':
                        from urllib.parse import parse_qs
                        from workflow_repository import catalog, skill_guidance
                        method = parse_qs(urlsplit(self.path).query).get('query', [''])[0]
                        return self.reply(200,skill_guidance(app.core,method) if method else catalog(app.core))
                    if route.startswith('api/plugin/animation/'):
                        from animation_surface import file
                        from urllib.parse import parse_qs,unquote
                        pieces=route.removeprefix('api/plugin/animation/').split('/')
                        if len(pieces)!=3:raise ValueError('动画文件编号无效。')
                        path=file(app.core,pieces[0],pieces[1],unquote(pieces[2]))
                        return self.send_file(path,path.name if parse_qs(urlsplit(self.path).query).get('download')==['1'] else None)
                    if route.startswith('api/plugin/layout/'):
                        from layout_first import export
                        from production_store import identifier
                        import io,zipfile
                        pid=identifier(route.removeprefix('api/plugin/layout/'))
                        result=export(app.core.store,pid)
                        folder=Path(result['directory']);buffer=io.BytesIO()
                        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
                            for path in sorted(folder.rglob('*')):
                                if path.is_file():archive.write(path,path.relative_to(folder).as_posix())
                        data=buffer.getvalue();self.send_response(200)
                        self.send_header('Content-Type','application/zip');self.send_header('Content-Length',str(len(data)))
                        self.send_header('Content-Disposition','attachment; filename="yingzao-layout-'+pid+'.zip"')
                        self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data);return
                    if route.startswith('api/plugin/artifact/'):
                        from production_panel import _image_record
                        from open_source_jobs import sha
                        pieces=route.removeprefix('api/plugin/artifact/').split('/')
                        if len(pieces)!=3:raise ValueError('产物编号无效。')
                        pid,kind,ident=pieces
                        row=_image_record(app.core.store.get(pid),kind,ident)
                        path=app.core.source(app.core.store.file(pid,row['file']))
                        if path.stat().st_size>40*1024*1024 or sha(path)!=row['sha256']:raise ValueError('产物指纹不符，未下载。')
                        return self.send_file(path,download=path.name)
                    if route=='workbench.html':return self.send_file(app.assets/'plugin-workbench.html')
                    if route=='' and app.plugin_mode:
                        self.plugin_page=True
                        return self.send_file(Path(__file__).with_name('api_plugin.html'))
                    if route in ('plugin-workbench.js','animation-workbench.js','composition-canvas.js','manual-canvas.js','plugin-workbench.css','workbench-shell.css','genesis-gallery.js','genesis-gallery.css','studio-layers.js','studio-layers.css','studio-scene.js','studio-scene.css','studio-cinema.js','studio-cinema.css'):return self.send_file(app.assets/route)
                    if route=='api/state':return self.reply(200,app.snapshot()[1])
                    if route=='api/plugin':
                        from api_plugin import status
                        return self.reply(200,status(app.core))
                    if route=='api/host-setup':
                        from host_connections import discover
                        return self.reply(200,discover(app.core.root))
                    if route=='api/model-service-settings':
                        from model_service_settings import public_settings
                        return self.reply(200,public_settings(app.core))
                    if route=='api/model-settings':
                        from configured_production import public_settings
                        return self.reply(200,public_settings(app.core))
                    if route=='api/model-settings/catalog':
                        from configured_production import model_catalog
                        return self.reply(200,model_catalog(app.core))
                    if route=='api/connection-config':return self.reply(200,app.core.connection_config())
                    if route=='api/events':
                        self._headers(200,'text/event-stream; charset=utf-8');self.close_connection=True;last=-1;started=time.monotonic()
                        while not app.closed.is_set() and time.monotonic()-started<180:
                            seq,state=app.snapshot()
                            if seq!=last:
                                data='id: '+str(seq)+'\nevent: state\ndata: '+json.dumps(state,ensure_ascii=False,separators=(',',':'))+'\n\n';self.wfile.write(data.encode('utf-8'));self.wfile.flush();last=seq
                            app.closed.wait(.45)
                        return
                    if route.startswith('api/project-image/'):
                        from production_panel import resolve_image
                        pieces=route.removeprefix('api/project-image/').split('/')
                        if len(pieces)!=3:raise ValueError('项目图片编号无效。')
                        data,mime=resolve_image(app.core.store,*pieces);self._headers(200,mime,len(data));self.wfile.write(data);return
                    if route.startswith('api/file/'):return self.send_file(app.core.file(route.removeprefix('api/file/')))
                    if re.fullmatch(r'api/chat-file/[a-f0-9]{32}/[0-9]{1,3}',route):
                        from chat_attachments import download
                        _,_,ident,index=route.split('/')
                        return self.send_file(*download(app.core,ident,int(index)))
                    if route.startswith('api/aesthetic/video/'):
                        from aesthetic_library import video_path
                        return self.send_file(video_path(app.core.root,route.removeprefix('api/aesthetic/video/'),app.core.active.get('project_id')))
                    if re.fullmatch(r'api/aesthetic/bundled-media/[a-f0-9]{64}/[a-f0-9]{64}',route):
                        from aesthetic_catalog import media_path
                        ident,digest=route.split('/')[-2:]
                        return self.send_file(media_path(ident,digest))
                    if route=='':return self.send_file(app.assets/'index.html')
                    if route=='plugin.html':
                        self.plugin_page=True
                        return self.send_file(Path(__file__).with_name('api_plugin.html'))
                    if route in ('app.js','style.css','viewer.js','assistant-ui.js','assistant-ui.css','workflow-ui.js','workflow-ui.css','persona-ui.js','persona-ui.css','model-input-ui.js'):return self.send_file(app.assets/route)
                    if route.startswith(('motion/','motion-v2/')):
                        kind,name=route.split('/',1)
                        allowed=('feed','slice','compress','erase','draw','search','idle_read','idle_hat','idle_stretch','idle_look') if kind=='motion-v2' else ('idle','working','success','error')
                        if name not in tuple(s+'.webp' for s in allowed):raise ValueError('动画不存在。')
                        return self.send_file(Path(__file__).with_name('brand')/('yaya-motion-v2' if kind=='motion-v2' else 'mascot3d')/name)
                    if route in ('brand.png','brand.ico'):
                        return self.send_file(Path(__file__).with_name('brand')/('xiaoying-app-icon-v2.png' if route.endswith('.png') else 'xiaoying-app-icon-v2.ico'))
                    if route in ('app-mark.png','app-mark.ico'):
                        return self.send_file(Path(__file__).with_name('brand')/('yingzao-mark.png' if route.endswith('.png') else 'yingzao-mark.ico'))
                    return self.reply(404,dict(error='此页面不存在。'))
                except PermissionError as exc:return self.reply(403,dict(error=str(exc)))
                except ConnectionError:return
                except (OSError,ValueError,KeyError) as exc:return self.reply(400,dict(error=str(exc)))
                except Exception:return self.reply(500,dict(error='工作台状态暂不可读，已有任务与素材保留。'))
            def do_POST(self):
                # A rejected route may leave an unread body. Do not parse it as
                # the next request on an HTTP/1.1 keep-alive connection.
                self.close_connection=True
                try:
                    route=self.route(write=True)
                    if app.plugin_mode:
                        allowed={'api/plugin/director','api/plugin/genesis','api/plugin/storage','api/plugin/update','api/plugin/settings','api/plugin/internal-api','api/plugin','api/plugin/memory','api/plugin/aesthetics','api/plugin/aesthetics/upload','api/plugin/pause','api/plugin/concurrency','api/model-settings','api/model-settings/catalog','api/model-settings/check','api/model-service-settings','api/model-service-settings/check','api/plugin/presence','api/plugin/open-folder'}
                        if route not in allowed and route != 'api/plugin/image-visible' and not route.startswith('api/plugin/manual-canvas/'):return self.reply(404,dict(error='该操作不属于 API 插件；需求与修改请在宿主 Agent 中描述。'))
                    if route=='api/plugin/director':
                        # 沿用工作台的令牌、来源和启用状态，禁止网页直接指定文件、后端或回图。
                        from studio_director import dispatch
                        return self.reply(200,dispatch(app.core,self.body()) if app.plugin_mode else dict(disabled=True))
                    if route=='api/plugin/genesis':
                        # 复用本机工作台的来源与令牌校验，不接受外部文件路径和派发参数。
                        from api_plugin import status as plugin_status
                        from genesis_studio import execute
                        value=self.body()
                        if not app.plugin_mode or not plugin_status(app.core)['enabled']:
                            return self.reply(403,dict(error='映造尚未启用。'))
                        if not isinstance(value,dict) or set(value)!={'pid','studio'}:
                            raise ValueError('工作台需要项目与创作操作。')
                        pid=value['pid']
                        # 工作台只能查看或编辑既有版本，宿主创作回执仅限 MCP。
                        from genesis_native import PARAMS as native_ops
                        if not isinstance(value['studio'],dict) or value['studio'].get('op') in (*native_ops,'handoff','plan_fix'):
                            raise ValueError('宿主回执请通过插件工具登记。')
                        result=execute(app.core,pid,None,value['studio'])
                        if value['studio']['op']=='export':
                            path=app.core.store.file(pid,result['file'])
                            result.pop('path',None)
                            result['download']=app.core.register_file(path,expected_sha256=result['sha256'])
                        return self.reply(200,result)
                    if route=='api/plugin/image-visible':
                        from plugin_surface import record_image_visible
                        value = self.body()
                        if not isinstance(value,dict) or set(value) != {'pid','candidate_id','visible_at'}:
                            raise ValueError('图片显示回执字段无效。')
                        return self.reply(200,record_image_visible(app.core.store, **value))
                    if route.startswith('api/plugin/manual-canvas/'):
                        from workbench_graph_canvas import LIMIT, export, import_image, save
                        parts = route.removeprefix('api/plugin/manual-canvas/').split('/')
                        if len(parts) == 2:
                            return self.reply(200,save(app.core.store,*parts,self.body()))
                        if len(parts) == 3 and parts[-1] in ('import','export'):
                            size = int(self.headers.get('Content-Length','0'))
                            if not 0 < size <= LIMIT:
                                raise ValueError('图片必须在 24 MiB 以内。')
                            data = self.rfile.read(size)
                            if len(data) != size:
                                raise ValueError('图片传输未完成。')
                            if parts[-1] == 'export':
                                revision = int(self.headers.get('X-Yingzao-Canvas-Revision','0'))
                                return self.reply(200,export(app.core.store,*parts[:2],revision,data))
                            return self.reply(200,import_image(app.core.store,*parts[:2],data))
                        raise ValueError('合成画布路径无效。')
                    if route=='api/plugin/storage':
                        from local_library import overview,open_local,memory_view
                        value=self.body()
                        if not value:return self.reply(200,overview(app.core.root))
                        if set(value)!={'section'}:raise ValueError('资料操作无效。')
                        if value['section']=='memory':memory_view(app.core.root)
                        return self.reply(200,open_local(app.core.root,value['section']))
                    if route=='api/plugin/update':
                        from app_updates import operate
                        return self.reply(200,operate(app.core,**self.body()))
                    if route=='api/plugin/settings':
                        from plugin_surface import settings_update
                        value=self.body()
                        if set(value)!={'set'}:raise ValueError('设置参数无效。')
                        return self.reply(200,settings_update(app.core,value['set']))
                    if route=='api/plugin/internal-api':
                        from api_plugin import configure_internal_api
                        from configured_production import readiness
                        configure_internal_api(app.core,True)
                        ready=readiness(app.core,require_review=False)['configured_ready']
                        return self.reply(200,dict(configured_ready=ready,dispatched=False,model_calls=0,message='已选择映造内部 API。' if ready else '请先配置映造内部 API。'))
                    if route=='api/plugin/presence':
                        value=self.body()
                        if (set(value)-{'client_id','project_id'} or not isinstance(value.get('client_id'),str)
                                or not re.fullmatch('[a-f0-9]{32}',value['client_id'])):raise ValueError('插件页面回执无效。')
                        with app.plugin_presence_lock:
                            now=time.monotonic()
                            app.plugin_clients={k:v for k,v in app.plugin_clients.items() if v>now-10}
                            if len(app.plugin_clients)>=1000:raise ValueError('插件页面连接过多。')
                            app.plugin_clients[value['client_id']]=now
                        pid=value.get('project_id')
                        if pid:
                            from production_store import identifier
                            identifier(pid)
                            project=app.core.store.get(pid)
                            with app.plugin_presence_lock:
                                app.project_presence={p:t for p,t in getattr(app,'project_presence',{}).items() if t>now-6}
                                app.project_presence[pid]=now
                            previous=project.get('workbench_presentation',{})
                            if previous.get('project_id')==pid and previous.get('status')!='frontend_connected':
                                presentation=dict(previous,status='frontend_connected',next_action='none',verification='project_page_heartbeat')
                                app.core.store.change(pid,lambda p:p.update(workbench_presentation=presentation))
                        return self.reply(200,dict(connected=True,instance_id=app.id))
                    if route=='api/plugin/open-folder':
                        value=self.body()
                        if set(value)!={'project_id','folder_id'}:raise ValueError('保存文件夹参数无效。')
                        from plugin_artifacts import open_folder
                        return self.reply(200,open_folder(app.core,value['project_id'],value['folder_id']))
                    if route=='api/plugin/pause':
                        value=self.body()
                        if set(value)!={'project_id'}:raise ValueError('暂停参数无效。')
                        app.core.store.pause(value['project_id'],True)
                        return self.reply(200,dict(status='pause_requested',message='已请求暂停，已派发请求可能仍返回。'))
                    if route=='api/plugin/concurrency':
                        from workflow_admission import configure
                        value=self.body()
                        if set(value)!={'max_concurrent'}:raise ValueError('并发参数无效。')
                        return self.reply(200,configure(app.core,value['max_concurrent']))
                    if route=='api/plugin':
                        from api_plugin import configure
                        value=self.body()
                        if set(value)!={'enabled'}:raise ValueError('仅接受插件 enabled 开关。')
                        return self.reply(200,configure(app.core,value['enabled']))
                    if route=='api/plugin/aesthetics/upload':
                        from plugin_aesthetics import upload
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=24*1024*1024:raise ValueError('参考图片不可为空或超过24MiB。')
                        if self.headers.get('Content-Type','').split(';')[0] not in ('image/png','image/jpeg','image/webp'):
                            raise ValueError('仅支持PNG、JPEG、WebP参考图片。')
                        return self.reply(200,upload(app.core,self.rfile.read(size),
                            unquote(self.headers.get('X-Image-Name','reference.png')),
                            unquote(self.headers.get('X-Collection','我的参考')),
                            self.headers.get('X-Project-Id') or None,
                            source_url=unquote(self.headers.get('X-Source-Url','')) or None))
                    if route=='api/plugin/aesthetics':
                        from plugin_aesthetics import operate
                        return self.reply(200,operate(app.core,**self.body()))
                    if route=='api/plugin/memory':
                        from plugin_memory import operate
                        value=self.body()
                        allowed={'action','project_id','query','offset','work_offset','all_projects','ident','text','expected_revision','source_message_id','operation_id','kind','pinned','enabled'}
                        if set(value)-allowed:raise ValueError('记忆参数无效。')
                        return self.reply(200,operate(app.core,**value))
                    if route in ('api/chat/attachments','api/project/attachments'):
                        from chat_attachments import MEDIA_TYPE,receive
                        self.close_connection=True
                        if self.headers.get('Content-Type')!=MEDIA_TYPE:raise ValueError('附件传输格式无效。')
                        with app.clipboard_lock:
                            now=time.monotonic()
                            refs={key:item for expires,batch in app.clipboard_batches if expires>now for key,item in batch.items()}
                        return self.reply(200,receive(app.core,self.rfile,int(self.headers.get('Content-Length','0')),refs,project=route=='api/project/attachments'))
                    if re.fullmatch(r'api/aesthetic/attach/[a-f0-9]{32}',route):
                        from aesthetic_media import attach,LIMIT
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=LIMIT:self.close_connection=True;return self.reply(413,dict(error='单个附件最多 500 MB。'))
                        return self.reply(200,attach(app.core.root,route.split('/')[-1],app.core.active.get('project_id'),
                            unquote(self.headers.get('X-File-Name','')),size,self.rfile))
                    if route=='api/quick-upload':
                        size=int(self.headers.get('Content-Length','0'))
                        from pet_workflow import submit,feed_project,ACTIONS,VIDEO_ACTIONS
                        from video_feed import VIDEO_EXTENSIONS,VideoTooLarge,check_size,copy_video
                        tool=self.headers.get('X-Quick-Tool','feed')
                        name=Path(unquote(self.headers.get('X-Image-Name','image.png'))).name
                        suffix=Path(name).suffix.lower()
                        is_video=tool in VIDEO_ACTIONS and suffix in VIDEO_EXTENSIONS
                        if tool not in ACTIONS or not (is_video or suffix in ('.png','.jpg','.jpeg','.webp','.bmp','.avif')):raise ValueError('请选择有效工具和文件。')
                        pid=self.headers.get('X-Project-Id') or None
                        if pid:app.core.store.get(pid)
                        if is_video:
                            try:check_size(size)
                            except VideoTooLarge as exc:
                                self.close_connection=True;return self.reply(413,dict(status='cancelled',error=str(exc)))
                            if tool=='feed':pid=feed_project(app.core,pid)
                            from tempfile import TemporaryDirectory
                            with TemporaryDirectory() as folder:
                                path=Path(folder)/('video'+suffix)
                                copy_video(self.rfile,path,size)
                                return self.reply(202,submit(app.core,tool,[str(path)],pid,display_names=[name]))
                        if not 0<size<=24*1024*1024:raise ValueError('单张图片最多24MiB。')
                        if tool=='feed':pid=feed_project(app.core,pid)
                        data=self.rfile.read(size)
                        if tool=='feed':
                            from tempfile import TemporaryDirectory
                            with TemporaryDirectory() as folder:
                                path=Path(folder)/('reference'+Path(name).suffix.lower());path.write_bytes(data)
                                return self.reply(200,submit(app.core,tool,[str(path)],pid,display_names=[name]))
                        folder=app.core.root/'host-inbox';folder.mkdir(exist_ok=True)
                        path=folder/(hashlib.sha256(data).hexdigest()+Path(name).suffix.lower());path.write_bytes(data)
                        return self.reply(200,submit(app.core,tool,[str(path)],pid,display_names=[name]))
                    if route=='api/aesthetic/feed':
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=24*1024*1024:raise ValueError('图片大小无效，最多24MiB。')
                        from aesthetic_library import DUPLICATE_MESSAGE,feed
                        from aesthetic_learning import request_analysis
                        from pet_workflow import feed_project
                        project_id=feed_project(app.core,self.headers.get('X-Project-Id'))
                        saved=feed(app.core.root,self.rfile.read(size),unquote(self.headers.get('X-Image-Name','reference.png')),
                                   unquote(self.headers.get('X-Collection','我的审美')),project_id=project_id)
                        result=(dict(status='duplicate',message=DUPLICATE_MESSAGE) if saved['duplicate']
                                else request_analysis(app.core,saved['case']['id'],project_id=project_id))
                        return self.reply(200,dict(case_id=saved['case']['id'],duplicate=saved['duplicate'],analysis=result))
                    if route=='api/insert-asset':
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=40*1024*1024:raise ValueError('素材大小无效。')
                        result=app.core.insert_asset(self.rfile.read(size),unquote(self.headers.get('X-Image-Name','asset.png')),
                            self.headers.get('X-Session-Id',''),int(self.headers.get('X-Session-Revision','-1')),self.headers.get('X-Source-Sha256',''))
                        return self.reply(200,result)
                    if route=='api/import':
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=40*1024*1024:raise ValueError('设计图大小无效。')
                        result=app.core.upload_image(self.rfile.read(size),unquote(self.headers.get('X-Image-Name','design.png')));return self.reply(200,result)
                    if route=='api/reference':
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=24*1024*1024:raise ValueError('参考图大小无效。')
                        result=app.core.upload_reference(self.headers.get('X-Project-Id',''),self.rfile.read(size),unquote(self.headers.get('X-Image-Name','reference.png')))
                        return self.reply(200,result)
                    value=self.body()
                    if route=='api/chat/clipboard':
                        if value:raise ValueError('剪贴板操作参数无效。')
                        from chat_attachments import clipboard_files
                        rows,batch=clipboard_files()
                        if batch:
                            with app.clipboard_lock:
                                now=time.monotonic()
                                app.clipboard_batches=[item for item in app.clipboard_batches[-7:] if item[0]>now]+[(now+1800,batch)]
                        return self.reply(200,dict(files=rows))
                    if route=='api/quick-web':
                        if set(value)-{'tool','payload','project_id'}:raise ValueError('网页拖入参数无效。')
                        from web_image_drop import extract_urls
                        from pet_workflow import submit,VIDEO_ACTIONS
                        tool=value.get('tool','feed')
                        row=submit(app.core,tool,[],value.get('project_id'),remote_urls=extract_urls(value.get('payload',{}),allow_video=tool in VIDEO_ACTIONS))
                        return self.reply(202,dict(id=row['id'],status=row['status'],message='已加入网页文件读取队列。'))
                    if route=='api/model-input':
                        from model_interaction import answer
                        return self.reply(200,answer(app.core,value))
                    if route=='api/task/delete':
                        if set(value)!={'id','source'} or not isinstance(value['source'],str):raise ValueError('删除任务参数无效。')
                        from progress_hub import delete_task
                        with app.core.mutation_lock:result=delete_task(app.core,value['source'],value['id'])
                        return self.reply(200,result)
                    if route.startswith('api/update/'):
                        from app_updates import start,queue_install,open_releases
                        action=route.removeprefix('api/update/')
                        if value or action not in ('check','download','install','releases'):raise ValueError('更新操作无效。')
                        if action=='releases':return self.reply(200,open_releases())
                        return self.reply(200,queue_install(app.core) if action=='install' else start(app.core,action))
                    if route=='api/video-runtime/install':
                        if value:raise ValueError('视频组件安装参数无效。')
                        from video_runtime import start
                        return self.reply(202,start(app.core))
                    if route=='api/aesthetic/list':
                        if set(value)-{'query','offset'}:raise ValueError('案例查询参数无效。')
                        from aesthetic_library import presentation
                        return self.reply(200,dict(cases=presentation(app.core,value.get('query',''),offset=value.get('offset',0))))
                    if route=='api/aesthetic/analyze':
                        if set(value)-{'case_id','project_id'} or not isinstance(value.get('case_id'),str):
                            raise ValueError('分析参数无效。')
                        from aesthetic_learning import request_analysis
                        options={'project_id':value['project_id']} if value.get('project_id') else {}
                        return self.reply(200,request_analysis(app.core,value['case_id'],**options))
                    if route=='api/aesthetic/delete':
                        if set(value)!={'case_id'} or not isinstance(value['case_id'],str):
                            raise ValueError('删除参考图参数无效。')
                        from aesthetic_library import delete
                        return self.reply(200,delete(app.core.root,value['case_id'],app.core.active.get('project_id')))
                    if route=='api/aesthetic/feedback':
                        if set(value)!={'case_id','text','expected_revision'}:raise ValueError('反馈参数无效。')
                        from aesthetic_library import feedback
                        return self.reply(200,feedback(app.core.root,value['case_id'],value['text'],project_id=app.core.active.get('project_id'),expected_revision=value['expected_revision']))
                    if route=='api/aesthetic/preference':
                        if set(value)!={'case_id','option_id','choice','expected_choice'} or not all(isinstance(value[k],str) for k in ('case_id','option_id')):
                            raise ValueError('审美选项参数无效。')
                        from aesthetic_library import select_preference
                        return self.reply(200,select_preference(app.core.root,value['case_id'],value['option_id'],
                            value['choice'],value['expected_choice'],app.core.active.get('project_id')))
                    if route=='api/aesthetic/preference-all':
                        if set(value)!={'case_id','choice','expected_revision'} or not isinstance(value['case_id'],str):
                            raise ValueError('批量审美选项参数无效。')
                        from aesthetic_library import select_all_preferences
                        return self.reply(200,select_all_preferences(app.core.root,value['case_id'],value['choice'],
                            value['expected_revision'],app.core.active.get('project_id')))
                    if route=='api/aesthetic/preference-library':
                        if set(value)!={'choice'}:raise ValueError('全库审美选项参数无效。')
                        from aesthetic_library import select_library_preferences
                        return self.reply(200,select_library_preferences(app.core.root,value['choice']))
                    if route=='api/memory/list':
                        if set(value)-{'query','offset'}:raise ValueError('记忆参数无效。')
                        from companion_memory import list_memories,recall,stats
                        pid=app.core.active.get('project_id');query=value.get('query','')
                        items=recall(app.core.root,query,pid,limit=100,max_chars=24000) if query else list_memories(app.core.root,pid,limit=100,offset=value.get('offset',0),include_expired=True)
                        return self.reply(200,dict(memories=items,status=stats(app.core.root,pid)))
                    if route=='api/memory/export':
                        if value:raise ValueError('导出不接受额外参数。')
                        from companion_memory import export_memories
                        return self.reply(200,export_memories(app.core.root,app.core.active.get('project_id')))
                    if route=='api/memory/update':
                        if set(value)-{'id','text','expected_revision','pinned'} or not {'id','text','expected_revision'}<=set(value):raise ValueError('记忆参数无效。')
                        from companion_memory import update
                        return self.reply(200,update(app.core.root,value['id'],value['text'],project_id=app.core.active.get('project_id'),
                            expected_revision=value['expected_revision'],source_message_id='memory-editor',**({'pinned':value['pinned']} if 'pinned' in value else {})))
                    if route=='api/memory/delete':
                        if set(value)-{'id','expected_revision'} or 'id' not in value:raise ValueError('记忆参数无效。')
                        from companion_memory import forget
                        return self.reply(200,forget(app.core.root,value['id'],project_id=app.core.active.get('project_id'),expected_revision=value.get('expected_revision')))
                    if route=='api/chat':
                        if set(value)-{'message','project_id','backend','id'}:raise ValueError('会话字段无效。')
                        from task_conversation import send
                        with app.core.mutation_lock:result=send(app.core,value,value['id'])
                        return self.reply(200,result)
                    if route=='api/chat-model':
                        if set(value)-{'model','enabled'}:raise ValueError('模型连接参数无效。')
                        if 'enabled' in value and not isinstance(value['enabled'],bool):raise ValueError('连接状态无效。')
                        if 'model' in value and (not isinstance(value['model'],str) or len(value['model'])>100):raise ValueError('模型名称无效。')
                        from connected_text_model import configure
                        with app.core.mutation_lock:result=configure(app.core.root,**value)
                        return self.reply(200,result)
                    if route=='api/reasoning-effort':
                        if set(value)!={'effort'}:raise ValueError('思考强度参数无效。')
                        from connected_text_model import save_reasoning_effort
                        with app.core.mutation_lock:result=save_reasoning_effort(app.core.root,value['effort'])
                        return self.reply(200,result)
                    if route=='api/model-service-settings':
                        from model_service_settings import save_settings
                        return self.reply(200,save_settings(app.core,value))
                    if route=='api/model-service-settings/check':
                        if value:raise ValueError('3D服务检查仅使用已保存配置，不接受密钥或生成参数。')
                        if not app.model_check_lock.acquire(blocking=False):return self.reply(409,dict(error='服务检查正在进行。'))
                        try:
                            from model_service_settings import check_settings
                            result=check_settings(app.core)
                        finally:app.model_check_lock.release()
                        return self.reply(200,result)
                    if route=='api/model-settings':
                        from configured_production import save_settings
                        return self.reply(200,save_settings(app.core,value))
                    if route=='api/model-settings/catalog':
                        if set(value)!={'target'} or value['target'] not in ('image','assistant'):raise ValueError('读取目录仅接受已保存的服务类别。')
                        if not app.model_check_lock.acquire(blocking=False):return self.reply(409,dict(error='已有服务检查正在进行，请等待原结果。'))
                        try:
                            from configured_production import model_catalog
                            result=model_catalog(app.core,value['target'])
                        finally:app.model_check_lock.release()
                        return self.reply(200,result)
                    if route=='api/model-settings/check':
                        if app.plugin_mode:
                            if set(value)!={'confirm_paid','roles','request_id'} or value['confirm_paid'] is not True:raise ValueError('真实能力测试可能计费，须明确确认并选择测试项和稳定编号；只使用已保存设置。')
                            roles=value['roles']
                            if not isinstance(roles,list) or not roles or any(not isinstance(role,str) or role not in ('text','vision','image') for role in roles) or len(set(roles))!=len(roles):raise ValueError('测试项无效。')
                        elif value:raise ValueError('检查只使用已保存的设置。')
                        else:roles=('text','vision','image')
                        if not app.model_check_lock.acquire(blocking=False):
                            return self.reply(409,dict(error='模型检查正在进行，请等待原结果。'))
                        try:
                            from configured_production import check_settings,plugin_check_settings
                            result=plugin_check_settings(app.core,roles,value['request_id']) if app.plugin_mode else check_settings(app.core,roles=roles)
                        finally:app.model_check_lock.release()
                        return self.reply(200,result)
                    if route=='api/action':
                        if set(value)-{'action','inputs','id','background'}:raise ValueError('操作字段无效。')
                        if value.get('background'):return self.reply(202,app.core.async_operation(value['action'],value.get('inputs',{})))
                        result=app.core.operation(value['action'],value.get('inputs',{}),ident=value.get('id'));return self.reply(200,result)
                    if route=='api/execute':return self.reply(200,app.core.execute_command(value['command_id']))
                    if route=='api/ack':return self.reply(200,app.core.acknowledge(value['command_id'],value['client_id'],value.get('display')))
                    if route=='api/presence':app.core.presence(value['client_id']);return self.reply(200,dict(connected=True))
                    return self.reply(404,dict(error='此操作不存在。'))
                except PermissionError as exc:return self.reply(403,dict(error=str(exc)))
                # 已发回响应时刷新工作台可能关闭浏览器连接（Windows 10053），不可再向同一套接字补发错误。
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):return
                except (OSError,ValueError,KeyError,TypeError) as exc:return self.reply(400,dict(error=str(exc)))
                except Exception:return self.reply(500,dict(error='操作未完成，请检查任务状态；不会自动重发生图。'))
        self.server=LoopbackHTTPServer(('127.0.0.1',self.port),Handler);self.server.daemon_threads=True
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True,name='Xiaoying-Web');self.thread.start()
        def native_commands():
            while not self.closed.wait(.1):
                try:
                    for command in self.core.pending_commands():
                        if command['status']=='queued':self.core.execute_command(command['id'])
                except (OSError,ValueError,sqlite3.Error):pass
        import sqlite3
        self.command_thread=threading.Thread(target=native_commands,daemon=True,name='Xiaoying-Native-Commands');self.command_thread.start()
        def deliver_agent_requests():
            from agent_delivery import deliver_next
            while not self.closed.wait(.5):
                try:deliver_next(self.core)
                except (OSError,ValueError,sqlite3.Error):pass
        self.delivery_thread=threading.Thread(target=deliver_agent_requests,daemon=True,name='Yingzao-Agent-Delivery')
        if not self.plugin_mode:self.delivery_thread.start()
        if self.plugin_mode and self.automatic_analysis:
            from automatic_reference_analysis import start
            self.reference_analysis_thread=start(self.core,self.closed)
        return self
    def close(self):
        self.closed.set()
        self.core.closed.set()
        if self.server:self.server.shutdown();self.server.server_close();self.thread.join(3)
        if hasattr(self,'command_thread'):self.command_thread.join(3)
        if hasattr(self,'reference_analysis_thread'):self.reference_analysis_thread.join(3)
        if hasattr(self,'delivery_thread') and self.delivery_thread.ident:self.delivery_thread.join(3)
        if hasattr(self,'shared_memory_thread') and self.shared_memory_thread.ident is not None:self.shared_memory_thread.join(3)
        if hasattr(self,'plugin_memory_thread') and self.plugin_memory_thread.ident is not None:self.plugin_memory_thread.join(3)

def main():
    import argparse
    from app_paths import data_root
    parser=argparse.ArgumentParser();parser.add_argument('--data');parser.add_argument('--ready-file');parser.add_argument('--reuse-endpoint');parser.add_argument('--control-file');args=parser.parse_args();options={}
    if args.reuse_endpoint:
        old=json.loads(Path(args.reuse_endpoint).read_text(encoding='utf-8-sig'));parsed=urlsplit(old['url'])
        if parsed.scheme!='http' or parsed.hostname!='127.0.0.1':raise ValueError('只可恢复本机工作台地址。')
        options=dict(port=parsed.port,token=parsed.path.strip('/'))
    server=WorkbenchServer(data_root(args.data),**options).start()
    if args.ready_file:
        from open_source_jobs import write
        write(Path(args.ready_file),dict(url=server.url,pid=__import__('os').getpid(),instance_id=server.id,data_root=str(server.core.root)))
    print(server.url,flush=True)
    try:
        while not server.closed.wait(.4):
            if args.control_file and Path(args.control_file).exists():break
    except KeyboardInterrupt:pass
    finally:server.close()
if __name__=='__main__':main()
