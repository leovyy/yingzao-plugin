"""Run a sealed image node through the project's configured image service."""
import hashlib
import os
import sqlite3
import threading
import time
from pathlib import Path

from task_contracts import digest, input_binding
from workflow_composition import MODE, advance, start

TOOL = 'yingzao.configured_image'


def dispatch_preview(app, prepared):
    """Describe the configured send, without loading credentials or contacting a service."""
    from urllib.parse import urlsplit
    from api_settings import _read
    from configured_production import settings_path
    from provider_config import DEFAULT_BASE_URL, validate_base_url

    settings = (_read(settings_path(app)) or {}).get('settings', {})
    base = validate_base_url(settings.get('IMAGE_ROBOT_BASE_URL') or DEFAULT_BASE_URL)
    args = prepared['tool_arguments']
    reference_by_path = {str(Path(row['path']).resolve()): row for row in prepared['references']}
    files = []
    for value in args.get('referenced_image_paths', []):
        path = Path(value).resolve()
        row = reference_by_path.get(str(path))
        if row is None:
            raise ValueError('送模参考未绑定当前工序。')
        files.append(dict(name=path.name, role=row.get('role'), sha256=row['sha256']))
    return dict(service_host=urlsplit(base).netloc, service_kind='openai' if base == DEFAULT_BASE_URL else 'configured_relay',
                model=settings.get('OPENAI_IMAGE_MODEL') or 'gpt-image-1',
                endpoint='images/edits' if files else 'images/generations', uploads=files,
                sends_prompt=True, prompt_sha256=prepared['prompt_sha256'], model_calls=0,
                instruction='核对实际接收端、需求、参考用途和现有授权。配置地址只是当前设置，不能证明用户同意向该服务发送本地素材。')


def required(project):
    plugin = project.get('api_plugin', {})
    return (plugin.get('kind') in ('image', 'posters', 'novel')
            and project['settings'].get('requires_image_generation', True))


def handoff(app, project):
    pid = project['id']
    route = project['api_plugin']['route']
    plan = project.get('work_plan', {})
    if plan.get('mode') != MODE or plan.get('requirement_digest') != digest(input_binding(project)):
        return dict(status='composition_required', project_id=pid, backend=route,
                    model_calls=0, dispatched=False, internal_api_calls=0,
                    next_action='plugin_workflow(compose)',
                    instruction='按每件作品指定画布、展示尺寸、参考及风格分工，compose 后 start。首图前编入结构、材质、噪点与边缘控制；首图后逐区 diagnose、返修、审查、导出和压缩。')
    run = (advance(app, pid) if project.get('active_workflow_run') == digest(
        [pid, plan['sha256'], digest(input_binding(project))])[:32] else start(app, pid))
    return dict(status=run['status'], project_id=pid, backend=route, workflow=run,
                model_calls=0, instruction='按 next_actions 执行。内部路线的生图节点 claim 后用 prompt 绑定 yingzao.configured_image，再用 plugin_render(background=true, step_id=该工序) 提交，然后用同一 request_id 核对回执。')


class ImageCapacityUnavailable(ValueError):
    pass


def validate_prompt(prepared):
    from output_size import normalize_size

    args = prepared['tool_arguments']
    if prepared['target_tool'] != TOOL or set(args) - {'prompt', 'referenced_image_paths', 'size', 'background', 'quality'}:
        raise ValueError('内部生图节点支持 size、background、quality 和本款绑定的参考图。')
    if prepared.get('supporting_inputs'):
        raise ValueError('参考图未绑定到当前作品。请在组合计划的 reference_sha256 填写本款参考图，或移除额外路径。')
    if args.get('background') not in (None, 'auto', 'opaque', 'transparent'):
        raise ValueError('图片背景参数无效。')
    if len(args.get('referenced_image_paths', [])) > 5 or len(args['prompt']) > 32000:
        raise ValueError('内部图片服务最多接收五张参考图和 32000 字符提示词。')
    return normalize_size(args.get('size', 'auto'))


def can_correct_prompt(row):
    marker = row.get('configured_dispatch', {})
    return (marker.get('finished', {}).get('status') == 'not_started'
            and not marker.get('sending') and not row['events'])


def queued_status(store, project_id, receipt, *, step=None, use_finished=True):
    from production_store import execution_owner_alive
    if step is None:
        step = store.get(project_id).get('external_steps', {}).get(receipt['step_id'], {})
    marker = step.get('configured_dispatch') or {}
    if marker.get('request_id') != receipt['request_id']:
        return dict(receipt, status='needs_reconciliation')
    if use_finished and marker.get('finished'):
        return dict(receipt, **marker['finished'])
    if step.get('status') == 'returned':
        return dict(receipt, status='node_returned', model_calls=1)
    if execution_owner_alive(marker) is False:
        if marker.get('finished'):
            return dict(receipt, **marker['finished'])
        if marker.get('sending'):
            return dict(receipt, status='needs_reconciliation')
        return dict(receipt, status='not_started', error='原工作进程退出，尚未发送。')
    if marker.get('sending') or step.get('status') == 'running':
        if step.get('lease_until', 0) and step['lease_until'] <= time.time():
            return dict(receipt, status='needs_reconciliation',
                        error='原生图工序已超过执行租约，缺少完整保存回执。请核对原请求和本地文件。')
        return dict(receipt, status='running')
    return receipt


def render(app, project, *, step_id=None, completion=None, request_id=None):
    from workflow_composition import execution_lock

    result = handoff(app, project)
    if project['api_plugin']['route'] != 'configured_api':
        return result
    pid = project['id']
    selected = None
    with execution_lock(app,pid):
        latest = app.store.get(pid)
        for action in result.get('workflow', {}).get('next_actions', []):
            if action['unit'] not in ('host_image', 'host_artifact_refine'):
                continue
            sid = action['step_id']
            if step_id is not None and sid != step_id:
                continue
            step = latest['external_steps'][sid]
            if step['status'] != 'claimed' or not step.get('prompt_execution'):
                continue
            marker = step.get('configured_dispatch')
            if marker and queued_status(app.store,pid,dict(status='queued',step_id=sid,
                    request_id=marker['request_id']),step=step)['status'] != 'not_started':
                continue
            selected = step
            if completion:
                return enqueue(app,pid,step,request_id,completion)
            break
    if selected:
        return dict(dispatch(app,pid,selected),backend='configured_api')
    if step_id is not None:
        return dict(status='not_started', project_id=pid, step_id=step_id, model_calls=0,
                    error='该节点未完成领取与提示词绑定，或已有执行请求。')
    return result


def enqueue(app, pid, step, request_id, completion):
    from production_store import _process_state
    sid = step['id']
    owner = os.getpid()
    marker = dict(request_id=request_id, queued_at=time.time(),
                  owner_identity=dict(pid=owner, started=_process_state(owner)[1]))
    app.store.change(pid,lambda doc: doc['external_steps'][sid].update(configured_dispatch=marker))
    receipt = dict(status='queued', project_id=pid, step_id=sid, request_id=request_id,
                   queued_at=marker['queued_at'], backend='configured_api', model_calls=0)

    def finish(result):
        def record(doc):
            current = doc['external_steps'][sid]['configured_dispatch']
            if current['request_id'] == request_id:
                current['finished'] = {k: result[k] for k in ('status','model_calls','error') if k in result}
                current['finished_at'] = time.time()
        app.store.change(pid,record)
        completion(dict(receipt,**result))

    def work():
        try:
            while True:
                try:
                    result = dispatch(app,pid,step,request_id=request_id)
                    break
                except ImageCapacityUnavailable:
                    time.sleep(.25)
        except Exception as exc:
            row = app.store.get(pid)['external_steps'][sid]
            current = row['configured_dispatch']
            if row['status']=='returned':
                result = dict(status='node_returned', model_calls=1, warning=str(exc)[:1200])
            else:
                result = dict(status='needs_reconciliation' if current.get('sending') else 'not_started',
                              error=str(exc)[:1200])
        finish(result)

    try:
        threading.Thread(target=work,daemon=True,name='Yingzao-Configured-Image').start()
    except RuntimeError as exc:
        result = dict(status='not_started',error=str(exc))
        finish(result)
        return dict(receipt,**result)
    return receipt


def dispatch(app, pid, step, *, request_id=None):
    from api_plugin import status
    from configured_production import configuration
    from external_steps import operate
    from production_budget import ProjectBudget
    from provider_extras import _validate_image, edit_image
    from robot import Provider
    from workflow_composition import execution_lock

    sid = step['id']
    args = step['prompt_execution']['tool_arguments']
    prepared = step['prompt_execution']
    size = validate_prompt(prepared)
    refs = {str(Path(r['path']).resolve()): r['sha256'] for r in prepared['references']}
    reference_paths = []
    for path in args.get('referenced_image_paths', []):
        key = str(Path(path).resolve())
        if key not in refs:
            raise ValueError('图片没有绑定当前节点。')
        reference_paths.append(key)
    background = args.get('background')
    options = {'background': background} if background is not None else {}
    with execution_lock(app,pid):
        current = app.store.get(pid)
        settings = current['api_plugin']
        if (settings['route'] != 'configured_api' or
            not (status(app)['use_internal_api'] or settings.get('routing_decision',{}).get('reason')=='host_image_capability_unsupported')):
            raise ValueError('内部服务当前未启用。')
        active = current['external_steps'][sid]
        marker = active.get('configured_dispatch')
        if current.get('pause_requested') or active['status'] != 'claimed':
            raise ValueError('节点已暂停或已派发，核对原回执。')
        if active.get('prompt_execution') != prepared:
            raise ValueError('节点提示词已修正，请使用当前绑定提交。')
        if active.get('lease_until',0) <= time.time():
            raise ValueError('节点领取已过期，请核对原工序。')
        if marker and marker['request_id'] != request_id:
            previous = queued_status(app.store,pid,dict(status='queued',step_id=sid,request_id=marker['request_id']),step=active)
            if previous['status'] != 'not_started':
                raise ValueError('节点已有后台派发请求。')
        budget = ProjectBudget(app.store,pid)
        call_id = 'composed:'+step['attempt_id']
        token = step['claim_token']
        event = dict(phase='executing',scene_id=step['scene_id'],session_id=step['session_id'],observed_at=time.time())
        from image_concurrency import reserve, update_slot
        now = time.time()
        with app.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not reserve(db,pid,sid,now+active['lease_seconds'],now):
                raise ImageCapacityUnavailable('图片并发已满。')
        reserved = False
        try:
            from external_steps import _verify_prompt_images
            _verify_prompt_images(prepared)
            inputs = []
            for path in reference_paths:
                data = Path(path).read_bytes()
                if hashlib.sha256(data).hexdigest() != refs[path]:
                    raise ValueError('节点参考图已经变化。')
                _validate_image(data)
                inputs.append(data)
            values, config = configuration(app)
            from provider_features import image_options
            if 'quality' in args:
                config = dict(config, quality=args['quality'])
            explicit_quality = image_options(config)
            provider = Provider(config,credential=values.get('OPENAI_API_KEY',''))
            if not config.get('live_available'):
                raise ValueError('内部图片服务未配置。')
            reserved = budget.reserve(call_id,'image',config.get('image_reserve'))['dispatch_allowed']
            if not reserved:
                raise ValueError('节点已有调用记录，不重复派发。')
            if request_id:
                app.store.change(pid,lambda doc:doc['external_steps'][sid]['configured_dispatch'].update(sending=True,started_at=time.time()))
            operate(app.store,pid,'progress',sid,claim_token=token,sequence=active['sequence']+1,event=event)
        except Exception:
            if reserved:
                budget.fail(call_id,'not_sent')
            if request_id:
                app.store.change(pid,lambda doc:doc['external_steps'][sid]['configured_dispatch'].update(sending=False))
            with app.store.connect() as db:
                update_slot(db,pid,sid)
            raise
    try:
        if config.get('image_stream') is True:
            def on_partial(data, index):
                if index != 0:
                    return
                from io import BytesIO
                from PIL import Image
                path = app.store.file(pid, 'composed-images/' + step['attempt_id'] + '-partial.png')
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix('.tmp')
                try:
                    with Image.open(BytesIO(data)) as image:
                        image.thumbnail((960,960), Image.Resampling.LANCZOS)
                        image.save(temporary, 'PNG', compress_level=1)
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)

                def record(doc):
                    row = doc['external_steps'][sid]
                    if row['status'] == 'running' and row['attempt_id'] == step['attempt_id']:
                        row['image_partial'] = dict(path=str(path), at=time.time())

                app.store.change(pid, record)

            options['on_partial'] = on_partial
        data,usage = (edit_image(provider,args['prompt'],size,inputs[0],reference_images=inputs[1:],**options)
                      if inputs else provider.image(args['prompt'],size,**options))
        provider_returned_at = time.time()
    except Exception as exc:
        from errors import provider_error
        error = provider_error(exc, 'image')
        budget.fail(call_id,error.outcome)
        def record_failure(doc):
            doc['external_steps'][sid].update(
                status='needs_reconciliation' if error.outcome=='unknown' else 'failed',
                failure=error.as_dict())
        app.store.change(pid,record_failure)
        if error.outcome != 'unknown':
            from image_concurrency import update_slot
            with app.store.connect() as db:
                update_slot(db,pid,sid)
                db.execute('DELETE FROM external_scene_leases WHERE token=?',(token,))
        return dict(status='needs_reconciliation' if error.outcome=='unknown' else 'needs_attention',
                    project_id=pid,step_id=sid,error=error.as_dict(),model_calls=1,
                    workflow=advance(app,pid))
    try:
        with execution_lock(app,pid):
            budget.finish(call_id,usage)
            archive_response(app,pid,step,data,call_id,config,size,len(inputs),explicit_quality,
                             provider_returned_at=provider_returned_at)
    except (OSError, ValueError, sqlite3.Error) as exc:
        if app.store.get(pid)['external_steps'][sid]['status'] == 'returned':
            return dict(status='node_returned',project_id=pid,step_id=sid,model_calls=1)
        failure = dict(stage='archive', provider_returned=True,
                       message=f'图片服务已返回，映造保存或登记产物失败：{exc}'[:1200])
        path = app.store.file(pid,'composed-images/'+step['attempt_id']+'.png')
        if path.is_file():
            failure['raw_file'] = str(path)
        with app.store.connect() as db:
            update_slot(db,pid,sid)
        app.store.change(pid,lambda doc: doc['external_steps'][sid].update(
            status='needs_reconciliation', failure=failure))
        return dict(status='needs_reconciliation',project_id=pid,step_id=sid,
                    model_calls=1,error=failure)
    return dict(status='node_returned',project_id=pid,model_calls=1,workflow=advance(app,pid))


def archive_response(app, pid, step, data, call_id, config, size, reference_count, explicit_quality,
                     *, provider_returned_at=None):
    from external_steps import operate

    sid = step['id']
    prepared = step['prompt_execution']
    path=app.store.file(pid,'composed-images/'+step['attempt_id']+'.png')
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(data)
    temporary.replace(path)
    surface = step.get('surface_contract') or step.get('target_profile', {}).get('surface_contract', {})
    region_proof = None
    if surface.get('preserve_outside'):
        from surface_refinement import apply_locked_regions
        data, region_proof = apply_locked_regions(data, surface)
        path = path.with_name(path.stem+'-regions.png')
        temporary = path.with_suffix('.tmp')
        temporary.write_bytes(data)
        temporary.replace(path)
    sha=hashlib.sha256(data).hexdigest()
    from code_assets import code_asset
    from PIL import Image
    with Image.open(path) as picture:
        returned_size = list(picture.size)
    receipt=dict(application=TOOL,operation_id=sid,request_id=call_id,version=config['models']['image'],
                 provider_image_request=dict(endpoint='images/edits' if reference_count else 'images/generations',
                     requested_size=size,returned_size=returned_size,reference_count=reference_count,**explicit_quality),
                 implementation_sha256=hashlib.sha256(code_asset('composed_image_route.py').read_bytes()).hexdigest(),
                 prompt_sha256=prepared['prompt_sha256'],tool_arguments=prepared['tool_arguments'])
    if provider_returned_at is not None:
        receipt['provider_returned_at'] = provider_returned_at
    if region_proof:
        receipt['region_composition'] = region_proof
    operate(app.store,pid,'submit',sid,claim_token=step['claim_token'],
            files=[dict(path=str(path),sha256=sha,format='png')],tool_receipt=receipt)

