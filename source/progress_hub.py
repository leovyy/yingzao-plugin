"""Compact cross-project overview. Waiting and stale reports never mean working."""
import json,sqlite3,time,uuid,os
from contextlib import closing
from pathlib import Path

ATTENTION=('failed','needs_attention','uncertain')
DELETABLE_SOURCES={'local','aesthetic','conversation','model','operation','host_report','gimp','workflow'}


def delete_task(app,source,ident):
    if not isinstance(ident,str) or not ident or len(ident)>200:raise ValueError('任务编号无效。')
    if source=='request':
        with app.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            found=db.execute("SELECT document FROM host_requests WHERE id=? AND status='pending'",(ident,)).fetchone()
            if not found:raise ValueError('这项任务已被领取或已经移除，请刷新任务中心。')
            request=json.loads(found[0])
            if request.get('kind')=='aesthetic':raise ValueError('请在知识库管理参考素材。')
            if not request_task(request,set())['can_delete']:
                raise ValueError('请先核对原发送回执，再处理这项任务。')
            db.execute('DELETE FROM host_requests WHERE id=?',(ident,))
            from task_conversation import initialize,save
            initialize(db)
            for raw, in db.execute("SELECT document FROM task_messages WHERE json_extract(document,'$.request_id')=?",(ident,)).fetchall():
                message=json.loads(raw)
                message.update(status='cancelled',progress='');save(db,message)
    else:
        row=next((item for item in snapshot(app)['tasks'] if item['id']==ident and item['source']==source),None)
        if not row or not row.get('can_delete'):raise ValueError('任务仍在排队或执行，请结束任务后再删除。')
        with app.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS removed_tasks (source TEXT,id TEXT,PRIMARY KEY(source,id))')
            db.execute('INSERT OR IGNORE INTO removed_tasks VALUES (?,?)',(source,ident))
    with app.lock:
        if getattr(app,'pet_focus_id',None)==ident:app.pet_focus_id=None
    return dict(deleted=True)

def repairable(row):
    return row['status'] in ATTENTION and bool(row.get('can_analyze') or row.get('can_restart') or row.get('can_resume'))


def disconnected_requests(root, requests):
    owners={row.get('owner') for row in requests if row.get('status')=='claimed'}-{None}
    path=root/'host-jobs/jobs.sqlite3'
    if not owners or not path.is_file():return set()
    from production_host_bridge import _pid_alive
    with closing(sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True,timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='host_connections'").fetchone():return set()
        return {ident for ident,pid,status in db.execute('SELECT id,pid,status FROM host_connections')
                if ident in owners and (status=='closed' or not _pid_alive(pid))}


def request_task(row, disconnected):
    from agent_delivery import status as delivery_status
    state=row['status'];started=row.get('dispatched_at')
    delivery=(row.get('delivery') or {}).get('status')
    optimization_unknown=row.get('optimization_outcome')=='unknown'
    phase='waiting_claim';status='queued';title,message=delivery_status(row)
    if state=='preparing':
        from task_conversation import running_owner_alive
        title='准备生图接力'
        if running_owner_alive({'owner':row.get('preparation_owner') or {}}):
            phase='preparing';status='running';message='正在整理制作说明，等待准备回执。'
        else:
            optimization_unknown=row.get('optimization_outcome')!='not_sent'
            phase='receipt_unknown' if optimization_unknown else 'needs_attention';status='uncertain' if optimization_unknown else 'needs_attention'
            message='原准备进程已退出，请在原项目核对制作说明。'
    elif state=='completed':
        phase='completed';status='completed';title='生图接力';message=row.get('summary') or '已收到原请求回执。'
    elif row.get('receipt',{}).get('size_mismatch'):
        phase='needs_attention';status='needs_attention';title='生图尺寸不符';message=row['summary']
    elif state=='needs_attention' or row.get('owner') in disconnected:
        phase='receipt_unknown' if started or optimization_unknown else 'needs_attention';status='uncertain' if phase=='receipt_unknown' else 'needs_attention'
        title='生图接力' if row.get('kind')=='image_handoff' else 'Agent 请求'
        message=row.get('summary') or ('原宿主已断开，请核对原会话和已有文件。' if started else '原宿主已断开，请查看原项目。')
    elif state=='claimed':
        phase='model_running' if started else 'waiting_dispatch';status='running' if started else 'queued'
        title='生图接力' if started else 'Agent 已领取'
        message='已派发，等待同一请求的实际图片回执。' if started else '等待原宿主继续处理。'
    elif delivery=='uncertain' or title=='发送结果待核对':
        phase='receipt_unknown';status='uncertain'
    elif delivery=='blocked':
        phase='needs_attention';status='needs_attention'
    elif delivery=='sending':
        phase='sending'
    elif row.get('kind')=='chat':
        title='外部 Agent 待领取'
    if phase=='receipt_unknown':
        next_step='查看原文字模型的调用记录，核对提示词结果。' if optimization_unknown else '查看原 Agent 会话及已保存作品，确认原调用结果。'
    elif phase=='waiting_claim':
        next_step='这是旧的外部 Agent 队列，不是内置模型队列。可在本任务选择内置模型接续；已派发请求不能切换。'
    else:
        next_step='打开原项目查看详情。' if phase=='needs_attention' else None
    provenance=(row.get('receipt') or {}).get('provenance') or {}
    return dict(id=row['id'],project_id=row.get('project_id'),kind=row.get('kind'),action='draw' if started else 'work',
                status=status,phase=phase,title=title,message=message,next_step=next_step,
                model=provenance.get('model') or provenance.get('tool'),created_at=row.get('created_at'),
                started_at=started,finished_at=row.get('finished_at'),source='request',
                can_reroute=row.get('kind')=='design' and state=='pending' and not any(row.get(k) for k in ('claimed_at','dispatched_at','owner','claim','run_id','receipt')) and phase=='waiting_claim',
                can_delete=state=='pending' and phase in ('waiting_claim','needs_attention'))


def repair(app):
    from aesthetic_learning import request_analysis
    from pet_workflow import jobs,restart,_can_restart
    pictures=[r for r in aesthetic_tasks(app.root,[]) if repairable(r)]
    local=[r for r in jobs(app.root) if r['status'] in ATTENTION and _can_restart(r)]
    result=dict(analysis=0,local=0,skipped=0)
    for row in pictures:
        try:
            response=request_analysis(app,row['case_id'],row.get('project_id'),expected_job_id=row['id'])
            if not response.get('idempotent') and response['status'] in ('started','waiting_agent'):
                result['analysis']+=1
            else:
                result['skipped']+=1
                if not response.get('idempotent'):result.setdefault('reason',response['message'])
        except (ValueError,OSError,sqlite3.Error):
            result['skipped']+=1
    for row in local:
        try:
            response=restart(app,row['id'],expected_attempt=row.get('attempt',1))
            result['skipped' if response.get('idempotent') else 'local']+=1
        except (ValueError,OSError,sqlite3.Error):
            result['skipped']+=1
    from conversation_recovery import resume,can_resume
    with app.connection() as db:
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='task_messages'").fetchone()
        conversations=[json.loads(raw) for raw, in db.execute('SELECT document FROM task_messages ORDER BY created DESC')] if exists else []
    scopes=set()
    from task_conversation import running_owner_alive
    for row in conversations:
        if row.get('status')=='queued' and not running_owner_alive(row):row.update(status='needs_attention',recovery_kind='not_started')
        if not can_resume(row) or row.get('project_id') in scopes:continue
        scopes.add(row.get('project_id'))
        try:
            resume(app,row['id']);result['conversation']=result.get('conversation',0)+1
        except (ValueError,OSError,sqlite3.Error) as exc:
            result['skipped']+=1;result.setdefault('reason',str(exc))
    return result

def report(root,host_id,activity_id,project_id,kind,status,message,evidence=None):
    if kind not in ('draw','search','work') or status not in ('prepare','running','completed','failed'):raise ValueError('进度类型或状态无效。')
    if not isinstance(message,str) or not message.strip() or len(message)>500:raise ValueError('请提供简短的真实进度说明。')
    from production_store import ProductionStore
    ProductionStore(root).get(project_id)
    if not isinstance(activity_id,str) or not 1<=len(activity_id)<=100:raise ValueError('进度编号无效。')
    path=Path(root)/'host-progress.sqlite3'
    with closing(sqlite3.connect(path,timeout=10)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS activities(id TEXT PRIMARY KEY,owner TEXT,document TEXT)')
        old=db.execute('SELECT owner,document FROM activities WHERE id=?',(activity_id,)).fetchone()
        if old and old[0]!=host_id:raise ValueError('此进度属于其他连接。')
        previous=json.loads(old[1]) if old else {}
        if previous.get('status') in ('completed','failed'):return previous
        row=dict(id=activity_id,project_id=project_id,action=kind,status=status,title={'draw':'绘制图片','search':'搜索资料','work':'处理需求'}[kind],message=message,created_at=previous.get('created_at',time.time()),updated_at=time.time(),evidence=evidence,source='host_report')
        if status in ('completed','failed'):
            row['finished_at']=time.time()
            from work_memory import summarize
            row['work_summary']=summarize('host_activity',activity_id,project_id,previous.get('message',''),message,status,evidence=evidence)
        db.execute('INSERT OR REPLACE INTO activities VALUES(?,?,?)',(activity_id,host_id,json.dumps(row,ensure_ascii=False)))
        return row

def aesthetic_tasks(root,requests):
    if not (Path(root)/'memory/aesthetics/cases.sqlite3').is_file():return []
    from aesthetic_library import database
    from task_conversation import running_owner_alive
    rows=[]
    live_host={r['id'] for r in requests if r.get('kind')=='aesthetic' and r.get('status') in ('pending','claimed')}
    with database(root) as db:
        candidates=db.execute("""SELECT document FROM cases
            WHERE json_extract(document,'$.status') IN ('pending','analyzing','waiting_agent','uncertain','needs_attention')
               OR id IN (SELECT id FROM cases WHERE json_extract(document,'$.analysis_job.completed_at') IS NOT NULL
                         ORDER BY updated DESC LIMIT 30)""")
        for (raw,) in candidates:
            case=json.loads(raw)
            job=case.get('analysis_job')
            if not job:continue
            status=case['status']
            retry=job.get('outcome')=='not_sent'
            message=job.get('error')
            if status=='analyzed':
                state='completed';message='分析已保存到知识库'
            elif status=='waiting_agent' and job['id'] in live_host:
                state='queued';message='图片已保存，等待 Agent 领取看图'
            elif status in ('pending','analyzing') and running_owner_alive(job):
                state='queued' if status=='pending' else 'running'
                message='图片已保存，等待分析' if state=='queued' else '正在分析已保存的图片'
            else:
                state='needs_attention'
                message=message or '分析没有完成，请在知识库查看这张图。'
            rows.append(dict(id=job['id'],project_id=job.get('project_id'),action='work',status=state,
                             title='参考图分析 · '+case['name'],message=message,
                             created_at=job.get('created_at',case['created_at']),finished_at=job.get('completed_at'),
                             source='aesthetic',case_id=case['id'],can_analyze=retry and state=='needs_attention'))
    return rows

def snapshot(app,quick=None,model_jobs=None,requests=None,gimp=None):
    from pet_workflow import jobs
    rows=quick if quick is not None else jobs(app.root)
    rows=[dict(r,source='local') for r in rows]
    if model_jobs is None:
        model_jobs=[];path=app.root/'host-jobs/jobs.sqlite3'
        if path.is_file():
            with closing(sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True,timeout=1)) as db:model_jobs=[json.loads(r[0]) for r in db.execute("SELECT document FROM jobs WHERE status NOT IN ('completed','cancelled') OR id IN (SELECT id FROM jobs ORDER BY rowid DESC LIMIT 40) ORDER BY rowid DESC")]
    for job in model_jobs:
        kind=job.get('kind','');role=job.get('model_role','')
        action='draw' if role=='image' or 'image' in kind else 'search' if kind in ('search','research') or role=='search' else 'work'
        status={'pending':'queued','claimed':'queued','dispatched':'running','unknown':'uncertain'}.get(job['status'],job['status'])
        phase={'pending':'waiting_claim','claimed':'waiting_dispatch','dispatched':'model_running','unknown':'receipt_unknown','uncertain':'receipt_unknown'}.get(job['status'])
        messages={'waiting_claim':'等待 Agent 领取。','waiting_dispatch':'Agent 已领取，等待派发。','model_running':'已派发，等待实际回执。','receipt_unknown':'请在原项目核对结果及已保存文件。'}
        provenance=job.get('provenance') or (job.get('result') or {}).get('provenance') or {}
        rows.append(dict(id=job['id'],project_id=job.get('project_id'),action=action,status=status,phase=phase,
                         title={'draw':'绘制图片','search':'搜索资料','work':'模型任务'}[action],
                         message=messages.get(phase) or {'completed':'已收到原模型回执。','failed':'模型任务未通过，请查看原项目。','cancelled':'任务已停止。'}.get(status,'请查看原项目。'),
                         model=provenance.get('model') or provenance.get('tool'),created_at=job.get('created_at'),
                         started_at=job.get('started_at') or job.get('dispatched_at'),finished_at=job.get('completed_at'),source='model'))
    conversation=None
    with app.connection() as db:
        removed=set(db.execute('SELECT source,id FROM removed_tasks')) if db.execute("SELECT 1 FROM sqlite_master WHERE name='removed_tasks'").fetchone() else set()
        names={'export_slices':'压缩并导出素材','export_project':'交付项目素材','reconstruct':'回贴检查','segment_slice':'本机抠图','restore_design':'原尺寸清晰化','prepare_editor_assets':'准备编辑器素材','prepare_editor_page':'准备编辑器页面','check_editor_page':'检查编辑器页面'}
        from task_conversation import running_owner_alive
        for (raw,) in db.execute("SELECT document FROM operations WHERE json_extract(document,'$.status')='running'"):
            op=json.loads(raw)
            if op['action'] not in names:continue
            alive=running_owner_alive(op)
            rows.append(dict(id=op['id'],project_id=op.get('inputs',{}).get('project_id'),action='erase' if op['action']=='segment_slice' else 'work',status='running' if alive else 'needs_attention',title=names[op['action']],message='本机处理中' if alive else '原进程已退出，请核对结果；未自动重做',created_at=op['started_at'],source='operation'))
        if requests is None:
            requests=[json.loads(r[0]) for r in db.execute("SELECT document FROM host_requests WHERE status IN ('preparing','pending','claimed','needs_attention') OR (status='completed' AND id IN (SELECT id FROM host_requests ORDER BY updated DESC LIMIT 20))")]
        disconnected=disconnected_requests(app.root,requests)
        for row in requests:
            if row.get('kind')=='aesthetic' or row['status'] not in ('preparing','pending','claimed','needs_attention','completed'):continue
            if row['status']=='completed' and row.get('kind')!='image_handoff':continue
            rows.append(request_task(row,disconnected))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_messages'").fetchone():
            latest=db.execute('SELECT document FROM task_messages WHERE project_id=? ORDER BY created DESC,id DESC LIMIT 1',(app.active.get('project_id') or '',)).fetchone()
            if latest:
                message=json.loads(latest[0])
                if message['role']=='assistant' and message['status']=='completed':
                    conversation=dict(id=message['id'],phase='reply',created_at=message['created_at'])
                elif message['role']=='user' and message['status']=='running' and running_owner_alive(message):
                    conversation=dict(id=message['id'],phase='typing',label=message.get('progress') or '丫丫正在准备回复')
            for (raw,) in db.execute('SELECT document FROM task_messages ORDER BY created DESC LIMIT 60'):
                row=json.loads(raw)
                if row.get('resumed_by'):continue
                if row.get('role')=='user' and row.get('origin') in ('configured_api','connected_model') and row.get('status') in ('queued','running','failed','uncertain','needs_attention'):
                    from task_conversation import running_owner_alive
                    if row['status']=='queued' and not running_owner_alive(row):row.update(status='needs_attention',recovery_kind='not_started',error='补充要求尚未调用模型，可继续。')
                    if row['status']=='running' and not running_owner_alive(row):row.update(status='needs_attention',error='原回复进程已退出或无法确认，请核对；未自动重发模型请求')
                    running=row['status']=='running';queued=row['status']=='queued'
                    phase='waiting_turn' if queued else 'model_running' if running else 'receipt_unknown' if row['status']=='uncertain' else 'needs_attention'
                    from conversation_recovery import can_resume
                    recoverable=can_resume(row)
                    rows.append(dict(id=row['id'],project_id=row['project_id'],action='work',status='queued' if queued else 'running' if running else 'uncertain' if phase=='receipt_unknown' else 'needs_attention',phase=phase,title='补充要求待处理' if queued else '丫丫正在回复' if running else '对话需要查看',message=row.get('error') or row.get('progress') or '正在调用对话模型，回复将显示在原会话',created_at=row['created_at'],source='conversation',items=[],can_resume=recoverable,
                        next_step='可用一键修复继续此会话，自动找回原需求、附件和已有结果。' if recoverable else '原调用结果尚未确认，请先核对；不会自动重复派发。' if not running and not queued else None))
    rows.extend(aesthetic_tasks(app.root,requests))
    path=app.root/'host-progress.sqlite3'
    if path.is_file():
        with closing(sqlite3.connect(path,timeout=1)) as db:
            for (raw,) in db.execute('SELECT document FROM activities ORDER BY rowid DESC LIMIT 40'):
                row=json.loads(raw)
                if row['status']=='running' and time.time()-row['updated_at']>180:row.update(status='needs_attention',message='超过3分钟没有新回报，请检查模型连接；未自动重做')
                if row['status']=='prepare':row['status']='queued'
                rows.append(row)
    if gimp is None:
        import gimp_bridge
        gimp=gimp_bridge.status(app.root)
    for job in gimp.get('jobs',[]):
        status=job.get('status')
        if status not in ('queued','running','failed'):continue
        connected=gimp.get('worker',{}).get('connected')
        if status in ('queued','running') and not connected and time.time()-job.get('created_at',time.time())>30:status='needs_attention'
        message=job.get('error') or ('GIMP 图层服务未返回心跳；未重复启动或重发原操作。' if status=='needs_attention' else '等待 GIMP 图层服务；独立项目的模型任务可并行。' if status=='queued' else 'GIMP · '+job.get('action','处理'))
        rows.append(dict(id='gimp-'+job['id'],project_id=job.get('project_id'),action='work',status=status,title='图层处理',message=message,next_step='查看图层服务日志与原结果；GIMP 内部图层操作串行，增加模型并发不能解除此等待。' if status=='needs_attention' else None,created_at=job.get('created_at',0),started_at=job.get('started_at'),source='gimp'))
    from workflow_engine import runs as workflow_runs
    from work_library import UNITS
    for run in workflow_runs(app):
        active=[(n,run['nodes'][n['id']]) for n in run['plan']['nodes'] if run['nodes'][n['id']]['status'] in ('running','waiting','needs_attention')]
        targets=set(run['bindings'])
        related=[r for r in rows if r.get('project_id') in targets and r.get('source') in ('request','model') and r['status'] in ('queued','running')]
        if run['status'] in ('running','paused'):
            rows=[r for r in rows if r not in related]
        dispatched=any(r['status']=='running' for r in related)
        configured=any(j.get('status')=='running' for p,j in getattr(app,'configured_jobs',{}).items() if p in targets)
        status=run['status']
        if status in ('running','paused'):status='running' if dispatched or configured or any(s['status']=='running' for n,s in active) else 'queued'
        focus=next((n for n,s in active if s['status']=='running' and n['unit']!='generate'),None)
        if focus is None and (dispatched or configured):focus=next((n for n,s in active if n['unit']=='generate'),None)
        if focus is None:focus=active[0][0] if active else None
        rows.append(dict(id='workflow-'+run['id'],project_id=run['project_id'],action='draw' if focus and focus['unit']=='generate' and status=='running' else 'compress' if focus and focus['unit']=='compress' else 'work',status=status,title=run['plan']['title'],message=run.get('message') or ('已暂停后续步骤' if run['status']=='paused' else ' · '.join(UNITS[n['unit']]['label'] for n,s in active) or '等待依赖步骤'),created_at=run['created_at'],finished_at=run.get('updated_at') if status=='completed' else None,source='workflow',done=sum(s['status']=='completed' for s in run['nodes'].values()),total=len(run['nodes'])))
    rows=[row for row in rows if (row['source'],row['id']) not in removed or row['status'] in ('queued','running')]
    for row in rows:
        row.setdefault('items',[]);row.setdefault('done',0);row.setdefault('total',0)
        row['created_at']=row.get('created_at') or 0;row['finished_at']=row.get('finished_at') or 0
        row.setdefault('can_delete',row['source'] in DELETABLE_SOURCES and row['status'] not in ('queued','running'))
    rows.sort(key=lambda r:r.get('created_at',0),reverse=True)
    counts=dict(running=sum(r['status']=='running' for r in rows),waiting=sum(r['status']=='queued' for r in rows),attention=sum(r['status'] in ATTENTION for r in rows))
    return dict(tasks=rows,counts=counts,paused=bool(getattr(app,'pet_resume',None) and not app.pet_resume.is_set()),focus_id=getattr(app,'pet_focus_id',None),conversation=conversation,repairable=sum(repairable(r) for r in rows))
