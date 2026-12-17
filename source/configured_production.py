"""Explicit workbench production routes; host identity never authorizes an API fallback."""
import copy
import json
import threading
import time
import uuid
import sqlite3
from pathlib import Path


def settings_path(app):
    from app_paths import application_root
    local=app.root/'api-settings.json'
    return local if local.is_file() else application_root()/'api-settings.json'


def configuration(app):
    from api_settings import load_api_settings
    from robot import configured_config
    values=load_api_settings(settings_path(app))
    return values,configured_config(values)


def readiness(app, *, require_review=True, image_only=False):
    try:
        values,config=configuration(app)
        ready=bool(config['live_available'] and (image_only or config['text_mode']=='responses' and
                   (not require_review or config.get('review_available'))))
        missing=('尚未配置图片服务。' if image_only else '软件模型服务尚未完整配置文字与生图能力。')
        return dict(configured_ready=ready,text_model=config['models']['text'],image_model=config['models']['image'],
            message='已配置，尚待实际任务验证。' if ready else missing+'可由当前宿主领取，或在原有服务设置中保存配置。')
    except ValueError:
        return dict(configured_ready=False,message='已保存的模型服务设置需要重新检查；当前没有调用模型。')


def local_export_key(project):
    """Bind a package to the actual selected local outputs, not just design PNGs."""
    import hashlib
    from model_workflow import current_model
    from vfx_workflow import current_output
    assets=[]
    for asset in project['assets']:
        row=dict(asset_id=asset['id'],version=asset['current_version'])
        for key,output in (('model',current_model(project,asset)),('vfx',current_output(project,asset))):
            if output:
                # Paths identify independently saved candidates; signatures and
                # file/manifest hashes identify their immutable payloads.
                row[key]={k:v for k,v in output.items() if k!='at'}
        assets.append(row)
    value=dict(schema=2,input_revision=project['input_revision'],assets=assets)
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def host_chat_outcome(app,pid,*,error=None,final_assets=False):
    """Local-only completion evidence; generated/exported never means approved."""
    import hashlib
    from creation_workflows import resolve
    project=app.store.get(pid)
    unknown=[r['id'] for r in project['runs'] if r['status']=='uncertain' and not r.get('resolved')]
    result=dict(status='needs_attention',review_surface='host_chat',review_status='pending',
                human_approved=False,model_calls=0)
    failures=[dict(run_id=r['id'],asset_id=r.get('asset_id'),**r['result']['failure']) for r in project['runs']
              if r.get('result',{}).get('failure')]
    if failures:result['failures']=failures
    if unknown:
        result.update(status='needs_reconciliation',unknown_run_ids=unknown,
                      error='存在结果未知的步骤；原请求与候选保留，未自动重试。')
    elif error is not None:
        from errors import ProviderError
        result['error']=str(error)[:1200]
        if isinstance(error,ProviderError):
            result['failure']=error.as_dict()
            if error.outcome=='unknown':result['status']='needs_reconciliation'
    elif project.get('pause_requested'):
        result['error']='任务已停止或输入变更；未将部分产物当作完成。'
    else:
        try:
            kind=resolve(project)['kind']
            expected=project['settings'].get('expected_asset_count')
            if expected is not None and project['assets'] and len(project['assets'])!=expected:
                raise ValueError('产物清单数量与本次冻结范围不一致。')
            if 'layout_design' in project:
                from layout_first import snapshot,export
                state=snapshot(app.store,project)
                if not state['geometry_complete']:raise ValueError('布局素材尚未全部通过尺寸、文件与透明边界检查。')
                result.update(status='production_complete',delivery=export(app.store,pid),technical_status='satisfied',
                              engine_acceptance=False)
            elif kind in ('models','vfx') and not final_assets:
                from delivery_validation import validate_delivery
                # This is design evidence only, never certify model/animation output.
                design=copy.deepcopy(project);design['settings']['delivery']='images'
                validation=validate_delivery(app.store,design,require_approval=False)
                if not validation['ok']:raise ValueError('设计素材尚未全部通过本地技术检查。')
                result.update(status='design_ready_for_host',technical_status='satisfied',
                              delivery_kind='design_only',actual_production_complete=False,
                              design_versions=[dict(asset_id=a['id'],version_id=a['current_version']) for a in project['assets']])
            else:
                from delivery_validation import validate_delivery
                if project['assets']:
                    validation=validate_delivery(app.store,project,require_approval=False)
                    if not validation['ok']:raise ValueError('素材尚未全部通过本地技术检查；请在宿主聊天核对原返回。')
                if kind in ('image','posters','novel','animation'):
                    from creative_delivery import export_creation
                    delivery=export_creation(app,pid)
                else:
                    from production_engine import export_pack
                    key=local_export_key(project)
                    delivery=next((r for r in project.get('plugin_exports',[]) if r['key']==key),None)
                    if delivery:
                        folder=Path(delivery['directory'])
                        actual={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob('*') if p.is_file()}
                        if actual!=delivery['files']:raise ValueError('原交付包已变化；未重新打包或调用模型。')
                    else:
                        folder=export_pack(app.store,pid,app.root/'plugin-delivery',require_approval=False)
                        delivery=dict(key=key,directory=str(folder),files={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob('*') if p.is_file()})
                        app.store.change(pid,lambda doc:doc.setdefault('plugin_exports',[]).append(delivery))
                result.update(status='production_complete',delivery=delivery,technical_status='satisfied')
                if kind in ('models','vfx'):
                    result.update(delivery_kind='offline_vfx_assets' if kind=='vfx' else 'local_model_assets',
                                  completion_scope='local_artifacts',engine_acceptance=False,
                                  engine_integration='not_verified')
                    if kind=='vfx':
                        result['delivery_note']='本机特效素材与离线动画预览已导出；不代表目标游戏技能已接入或验收。'
        except (OSError,ValueError,KeyError,TypeError) as exc:
            result['error']=str(exc)[:1200]
    if result['status']!='production_complete':result.setdefault('technical_status','not_confirmed')
    if result['status']=='production_complete' and project.get('rework_request'):
        from rework_state import candidate_binding,candidate_ready
        current=app.store.get(pid)
        if candidate_binding(current)!=current['rework_request'].get('rejected_binding'):
            try:candidate_ready(app,pid,current['rework_request']['id'],evidence={'delivery':copy.deepcopy(result.get('delivery'))})
            except ValueError as exc:
                result.update(candidate_validation_error=str(exc),final_candidate_complete=False)
        from animation_surface import current_status
        current=app.store.get(pid)
        effective=current_status(current,result,{})
        result.update(artifact_status='production_complete',status=effective['status'],
                      rework_request=effective['rework_request'])
    app.store.change(pid,lambda doc:doc.update(phase=result['status'],plugin_production=copy.deepcopy(result)))
    return result


def text_readiness(app):
    """Conversation needs text credentials, not an image model."""
    try:
        values,config=configuration(app)
        from assistant_api import active_assistant
        ready=bool(config.get('assistant_api',{}).get('available')) if active_assistant(config) else bool(config.get('live_available') and config.get('text_mode')=='responses')
        return dict(ready=ready,message='文字服务已配置。' if ready else '尚未连接对话模型。请点击对话区的“连接模型”，或在连接与设置中配置内部文字 API。')
    except ValueError:
        return dict(ready=False,message='内部文字API配置需要检查；未发送消息。')


def public_settings(app):
    values,config=configuration(app)
    keys=('IMAGE_ROBOT_BASE_URL','OPENAI_TEXT_MODEL','OPENAI_IMAGE_MODEL','OPENAI_VISION_MODEL',
          'IMAGE_ROBOT_ALLOW_RELAY','IMAGE_ROBOT_ASSISTANT_ENABLED','IMAGE_ROBOT_ASSISTANT_BASE_URL',
          'IMAGE_ROBOT_ASSISTANT_PROTOCOL','IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY')
    return dict(values={k:values.get(k,'') for k in keys},defaults={'IMAGE_ROBOT_BASE_URL':config['base_url'],
                'OPENAI_IMAGE_MODEL':config['models']['image'],'OPENAI_TEXT_MODEL':config['models']['text'],
                'IMAGE_ROBOT_ASSISTANT_PROTOCOL':'responses'},image_key_saved=bool(values.get('OPENAI_API_KEY')),
                assistant_key_saved=bool(values.get('OPENAI_ASSISTANT_API_KEY')))


def save_settings(app,values):
    # This endpoint deliberately bypasses operation history: secrets never enter
    # operations/host requests/logs, and only DPAPI ciphertext is written.
    from api_settings import load_api_settings,save_api_settings
    from provider_config import DEFAULT_BASE_URL
    keys={'IMAGE_ROBOT_BASE_URL','OPENAI_TEXT_MODEL','OPENAI_IMAGE_MODEL','OPENAI_VISION_MODEL',
          'IMAGE_ROBOT_ALLOW_RELAY','IMAGE_ROBOT_ASSISTANT_ENABLED','IMAGE_ROBOT_ASSISTANT_BASE_URL',
          'IMAGE_ROBOT_ASSISTANT_PROTOCOL','IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY','OPENAI_API_KEY','OPENAI_ASSISTANT_API_KEY'}
    if not isinstance(values,dict) or set(values)-keys or any(not isinstance(v,str) for v in values.values()):raise ValueError('模型设置字段无效。')
    old=load_api_settings(settings_path(app));clean=dict(old)
    clean.update(values,IMAGE_ROBOT_TEXT_MODE='responses')
    for key,default in (('IMAGE_ROBOT_BASE_URL',DEFAULT_BASE_URL),('OPENAI_IMAGE_MODEL','gpt-image-1'),('OPENAI_TEXT_MODEL','gpt-4.1-mini')):
        if not clean.get(key):clean[key]=old.get(key) or default
    for endpoint,key,default in (('IMAGE_ROBOT_BASE_URL','OPENAI_API_KEY',DEFAULT_BASE_URL),
                                 ('IMAGE_ROBOT_ASSISTANT_BASE_URL','OPENAI_ASSISTANT_API_KEY',DEFAULT_BASE_URL)):
        if not values.get(key):
            if clean.get(endpoint,default)==old.get(endpoint,default):clean[key]=old.get(key,'')
            else:clean.pop(key,None)
    save_api_settings(app.root/'api-settings.json',clean,remember_key=True,remember_assistant_key=True,allow_text_only=True)
    return dict(saved=True,message='设置已保存。保存时没有调用模型。')


def model_catalog(app,target=None):
    from assistant_api import active_assistant
    from errors import ProviderError
    from provider_config import DEFAULT_BASE_URL
    from provider_features import list_models

    if target not in (None,'image','assistant'):raise ValueError('模型目录所属服务无效。')
    values,config=configuration(app)
    main=dict(config,relay_consent=values.get('IMAGE_ROBOT_ALLOW_RELAY')=='1')

    def read(service,key):
        if not key or not service['live_available']:
            error=ProviderError(service.get('config_error') or '请先保存服务地址、密钥和服务授权。','configuration','models',outcome='not_sent')
            return dict(ok=False,status='not_sent',models=[],message=str(error),error=error.as_dict())
        try:
            models=list_models(service,api_key=key)
        except ProviderError as exc:
            return dict(ok=False,status='failed',models=[],message=str(exc),error=exc.as_dict())
        except Exception:
            error=ProviderError('无法读取模型列表，请检查服务设置或密钥的 Models 读取权限。','configuration','models',outcome='not_sent')
            return dict(ok=False,status='failed',models=[],message=str(error),error=error.as_dict())
        return dict(ok=True,status='reachable',models=models,base_url=service['base_url'],official=service['base_url']==DEFAULT_BASE_URL,
                    message='目录读取成功；模型列表不证明生图、文字或看图权限。' if models else '已连接，但服务返回空模型目录；可手动填写型号。',checked_at=time.time(),model_calls=0)

    if target is not None:
        if target=='assistant' and not active_assistant(config):raise ValueError('尚未启用独立文字与看图服务；不会借用图片密钥。')
        result=read(main,values.get('OPENAI_API_KEY','')) if target=='image' else read(config['assistant_api'],values.get('OPENAI_ASSISTANT_API_KEY',''))
        service=config if target=='image' else config['assistant_api']
        roles=('image','text','vision') if target=='image' and not active_assistant(config) else ('image',) if target=='image' else ('text','vision')
        result.update(target=target,base_url=service['base_url'],model_calls=0,
                      selected=[dict(role=role,model=config['models'][role],listed=config['models'][role] in result['models'] if result['ok'] else None,capability='unverified') for role in roles])
        return result
    image=read(main,values.get('OPENAI_API_KEY',''))
    text=read(config['assistant_api'],values.get('OPENAI_ASSISTANT_API_KEY','')) if active_assistant(config) else image
    return dict(text=text,image=image,shared=text is image)


def plugin_check_settings(app,roles,request_id):
    """Persist a one-shot diagnostic before sending; unknown never replays."""
    import re
    if not isinstance(request_id,str) or not re.fullmatch('[a-f0-9-]{32,36}',request_id):raise ValueError('测试需要稳定请求编号。')
    if not isinstance(roles,list) or len(roles)!=1 or roles[0] not in ('text','vision','image'):raise ValueError('每次只测试一种能力。')
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS api_diagnostic_checks (id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT document FROM api_diagnostic_checks WHERE id=?',(request_id,)).fetchone()
        if old:
            row=json.loads(old[0])
            if row['roles']!=roles:raise ValueError('测试编号已经绑定另一项能力。')
            return dict(row,reused=True)
        values,config=configuration(app)
        from assistant_api import active_assistant
        route=config['assistant_api']['base_url'] if roles[0]!='image' and active_assistant(config) else config['base_url']
        row=dict(request_id=request_id,roles=roles,base_url=route,model=config['models'][roles[0]],started_at=time.time(),status='unknown',automatic_retry=False,
                 results=[dict(role=roles[0],status='unknown',message='原测试已登记，结果尚未确认；不会重复发送，请核对服务端原记录。')])
        db.execute('INSERT INTO api_diagnostic_checks VALUES (?,?)',(request_id,json.dumps(row,ensure_ascii=False)))
    result=check_settings(app,roles=roles,_snapshot=(values,config))
    row.update(result,status='unknown' if any(r.get('error',{}).get('outcome')=='unknown' for r in result['results']) else 'completed')
    with app.connection() as db:db.execute('UPDATE api_diagnostic_checks SET document=? WHERE id=?',(json.dumps(row,ensure_ascii=False),request_id))
    return row


def check_settings(app,roles=('text','vision','image'),_snapshot=None):
    """Exercise saved routes once with synthetic inputs and return only diagnostics."""
    import base64
    import io
    import re
    from PIL import Image
    from assistant_api import active_assistant
    from connected_text_model import reasoning_effort
    from errors import ProviderError, provider_error
    from open_source_jobs import validate_png
    from production_engine import response_text
    from provider_config import DEFAULT_BASE_URL
    from provider_features import reasoning_payload
    from robot import Provider

    if not isinstance(roles,(list,tuple)) or not roles or len(set(roles))!=len(roles) or any(role not in ('text','vision','image') for role in roles):raise ValueError('请选择不重复的文字、看图或生图测试。')
    values,config=_snapshot or configuration(app)
    provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),
                      assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
    assistant=config['assistant_api']
    main_error=config['config_error'] or '请检查已保存的 API 地址、密钥和服务授权。'
    text_error=main_error if not config['live_available'] or config['text_mode']!='responses' else ''
    if active_assistant(config):text_error=assistant['config_error']
    effort=reasoning_payload({'reasoning_effort':reasoning_effort(app.root)})
    results=[]
    for role in roles:
        model=config['models'][role]
        blocked=text_error if role!='image' else ''
        if role=='image' and not config['live_available']:blocked=main_error
        if role!='image' and model.lower().startswith(('gpt-image','dall-e','imagen-')):
            blocked='这一栏需要支持文字回复的模型。请把生图型号填到「生图模型」。'
        if role=='image' and config['base_url']==DEFAULT_BASE_URL and model=='gpt-image-1':
            blocked='OpenAI 已停用 gpt-image-1。请改填可用的生图型号，例如 gpt-image-2.5-sunburst。'
        if blocked:
            results.append(dict(role=role,model=model,status='not_sent',message=blocked))
            continue
        try:
            if role=='image':
                data,_=provider.image('A single solid blue circle on white. No text. API connection test.', '1024x1024')
                validate_png(data)
                message='已生成并验证测试 PNG。'
            else:
                prompt='Reply with OK only.'
                if role=='vision':
                    sample=io.BytesIO()
                    Image.new('RGB',(64,64),'blue').save(sample,format='PNG')
                    url='data:image/png;base64,'+base64.b64encode(sample.getvalue()).decode('ascii')
                    prompt=[dict(role='user',content=[dict(type='input_text',text='Name the dominant color in this image in one English word.'),
                                                       dict(type='input_image',image_url=url)])]
                reply=response_text(provider.call('responses',dict(model=model,store=False,input=prompt,max_output_tokens=256,**effort))).strip()
                if not reply or (role=='vision' and not re.search(r'\bblue\b',reply,re.IGNORECASE)):
                    raise ProviderError('服务已响应，但没有通过测试输入的检查。',stage=role)
                message='已识别测试图的颜色。' if role=='vision' else '已收到文字回复。'
        except Exception as exc:
            error=provider_error(exc,stage=role)
            status='not_sent' if error.outcome=='not_sent' else 'failed'
            message=str(error)
            if role!='image' and effort and error.code=='parameters':
                message+=' 如果该型号不接受思考强度，请选择「模型默认」后再检查。'
            results.append(dict(role=role,model=model,status=status,message=message,error=error.as_dict()))
        else:
            results.append(dict(role=role,model=model,status='passed',message=message))
    return dict(results=results,checked_at=time.time(),automatic_retry=False)


def tracked_job(app,pid):
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS configured_requests(project_id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        row=db.execute('SELECT document FROM configured_requests WHERE project_id=?',(pid,)).fetchone()
    job=json.loads(row[0]) if row else None
    if job and job['status'] in ('queued','running'):
        from production_store import _process_state
        owner=job.get('owner',{});alive,stamp=_process_state(owner.get('pid')) if owner.get('pid') else (None,None)
        if not owner or alive is False or (alive is True and stamp is not None and owner.get('stamp') is not None and stamp!=owner.get('stamp')):
            previous=job['status']
            job.update(status='needs_reconciliation',interrupted_status=previous,
                error='原执行进程已结束或无法确认归属；请核对已保存原返及未知请求，不自动重新派发。')
            save_job(app,job)
    return job


def save_job(app,job):
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS configured_requests(project_id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        db.execute('INSERT OR REPLACE INTO configured_requests VALUES(?,?)',(job['project_id'],json.dumps(job,ensure_ascii=False)))


def complete_local_delivery(app,pid):
    """Verify final local files and refresh the original job; retain prior errors."""
    project=app.store.get(pid);job=tracked_job(app,pid)
    if (app.store.execution_lease(pid) or (job or {}).get('status') in ('queued','running','needs_reconciliation')
            or any(r['status'] in ('running','uncertain') and not r.get('resolved') for r in project['runs'])):
        raise ValueError('仍有在途或未知步骤，不能用本地产物替换任务状态。')
    previous=copy.deepcopy(project.get('plugin_production',{}))
    result=host_chat_outcome(app,pid,final_assets=True)
    if job:
        history=job.setdefault('local_completion_history',[])
        entry=dict(at=time.time(),previous_status=job.get('status'),previous_error=job.get('error'),
                   previous_failure=job.get('failure'),outcome=copy.deepcopy(result))
        history.append(entry)
        for key in ('error','failure','unknown_run_ids'):job.pop(key,None)
        job.update(result,finished_at=time.time());save_job(app,job)
    app.store.change(pid,lambda p:(p.setdefault('local_completion_history',[]).append(
        dict(at=time.time(),previous=previous,outcome=copy.deepcopy(result))),
        app.store.event(p,'本地产物已重新核验，插件任务状态已同步；历史失败保留，未调用模型。')))
    return result


def run_local_delivery(app,pid,operation):
    """One local production entry: no credentials, retries or model dispatcher."""
    from production_engine import ProjectRunner
    from types import SimpleNamespace
    from creation_workflows import host_chat_review
    job=tracked_job(app,pid)
    if (job or {}).get('status') in ('queued','running','needs_reconciliation'):
        raise ValueError('原插件执行仍在途或待核对，未启动第二个本地执行。')
    runner=ProjectRunner(app.store,SimpleNamespace(config={'execution_backend':'configured_api'},provider=None))
    try:runner.exclusive(pid,lambda:operation(runner))
    except Exception as exc:
        if host_chat_review(app.store.get(pid)):
            outcome=host_chat_outcome(app,pid,error=exc,final_assets=True)
            if job:
                job.setdefault('local_completion_history',[]).append(dict(at=time.time(),previous_status=job.get('status'),
                    previous_error=job.get('error'),outcome=copy.deepcopy(outcome)))
                for key in ('error','failure','unknown_run_ids'):job.pop(key,None)
                job.update(outcome,finished_at=time.time());save_job(app,job)
        raise
    if host_chat_review(app.store.get(pid)):
        return complete_local_delivery(app,pid)
    return dict(status=app.store.get(pid)['phase'],model_calls=0)


def all_jobs(app):
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS configured_requests(project_id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        ids=[r[0] for r in db.execute('SELECT project_id FROM configured_requests')]
    return [tracked_job(app,pid) for pid in ids]


def reconcile_job(app,pid,reason):
    """Acknowledge an orphan only after real model outcomes are settled."""
    job=tracked_job(app,pid)
    if not job or job['status']!='needs_reconciliation':raise ValueError('此任务没有待核对的中断执行。')
    if not isinstance(reason,str) or not reason.strip() or len(reason)>1000:raise ValueError('须记录实际核对依据。')
    from production_budget import ProjectBudget
    project=app.store.get(pid);budget=ProjectBudget(app.store,pid).snapshot()
    if (app.store.execution_lease(pid) or budget['reserved'] or budget['unknown_outcomes']
            or any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in project['runs'])):
        raise ValueError('仍有在途、预留或未知请求；须先按原请求核对，不能用确认按钮放行重发。')
    app.store.change(pid,lambda doc:doc.setdefault('configured_recovery_history',[]).append(dict(job,reason=reason,reconciled_at=time.time())))
    job.update(status='reconciled',reconciliation_reason=reason,reconciled_at=time.time());save_job(app,job)
    return dict(status='reconciled',model_calls=0,message='中断执行已核对，未调用模型。继续执行须另行显式启动；已有产物保留。')


def request_design(app,args,operation_id):
    pid=args['project_id'];backend=args.get('backend','host_session')
    previous=tracked_job(app,pid)
    if previous and previous['status']=='needs_reconciliation':raise ValueError(previous['error'])
    if previous and previous['status'] in ('queued','running'):
        return dict(status='started',job_id=previous['id'],message='原任务仍在排队或执行，请查看原回执；未重复启动。')
    from composed_image_route import handoff, required
    project=app.store.get(pid)
    if required(project):
        return handoff(app,project)
    from agent_delivery import binding,design_context
    from image_handoff import text_route,prepare
    target=binding(app.root).get('thread_id')
    if backend=='auto':backend=app.store.get(pid).get('production_backend','auto')
    if backend=='connected_model':
        from task_conversation import send
        scope='沿用本项目已保存的完整素材清单，逐件完成素材制作和整套复核，保留成功项。' if args.get('produce_assets') else '继续本任务的设计制作。'
        return send(app,dict(project_id=pid,backend=backend,message=scope+'先读取已保存需求与附件。使用本连接实际可用工具；没有生图权限时明确报告，不创建外部Agent等待队列或改用软件API。'),operation_id)
    if backend=='auto':
        from host_connections import connections
        hosts=connections(app.root)
        if target or any(host['capability_status']['image_ready'] for host in hosts):backend='host_session'
        elif readiness(app)['configured_ready']:backend='configured_api'
        elif text_route(app):backend='image_handoff'
        else:backend='host_session' if hosts else 'configured_api'
    if backend not in ('host_session','configured_api','image_handoff'):raise ValueError('请选择当前宿主、软件服务或 Agent 生图接力。')
    from task_conversation import apply_draft
    project=apply_draft(app,pid)
    from creation_workflows import resolve as creation_profile,generation_settings,story_prompt,host_chat_review
    profile=creation_profile(project);story_prompt(project)
    if project.get('design_inputs') and not project.get('design_input'):raise ValueError('请先明确使用当前设计终稿直接切图，或将设计初稿继续优化；不会忽略已导入图片而另行生成。')
    if (project.get('design_input') or {}).get('stage')=='final':return dict(status='design_ready',model_calls=0,message='设计终稿已采用，可直接切图；如需整体修改，请明确改为初稿。')
    if app.store.execution_lease(pid):raise ValueError('原项目仍有执行租约；请先在原执行中暂停并核对，不创建第二个执行。')
    if any(r['status'] in ('running','uncertain') and not r.get('resolved') for r in project['runs']):
        raise ValueError('原步骤尚未完成或结果待核对，请先处理原执行。')
    with app.connection() as db:
        pending=[json.loads(row[0]) for row in db.execute("SELECT document FROM host_requests WHERE status IN ('pending','claimed')")]
        if backend!='image_handoff':
            from workflow_engine import unfinished_request
            previous=unfinished_request(db,pid)
            if previous and previous[1] in ('preparing','needs_attention'):
                return dict(request_id=previous[0],status=previous[1],message='请在任务中心核对原提示词或生图请求。')
    old=next((row for row in pending if row['project_id']==pid and row.get('kind') not in ('chat','aesthetic')),None)
    if old:return dict(request_id=old['id'],status='waiting_host',message='已有待领取请求，请由当前聊天处理原请求；没有重复创建。')
    settings=generation_settings(project,args)
    if args.get('produce_assets'):
        if not project['assets']:raise ValueError('请先保存素材清单或展开素材矩阵。')
        settings.update(design_only=False,expected_asset_count=len(project['assets']))
        if project.get('design_version'):settings['make_design']=False
    if backend=='image_handoff':return prepare(app,project,settings,operation_id)
    if backend=='configured_api':
        ready=readiness(app,require_review=not host_chat_review(project))
        if not ready['configured_ready']:raise ValueError(ready['message'])
    if backend=='host_session' and not target:
        from host_connections import connections
        hosts=connections(app.root)
        if hosts and not any(h['capability_status']['image_ready'] for h in hosts) and all(h['capability_status']['capabilities_known'] for h in hosts):
            return dict(status='needs_host_capability',message='当前宿主传输已连接，但尚未绑定生图工具。请先让Codex加载$imagegen并补充imagegen能力；没有实际工具时在连接与设置中明确选择软件服务。尚未创建模型请求。')
    project=app.store.update_input(pid,requirement=project['requirement'],title=project['title'],style=project['style'],settings=settings)
    app.store.change(pid,lambda doc:doc.update(production_backend=backend))
    if not args.get('background'):app.select(project_id=pid,session_id=None,asset_id=None,view='project')
    if backend=='host_session':
        request=dict(id=uuid.uuid4().hex,project_id=pid,kind='design',inputs={'settings':{k:settings[k] for k in ('design_only','make_design','pause_after_design','design_size','expected_asset_count','search_enabled')},
            'creation_workflow':profile,'project_context':design_context(project),'prompt_pipeline':'xiaoying-prompt-1','instruction':'通过start_project使用本项目与settings，先领取并完成text提示词优化，再执行image；按creation_workflow完成对应作品，原始需求与参考保持。动画需实际帧再prepare_motion，小说使用已绑定上下文；不能把保存请求当成完成。'},
            created_at=time.time(),status='pending')
        with app.connection() as db:db.execute('INSERT INTO host_requests VALUES (?,?,?,?)',(request['id'],time.time(),'pending',json.dumps(request,ensure_ascii=False)))
        return dict(request_id=request['id'],status='waiting_host',message='已保存初稿需求，丫丫将送往已绑定的 Codex 聊天。' if target else '初稿需求已保存，等待当前聊天领取；文字优化和生图均尚未派发。')
    # Standalone mode is an explicit user choice. Never borrow host/API credentials.
    values,config=configuration(app)
    from robot import Provider,Robot
    from production_engine import ProjectRunner
    provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
    robot=Robot(app.root,provider=provider,config=config,recover=False)
    app.store.pause(pid,False)
    from production_store import _process_state
    import os
    job=dict(id=operation_id,project_id=pid,backend=backend,status='queued',started_at=time.time(),
             owner=dict(pid=os.getpid(),stamp=_process_state(os.getpid())[1]))
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT document FROM configured_requests WHERE project_id=?',(pid,)).fetchone()
        if old and json.loads(old[0])['status'] in ('queued','running','needs_reconciliation'):raise ValueError('原任务已被另一执行者排队或需要核对，未重复派发。')
        db.execute('INSERT OR REPLACE INTO configured_requests VALUES(?,?)',(pid,json.dumps(job)))
    if not hasattr(app,'configured_jobs'):app.configured_jobs={}
    app.configured_jobs[pid]=job
    def work():
        from workflow_admission import acquire,release
        key=args.get('_admission_key') or 'configured:'+operation_id
        delegated=bool(args.get('_admission_key'))
        try:
            while not delegated and not acquire(app,key):
                if app.closed.wait(.2):raise ValueError('应用关闭，未派发新任务。')
                if app.store.get(pid)['pause_requested']:raise ValueError('排队任务已暂停，未派发。')
            if app.closed.is_set() or app.store.get(pid)['pause_requested']:raise ValueError('执行已停止，未派发新任务。')
            if delegated:
                from workflow_admission import require_delegation
                require_delegation(app,key,pid,operation_id)
            job['status']='running';save_job(app,job)
            runner=ProjectRunner(app.store,robot)
            if not settings['design_only'] and not app.store.get(pid)['assets']:runner.plan(pid)
            runner.run(pid)
            latest=app.store.get(pid)
            if host_chat_review(latest):job.update(host_chat_outcome(app,pid))
            else:job.update(status='needs_review' if latest['design_versions'] or any(a.get('current_version') for a in latest['assets']) else 'failed')
            if not host_chat_review(latest) and not delegated and not app.closed.is_set() and latest.get('review_policy')=='agent' and job['status']=='needs_review':
                try:
                    from task_review import run_agent_review
                    job['review']=run_agent_review(app,pid,runtime=(provider,config));job['status']='completed'
                except Exception as exc:job['review_error']=str(exc)[:1200]
        except Exception as exc:
            if host_chat_review(app.store.get(pid)):job.update(host_chat_outcome(app,pid,error=exc))
            else:job.update(status='failed',error=str(exc)[:1200])
        finally:
            if not delegated:release(app,key)
            job['finished_at']=time.time()
            save_job(app,job)
            with app.lock:app.workers.discard(threading.current_thread())
    worker=threading.Thread(target=work,daemon=True,name='Xiaoying-Configured-Design')
    with app.lock:app.workers.add(worker)
    worker.start()
    return dict(status='started',job_id=operation_id,message='已排入所选内部服务，按任务处理方式执行并保存原返；结果会异步显示。')


def continue_production(app,args,operation_id):
    """Continue approved model/effect designs on the selected reasoning route."""
    pid=args['project_id'];project=app.store.get(pid)
    from creation_workflows import host_chat_review
    from model_workflow import wants_model,approved as model_approved,run_models,current_model
    from vfx_workflow import wants_vfx,approved as vfx_approved,run_animations,current_output
    if wants_model(project):approved,run,current=model_approved,run_models,current_model
    elif wants_vfx(project):approved,run,current=vfx_approved,run_animations,current_output
    else:
        return request_design(app,dict(args,produce_assets=True,backend=args.get('backend',project.get('production_backend','auto'))),operation_id)
    aids=[a['id'] for a in project['assets'] if not current(project,a)]
    if not aids:
        if host_chat_review(project):return host_chat_outcome(app,pid,final_assets=True)
        return dict(status='completed',message='实际产物已保存，请核对原结果并提交任务最终审核。')
    if any(not approved(project,app.store.asset(project,aid)) for aid in aids):raise ValueError('请先确认当前设计终稿，未开始后续制作。')
    if app.store.execution_lease(pid):raise ValueError('本项目仍在执行，请等待原步骤。')
    old=tracked_job(app,pid)
    if old and old['status']=='needs_reconciliation':raise ValueError(old['error'])
    if old and old['status'] in ('queued','running'):return dict(status=old['status'],job_id=old['id'])
    backend=args.get('backend',project.get('production_backend','auto'))
    remote_model=wants_model(project) and project['settings'].get('model_backend')=='meshy'
    from production_engine import ProjectRunner
    if remote_model:
        # A dedicated 3D task must never load, plan with, or review via 2D credentials.
        from types import SimpleNamespace
        from remote_model_workflow import preflight
        config=dict(execution_backend='configured_api',execution_kind='remote_model')
        provider=None;backend='configured_api'
        runner=ProjectRunner(app.store,SimpleNamespace(config=config,provider=None))
        preflight(runner,pid)
    else:
        from connected_text_model import settings,ConnectedTextExecutor
        connected=settings(app.root)
        if backend=='auto':backend='connected_model' if connected.get('enabled') else backend
        from robot import Robot,Provider,configured_config
        if backend=='connected_model':
            if not connected.get('enabled'):raise ValueError('已连接模型不可用，未切换到软件API。')
            config=configured_config({});config.update(execution_backend='host_session',review_available=True,text_mode='responses')
            config['models'].update(text=connected['model'],vision=connected['model'])
            provider=ConnectedTextExecutor(app.root)
        elif backend=='configured_api':
            values,config=configuration(app)
            provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
        else:raise ValueError('外部Agent需通过原运行继续制作；本机没有活动模型连接，未排队或切换服务。')
        runner=ProjectRunner(app.store,Robot(app.root,provider=provider,config=config,recover=False))
    app.store.pause(pid,False)
    from production_store import _process_state
    import os
    job=dict(id=operation_id,project_id=pid,backend=backend,status='queued',started_at=time.time(),owner=dict(pid=os.getpid(),stamp=_process_state(os.getpid())[1]))
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT document FROM configured_requests WHERE project_id=?',(pid,)).fetchone()
        if old and json.loads(old[0])['status'] in ('queued','running','needs_reconciliation'):raise ValueError('原执行尚未结束或需要核对，不重复启动。')
        db.execute('INSERT OR REPLACE INTO configured_requests VALUES(?,?)',(pid,json.dumps(job)))
    if not hasattr(app,'configured_jobs'):app.configured_jobs={}
    app.configured_jobs[pid]=job
    def work():
        from workflow_admission import acquire,release
        key='configured:'+operation_id
        try:
            while not acquire(app,key):
                if app.closed.wait(.2) or app.store.get(pid)['pause_requested']:raise ValueError('排队已停止，未派发。')
            if app.closed.is_set() or app.store.get(pid)['pause_requested']:raise ValueError('执行已停止，未派发。')
            job['status']='running';save_job(app,job)
            runner.exclusive(pid,lambda:run(runner,pid,aids))
            if host_chat_review(project):job.update(host_chat_outcome(app,pid,final_assets=True))
            else:job.update(status='needs_review')
            if not remote_model and not host_chat_review(project) and not app.closed.is_set() and project.get('review_policy')=='agent':
                try:
                    from task_review import run_agent_review
                    job['review']=run_agent_review(app,pid,runtime=(provider,config));job['status']='completed'
                except Exception as exc:job['review_error']=str(exc)[:1200]
        except Exception as exc:
            if host_chat_review(app.store.get(pid)):job.update(host_chat_outcome(app,pid,error=exc,final_assets=True))
            else:job.update(status='failed',error=str(exc)[:1200])
        finally:
            release(app,key)
            job['finished_at']=time.time()
            save_job(app,job)
            with app.lock:app.workers.discard(threading.current_thread())
    worker=threading.Thread(target=work,daemon=True,name='Xiaoying-Continue-Production')
    with app.lock:app.workers.add(worker)
    worker.start()
    return dict(status='started',job_id=operation_id,message='已从确认的设计继续制作；完成后统一进行任务最终审核。')


def reroute_pending(app,args,operation_id):
    """User-selected replacement only for a never-claimed design request."""
    pid=args['project_id'];backend=args['backend']
    if backend not in ('configured_api','connected_model'):raise ValueError('请选择软件服务或映造内已连接模型。')
    if backend=='configured_api' and not readiness(app)['configured_ready']:raise ValueError(readiness(app)['message'])
    if backend=='connected_model':
        from connected_text_model import settings
        if not settings(app.root).get('enabled'):raise ValueError('请先连接模型；原请求保留。')
    if app.store.execution_lease(pid):raise ValueError('原任务已开始执行，请先核对。')
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT document FROM host_requests WHERE id=?',(args['request_id'],)).fetchone()
        if not row:raise ValueError('原请求不存在，请刷新。')
        request=json.loads(row[0])
        if request.get('project_id')!=pid or request.get('kind')!='design' or request.get('status')!='pending' or any(request.get(k) for k in ('claimed_at','dispatched_at','owner','claim','run_id','receipt')):raise ValueError('原请求已被领取、派发或存在回执，不能切换执行。')
        request.update(status='cancelled',replacement_backend=backend,replacement_operation=operation_id)
        db.execute('UPDATE host_requests SET status=?,updated=?,document=? WHERE id=?',('cancelled',time.time(),json.dumps(request,ensure_ascii=False),request['id']))
    app.store.change(pid,lambda doc:doc.update(production_backend=backend))
    try:return request_design(app,dict(project_id=pid,backend=backend,background=True),operation_id)
    except Exception as exc:
        return dict(status='needs_attention',message='原未领取请求已撤回，已保存新的执行方式；启动未完成：'+str(exc)+'。请在原任务继续，未自动重试。')


def presentation(app,project):
    result=dict(production_route=readiness(app),prompt_history=[])
    result['production_route']['text_ready']=text_readiness(app)['ready']
    from connected_text_model import settings as connection_settings
    connected=connection_settings(app.root)
    result['production_route']['connection_capabilities']=dict(
        text='connected' if connected.get('enabled') else 'not_connected',
        vision='declared' if connected.get('model') in connected.get('vision_models',[]) else 'unverified',
        image='not_authorized_or_unverified',
        tools='native_discovery',
        message='对话连接不代表生图权限。检索、技能和本机工具按当前连接实际可用能力执行；生图需独立授权或明确选择外部Agent。')
    from image_handoff import text_route
    result['production_route']['handoff_ready']=bool(text_route(app))
    if not project:return result
    pid=project['id'];job=tracked_job(app,pid) or getattr(app,'configured_jobs',{}).get(pid)
    result['production_route']['project_backend']=app.store.get(pid).get('production_backend','auto')
    if job:result['configured_execution']=dict(copy.deepcopy(job),running=job['status'] in ('queued','running'))
    document=app.store.get(pid)
    settings=document['settings']
    result['execution_options']=dict(project_id=pid,input_revision=document['input_revision'],
        mode='original' if settings.get('prompt_mode')=='original' else 'organized' if settings.get('organize_prompt') else 'reviewed' if settings['review'] else 'compiled')
    for version in reversed(document['design_versions']):
        if version.get('source')!='agent_handoff':continue
        trace=version['prompt_engine'];source=version['provenance']
        result['prompt_history'].append(dict(task_id=version['id'],status='Agent 原图已回传',
            original=trace['original'],optimized=trace['optimized'],prompt=trace['prompt'],sha256=trace['sha256'],
            text_model=trace['text_model'],image_model=source.get('model') or source.get('tool')))
        if len(result['prompt_history'])>=12:break
    # Only task IDs already bound to this project's recorded steps are eligible.
    tasks=[]
    for step in reversed(document['runs']):
        tid=step.get('task_id')
        if not tid or tid in tasks:continue
        tasks.append(tid)
        if len(tasks)>=12:break
    from production_store import identifier
    for tid in tasks:
        try:
            identifier(tid);path=app.root/tid/'task.json'
            if path.is_symlink() or not path.is_file() or path.stat().st_size>4*1024*1024:continue
            task=json.loads(path.read_text(encoding='utf-8'))
            if task.get('project',{}).get('id')!=pid:continue
            compiled=task.get('prompt_execution',{});optimized=task.get('prompt_optimization',{})
            context=task.get('prompt_engine_context',{})
            result['prompt_history'].append(dict(task_id=tid,status=task.get('stage',task['status']),
                original=task['spec'].get('prompt',''),optimized=task.get('expanded_direction',''),
                prompt=compiled.get('prompt',''),sha256=compiled.get('sha256'),
                text_model=context.get('text_model'),image_model=context.get('image_model')))
        except (ValueError,OSError,KeyError,TypeError):continue
    database=app.root/'host-jobs/jobs.sqlite3'
    if database.is_file():
        db=sqlite3.connect('file:'+database.as_posix()+'?mode=ro',uri=True,timeout=2)
        try:jobs=[json.loads(row[0]) for row in db.execute('SELECT document FROM jobs WHERE project_id=? ORDER BY rowid DESC LIMIT 30',(pid,))]
        finally:db.close()
        seen=set();direct=[]
        for job in jobs:
            payload=job.get('payload',{});key=payload.get('prompt_request_key')
            if not key or key in seen:continue
            seen.add(key);trace=payload.get('prompt_engine');draft=payload.get('prompt_engine_image')
            if trace:
                record=dict(task_id=job['id'],status=job['status'],original=trace.get('original',''),optimized=trace.get('optimized',''),
                    prompt=trace.get('prompt',''),sha256=trace.get('sha256'),text_model=trace.get('text_model'),image_model=trace.get('image_model'))
            elif draft:
                target=draft['context'];record=dict(task_id=job['id'],status=job['status'],original=draft['payload']['prompt'],
                    optimized=job.get('result',{}).get('text',''),prompt='',text_model=target.get('text_model'),image_model=target.get('image_model'))
            else:continue
            direct.append(record)
        result['prompt_history']=(direct+result['prompt_history'])[:12]
    result['prompt_history']=result['prompt_history'][:12]
    return result
