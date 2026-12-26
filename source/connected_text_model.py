"""Local model transport. Conversations and application tools stay in Yingzao.

Uses the documented app-server protocol, never reads or copies account tokens.
https://learn.chatgpt.com/docs/app-server
"""
import json, os, queue, random, shutil, subprocess, threading, time
from pathlib import Path
from errors import ProviderError
from app_version import VERSION
from provider_features import EFFORTS

HTTP_PROVIDER = 'yingzao_https'
RPC_STAGES = {
    'initialize': '初始化连接',
    'config/read': '读取连接配置',
    'account/read': '检查账号',
    'model/list': '获取可用模型',
    'thread/start': '创建分析或对话会话',
    'turn/start': '提交模型请求',
}


class WorkspaceRoutingTimeout(ProviderError):
    """只标记登录前的路由发现超时。权限、登录拒绝与模型错误均不可自动恢复。"""


def rpc_failure(method,error,sent):
    # Upstream messages can contain prompts, credentials, or local paths.
    # Classify them locally and save only a known stage and a generic reason.
    message=str(error.get('message','')).lower()
    failure=ProviderError
    if any(token in message for token in ('not logged in','unauthorized','authentication required','login required')):
        reason='请在 Codex 中重新登录。'
    elif 'provider' in message and ('switch' in message or 'mismatch' in message):
        reason='当前服务配置与连接不一致，请在映造中重新连接模型。'
    elif 'workspace routing discovery timed out' in message:
        if method=='account/read' and not sent:failure=WorkspaceRoutingTimeout
        reason='Codex 工作区网络路由发现超时，请检查本机网络或代理。'
    elif any(token in message for token in ('permission denied','access is denied','sandbox')):
        reason='连接权限受限，请检查 Codex 的运行权限。'
    elif error.get('code')==-32601:
        reason='本机连接程序不支持这一步，请更新 Codex 后重新连接。'
    else:
        reason='请检查 Codex 连接后再试。' if not sent else '结果尚未确认，请先核对。'
    stage=RPC_STAGES.get(method,'连接模型')
    return failure(f'{stage}时请求被拒绝。{reason}',code='codex_capability_unsupported' if error.get('code')==-32601 and not sent else 'codex_rpc_rejected',
                         stage=method,outcome='unknown' if sent else 'not_sent')


def _saved_settings(root):
    try:
        value=json.loads((Path(root)/'chat-model.json').read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


def settings(root):
    from execution_policy import CONNECTED_MODEL_ENABLED
    value=_saved_settings(root)
    if os.environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':
        model=os.environ.get('YINGZAO_MOZHOU_MODEL','')
        return dict(value,enabled=bool(model),model=model,mozhou_source=os.environ.get('YINGZAO_MOZHOU_SOURCE',''))
    if not CONNECTED_MODEL_ENABLED:value=dict(value,enabled=False,disabled_reason='应用内直连模型入口已停用')
    return value


def reasoning_effort(root):
    effort=settings(root).get('reasoning_effort','high')
    return effort if effort in EFFORTS else 'high'


def save_reasoning_effort(root,effort):
    if not isinstance(effort,str) or effort not in EFFORTS:raise ValueError('请选择低、中、高或模型默认。')
    from open_source_jobs import write
    value=_saved_settings(root);value['reasoning_effort']=effort
    write(Path(root)/'chat-model.json',value)
    return dict(reasoning_effort=effort)


def executable():
    found=shutil.which('codex.exe' if os.name=='nt' else 'codex')
    if found:return found
    base=Path(os.environ.get('LOCALAPPDATA',''))/'OpenAI'/'Codex'/'bin'
    candidates=list(base.glob('*/codex.exe')) if os.name=='nt' else []
    return str(max(candidates,key=lambda p:p.stat().st_mtime)) if candidates else None


class Client:
    def __init__(self,root,*,use_https=False,agent=None,reference_analysis=False,studio_image=False):
        from execution_policy import require_connected_model
        # 编辑器只能使用隔离的宿主图像通道，保持通用聊天与外部 API 关闭。
        if studio_image and (agent is not None or use_https or reference_analysis or os.getenv('YINGZAO_EMBEDDED_HOST')):
            raise ValueError('当前环境无法启动局部重绘。')
        self.studio_image=studio_image
        if not reference_analysis and not studio_image:require_connected_model()
        if reference_analysis and (agent is not None or use_https):raise ValueError('参考提炼只使用当前 Codex 的只读图像输入通道。')
        self.reference_analysis=reference_analysis
        self.agent=agent
        exe=executable()
        if not exe:raise ProviderError('未找到本机 Codex 程序。',code='codex_unavailable',outcome='not_sent')
        cwd=Path(root)/'runtime'/'model-transport';cwd.mkdir(parents=True,exist_ok=True)
        args=[exe,'app-server']
        # These overrides apply only to this process, never the user's settings.
        disabled=('computer_use',) if agent else ('apps','shell_tool','unified_exec','browser_use','computer_use','view_image','code_mode','code_mode_host','multi_agent','skill_search')
        if studio_image:
            # 新宿主通过 Code Mode 暴露内置生图。沿用用户原有的宿主配置，保持 shell、MCP 和其他插件关闭。
            disabled=tuple(k for k in disabled if k not in ('code_mode','code_mode_host'))
        if os.environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':disabled=()
        for key in disabled:
            args+=['-c','features.'+key+'=false']
        if not agent:args+=['-c','web_search="disabled"']
        if use_https:
            # Match the built-in OpenAI provider's account and default endpoint.
            # A fresh, one-turn thread does not need WebSocket continuation.
            args += [
                '-c', f'model_provider="{HTTP_PROVIDER}"',
                '-c', f'model_providers.{HTTP_PROVIDER}.name="OpenAI"',
                '-c', f'model_providers.{HTTP_PROVIDER}.requires_openai_auth=true',
                '-c', f'model_providers.{HTTP_PROVIDER}.supports_websockets=false',
            ]
        env=None
        if (reference_analysis or studio_image) and os.environ.get('YINGZAO_EMBEDDED_HOST')!='mozhou':
            from local_http_proxy import reference_model_environment
            env=reference_model_environment()
        self.process=subprocess.Popen(args,cwd=cwd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,
            text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if os.environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':
            from mozhou_gateway import register
            register(self)
        self.cwd=str(cwd.resolve());self.events=queue.Queue();self.ident=0;self.sent=False;self.deferred=[]
        threading.Thread(target=self._read,daemon=True).start()
        try:
            self.rpc('initialize',{'clientInfo':{'name':'yingzao','version':VERSION},'capabilities':{'experimentalApi':True}})
            self.write({'method':'initialized'})
            self.config=self.rpc('config/read',{'includeLayers':False})['config']
        except Exception:self.close();raise

    def _read(self):
        try:
            for line in self.process.stdout:
                try:self.events.put(json.loads(line))
                except ValueError:pass
        finally:self.events.put(None)

    def write(self,value):
        try:
            self.process.stdin.write(json.dumps(value,ensure_ascii=False)+'\n');self.process.stdin.flush()
        except BrokenPipeError:
            raise ProviderError('模型连接中断；请检查连接后再继续。',code='codex_connection_closed',
                                outcome='unknown' if self.sent else 'not_sent') from None

    def receive(self,deadline):
        if time.monotonic()>=deadline:raise ProviderError('模型回复超时；结果未确认，没有自动重发。',outcome='unknown' if self.sent else 'not_sent')
        try:row=self.events.get(timeout=max(.01,deadline-time.monotonic()))
        except queue.Empty:raise ProviderError('模型回复超时；结果未确认，没有自动重发。',outcome='unknown' if self.sent else 'not_sent') from None
        if row is None:
            raise ProviderError('模型连接中断；请检查连接后再继续。',code='codex_connection_closed',
                                outcome='unknown' if self.sent else 'not_sent')
        if 'method' in row and 'id' in row:
            try:
                if self.agent and row['method']=='item/tool/call':result=self.agent.call(row['params'])
                elif self.agent and row['method'] in ('item/commandExecution/requestApproval','item/fileChange/requestApproval','item/permissions/requestApproval'):
                    result=self.agent.permission(row['method'],row['params'])
                elif self.agent and row['method'] in ('mcpServer/elicitation/request','item/tool/requestUserInput','tool/requestUserInput'):
                    from model_interaction import ask
                    result=ask(self.agent,row['method'],row['params'])
                elif row['method']=='mcpServer/elicitation/request':result=dict(action='decline',content=None)
                elif row['method'] in ('item/tool/requestUserInput','tool/requestUserInput'):result=dict(answers={})
                else:raise ValueError('当前连接不支持此交互请求：'+row['method'])
                self.write({'id':row['id'],'result':result})
            except Exception as exc:
                from companion_agent import ConversationNeedsAttention
                if isinstance(exc,ConversationNeedsAttention):raise
                if row['method']=='item/tool/call':self.write({'id':row['id'],'result':dict(success=False,contentItems=[dict(type='inputText',text=str(exc)[:1000])])})
                else:self.write({'id':row['id'],'error':{'code':-32601,'message':str(exc)[:1000]}})
        return row

    def rpc(self,method,params):
        self.ident+=1;ident=self.ident
        self.write({'id':ident,'method':method,'params':params});deadline=time.monotonic()+30
        while True:
            row=self.receive(deadline)
            if row.get('id')!=ident:
                if 'method' in row and 'id' not in row:self.deferred.append(row)
                continue
            if 'error' in row:raise rpc_failure(method,row['error'],self.sent)
            return row['result']

    def models(self):
        if (self.reference_analysis or self.studio_image) and hasattr(self,'_reference_models'):return self._reference_models
        account=self.rpc('account/read',{'refreshToken':False})
        if not account.get('account'):raise ProviderError('请先在 Codex 中登录，原图保留等待。',code='codex_login_required',outcome='not_sent')
        if self.studio_image:
            # 看图是模型输入能力，生图是服务端工具能力。缺少后者时不领取任何选区票据。
            capabilities=self.rpc('modelProvider/capabilities/read',{})
            if capabilities.get('imageGeneration') is not True:
                raise ProviderError('本机 Codex 当前未提供生图，请检查宿主配置。',code='image_unsupported',outcome='not_sent')
        rows=self.rpc('model/list',{'limit':100}).get('data',[])
        result={'models':[r['model'] for r in rows if r.get('model')],
                'vision_models':[r['model'] for r in rows if r.get('model') and 'image' in (r.get('inputModalities') or [])],
                'reasoning_efforts':{r['model']:[item['reasoningEffort'] for item in r['supportedReasoningEfforts']
                    if isinstance(item,dict) and isinstance(item.get('reasoningEffort'),str)] for r in rows
                    if r.get('model') and isinstance(r.get('supportedReasoningEfforts'),list)},
                'vision_capabilities_known':{r['model']:isinstance(r.get('inputModalities'),list) for r in rows if r.get('model')},
                'default_model':self.config.get('model') or next((r['model'] for r in rows if r.get('isDefault') and r.get('model')),None)}
        if self.reference_analysis or self.studio_image:self._reference_models=result
        return result

    def generate(self,model,payload,*,image=None,on_retry=None):
        if getattr(self,'studio_image',False):raise ValueError('局部重绘不接受通用对话。')
        available=self.models()
        if model not in available['models']:raise ProviderError('所选模型当前不可用，请在映造中重新选择；未替换成其他模型。',outcome='not_sent')
        if image is not None and model not in available['vision_models']:
            raise ProviderError('当前 Codex 模型未声明看图能力。',code='vision_unsupported',outcome='not_sent')
        effort=payload.get('reasoning',{}).get('effort')
        supported=available.get('reasoning_efforts',{}).get(model)
        if effort and supported is not None and effort not in supported:
            raise ProviderError('当前模型不支持所选思考强度，请切换档位或使用模型默认。',outcome='not_sent')
        overrides={'developer_instructions':'','project_doc_max_bytes':0}
        if not self.agent:
            overrides['web_search']='disabled'
            for name in self.config.get('mcp_servers',{}):overrides['mcp_servers.'+name+'.enabled']=False
            for name in self.config.get('plugins',{}):overrides['plugins.'+name+'.enabled']=False
        start={'model':model,'cwd':self.cwd,'ephemeral':True,'approvalPolicy':'on-request' if self.agent else 'never','sandbox':'workspace-write' if self.agent else 'read-only',
            'baseInstructions':payload.get('instructions',''),'developerInstructions':'按用户目标自主规划，使用实际可用工具和技能。小映数据变更优先使用yingzao工具以保存回执；不得伪造结果、读取凭据、代替用户最终确认或控制桌面键鼠。只在明确需要额外权限时请求；保持所选模型与服务，不自行切换。' if self.agent else '这是结构化文本子任务，返回所需文字结果。','config':overrides}
        if self.agent:start['dynamicTools']=self.agent.tools()
        result=self.rpc('thread/start',start)
        if result.get('model') and result['model']!=model:raise ProviderError('连接返回的模型与所选模型不一致，已停止发送。',outcome='not_sent')
        if self.config.get('model_provider') == HTTP_PROVIDER and result.get('modelProvider') != HTTP_PROVIDER:
            raise ProviderError('映造的 HTTPS 对话连接未生效，请检查模型连接。',outcome='not_sent')
        tid=result['thread']['id'];self.sent=True
        self.mozhou_thread_id=tid
        inputs=[{'type':'text','text':json.dumps(payload['input'],ensure_ascii=False)}]
        if image is not None:
            for path in image if isinstance(image,(list,tuple)) else [image]:
                inputs.append({'type':'localImage','path':str(path)})
        params={'threadId':tid,'model':model,'input':inputs}
        if effort:params['effort']=effort
        turn=self.rpc('turn/start',params)
        # 多图审片要逐稿取证。只延长本次等待，仍短于导演的 900 秒失联窗口，超时不重发。
        multi=self.reference_analysis and isinstance(image,(list,tuple)) and len(image)>1
        wait=1800 if self.agent else min(780,300+100*(len(image)-1)) if multi else 300
        turn_id=turn['turn']['id'];self.mozhou_turn_id=turn_id;deadline=time.monotonic()+wait;parts={}
        while True:
            event=self.deferred.pop(0) if self.deferred else self.receive(deadline);params=event.get('params',{})
            if params.get('threadId')!=tid:continue
            if self.agent:self.agent.event(event)
            if event.get('method')=='error' and params.get('turnId')==turn_id and params.get('willRetry') and on_retry:
                on_retry()
            if event.get('method')=='item/completed':
                item=params.get('item',{})
                if item.get('type')=='agentMessage':parts[item['id']]=item.get('text','')
            if event.get('method')=='turn/completed' and params.get('turn',{}).get('id')==turn_id:
                if params['turn'].get('status')!='completed':raise ProviderError('模型未完成回复；原消息已保留，请检查连接或额度。',outcome='unknown')
                text='\n'.join(parts.values()).strip()
                if not text:raise ProviderError('模型没有返回可用文字。',outcome='unknown')
                result={'output':[{'content':[{'type':'output_text','text':text}]}]}
                if self.reference_analysis:result['codex_receipt']=dict(thread_id=tid,turn_id=turn_id,model=model,ephemeral=True,transport='codex_app_server',requested_effort=effort)
                return result

    def close(self):
        if os.environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':
            from mozhou_gateway import unregister
            unregister(self)
        if self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(5)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(5)
        for stream in (self.process.stdin,self.process.stdout):
            if stream:
                try:stream.close()
                except OSError:pass


def configure(root,model=None,enabled=True):
    from execution_policy import require_connected_model
    require_connected_model()
    effort=reasoning_effort(root)
    if not enabled:
        value={'enabled':False}
    else:
        client=Client(root)
        try:
            info=client.models();model=model or info['default_model']
            if model not in info['models']:raise ValueError('请选择当前可用的模型。')
            value={'enabled':True,'model':model,'models':info['models'],'vision_models':info['vision_models'],'transport':'codex_app_server'}
        finally:client.close()
    value['reasoning_effort']=effort
    path=Path(root)/'chat-model.json';temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');os.replace(temp,path)
    return value


class ConnectedTextExecutor:
    backend='host_session'
    def __init__(self,root,*,image=None,on_retry=None):
        from execution_policy import require_connected_model
        require_connected_model()
        self.root=root
        self.config={}
        self.image=image
        self.on_retry=on_retry

    def call(self,path,payload):
        if path!='responses':raise ValueError('这个连接不提供生图能力。')
        try:return self._call_once(payload)
        except ProviderError as exc:
            if exc.code!='codex_connection_closed' or exc.outcome!='not_sent':raise
        if self.on_retry:self.on_retry()
        time.sleep(random.uniform(.15,.55))
        return self._call_once(payload)

    def _call_once(self,payload):
        import base64,copy,tempfile
        # Application tool image receipts must be actual vision inputs, never base64 text.
        with tempfile.TemporaryDirectory(prefix='yingzao-vision-') as folder:
            payload=copy.deepcopy(payload)
            images=list(self.image) if isinstance(self.image,(list,tuple)) else [self.image] if self.image else []
            for row in payload.get('input',[]):
                content=row.get('content')
                if not isinstance(content,list):continue
                for part in content:
                    if part.get('type')!='input_image':continue
                    value=part.get('image_url','')
                    if not value.startswith('data:image/png;base64,'):
                        raise ValueError('看图输入必须来自本机已读取的PNG附件。')
                    path=Path(folder)/f'{len(images)}.png'
                    path.write_bytes(base64.b64decode(value.split(',',1)[1],validate=True));images.append(path)
                    part.clear();part.update(type='input_text',text=f'图片已作为视觉输入 {len(images)} 提供。')
            return self._generate(payload,images or None)

    def _generate(self,payload,images):
        agent=getattr(self,'agent',None)
        client=Client(self.root,agent=agent)
        try:
            if client.config.get('model_provider') in (None,'openai'):
                client.close()
                client=Client(self.root,use_https=True,agent=agent)
            return client.generate(payload['model'],payload,image=images,on_retry=self.on_retry)
        finally:client.close()
