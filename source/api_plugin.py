"""Local API plugin controls. Enabling never probes a provider or exposes keys."""
import hashlib
import time
import uuid
from pathlib import Path


GUIDANCE = ('Codex 内受管任务和创世纪自由创作开始时，收到 workbench.host_browser_handoff 就优先调用 codex_app.open_in_codex，以 target.type=browser 和准确 url 打开右侧栏（queued 只代表排队），或用 Codex 内置浏览器复用同址可见页，不用系统浏览器；不能用自制HTML代替工作台。内部API关闭也须展示，缺浏览器工具如实记录，不阻塞制作。新视觉流程先完整关键画面与原参考对照通过，再拆层和动画；最终review须visual_quality，原图品质、构图、融合、材质、显示尺寸和真实播放分别判断；任何退步不得交付。' + __import__('agent_request').POLICY+'已授权任务须持续执行到最终交付：plugin_create后持续核对plugin_task真实进度，中间由AI进行设计、自审、修正和继续，不停下来等人工；只将最终产物交给用户审查。模型或特效设计就绪使用plugin_design_review_state与plugin_design_review，通过后自动继续，不能伪造人工批准。个人喂图、记忆和素材只存插件本地目录，包体审美库只读，按需主动检索，不使用Cloudflare云库。生图或编辑可直接使用宿主，无需先调用任何映造工具；用户明确指定其他工具时遵从用户选择。内部API默认关闭，关闭不影响宿主Agent正常制作、参考识别、检索或代码工作。优先用宿主实际工具；能力按实际可调用的生图/编辑工具判断，不能因语言模型只输出文字就判定宿主没有生图能力；只有手动选择内部API，或确证宿主缺少本次生图能力时，才检查已授权的内部生图服务。不能把超时、登录问题或未知结果说成宿主缺少能力，也不能因API未配置停下无关工作。创世纪默认允许宿主原生直出和任意已授权工具，不强制平台工作流、搜索、审美、风格提示、诊断、精修或压缩。plugin_workflow(action=studio,studio={op:inspect})按需查看独立能力。用户明确要求联网时须实际查证。内部服务、精确保护及已受管任务仍核对授权和回执。Codex统一管理外部应用，映造不另建应用Agent。'
            '映造 API 插件：选择受管路线时先查 plugin_status，再用 '
            'plugin_create，稳定 request_id 防重复。受管宿主生图使用prompt回执的host_image_dispatch.javascript，自动执行、登记进度与保存原图。收到workbench.host_browser_handoff后，当前Agent优先使用实际可用的宿主浏览器工具选择同址页面或创建可见页面；没有对应工具时如实报告并保留地址，不冒称已打开，不因此阻塞制作。独立插件自动打开制作任务专属页面；打开请求与页面已连接分别核验。API 在本机插件设置配置，'
            '不在聊天传密钥。关闭后不创建新插件任务；已接受任务继续，需停止时另行暂停。'
            '查原任务用 plugin_task，不重发未知请求、不自动换服务。模型/特效依赖实际适配器，'
            '设计图不是模型或动画。宿主能力无需伪报，插件不需要 connect。'
            '工作记忆在映造完整设置页展示，用 plugin_memory 检索本地记忆与真实工作回执。'
            '审美库在插件设置展示，用 plugin_aesthetics 检索应用原库；真实已分析案例才用于制作指导。'
            '含本地参考的内部生图先绑定 prompt，再用工序 get 的 dispatch_preview 核对实际接收服务和参考清单；'
            '仅在接收端和素材都已有明确授权时派发。同批任一送模被宿主自动审核拒绝，立即停止该批后续发送，保留原回执并继续独立工作。'
            '设置、开关、记忆与纯讨论不打开工作台；实际任务开始才打开，工作台只展示制作过程。')


def initialize(app, enabled=True):
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS api_plugin_state '
                   '(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL,updated REAL NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS api_plugin_options(key TEXT PRIMARY KEY,value INTEGER NOT NULL,updated REAL NOT NULL)')
        db.execute('INSERT OR IGNORE INTO api_plugin_state(id,enabled,updated) VALUES(1,?,?)', (int(enabled), time.time()))


def status(app):
    # Reading the switch does not decrypt credentials, list models or call APIs.
    with app.connection() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='api_plugin_state'").fetchone()
        row = db.execute('SELECT enabled,updated FROM api_plugin_state WHERE id=1').fetchone() if exists else None
    internal=False
    if exists:
        with app.connection() as db:
            options=db.execute("SELECT 1 FROM sqlite_master WHERE name='api_plugin_options'").fetchone()
            saved=db.execute("SELECT value FROM api_plugin_options WHERE key='use_internal_api'").fetchone() if options else None
            internal=bool(saved[0]) if saved else False
    from image_concurrency import settings
    with app.store.connect() as db:
        image_limit=settings(db)
    from workflow_admission import snapshot
    return dict(runtime_version=__import__('runtime_identity').VERSION,runtime_protocol=__import__('runtime_identity').PROTOCOL,use_internal_api=internal,enabled=bool(row and row[0]), updated_at=row[1] if row else None,
                backend='configured_api' if internal else 'host_session',backend_scope='image_generation_when_required',host_work_unrestricted=True,workflow_owner='yingzao', scheduler=snapshot(app), image_concurrency=image_limit, credentials_loaded=False,
                storage=dict(data_root=str(Path(app.root).resolve()),
                             projects=str(Path(app.root).resolve()/'projects')),
                in_flight_policy='accepted_tasks_continue', automatic_retry=False,
                configuration='local_plugin_settings', instructions=GUIDANCE)


def configure(app, enabled):
    if type(enabled) is not bool:
        raise ValueError('enabled 须为布尔值。')
    initialize(app, False)
    if __import__('os').environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':
        from mozhou_gateway import resume,stop
        (resume if enabled else stop)()
    with app.connection() as db:
        db.execute('UPDATE api_plugin_state SET enabled=?,updated=? WHERE id=1', (int(enabled), time.time()))
    if enabled and getattr(app,'_plugin_live',False):
        from plugin_desktop import ensure
        ensure(app.root)
    return status(app)


def configure_internal_api(app,value):
    if type(value) is not bool:raise ValueError('use_internal_api须为布尔值。')
    initialize(app,False)
    with app.connection() as db:db.execute("INSERT INTO api_plugin_options VALUES('use_internal_api',?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated=excluded.updated",(int(value),time.time()))
    return status(app)


def require_internal_api(app):
    if not status(app)['use_internal_api']:raise ValueError('映造内部API已关闭；未调用模型，也不会自动换用其他付费服务。')


def use_internal_api(bridge):
    from configured_mcp import _app
    from configured_production import readiness
    app=_app(bridge)
    configure_internal_api(app,True)
    ready=readiness(app,require_review=False)
    result=dict(status='ready' if ready['configured_ready'] else 'configuration_required',
                configured_ready=ready['configured_ready'],dispatched=False,model_calls=0,
                message='已选择映造内部 API；尚未调用模型。' if ready['configured_ready'] else '请先在本机配置映造内部 API。')
    if not ready['configured_ready']:
        result['configuration']=workbench(bridge,settings=True,open_browser=False)
    return result


def open_plugin(bridge,project_id=None,open_browser=True):
    from configured_mcp import _app
    from plugin_memory import operate
    from plugin_settings_views import open_view
    from plugin_runtime import launch_browser
    memory=operate(_app(bridge),project_id=project_id)
    result=open_view(bridge,'memory' if project_id else 'settings')
    if project_id:
        from urllib.parse import urlencode
        base=result['local_plugin_url'].split('#',1)[0]
        result['local_plugin_url']=base+'?'+urlencode({'project':project_id})+'#memory'
    if open_browser:
        launch=launch_browser(result['local_plugin_url'])
        result.update(browser_launch_accepted=launch['accepted'],browser_launch_pending=launch['pending'])
    return dict(result,plugin=status(_app(bridge)),memory=memory)


def workbench(bridge, project_id=None, settings=False, open_browser=True, follow=False):
    """One loopback workbench per connection, with actual frontend heartbeat."""
    if __import__('os').environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':open_browser=False
    if type(settings) is not bool or type(open_browser) is not bool or type(follow) is not bool:
        raise ValueError('工作台选项须为布尔值。')
    if open_browser and not settings and not project_id:
        return dict(url=None,project_id=None,browser_launch_accepted=False,frontend_seen=False,
                    display_status='no_task',message='没有指定制作任务；未打开工作台。API 与记忆请用 plugin_open。')
    from configured_mcp import _app
    from workbench_core import Workbench
    from workbench_server import WorkbenchServer
    app = _app(bridge)
    from plugin_runtime import discover, publish, StartupLock, start_reusable_server
    with bridge.guard:
        if bridge.is_closed:
            raise ValueError('插件连接已关闭。')
        app.interactive_workbench=True
        if project_id:
            bridge.store.get(project_id)
            Workbench.select(app, project_id=project_id, session_id=None, asset_id=None, view='project')
        if __import__('os').environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':
            server=getattr(bridge,'_api_workbench',None)
            if server is None or server.closed.is_set():
                server=WorkbenchServer(bridge.data_root,core=app,background_services=False,plugin_mode=True,automatic_analysis=True).start()
                bridge._api_workbench=server
            endpoint=dict(url=server.url,frontend_seen=server.frontend_seen())
        elif getattr(bridge,'_persistent_ui',False):
            from plugin_runtime import open_ui
            endpoint=open_ui(bridge.data_root,browser=False)
        else:
          with StartupLock(bridge.data_root):
            endpoint=discover(bridge.data_root)
            if endpoint is None:
                server=start_reusable_server(bridge.data_root,WorkbenchServer,core=app,background_services=False,plugin_mode=True,automatic_analysis=True)
                bridge._api_workbench=server
                endpoint=publish(server,bridge.data_root)
        base=endpoint['url']
        url=base+('plugin.html#api' if settings else 'workbench.html')
        if project_id and not settings:url+='?project='+project_id
        if follow and project_id and not settings:url+='&follow=1'
        opened=False
        pending=False
        if open_browser:
            from plugin_runtime import launch_browser
            launch=launch_browser(url);opened=launch['accepted'];pending=launch['pending']
        visible=bool(endpoint.get('frontend_seen'))
        return dict(url=url,project_id=project_id,server_ready=True,project_visible=project_id in endpoint.get('visible_projects',[]),
                    browser_launch_accepted=opened,browser_launch_pending=pending,frontend_seen=visible,
                    display_status='frontend_connected' if visible else 'awaiting_frontend',
                    message='工作台已启动；展示以页面回执为准，未伪报可见。')


def task_presentation(bridge,project_id,browser_target='host'):
    if browser_target not in ('host','system'):raise ValueError('browser_target须为host或system。')
    if not project_id:return dict(url=None,project_id=None,browser_launch_accepted=False,frontend_seen=False,display_status='no_task',message='没有指定制作任务，未打开空工作台。')
    display=workbench(bridge,project_id,open_browser=browser_target=='system',follow=True)
    # 浏览器曾经访问过其他项目，或仅有过期记录，都不能证明当前项目已打开。
    live=bool(display.get('project_visible'))
    if project_id and browser_target=='host' and display.get('url'):
        display['host_browser_handoff']=dict(target='agent_browser',url=display['url'],
            browser='iab',visible=True,codex_panel=dict(placement='right',target=dict(type='browser',url=display['url'])),action='reuse_same_url_or_open_visible_tab',status='frontend_connected' if live else 'awaiting_host_browser',
            instruction='先复用精确同址的 Codex 内置标签。如未打开，优先用 codex_app.open_in_codex 传 codex_panel 的参数；排队不等于已展示。没有该工具时用 iab 创建可见标签。不要调用外部浏览器。实际读取页面或连接回执后才能报告已打开。若工具不可用，保留地址并继续制作；不擅自启动系统浏览器。')
    # A generic page heartbeat is not evidence that this project's page opened.
    previous=bridge.store.get(project_id).get('workbench_presentation',{})
    connected=live
    presentation=dict(project_id=project_id,url=display.get('url'),status='frontend_connected' if connected else 'awaiting_host_browser',
        next_action='none' if connected else 'open_exact_workbench_url_in_host_browser',internal_api_required=False,
        blocks_production=False,verification='project_page_heartbeat' if connected else 'no_project_page_acknowledgement')
    if previous!=presentation:bridge.store.change(project_id,lambda p:p.update(workbench_presentation=presentation))
    display['presentation']=presentation
    return display


def show_task(bridge, project_id):
    client_name = getattr(bridge, 'client_info', {}).get('name', '').casefold()
    if 'codex' in client_name:
        return task_presentation(bridge, project_id, browser_target='host')
    image_task = bridge.store.get(project_id).get('api_plugin', {}).get('kind') in ('image','posters','novel','game_ui')
    if image_task and getattr(bridge, '_persistent_ui', False) and __import__('os').environ.get('YINGZAO_EMBEDDED_HOST') != 'mozhou':
        display = workbench(bridge, project_id, open_browser=False)
        if display.get('project_visible'):
            return display
        launch = open_image_project(bridge.store, project_id, display['url'])
        display.update(launch)
        if display['browser_launch_accepted'] or display['browser_launch_pending']:
            return display
    return task_presentation(bridge,project_id)


def open_image_project(store, pid, url):
    """Use the pinned project URL. Coalesce simultaneous callbacks for this page."""
    from plugin_runtime import launch_browser
    now = time.time()
    launch = False
    def reserve(doc):
        nonlocal launch
        previous = doc.get('workbench_presentation', {})
        if previous.get('url') == url and now - previous.get('launch_requested_at', 0) < 30:
            return
        launch = True
        doc['workbench_presentation'] = dict(project_id=pid, url=url, launch_requested_at=now,
            status='awaiting_frontend', verification='no_project_page_acknowledgement')
    presentation = store.change(pid, reserve)['workbench_presentation']
    if not launch:
        return dict(browser_launch_accepted=False, browser_launch_pending=True, presentation=presentation)
    result = launch_browser(url)
    if not result['accepted'] and not result['pending']:
        def retry(doc):
            current = doc.get('workbench_presentation', {})
            if current.get('launch_requested_at') == now:
                current.pop('launch_requested_at')
        store.change(pid, retry)
    return dict(browser_launch_accepted=result['accepted'], browser_launch_pending=result['pending'], presentation=presentation)



def _references(files):
    if files is None:
        return []
    if not isinstance(files, list) or len(files)>12:
        raise ValueError('reference_files 须为最多12项的数组。')
    from production_store import ROLES
    result=[]
    for item in files:
        if not isinstance(item, dict) or set(item)!={'path','sha256','role'}:
            raise ValueError('参考须包含 path、sha256、role。')
        path=Path(item['path'])
        if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.stat().st_size>40*1024*1024:
            raise ValueError('参考须为本机绝对路径的图片文件，最大40MiB。')
        if item['role'] not in ROLES:
            raise ValueError('参考用途须为以下值之一：' + '、'.join(ROLES))
        if hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:
            raise ValueError('参考原文件指纹不匹配，未派发。')
        result.append(dict(item,path=str(path.resolve())))
    return result


def execution_route(app,kind,settings):
    """API permission is not host capability; never read keys for host work."""
    settings=settings or {};requested=settings.get('execution_backend','auto')
    if requested not in ('auto','host_session','configured_api'):raise ValueError('执行后端须为auto、host_session或configured_api。')
    if requested=='host_session':return dict(backend='host_session',reason='explicit_host_selection')
    needs_image=settings.get('requires_image_generation',kind not in ('web_ui',))
    if type(needs_image) is not bool:raise ValueError('requires_image_generation须为布尔值。')
    if not needs_image:return dict(backend='host_session',reason='no_image_generation_required')
    if status(app)['use_internal_api']:
        if requested == 'auto' and kind in ('image', 'posters', 'novel'):
            from configured_production import readiness
            if not readiness(app, image_only=True)['configured_ready']:
                return dict(backend='host_session', reason='configured_image_unavailable_use_host')
        return dict(backend='configured_api', reason='manual_internal_api_selection')
    evidence=settings.get('host_image_capability')
    if evidence is not None:
        if (not isinstance(evidence,dict) or evidence.get('capability')!='image_generation'
                or evidence.get('status') not in ('supported','unsupported','unknown','unavailable') or not isinstance(evidence.get('observation'),str)
                or not evidence['observation'].strip() or not isinstance(evidence.get('checked_tools'),list)
                or any(not isinstance(t,str) or not t.strip() for t in evidence['checked_tools'])):
            raise ValueError('能力缺失须记录image_generation=unsupported、实际checked_tools及observation；超时、登录失败和结果未知不是能力缺失。')
        if evidence['status']!='unsupported':return dict(backend='host_session',reason='host_capability_not_proven_missing')
        return dict(backend='configured_api',reason='host_image_capability_unsupported',
                    capability_evidence=evidence,evidence_basis='host_agent_reported_capability_check',authorization_scope='this_task_only')
    if requested=='configured_api':return dict(backend='host_session',reason='internal_api_not_selected_continue_on_host')
    return dict(backend='host_session',reason='host_default_internal_api_off')


def create(bridge, requirement, request_id, kind='auto', title=None, style='', settings=None,
           reference_files=None, max_calls=24, max_images=8, layout_design=None):
    from configured_mcp import _app, start
    app = _app(bridge)
    if not status(app)['enabled']:
        return dict(status='disabled', dispatched=False, message='映造插件已关闭；没有创建项目或读取 API 设置。')
    if not isinstance(requirement,str) or not requirement.strip():
        raise ValueError('请提供实际制作需求。')
    if not isinstance(request_id,str) or not 1<=len(request_id)<=160:
        raise ValueError('request_id 须为1～160字的稳定请求编号。')
    if settings is not None and not isinstance(settings,dict):raise ValueError('settings 须为对象。')
    from execution_backend import context
    context('configured_api',max_calls=max_calls,max_images=max_images)
    from creation_workflows import CATALOG,infer
    from delivery_decision import decide_delivery
    if kind=='auto' and '称号' in requirement and any(s in requirement for s in ('序列帧','精灵图集','连续帧','sprite sheet')):
        kind='animation'
    if kind=='auto':
        decision=decide_delivery(dict(requirement=requirement,settings={},assets=[]))
        if decision['type']=='ambiguous':
            raise ValueError('需求包含冲突的交付类型，请明确 kind，未派发。')
        kind={'model3d':'models','vfx':'vfx'}.get(decision['type'],infer(requirement))
    if kind not in CATALOG:
        raise ValueError('制作类型无效。')
    if layout_design is not None:
        if kind not in ('game_ui','web_ui'):raise ValueError('结构化布局仅用于game_ui/web_ui。')
        from layout_first import normalize
        normalize(layout_design)
    selected=execution_route(app,kind,settings)
    if selected['backend']=='host_session':
        return _host_create(bridge,app,requirement,request_id,kind,title,style,settings,reference_files,layout_design)
    if layout_design is not None:
        if kind not in ('game_ui','web_ui'):raise ValueError('结构化布局仅用于 game_ui/web_ui，不能替换模型或特效交付。')
        from layout_first import normalize
        normalize(layout_design)
        if (settings or {}).get('prompt_mode')=='original':raise ValueError('布局任务需要保留逐件尺寸与完整素材要求，不能使用原文直发模式。')
    elif kind=='web_ui':
        raise ValueError('网页制作先提供 layout_design 的画布、节点坐标、尺寸和素材描述；未生成整页效果图或调用模型。')
    elif kind=='game_ui':
        import re
        if re.search(r'界面|页面|整页|UI\s*设计|设计\s*UI|ui\s*layout',requirement,re.I):
            raise ValueError('完整 UI 设计须先给 layout_design 的布局尺寸与独立素材清单；不会先生成整页再反切。单件按钮或图标仍走独立素材路径。')
    clean=dict(settings or {})
    novel_context=clean.pop('novel_context',None)
    workflow_context_id=clean.pop('workflow_context_id',None)
    if workflow_context_id:
        from workflow_context import read
        from task_contracts import digest as context_digest
        if read(app,workflow_context_id)['requirement_digest']!=context_digest(requirement):raise ValueError('工作流准备记录不属于本需求。')
    if kind=='animation' and '称号' in requirement and any(s in requirement for s in ('流光','闪','发光','亮')):
        clean.setdefault('title_animation',{})
    clean.setdefault('application_execution','codex_external_v1' if kind=='models' else 'internal_api_v1')
    clean.update(review=False,reworks=0,pause_after_design=False)
    clean['delivery']={'models':'model3d','vfx':'vfx'}.get(kind,'images')
    refs=_references(reference_files)
    if kind=='vfx':
        from vfx_workflow import ensure_supported
        ensure_supported(dict(requirement=requirement,settings=clean))
    display=dict(url=None,project_id=None,browser_launch_accepted=False,frontend_seen=False,
                 display_status='no_task',message='尚未创建制作任务，未打开工作台。')
    def prepared(pid):
        nonlocal display
        if novel_context is not None:
            from creation_workflows import attach_story
            attach_story(bridge.store,pid,novel_context)
        from workflow_context import prepare,consume
        context_id=workflow_context_id or prepare(app,requirement,kind,pid)['id']
        consume(app,pid,context_id,requirement,editable=True)
        if layout_design is not None:
            from layout_first import export
            export(bridge.store,pid)
        bridge.store.change(pid,lambda doc:doc.update(api_plugin=dict(request_id=request_id,
            route='configured_api',reason=selected['reason'],routing_decision=selected,kind=kind,accepted_at=time.time(),composition_policy=int(kind in ('image','posters','novel')),
            review_surface='host_chat',review_protocol=2,design_self_review=True,automation_policy='agent_intermediate_human_final'),review_policy='host_chat'))
        from reference_grounding import validate_ready
        project = bridge.store.get(pid)
        workflow = project['workflow_context']
        display = show_task(bridge, pid)
        if workflow.get('research_policy') in (1,2) and not workflow.get('design_plan'):
            return dict(status='workflow_preparation_required', project_id=pid,
                        backend='configured_api', dispatched=False, model_calls=0,
                        next_action='plugin_workflow', workflow_context_id=context_id,
                        instruction='使用此 workflow_context_id 按上下文策略决定检索，完成参考读取绑定及 design。图片类作品按每件规格 compose/start，已授权且就绪的各节点用 prompt(dispatch_now=true) 立即后台派发。')
        validate_ready(project)
        from composed_image_route import required, handoff
        if required(project):return handoff(app,project)
        if layout_design is not None and not any(n['kind']=='image' for n in layout_design['nodes']):
            return dict(status='layout_ready',project_id=pid,model_calls=0,engine_acceptance=False)
    try:
        result=start(bridge,requirement,title=title,style=style,settings=clean,workflow_kind=kind,
                     max_calls=max_calls,max_images=max_images,idempotency_key=request_id,
                     reference_files=refs or None,_before_dispatch=prepared,layout_design=layout_design)
    except Exception as exc:
        # Keep the workbench accessible even when settings or a provider block start.
        # The durable receipt, including an ambiguous job, remains authoritative.
        with app.connection() as db:
            row=db.execute('SELECT project_id,receipt FROM configured_mcp_starts WHERE id=?',(request_id,)).fetchone()
        import json
        saved=json.loads(row[1]) if row and row[1] else {}
        if saved.get('status')=='not_started' and not saved.get('project_id'):
            from configured_production import readiness
            if not readiness(app,require_review=False)['configured_ready']:
                saved.update(status='configuration_required',configuration=workbench(bridge,settings=True))
        return dict(saved,status=saved.get('status','needs_attention'),error=str(exc)[:1200],
                    workbench=display,automatic_replay=False)
    if result.get('status')=='not_started' and not result.get('project_id'):
        from configured_production import readiness
        if not readiness(app,require_review=False)['configured_ready']:
            result['configuration']=workbench(bridge,settings=True)
            result['status']='configuration_required'
    if result.get('project_id'):
        # Replayed receipts select the original project, never create another.
        if display.get('project_id')!=result['project_id']:
            display=show_task(bridge,result['project_id'])
    return dict(result,workbench=display,plugin_enabled=True)


def _host_create(bridge,app,requirement,request_id,kind,title,style,settings,reference_files,layout_design):
    """Admit a real plugin workflow without reading or dispatching configured APIs."""
    import json
    from task_contracts import digest
    from workflow_context import prepare,read,consume
    refs=_references(reference_files)
    clean=dict(settings or {});context_id=clean.pop('workflow_context_id',None)
    novel_context=clean.pop('novel_context',None)
    clean.setdefault('requires_image_generation',kind!='web_ui')
    if context_id and read(app,context_id)['requirement_digest']!=digest(requirement):
        raise ValueError('工作流准备记录不属于本需求。')
    fingerprint=digest(dict(requirement=requirement,kind=kind,title=title,style=style,settings=settings,references=refs,layout=layout_design))
    replayed=None
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS plugin_host_admissions(id TEXT PRIMARY KEY,digest TEXT NOT NULL,receipt TEXT NOT NULL)')
        old=db.execute('SELECT digest,receipt FROM plugin_host_admissions WHERE id=?',(request_id,)).fetchone()
        if old:
            if old[0]!=fingerprint:raise ValueError('request_id已绑定其他需求。')
            replayed=dict(json.loads(old[1]),idempotent=True)
        else:
            receipt=dict(status='preparing_host_workflow',request_id=request_id,dispatched=False,automatic_replay=False,model_calls=0)
            db.execute('INSERT INTO plugin_host_admissions VALUES(?,?,?)',(request_id,fingerprint,json.dumps(receipt)))
    if replayed is not None:
        if replayed.get('project_id'):replayed['workbench']=show_task(bridge,replayed['project_id'])
        return replayed
    pid=None
    try:
        project=bridge.store.create(requirement,title);pid=project['id']
        receipt.update(project_id=pid)
        with app.connection() as db:
            db.execute('UPDATE plugin_host_admissions SET receipt=? WHERE id=?',(json.dumps(receipt),request_id))
        if novel_context is not None:
            from creation_workflows import attach_story
            attach_story(bridge.store,pid,novel_context)
        context_id=context_id or prepare(app,requirement,kind,pid)['id'];consume(app,pid,context_id,requirement,editable=True)
        from PIL import Image
        for ref in refs:
            with Image.open(ref['path']) as image:bridge.store.add_images(pid,[image],role=ref['role'])
        def bind(doc):
            doc.update(style=style,api_plugin=dict(request_id=request_id,route='host_session',kind=kind,
                accepted_at=time.time(),review_surface='host_chat',design_self_review=True,
                automation_policy='agent_intermediate_human_final',composition_policy=1 if clean.get('requires_image_generation') and kind in ('image','posters','novel') else 0),review_policy='host_chat')
            doc['settings'].update(clean,application_execution='codex_external_v1',review=False,reworks=0,pause_after_design=False)
            doc['host_reference_files']=refs
        bridge.store.change(pid,bind)
        layout_result=None
        if layout_design is not None:
            from layout_first import bind as bind_layout,export as export_layout
            bind_layout(bridge.store,pid,layout_design);layout_result=export_layout(bridge.store,pid)
        receipt.update(status='host_workflow_ready',workflow_context_id=context_id,backend='host_session',
            internal_api_calls=0,credentials_loaded=False,
            instruction=('图片类作品完成 prepare、按需搜索、design、bind 后先 compose/start，按原节点领取、派发、返修及审查。'
                         '其他类型沿本项目对应制作工序。实际回写候选后才可审查。'),
            workbench=show_task(bridge,pid))
        if layout_result:
            receipt['layout']=layout_result
            if not any(n['kind']=='image' for n in layout_design['nodes']):receipt['status']='layout_ready'
    except Exception as exc:
        receipt.update(status='needs_attention',error=str(exc)[:1000],project_id=pid,automatic_replay=False)
    with app.connection() as db:
        db.execute('UPDATE plugin_host_admissions SET receipt=? WHERE id=?',(json.dumps(receipt,ensure_ascii=False),request_id))
    return receipt


def task(bridge, project_id):
    from configured_mcp import _app
    from configured_production import tracked_job
    from production_budget import ProjectBudget
    project=bridge.store.get(project_id)
    if not project.get('api_plugin'):
        raise ValueError('该项目不是插件创建的任务，请使用原生产入口。')
    from task_contracts import facts
    job=tracked_job(_app(bridge),project_id)
    canonical=facts(project,job)
    if project.get('active_workflow_run'):
        from workflow_composition import snapshot
        workflow=snapshot(_app(bridge),project_id)
        canonical['workflow']=workflow
        canonical['status']=workflow['status']
    if job:
        import copy
        job=copy.deepcopy(job);job['recorded_delivery']=job.pop('delivery',None)
        job['delivery']=canonical['delivery']['source'];job['current_facts']=canonical
        job['recorded_status']=job.get('status');job['status']=canonical['status']
        job['recorded_review_status']=job.get('review_status');job['review_status']=canonical['review']['status'];job['review_outcome']=canonical['review']['outcome']
    automation=dict(policy='agent_intermediate_human_final',instruction='中间由AI自动设计、自审、修正与继续，不等待人工；只把最终产物交给用户审查。',next_action='plugin_design_review_state' if project.get('phase') in ('design_ready_for_host','model_design_review','vfx_design_review') else 'continue_original_workflow')
    if project.get('active_workflow_run'):
        automation.update(next_action='final_delivery' if workflow['production_completed'] else 'execute_ready_workflow_nodes',
                          ready_nodes=workflow['next_actions'],production_completed=workflow['production_completed'])
    return dict(automation=automation,project_id=project_id,project=project,job=job,current_facts=canonical,
                presentation=project.get('workbench_presentation',dict(status='not_requested',next_action='plugin_workbench',internal_api_required=False)),
                budget=ProjectBudget(bridge.store,project_id).snapshot(),automatic_replay=False)


def tasks(bridge):
    return dict(projects=[dict(project_id=p['id'],title=p['title'],phase=p['phase'])
                          for p in bridge.store.list() if p.get('api_plugin')],model_calls=0)


def revise(bridge, project_id, requirement, expected_revision):
    """Save a host-Agent revision in the original project, never dispatch a model."""
    from configured_mcp import _app
    from configured_production import tracked_job
    app=_app(bridge)
    with bridge.guard:
        current=task(bridge,project_id)
        project=current['project'];job=current['job'] or {}
        if (job.get('status') in ('queued','running','needs_reconciliation')
                or current['budget']['unknown_outcomes']
                or any(r['status'] in ('running','uncertain') and not r.get('resolved') for r in project['runs'])):
            raise ValueError('原任务仍在执行或有未知结果，不能修改或重新派发。')
        if any(s['status'] in ('claimed','running','needs_reconciliation') for s in project.get('external_steps',{}).values()):
            raise ValueError('原外部工序仍在执行或待核对，不能改写其输入。')
        if type(expected_revision) is not int or expected_revision!=project['input_revision']:
            raise ValueError('需求版本已变化，请先读取原任务。')
        owner='plugin-edit:'+uuid.uuid4().hex
        bridge.store.acquire_execution(project_id,owner,project.get('api_plugin',{}).get('route','host_session'))
        try:
            with bridge.store.execution_scope(owner):
                # Recheck after obtaining the cross-process execution lease.
                fresh=bridge.store.get(project_id)
                if fresh['input_revision']!=expected_revision:raise ValueError('需求版本已变化。')
                job=tracked_job(app,project_id) or {}
                if job.get('status') in ('queued','running','needs_reconciliation'):raise ValueError('原请求尚未结束。')
                updated=bridge.store.update_input(project_id,requirement=requirement,title=fresh['title'],
                                                style=fresh['style'],settings=fresh['settings'])
        finally:bridge.store.release_execution(project_id,owner,force=True)
    return dict(project_id=project_id,input_revision=updated['input_revision'],model_calls=0,
                message='原任务需求已修订，产物历史与额度保留；尚未调用模型。')


def render(bridge, project_id, request_id, background=False, step_id=None, *, present=True):
    """Explicitly render a revised original project; durable receipts prevent replay."""
    from configured_mcp import _app
    from configured_production import request_design
    from execution_backend import digest
    import json
    app=_app(bridge)
    if not status(app)['enabled']:return dict(status='disabled',dispatched=False)
    if not isinstance(request_id,str) or not 1<=len(request_id)<=160:raise ValueError('需要稳定的制作请求编号。')
    current=task(bridge,project_id);project=current['project']
    binding=dict(project_id=project_id,input_revision=project['input_revision'])
    if step_id is not None:
        binding['step_id']=step_id
    fingerprint=digest(binding)
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS api_plugin_renders(id TEXT PRIMARY KEY,fingerprint TEXT,receipt TEXT)')
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT fingerprint,receipt FROM api_plugin_renders WHERE id=?',(request_id,)).fetchone()
        if old:
            if old[0]!=fingerprint:raise ValueError('制作编号已绑定其他需求版本。')
            receipt=json.loads(old[1]) if old[1] else dict(status='needs_reconciliation')
            if receipt.get('status')=='queued':
                from composed_image_route import queued_status
                receipt=queued_status(bridge.store,project_id,receipt)
            return dict(receipt,idempotent=True,automatic_replay=False)
        if ((current['job'] or {}).get('status') in ('queued','running','needs_reconciliation')
                or current['budget']['unknown_outcomes'] or app.store.execution_lease(project_id)):
            raise ValueError('原请求仍在执行或结果未知，未派发。')
        host_owned=project.get('api_plugin',{}).get('route')=='host_session'
        from composed_image_route import required
        if not host_owned and not required(project) and not status(app)['use_internal_api']:
            decision=project.get('api_plugin',{}).get('routing_decision',{})
            if decision.get('reason')!='host_image_capability_unsupported':
                host_owned=True
                bridge.store.change(project_id,lambda doc:doc['api_plugin'].update(route='host_session',reason='internal_api_disabled_continue_on_host'))
        db.execute('INSERT INTO api_plugin_renders VALUES(?,?,NULL)',(request_id,fingerprint))
    operation_id=uuid.uuid4().hex
    try:
        from composed_image_route import required, render as render_composed
        if required(project):
            display=show_task(bridge,project_id) if present else None

            def save_receipt(receipt, only_pending=False):
                condition=' AND receipt IS NULL' if only_pending else ''
                with app.connection() as db:
                    db.execute('UPDATE api_plugin_renders SET receipt=? WHERE id=?'+condition,
                               (json.dumps(dict(receipt, automatic_replay=False),ensure_ascii=False),request_id))

            result=render_composed(app,bridge.store.get(project_id),step_id=step_id,
                                   completion=save_receipt if background else None,
                                   request_id=request_id)
            result.update(workbench=display,automatic_replay=False)
            save_receipt(result,only_pending=True)
            return result
        if host_owned:
            from workflow_context import prepare,consume
            workflow=project.get('workflow_context') or {}
            if workflow.get('requirement_digest')!=digest(project['requirement']):
                workflow=prepare(app,project['requirement'],workflow.get('kind','image'),project_id)
                consume(app,project_id,workflow['id'],project['requirement'])
            result=dict(status='host_workflow_ready',project_id=project_id,workflow_context_id=workflow['id'],dispatched=False,
                backend='host_session',internal_api_calls=0,model_calls=0,automatic_replay=False,
                instruction='沿原项目准备新需求：prepare、按需检索、design、bind，再按 compose/start 返回的节点领取当前修订工序；不重新创建项目，不调用内部API。',
                workbench=workbench(bridge,project_id,open_browser=False,follow=True))
            with app.connection() as db:db.execute('UPDATE api_plugin_renders SET receipt=? WHERE id=?',(json.dumps(result,ensure_ascii=False),request_id))
            return result
        from reference_grounding import validate_ready
        validate_ready(project)
        display=show_task(bridge,project_id)
        result=request_design(app,dict(project_id=project_id,backend='configured_api',background=True),operation_id)
        result=dict(result,project_id=project_id,input_revision=project['input_revision'],workbench=display)
    except Exception as exc:
        from configured_production import tracked_job
        job=tracked_job(app,project_id)
        result=dict(status='needs_reconciliation' if job and job['id']==operation_id else 'not_started',
                    project_id=project_id,job_id=job['id'] if job else None,
                    error=str(exc)[:1200],automatic_replay=False)
    with app.connection() as db:db.execute('UPDATE api_plugin_renders SET receipt=? WHERE id=?',(json.dumps(result,ensure_ascii=False),request_id))
    return result


def pause(bridge, project_id):
    task(bridge,project_id)
    bridge.store.pause(project_id,True)
    if bridge.store.get(project_id).get('active_workflow_run'):
        from configured_mcp import _app
        from workflow_engine import control
        control(_app(bridge),project_id,'pause')
    return dict(project_id=project_id,status='pause_requested',message='已请求暂停；已派发请求可能仍返回，不自动重发。')


def continue_task(bridge,project_id,request_id):
    """Continuation receipts live in operations; a repeated key never calls again."""
    from configured_mcp import _app
    app=_app(bridge)
    if not status(app)['enabled']:
        return dict(status='disabled',dispatched=False)
    task(bridge,project_id)
    project=bridge.store.get(project_id)
    if project.get('active_workflow_run'):
        if not isinstance(request_id,str) or not 1<=len(request_id)<=160:
            raise ValueError('继续操作需要稳定 request_id。')
        from workflow_engine import control
        bridge.store.pause(project_id,False)
        workflow=control(app,project_id,'resume')
        return dict(project_id=project_id,status=workflow['status'],workflow=workflow,automatic_replay=False,model_calls=0)
    from composed_image_route import required, handoff
    if required(project):return handoff(app,project)
    external=[r for r in project.get('external_steps',{}).values() if r['input_revision']==project['input_revision']]
    if external:return dict(project_id=project_id,status='external_steps',steps=external,automatic_replay=False,model_calls=0)
    if project.get('api_plugin',{}).get('route')=='host_session' and project.get('api_plugin',{}).get('kind')!='models':
        return dict(project_id=project_id,status='host_workflow_ready',backend='host_session',model_calls=0,internal_api_calls=0,automatic_replay=False,
            instruction='由当前Agent沿原项目继续实际工具或本地代码工作；按需要登记plugin_external_step并回写产物。内部API关闭或未配置不限制宿主能力；只有实际需要生图而宿主确证缺少能力时才检查已授权的内部生图服务。')
    if project['settings'].get('application_execution')=='codex_external_v1' and project['settings'].get('model_backend')!='meshy' and project.get('assets'):
        from model_workflow import approved
        from external_steps import operate
        rows=[]
        for asset in project['assets']:
            if asset.get('locked'):continue
            if not approved(project,asset):raise ValueError('外部模型步骤仍需当前设计及参考版本审查。')
            rows.append(operate(bridge.store,project_id,'create','model-'+str(project['input_revision'])+'-'+asset['id'],asset_id=asset['id'],target_profile=project['settings'].get('target_profile',{}),capabilities=['model_import','model_refine','uv','materials','rig','actions','native_export']))
        return dict(project_id=project_id,status='external_steps',steps=rows,automatic_replay=False,model_calls=0)
    if not project.get('assets'):
        raise ValueError('尚无逐项设计图；请在工作台完成素材清单与设计，不能把总设计图当作模型/动画。')
    if not isinstance(request_id,str) or not 1<=len(request_id)<=160:
        raise ValueError('继续操作需要稳定 request_id。')
    from execution_backend import digest
    from configured_production import continue_production
    import json
    fingerprint=digest(dict(project_id=project_id,action='continue'))
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS api_plugin_continuations '
                   '(id TEXT PRIMARY KEY,fingerprint TEXT,receipt TEXT)')
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT fingerprint,receipt FROM api_plugin_continuations WHERE id=?',(request_id,)).fetchone()
        if old:
            if old[0]!=fingerprint:raise ValueError('继续编号不能绑定不同任务。')
            return dict(json.loads(old[1]) if old[1] else dict(status='needs_reconciliation'),
                        idempotent=True,automatic_replay=False)
        if not status(app)['use_internal_api'] and project.get('api_plugin',{}).get('routing_decision',{}).get('reason')!='host_image_capability_unsupported':
            return dict(status='host_workflow_ready',project_id=project_id,backend='host_session',dispatched=False,model_calls=0,internal_api_calls=0,instruction='由宿主沿原项目继续；内部API未选择，不阻止宿主工具或代码工作。')
        db.execute('INSERT INTO api_plugin_continuations VALUES(?,?,NULL)',(request_id,fingerprint))
    operation_id=uuid.uuid4().hex
    try:
        from reference_grounding import validate_ready
        validate_ready(project)
        display=show_task(bridge,project_id)
        # A design approval, exact version/hash and supported adapter remain mandatory.
        result=continue_production(app,dict(project_id=project_id,backend='configured_api'),operation_id)
        result=dict(result,project_id=project_id,workbench=display)
    except Exception as exc:
        from configured_production import tracked_job
        job=tracked_job(app,project_id)
        result=dict(project_id=project_id,status='needs_reconciliation' if job and job['id']==operation_id else 'not_started',
                    error=str(exc)[:1200],automatic_replay=False)
    with app.connection() as db:
        db.execute('UPDATE api_plugin_continuations SET receipt=? WHERE id=?',
                   (json.dumps(result,ensure_ascii=False),request_id))
    return result
