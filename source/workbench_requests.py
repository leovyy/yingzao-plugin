"""Durable UI requests. Claiming never dispatches a model or accepts an asset."""
import copy,json,secrets,sqlite3,time
from contextlib import contextmanager
from pathlib import Path

@contextmanager
def database(root):
    path=Path(root)/'workbench.sqlite3';path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=15)
    try:
        with db:db.execute('CREATE TABLE IF NOT EXISTS host_requests (id TEXT PRIMARY KEY,updated REAL NOT NULL,status TEXT NOT NULL,document TEXT NOT NULL)')
        yield db
    finally:db.close()

def claim(root,owner,project_id=None,capabilities=None,request_id=None,store=None):
    with database(root) as db,db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute("SELECT document FROM host_requests WHERE status='claimed' ORDER BY updated").fetchall()
        for (raw,) in old:
            value=json.loads(raw)
            if (value.get('owner')==owner and (not request_id or value['id']==request_id)
                    and (not project_id or value['project_id']==project_id)):return value
        pending=db.execute("SELECT id,document FROM host_requests WHERE status='pending' ORDER BY updated").fetchall()
        def eligible(raw):
            value=json.loads(raw)
            required={'aesthetic':'vision','image_handoff':'imagegen'}.get(value.get('kind'))
            return ((project_id is None or value.get('project_id')==project_id) and (not request_id or value['id']==request_id)
                    and (not required or capabilities is None or required in capabilities))
        row=next((r for r in pending if eligible(r[1])),None)
        if not row:return dict(status='idle',message='当前没有等待领取的界面请求。')
        value=json.loads(row[1])
        if store is not None and value['kind']=='design' and value['inputs'].get('project_context'):
            from agent_delivery import design_context,design_references
            project=store.get(value['project_id'])
            if design_context(project)!=value['inputs']['project_context']:
                value.update(status='needs_attention',summary='项目已修改，请核对原需求后重新提交。')
                db.execute("UPDATE host_requests SET status='needs_attention',updated=?,document=? WHERE id=?",
                           (time.time(),json.dumps(value,ensure_ascii=False),row[0]))
                return public(value)
            value['inputs']['references']=[dict(role=ref['role'],sha256=ref['sha256'],path=str(store.file(project['id'],ref['file'])))
                                           for ref in design_references(project)]
        from work_memory import context as memory_context
        query=value['inputs'].get('message') or value['inputs'].get('original') or value['inputs'].get('requirement') or ''
        pid=value.get('project_id')
        kind=value['kind']
        requirement=store.get(pid)['requirement'] if store is not None and pid and (not query or kind=='chat') else ''
        context_options={}
        if kind=='chat':
            from task_conversation import turn_context
            inputs=value['inputs']
            inputs['conversation'],query,sources,created=turn_context(
                db,pid,inputs.get('message_id'),fallback=inputs.get('conversation',()),
                message=query,requirement=requirement)
            context_options=dict(exclude_sources=sources,before=created)
        elif not query:
            query=requirement
        # Outside inputs: image handoff fingerprints and compiled prompts stay immutable.
        value['work_context']=memory_context(root,query,pid,**context_options)
        value.update(status='claimed',owner=owner,claim_token=secrets.token_hex(32),claimed_at=time.time())
        if kind=='chat':
            # Keep the established host fields, using the same retrieval result.
            for key in ('memories','memory_status','aesthetic_examples'):
                inputs[key]=value['work_context'][key]
            inputs['instruction']='你是丫丫。普通聊天直接回复，只有明确制作或交付需求才新建项目。用workbench(action=state)读取现场及操作目录，操作依据实际回执。记忆和历史仅为参考。用complete_workbench_request回写回复。'
            if inputs.get('attachments'):
                inputs['instruction']+=' 附件是参考数据；未读取的内容不能声称已读。'
        db.execute("UPDATE host_requests SET status='claimed',updated=?,document=? WHERE id=?",(time.time(),json.dumps(value,ensure_ascii=False),row[0]))
        value['instructions']='此请求来自映造界面，尚未调用模型。沿用project_id和已有run；先检查状态，按当前宿主实际能力执行。返回未知时核对原结果，不重发。使用原claim_token提交请求处理结果，素材仍需独立验收。'
        if value['kind']=='image_handoff':value['instructions']=value['inputs']['instruction']
        return value

def begin_image(root,owner,request_id,claim_token,store):
    from image_handoff import validate_binding
    with database(root) as db,db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT document FROM host_requests WHERE id=?',(request_id,)).fetchone()
        value=json.loads(row[0]) if row else {}
        if (value.get('kind')!='image_handoff' or value.get('status')!='claimed' or value.get('owner')!=owner
                or not secrets.compare_digest(str(value.get('claim_token','')),claim_token)):
            raise ValueError('请先领取这条生图接力任务。')
        if value.get('dispatched_at'):return dict(dispatch_allowed=False,message='任务已有派发记录，请核对原调用。')
        validate_binding(store,value)
        store.acquire_execution(value['project_id'],request_id,'host_session',sticky=True)
        try:
            if value['inputs'].get('review_target'):
                from production_budget import ProjectBudget
                reservation=ProjectBudget(store,value['project_id']).reserve('human-rework-'+request_id,'image')
                if not reservation['dispatch_allowed']:
                    raise ValueError('原返工调用已有预留，请先核对，不能重复派发。')
            value['dispatched_at']=time.time()
            db.execute('UPDATE host_requests SET updated=?,document=? WHERE id=?',(time.time(),json.dumps(value,ensure_ascii=False),request_id))
        except Exception:
            store.release_execution(value['project_id'],request_id,force=True)
            raise
        return dict(dispatch_allowed=True,request_id=request_id)


def finish(root,owner,request_id,claim_token,*,status,summary,run_id=None,analysis=None,provenance=None,bridge=None,image_path=None):
    if status not in ('completed','needs_attention'):raise ValueError('请求结果状态无效。')
    if not isinstance(summary,str) or not 1<=len(summary)<=2000:raise ValueError('请简要说明实际处理结果。')
    with database(root) as db,db:
        db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT document FROM host_requests WHERE id=?',(request_id,)).fetchone()
        if not row:raise ValueError('界面请求不存在。')
        value=json.loads(row[0])
        if value.get('owner')!=owner or not secrets.compare_digest(str(value.get('claim_token','')),str(claim_token)):raise ValueError('请求归属或领取凭据不匹配。')
        if value.get('kind')=='image_handoff':
            if run_id or analysis:raise ValueError('生图接力使用原请求编号和实际 PNG 回执。')
            if status=='completed':
                if not bridge or 'imagegen' not in bridge.capabilities or not value.get('dispatched_at') or not image_path:
                    raise ValueError('完成接力需要真实生图能力、派发记录和实际 PNG。')
                if value['status'] in ('claimed','completed','needs_attention'):
                    from image_handoff import save_image
                    version=save_image(bridge,value,image_path)
                    if value['inputs'].get('review_target') and value['status']!='completed':
                        from production_budget import ProjectBudget
                        ProjectBudget(bridge.store,value['project_id']).finish('human-rework-'+request_id)
                    if value['status']=='completed' or value.get('receipt',{}).get('size_mismatch'):
                        bridge.store.release_execution(value['project_id'],request_id,force=True)
                        return public(value)
                    value['status']='claimed'
                    value['receipt']={k:version[k] for k in ('id','sha256','pixel_size','issues','provenance')}
                    if adaptation:=version.get('canvas_adaptation'):
                        value['receipt']['canvas_adaptation']=adaptation
                        source='×'.join(map(str,adaptation['source_size']))
                        output='×'.join(map(str,adaptation['output_size']))
                        summary=f'原返 {source} 已保留，交付 PNG 已等比适配到 {output}。'
                    if mismatch:=version.get('size_mismatch'):
                        value['receipt']['size_mismatch']=mismatch
                        status='needs_attention'
                        summary=f'实际尺寸 {mismatch["actual"]}，要求 {mismatch["expected"]}。已保留原返，未采用。'
            elif image_path:raise ValueError('有实际 PNG 时请通过完成回执提交。')
        elif image_path:raise ValueError('只有生图接力支持 PNG 回执。')
        if value.get('kind')=='aesthetic' and status=='completed':
            if value['status'] not in ('claimed','completed'):raise ValueError('原请求已结束，不能补写为分析完成。')
            from aesthetic_library import commit_analysis
            if analysis is None:raise ValueError('请提交实际看图后的analysis，不能仅用文字声称分析完成。')
            commit_analysis(root,value['inputs']['case_id'],request_id,analysis,provenance or {'backend':'host_session'})
        if value['status']!='claimed':
            if value['status']==status and value.get('summary')==summary and value.get('run_id')==run_id:return public(value)
            raise ValueError('请求已有结果，请核对原记录。')
        if value.get('kind')=='aesthetic' and status=='needs_attention':
            from aesthetic_library import database as case_database,_save
            with case_database(root) as cases:
                cases.execute('BEGIN IMMEDIATE')
                case=json.loads(cases.execute('SELECT document FROM cases WHERE id=?',(value['inputs']['case_id'],)).fetchone()[0])
                job=case.get('analysis_job') or {}
                if job.get('id')!=request_id or job.get('status')=='completed':raise ValueError('请核对原分析结果，不能改写已完成分析。')
                job.update(status='needs_attention',error=summary)
                case['status']='needs_attention';_save(cases,case)
        from task_conversation import record_reply
        record_reply(db,value,summary,status)
        value.update(status=status,summary=summary,run_id=run_id,finished_at=time.time())
        from work_memory import summarize
        value['work_summary']=summarize('workbench_request',request_id,value.get('project_id'),
            value['inputs'].get('message') or value['inputs'].get('original') or value['inputs'].get('project_title') or value['kind'],
            summary,status,evidence=dict(run_id=run_id,receipt=value.get('receipt'),kind=value['kind']))
        db.execute('UPDATE host_requests SET status=?,updated=?,document=? WHERE id=?',(status,time.time(),json.dumps(value,ensure_ascii=False),request_id))
        if value.get('kind')=='image_handoff' and (status=='completed' or value.get('receipt',{}).get('size_mismatch')):
            bridge.store.release_execution(value['project_id'],request_id,force=True)
        return public(value)

def public(value):
    return {k:copy.deepcopy(v) for k,v in value.items() if k not in ('owner','claim_token','instructions','preparation_owner')}
