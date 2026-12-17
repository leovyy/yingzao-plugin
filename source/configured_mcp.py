"""Explicit software-service MCP adapter; durable receipts never replay model calls."""
import json
import time
import uuid


def _app(bridge):
    if not getattr(bridge, '_configured_app', None):
        from production_host_bridge import _ConfiguredApp
        bridge._configured_app = _ConfiguredApp(bridge)
    return bridge._configured_app


def status(bridge, project_id):
    bridge._require_session()
    from configured_production import tracked_job
    from production_budget import ProjectBudget
    app = _app(bridge)
    project = bridge.store.get(project_id)
    return dict(project_id=project_id, backend='configured_api', project=project,
                job=tracked_job(app, project_id), budget=ProjectBudget(bridge.store, project_id).snapshot(),
                automatic_replay=False, message='只核对原执行和产物，不调用模型、不重发。')


def start(bridge, requirement=None, *, project_id=None, title=None, style='', settings=None,
          assets=None, references=None, max_calls=24, max_images=8, idempotency_key=None,
          aesthetic_direction=None, design_input=None, workflow_kind=None,
          reference_files=None, _before_dispatch=None, layout_design=None):
    from execution_backend import context, digest
    from configured_production import readiness, request_design, tracked_job
    from creation_workflows import CATALOG, set_recipe
    from production_budget import ProjectBudget
    if _before_dispatch is None:bridge._require_session()
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 160:
        raise ValueError('软件服务启动必须提供1～160字的稳定idempotency_key；结果未知时沿原编号核对。')
    if assets is not None or references is not None or design_input is not None:
        raise ValueError('软件服务启动不接受assets/references/design_input；请先在原项目保存素材或参考，不会静默忽略。')
    if workflow_kind is not None and workflow_kind not in CATALOG:
        raise ValueError('创作类型无效。')
    context('configured_api', max_calls=max_calls, max_images=max_images)
    if settings is not None and not isinstance(settings, dict):
        raise ValueError('settings需为对象。')
    request = dict(requirement=requirement, project_id=project_id, title=title, style=style,
                   settings=settings, max_calls=max_calls, max_images=max_images,
                   aesthetic_direction=aesthetic_direction, workflow_kind=workflow_kind)
    if layout_design is not None:
        if _before_dispatch is None:raise ValueError('结构化布局由插件入口绑定。')
        from layout_first import normalize
        normalize(layout_design)
        request['layout_design']=layout_design
    fingerprint = digest(request)
    if reference_files:
        from api_plugin import _references
        reference_files=_references(reference_files)
        request['reference_files']=reference_files
        fingerprint=digest(request)
    app = _app(bridge)
    # Claim before any project mutation or dispatch, shared by all source connections.
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS configured_mcp_starts '
                   '(id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, project_id TEXT, receipt TEXT, created_at REAL NOT NULL)')
        db.execute('BEGIN IMMEDIATE')
        # Known pre-dispatch failures may be explicitly corrected with a new key.
        # In-flight, unknown and dispatched receipts keep their project claim.
        db.execute('DROP INDEX IF EXISTS configured_mcp_project')
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS configured_mcp_active_project ON configured_mcp_starts(project_id) "
                   "WHERE receipt IS NULL OR COALESCE(json_extract(receipt,'$.status'),'unknown') != 'not_started'")
        old = db.execute('SELECT fingerprint,project_id,receipt FROM configured_mcp_starts WHERE id=?', (idempotency_key,)).fetchone()
        if old:
            if old[0] != fingerprint:
                raise ValueError('同一启动编号不能绑定不同输入，未派发。')
            if not old[2]:
                return dict(project_id=old[1], backend='configured_api', status='needs_reconciliation',
                            idempotent=True, automatic_replay=False,
                            message='原启动结果尚未知；核对原项目，不自动重发。')
            return dict(json.loads(old[2]), idempotent=True, automatic_replay=False)
        if project_id and db.execute("SELECT id FROM configured_mcp_starts WHERE project_id=? AND "
                                    "(receipt IS NULL OR COALESCE(json_extract(receipt,'$.status'),'unknown') != 'not_started')", (project_id,)).fetchone():
            raise ValueError('原项目已绑定启动编号，请核对原回执，不用新编号重复启动。')
        db.execute('INSERT INTO configured_mcp_starts VALUES (?,?,?,?,?)',
                   (idempotency_key, fingerprint, project_id, None, time.time()))
    def receipt(value):
        with app.connection() as db:
            db.execute('UPDATE configured_mcp_starts SET project_id=?,receipt=? WHERE id=?',
                       (value.get('project_id'), json.dumps(value, ensure_ascii=False), idempotency_key))
        return value
    pid = project_id
    try:
        selected_settings=dict(bridge.store.get(pid)['settings'] if pid else {},**(settings or {}))
        if selected_settings.get('model_backend')=='meshy':
            raise ValueError('专用3D服务不经过2D设计或文字规划；请在原模型项目绑定已审独立视图后继续制作。未调用任何服务。')
        local_layout=layout_design is not None and not any(n['kind']=='image' for n in layout_design['nodes'])
        if not local_layout:
            route = readiness(app,require_review=_before_dispatch is None)
            if not route['configured_ready']:
                raise ValueError(route['message'])
        project = bridge.store.get(pid) if pid else bridge.store.create(requirement or '', title=title)
        pid = project['id']
        if requirement is not None and requirement != project['requirement']:
            raise ValueError('已有项目需求不能在接管时静默替换。')
        if any(project.get(k) for k in ('design_versions', 'assets', 'execution_context')) or bridge.store.execution_lease(pid):
            raise ValueError('原项目已有产物或执行，先核对原状态；本入口不会再次整项目生成。')
        if any(r.get('status') in ('running', 'uncertain') and not r.get('resolved') for r in project.get('runs', [])):
            raise ValueError('原项目存在在途或未知请求，请核对原执行。')
        previous = tracked_job(app, pid)
        if previous:
            raise ValueError('原项目已有软件服务执行记录；请用get_configured_project核对，不重复启动。')
        clean = dict(project['settings'], mode='live')
        clean.update(settings or {})
        if clean.get('search_query') is None:
            clean['search_query'] = ''
        # Validate every setting before changing the saved project.
        clean = bridge.store.settings(clean)
        if aesthetic_direction is not None:
            from aesthetic_direction import normalize
            if not isinstance(aesthetic_direction, dict):
                raise ValueError('审美方向需为对象。')
            normalize(**aesthetic_direction)
        bridge.store.update_input(pid, requirement=project['requirement'], title=project['title'],
                                  style=style or project['style'], settings=clean)
        if workflow_kind is not None:
            set_recipe(bridge.store, pid, workflow_kind)
        if reference_files:
            from PIL import Image
            from api_plugin import _references
            for ref in _references(reference_files):
                with Image.open(ref['path']) as image:
                    bridge.store.add_images(pid,[image],role=ref['role'])
            bridge.store.change(pid,lambda doc:doc.update(plugin_reference_sources=reference_files))
        if aesthetic_direction is not None:
            from aesthetic_direction import save_direction
            save_direction(bridge.store, pid, **aesthetic_direction)
        if layout_design is not None:
            from layout_first import bind
            bind(bridge.store,pid,layout_design)
        budget = ProjectBudget(bridge.store, pid)
        limits = budget.snapshot()['limits']
        # Never raise an already stricter project limit merely by selecting a route.
        budget.configure(max_calls=min(max_calls, limits['max_calls'] or max_calls),
                         max_images=min(max_images, limits['max_images'] or max_images))
        with app.connection() as db:
            db.execute('UPDATE configured_mcp_starts SET project_id=? WHERE id=?', (pid, idempotency_key))
        job_id = uuid.uuid4().hex
        prepared=_before_dispatch(pid) if _before_dispatch is not None else None
        result = prepared if prepared is not None else request_design(app, dict(project_id=pid, backend='configured_api', background=True), job_id)
        return receipt(dict(result, project_id=pid, backend='configured_api', idempotency_key=idempotency_key,
                            idempotent=False, automatic_replay=False))
    except Exception as exc:
        # Preserve ambiguity if the service created a job before raising.
        job = tracked_job(app, pid) if pid else None
        receipt(dict(project_id=pid, backend='configured_api', status='needs_reconciliation' if job else 'not_started',
                     error=str(exc)[:1200], job_id=job.get('id') if job else None, automatic_replay=False))
        raise
