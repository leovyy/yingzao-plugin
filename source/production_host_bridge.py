"""Local, non-blocking production MCP. The app owns workflow; host executes jobs.

Host execution never reads API preferences. Explicit configured_api execution
uses the existing software service with durable startup receipts and status lookup.
"""
import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import queue
import sqlite3
import sys
import threading
import time
import uuid
import weakref

from execution_backend import HostJobBroker, context, host_robot
from production_store import ProductionStore, ROLES

# Serve the complete, host-compatible handshake. Do not advertise the modern
# lifecycle until its per-request envelope and result dispatch are implemented.
PROTOCOLS = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25')
_LIVE_BRIDGES = weakref.WeakValueDictionary()


def _pid_alive(pid):
    if not isinstance(pid,int) or pid < 1:return False
    if pid == os.getpid():return True
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.GetExitCodeProcess.restype=wintypes.BOOL
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:return ctypes.get_last_error()!=87  # Access denied is not proof of death.
        try:
            code=wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)):return True
            return code.value==259
        finally:kernel.CloseHandle(handle)
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True


def default_data_root():
    from app_paths import data_root
    return data_root()


from workbench_core import Workbench as _Workbench


class _ConfiguredApp(_Workbench):
    """【本次新增·改动原因】
    MCP 通道原本只允许宿主出图：connect 恒返回 api_settings_loaded=False，
    instructions 明确禁止用映造 API 替代宿主工具。用户明确要求在本机 MCP
    连接下改用映造内部 API 生图，故新增此薄适配层——把 ProductionBridge
    补齐为 configured_production.request_design 所需的最小 WorkbenchServer
    接口（root / store / lock / workers / connection / select）。
    只做接口适配，不改既有业务流程、额度与审核逻辑；不传 backend 时行为不变。
    """

    def __init__(self, bridge):
        super().__init__(bridge.data_root)
        self.store = bridge.store
        self.broker = bridge.broker
        self.configured_jobs = {}

    def select(self, **_kwargs):
        if getattr(self,'interactive_workbench',False):return super().select(**_kwargs)
        return None


class ProductionBridge:
    def __init__(self, data_root):
        self.data_root = Path(data_root).resolve()
        self.store = ProductionStore(self.data_root)
        self.broker = HostJobBroker(self.data_root)
        self.inbox = self.data_root / 'host-inbox'; self.inbox.mkdir(exist_ok=True)
        self.session_id = None; self.capabilities = []
        self.client_info={};self.host_profile=None;self.active_run_id=None;self.visualization='auto'
        self.workers = {}; self.guard = threading.RLock()
        self.connection_id=uuid.uuid4().hex;self.recovery_tokens={};self.is_closed=False
        self.panels={};self.supports_ui=False
        self.desktop_pet=None
        _LIVE_BRIDGES[self.connection_id]=self
        with self.broker.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS host_runs (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, '
                       'session_id TEXT NOT NULL, status TEXT NOT NULL, document TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS host_project_leases (project_id TEXT PRIMARY KEY, '
                       'run_id TEXT NOT NULL, status TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS host_connections (id TEXT PRIMARY KEY,pid INTEGER NOT NULL,status TEXT NOT NULL)')
            db.execute('INSERT INTO host_connections VALUES (?,?,?)',(self.connection_id,os.getpid(),'active'))
            db.execute('CREATE TABLE IF NOT EXISTS host_start_keys (idempotency_key TEXT PRIMARY KEY,session_id TEXT NOT NULL,request_digest TEXT NOT NULL,run_id TEXT NOT NULL)')

    def report_activity(self,activity_id,project_id,kind,status,message,evidence=None):
        if not self.session_id:raise ValueError('先连接宿主。')
        from progress_hub import report
        return report(self.data_root,self.connection_id,activity_id,project_id,kind,status,message,evidence)

    def plugin_settings_read(self):
        from plugin_surface import settings_read
        from configured_mcp import _app
        return settings_read(_app(self))

    def plugin_request(self,action='audit',ident=None,session_id=None,turn_id=None,agent_id=None,requirement=None,optimized_prompt=None,research=None,category=None,location=None,finding=None,query='',outcome='read'):
        from agent_request import begin,optimize,evidence,audit
        if action=='begin':return begin(self.data_root,session_id,turn_id,agent_id,requirement)
        if action=='optimize':return optimize(self.data_root,ident,optimized_prompt,research)
        if action=='evidence':return evidence(self.data_root,ident,category,location,finding,query,outcome)
        if action in ('get','audit'):return audit(self.data_root,ident,session_id)
        raise ValueError('消息审查操作无效。')

    def plugin_settings_update(self,set):
        from plugin_surface import settings_update
        from configured_mcp import _app
        return settings_update(_app(self),set)

    def plugin_settings_connection(self,service='api',action='read',values=None,revision=None,sealed_credentials=None,target=None,roles=None,request_id=None,confirm_paid=False):
        from plugin_settings_views import connection
        from configured_mcp import _app
        return connection(_app(self),service,action,values,revision,sealed_credentials,target,roles,request_id,confirm_paid)

    def plugin_model_texture(self,action,project_id,pack_id,parameters=None,operation_id=None):
        from model_texture import operate
        from configured_mcp import _app
        return operate(_app(self),action,project_id,pack_id,parameters,operation_id)

    def plugin_settings_api(self):
        from plugin_settings_views import open_view
        return open_view(self,'api')
    def plugin_settings_open(self):
        from plugin_settings_views import open_view
        from plugin_runtime import launch_browser
        result = open_view(self, 'settings')
        launch = launch_browser(result['local_plugin_url'])
        result.update(browser_launch_accepted=launch['accepted'], browser_launch_pending=launch['pending'])
        result['message'] = ('已请求打开映造设置标签页。' if launch['accepted'] or launch['pending']
                             else '浏览器未接受打开请求。请使用本机地址 '+result['local_plugin_url'])
        return result
    def plugin_settings_memory(self):
        from plugin_settings_views import open_view
        return open_view(self,'memory')
    def plugin_settings_aesthetics(self):
        from plugin_settings_views import open_view
        return open_view(self,'aesthetics')
    def plugin_settings_storage(self):
        from plugin_settings_views import open_view
        return open_view(self,'storage')
    def plugin_settings_workflows(self):
        from plugin_settings_views import open_view
        return open_view(self,'workflows')
    def plugin_settings_reset_desktop(self):
        return self.plugin_desktop(action='reset_position')
    def plugin_api_preferences(self,action='read',values=None,revision=None,target=None):
        from plugin_settings_views import preferences
        from configured_mcp import _app
        if action=='key_page':
            if values is not None:raise ValueError('密钥页入口不接收配置或密钥参数。')
            from plugin_settings_views import open_view
            from plugin_runtime import launch_browser
            result=open_view(self,'api');result.update(launch_browser(result['local_plugin_url']))
            return result
        return preferences(_app(self),action,values,revision,target)

    def plugin_workflow(self,action='prepare',requirement=None,kind='auto',project_id=None,context_id=None,query=None,sources=None,status='completed',plan=None,stage=None,collection=None,texture_resolution=None,reference=None,studio=None,research='auto',use_library=False):
        from configured_mcp import _app
        from workflow_context import prepare,read,search,design,guide
        app=_app(self)
        # 独立创作能力不进入旧组合计划，不借用其授权、预算或验收。
        if action=='studio':
            from genesis_studio import execute
            from api_plugin import status as plugin_status
            if not plugin_status(app)['enabled']:return dict(status='disabled',model_calls=0)
            result=execute(app,project_id,requirement,studio)
            # 仅在创建、恢复或开始制作时交接内置页。展示失败不能让已登记的生成请求重放。
            if studio['op'] in ('open','stage','burst') and 'codex' in str(self.client_info.get('name','')).casefold():
                from api_plugin import task_presentation
                try:
                    result['workbench']=task_presentation(self,result['project_id'],'host')
                except (OSError,ValueError,RuntimeError,TimeoutError) as error:
                    result['workbench']=dict(project_id=result['project_id'],display_status='unavailable',
                        blocks_production=False,error=type(error).__name__,message='可单独重试 plugin_workbench，不要重发制作请求。')
            return result
        if action=='catalog':
            from workflow_repository import catalog, skill_guidance
            return skill_guidance(app, query) if query else catalog(app)
        if action=='diagnose':
            from artifact_refinement import diagnose
            return diagnose(app,project_id,plan)
        if action=='native_repair':
            from workflow_composition import native_repair
            return native_repair(app,project_id,plan)
        if action=='optimize_delivery':
            from workflow_composition import optimize_delivery
            return optimize_delivery(app,project_id,plan)
        if action=='animate':
            from sequence_composition import animate
            return animate(app,project_id,plan)
        if action=='refine':
            from surface_refinement import refine
            return refine(app,project_id,plan)
        if action in ('compose','start','advance','status'):
            from workflow_composition import compose,advance,snapshot
            from workflow_engine import start
            if not project_id:raise ValueError('组合执行须指定原project_id。')
            if action=='compose':return compose(app,project_id,plan)
            if action=='start':return start(app,project_id)
            if action=='advance':return advance(app,project_id,native_resume=plan)
            return snapshot(app,project_id)
        if action=='cancel':
            if not project_id:raise ValueError('取消流程须指定原project_id。')
            from workflow_engine import control
            return control(app,project_id,'cancel')
        # 工作流可主动借鉴历史案例，默认保留本次需求的独立性。
        if action=='prepare':return prepare(app,requirement,kind,project_id,research=research,**({} if use_library is False else dict(use_library=use_library)))
        if action=='design':return design(app,context_id,plan)
        if action=='search':return search(app,context_id,query,sources,status)
        if action=='get':return read(app,context_id)
        if action=='bind':
            from reference_grounding import _mutable
            from workflow_context import consume
            current=read(app,context_id);_mutable(app,dict(current,consumed_by=project_id))
            return consume(app,project_id,context_id,app.store.get(project_id)['requirement'])
        if action in ('reference_read','reference_bind','reference_inspect','reference_remove'):
            from reference_grounding import read_reference,bind,inspect_reference,remove_pending
            operation = {'reference_read':read_reference, 'reference_bind':bind,
                         'reference_inspect':inspect_reference, 'reference_remove':remove_pending}[action]
            if sources is None:
                return operation(app,context_id,reference)
            if action not in ('reference_read','reference_bind') or reference is not None or not isinstance(sources,list) or not 1 <= len(sources) <= 12:
                raise ValueError('批量参考操作使用 sources，支持 1 至 12 项读取或绑定。')
            results = []
            for index, item in enumerate(sources):
                try:
                    results.append(dict(index=index, **operation(app,context_id,item)))
                except (ValueError, OSError) as exc:
                    results.append(dict(index=index, error=str(exc)))
            return dict(context_id=context_id, results=results, model_calls=0)
        if action in ('guide','audit_script'):return guide(app,context_id,stage,collection,texture_resolution,audit=action=='audit_script')
        raise ValueError('工作流操作无效。')

    def plugin_external_step(self,project_id,action,step_id,**args):
        from external_steps import operate
        from composed_image_route import TOOL, dispatch_preview
        from workflow_composition import configured_image_step, execution_lock
        dispatch_now = args.pop('dispatch_now', False)
        if type(dispatch_now) is not bool or dispatch_now and action != 'prompt':
            raise ValueError('dispatch_now 仅用于内部生图 prompt。')
        if action in ('prompt','progress','submit'):
            project = self.store.get(project_id)
            row = project.get('external_steps', {}).get(step_id, {})
        if action == 'prompt' and configured_image_step(project, row):
            from configured_mcp import _app
            from configured_production import configuration
            from errors import ProviderError
            from provider_features import image_options

            app = _app(self)

            def validate_quality(prepared):
                quality = prepared['tool_arguments'].get('quality', 'auto')
                if quality != 'auto':
                    _, config = configuration(app)
                    try:
                        image_options(dict(config, quality=quality))
                    except ProviderError as exc:
                        raise ValueError(str(exc)) from exc

            with execution_lock(app, project_id):
                result = operate(self.store, project_id, action, step_id,
                                 validate_configured_prompt=validate_quality, **args)
            if dispatch_now:
                from api_plugin import render
                from task_contracts import digest
                request_id = 'image-' + digest([project_id, step_id, result['attempt_id'],
                                               result['prompt_execution']['prompt_sha256']])
                result['dispatch_receipt'] = render(self, project_id, request_id, background=True,
                                                    step_id=step_id, present=False)
            return result
        if dispatch_now:
            raise ValueError('dispatch_now 仅派发当前已选内部图片服务的工序。')
        if action in ('progress','submit'):
            if row.get('prompt_execution',{}).get('target_tool')==TOOL:
                raise ValueError('内部图片节点由 plugin_render 派发并回写原返。')
        result=operate(self.store,project_id,action,step_id,**args)
        if action=='get' and result and result.get('prompt_execution',{}).get('target_tool')==TOOL:
            from configured_mcp import _app
            try:
                result['dispatch_preview'] = dispatch_preview(_app(self),result['prompt_execution'])
            except (ValueError,OSError) as exc:
                result['dispatch_preview'] = dict(status='unavailable',message=str(exc),model_calls=0)
        from host_image_capture import IMAGE_TOOLS
        if action=='prompt' and not args.get('asset_id') and result.get('prompt_execution',{}).get('target_tool') in IMAGE_TOOLS:
            adapter=Path(__file__).with_name('workflow_guides')/'image'/'host-image-batch.js'
            claim={k:result[k] for k in ('id','project_id','owner','scene_id','session_id','operation_id')}
            claim['claim_token']=args['claim_token']
            item=dict(claim=claim, prompt=dict(prompt_sha256=result['prompt_execution']['prompt_sha256']))
            program=adapter.read_text(encoding='utf-8')+'('+json.dumps([item])+')'
            result['host_image_dispatch']=dict(adapter=str(adapter),javascript=program,automatic_output=True,
                instruction='在当前宿主 JavaScript 工具运行器中执行本插件返回的 javascript 表达式并等待结果。单图和批量均自动派发、登记进度并归档。请勿在适配器外再次调用模型。')
        if action in ('submit','review','reassess') and self.store.get(project_id).get('active_workflow_run'):
            from configured_mcp import _app
            from workflow_composition import advance
            result['workflow']=advance(_app(self),project_id)
        return result

    def plugin_image_output(self, **args):
        from host_image_capture import archive_return
        return archive_return(self, **args)

    def plugin_select_delivery(self,project_id,candidate_id,file,sha256,format='source'):
        from task_contracts import select_delivery
        return select_delivery(self.store,project_id,candidate_id,file,sha256,format)

    def plugin_tasks(self):
        from api_plugin import tasks
        return tasks(self)

    def plugin_revise(self,project_id,requirement,expected_revision):
        from api_plugin import revise
        return revise(self,project_id,requirement,expected_revision)

    def plugin_render(self,project_id,request_id,background=False,step_id=None):
        from api_plugin import render
        return render(self,project_id,request_id,background=background,step_id=step_id)

    def plugin_mozhou(self, **kwargs):
        from mozhou_integration import operate
        return operate(self, **kwargs)

    def plugin_status(self):
        from api_plugin import status
        from configured_mcp import _app
        return status(_app(self))

    def plugin_configure(self,enabled):
        from api_plugin import configure
        from configured_mcp import _app
        return configure(_app(self),enabled)

    def plugin_workbench(self,project_id=None,settings=False,browser_target="host"):
        from api_plugin import workbench,task_presentation
        if settings:return workbench(self,project_id,settings=True)
        return task_presentation(self,project_id,browser_target)

    def plugin_use_internal_api(self):
        from api_plugin import use_internal_api
        return use_internal_api(self)

    def plugin_open(self,project_id=None):
        from api_plugin import open_plugin
        return open_plugin(self,project_id)

    def plugin_desktop(self,**kwargs):
        from desktop_settings import operate
        from configured_mcp import _app
        return operate(_app(self),**kwargs)

    def plugin_storage(self,section=None):
        from local_library import overview,open_local,memory_view
        if section=='memory':memory_view(self.data_root)
        return open_local(self.data_root,section) if section else overview(self.data_root)

    def plugin_update(self,action='check'):
        from app_updates import operate
        from configured_mcp import _app
        return operate(_app(self),action)

    def plugin_memory(self,**kwargs):
        from plugin_memory import operate
        from configured_mcp import _app
        return operate(_app(self),**kwargs)

    def plugin_aesthetics(self,**kwargs):
        from plugin_aesthetics import operate
        from configured_mcp import _app
        return operate(_app(self),**kwargs)

    def plugin_create(self,**kwargs):
        from api_plugin import create
        return create(self,**kwargs)

    def plugin_task(self,project_id):
        from api_plugin import task
        return task(self,project_id)

    def plugin_design_review_state(self,project_id):
        from agent_design_review import state
        return state(self,project_id)

    def plugin_design_review(self,**kwargs):
        from agent_design_review import submit
        return submit(self,**kwargs)

    def plugin_review_state(self,project_id):
        from api_plugin_review import state
        return state(self,project_id)

    def plugin_review(self,**kwargs):
        from api_plugin_review import submit
        return submit(self,**kwargs)

    def plugin_layout_export(self,project_id):
        from api_plugin import task
        from layout_first import export
        task(self,project_id)
        return export(self.store,project_id)

    def plugin_pause(self,project_id):
        from api_plugin import pause
        return pause(self,project_id)

    def plugin_continue(self,project_id,request_id):
        from api_plugin import continue_task
        return continue_task(self,project_id,request_id)

    def connect(self, capabilities, host=None, models=None, output_roots=None,visualization='auto'):
        if visualization not in ('auto','required','off'):raise ValueError('可视化方式无效。')
        self.visualization=visualization
        from host_identity import normalize
        previous=self.host_profile
        if previous:
            saved_host={k:previous[k] for k in ('id','name','version')}
            saved_models={k:{a:b for a,b in value.items() if a!='reported'} for k,value in previous['models'].items()}
            if models is not None:saved_models.update(models)
            profile=normalize(host or saved_host,saved_models,self.client_info,previous['output_roots'] if output_roots is None else output_roots)
        else:profile=normalize(host,models,self.client_info,output_roots)
        execution=context('host_session',session_id=self.session_id or uuid.uuid4().hex,capabilities=capabilities)
        with self.guard:
            if self.session_id and (previous!=profile or execution['capabilities']!=self.capabilities):
                from host_capabilities import permit_addition
                permit_addition(self,profile,execution['capabilities'])
            self.host_profile=profile;self.session_id=execution['session_id'];self.capabilities=execution['capabilities']
        with self.broker.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS host_profiles (id TEXT PRIMARY KEY,document TEXT NOT NULL)')
            db.execute('INSERT OR REPLACE INTO host_profiles VALUES (?,?)',(self.connection_id,json.dumps(dict(self.host_profile,capabilities=self.capabilities),ensure_ascii=False)))
        return {'session_id': self.session_id, 'backend': 'host_session',
                'capabilities': self.capabilities, 'workspace': str(self.data_root),
                'inbox': str(self.inbox), 'api_settings_loaded': False,'host':self.host_profile,
                'capability_status':__import__('host_capabilities').describe(self.host_profile,self.capabilities),
                'instructions':__import__('host_capabilities').GUIDANCE+' 默认仅使用当前连接宿主的文字/看图与生图工具，缺能力先报告。用户在本次会话明确要求用映造内部API出图时，才可调用start_project并显式传backend=configured_api；未显式指定不得静默切换执行方。next领取后mark_dispatched，再实际调用工具并提交原始结果及provenance。',
                'workflow_owner': 'Yingzao.ProjectRunner', 'fallback_policy': 'never',
                'message': '先领取作业，实际使用宿主工具，再提交结果。映造决定下一步。'}

    def next_workbench_request(self,project_id=None,wait_seconds=0,request_id=None):
        self._require_session()
        if project_id is None and request_id is None:
            selection=self.data_root/'workbench-selection.json'
            if selection.is_file():project_id=json.loads(selection.read_text(encoding='utf-8')).get('project_id')
        if project_id:self.store.get(project_id)
        from workbench_requests import claim
        if not isinstance(wait_seconds,(int,float)) or not 0<=wait_seconds<=30:raise ValueError('等待时间须在0到30秒之间。')
        deadline=time.monotonic()+wait_seconds
        while True:
            result=claim(self.data_root,self.connection_id,project_id,capabilities=self.capabilities,request_id=request_id,store=self.store)
            if result.get('kind')=='image_handoff':
                result['output_directory']=str(self.inbox)
                result['output_roots']=self.host_profile['output_roots']
            if result['status']!='idle' or time.monotonic()>=deadline:return result
            time.sleep(min(.25,max(0,deadline-time.monotonic())))

    def workbench(self,action='state',inputs=None,project_id=None,request_id=None,claim_token=None,operation_id=None):
        self._require_session()
        from workbench_core import Workbench
        from companion_agent import context,operate
        app=Workbench(self.data_root)
        if action=='state' and not request_id:
            pid=project_id or app.active.get('project_id')
            return dict(context(app,pid,(inputs or {}).get('query','')),**({} if pid else dict(projects=self.store.list())))
        # Mutations are tied to a claimed user request, never a guessed canvas.
        from workbench_requests import database
        with database(self.data_root) as db:
            row=db.execute('SELECT document FROM host_requests WHERE id=?',(request_id,)).fetchone()
        value=json.loads(row[0]) if row else {}
        if value.get('owner')!=self.connection_id or value.get('status')!='claimed' or not hmac.compare_digest(str(value.get('claim_token','')),str(claim_token or '')):raise ValueError('先领取用户请求，再操作工作台。')
        pid=value['project_id'] if project_id is None else project_id
        if value.get('project_id')!=pid:raise ValueError('操作项目与用户请求不匹配。')
        if action=='state':
            return context(app,pid,(inputs or {}).get('query',''))
        if not operation_id:raise ValueError('操作需要稳定operation_id，重试必须复用。')
        if action=='begin_image_handoff':
            if 'imagegen' not in self.capabilities:raise ValueError('当前 Agent 未声明实际生图工具。')
            from workbench_requests import begin_image
            return begin_image(self.data_root,self.connection_id,request_id,claim_token,self.store)
        result=operate(app,pid,value.get('inputs',{}).get('message_id',request_id),action,inputs or {},operation_id,'host_session')
        if not pid and action=='create_project' and result.get('status')=='completed':
            with database(self.data_root) as db, db:
                db.execute("UPDATE host_requests SET document=json_set(document,'$.project_id',?) WHERE id=? AND status='claimed' AND json_extract(document,'$.owner')=?",
                           (result['result']['project_id'],request_id,self.connection_id))
        return result

    def complete_workbench_request(self,request_id,claim_token,status,summary,run_id=None,analysis=None,image_path=None):
        self._require_session()
        if analysis is not None and 'vision' not in self.capabilities:raise ValueError('当前连接尚未声明真实看图能力。')
        if run_id:self._get_run(run_id)
        from workbench_requests import finish
        return finish(self.data_root,self.connection_id,request_id,claim_token,status=status,summary=summary,run_id=run_id,analysis=analysis,
                      provenance={'backend':'host_session','host':self.host_profile,'model':(self.host_profile or {}).get('models',{}).get('vision')},
                      bridge=self,image_path=image_path)

    def visual_status(self,command_id,wait_seconds=0,activate=False):
        from live_workspace import status
        return status(self.data_root,command_id,wait_seconds,activate)

    def visual_action(self,action,inputs=None,wait_seconds=0,activate=False):
        from live_workspace import request
        return request(self.data_root,action,inputs,wait_seconds,activate,actor={'kind':'ai','name':(self.host_profile or {}).get('name') or self.client_info.get('name','AI')})

    def settle_not_sent(self,run_id,job_id,dry_run=False):
        from host_not_sent_recovery import settle
        return settle(self,run_id,job_id,dry_run)

    def xiaoying(self,action,inputs=None):
        from collaboration_actions import operate
        return operate(self,action,inputs)

    def prepare_editor_assets(self,designs,atlases,assets):
        from editor_handoff import prepare_assets
        return prepare_assets(self.data_root,designs,atlases,assets)

    def prepare_editor_page(self,asset_directory,document,design_id=None,reference_region=None):
        from editor_handoff import create_page
        return create_page(self.data_root,asset_directory,document,design_id=design_id,reference_region=reference_region)

    def check_editor_page(self,handoff_directory,open_editor=False):
        from editor_runtime import convert_and_check
        folder=Path(handoff_directory).resolve(strict=True)
        if not folder.is_relative_to(self.data_root/'editor-pages'):raise ValueError('仅检查映造已保存的交接页面。')
        handoff=json.loads((folder/'handoff.json').read_text(encoding='utf-8'))
        return convert_and_check(self.data_root,handoff,open_editor=open_editor)

    def _require_session(self):
        if self.is_closed:raise ValueError('本机连接已关闭，请重新连接并显式接管原执行。')
        if not self.session_id:
            raise ValueError('请先connect并声明当前实际可用的宿主能力。')

    def _get_run(self, run_id, *, require_session=True):
        if require_session: self._require_session()
        with self.broker.connection() as db:
            row = db.execute('SELECT document FROM host_runs WHERE id=?', (run_id,)).fetchone()
        if not row: raise ValueError('未找到生产执行记录。')
        result = json.loads(row[0])
        if require_session and result['execution']['session_id'] != self.session_id:
            raise ValueError('该执行属于另一连接；请使用reconcile查看恢复说明，不能重复发模型请求。')
        return result

    def _save_run(self, run):
        run['updated_at'] = time.time()
        with self.broker.connection() as db:
            db.execute('UPDATE host_runs SET status=?,document=? WHERE id=?',
                       (run['status'], json.dumps(run, ensure_ascii=False), run['id']))

    def _source(self, path):
        path = Path(path).resolve(strict=True)
        if not path.is_relative_to(self.inbox) or not path.is_file():
            raise ValueError('请先将所选文件复制到此连接返回的host-inbox，再提交路径。')
        if path.stat().st_size > 24 * 1024 * 1024:
            raise ValueError('文件超过24 MiB。')
        return path

    def start_project(self, requirement=None, *, project_id=None, title=None, style='',
                      settings=None, assets=None, references=None, max_calls=24, max_images=8,
                      idempotency_key=None, aesthetic_direction=None,design_input=None,backend=None,workflow_kind=None):
        from execution_backend import digest
        self._require_session()
        # 【本次新增】backend=configured_api 时改用映造已配置的软件服务（内部 API）出图。
        # 必须由调用方显式指定；缺省仍是 host_session，不会静默切换执行方。
        if backend == 'configured_api':
            from configured_mcp import start
            return start(self, requirement, project_id=project_id, title=title, style=style, settings=settings,
                         assets=assets, references=references, max_calls=max_calls, max_images=max_images,
                         idempotency_key=idempotency_key, aesthetic_direction=aesthetic_direction,
                         design_input=design_input, workflow_kind=workflow_kind)
        if backend not in (None, 'host_session'):
            raise ValueError('执行方式仅支持 host_session（当前宿主）或 configured_api（软件服务）。')
        if workflow_kind is not None:
            raise ValueError('workflow_kind仅用于显式软件服务启动；宿主流程沿用现有项目。')
        if idempotency_key is not None and (not isinstance(idempotency_key,str) or not 1<=len(idempotency_key)<=160):
            raise ValueError('启动幂等键须为1～160字。')
        request_inputs=dict(requirement=requirement,project_id=project_id,title=title,style=style,
                            settings=settings,assets=assets,references=references,max_calls=max_calls,max_images=max_images)
        if aesthetic_direction is not None:
            if not isinstance(aesthetic_direction,dict) or 'profile' not in aesthetic_direction or set(aesthetic_direction)-{'profile','notes','brief'}:
                raise ValueError('审美方向须包含profile、可选notes和brief。')
            from aesthetic_direction import normalize
            normalize(**aesthetic_direction)
            request_inputs['aesthetic_direction']=aesthetic_direction
        if design_input is not None:
            if (not isinstance(design_input,dict) or design_input.get('stage') not in ('initial','final') or
                set(design_input) not in ({'stage','path'},{'stage','candidate_id'})):
                raise ValueError('设计输入须明确一张path或candidate_id及initial/final阶段；文件夹先导入候选再选择。')
            request_inputs['design_input']=design_input
        request_digest=digest(request_inputs)
        with self.guard:
            if idempotency_key:
                with self.broker.connection() as db:
                    old=db.execute('SELECT session_id,request_digest,run_id FROM host_start_keys WHERE idempotency_key=?',(idempotency_key,)).fetchone()
                if old:
                    if old[0]!=self.session_id or old[1]!=request_digest:
                        raise ValueError('启动幂等键已绑定另一输入或连接；请使用原恢复令牌接管。')
                    return self._started(self._get_run(old[2]),idempotent=True)
            result=self._start_project(requirement,project_id=project_id,title=title,style=style,settings=settings,
                                       assets=assets,references=references,max_calls=max_calls,max_images=max_images,
                                       aesthetic_direction=aesthetic_direction,design_input=design_input)
            if idempotency_key:
                with self.broker.connection() as db:
                    db.execute('INSERT INTO host_start_keys VALUES (?,?,?,?)',(idempotency_key,self.session_id,request_digest,result['run_id']))
            return result

    def _started(self, run, *, idempotent=False):
        result={'run_id':run['id'],'project_id':run['project_id'],'backend':'host_session','status':run['status'],
                'idempotent':idempotent,'message':'映造拥有流程。领取单步模型作业；保存恢复令牌，勿在模型文本中传播。'}
        self.active_run_id=run['id']
        if run['id'] in self.recovery_tokens:result['recovery_token']=self.recovery_tokens[run['id']]
        return result

    def get_configured_project(self, project_id):
        from configured_mcp import status
        return status(self, project_id)

    def _start_project(self, requirement=None, *, project_id=None, title=None, style='',
                       settings=None, assets=None, references=None, max_calls=24, max_images=8,aesthetic_direction=None,design_input=None):
        self._require_session()
        execution = context('host_session', session_id=self.session_id,
                            capabilities=self.capabilities, max_calls=max_calls, max_images=max_images,host_profile=self.host_profile)
        if project_id:
            project = self.store.get(project_id)
            if requirement is not None and requirement != project['requirement']:
                raise ValueError('已有项目需求不能在接管时静默替换；请先保存明确的需求修订。')
            previous=project.get('execution_context',{}).get('run_id')
            if previous:
                with self.broker.connection() as db:
                    old=db.execute('SELECT document FROM host_runs WHERE id=?',(previous,)).fetchone()
                if old and (json.loads(old[0])['status'] in ('running','paused','waiting_host','needs_reconciliation')
                            or any(j['status'] in ('pending','claimed','dispatched','uncertain') for j in self.broker.list(previous))):
                    raise ValueError('已有可恢复宿主执行，请使用resume_project或adopt_run；不另建付费执行。')
        else:
            project = self.store.create(requirement or '', title=title)
        pid = project['id']; run_id = uuid.uuid4().hex
        self.store.acquire_execution(pid,run_id,'host_session',sticky=True)
        with self.broker.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT run_id,status FROM host_project_leases WHERE project_id=?', (pid,)).fetchone()
            if old and old[1] in ('active', 'needs_reconciliation'):
                self.store.release_execution(pid,run_id,force=True)
                raise ValueError('项目已由宿主执行或等待核对；不能重复接管。')
            db.execute('INSERT OR REPLACE INTO host_project_leases VALUES (?,?,?)', (pid, run_id, 'active'))
        try:
            clean = dict(project['settings'])
            clean.update(mode='live')
            # Tool use remains in the same harness. Defaults can be made explicit
            # by the caller; local DCC planning does not become an HTTP fallback.
            if settings:
                if not isinstance(settings, dict): raise ValueError('settings需为对象。')
                clean.update(settings)
            self.store.update_input(pid, requirement=project['requirement'], title=project['title'],
                                    style=style if not project_id else project['style'], settings=clean)
            if aesthetic_direction is not None:
                from aesthetic_direction import save_direction
                save_direction(self.store,pid,**aesthetic_direction)
            if references:
                from production_store import MAX_PROJECT_REFERENCES
                if not isinstance(references, list) or len(references) > MAX_PROJECT_REFERENCES: raise ValueError(f'项目最多{MAX_PROJECT_REFERENCES}张参考图；单件只使用明确绑定的参考。')
                from PIL import Image
                for ref in references:
                    if not isinstance(ref, dict) or ref.get('role', 'reference') not in ('target','layout','style','identity','reference'):
                        raise ValueError('参考图用途无效。')
                    with Image.open(self._source(ref['path'])) as image:
                        self.store.add_images(pid, [image], role=ref.get('role', 'reference'))
            if assets:
                if self.store.get(pid)['assets']: raise ValueError('已有清单不能被接管清单覆盖。')
                from production_store import MAX_PROJECT_ASSETS
                if not isinstance(assets, list) or not 1 <= len(assets) <= MAX_PROJECT_ASSETS: raise ValueError(f'清单需1～{MAX_PROJECT_ASSETS}件。')
                attachments = self.store.get(pid)['attachments']
                for asset in assets:
                    if (len(assets) == 1 and isinstance(asset,dict) and 'reference_ids' not in asset
                            and 0 < len(attachments) <= 4):
                        asset = dict(asset, reference_ids=[row['id'] for row in attachments])
                    self.store.add_asset(pid, asset)
            if design_input:
                from design_inputs import import_design_images,set_design_input
                candidate_id=design_input.get('candidate_id')
                if 'path' in design_input:
                    report=import_design_images(self.store,pid,[self._source(design_input['path'])])
                    candidates=report['added'] or report['duplicates']
                    if not candidates:raise ValueError('设计图未能导入：'+json.dumps(report['errors'],ensure_ascii=False))
                    candidate_id=candidates[0].get('id') or candidates[0]['candidate_id']
                set_design_input(self.store,pid,candidate_id,design_input['stage'])
            from delivery_decision import decide_delivery
            def bind(doc):
                doc['delivery_decision'] = decide_delivery(doc, use_snapshot=False)
                doc['execution_context'] = dict(execution, run_id=run_id)
                doc['pause_requested'] = False
            project = self.store.change(pid, bind)
            if project['delivery_decision']['ambiguity']:
                self.store.pause(pid)
                raise ValueError('交付目标存在冲突，请先明确图片或3D模型；尚未调用任何模型。')
            run = {'schema': 1, 'id': run_id, 'project_id': pid, 'execution': execution,
                   'status': 'running', 'created_at': time.time(), 'messages': [],
                   'owner_connection':self.connection_id,'owner_pid':os.getpid(),
                   'input_revision':project['input_revision']}
            recovery_token=uuid.uuid4().hex+uuid.uuid4().hex
            run['recovery_token_hash']=hashlib.sha256(recovery_token.encode()).hexdigest()
            self.recovery_tokens[run_id]=recovery_token
            with self.broker.connection() as db:
                db.execute('INSERT INTO host_runs VALUES (?,?,?,?,?)', (run_id, pid, self.session_id,
                           'running', json.dumps(run, ensure_ascii=False)))
            self._spawn(run_id)
            return self._started(run)
        except Exception:
            with self.broker.connection() as db:
                db.execute('UPDATE host_project_leases SET status=? WHERE project_id=? AND run_id=?', ('released', pid, run_id))
            self.store.release_execution(pid,run_id,force=True)
            raise

    def _spawn(self,run_id):
        with self.guard:
            existing=self.workers.get(run_id)
            if existing and existing.is_alive():return False
            worker=threading.Thread(target=self._work,args=(run_id,),name='Yingzao-host-'+run_id[:8],daemon=True)
            self.workers[run_id]=worker;worker.start();return True

    def _owner_stopped(self,run):
        owner=run.get('owner_connection')
        with self.broker.connection() as db:
            row=db.execute('SELECT pid,status FROM host_connections WHERE id=?',(owner,)).fetchone()
        if row and row[1]=='closed':return True
        pid=row[0] if row else run.get('owner_pid')
        if not _pid_alive(pid):return True
        live=_LIVE_BRIDGES.get(owner)
        if pid==os.getpid() and live is not None:
            worker=live.workers.get(run['id'])
            return not worker or not worker.is_alive()
        return False

    def _verify_recovery(self,run,token):
        expected=run.get('recovery_token_hash')
        if not isinstance(token,str) or not expected or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(),expected):
            raise ValueError('恢复令牌不匹配；不会接管另一会话或重发请求。')

    def adopt_run(self,run_id,recovery_token):
        """Explicitly transfer an orphaned run; never start another model call."""
        self._require_session()
        with self.guard,self.broker.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT document FROM host_runs WHERE id=?',(run_id,)).fetchone()
            if not row:raise ValueError('未找到生产执行记录。')
            run=json.loads(row[0]);self._verify_recovery(run,recovery_token)
            if run.get('owner_connection')!=self.connection_id and not self._owner_stopped(run):
                raise ValueError('原连接仍有执行者，不能并行接管；请先关闭原连接或等待其步骤结束。')
            if not set(run['execution']['capabilities'])<=set(self.capabilities):
                raise ValueError('当前宿主缺少原执行所需能力；不会切换到API。')
            previous=run['execution']['session_id']
            for row in db.execute('SELECT document FROM jobs WHERE run_id=?',(run_id,)).fetchall():
                job=json.loads(row[0]);job['session_id']=self.session_id
                if job['status'] in ('pending','claimed'):job['host']=copy.deepcopy(self.host_profile)
                if job['status']=='claimed':job.update(status='pending',lease=None,lease_expires=None)
                elif job['status']=='dispatched':job.update(status='uncertain',waiting_reason='旧执行者已结束，先核对原工具产物；不得重发。')
                self.broker._save(db,job)
                db.execute('UPDATE jobs SET session_id=? WHERE id=?',(self.session_id,job['id']))
            run['execution']['session_id']=self.session_id
            run['execution']['host']=copy.deepcopy(self.host_profile)
            run['execution']['origin']=self.host_profile['id']+'_host'
            run.update(owner_connection=self.connection_id,owner_pid=os.getpid(),adopted_at=time.time())
            run.setdefault('adoptions',[]).append({'previous_session_id':previous,'at':time.time()})
            uncertain=db.execute("SELECT 1 FROM jobs WHERE run_id=? AND status='uncertain'",(run_id,)).fetchone()
            run['status']='needs_reconciliation' if uncertain else 'paused'
            db.execute('UPDATE host_runs SET session_id=?,status=?,document=? WHERE id=?',
                       (self.session_id,run['status'],json.dumps(run,ensure_ascii=False),run_id))
        self.recovery_tokens[run_id]=recovery_token
        self.store.change(run['project_id'],lambda doc:doc.update(execution_context=dict(run['execution'],run_id=run_id)))
        return dict(self._started(run),automatic_replay=False,message='已显式接管。先核对原作业，提交已产出文件，再resume_project；未知请求不会重发。')

    def resume_project(self,run_id):
        self._require_session()
        with self.guard:
            run=self._get_run(run_id)
            worker=self.workers.get(run_id)
            if worker and worker.is_alive():return dict(self._started(run),already_running=True)
            if run.get('owner_connection')!=self.connection_id:
                raise ValueError('请先使用恢复令牌adopt_run，不能抢占另一连接。')
            jobs=self.broker.list(run_id)
            if any(j['status'] in ('dispatched','uncertain') for j in jobs):
                return dict(self._started(run),can_resume=False,message='存在已派发而结果未知的原作业；先提交已找到的产物或核对明确失败，不重发。')
            pid=run['project_id']
            bound_steps={j.get('payload',{}).get('binding',{}).get('step_id') for j in jobs}
            local_unknown=[s['id'] for s in self.store.get(pid)['runs']
                           if s['status']=='uncertain' and not s.get('resolved') and s['id'] not in bound_steps]
            if local_unknown:
                return dict(self._started(run),can_resume=False,unresolved_local_steps=local_unknown,
                            message='仍有本机工具或其他步骤结果未知；先核对其回执与已保存文件，不自动重跑或释放执行权。')
            lease=self.store.execution_lease(pid)
            if lease and lease['owner']!=run_id:raise ValueError('项目已被另一执行者持有，不能恢复。')
            if lease and lease['status']=='needs_reconciliation':
                self.store.release_execution(pid,run_id,force=True)
            self.store.acquire_execution(pid,run_id,'host_session',sticky=True)
            if self.store.get(pid).get('design_version') and self.store.get(pid)['assets']:
                with self.store.execution_scope(run_id):self.store.change(pid,lambda doc:doc['settings'].update(design_only=False))
            self.store.pause(pid,False)
            run.update(status='running',owner_connection=self.connection_id,owner_pid=os.getpid(),resuming=True,
                       continuation_jobs=[j['id'] for j in jobs if j['status'] in ('pending','claimed')])
            run.pop('error',None);self._save_run(run)
            with self.broker.connection() as db:
                db.execute('INSERT OR REPLACE INTO host_project_leases VALUES (?,?,?)',(pid,run_id,'active'))
            self._spawn(run_id)
            return dict(self._started(run),can_resume=True,message='恢复原执行与额度；复用已保存结果，不重发生图。')

    def _job_image(self,image):
        path=Path(image['path']).resolve(strict=True)
        if not path.is_relative_to(self.broker.root/'images') or not path.is_file():
            raise ValueError('恢复图片不在宿主产物目录。')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=image.get('sha256'):raise ValueError('恢复图片已被修改。')
        self.broker.store_image(data)  # Validate PNG pixels before any project write.
        return data

    def review_set(self,run_id):
        """An explicit extra harness action, never a model-issued human approval."""
        self._require_session()
        with self.guard:
            run=self._get_run(run_id)
            worker=self.workers.get(run_id)
            if worker and worker.is_alive():raise ValueError('请先等待当前生产步骤结束，再检查整套。')
            if any(j['status'] in ('pending','claimed','dispatched','uncertain') for j in self.broker.list(run_id)):
                raise ValueError('原作业尚未核对完成，不能开始另一项审稿。')
            self.store.acquire_execution(run['project_id'],run_id,'host_session',sticky=True)
            self.store.pause(run['project_id'],False)
            run.update(action='review_set',status='running',owner_connection=self.connection_id,owner_pid=os.getpid())
            self._save_run(run);self._spawn(run_id)
            return self._started(run)

    def _saved_prompt_return(self,job):
        if job.get('kind')!='text' or job.get('status')!='completed' or job.get('payload',{}).get('purpose')!='prompt_optimization':return False
        binding=job['payload'].get('binding',{})
        try:
            from production_store import identifier
            path=self.data_root/identifier(binding['task_id'])/'task.json'
            if path.is_symlink() or path.parent.is_symlink():return False
            task=json.loads(path.read_text(encoding='utf-8'));index=binding['call_index']
            return (task.get('project',{}).get('id')==job['project_id'] and task['calls'][index]['status']=='returned'
                and task['calls'][index]['kind']=='text' and task.get('expanded_direction','').strip()==job['result']['text'].strip())
        except (ValueError,OSError,KeyError,TypeError,IndexError):return False

    def _saved_prompt_return(self,job):
        if job.get('kind')!='text' or job.get('status')!='completed' or job.get('payload',{}).get('purpose')!='prompt_optimization':return False
        binding=job['payload'].get('binding',{})
        try:
            from production_store import identifier
            path=self.data_root/identifier(binding['task_id'])/'task.json'
            if path.is_symlink() or path.parent.is_symlink():return False
            task=json.loads(path.read_text(encoding='utf-8'));index=binding['call_index']
            return (task.get('project',{}).get('id')==job['project_id'] and task['calls'][index]['status']=='returned'
                and task['calls'][index]['kind']=='text' and task.get('expanded_direction','').strip()==job['result']['text'].strip())
        except (ValueError,OSError,KeyError,TypeError,IndexError):return False

    def _idle_action(self,run_id,local_retry_of=None):
        self._require_session()
        run=self._get_run(run_id);worker=self.workers.get(run_id)
        if worker and worker.is_alive():raise ValueError('请先等待当前步骤结束，再调整或复核。')
        pid=run['project_id']
        project=self.store.get(pid)
        jobs=self.broker.list(run_id)
        if (run.get('owner_connection')==self.connection_id
                and run['status'] in ('awaiting_review','failed','paused','waiting_host')
                and any(step['status']=='running' for step in project['runs'])
                and not self.store.execution_lease(pid)):
            self.store.acquire_execution(pid,run_id,'host_session')
            try:
                if self._settle_unsubmitted_image(run,jobs):
                    project=self.store.get(pid)
                    run['status']='paused' if project['pause_requested'] else 'failed'
                    self._save_run(run)
            finally:
                self.store.release_execution(pid,run_id,force=True)
        lease=self.store.execution_lease(pid)
        if (lease and lease['owner']==run_id and lease['backend']=='host_session' and run.get('adoptions') and project.get('pause_requested') and run.get('owner_connection')==self.connection_id and any(s['status']=='running' for s in project['runs'])):
            candidates=[j for j in jobs if j['status']=='failed' and j.get('failure',{}).get('outcome')=='not_sent' and j.get('payload',{}).get('binding',{}).get('step_id') in {s['id'] for s in project['runs'] if s['status']=='running'}]
            if len(candidates)==1:
                self.settle_not_sent(run_id,candidates[0]['id']);project=self.store.get(pid);run=self._get_run(run_id)
        steps={row['id']:row for row in project['runs']}
        if any(row['status']=='running' or row['status']=='uncertain' and not row.get('resolved') for row in steps.values()):
            raise ValueError('项目仍有执行中或未知步骤，请先核对原结果。')
        if local_retry_of:
            retry=next((j for j in jobs if j['id']==local_retry_of),None)
            from prompt_image_jobs import retryable_unsubmitted
            known_local_failure=retry and retry['status']=='completed' and retry.get('local_apply',{}).get('status')=='failed'
            if not retry or not (known_local_failure or retryable_unsubmitted(retry)) or not (retry['payload'].get('cutgen_binding') or retry['payload'].get('cutgen_batch_binding')):raise ValueError('只能明确重试已确认未派发的优化步骤，或原返已保存但本地合成失败的修补作业。')
        for job in jobs:
            if job['status'] in ('pending','claimed','dispatched','uncertain'):
                raise ValueError('原作业尚未核对完成，不能调整输入或发起新审稿。')
            step=steps.get(job['payload'].get('binding',{}).get('step_id'))
            repair_applied=bool((job['payload'].get('cutgen_binding') or job['payload'].get('cutgen_batch_binding')) and job.get('local_apply',{}).get('status')=='completed')
            retry_id=job.get('local_apply',{}).get('retry_job_id');retry_recorded=bool(retry_id and any(j['id']==retry_id and j['payload'].get('retry_of')==job['id'] for j in jobs))
            if job['status']=='completed' and not job.get('materialized') and not self._saved_prompt_return(job) and not repair_applied and not retry_recorded and job['id']!=local_retry_of and (not step or step['status']!='completed') and not (step and step.get('resolved')=='design_canvas_validation_failed'):
                raise ValueError('已有返回尚未写回项目，请先恢复原执行。')
        return run

    def _edit_project(self,run_id,operation):
        with self.guard:
            run=self._idle_action(run_id);pid=run['project_id']
            self.store.acquire_execution(pid,run_id,'host_session')
            try:
                with self.store.execution_scope(run_id):result=operation(pid)
                run['input_revision']=self.store.get(pid)['input_revision']
                run.pop('action',None);run.pop('action_asset_id',None)
                self._save_run(run)
                return result
            finally:self.store.release_execution(pid,run_id,force=True)

    def set_aesthetic_direction(self,run_id,profile,notes='',brief=None):
        from aesthetic_direction import save_direction
        return self._edit_project(run_id,lambda pid:save_direction(self.store,pid,profile,notes,brief))

    def set_project_brief(self,run_id,requirement,title=None,style=None):
        def edit(pid):
            project=self.store.get(pid)
            updated=self.store.update_input(pid,requirement=requirement,title=title if title is not None else project['title'],style=style if style is not None else project['style'],settings=project['settings'])
            return dict(project_id=pid,input_revision=updated['input_revision'],model_calls=0,message='需求修订已保存，原素材与历史版本保留；未调用模型。')
        return self._edit_project(run_id,edit)

    def set_project_targets(self,run_id,targets):
        if not isinstance(targets,dict) or not targets or set(targets)-{'design_size','expected_asset_count'}:
            raise ValueError('请只提供明确的整体设计画布或完整素材数量。')
        def edit(pid):
            project=self.store.get(pid)
            settings=dict(project['settings'],**targets)
            updated=self.store.update_input(pid,requirement=project['requirement'],title=project['title'],style=project['style'],settings=settings)
            return {'project_id':pid,'targets':{key:updated['settings'][key] for key in ('design_size','expected_asset_count')},'model_calls':0,
                    'message':'目标已保存；原执行和额度保留，不重发已派发请求。画布变更后的旧设计保留在历史。'}
        return self._edit_project(run_id,edit)

    def append_asset_matrix(self,run_id,matrix):
        from asset_matrix import append
        return self._edit_project(run_id,lambda pid:append(self.store,pid,matrix))

    def set_quality_policy(self,run_id,candidate_count):
        from production_optimization import set_policy
        return self._edit_project(run_id,lambda pid:set_policy(self.store,pid,candidate_count))

    def append_assets(self,run_id,assets):
        from production_store import asset_spec,MAX_PROJECT_ASSETS
        if not isinstance(assets,list) or not 1<=len(assets)<=MAX_PROJECT_ASSETS:
            raise ValueError(f'一次补充1～{MAX_PROJECT_ASSETS}件素材；不覆盖旧清单。')
        clean=[asset_spec(row) for row in assets]
        def edit(pid):
            def append(doc):
                total=len(doc['assets'])+len(clean)
                expected=doc['settings'].get('expected_asset_count')
                if total>MAX_PROJECT_ASSETS or (expected is not None and total>expected):
                    raise ValueError('补充后超出项目完整清单数量或容量；没有保存部分清单。')
                names=[row['name'] for row in doc['assets']]+[row['name'] for row in clean]
                if len(set(names))!=len(names):raise ValueError('补充素材与已有名称重复，请明确页面或状态。')
                known={row['id'] for row in doc['attachments']}
                if any(not set(row['reference_ids'])<=known for row in clean):raise ValueError('补充素材引用了不存在的参考图。')
                doc['assets'].extend(dict(row,id=uuid.uuid4().hex,revision=1,locked=False,state='draft',current_version=None,versions=[]) for row in clean)
                if doc.get('design_version') and doc['settings'].get('design_only'):
                    doc['settings']['design_only']=False
                    self.store.event(doc,'已明确补充素材清单，继续原设计的素材阶段；设计原返与原额度保留。')
                self.store.event(doc,f'完整清单已补充{len(clean)}件，现有{total}件；旧素材、版本和额度保留。')
            project=self.store.change(pid,append)
            return {'project_id':pid,'added':len(clean),'asset_count':len(project['assets']),'model_calls':0}
        return self._edit_project(run_id,edit)

    def set_reference_role(self,run_id,attachment_id,role):
        from production_store import ROLES
        if role not in ROLES:raise ValueError('参考图用途无效。')
        def edit(pid):
            project=self.store.attachment(pid,attachment_id,role=role)
            return {'project_id':pid,'attachment_id':attachment_id,'role':role,'model_calls':0,
                    'message':'已明确保存参考用途；原图与原执行保留，不调用模型。'}
        return self._edit_project(run_id,edit)

    def set_region_edit(self,run_id,asset_id,selection,source_version_id=None,attachment_id=None):
        from project_region_edit import set_region_edit
        def edit(pid):
            project=set_region_edit(self.store,pid,asset_id,selection,source_version_id,attachment_id)
            return {'asset_id':asset_id,'region_edit':self.store.asset(project,asset_id)['region_edit'],'model_calls':0}
        return self._edit_project(run_id,edit)

    def clear_region_edit(self,run_id,asset_id):
        from project_region_edit import clear_region_edit
        def clear(pid):
            clear_region_edit(self.store,pid,asset_id)
            return {'asset_id':asset_id,'region_edit':None,'model_calls':0}
        return self._edit_project(run_id,clear)

    def review_aesthetics(self,run_id,asset_id):
        with self.guard:
            run=self._idle_action(run_id);pid=run['project_id']
            project=self.store.get(pid);asset=self.store.asset(project,asset_id)
            from aesthetic_review import current_review
            cached=current_review(self.store,project,asset)
            if cached:return {'run_id':run_id,'cached':True,'review':cached,'model_calls':0}
            self.store.acquire_execution(pid,run_id,'host_session',sticky=True)
            self.store.pause(pid,False)
            run.update(action='review_aesthetics',action_asset_id=asset_id,status='running',
                       owner_connection=self.connection_id,owner_pid=os.getpid())
            self._save_run(run);self._spawn(run_id)
            return self._started(run)

    def list_projects(self):
        self._require_session()
        return {'workspace':str(self.data_root),'projects':[
            {'project_id':row['id'],'title':row['title'],'phase':row['phase'],'asset_count':len(row['assets']),
             'updated_at':row['updated_at']} for row in self.store.list()],'api_settings_loaded':False}

    def create_project(self,requirement='',title=None,style='',settings=None,aesthetic_direction=None):
        """Save a project before selecting design inputs; dispatch no model job."""
        self._require_session()
        project=self.store.create(requirement,title)
        clean=dict(project['settings'],mode='live')
        if settings:
            if not isinstance(settings,dict):raise ValueError('settings需为对象。')
            clean.update(settings)
        self.store.update_input(project['id'],requirement=requirement,title=project['title'],style=style,settings=clean)
        if aesthetic_direction is not None:
            if not isinstance(aesthetic_direction,dict) or 'profile' not in aesthetic_direction or set(aesthetic_direction)-{'profile','notes','brief'}:
                raise ValueError('审美方向须明确profile及可选notes/brief。')
            from aesthetic_direction import save_direction
            save_direction(self.store,project['id'],**aesthetic_direction)
        return {'project_id':project['id'],'title':project['title'],'model_calls':0,'message':'项目已保存；可以导入并选择设计初稿/终稿，再明确start_project。'}

    def _edit_saved_project(self,project_id,operation,run_id=None):
        if run_id:
            run=self._get_run(run_id)
            if run['project_id']!=project_id:raise ValueError('项目不属于所选执行。')
            return self._edit_project(run_id,operation)
        self._require_session()
        with self.guard:
            project=self.store.get(project_id)
            # A resumable host run retains its budget and ownership. Callers
            # must supply that run instead of silently resetting it.
            previous=project.get('execution_context',{}).get('run_id')
            if previous:
                with self.broker.connection() as db:row=db.execute('SELECT document FROM host_runs WHERE id=?',(previous,)).fetchone()
                if row:
                    run=json.loads(row[0])
                    if run['execution']['session_id']!=self.session_id:
                        pending=any(job['status'] in ('pending','claimed','dispatched','uncertain') for job in self.broker.list(previous))
                        if run['status'] in ('running','paused','waiting_host','needs_reconciliation') or pending:
                            raise ValueError('此项目已有可恢复宿主执行，请先以恢复令牌接管，不从面板抢占另一连接。')
                    else:return self._edit_project(previous,operation)
            if any(row['status']=='running' or row['status']=='uncertain' and not row.get('resolved') for row in project['runs']):
                raise ValueError('项目仍有执行中或未知步骤，请先暂停并核对结果。')
            owner='host-config-'+self.connection_id
            self.store.acquire_execution(project_id,owner,'host_session')
            try:
                with self.store.execution_scope(owner):return operation(project_id)
            finally:self.store.release_execution(project_id,owner,force=True)

    def import_design_inputs(self,project_id,paths,run_id=None):
        self._require_session()
        if not isinstance(paths,list) or not 1<=len(paths)<=48:raise ValueError('每批请选择1～48个图片或文件夹入口。')
        checked=[]
        for value in paths:
            path=Path(value).resolve(strict=True)
            if not path.is_relative_to(self.inbox) or not (path.is_file() or path.is_dir()):
                raise ValueError('请先把所选图片/文件夹复制到本连接host-inbox，再导入；不读取任意本机目录。')
            checked.append(path)
        from design_inputs import import_design_images
        return self._edit_saved_project(project_id,lambda pid:import_design_images(self.store,pid,checked),run_id)

    def set_design_input(self,project_id,candidate_id,stage,run_id=None):
        from design_inputs import set_design_input,get_design_input
        def select(pid):
            project=set_design_input(self.store,pid,candidate_id,stage)
            return {'project_id':pid,'design_input':get_design_input(self.store,project),'model_calls':0,
                    'message':'终稿仅直接采用整体设计，继续单件素材；初稿先修改整体设计。'}
        return self._edit_saved_project(project_id,select,run_id)

    def clear_design_input(self,project_id,run_id=None):
        from design_inputs import clear_design_input
        def clear(pid):
            clear_design_input(self.store,pid)
            return {'project_id':pid,'design_input':None,'model_calls':0,'message':'恢复原生产流程，候选及原文件保留。'}
        return self._edit_saved_project(project_id,clear,run_id)

    def revise_asset(self,run_id,asset_id,changes):
        if not isinstance(changes,dict) or not changes:raise ValueError('请明确需要修改的素材字段。')
        from production_store import asset_spec
        def edit(pid):
            project=self.store.get(pid);asset=self.store.asset(project,asset_id);spec=asset_spec(asset)
            if set(changes)-set(spec):raise ValueError('修改含未知字段；不能借素材修改更改人工接受或历史版本。')
            spec.update(changes)
            updated=self.store.edit_asset(pid,asset_id,spec,asset['revision'])
            return {'asset_id':asset_id,'spec':asset_spec(self.store.asset(updated,asset_id)),'model_calls':0}
        return self._edit_project(run_id,edit)

    def run_asset(self,run_id,asset_id):
        """An explicit new image attempt, preserving the same run and budget."""
        with self.guard:
            run=self._idle_action(run_id);pid=run['project_id']
            project=self.store.get(pid);asset=self.store.asset(project,asset_id)
            if asset['locked']:raise ValueError('素材已人工锁定，请先明确解锁，再要求重做。')
            self.store.acquire_execution(pid,run_id,'host_session',sticky=True)
            def mark(doc):
                row=self.store.asset(doc,asset_id);row['state']='draft';row['revision']+=1
                doc['pause_requested']=False
                if doc.get('design_version'):doc['settings']['design_only']=False
            self.store.change(pid,mark)
            run.update(action='produce_asset',action_asset_id=asset_id,status='running',owner_connection=self.connection_id,owner_pid=os.getpid())
            self._save_run(run);self._spawn(run_id)
            return self._started(run)

    def _panel_run_info(self,project_id,run_id=None):
        project=self.store.get(project_id)
        run_id=run_id or project.get('execution_context',{}).get('run_id')
        if not run_id:return {}
        with self.broker.connection() as db:row=db.execute('SELECT document FROM host_runs WHERE id=?',(run_id,)).fetchone()
        if not row:return {}
        run=json.loads(row[0])
        if run['project_id']!=project_id:raise ValueError('所选执行与看板项目不匹配。')
        info={'run_id':run_id,'status':run['status'],'backend':'host_session'}
        jobs=self.broker.list(run_id)
        unknown=[job for job in jobs if job['status']=='uncertain']
        active=[job for job in jobs if job['status'] in ('pending','claimed','dispatched')]
        selected=(unknown or active or jobs)
        if selected:
            job=selected[-1];binding=job.get('payload',{}).get('binding',{})
            info['model_job']={key:job.get(key) for key in ('id','kind','status')}
            info['model_job'].update({key:binding.get(key) for key in ('stage','step_id','asset_id')})
        return info

    def get_panel_state(self,project_id,run_id=None):
        self._require_session()
        from production_panel import project_state
        return self.desktop_pet.decorate(project_state(self.store,project_id,self._panel_run_info(project_id,run_id),inline_images=True))


    def get_panel_image(self,project_id,kind,version_id,max_edge=1600):
        self._require_session()
        from production_panel import resolve_image
        data,mime=resolve_image(self.store,project_id,kind,version_id,max_edge)
        return {'project_id':project_id,'kind':kind,'version_id':version_id,'mime_type':mime,
                'data_url':'data:'+mime+';base64,'+__import__('base64').b64encode(data).decode('ascii'),
                'preview_only':True,'source_file_changed':False}

    def pause_panel_project(self,project_id):
        self._require_session()
        self.store.pause(project_id)
        return {'project_id':project_id,'pause_requested':True,'message':'当前已派发步骤继续保存，之后停等；未重发生图。'}

    def _design_panel_actions(self):
        from panel_actions import DesignPanelActions
        if not hasattr(self,'_panel_actions'):
            self._panel_actions=DesignPanelActions(self.store,edit=lambda pid,operation:self._edit_saved_project(pid,operation))
        return self._panel_actions

    def panel_upload_begin(self,project_id,filename,size):
        self._require_session()
        return self._design_panel_actions().dispatch(project_id,'panel_upload_begin',{'filename':filename,'size':size})

    def panel_upload_chunk(self,project_id,upload_id,offset,data_b64):
        self._require_session()
        return self._design_panel_actions().dispatch(project_id,'panel_upload_chunk',{'upload_id':upload_id,'offset':offset,'data_b64':data_b64})

    def panel_upload_finish(self,project_id,upload_id):
        self._require_session()
        from panel_actions import safe_result
        return safe_result(self._design_panel_actions().dispatch(project_id,'panel_upload_finish',{'upload_id':upload_id}))

    def _panel_dispatch(self,project_id,action,args):
        self._require_session()
        from panel_actions import safe_result
        return safe_result(self._design_panel_actions().dispatch(project_id,action,args))

    def panel_accept_asset(self,project_id,asset_id,version_id,sha256):
        return self._panel_dispatch(project_id,'panel_accept_asset',{'asset_id':asset_id,'version_id':version_id,'sha256':sha256})

    def panel_export_project(self,project_id,format,design_version_id=None):
        args={'format':format}
        if design_version_id is not None:args['design_version_id']=design_version_id
        return self._panel_dispatch(project_id,'panel_export_project',args)

    def panel_open_export(self,project_id,export_id):
        return self._panel_dispatch(project_id,'panel_open_export',{'export_id':export_id})

    def panel_set_layout_preset(self,project_id,enabled,design_fit_policy='none'):
        return self._panel_dispatch(project_id,'panel_set_layout_preset',{'enabled':enabled,'design_fit_policy':design_fit_policy})

    def panel_bind_layout_canvas(self,project_id,page_id=None):
        return self._panel_dispatch(project_id,'panel_bind_layout_canvas',{'page_id':page_id})

    def panel_bind_layout_asset(self,project_id,asset_id,slot_id,fit_policy='none'):
        return self._panel_dispatch(project_id,'panel_bind_layout_asset',{'asset_id':asset_id,'slot_id':slot_id,'fit_policy':fit_policy})

    def open_project_panel(self,project_id,run_id=None,open_browser=False):
        self._require_session()
        if type(open_browser) is not bool:raise ValueError('open_browser须为布尔值。')
        self._panel_run_info(project_id,run_id)
        from production_panel import ProjectPanelServer
        panel=self.panels.get(project_id)
        if panel is None or panel.closed:
            actions=self._design_panel_actions()
            panel=ProjectPanelServer(self.store,project_id,run_info=lambda:self._panel_run_info(project_id,run_id),
                on_pause=lambda pid:self.store.pause(pid),on_action=lambda action,args:actions.dispatch(project_id,action,args),
                allowed_actions=actions.allowed_actions,desktop_mascot=self.desktop_pet).start()
            self.panels[project_id]=panel
        if open_browser:
            import webbrowser
            webbrowser.open(panel.url)
        from production_panel import project_state
        return {'project_id':project_id,'run_id':run_id,
                'panel':self.desktop_pet.decorate(project_state(self.store,project_id,self._panel_run_info(project_id,run_id))),
                'local_panel_url':panel.url,
                'mcp_app_resource':'ui://yingzao/production-panel.html','host_declared_ui_support':self.supports_ui,
                'message':'可查看全过程、比较版本和选择设计初稿/终稿。聊天空闲时不会在后台调用宿主模型；本机地址仅供当前电脑使用。'}

    def _finish_recovered(self,pid,step_id,*,version=None,extra=None):
        project=self.store.get(pid)
        step=next(r for r in project['runs'] if r['id']==step_id)
        if step['status']=='completed':return
        def reopen(doc):
            row=next(r for r in doc['runs'] if r['id']==step_id)
            row.update(status='running',resolved='host_result_recovered')
            row.pop('error',None)
        self.store.change(pid,reopen)
        self.store.finish(pid,step_id,version=version,extra=extra)

    def _settle_unsubmitted_image(self,run,jobs):
        """End an orphaned generating step only with durable proof it never dispatched."""
        from production_store import identifier
        pid=run['project_id']
        project=self.store.get(pid)
        if project.get('execution_context',{}).get('run_id')!=run['id']:
            return False
        if any(step['status']=='uncertain' and not step.get('resolved') for step in project['runs']):
            return False
        running=[step for step in project['runs'] if step['status']=='running']
        if len(running)!=1 or any(job['status'] in ('pending','claimed','dispatched','uncertain') for job in jobs):
            return False
        step=running[0]
        if step['stage']!='generating' or not step.get('task_id') or step.get('result'):
            return False
        bound=[job for job in jobs if job['payload'].get('binding',{}).get('step_id')==step['id']]
        if len(bound)!=1:
            images=[j for j in bound if j['kind']=='image' and j['status']=='failed' and j.get('failure',{}).get('outcome')=='not_sent']
            if len(images)!=1:return False
            from host_not_sent_recovery import evidence
            try:evidence(self,run,images[0]['id'],require_paused=False,allow_current_worker=True)
            except (ValueError,OSError,KeyError,TypeError):return False
            self.store.assert_execution_owner(pid,run['id'])
            with self.store.execution_scope(run['id']):
                self.store.finish(pid,step['id'],error='宿主确认此步骤未发送；未派发新请求。',extra={'host_job_id':images[0]['id'],'outcome':'not_sent'})
            return True
        job=bound[0]
        binding=job['payload']['binding']
        if (job['kind']!='image' or job['status']!='failed' or job.get('dispatched_at') is not None
                or job.get('failure',{}).get('outcome')!='not_sent' or job.get('result') or job.get('materialized')
                or binding.get('project_id')!=pid or binding.get('call_index')!=0 or binding.get('artifact_index')!=0
                or any(binding.get(key)!=step.get(key) for key in ('stage','asset_id','task_id','input_revision','asset_revision'))):
            return False
        try:
            task_file=(self.data_root/identifier(step['task_id'])/'task.json').resolve(strict=True)
            if task_file.parent.parent!=self.data_root:return False
            task=json.loads(task_file.read_text(encoding='utf-8'))
            calls=task.get('calls',[])
            if (task.get('id')!=step['task_id'] or task.get('status')=='uncertain' or task.get('artifacts')
                    or len(calls)!=1 or calls[0]['status'] not in ('started','failed')):
                return False
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            return False
        if any(version.get('run_id')==step['id'] for asset in project['assets'] for version in asset['versions']):
            return False
        self.store.assert_execution_owner(pid,run['id'])
        with self.store.execution_scope(run['id']):
            self.store.finish(pid,step['id'],error='宿主确认此步骤未发送。请调整后明确重试。',
                              extra={'host_job_id':job['id'],'outcome':'not_sent'})
        return True

    def _recover_jobs(self,run,robot,runner):
        """Materialise durable host returns in their original task/step, no dispatch."""
        from errors import ProviderError
        from production_engine import parse_plan,response_text,selected_version
        from acceptance import make_review_record,validate_assessment,image_fingerprint
        pid=run['project_id'];reused_research=False
        jobs=self.broker.list(run['id'])
        if self._settle_unsubmitted_image(run,jobs):
            raise ProviderError('上次生图已确认未发送。请调整后明确重试。',code='host_job',stage='image',outcome='not_sent')
        for original in jobs:
            job=original
            if job['kind']=='research' and job['status']=='completed':reused_research=True
            if job.get('materialized'):continue
            if job['status'] in ('pending','claimed') or (job['status']=='dispatched' and job['id'] in run.get('continuation_jobs',[])):
                try:
                    self.broker.wait(job['id'])
                except ProviderError as exc:
                    if exc.outcome=='not_sent':self._settle_unsubmitted_image(run,self.broker.list(run['id']))
                    raise
                job=self.broker.get(job['id'])
            if job['status'] in ('dispatched','uncertain'):
                raise ValueError('宿主请求结果尚未核对，不能自动恢复或重新派发。')
            if job['status']=='failed':continue
            binding=job['payload'].get('binding',{})
            step_id=binding.get('step_id')
            if not step_id:raise ValueError('旧作业缺少步骤绑定，请保留产物并人工核对。')
            project=self.store.get(pid);step=next((r for r in project['runs'] if r['id']==step_id),None)
            if not step:raise ValueError('宿主作业所绑定步骤不存在。')
            if step.get('resolved')=='design_canvas_validation_failed':
                with self.broker.connection() as db:
                    current=self.broker.get(job['id']);current['materialized']=True;self.broker._save(db,current)
                continue
            result=job['result']
            if binding.get('task_id'):
                task=robot.get(binding['task_id']);index=binding.get('call_index',-1)
                if not 0<=index<len(task.get('calls',[])):raise ValueError('原模型调用记录不存在。')
                if step['status']=='completed' and task['calls'][index]['status']=='returned':
                    with self.broker.connection() as db:
                        current=self.broker.get(job['id']);current['materialized']=True;self.broker._save(db,current)
                    continue
                if job['kind']=='text' and job['payload'].get('purpose')=='prompt_optimization':
                    if not self._saved_prompt_return(job):
                        if task.get('artifacts') or index!=0 or len(task['calls'])!=1:
                            raise ValueError('提示词步骤已有后续记录，保留原返等待核对。')
                        from prompt_engine import record_optimization
                        record_optimization(task,result['text']);task['calls'][index].update(status='returned',usage=result.get('usage',{}),returned_at=job.get('completed_at',time.time()))
                        task.update(status='planned');robot.save(task)
                    with self.broker.connection() as db:
                        saved=self.broker.get(job['id']);saved['materialized']=True;self.broker._save(db,saved)
                    subsequent=[j for j in jobs if j['payload'].get('binding',{}).get('task_id')==task['id'] and j['payload']['binding'].get('call_index',-1)>index]
                    if not subsequent and not task.get('artifacts') and task['status']=='planned':
                        # Continue the original task after the durable text return.
                        # generate() observes prompt_optimization and does not send another text call.
                        self.store.change(pid,lambda doc:next(r for r in doc['runs'] if r['id']==step_id).update(status='running',resolved=None))
                        with self.store.execution_scope(run['id']):robot.generate(task['id'],True)
                        self.store.change(pid,lambda doc:next(r for r in doc['runs'] if r['id']==step_id).update(status='uncertain',resolved=None))
                        from production_recovery import reconcile_project
                        reconcile_project(self.store,robot,pid,clear_execution=False)
                    continue
                if job['kind']=='image':
                    data=self._job_image(result['image']);artifact_index=binding.get('artifact_index',0)
                    if len(task['artifacts'])<=artifact_index:
                        request=task.get('revision_request') or {}
                        selection=request.get('selection')
                        if selection:
                            raw_name='host-provider-'+job['id']+'.png'
                            (robot.path(task['id'])/raw_name).write_bytes(data)
                            task.setdefault('local_edit_returns',[]).append({'file':raw_name,'source_id':request['source_id'],
                                'selection':copy.deepcopy(selection),'host_job_id':job['id'],'at':time.time()})
                            robot.save(task)
                            from region_edit import composite
                            base=(robot.path(task['id'])/(request['source_id']+'.png')).read_bytes()
                            data=composite(base,data,selection)
                        aid=uuid.uuid4().hex;path=robot.path(task['id'])/(aid+'.png');path.write_bytes(data)
                        from PIL import Image
                        with Image.open(path) as im:size=list(im.size)
                        task['artifacts'].append({'id':aid,'kind':'generated','url':'/assets/'+task['id']+'/'+path.name,
                            'sha256':hashlib.sha256(data).hexdigest(),'prompt':job['payload']['prompt'],
                            'parent_id':request.get('source_id') or (task['artifacts'][-1]['id'] if task['artifacts'] else None),
                            'created_at':job.get('completed_at',time.time()),'pixel_size':size,
                            'requested_size':request.get('output_size',job['payload']['size']),'host_job_id':job['id']})
                elif job['kind']=='review':
                    aid=binding.get('artifact_id')
                    artifact=next((a for a in task['artifacts'] if a['id']==aid),None)
                    if not artifact:raise ValueError('看图作业缺少原候选图片。')
                    data=(robot.path(task['id'])/(aid+'.png')).read_bytes()
                    content=job['payload']['request']['input'][0]['content'][0]['text']
                    expected=json.loads(content.split('Caller-owned acceptance checklist (IDs must be returned exactly):\n',1)[1])
                    refs=[self._job_image(image) for image in job['payload'].get('images',[])[1:]]
                    assessment=validate_assessment(result['text'],expected)
                    review_context=None
                    if binding.get('asset_id'):
                        from acceptance import criteria_digest
                        asset=self.store.asset(project,binding['asset_id'])
                        _,project_criteria,project_refs,project_context=runner._review_inputs(project,asset)
                        if (criteria_digest(project_criteria)==criteria_digest(expected) and
                                [image_fingerprint(r)['pixel_sha256'] for r in refs]==[image_fingerprint(r)['pixel_sha256'] for r in project_refs]):
                            review_context=project_context
                    record=make_review_record(assessment,data,refs,criteria=expected,context=review_context)
                    record.update(artifact_id=aid,host_job_id=job['id'])
                    bucket='quality_reviews' if binding.get('review_scope')=='aesthetic' else 'visual_reviews'
                    if not any(r.get('host_job_id')==job['id'] for r in task.get(bucket,[])):
                        task.setdefault(bucket,[]).append(record)
                    if bucket=='visual_reviews' and task['spec'].get('quality_criteria'):
                        deferred=make_review_record({},data,refs,criteria=task['spec']['quality_criteria'])
                        task.setdefault('quality_reviews',[]).append(dict(deferred,artifact_id=aid,deferred_after_recovery=True))
                else:raise ValueError('该旧子任务步骤需要人工核对回执，未重新请求模型。')
                task['calls'][index].update(status='returned',usage=result.get('usage',{}),returned_at=job.get('completed_at',time.time()))
                task['status']='awaiting_review';task.pop('last_error',None)
                task['automatic_stop_reason']='中断结果已恢复，请人工核对；没有自动重发。'
                robot.save(task)
                if step['status']!='completed':
                    self.store.change(pid,lambda doc:next(r for r in doc['runs'] if r['id']==step_id).update(status='uncertain',resolved=None))
                    from production_recovery import reconcile_project
                    reconcile_project(self.store,robot,pid,clear_execution=False)
                if job['kind']=='review':
                    def attach(doc):
                        asset=self.store.asset(doc,binding['asset_id']) if binding.get('asset_id') else None
                        versions=asset['versions'] if asset else doc['design_versions']
                        for version in versions:
                            if version.get('task_id')==task['id'] and version.get('artifact_id')==binding.get('artifact_id'):
                                bucket='quality_reviews' if binding.get('review_scope')=='aesthetic' else 'visual_reviews'
                                if not any(r.get('host_job_id')==job['id'] for r in version.get(bucket,[])):
                                    version.setdefault(bucket,[]).append(record)
                                for quality in task.get('quality_reviews',[]):
                                    if quality.get('artifact_id')==binding.get('artifact_id') and quality not in version.get('quality_reviews',[]):
                                        version.setdefault('quality_reviews',[]).append(copy.deepcopy(quality))
                    self.store.change(pid,attach)
            elif step['status']!='completed':
                if binding.get('stage')=='aesthetic_review':
                    from aesthetic_review import commit
                    quality_id=binding.get('aesthetic_job_id')
                    if not quality_id:raise ValueError('审美复核缺少原候选快照绑定，回执保留待核对。')
                    record=commit(self.store,pid,quality_id,result['text'])
                    self._finish_recovered(pid,step_id,extra={'usage':result.get('usage',{}),'aesthetic_job_id':quality_id,'aesthetic_status':record['status']})
                elif binding.get('stage')=='set_review':
                    from production_quality import commit_set_review
                    quality_id=binding.get('quality_job_id')
                    if not quality_id:raise ValueError('整套审稿缺少原接触表绑定，回执保留待核对。')
                    record=commit_set_review(self.store,pid,quality_id,result['text'])
                    self._finish_recovered(pid,step_id,extra={'usage':result.get('usage',{}),'set_review_job':quality_id,'quality_status':record['quality_status']})
                elif job['kind']=='plan':
                    receipt={'output':[{'content':[{'type':'output_text','text':result['text']}]}],'usage':result.get('usage',{}),'host_job_id':job['id']}
                    relative='planning-receipts/'+step_id+'.json';path=self.store.file(pid,relative);path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_text(json.dumps(receipt,ensure_ascii=False),encoding='utf-8')
                    self.store.change(pid,lambda doc:next(r for r in doc['runs'] if r['id']==step_id).setdefault('result',{}).update(receipt=relative))
                    plan=parse_plan(result['text'],project['attachments'],project['settings'].get('expected_asset_count'))
                    from task_spec import resolve,validate_plan
                    validate_plan(resolve(project),plan)
                    self._finish_recovered(pid,step_id,extra={'receipt':relative,'plan':plan,'usage':result.get('usage',{})})
                    if step['input_revision']==project['input_revision'] and not project['assets']:runner._apply_plan(pid,project,plan)
                elif job['kind']=='research':
                    query=job['payload']['query']
                    def research(doc):
                        if not any(r.get('host_job_id')==job['id'] for r in doc['research']):
                            from research_workflow import evidence
                            doc['research'].append({'query':query,'facts':result['facts'],'sources':result['sources'],
                                'at':time.time(),'input_revision':binding['input_revision'],'host_job_id':job['id'],
                                'evidence':evidence(query,result['facts'],result['sources'])})
                    self.store.change(pid,research);self._finish_recovered(pid,step_id,extra={'query':query,'usage':result.get('usage',{})})
                    reused_research=True
                elif job['kind']=='review' and binding.get('asset_id'):
                    asset=self.store.asset(project,binding['asset_id'])
                    version=next((v for v in asset['versions'] if v['id']==binding.get('version_id')),None)
                    if not version:raise ValueError('原待检查版本不存在。')
                    data=self.store.file(pid,version['file']).read_bytes()
                    content=job['payload']['request']['input'][0]['content'][0]['text']
                    expected=json.loads(content.split('Caller-owned acceptance checklist (IDs must be returned exactly):\n',1)[1])
                    refs=[self._job_image(image) for image in job['payload'].get('images',[])[1:]]
                    _,current_criteria,current_refs,review_context=runner._review_inputs(project,asset)
                    context_ok=[image_fingerprint(r)['pixel_sha256'] for r in refs]==[image_fingerprint(r)['pixel_sha256'] for r in current_refs]
                    record=make_review_record(validate_assessment(result['text'],expected),data,refs,criteria=expected,context=review_context if context_ok else None)
                    record['host_job_id']=job['id']
                    output=dict(version,parent_version=version['id'],source='host_recovered_review',visual_reviews=[record])
                    self._finish_recovered(pid,step_id,version=output,extra={'usage':result.get('usage',{})})
                else:raise ValueError('该中断步骤的回执已保留，需要人工核对后继续；不会重复调用。')
            with self.broker.connection() as db:
                current=self.broker.get(job['id']);current['materialized']=True;self.broker._save(db,current)
        return reused_research

    def _plan_from_saved_research(self,runner,pid):
        def plan_step():
            project=self.store.get(pid)
            rid=self.store.start(pid,'planning',input_revision=project['input_revision'])
            try:
                plan,usage=runner._plan(project,rid)
                self.store.finish(pid,rid,extra={'plan':plan,'usage':usage})
                return runner._apply_plan(pid,project,plan)
            except Exception as exc:runner._failure(pid,rid,exc);raise
        return runner.exclusive(pid,plan_step)

    def _work(self, run_id):
        from production_engine import ProjectRunner
        run = self._get_run(run_id, require_session=False); pid = run['project_id']
        def event(value):
            # Small structured history; no UI access from the worker thread.
            current = self._get_run(run_id, require_session=False)
            current['messages'] = (current.get('messages', []) + [value])[-60:]
            self._save_run(current)
        try:
            robot = host_robot(self.data_root, self.broker, run['execution'], run_id, pid)
            runner = ProjectRunner(self.store, robot, event)
            reused_research=self._recover_jobs(run,robot,runner)
            current=self.store.get(pid)
            if any(step.get('resolved')=='design_canvas_validation_failed' and step['input_revision']==current['input_revision'] for step in current['runs']):
                raise ValueError('已有整体设计返回不满足明确画布；请先核对原图或明确调整要求，不自动重发。')
            if self.store.get(pid)['input_revision']!=run.get('input_revision',self.store.get(pid)['input_revision']):
                raise ValueError('旧结果已保留，但需求修订已经变化；请明确新任务范围后另行执行。')
            if current['settings'].get('design_only') and current.get('design_version') and run.get('resuming'):self.store.pause(pid)
            expected=current['settings'].get('expected_asset_count')
            if run.get('action') in (None,'produce_asset') and current['assets'] and expected is not None and len(current['assets'])!=expected:
                raise ValueError(f'完整清单需要{expected}件，目前只有{len(current["assets"])}件；先在原项目补齐，不派发部分清单。')
            if run.get('action')=='review_set':
                runner.review_set(pid)
            elif run.get('action')=='review_aesthetics':
                runner.review_aesthetics(pid,run['action_asset_id'])
            elif run.get('action')=='produce_asset':
                runner.run(pid,run['action_asset_id'])
            elif not self.store.get(pid)['assets'] and not current['settings'].get('design_only'):
                if reused_research:self._plan_from_saved_research(runner,pid)
                else:runner.plan(pid)
            if run.get('action') not in ('review_set','review_aesthetics','produce_asset') and not self.store.get(pid)['pause_requested']:
                if run.get('resuming'):
                    from design_inputs import get_design_input
                    current=self.store.get(pid);design_input=get_design_input(self.store,current)
                    needs_initial=bool(design_input and design_input['stage']=='initial')
                    from model_workflow import wants_model
                    region_only=bool(current['assets']) and all(asset.get('region_edit') for asset in current['assets'])
                    needs_design=needs_initial or (current['settings']['make_design'] and not region_only and not wants_model(current))
                    if needs_design and not current['design_version']:
                        if not runner.exclusive(pid,lambda:runner._generate(pid)):
                            # A saved wrong-size/invalid result is a known local
                            # failure. Do not enter asset.run(), which would
                            # request the missing initial design a second time.
                            raise ValueError('整体设计尚未满足要求，已保留原返回；本次恢复停止，不自动重发。')
                        if current['settings']['pause_after_design']:self.store.pause(pid)
                    from production_engine import selected_version
                    for asset in self.store.get(pid)['assets']:
                        if self.store.get(pid)['pause_requested']:break
                        version=selected_version(asset)
                        if asset['locked'] or version and version.get('processed') and asset['state']!='draft':continue
                        if version and asset['state']=='issue':
                            self.store.change(pid,lambda doc,aid=asset['id']:self.store.asset(doc,aid).update(state='review'))
                        runner.run(pid,asset['id'])
                    if not self.store.get(pid)['pause_requested']:
                        runner.finalize_quality(pid)
                        self.store.change(pid,lambda doc:doc.update(phase='review'))
                else:runner.run(pid)
            run = self._get_run(run_id, require_session=False)
            project = self.store.get(pid)
            uncertain = (any(j['status'] == 'uncertain' for j in self.broker.list(run_id)) or
                         any(s['status']=='uncertain' and not s.get('resolved') for s in project['runs']))
            run['status'] = 'needs_reconciliation' if uncertain else 'paused' if project['pause_requested'] else 'awaiting_review'
        except Exception as exc:
            from errors import ProviderError
            run = self._get_run(run_id, require_session=False)
            unknown = (isinstance(exc, ProviderError) and exc.outcome == 'unknown') or any(
                j['status'] == 'uncertain' for j in self.broker.list(run_id)) or any(
                s['status']=='uncertain' and not s.get('resolved') for s in self.store.get(pid)['runs'])
            run['status'] = ('needs_reconciliation' if unknown else 'waiting_host'
                             if isinstance(exc,ProviderError) and exc.code=='host_disconnected' else 'failed')
            run['error'] = exc.as_dict() if isinstance(exc, ProviderError) else {'type': type(exc).__name__, 'message': str(exc)[:1000]}
        finally:
            self._save_run(run)
            lease_status = 'needs_reconciliation' if run['status'] == 'needs_reconciliation' else 'released'
            with self.broker.connection() as db:
                db.execute('UPDATE host_project_leases SET status=? WHERE run_id=?', (lease_status, run_id))
            self.store.release_execution(pid,run_id,uncertain=lease_status=='needs_reconciliation',force=True)
            if self.is_closed:
                with self.broker.connection() as db:
                    if all(t is threading.current_thread() or not t.is_alive() for t in self.workers.values()):
                        db.execute('UPDATE host_connections SET status=? WHERE id=?',('closed',self.connection_id))

    def next_model_job(self, run_id, lease_seconds=600):
        self._get_run(run_id)
        result = self.broker.claim(run_id, self.session_id, lease_seconds=lease_seconds)
        if result.get('waiting'):
            result['run_status'] = self._get_run(run_id)['status']
        return result

    def next_model_jobs(self, run_ids, max_active=None, lease_seconds=600):
        self._require_session()
        if (not isinstance(run_ids, list) or not run_ids
                or any(not isinstance(run_id, str) or not run_id for run_id in run_ids)):
            raise ValueError('批量领取须提供执行编号。')
        runs = {run_id: self._get_run(run_id) for run_id in run_ids}
        results = self.broker.claim_batch(run_ids, self.session_id, max_active=max_active,
                                          lease_seconds=lease_seconds)
        for result in results:
            if result.get('waiting'):
                result['run_status'] = runs[result['run_id']]['status']
        return {'jobs': results, 'max_active': max_active}

    def mark_dispatched(self, job_id, lease):
        self._require_session()
        from visual_sync import before_dispatch
        before_dispatch(self,self.broker.get(job_id))
        return self.broker.mark_dispatched(job_id, self.session_id, lease)

    def extend_lease(self,job_id,lease,lease_seconds=600):
        self._require_session()
        return self.broker.extend_lease(job_id,self.session_id,lease,lease_seconds=lease_seconds)

    def complete_model_job(self, job_id, lease, *, text=None, image_path=None,
                           facts=None, sources=None, usage=None,provenance=None,claim_next=False,wait_seconds=0):
        self._require_session()
        if type(wait_seconds) not in (int,float) or not 0<=wait_seconds<=30:raise ValueError('等待下一步为0～30秒。')
        if type(claim_next) is not bool:raise ValueError('claim_next须为布尔值。')
        job = self.broker.get(job_id)
        if job['session_id'] != self.session_id: raise ValueError('该作业不属于当前连接。')
        result = {'usage': usage or {}}
        if job.get('host'):
            from host_identity import result_provenance
            result['provenance']=result_provenance(job['host'],job['kind'],provenance,model_role=job.get('model_role'))
        if usage is not None and (not isinstance(usage,dict) or len(json.dumps(usage))>262144):
            raise ValueError('usage须为受限对象。')
        if job['kind'] == 'image':
            from host_identity import import_output
            with import_output(self,image_path).open('rb') as stream:data=stream.read(24*1024*1024+1)
            result['image'] = self.broker.store_image(data)
        elif job['kind'] == 'research':
            result.update(facts=facts, sources=sources)
        else:
            result['text'] = text
        saved = self.broker.complete(job_id, self.session_id, lease, result)
        already_applied=job['kind']=='image' and job.get('local_apply',{}).get('status')=='completed'
        local_apply=dict(job['local_apply'],idempotent=True) if already_applied else None;derived_image=None
        if job['kind']=='text' and job.get('payload',{}).get('prompt_engine_image'):
            from errors import ProviderError
            from prompt_image_jobs import after_optimization
            try:derived_image=after_optimization(self,job,saved)
            except (ValueError,OSError,KeyError,ProviderError) as exc:
                local_apply=self.broker.record_local_apply(job_id,self.session_id,'failed',str(exc))
        if job['kind']=='image' and not already_applied and job.get('payload',{}).get('cutgen_binding'):
            from collaboration_actions import finish_repair
            try:
                finish_repair(self,job,saved);local_apply=self.broker.record_local_apply(job_id,self.session_id,'completed')
            except (ValueError,OSError,KeyError) as exc:
                local_apply=self.broker.record_local_apply(job_id,self.session_id,'failed',str(exc))
        if job['kind']=='image' and not already_applied and job.get('payload',{}).get('cutgen_batch_binding'):
            from cutgen_batch import finish_batch
            try:
                finish_batch(self,job,saved);local_apply=self.broker.record_local_apply(job_id,self.session_id,'completed')
            except (ValueError,OSError,KeyError) as exc:local_apply=self.broker.record_local_apply(job_id,self.session_id,'failed',str(exc))
        response={'job_id': saved['id'], 'status': saved['status'], 'result_digest': saved['result_digest'],
                'message': '结果已持久化。由映造校验并决定下一步。'}
        if already_applied:response.update(current_candidate_preserved=True,message='原作业已回贴过，本次没有重新改写当前候选；用户的撤销与移除保持。')
        if derived_image:response.update(derived_image_job_id=derived_image['id'],derived_image_status=derived_image['status'],message='提示词优化结果已保存；已关联生图作业，当前状态：'+derived_image['status']+'。')
        if local_apply:response['local_apply']=local_apply
        if local_apply and local_apply['status']=='failed':response['message']='模型原返已保存，本地回贴未通过。可修正本地问题后再次complete；需要重新生图时明确request_repair(retry_of=job_id)，不会自动重发。'
        if job['kind']=='text' and local_apply and local_apply['status']=='failed':response['message']='提示词优化结果已保存；后续生图排队未完成，请核对原作业。再次complete可重试本地接续，不重新请求文字模型。'
        if claim_next and not (local_apply and local_apply['status']=='failed'):
            if type(wait_seconds) not in (int,float) or not 0<=wait_seconds<=30:raise ValueError('等待下一步为0～30秒。')
            deadline=time.monotonic()+wait_seconds
            while True:
                next_job=self.next_model_job(saved['run_id'])
                if not next_job.get('waiting') or time.monotonic()>=deadline:break
                time.sleep(.05)
            response['next']=next_job
        return response

    def report_model_failure(self, job_id, lease, outcome, message, failure=None):
        self._require_session()
        job = self.broker.fail(job_id, self.session_id, lease, outcome=outcome, message=message,failure=failure)
        return {'job_id': job['id'], 'status': job['status']}

    def get_project(self, run_id):
        run = self._get_run(run_id); project = self.store.get(run['project_id'])
        jobs = self.broker.list(run_id)
        return {'run': run, 'project': project,
                'model_jobs': [{k: j.get(k) for k in ('id','kind','status','created_at','dispatched_at','completed_at')} for j in jobs],
                'configured_api_calls': 0, 'backend': 'host_session'}

    def pause_project(self, run_id):
        run = self._get_run(run_id)
        self.store.pause(run['project_id'])
        return {'run_id': run_id, 'message': '已请求步骤后暂停。当前已派发请求继续等待和保存，不重发。'}

    def reconcile(self, run_id, recovery_token=None):
        """Read-only reconciliation, including orphaned runs from an old connection."""
        self._require_session()
        run = self._get_run(run_id, require_session=False)
        if run['execution']['session_id']!=self.session_id:self._verify_recovery(run,recovery_token)
        jobs = self.broker.list(run_id)
        return {'run': run, 'project_id': run['project_id'], 'jobs': jobs,
                'automatic_replay': False,
                'message': '先核对已提交作业和已保存产物。旧会话结果不会自动重发或变成人工通过。'}

    def export(self, run_id, output_directory):
        from production_engine import export_pack
        run = self._get_run(run_id)
        parent = Path(output_directory).resolve()
        if not parent.is_relative_to(self.data_root):
            raise ValueError('插件导出目录须位于已授权workspace内。')
        parent.mkdir(parents=True, exist_ok=True)
        return {'directory': str(export_pack(self.store, run['project_id'], parent))}

    def close(self):
        if os.environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':
            from mozhou_gateway import stop
            stop(notify=False)
        if self.is_closed:return
        self.is_closed=True
        workbench=getattr(self,'_api_workbench',None)
        if workbench:workbench.close()
        configured=getattr(self,'_configured_app',None)
        if configured:
            configured.closed.set()
            for pid,job in list(configured.configured_jobs.items()):
                if job['status'] in ('queued','running'):self.store.pause(pid,True)
            deadline=time.monotonic()+2
            for worker in list(configured.workers):worker.join(timeout=max(0,deadline-time.monotonic()))
        for panel in self.panels.values():panel.close()
        with self.broker.connection() as db:
            db.execute('UPDATE host_connections SET status=? WHERE id=?',('closing',self.connection_id))
        self.broker.close()
        for thread in list(self.workers.values()): thread.join(timeout=2)
        if all(not thread.is_alive() for thread in self.workers.values()):
            with self.broker.connection() as db:
                db.execute('UPDATE host_connections SET status=? WHERE id=?',('closed',self.connection_id))


def tools(*,plugin_mode=False):
    def tool(name, description, properties, required=()):
        return {'name': name, 'description': description,
                'inputSchema': {'type': 'object', 'properties': properties,
                                'required': list(required), 'additionalProperties': False}}
    string = {'type': 'string'}; obj = {'type': 'object'}
    from image_brief import schema as image_brief_schema
    reference = dict(type='object', description=(
        'reference_read 使用 {path, role, purpose} 或 {case_id, role, purpose, source?}。'
        'reference_bind 使用 reference_read 返回的 reference_id 和 inspection_sha256，附实际观察。'
        'reference_inspect 使用 {reference_id, box}。'))
    workflow_plan = dict(type='object', properties=dict(
        intent=dict(type='string', description='design：本轮设计意图。'),
        choices=dict(type='array', items=dict(type='object',
            required=['source', 'case_id', 'feature', 'use', 'reason'],
            properties=dict(source=string, case_id=string, feature=string, use=dict(type='boolean'), reason=string)),
            description='design：本轮审美命中的采用或放弃，没有采用案例时填写空数组。'),
        preserve=dict(type='array', items=string, description='design：保留项。'),
        avoid=dict(type='array', items=string, description='design：避免项。'),
        visual_design=dict(type='object', description='design：可选的视觉设计与联网取舍，允许不采用检索结果。'),
        host_tools=dict(type='array', items=string, description='compose：宿主实际可执行的生图工具。'),
        feedback=dict(type='string', description='compose：共用反馈。'),
        max_reworks=dict(type='integer', minimum=0, maximum=5, description='compose：最大返工次数。'),
        staged_references=dict(type='boolean', description='先登记原图，在同一计划中按每件作品等待各自的参考观察。'),
        deliverables=dict(type='array', items=dict(
        type='object', required=['id', 'name'], properties=dict(
            id=dict(type='string', pattern='^[a-z][a-z0-9_-]{0,23}$'),
            name=string, visual_brief=image_brief_schema(),
            reference_sha256=dict(type='array', items=dict(type='string', pattern='^[a-f0-9]{64}$'),
                                  description='填写本款使用的原图 SHA256。内部 API 项目已登记图片时必填，无参考的作品填空数组。'),
        ),
    ))))
    result = [
        tool('plugin_settings_read','读取映造原生插件设置与完整设置页入口；不读取密钥、不联网。',{}),
        tool('plugin_settings_open','打开映造完整设置页',{},()),
        tool('plugin_settings_connection','仅设置界面使用：管理连接、型号与独立3D服务；密钥由界面临时公钥封装，本机解封后DPAPI保存，绝不返回明文。不自动测试或生成。',{'service':{'type':'string','enum':['api','model']},'action':{'type':'string','enum':['read','save','catalog','check']},'values':obj,'revision':string,'sealed_credentials':obj,'target':string,'roles':{'type':'array','items':string},'request_id':string,'confirm_paid':{'type':'boolean'}}),
        *[tool('plugin_settings_'+pane,title,{},()) for pane,title in [('api','连接与密钥'),('aesthetics','审美库'),('memory','工作记忆'),('storage','本地资料与更新'),('workflows','工作流库'),('reset_desktop','找回丫鸭 · 重置位置')]],
        tool('plugin_api_preferences','非密钥服务配置；密钥只在本机设置页输入，不自动调用模型。',{'action':{'enum':['read','save','catalog','key_page']},'values':obj,'revision':string,'target':{'enum':['image','assistant']}},()),
        tool('plugin_settings_update','保存启用、内部 API 权限、自动分析与丫鸭设置，不接收密钥。',{'set':{'type':'object','properties':__import__('plugin_surface').settings_properties(),'minProperties':1,'additionalProperties':False}},('set',)),
        tool('plugin_use_internal_api','仅用户明确选择时全局启用内部API；宿主缺少生图能力使用plugin_create的任务级能力证据回退，不调用本工具改变默认开关。未配置打开本机配置，不发送模型请求。',{}),
        tool('plugin_open','打开映造本机完整设置页，管理审美库、工作流、记忆、密钥及本地资料；不调用模型。',{'project_id':string}),
        tool('plugin_aesthetics','插件审美库：包体只读库与插件本地案例联合检索、原图、分析和明确反馈；reanalyze按明确source_id安排本地与包体新版重分析，保留旧分析与偏好，reanalysis_status查看回执；list/detail/recall不调用模型，recover仅恢复安装旁遗留媒体为偏好未知、未分析。不得把无元数据恢复说成原偏好恢复；不上传云库。',
             {'action':{'enum':['list','detail','recall','recover','reanalyze','reanalysis_status','reanalysis_resume','reanalysis_reconcile','reanalysis_inspect','reanalysis_commit_host','prepare_extraction','commit_extraction','feedback','like','dislike','delete','feature_choice','all_features','all_library']},'project_id':string,'query':string,'collection':string,'status':{'enum':['all','analyzed','not_analyzed']},'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':100},'ident':string,'text':string,'expected_revision':{'type':'integer','minimum':0},'source_id':string,'job_id':string,'analysis':obj,'inspection_sha256':string,'option_id':string,'choice':{'enum':['liked','disliked',None]},'expected_choice':{'enum':['liked','disliked',None]},'include_images':{'type':'boolean'}}),
        tool('plugin_model_texture','映造模型贴图：prepare冻结视图方案，queue_capture采集真实相机，inputs绑定外部重绘输入，accept_view核对原工具回执，queue_project遮罩回投，queue_bake保存原生工程与可选GLB。status只读；队列不代表执行完成，不调用模型或内部API，不重发未知请求。',{'action':{'enum':['prepare','status','queue_capture','inputs','accept_view','queue_project','queue_bake']},'project_id':string,'pack_id':string,'parameters':obj,'operation_id':string},('action','project_id','pack_id')),
        tool('plugin_desktop','丫鸭本地桌面设置，实时调整显示、大小、透明度、位置锁定与喂图；不调用模型。',
             {'action':{'enum':['read','update','reset_position']},'values':{'type':'object'},'expected_revision':{'type':'integer'}}),
        tool('plugin_storage','查看插件本地资料位置，或打开已登记的资料目录；无云库上传。',{'section':{'enum':['root','memory','aesthetics','projects']}}),
        tool('plugin_update','检查、安装或回退经过校验的映造插件运行时；保留本地资料，不终止在途任务。',{'action':{'enum':['check','install','rollback','status']}}),
        tool('plugin_memory','插件工作记忆：仅检索插件本地记忆库及真实工作回执；distill按原文提炼候选并保留来源，确认后再remember；原回执只读。明确记忆须有消息来源，修改/忘记须带版本，防重复与跨项目串写；不调用模型。',
             {'action':{'enum':['list','recall','browse','remember','update','forget','history','export','distill']},'project_id':string,'query':string,'offset':{'type':'integer','minimum':0},'work_offset':{'type':'integer','minimum':0},'all_projects':{'type':'boolean'},'ident':string,'text':string,'expected_revision':{'type':'integer','minimum':1},'source_message_id':string,'operation_id':string,'kind':{'enum':['fact','preference','project','procedure']},'pinned':{'type':'boolean'}}),
        tool('plugin_request','按需记录复杂任务需求核对与资料来源；普通问答不强制建档或展示提示词。生图提示词用plugin_external_step(action=prompt)绑定实际工具参数。audit仅核对已记录任务，不证明隐藏思维深度，不调用模型。',
             {'action':{'enum':['begin','optimize','evidence','get','audit']},'ident':string,'session_id':string,'turn_id':string,'agent_id':string,'requirement':string,'optimized_prompt':string,'research':obj,'category':{'enum':['project_rules','skills','source','memory','aesthetics','web']},'location':string,'finding':string,'query':string,'outcome':{'enum':['read','no_results','unavailable']}}),
        tool('plugin_workflow','默认制作准备与按阶段指导：catalog 列出方法，catalog 配合 query=方法 ID 读取对应指导；prepare 绑定适用指导。prepare 可用 use_library 主动检索审美参考；任务开始时立即在 Codex 内置浏览器打开 workbench.host_browser_handoff.url，复用同址可见标签；guide读取版本化模型/特效方法；audit_script生成待宿主执行的归属场景只读审计代码，生成不代表检查通过。创世纪独立能力用 action=studio 与 studio.op，宿主直出可完全跳过编排。研究按需，显式 required 才要求实际来源。visual_design 可选。design 在 plan 中传 intent、choices、preserve、avoid，可附 visual_design；不要混入 compose 字段。cancel 停止原流程后续步骤并保留回执。失败记录不放行制作；不调用模型。 使用受管组合计划时先 compose/start。plan.deliverables 每项必填 id、name，可选 reference_sha256、canvas、display_size、feedback、sequence、visual_brief、editable_canvas、local_only。visual_brief 可省略，填写时使用 subject、composition、light、lettering、constraints 和 regions，文本可用中文。分区填写 name、box、structure、finish、detail，至少各有一个 focal 和 quiet。修改指令填在 feedback。需要可编辑文字、截图或图层时启用 editable_canvas。只拼接、改字或换本地图时用 local_only=true，无需 host_tools。内部 API 的生图节点 claim 后绑定 yingzao.configured_image，再用 plugin_render 提交。start通过原编排器启动；advance推进真实回执、自审与局部返工；status只读当前计划和下一工序。',
             {'action':{'enum':['prepare','search','get','design','guide','audit_script','reference_read','reference_bind','reference_inspect','bind','compose','start','advance','status','cancel','catalog','diagnose','native_repair','optimize_delivery','animate','refine']},'reference':obj,'stage':{'enum':['reference','shape','topology','uv','materials','rig','animation','vfx','qa','export']},'collection':string,'texture_resolution':{'type':'integer','minimum':1,'maximum':16384},'plan':workflow_plan,'requirement':string,'kind':string,'project_id':string,'context_id':string,'query':string,'sources':{'type':'array','items':obj},'status':{'enum':['completed','no_results','unavailable','not_required']}}),
        tool('plugin_external_step','Codex外部工序：新视觉流程先keyframe美术通过再动画；review须visual_quality对照原图、显示尺寸及实际播放，get返回契约；reassess保留历史并撤销错误通过，reason说明原因。技术通过不等于美术通过，未通过不能select_delivery。生图前prompt提交当前Agent优化的绘图说明、实际target_tool及tool_arguments；原生生图执行prompt回执的host_image_dispatch.javascript，适配器自动回传；其他工具submit提供原request_id、tool_arguments及prompt_sha256，不以提示词展示代替实际传参。默认30分钟租约，长工具可预设lease_seconds并heartbeat续租（不是制作进度）。过期先get查看recovery_contract；reconcile按not_started/checkpoint/running提供原执行证据，不能虚构检查点。同一写入者的真实晚到产物可直接submit；不重复应用或模型调用。',
             {'project_id':string,'action':{'enum':['create','claim','prompt','heartbeat','progress','submit','reconcile','review','reassess','get']},'reason':string,'lease_seconds':{'type':'integer','minimum':120,'maximum':7200,'description':'原写入者的租约时长；默认1800，长工具调用前按真实耗时延长。'},'step_id':string,'optimized_prompt':string,'target_tool':string,'tool_arguments':obj,'asset_id':string,'target_profile':obj,'capabilities':{'type':'array','items':string},'owner':string,'scene_id':string,'session_id':string,'claim_token':string,'sequence':{'type':'integer'},'event':obj,'files':{'type':'array','items':obj},'tool_receipt':obj,'evidence':{'type':'object','properties':{'execution_state':{'enum':['not_started','checkpoint','running']},'operation_id':string,'observation':{'type':'string','description':'实际核对原工具、原请求和产物所见，不能照抄示例冒充检查。'},'outcome':{'enum':['not_sent']},'checkpoint_path':{'type':'string','description':'实际检查点文件的绝对路径，仅checkpoint模式使用。'},'checkpoint_sha256':{'type':'string','pattern':'^[a-f0-9]{64}$'},'tool_receipt':{'type':'object','properties':{'application':string,'operation_id':string,'request_id':string},'required':['application','operation_id','request_id']}},'required':['execution_state','operation_id','observation']},'candidate_id':string,'review':obj,'request_id':string},('project_id','action','step_id')),
        tool('plugin_select_delivery','显式选择当前修订已登记候选的实际交付文件，绑定SHA；不以最新时间选择。',{'project_id':string,'candidate_id':string,'file':string,'sha256':string,'format':string},('project_id','candidate_id','file','sha256')),
        tool('plugin_image_output','宿主生图适配器自动提交原图分块并绑定原工序。',dict(project_id=string, step_id=string,
            claim_token=string, request_id=string, offset={'type':'integer'}, data=string, final={'type':'boolean'},
            source_returned_at={'type':'number'}),
            ('project_id','step_id','claim_token','request_id','offset','data','final')),
        tool('plugin_tasks','列出原插件任务，不连接模型、不调用 API。',{}),
        tool('plugin_revise','将宿主 Agent 中明确的需求修改保存到原任务；需原 input_revision，拒绝修改在途或未知任务，不调用模型。',{'project_id':string,'requirement':string,'expected_revision':{'type':'integer','minimum':1}},('project_id','requirement','expected_revision')),
        tool('plugin_render','制作已准备的原任务。配置 API 生图用 background=true 提交独立节点，step_id 指定原节点工序。相同 request_id 读取原收据，未知请求先核对。',{'project_id':string,'request_id':string,'background':{'type':'boolean'},'step_id':string},('project_id','request_id')),
        tool('plugin_mozhou','墨舟完整界面嵌入与每书本地工作记忆子库，不启动形象；library读取本书子库，link关联本书制作，tasks读取关联任务。',{'action':{'enum':['library','panel','link','tasks','status','prepare_art','complete_art','connection']},'scope':string,'book_id':string,'title':string,'project_id':string,'query':string,'tool':string,'arguments':obj,'source':string,'model':string,'step_id':string,'claim_token':string,'files':{'type':'array','items':obj},'tool_receipt':obj}),
        tool('plugin_status','读取插件开关与并发设置，不读取密钥、不调用模型；插件入口无需connect。',{}),
        tool('plugin_configure','打开或关闭映造 API 插件。启用映造工作流、资产服务和桌面丫鸭；内部API另由独立开关控制。关闭不取消已接受任务，可用plugin_pause暂停。不会调用模型。',{'enabled':{'type':'boolean'}},('enabled',)),
        tool('plugin_workbench','查看原制作任务过程，须指定project_id。默认返回host_browser_handoff，Agent随即用宿主浏览器工具打开或复用准确地址，真实页面回执后报告可见；仅用户明确选择browser_target=system时启动系统浏览器。无任务不打开空工作台。settings=true仅进入独立插件API设置，密钥只在本机页面保存，不经聊天。不调用模型。',{'project_id':string,'settings':{'type':'boolean'},'browser_target':{'type':'string','enum':['host','system']}}),
        tool('plugin_create','按用户选择的路径制作。用户指定映造内部 API 时开启设置并使用 configured_api，受管图片组合使用 plugin_workflow compose/start；内部节点用 yingzao.configured_image 绑定 prompt 后由 plugin_render 派发，宿主节点由实际宿主工具派发。不需要生图时requires_image_generation=false。只有手动选择内部API或确证宿主缺少生图能力才检查内部服务；后者须提供settings.host_image_capability={capability:image_generation,status:unsupported,checked_tools:实际工具列表,observation:实际证据}，仅授权当前任务，不改默认开关。映造统一制作入口，无需connect：内部API关闭时仍登记工作流、审美与参考，交给当前宿主实际执行；开启且配置后才用内部服务。相同request_id只核对原回执，不重发未知请求。与plugin_workflow及plugin_external_step形成准备、执行、回写、自审全链路。',
             {'requirement':string,'request_id':string,'title':string,'style':string,'kind':{'enum':['auto','image','game_ui','web_ui','posters','animation','novel','models','vfx']},'settings':obj,'layout_design':obj,
              'reference_files':{'type':'array','maxItems':12,'items':{'type':'object','properties':{'path':string,'sha256':string,'role':{'type':'string','enum':list(ROLES)}},'required':['path','sha256','role'],'additionalProperties':False}},
              'max_calls':{'type':'integer','minimum':1},'max_images':{'type':'integer','minimum':1}},('requirement','request_id')),
        tool('plugin_task','读取插件原任务、产物、真实步骤和额度，不重发请求。',{'project_id':string},('project_id',)),
        tool('plugin_layout_export','导出已绑定布局与独立素材、线框、各状态拼装HTML及指纹清单；仅本地、不缩放、不调用模型，不代表游戏内已验收。',{'project_id':string},('project_id',)),
        tool('plugin_pause','暂停插件原项目；保留已派发返回与未知请求。',{'project_id':string},('project_id',)),
        tool('plugin_continue','从已确认设计继续原模型/特效任务，稳定request_id防重复；未确认或缺少适配器会明确阻塞。',{'project_id':string,'request_id':string},('project_id','request_id')),
        tool('settle_not_sent','只结清原宿主已确认从未派发且无产物的遗留步骤；不启动工作器、不领取或派发模型、不改额度。dry_run仅读取证据。',{'run_id':string,'job_id':string,'dry_run':{'type':'boolean'}},('run_id','job_id')),
        tool('visual_status','查询原command_id实际执行和展示回执，不重复创建命令；activate可在没有可见工作现场时唤回映造。',{'command_id':string,'wait_seconds':{'type':'number','minimum':0,'maximum':10},'activate':{'type':'boolean'}},('command_id',)),
        tool('next_workbench_request','领取丫丫会话或已优化的生图接力任务；可按request_id领取并最多等待30秒。生图接力须先通过workbench的begin_image_handoff登记，再实际生图并回写PNG。连接本身不自动唤醒宿主。',{'project_id':string,'request_id':string,'wait_seconds':{'type':'number','minimum':0,'maximum':30}}),
        tool('workbench','丫丫原生操作入口：state返回现场、长期记忆和操作目录。修改需已领取的request_id、claim_token及稳定operation_id；不执行任意代码。',{'action':string,'inputs':obj,'project_id':string,'request_id':string,'claim_token':string,'operation_id':string}),
        tool('complete_workbench_request','记录已领取界面请求的实际处理结果；生图接力完成必须提交实际 PNG 的 image_path。',
             {'request_id':string,'claim_token':string,'status':{'enum':['completed','needs_attention']},'summary':string,'run_id':string,'analysis':obj,'image_path':string},('request_id','claim_token','status','summary')),
        tool('visual_action','直接操作映造原生工作现场；返回shown才代表界面实际执行，queued表示尚未展示。',{'action':{'enum':['restore_design','preview_restoration','adopt_restoration','open_design','open_session','add_slice','select_slice','reconstruct','export_slices','show_project','show_result','show_step','show_assets']},'inputs':obj,'wait_seconds':{'type':'number','minimum':0,'maximum':10},'activate':{'type':'boolean'}},('action',)),
        tool('xiaoying','简便入口：一次connect后复用当前项目；切图/补图/导出与编辑器连接均写入映造，模型只走当前宿主。',
             {'action':{'enum':['start','next','begin','complete','status','import_image','slice','request_repair','apply_repair','export_slices','connect_editor','bind_slices','request_repair_batch','gimp_configure','gimp_status','gimp_submit','gimp_apply','apply_batch_donor','settle_not_sent','undo','redo','remove_slice','close_design']},'inputs':obj},('action',)),
        tool('prepare_editor_assets','从已声明设计与原返精确切出素材，保存原生像素、状态、控件矩形与RGBA校验；不调用模型。',
             {'designs':{'type':'array','items':obj},'atlases':{'type':'array','items':obj},'assets':{'type':'array','items':obj}},('designs','atlases','assets')),
        tool('prepare_editor_page','使用MuUi v3文档与已保存素材包创建可编辑TXT、C#入口和公共素材；不覆盖游戏原页面。',
             {'asset_directory':string,'document':obj,'design_id':string,'reference_region':{'type':'array','items':{'type':'integer'}}},('asset_directory','document')),
        tool('check_editor_page','实际调用编辑器转换器与游戏渲染器，按源图像素和控件矩形检查；未通过差分不称一比一。',
             {'handoff_directory':string,'open_editor':{'type':'boolean'}},('handoff_directory',)),
        tool('connect' , '先发现实际宿主工具再声明能力（Codex可加载$imagegen）；未开始生产时允许补充imagegen，已有执行保持冻结；默认不加载软件API设置，用户明确要求时可用start_project传backend=configured_api改用软件服务。', {'capabilities': {'type':'array','items':{'enum':['text','vision','imagegen','search']}},'host':obj,'models':obj,'output_roots':{'type':'array','items':string},'visualization':{'enum':['auto','required','off']}}, ('capabilities',)),
        tool('report_activity','实际开始搜索或绘制前报告状态；结束后提交真实证据。不等于派发模型，超时显示等待核对。',{'activity_id':string,'project_id':string,'kind':{'enum':['draw','search','work']},'status':{'enum':['prepare','running','completed','failed']},'message':string,'evidence':obj},('activity_id','project_id','kind','status','message')),
        tool('start_project', '启动映造生产状态机；非阻塞。默认由宿主执行领取到的单步模型作业；显式传 backend=configured_api 时改用映造已配置的软件服务（内部API）出图。',
             {'requirement':string,'project_id':string,'title':string,'style':string,'settings':obj,
              'aesthetic_direction':obj,
              'design_input':obj,
              'assets':{'type':'array','items':obj},'references':{'type':'array','items':obj},
              'max_calls':{'type':'integer','minimum':1,'maximum':100},'max_images':{'type':'integer','minimum':1,'maximum':32},
              'idempotency_key':string,
              'backend':{'enum':['host_session','configured_api']},
              'workflow_kind':{'enum':['image','game_ui','posters','animation','novel','models','vfx']}}),
        tool('get_configured_project','核对软件服务原任务、原返与额度，不派发、不重试。',{'project_id':string},('project_id',)),
        tool('set_project_brief','保存用户明确的需求修订；沿用原run与额度，派发中不能修改，不调用模型。',{'run_id':string,'requirement':string,'title':string,'style':string},('run_id','requirement')),
        tool('set_project_targets','保存明确的整体设计画布design_size和完整清单数expected_asset_count；保持原run和额度，派发中不能修改。',
             {'run_id':string,'targets':obj},('run_id','targets')),
        tool('append_asset_matrix','在原项目展开主题、主体、状态、稀有度素材矩阵；最多256件，幂等保存，不调用模型。',
             {'run_id':string,'matrix':{'type':'object'}},('run_id','matrix')),
        tool('set_quality_policy','设置初选候选数，使用原有每件图片预算，不增加额度，不调用模型。',
             {'run_id':string,'candidate_count':{'type':'integer','minimum':1,'maximum':4}},('run_id','candidate_count')),
        tool('append_assets','补齐原项目的剩余清单；原素材、版本和额度保留，不调用模型，不覆盖已有条目。',
             {'run_id':string,'assets':{'type':'array','items':obj,'minItems':1,'maxItems':256}},('run_id','assets')),
        tool('set_reference_role','按用户明确意图设置参考图用途；修正参考与待修改底图的区别，不调用模型。',
             {'run_id':string,'attachment_id':string,'role':{'enum':['target','layout','style','identity','reference']}},('run_id','attachment_id','role')),
        tool('adopt_run','使用恢复令牌接管已关闭或确已退出的原连接；不重发任何模型请求。',
             {'run_id':string,'recovery_token':string},('run_id','recovery_token')),
        tool('resume_project','继续原run与额度。已保存产物复用；结果未知时只提示核对、不重新请求。',
             {'run_id':string},('run_id',)),
        tool('review_set','明确请求检查当前整套风格/视角/状态一致性；模型建议不等于人工接受。',
             {'run_id':string},('run_id',)),
        tool('list_projects','列出当前workspace内共享项目，不读取API设置。',{}),
        tool('create_project','先保存项目再选择设计图；不启动模型或生图。',
             {'requirement':string,'title':string,'style':string,'settings':obj,'aesthetic_direction':obj}),
        tool('import_design_inputs','导入host-inbox中的图片/文件夹为设计候选；不自动选终稿，不调用模型。',
             {'project_id':string,'paths':{'type':'array','items':string},'run_id':string},('project_id','paths')),
        tool('set_design_input','明确选整体设计初稿(先修改)或终稿(直接采用后继续单件素材)。',
             {'project_id':string,'candidate_id':string,'stage':{'enum':['initial','final']},'run_id':string},('project_id','candidate_id','stage')),
        tool('clear_design_input','清除设计图设定并恢复原流程；原图与候选历史保留。',
             {'project_id':string,'run_id':string},('project_id',)),
        tool('revise_asset','保存素材的明确修改，不请求模型或改人工接受。',
             {'run_id':string,'asset_id':string,'changes':obj},('run_id','asset_id','changes')),
        tool('run_asset','明确要求重做所选素材，沿用原执行和额度；会产生新的模型步骤。',
             {'run_id':string,'asset_id':string},('run_id','asset_id')),
        tool('set_aesthetic_direction','保存设计方向、色彩角色等说明；不出图、不人工接受。',
             {'run_id':string,'profile':{'enum':['preserve','game_ui','game_asset','illustration']},'notes':string,'brief':obj},('run_id','profile')),
        tool('review_aesthetics','显式请求当前真实候选的独立审美复核；不改变硬检查、当前版本或人工接受。',
             {'run_id':string,'asset_id':string},('run_id','asset_id')),
        tool('set_region_edit','绑定底图及原图像素矩形；后续结果经本机合成保留选区外RGBA像素。',
             {'run_id':string,'asset_id':string,'selection':obj,'source_version_id':string,'attachment_id':string},('run_id','asset_id','selection')),
        tool('clear_region_edit','显式清除局部范围；后续不再承诺原图选区外像素保留。',
             {'run_id':string,'asset_id':string},('run_id','asset_id')),
        tool('next_model_job', '原子领取一步；重复查询不重复派发。', {'run_id':string,'lease_seconds':{'type':'integer','minimum':15,'maximum':1800}}, ('run_id',)),
        tool('next_model_jobs', '在同一连接下批量领取多个项目的作业，每个项目保持原有顺序，结果未知的项目等待核对。',
             {'run_ids':{'type':'array','items':string,'minItems':1,'uniqueItems':True},
              'max_active':{'type':'integer','minimum':1,'description':'仅在调用方主动指定时限制同时领取数。默认不限。'},
              'lease_seconds':{'type':'integer','minimum':15,'maximum':1800}}, ('run_ids',)),
        tool('mark_dispatched', '实际调用宿主模型或内置工具之前记录派发；之后未知不得重发。', {'job_id':string,'lease':string}, ('job_id','lease')),
        tool('extend_lease','长任务等待中可续租；过期或未知不会重新激活，更不会重新派发。',
             {'job_id':string,'lease':string,'lease_seconds':{'type':'integer','minimum':15,'maximum':1800}},('job_id','lease')),
        tool('complete_model_job', '提交实际完成的文字/图片/资料，原子保存且幂等。',
             {'job_id':string,'lease':string,'text':string,'image_path':string,'facts':string,
              'sources':{'type':'array','items':obj},'usage':obj,'provenance':obj,'claim_next':{'type':'boolean'},'wait_seconds':{'type':'number','minimum':0,'maximum':30}}, ('job_id','lease')),
        tool('report_model_failure', '报告未发送、明确拒绝或结果未知；保留任务与产物。',
             {'job_id':string,'lease':string,'outcome':{'enum':['not_sent','rejected','unknown']},'message':string,'failure':obj}, ('job_id','lease','outcome','message')),
        tool('get_project', '读取真实执行、素材版本和模型作业状态。', {'run_id':string}, ('run_id',)),
        tool('pause_project', '完成当前步骤后暂停；已发请求继续保存。', {'run_id':string}, ('run_id',)),
        tool('reconcile', '只读核对中断结果；外部连接需恢复令牌，不重发模型请求。', {'run_id':string,'recovery_token':string}, ('run_id',)),
        tool('export', '导出已人工确认且通过共享交付闸门的素材包。', {'run_id':string,'output_directory':string}, ('run_id','output_directory')),
        tool('open_project_panel','打开当前项目全过程看板；内嵌MCP App或本机浏览器，非仅成品预览。',
             {'project_id':string,'run_id':string,'open_browser':{'type':'boolean'}},('project_id',)),
        tool('get_panel_state','读取脱敏看板状态与小缩略图，不调用模型。',{'project_id':string,'run_id':string},('project_id',)),
        tool('desktop_mascot','用户从看板点击显示或隐藏本机 Windows 桌面映造。只跟随当前项目的已保存状态，不启动制作。',
             {'project_id':string,'run_id':string,'visible':{'type':'boolean'}},('project_id','visible')),
        tool('get_panel_image','按本项目已记录图片编号读取预览；不接受任意路径。',
             {'project_id':string,'kind':{'enum':['asset','design','design_input','attachment']},'version_id':string,
              'max_edge':{'type':'integer','minimum':1,'maximum':8192}},('project_id','kind','version_id')),
        tool('pause_panel_project','从看板明确暂停后续步骤；已派发结果继续保存。',{'project_id':string},('project_id',)),
        tool('panel_upload_begin','用户选择设计图后开始本地分块导入；不出图或选终稿。',
             {'project_id':string,'filename':string,'size':{'type':'integer','minimum':1,'maximum':41943040}},('project_id','filename','size')),
        tool('panel_upload_chunk','保存用户文件的一块；严格偏移与重复校验。',
             {'project_id':string,'upload_id':string,'offset':{'type':'integer','minimum':0},'data_b64':string},('project_id','upload_id','offset','data_b64')),
        tool('panel_upload_finish','核对完整设计图后存为候选；不自动采用或请求模型。',
             {'project_id':string,'upload_id':string},('project_id','upload_id')),
        tool('panel_accept_asset','用户在看板明确接受刚查看的当前版本，需版本ID与内容hash一致；不由模型自动批准。',
             {'project_id':string,'asset_id':string,'version_id':string,'sha256':string},('project_id','asset_id','version_id','sha256')),
        tool('panel_export_project','用户选择设计图文件夹、设计参考PNG或原素材包后导出；不生图。',
             {'project_id':string,'format':{'enum':['assets','design_folder','design_png']},'design_version_id':string},('project_id','format')),
        tool('panel_open_export','用户明确点击打开本项目已记录导出目录或文件。',{'project_id':string,'export_id':string},('project_id','export_id')),
        tool('panel_set_layout_preset','明确勾选MU默认1280×720方向；现有页画布与原位槽位另行选择。',
             {'project_id':string,'enabled':{'type':'boolean'},'design_fit_policy':{'enum':['none','contain']}},('project_id','enabled')),
        tool('panel_bind_layout_canvas','明确选择默认画布或现有保存页参考；不缩放或改写源布局。',
             {'project_id':string,'page_id':{'type':['string','null']}},('project_id',)),
        tool('panel_bind_layout_asset','明确绑定资源原生像素、原坐标与锚点；仅contain明确允许另存适配。',
             {'project_id':string,'asset_id':string,'slot_id':string,'fit_policy':{'enum':['none','contain']}},('project_id','asset_id','slot_id'))]
    from api_plugin_review import schemas as plugin_review_schemas
    descriptions={'plugin_review_state':'读取当前聊天审查清单、产物指纹与原图入口；不调用模型、不改变人工批准。',
                  'plugin_review':'当前Agent检查实际产物后逐件提交带证据判断；绑定版本与需求，防重复，不调用内部API或伪造人工批准。'}
    result.extend(dict(name=name,description=descriptions[name],inputSchema=schema) for name,schema in plugin_review_schemas().items())
    from api_plugin_review import schemas as review_schemas
    for name,base in [('plugin_design_review_state','plugin_review_state'),('plugin_design_review','plugin_review')]:
        schema=review_schemas()[base]
        result.append(dict(name=name,description='AI中间设计自审：绑定真实设计和参考证据，通过后自动继续原制作；不请求中间人工批准，最终人工验收另行进行。',inputSchema=schema))
    for row in result:
        labels={'plugin_create':'登记制作任务','plugin_task':'读取真实进度','plugin_external_step':'外部工序与恢复','plugin_aesthetics':'审美库与原图参考','plugin_memory':'本地工作记忆','plugin_update':'插件更新与回退'}
        if row['name'] in labels:row['title']='映造 · '+labels[row['name']]
        if row['name']=='plugin_request':row['title']='映造正在使用中 · 需求与检索核验'
        if row['name']=='plugin_workflow':
            row['title']='映造正在使用中 · 工作流与审美检索'
            row['inputSchema']['properties']['reference'] = reference
            from genesis_studio import schema
            props=row['inputSchema']['properties']
            props['action']['enum'].extend(['reference_remove','studio'])
            props['studio']=schema()
            props['use_library']=dict(type='boolean',description='仅 prepare 可选。明确需要借鉴旧审美案例时开启；默认关闭，不自动采用。')
            props['research']=dict(type='string',enum=['auto','required'],description='prepare 可选，用户明示联网或需要核查时选 required。')
            row['description'] += (' 可先 plugin_create 建立任务，再用其 workflow_context_id 按需完成 search、reference_read、reference_bind 和 design。'
                                   'reference_read 返回可续填的 bind_template。reference_read/reference_bind 可用 sources 逐项处理。'
                                   'reference_remove 只移除待绑定记录，reference={reference_id}。')
        if row['name']=='plugin_external_step':
            row['inputSchema']['properties']['dispatch_now'] = {'type':'boolean','description':'已授权的内部生图节点，保存 prompt 后立即后台派发。'}
            row['description'] += (' 内部 API 的组合生图节点 claim 只需项目、步骤和 owner，默认使用本项目本作品场景。'
                                   'prompt 可省略唯一已声明的 target_tool，默认填入本节点已绑定的参考图。'
                                   '派发前用 get 的 dispatch_preview 核对实际服务域名及外传参考列表。现有授权未覆盖的素材或接收端，先确认或改用有授权的输入。'
                                   '任一生图提交被宿主自动审核拒绝后停止同批剩余发送，保留回执并继续不依赖它的工作。'
                                   'quality 默认沿用服务设置。若派发回执明确为未发送，可在原节点修正后带新 request_id 提交。')
        if row['name']=='plugin_use_internal_api':row['title']='使用映造内部 API'
        if row['name']=='plugin_open':row['title']='打开映造设置'
        if row['name']=='plugin_workbench':row['title']='打开映造制作工作台'
        if row['name'] in ('plugin_settings_api','plugin_settings_memory','plugin_settings_aesthetics','plugin_settings_storage','plugin_settings_workflows'):
            pane=row['name'].removeprefix('plugin_settings_')
            row['_meta']={'ui':{'visibility':['app']}}
            row['title']={'api':'连接、加密密钥与 3D 服务','memory':'工作记忆','aesthetics':'审美库','storage':'本地资料与更新','workflows':'工作流库'}[pane]
        if row['name'] in ('plugin_api_preferences','plugin_settings_open','plugin_settings_reset_desktop','plugin_settings_connection'):row['_meta']={'ui':{'visibility':['app']}}
        if row['name'] in ('plugin_settings_read','plugin_settings_update'):
            row['_meta']={'ui':{'visibility':['app']}}
            row['outputSchema']={'type':'object','properties':{'values':{'type':'object'}},'required':['values']}
            if row['name']=='plugin_settings_read':
                row['annotations']={'readOnlyHint':True}
                row['outputSchema']['properties'].update(schema={'type':'object'},layout={'type':'array','items':{'type':'object'}})
                row['outputSchema']['required'].append('schema')
        if row['name']=='open_project_panel':row['_meta']={'ui':{'resourceUri':'ui://yingzao/production-panel.html'}}
        if row['name'] in ('get_panel_state','get_panel_image','pause_panel_project','desktop_mascot') or row['name'].startswith('panel_'):
            row.setdefault('_meta',{})['ui']={'visibility':['app']}
        if row['name'] in ('get_project','get_panel_state','get_panel_image','list_projects','reconcile'):
            row['annotations']={'readOnlyHint':True}
    return [r for r in result if not plugin_mode or r['name'].startswith('plugin_') or r['name'] in ('get_panel_state','get_panel_image')]


def panel_resources():
    return [{'uri':'ui://yingzao/production-panel.html','name':'映造生产过程看板',
             'mimeType':'text/html;profile=mcp-app','description':'需求、设计输入、阶段、版本、检查及暂停；不后台调用宿主模型。'}]


def read_panel_resource(uri):
    if uri!='ui://yingzao/production-panel.html':raise ValueError('未知看板资源。')
    path=Path(__file__).with_name('production_panel.html')
    html=path.read_text(encoding='utf-8')
    return {'contents':[{'uri':uri,'mimeType':'text/html;profile=mcp-app','text':html,
        '_meta':{'ui':{'csp':{'connectDomains':[],'resourceDomains':[],'frameDomains':[]},'prefersBorder':True}}}]}


def run(data_root=None,*,plugin_mode=False):
    from builtin_mcp import streams
    bridge = ProductionBridge(data_root or default_data_root())
    bridge._persistent_ui=plugin_mode
    if plugin_mode:
        from api_plugin import initialize
        from configured_mcp import _app
        app=_app(bridge);app._plugin_live=True;initialize(app)
        from plugin_desktop import ensure
        ensure(bridge.data_root)
    from process_lifetime import Lifetime
    # The API plugin belongs to its MCP host, independently of desktop windows.
    lifetime=Lifetime(bridge.data_root,'api-plugin-mcp' if plugin_mode else 'production-mcp')
    reader, writer = streams()
    catalog = {tool['name']: tool for tool in tools(plugin_mode=plugin_mode)}
    initialized = False
    try:
        for raw in lifetime.lines(reader,2 * 1024 * 1024 + 1):
            if len(raw) > 2 * 1024 * 1024: return 1
            request_id = None
            try:
                request = json.loads(raw); request_id = request.get('id')
                if request.get('jsonrpc') != '2.0': raise ValueError('无效JSON-RPC。')
                method = request.get('method'); params = request.get('params', {})
                if method == 'server/discover':
                    raise NotImplementedError('Use the supported initialize handshake (through 2025-11-25).')
                elif method == 'initialize':
                    protocol = params.get('protocolVersion')
                    if protocol not in PROTOCOLS: protocol = PROTOCOLS[-1]
                    from runtime_identity import VERSION
                    result = {'protocolVersion':protocol,'capabilities':{'tools':{}},
                              'serverInfo':{'name':'yingzao-production','version':VERSION},'instructions':__import__('api_plugin').GUIDANCE if plugin_mode else __import__('host_capabilities').GUIDANCE}
                    bridge.client_info={k:v for k,v in params.get('clientInfo',{}).items() if k in ('name','version') and isinstance(v,str)}
                    initialized = True
                    bridge.supports_ui=bool(params.get('capabilities',{}).get('extensions',{}).get('io.modelcontextprotocol/ui'))
                    result['capabilities']['resources']={}
                    if plugin_mode:
                        result['capabilities']['experimental']={'openai/settings':{'readTool':'plugin_settings_read','updateTool':'plugin_settings_update'}}
                        result['capabilities']['extensions']=copy.deepcopy(result['capabilities']['experimental'])
                elif method.startswith('notifications/'):
                    continue
                elif method == 'ping': result = {}
                elif not initialized: raise ValueError('请先初始化MCP。')
                elif method == 'tools/list': result = {'tools':list(catalog.values())}
                elif method == 'resources/list':result={'resources':panel_resources()}
                elif method == 'resources/templates/list':result={'resourceTemplates':[]}
                elif method == 'resources/read':result=read_panel_resource(params.get('uri'))
                elif method == 'tools/call':
                    name = params.get('name'); args = params.get('arguments', {})
                    if name not in catalog or not isinstance(args, dict): raise ValueError('未知工具或参数。')
                    schema = catalog[name]['inputSchema']
                    if set(args) - set(schema['properties']) or not set(schema['required']) <= set(args):
                        raise ValueError('工具参数不符合公开契约。')
                    try:
                        from workflow_visual import record,LABELS
                        tracked=name in LABELS
                        operation_id=record(bridge.data_root,name,'running','正在'+LABELS[name]) if tracked else None
                        value = getattr(bridge, name)(**args)
                        from visual_sync import after_call
                        visual=after_call(bridge,name,args,value)
                        if visual and isinstance(value,dict):value['visual_operations']=visual
                        if tracked:
                            state='dispatched' if name=='mark_dispatched' or name=='xiaoying' and args.get('action')=='begin' else 'needs_correction' if isinstance(value,dict) and (value.get('status')=='needs_correction' or value.get('local_apply',{}).get('status')=='failed') else 'completed'
                            summary='已派发，等待宿主实际返回' if name=='mark_dispatched' else LABELS[name]+('仍有差异，待修正' if state=='needs_correction' else '已保存实际记录')
                            record(bridge.data_root,name,state,summary,evidence={'result':value.get('render') or value.get('image_path') if isinstance(value,dict) else None},operation_id=operation_id)
                        inspection=value.pop('inspection_image',None) if name in ('plugin_aesthetics','plugin_workflow') and isinstance(value,dict) else None
                        images = []
                        if name == 'plugin_workflow' and args.get('action') == 'reference_read':
                            for item in value.get('results', []):
                                image = item.pop('inspection_image', None)
                                if image:
                                    images.append({'type':'text','text':f"参考 sources[{item['index']}]"})
                                    images.append(image)
                        result = {'content':[{'type':'text','text':json.dumps(value,ensure_ascii=False)}], 'structuredContent':value}
                        if inspection:result['content'].append(inspection)
                        result['content'].extend(images)
                        if name=='next_workbench_request' and value.get('kind')=='image_handoff' and value.get('status')=='claimed':
                            from image_handoff import agent_content
                            result['content']=agent_content(value)
                        elif name=='next_workbench_request' and value.get('kind')=='design' and value.get('status')=='claimed':
                            from image_handoff import reference_content
                            result['content'].extend(reference_content(value['inputs'].get('references',[])[:4]))
                    except Exception as exc:
                        if locals().get('operation_id'):
                            record(bridge.data_root,name,'failed',str(exc)[:400],operation_id=operation_id)
                        result = {'isError':True,'content':[{'type':'text','text':str(exc)[:1200]}]}
                else: raise NotImplementedError('不支持该MCP方法。')
                reply = {'jsonrpc':'2.0','id':request_id,'result':result}
            except Exception as exc:
                reply = {'jsonrpc':'2.0','id':request_id,'error':{'code':-32601 if isinstance(exc,NotImplementedError) else -32602,'message':str(exc)[:1000]}}
            if request_id is not None:
                writer.write((json.dumps(reply,ensure_ascii=False)+'\n').encode('utf-8')); writer.flush()
    finally:
        try:bridge.close()
        finally:lifetime.close()
    return 0
