"""Read-only plugin presentation, independent of legacy chat and host setup."""
import copy
import threading
import time
from production_panel import project_state

def _host_images_active(project, now):
    observed = sum(1 for row in project.get('host_image_calls', {}).values()
                   if row['revision'] == project['input_revision'] and row['status'] == 'running' and now < row['started'] + 7200)
    return observed + sum(1 for row in project.get('external_steps', {}).values()
               if row.get('input_revision') == project['input_revision']
               and row.get('status') == 'running' and row.get('lease_until', 0) > now
               and row.get('prompt_execution') and
               (row['prompt_execution'].get('target_tool') == 'image_gen.imagegen'
                or set(row.get('capabilities', ())).intersection(('image_generation','image_edit','image_editing','texture_view_edit')))
               and row.get('events') and row['events'][-1]['event'].get('phase') == 'executing')

def _status_presentation(value, *, sidebar=False):
    """UI status must not duplicate full execution files and model receipts.

    Original task facts remain in the store/tools. The workbench consumes only
    status and review fields here; returning every source image prompt and PNG
    binding twice on each poll stalls large animated projects.
    """
    result={k:v for k,v in value.items() if k!='facts'}
    facts=value.get('facts')
    if not sidebar and isinstance(facts,dict):
        result['facts']={k:v for k,v in facts.items() if k!='external_steps'}
        result['facts']['external_steps']=[{k:r[k] for k in ('id','status','input_revision','quality_contract','review','review_history') if k in r} for r in facts.get('external_steps',[])]
    return result


def _production_state(app, project, job, budget):
    from animation_surface import current_status
    from model_live_snapshot import snapshot as live_snapshot
    from production_store import execution_owner_alive
    lease = app.store.execution_lease(project['id'])
    try:
        live = live_snapshot(app.store, project['id'])
    except (OSError, ValueError, KeyError):
        live = None
    return current_status(project, job, budget, owner_alive=execution_owner_alive(lease), live_model=live)


def _sidebar_snapshot(app, jobs):
    # The SQLite revision also advances for external receipts written by other
    # processes. Keep summaries only; large prompts and files stay on demand.
    lock = vars(app).setdefault('_sidebar_lock', threading.Lock())
    with lock:
        now = time.time()
        previous = getattr(app, '_sidebar_cache', {})
        cache = {}
        rows = []
        tasks = images = 0
        with app.store.connect() as db:
            from collections import Counter
            from image_concurrency import active_internal
            internal=Counter(active_internal(db))
            index = db.execute('SELECT p.id,p.updated,l.updated,l.status FROM projects p '
                               'LEFT JOIN execution_leases l ON l.project_id=p.id ORDER BY p.updated DESC').fetchall()
        for pid, revision, lease_revision, lease_status in index:
            job = jobs.get(pid)
            model_file = app.store.directory(pid) / 'models' / '_live-session' / 'live-state.json'
            key = (revision, lease_revision, job, model_file.is_file())
            cached = previous.get(pid)
            if not cached or cached[0] != key or cached[1] <= now:
                doc = app.store.get(pid)
                expires = now + 2 if key[-1] or lease_status == 'active' else float('inf')
                for call in doc.get('host_image_calls', {}).values():
                    if call['status'] == 'running' and now < call['started'] + 7200:
                        expires = min(expires, call['started'] + 7200)
                for step in doc.get('external_steps', {}).values():
                    deadline = step.get('lease_until', 0)
                    if step.get('status') in ('running','claimed') and now < deadline < expires:
                        expires = deadline
                row = None
                if not doc.get('deleted_at'):
                    status = _status_presentation(_production_state(app, doc, job, {}), sidebar=True)
                    status['host_images_active'] = _host_images_active(doc, now)
                    row = dict(id=pid, title=doc['title'], phase=doc['phase'], updated_at=doc['updated_at'],
                               plugin_task=bool(doc.get('api_plugin')), pause_requested=bool(doc.get('pause_requested')),
                               production_status=status)
                cached = (key, expires, row)
            cache[pid] = cached
            row = cached[2]
            if row is not None:
                count = row['production_status']['host_images_active'] + internal.pop(pid,0)
                images += count
                tasks += int(count > 0)
                if len(rows) < 200:
                    rows.append(dict(row))
        app._sidebar_cache = cache
        return rows, dict(tasks=tasks+len(internal), images=images+sum(internal.values()))


def prompt_summary(step, compact):
    prompt=step['prompt_execution']
    if compact:
        prompt={k:prompt[k] for k in ('target_tool','status','prompt_sha256','request_id') if k in prompt}
    return dict(copy.deepcopy(prompt),step_id=step['id'],input_revision=step['input_revision'])


def prompt_detail(app, project_id, step_id):
    from pathlib import Path
    from task_review import _file_hash
    project=app.store.get(project_id)
    step=project.get('external_steps',{}).get(step_id)
    if not step or not step.get('prompt_execution'):
        raise ValueError('当前任务没有此提示词记录。')
    record=prompt_summary(step,False)
    base=app.store.directory(project_id).resolve()
    for reference in record.get('references',[]):
        path=Path(reference['path'])
        if path.resolve().is_relative_to(base) and path.is_file() and _file_hash(app,path)==reference['sha256']:
            reference['preview_file']=app.register_file(path)
    return record


def snapshot(app, project_id=None, *, compact_prompts=False):
    from creative_quality import presentation_app
    token=presentation_app.set(app)
    try:
        return _snapshot(app,project_id,compact_prompts=compact_prompts)
    finally:
        presentation_app.reset(token)

def image_timing(step):
    prompt = step.get('prompt_execution', {})
    if not prompt:
        return None
    dispatch = step.get('configured_dispatch', {})
    events = [entry['event'] for entry in step.get('events', [])]
    observed = next((event.get('observed_at') for event in events if event['phase'] == 'executing'), None)
    timing = dict(ready_at=step.get('created_at'), prompt_at=prompt.get('at'),
                  queued_at=dispatch.get('queued_at'), dispatched_at=dispatch.get('started_at') or observed,
                  provider_returned_at=step.get('tool_receipt', {}).get('provider_returned_at'),
                  host_tool_returned_at=step.get('tool_receipt', {}).get('host_tool_returned_at'),
                  first_partial_at=step.get('image_partial', {}).get('at'),
                  archived_at=step.get('returned_at'), reviewed_at=step.get('review', {}).get('at'))
    return dict(backend=prompt.get('target_tool'), **{key: value for key, value in timing.items() if value is not None})

def record_image_visible(store, pid, candidate_id, visible_at):
    import math
    from production_store import identifier
    identifier(pid)
    if (not isinstance(candidate_id, str) or len(candidate_id) != 64
            or type(visible_at) not in (int,float) or not math.isfinite(visible_at)
            or visible_at > time.time() + 2):
        raise ValueError('图片显示回执无效。')
    project = store.get(pid)
    step = next((row for row in project.get('external_steps', {}).values()
                 if row.get('candidate_id') == candidate_id and row['status'] == 'returned'
                 and row.get('prompt_execution')), None)
    if not step or visible_at < step['returned_at']:
        raise ValueError('显示回执须对应已归档的图片候选。')
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_image_visibility (project TEXT, candidate TEXT, '
                   'visible_at REAL NOT NULL, PRIMARY KEY(project,candidate))')
        db.execute('INSERT INTO browser_image_visibility VALUES (?,?,?) '
                   'ON CONFLICT(project,candidate) DO UPDATE SET visible_at=min(visible_at,excluded.visible_at)',
                   (pid,candidate_id,visible_at))
    return dict(recorded=True)


def image_preparation(document):
    context = document.get('workflow_context', {})
    if (document.get('phase') != 'draft' or document.get('active_workflow_run')
            or not context or document.get('api_plugin', {}).get('kind') not in ('image','posters','novel')):
        return None
    refs = context.get('reference_sources', [])
    pending = sum(ref['status'] == 'awaiting_observations' for ref in refs)
    search = context.get('web_search', {})
    if pending:
        label, detail = '正在准备参考图', f'已有 {len(refs)} 份参考记录，{pending} 份待绑定观察。'
    elif search.get('status') != 'completed':
        label, detail = '等待联网资料回执', '候选图将在资料和设计准备完成后派发。'
    elif not context.get('design_plan'):
        label, detail = '等待设计取舍回执', f'联网资料已登记，已绑定 {len(refs)} 份参考。'
    else:
        label, detail = '等待制作计划', '设计已登记，等待组合计划和图片工序。'
    return dict(label=label, detail=detail, last_progress_at=document.get('updated_at'),
                submitted_at=document.get('created_at'), search_at=search.get('recorded_at'),
                design_at=(context.get('design_plan') or {}).get('recorded_at'),
                reference_count=len(refs), pending_references=pending,
                references=[{key: ref.get(key) for key in ('id','role','purpose','status','bound_at')} for ref in refs])


def _snapshot(app, project_id=None, *, compact_prompts=False):
    from api_plugin import status
    from configured_production import all_jobs
    from production_budget import ProjectBudget
    import json
    # Selection files are atomically replaced by WorkbenchServer.select.
    # Rendering/compression may hold app.lock for minutes. A read-only HTTP
    # snapshot must not join that lock, nor mutate shared active selection.
    active=json.loads(app.active_file.read_text(encoding='utf-8')) if app.active_file.is_file() else copy.deepcopy(app.active)
    jobs=all_jobs(app);job_map={j['project_id']:j for j in jobs}
    projects, host_images = _sidebar_snapshot(app, job_map)
    known = {p['id'] for p in projects}
    if project_id and project_id not in known:
        raise ValueError('任务不在当前工作区。')
    selected = project_id or active.get('project_id')
    if selected not in known:
        selected = next((p['id'] for p in projects if p['plugin_task']), None)
    result = dict(schema=1, plugin=status(app), projects=projects, host_image_counts=host_images, selected=selected, jobs=jobs)
    if selected:
        document = app.store.get(selected)
        result['project_updated_at'] = document.get('updated_at')
        result['image_preparation'] = image_preparation(document)
        job = job_map.get(selected)
        result.update(project=project_state(app.store, selected, job),
            budget=ProjectBudget(app.store, selected).snapshot(),
            route=copy.deepcopy(document.get('api_plugin', document.get('execution_context', {}))),
            task_review=copy.deepcopy(document.get('task_review', {})),
            presentation=copy.deepcopy(document.get('workbench_presentation', {})),
            visual_prompts=[prompt_summary(step,compact_prompts) for step in document.get('external_steps',{}).values()
                            if step.get('prompt_execution')],
            job=job)
        from workbench_media import media
        result['images'], result['models'] = media(app, document)
        if document.get('rework_request'):
            from rework_state import candidate_binding
            request=document['rework_request'];rejected=candidate_binding(document)==request.get('rejected_binding')
            if rejected:
                for item in result['images']+result['models']:
                    if item.get('kind') not in ('model_progress','vfx_progress'):
                        item.update(rework_status='rejected_historical',accepted=False)
                        item['name']='历史被拒候选 · '+item.get('name','旧产物')
                        item.setdefault('notes',[]).append('保留用于对照；不是本次返工的新交付。')
        from plugin_artifacts import locations
        result['artifact_locations']=locations(app,selected)
        from animation_surface import snapshot as animations,current_status
        result['animations']=animations(app,selected,document)
        raw_status=_production_state(app,document,job,result['budget'])
        result['production_status']=_status_presentation(raw_status)
        result['production_status']['host_images_active'] = _host_images_active(document,time.time())
        for item in result['models']:
            if item.get('kind')=='model_progress':
                item['name']='Blender真实阶段 · '+(result['production_status'].get('label') or result['production_status']['status'])
                item['stage_review']=copy.deepcopy(document.get('model_stage_review',{}))
        if result['production_status'].get('rework_request') or result['production_status'].get('live_model'):
            result['project']['activity']=dict(status=result['production_status']['status'],
                label=result['production_status'].get('label'),detail=result['production_status'].get('detail'))
        if job:
            result['job']=dict(job,recorded_status=job['status'],status=result['production_status']['status'])
    if selected:
        from task_contracts import facts
        current=raw_status.get('facts') or facts(document,job)
        result['external_process']=[dict(id=r['id'],status=r['status'],input_revision=r['input_revision'],created_at=r.get('created_at'),lease_until=r.get('lease_until'),sequence=r.get('sequence',0),events=copy.deepcopy(r.get('events',[])),target_profile=copy.deepcopy(r.get('target_profile',{})),prompt_prepared=bool(r.get('prompt_execution')),files_count=len(r.get('files',[])),review=copy.deepcopy(r.get('review',{})),
            candidate_id=r.get('candidate_id'),failure=copy.deepcopy(r.get('failure')),model=r.get('tool_receipt',{}).get('version'),
            request_id=r.get('tool_receipt',{}).get('request_id'),returned_at=r.get('returned_at'),
            image_timing=image_timing(r)) for r in current['external_steps']]
        with app.store.connect() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='browser_image_visibility'").fetchone():
                visible = dict(db.execute('SELECT candidate,visible_at FROM browser_image_visibility WHERE project=?',(selected,)))
                for item in result['external_process']:
                    if item['image_timing'] and item['candidate_id'] in visible:
                        item['image_timing']['browser_visible_at'] = visible[item['candidate_id']]
        from composed_image_route import queued_status
        for external in result['external_process']:
            step=document['external_steps'].get(external['id'],{})
            marker=step.get('configured_dispatch')
            if marker:
                dispatch=queued_status(app.store,selected,dict(status='queued',step_id=external['id'],
                                      request_id=marker['request_id']),step=step)
                external['configured_dispatch']={k:dispatch[k] for k in ('status','request_id','error') if k in dispatch}
                external['configured_dispatch'].update({k:marker[k] for k in ('queued_at','started_at','finished_at') if k in marker})
                if dispatch['status']=='needs_reconciliation':
                    external['status']='needs_reconciliation'
        result['canvas_versions']={}
        for ident,versions in document.get('manual_canvas_exports',{}).items():
            if versions:
                latest=max(versions.values(),key=lambda row:row['revision'])
                result['canvas_versions'][ident]={k:latest[k] for k in ('revision','sha256','canvas','created_at')}
        # 当前分支仅为本地候选，不混入已审核的模型交付记录。
        from genesis_studio import present as present_genesis
        present_genesis(app,document,result)
        if document.get('host_image_calls'):
            from host_image_capture import present
            present(app, document, result)
        if result.get('job'):result['job'].update(review_status=current['review']['status'],review_outcome=current['review']['outcome'])
        from task_review import _file_hash
        from pathlib import Path
        for step in current['external_steps']:
            if step.get('status')!='returned':continue
            if any(m.get('candidate_id')==step['candidate_id'] for m in result['models']):continue
            preview=None;glb=None
            for file in step.get('files',[]):
                path=Path(file['file'])
                image=path.suffix.lower() in ('.png','.webp','.jpg','.jpeg')
                model=path.suffix.lower()=='.glb'
                # A timeline thumbnail does not consume ZIPs, atlases or every
                # sequence PNG. Download/acceptance routes verify those files
                # themselves. Hash only the actual preview/model selected here.
                if not ((image and preview is None) or (model and glb is None)):continue
                if path.is_file() and path.resolve().is_relative_to(app.store.directory(selected).resolve()) and _file_hash(app,path)==file['sha256']:
                    if image:preview=path
                    else:glb=path
            if (preview or glb) and not any(m.get('candidate_id')==step['candidate_id'] for m in result['models']):result['models'].append(dict(id=step['candidate_id'],candidate_id=step['candidate_id'],kind='model' if glb else 'external_preview',name='宿主候选 · '+step.get('review',{}).get('outcome','待审查'),preview_file=app.register_file(preview) if preview else None,glb_file=app.register_file(glb) if glb else None,accepted=False,notes=['当前预览/模型文件SHA已核对；下载文件、原生消费读回和整体作品验收分别检查。']))
        result['image_partials'] = []
        for step in current['external_steps']:
            partial = step.get('image_partial')
            if step['status'] != 'running' or not partial:
                continue
            try:
                result['image_partials'].append(dict(step_id=step['id'],
                    deliverable_id=step.get('target_profile', {}).get('deliverable_id'),
                    file_id=app.register_file(partial['path']), at=partial['at']))
            except (OSError, ValueError):
                pass
        if document.get('active_workflow_run'):
            from workflow_composition import snapshot as composed_state
            result['workflow']=composed_state(app,selected)
            labels={'awaiting_canvas':'等待本地画布操作','local_exported':'本地 PNG 已导出','awaiting_host':'按组合计划推进','completed':'已交付，待最终人工验收','needs_evidence':'需要补充审查证据','needs_reconciliation':'原请求待核对','budget_exhausted':'返工预算耗尽，尚未交付','review_invalidated':'审查已失效，尚未完成'}
            status=result['workflow']['status'];detail='当前可执行节点 '+str(len(result['workflow']['next_actions']))+' 项；不自动重发未知请求。'
            result['production_status'].update(status=status,label=labels.get(status,status),detail=detail)
            result['project']['activity']=dict(status=status,label=labels.get(status,status),detail=detail)
        for entry in result['projects']:
            if entry['id']==selected:
                entry['production_status']=_status_presentation(result['production_status'],sidebar=True)
                break
    return result


# Native controls are deliberately credential-free; the single manager owns images and secrets.
DESKTOP_FIELDS={
 'visible':dict(type='boolean',title='显示桌面丫鸭',description='隐藏时保留位置；启用映造后生效。'),
 'size':dict(type='integer',title='丫鸭大小（px）',minimum=96,maximum=320),
 'opacity':dict(type='integer',title='丫鸭不透明度（%）',minimum=30,maximum=100),
 'topmost':dict(type='boolean',title='保持置顶'),
 'locked':dict(type='boolean',title='锁定丫鸭位置'),
 'feed_enabled':dict(type='boolean',title='允许拖入喂图'),
 'auto_analyze':dict(type='boolean',title='喂图后自动分析',description='默认由 Codex Agent 看图提炼；结果只写入本地库，不推定喜欢。'),
 'analysis_concurrency':dict(type='integer',title='不同图片同时分析数',minimum=1,maximum=8,description='默认3；同图只发一次，未知结果单独隔离，不阻塞其他图片。'),
 'analysis_backend':dict(type='string',title='自动分析执行方式',enum=['codex_agent','internal_api'],description='codex_agent：当前 Codex（默认）；internal_api：映造内部 API。仅明确选择或宿主确实没有所需能力时使用已允许的内部服务。'),
 'open_after_feed':dict(type='boolean',title='喂图后打开审美库')}

def settings_properties():
    from plugin_settings_views import API_NATIVE,MODEL_NATIVE
    return dict(enabled=dict(type='boolean',title='启用映造',description='启用工作流与桌面入口；关闭不取消已接受任务。'),
        use_internal_api=dict(type='boolean',title='使用内部图片服务',description='开启后，新生图任务优先使用本机配置的图片 API。关闭时由宿主生图。两条路线共用制作工作台。'),
        image_concurrency=dict(type='integer',title='同时生图上限',minimum=0,maximum=64,description='所有项目共用。0 按本机资源自动计算，1–64 手动设置。达到上限的节点等待名额，各作品准备齐备后可独立入队。'),
        **{'desktop_'+k:copy.deepcopy(v) for k,v in DESKTOP_FIELDS.items()},
        **{k:copy.deepcopy(v[1]) for k,v in API_NATIVE.items()},
        **{k:copy.deepcopy(v[1]) for k,v in MODEL_NATIVE.items()})

def settings_read(app):
    from api_plugin import status
    from desktop_settings import read
    state=status(app);desktop=read(app.root)
    from plugin_settings_views import preferences,API_NATIVE,MODEL_NATIVE
    from model_service_settings import public_settings
    api=preferences(app);model=public_settings(app)
    api_values={k:((api['values'][field]=='1') if schema['type']=='boolean' else api['values'][field] or api['defaults'].get(field,'')) for k,(field,schema) in API_NATIVE.items()}
    def group(title,keys,tools=()):
        return dict(kind='group',title=title,items=[dict(kind='property',property=k) for k in keys]+list(tools))
    limit=state['image_concurrency']
    selection = '自动' if limit['selection'] == 0 else '手动'
    label=f"图片制作 · {selection}上限 {limit['effective']} 张 · 本机建议 {limit['recommended']} 张"
    return dict(image_concurrency=limit,schema=dict(type='object',properties=settings_properties()),
        values=dict(image_concurrency=limit['selection'],enabled=state['enabled'],use_internal_api=state['use_internal_api'],**{'desktop_'+k:desktop[k] for k in DESKTOP_FIELDS},**api_values,**{k:model[field] for k,(field,schema) in MODEL_NATIVE.items()}),
        layout=[group('映造',('enabled',)),
          group(label,('use_internal_api','image_concurrency','api_image_stream')),
          group('图片 API 与模型',tuple(key for key in API_NATIVE if key!='api_image_stream')),
          group('审美库 · 喂图与分析',tuple('desktop_'+k for k in ('feed_enabled','auto_analyze','analysis_backend','analysis_concurrency','open_after_feed'))),
          group('独立 3D 服务',tuple(MODEL_NATIVE)),
          group('丫鸭桌面入口',tuple('desktop_'+k for k in ('visible','size','opacity','topmost','locked')),
                (dict(kind='tool',tool='plugin_settings_reset_desktop',title='找回丫鸭'),)),
          group('完整设置',(),(dict(kind='tool',tool='plugin_settings_open',title='打开完整设置页',
                description='在浏览器标签页管理密钥、审美库、工作流、工作记忆与本地资料。'),))])

def settings_update(app,values):
    from desktop_settings import validate,update
    if not isinstance(values,dict) or not values or set(values)-set(settings_properties()):
        raise ValueError('插件设置项无效；密钥只在本机安全配置中填写。')
    schema=settings_properties()
    for key,value in values.items():
        field=schema[key];kind=field['type']
        if ((kind=='boolean' and type(value) is not bool) or (kind=='integer' and type(value) is not int)
            or (kind=='string' and not isinstance(value,str)) or ('enum' in field and value not in field['enum'])
            or ('minimum' in field and value<field['minimum']) or ('maximum' in field and value>field['maximum'])
            or (kind=='string' and (len(value)>field.get('maxLength',2048) or any(ord(c)<32 for c in value)))):
            raise ValueError('设置格式无效：'+field['title'])
    for key in ('enabled','use_internal_api'):
        if key in values and type(values[key]) is not bool:raise ValueError('插件开关须为布尔值。')
    desktop={key[8:]:value for key,value in values.items() if key.startswith('desktop_')}
    if desktop:validate(desktop)
    from plugin_settings_views import preferences,API_NATIVE,MODEL_NATIVE
    api={API_NATIVE[k][0]:('1' if v else '0') if API_NATIVE[k][1]['type']=='boolean' else v for k,v in values.items() if k in API_NATIVE}
    model={MODEL_NATIVE[k][0]:v for k,v in values.items() if k in MODEL_NATIVE}
    current=preferences(app) if api else None
    if api:preferences(app,'validate',api,current['revision'])
    if model:
        from model_service_settings import public_settings
        public_settings(app)  # Reject corrupt existing settings before any write.
    from api_plugin import configure,configure_internal_api
    if 'image_concurrency' in values:
        from image_concurrency import configure as configure_images
        configure_images(app.store,values['image_concurrency'])
    if desktop:update(app.root,desktop)
    if api:preferences(app,'save',api,current['revision'])
    if model:
        from model_service_settings import save_settings
        save_settings(app,model)
    if 'use_internal_api' in values:configure_internal_api(app,values['use_internal_api'])
    if 'enabled' in values:configure(app,values['enabled'])
    if desktop and getattr(app,'_plugin_live',False):
        from plugin_desktop import ensure
        ensure(app.root)
    return dict(values=settings_read(app)['values'])
