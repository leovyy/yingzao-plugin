"""Bounded, durable DAG execution over sealed native adapters and real receipts."""
import copy,hashlib,json,os,threading,time,uuid,zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from work_library import compile_plan,default_plan,UNITS,catalog

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def database(app):
    with app.connection() as db:db.execute('CREATE TABLE IF NOT EXISTS workflow_runs(id TEXT PRIMARY KEY,project_id TEXT,document TEXT NOT NULL)')

def save(app,run,preserve_control=True):
    database(app)
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT document FROM workflow_runs WHERE id=?',(run['id'],)).fetchone()
        if old and preserve_control:run['control']=json.loads(old[0])['control']
        db.execute('INSERT OR REPLACE INTO workflow_runs VALUES(?,?,?)',(run['id'],run['project_id'],json.dumps(run,ensure_ascii=False)))

def runs(app,pid=None):
    database(app)
    with app.connection() as db:
        scope=' WHERE project_id=?' if pid else ''
        params=(pid,) if pid else ()
        rows=db.execute('SELECT document FROM workflow_runs WHERE ('
                        "json_extract(document,'$.status') IN ('running','paused','needs_attention','awaiting_host','needs_evidence','needs_reconciliation','budget_exhausted') "
                        'OR rowid IN (SELECT rowid FROM workflow_runs'+scope+' ORDER BY rowid DESC LIMIT 30))'
                        +(' AND project_id=?' if pid else '')+' ORDER BY rowid DESC', params+params).fetchall()
    result=[json.loads(r[0]) for r in rows]
    from production_store import _process_state
    for run in result:
        if run.get('mode')=='host_composed_v1':continue  # Event-driven host receipts outlive the CLI process.
        if run['status'] in ('running','paused'):
            owner=run['owner'];alive,stamp=_process_state(owner['pid'])
            if alive is False or (alive is True and stamp is not None and owner['started'] is not None and stamp!=owner['started']):
                run.update(status='needs_attention',message='上次执行已中断。请核对已保存的步骤和原返；不会自动重发模型。');save(app,run)
    return result

def set_plan(app,pid,value,expected_revision=None):
    plan=compile_plan(value,pid)
    for node in plan['nodes']:app.store.get(node['project_id'])
    if any(r['status'] in ('running','paused','needs_attention','awaiting_host','needs_evidence','needs_reconciliation','budget_exhausted') for r in runs(app,pid)):raise ValueError('请先处理原流程，不覆盖正在执行或待核对的计划。')
    def update(project):
        if expected_revision is not None and project['input_revision']!=expected_revision:raise ValueError('项目已更新，请刷新流程。')
        project['work_plan']=plan
        app.store.event(project,'已保存组合流程：'+plan['title'])
    app.store.change(pid,update)
    return plan


def start_many(app,pids):
    if not isinstance(pids,list) or not pids or len(pids)!=len(set(pids)):raise ValueError('请提供不同的真实任务编号。')
    results=[]
    for pid in pids:
        try:results.append(dict(project_id=pid,**start(app,pid)))
        except (ValueError,OSError) as exc:results.append(dict(project_id=pid,status='not_started',message=str(exc)))
    return dict(tasks=results,message='独立任务可同时推进；生图按共享上限派发，未启动项保留具体原因。')

def control(app,pid,command):
    if command not in ('pause','resume','cancel'):raise ValueError('流程控制无效。')
    if app.store.get(pid).get('active_workflow_run'):
        from workflow_composition import _load,advance,snapshot,execution_lock
        with app.lock,execution_lock(app,pid):
            run=_load(app,pid)
            if run:
                run['control']=command;run['status']='paused' if command=='pause' else 'cancelled' if command=='cancel' else 'awaiting_host'
                save(app,run,preserve_control=False)
                return advance(app,pid) if command=='resume' else snapshot(app,pid)
    with app.lock:
        runs(app,pid)
        with app.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            values=[json.loads(r[0]) for r in db.execute('SELECT document FROM workflow_runs WHERE project_id=? ORDER BY rowid DESC',(pid,))]
            run=next((r for r in values if r['status'] in ('running','paused','needs_attention')),None)
            if not run:raise ValueError('没有可控制的活动流程。中断后的未知请求须先核对。')
            if run['status']=='needs_attention':
                if command!='cancel':raise ValueError('中断记录需要先核对原返。可停止原流程后，用“当前作品”节点整理已确认产物；不会再次派发旧模型请求。')
                run.update(status='cancelled',message='已停止后续步骤，原返与待核对记录保留；没有撤回已派发的模型请求。')
                for step in run['nodes'].values():
                    if step['status'] in ('queued','blocked'):step['status']='cancelled'
            run['control']=command
            db.execute('UPDATE workflow_runs SET document=? WHERE id=?',(json.dumps(run,ensure_ascii=False),run['id']))
    return dict(id=run['id'],command=command,message='在步骤边界处理；已派发的请求继续保存原返。')

def _model_route(app,pid=None,selected=None):
    from agent_delivery import binding
    from host_connections import connections
    from configured_production import configuration
    if selected is None:selected=app.store.get(pid).get('production_backend','auto') if pid else 'auto'
    if selected not in ('auto','host_session','configured_api','connected_model'):raise ValueError('制作来源无效。')
    if selected=='connected_model':raise ValueError('此任务选择已连接模型，请在本任务对话继续由活动模型自主执行；没有转交外部Agent或软件API。')
    if selected=='configured_api':
        values,config=configuration(app)
        return 'configured_api',hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()
    target=binding(app.root).get('thread_id')
    if target:return 'host_session',hashlib.sha256(target.encode()).hexdigest()
    hosts=connections(app.root)
    if hosts:return 'host_session',hashlib.sha256(json.dumps(sorted(hosts,key=lambda h:h.get('id','')),sort_keys=True).encode()).hexdigest()
    if selected=='host_session':raise ValueError('当前任务选择了外部 Agent，但没有可用连接；未改用软件服务。')
    values,config=configuration(app)
    # Compare the complete local configuration without persisting credentials.
    return 'configured_api',hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()

def unfinished_request(db,pid):
    return db.execute("SELECT id,status FROM host_requests WHERE json_extract(document,'$.project_id')=? "
                      "AND json_extract(document,'$.kind') IN ('design','image_handoff') "
                      "AND (status IN ('preparing','pending','claimed') OR (status='needs_attention' "
                      "AND ((json_extract(document,'$.dispatched_at') IS NOT NULL AND json_extract(document,'$.receipt.size_mismatch') IS NULL) "
                      "OR json_extract(document,'$.optimization_outcome')='unknown'))) "
                      "ORDER BY updated DESC LIMIT 1",(pid,)).fetchone()


def shortcut(app,pid,command):
    if command not in ('resume','restart'):
        raise ValueError('任务操作无效。')
    with app.lock:
        project=app.store.get(pid)
        active=next((r for r in runs(app) if pid in r['bindings'] and r['status'] in ('running','paused')),None)
        if active:
            if command=='resume' and active['status']=='paused' and active['project_id']==pid:
                return control(app,pid,'resume')
            return dict(id=active['id'],status=active['status'],message='原流程仍在进行，请查看任务中心；未重新派发。')
        with app.connection() as db:
            request=unfinished_request(db,pid)
        if request:
            request_id,status=request
            return dict(request_id=request_id,status=status,message='原制作请求仍在等待或需要核对，请查看任务中心；未重新派发。')
        if app.store.execution_lease(pid) or any(r['status'] in ('running','uncertain') and not r.get('resolved') for r in project['runs']):
            raise ValueError('原执行仍在制作或结果待核对，请在任务中心处理原执行。')
        plan=default_plan(project)
        if command=='resume' and any(n['unit']=='generate' for n in plan['nodes']):
            raise ValueError('当前没有可继续检查的作品。请点击「重新开始」按原需求制作。')
        return start(app,pid,replacement_plan=plan)


def start(app,pid,*,replacement_plan=None,backend=None):
    if app.store.get(pid).get('work_plan',{}).get('mode')=='host_composed_v1':
        from workflow_composition import start as host_start
        return host_start(app,pid)
    with app.lock:
        project=app.store.get(pid);plan=replacement_plan or project.get('work_plan') or default_plan(project)
        # Revalidate stored contracts; never trust a file edited outside this app.
        plan=compile_plan(dict(title=plan['title'],concurrency=plan.get('concurrency','auto'),nodes=[{k:n[k] for k in ('id','unit','project_id','depends_on')} for n in plan['nodes']]),pid)
        active=[r for r in runs(app) if r['status'] in ('running','paused','needs_attention')]
        targets={n['project_id'] for n in plan['nodes']}
        def replaceable(run):
            return (replacement_plan is not None and run['status']=='needs_attention' and run['project_id']==pid
                    and set(run['bindings'])=={pid})
        if any(targets.intersection(r['bindings']) and not replaceable(r) for r in active):raise ValueError('目标项目已有活动或待核对流程，请处理原流程，不重复派发。')
        from creation_workflows import resolve,story_prompt
        for target in targets:
            p=app.store.get(target)
            if resolve(p)['kind'] in ('game_ui','models','vfx'):raise ValueError('游戏、3D 与特效继续使用原生专用制作及验收工具；当前自动组合交付适用于图片、海报、小说配图与动作帧。')
            story_prompt(p)
        if len(targets)==1:
            for target in {n['project_id'] for n in plan['nodes'] if n['unit']=='current_images'}:
                try:
                    _images(app,target)
                except (OSError,ValueError) as exc:
                    title=app.store.get(target)['title']
                    raise ValueError(f'「{title}」无法使用“当前作品”节点。{exc} 请先制作或导入原图，再检查和交付。') from exc
        route,fingerprint=_model_route(app,pid,selected=backend)
        generators={n['project_id'] for n in plan['nodes'] if n['unit']=='generate'}
        if generators:
            if route=='configured_api':
                from configured_production import readiness
                if not readiness(app)['configured_ready']:raise ValueError('当前内部服务尚未就绪，未改用宿主。')
            else:
                available=next(n for n in catalog(app)['units'] if n['id']=='generate')
                if available['status'] not in ('ready','awaiting_host'):raise ValueError('当前模型没有就绪的实际生图能力，请连接 Agent 或配置内部 API。')
            for target in generators:
                p=app.store.get(target)
                if p.get('execution_context') or app.store.execution_lease(p['id']) or p.get('assets') or p.get('design_versions'):raise ValueError('制作节点需要未开始的新任务；已有原返请使用“当前作品”节点。')
        from production_store import _process_state
        run=dict(id=uuid.uuid4().hex,project_id=pid,plan=plan,bindings={t:app.store.get(t)['input_revision'] for t in targets},route=route,route_fingerprint=fingerprint,
                 owner=dict(pid=os.getpid(),started=_process_state(os.getpid())[1]),created_at=time.time(),status='running',control='resume',nodes={n['id']:dict(status='queued') for n in plan['nodes']})
        with app.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if any(unfinished_request(db,target) for target in generators | ({pid} if replacement_plan is not None else set())):
                raise ValueError('原制作请求仍在等待或需要核对，请查看任务中心。')
            existing=[json.loads(row[0]) for row in db.execute('SELECT document FROM workflow_runs')]
            if any(r['status'] in ('running','paused','needs_attention') and targets.intersection(r['bindings']) and not replaceable(r) for r in existing):raise ValueError('另一连接刚刚启动了此项目，请使用原流程。')
            for old in existing:
                if replaceable(old):
                    old.update(status='cancelled',control='cancel',message='已启动接续流程，原步骤与结果保留。')
                    db.execute('UPDATE workflow_runs SET document=? WHERE id=?',(json.dumps(old,ensure_ascii=False),old['id']))
            db.execute('INSERT INTO workflow_runs VALUES(?,?,?)',(run['id'],pid,json.dumps(run,ensure_ascii=False)))
        if backend is not None:
            for target in targets:app.store.change(target,lambda p:p.update(production_backend=route))
        thread=threading.Thread(target=_run,args=(app,run),daemon=True,name='Yingzao-Workflow')
        if not hasattr(app,'workflow_threads'):app.workflow_threads=[]
        app.workflow_threads=[t for t in app.workflow_threads if t.is_alive()]+[thread]
        thread.start()
    return dict(id=run['id'],status='running',message='流程已启动；每一步按实际回执更新。')

def _images(app,pid):
    from creation_workflows import resolve
    from creative_delivery import delivery_pixels,sources
    project,rows=sources(app,pid)
    animation=resolve(project)['kind']=='animation'
    images=[]
    for r in rows:
        expected,accepted=delivery_pixels(project,r['asset'],r['version'])
        images.append(dict(path=str(r['path']),sha256=r['version']['sha256'],project_id=pid,asset_id=r['asset']['id'],version_id=r['version']['id'],
                           delivery_size='auto' if animation else expected,accepted_size_difference=accepted))
    return images

def _verify(app,items):
    for item in items:
        path=app.source(item['path'])
        if digest(path)!=item['sha256']:raise ValueError('依赖产物已变化，未使用混合版本。')

def _execute(app,run,node):
    pid=node['project_id'];kind=node['unit'];inputs=[i for dep in node['depends_on'] for i in run['nodes'][dep].get('outputs',[])]
    if app.store.get(pid)['input_revision']!=run['bindings'][pid]:raise ValueError('项目输入已更新，原流程已停止派发后续步骤。')
    _verify(app,[i for i in inputs if 'path' in i])
    if kind in ('brief','story'):
        p=app.store.get(pid)
        if not p['requirement'].strip():raise ValueError('请先填写需求。')
        if kind=='story':
            from creation_workflows import story_prompt
            story_prompt(p)
        return dict(outputs=[dict(project_id=pid,input_revision=p['input_revision'])])
    if kind=='generate':
        if _model_route(app,run.get('project_id',pid),selected=run['route'])!=(run['route'],run['route_fingerprint']):raise ValueError('模型连接或配置已变化；未切换模型继续派发。')
        from configured_production import request_design
        with app.mutation_lock:
            references=[i for i in inputs if 'path' in i]
            if references:
                from PIL import Image
                if len(references)>4:raise ValueError('后续制作最多绑定4张前序参考，请把任务拆成更明确的分支。')
                images=[]
                for item in references:
                    with Image.open(app.source(item['path'])) as image:
                        if image.format!='PNG' or getattr(image,'n_frames',1)!=1:raise ValueError('前序参考须为单帧PNG，不能把动画自动拍平成参考。')
                        if image.width*image.height>40_000_000:raise ValueError('参考图片过大。')
                        images.append(image.copy())
                _verify(app,references)
                self_project=app.store.get(pid)
                if self_project['input_revision']!=run['bindings'][pid]:raise ValueError('参考绑定前需求发生变化。')
                app.store.add_images(pid,images,role='reference')
            result=request_design(app,dict(project_id=pid,backend=run['route'],background=True,_admission_key=run['id']+':'+node['id']),run['id']+'-'+node['id'])
            revision=app.store.get(pid)['input_revision']
        if result['status'] not in ('started','waiting_host'):raise ValueError(result.get('message','制作未启动。'))
        return dict(status='waiting',receipt=result,input_revision=revision,outputs=[])
    if kind=='current_images':
        from delivery_canvas import fit_canvas
        for asset in app.store.get(pid)['assets']:
            fit_canvas(app.store,pid,asset['id'],automatic=True)
        return dict(outputs=_images(app,pid))
    if kind=='local_pixels':
        from pixel_contract import apply
        project=app.store.get(pid)
        for asset in project['assets']:
            if asset.get('pixel_edit'):apply(app.store,pid,asset['id'],asset['pixel_edit'],run['id']+'-'+node['id']+'-'+asset['id'])
        return dict(outputs=_images(app,pid),message='本地像素处理已自证；未调用图片模型。')
    if kind=='inspect':
        project=app.store.get(pid)
        if project['assets']:
            from delivery_validation import validate_delivery,require_delivery
            require_delivery(validate_delivery(app.store,project,require_approval=False))
        from PIL import Image
        from creative_delivery import check_delivery_size
        for item in inputs:
            with Image.open(item['path']) as im:
                if im.format!='PNG' or getattr(im,'n_frames',1)!=1:raise ValueError('需要真实单帧 PNG 原返。')
                if not item.get('accepted_size_difference'):check_delivery_size(im.size,item.get('delivery_size','auto'))
                im.verify()
        return dict(outputs=copy.deepcopy(inputs),message='来源和文件结构通过；审美与用途仍待检查。')
    folder=app.root/'workflow-results'/run['id']/node['id'];folder.mkdir(parents=True,exist_ok=True)
    if kind=='compress':
        from compression_pipeline import optimize_png
        result=[]
        for index,item in enumerate(inputs):
            data,proof=optimize_png(Path(item['path']).read_bytes());path=folder/f'{index+1:03d}.png';path.write_bytes(data)
            result.append(dict(path=str(path),sha256=digest(path),compression=proof,project_id=pid,original_sha256=item['sha256'],review='candidate'))
        _verify(app,inputs)
        return dict(outputs=result)
    if kind=='title_animation':
        from title_animation import prepare,inspect
        if {i['sha256'] for i in inputs}!={i['sha256'] for i in _images(app,pid)}:raise ValueError('称号底图版本与流程依赖不一致。')
        result=prepare(app,pid);inspect(result['folder']);base=Path(result['folder'])
        manifest=json.loads(Path(result['manifest']).read_text(encoding='utf-8'))
        names=[e['file'] for e in manifest['frames']]+list(manifest['files'])+['animation.json']
        return dict(outputs=[dict(path=str(base/n),sha256=digest(base/n),compression=dict(engine='png-deflate/webp-lossless/native-json',rgba_verified=True),project_id=pid,review='candidate') for n in names])
    if kind=='motion':
        from creative_delivery import prepare_motion
        if {i['sha256'] for i in inputs}!={i['sha256'] for i in _images(app,pid)}:raise ValueError('动作当前版本与依赖不一致。')
        result=prepare_motion(app,pid);manifest=json.loads(Path(result['manifest']).read_text(encoding='utf-8'))
        base=Path(result['manifest']).parent
        return dict(outputs=[dict(path=str(base/e['file']),sha256=e['sha256'],compression=e['compression'],project_id=pid,review='candidate') for e in manifest['files']])
    if kind=='package':
        if not inputs or any(not i.get('compression') for i in inputs):raise ValueError('交付前所有素材都必须经过压缩。')
        path=folder/'作品.zip';manifest=dict(schema=1,plan_sha256=run['plan']['sha256'],review='candidate',files=[])
        with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
            for index,item in enumerate(inputs):
                data=Path(item['path']).read_bytes()
                if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('打包时文件指纹变化。')
                name=f'{index+1:03d}-'+Path(item['path']).name;archive.writestr(name,data)
                manifest['files'].append(dict(item,file=name,path=None))
            archive.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        return dict(outputs=[dict(path=str(path),sha256=digest(path),project_id=pid)],message='压缩与校验完成，作品候选包已保存。')
    raise ValueError('此步骤没有执行适配器。')

def _poll(app,run,node):
    state=run['nodes'][node['id']];pid=node['project_id'];p=app.store.get(pid)
    if p['input_revision']!=run['bindings'][pid]:raise ValueError('制作中的项目输入已变化，请核对原执行。')
    if any(r['status']=='uncertain' and not r.get('resolved') for r in p['runs']):raise ValueError('模型结果未知，请核对原返；不会自动重试。')
    from configured_production import tracked_job
    job=tracked_job(app,pid) or getattr(app,'configured_jobs',{}).get(pid)
    if run['route']=='configured_api':
        if not job:raise ValueError('原执行记录不在当前进程，请核对原返。')
        if job['status'] in ('queued','running'):return None
        if job['status'] in ('failed','needs_reconciliation'):raise ValueError(job.get('error','模型制作失败。'))
    else:
        request_id=state['receipt']['request_id']
        with app.connection() as db:row=db.execute('SELECT status FROM host_requests WHERE id=?',(request_id,)).fetchone()
        if not row or row[0] in ('pending','claimed'):return None
        if row[0] not in ('completed','done'):raise ValueError('宿主请求未成功完成，请检查原回执。')
    if app.store.execution_lease(pid) or any(r['status']=='running' for r in p['runs']):return None
    return dict(outputs=_images(app,pid))

def _run(app,run):
    futures={};by_id={n['id']:n for n in run['plan']['nodes']}
    from workflow_admission import acquire,release
    held=set()
    try:
        with ThreadPoolExecutor(max_workers=max(1,len(run['bindings']))) as pool:
            while not app.closed.is_set():
                with app.lock:
                    latest=next(r for r in runs(app,run['project_id']) if r['id']==run['id']);run['control']=latest['control']
                for ident,future in list(futures.items()):
                    if not future.done():continue
                    try:
                        value=future.result()
                        if 'input_revision' not in value and app.store.get(by_id[ident]['project_id'])['input_revision']!=run['bindings'][by_id[ident]['project_id']]:raise ValueError('输入在处理期间变化，未发布此步骤结果。')
                        run['nodes'][ident].update(value,status=value.get('status','completed'),finished_at=time.time())
                        if 'input_revision' in value:run['bindings'][by_id[ident]['project_id']]=value['input_revision']
                    except Exception as exc:run['nodes'][ident].update(status='needs_attention',message=str(exc)[:800])
                    if run['nodes'][ident]['status']!='waiting':release(app,run['id']+':'+ident);held.discard(ident)
                    del futures[ident]
                for ident,state in run['nodes'].items():
                    if state['status']=='waiting':
                        try:
                            value=_poll(app,run,by_id[ident])
                            if value:state.update(value,status='completed',finished_at=time.time())
                        except Exception as exc:state.update(status='needs_attention',message=str(exc)[:800])
                        if state['status']!='waiting':release(app,run['id']+':'+ident);held.discard(ident)
                attention=any(s['status']=='needs_attention' for s in run['nodes'].values())
                busy={by_id[k]['project_id'] for k,s in run['nodes'].items() if s['status'] in ('running','waiting')}
                if run['control']=='cancel':
                    for state in run['nodes'].values():
                        if state['status']=='queued':state.update(status='cancelled')
                elif run['control']=='resume':
                    for layer in run['plan']['layers']:
                        for ident in layer:
                            state=run['nodes'][ident]
                            if state['status']=='queued' and any(run['nodes'][d]['status'] in ('needs_attention','blocked') for d in by_id[ident]['depends_on']):
                                state.update(status='blocked',message='等待上游步骤处理。')
                    if attention:
                        for state in run['nodes'].values():
                            if state['status']=='queued':state.update(status='blocked',message='本流程发生失败或未知结果，已停止新派发；已有原返继续保存。')
                    for ident,node in by_id.items():
                        if run['nodes'][ident]['status']!='queued' or node['project_id'] in busy:continue
                        if not all(run['nodes'][d]['status']=='completed' for d in node['depends_on']):continue
                        if not acquire(app,run['id']+':'+ident):continue
                        held.add(ident)
                        run['nodes'][ident].update(status='running',started_at=time.time());save(app,run)
                        futures[ident]=pool.submit(_execute,app,run,node);busy.add(node['project_id'])
                pending=any(s['status'] in ('queued','running','waiting') for s in run['nodes'].values())
                run['status']=('paused' if run['control']=='pause' else 'running') if pending else ('needs_attention' if attention else 'cancelled' if run['control']=='cancel' else 'completed')
                review_due=not pending and run['status']=='completed' and any(app.store.get(pid).get('review_policy')=='agent' and app.store.get(pid).get('production_backend')=='configured_api' for pid in run['bindings'])
                if review_due:run.update(status='running',reviewing=True)
                run['updated_at']=time.time();save(app,run)
                if not pending:
                    if review_due:
                        for pid in run['bindings']:
                            p=app.store.get(pid)
                            if p.get('review_policy')=='agent' and p.get('production_backend')=='configured_api':
                                key=run['id']+':agent-final:'+pid
                                try:
                                    while True:
                                        current=next(r for r in runs(app,run['project_id']) if r['id']==run['id'])
                                        if current['control']=='cancel':raise ValueError('已停止后续终审，未派发新的审查请求。')
                                        if current['control']=='resume' and acquire(app,key):break
                                        if app.closed.wait(.2):raise ValueError('应用关闭，终审尚未派发。')
                                    from task_review import run_agent_review
                                    run.setdefault('agent_reviews',{})[pid]=run_agent_review(app,pid,review_workflow=run['id'],expected_configuration=run['route_fingerprint'])
                                except Exception as exc:
                                    run.setdefault('agent_review_errors',{})[pid]=str(exc)[:800]
                                    break
                                finally:release(app,key)
                        run.update(status='needs_attention' if run.get('agent_review_errors') else 'completed',reviewing=False)
                        save(app,run)
                    return
                app.closed.wait(.5)
        run.update(status='needs_attention',message='应用关闭，已保存原执行；请核对后续步骤。');save(app,run)
    except Exception as exc:
        run.update(status='needs_attention',message=str(exc)[:800]);save(app,run)
    finally:
        # Waiting remote jobs retain their slots until their owner is gone or
        # their receipt is reconciled; never free a slot merely on UI cancel.
        for ident in held:
            if run['nodes'][ident]['status']!='waiting':release(app,run['id']+':'+ident)

def presentation(app,pid=None):
    result=[]
    for run in (runs(app,pid)[:5] if pid else runs(app)):
        item={k:copy.deepcopy(run[k]) for k in ('id','project_id','plan','status','nodes','created_at')};item['message']=run.get('message','')
        item['agent_review_errors']=copy.deepcopy(run.get('agent_review_errors',{}));item['agent_reviews']=copy.deepcopy(run.get('agent_reviews',{}))
        for node in item['nodes'].values():
            for output in node.get('outputs',[]):
                if 'path' in output:
                    try:output['file_id']=app.register_file(output['path'])
                    except (ValueError,OSError):output['unavailable']=True
                    output.pop('path',None)
        result.append(item)
    return result
