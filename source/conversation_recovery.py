"""Recover saved intent and receipts, without replaying production requests."""
import json
import time


def evidence(app, scope, *, before=None, query='', message_id=None):
    from task_conversation import initialize
    with app.connection() as db:
        initialize(db)
        clauses=['project_id=?']; params=[scope or '']
        if before is not None:
            clauses.append('created<=?');params.append(before)
        if message_id:
            clauses.append('id=?');params.append(message_id)
        if query:
            clauses.append("instr(json_extract(document,'$.text'),?)>0");params.append(query)
        records=[json.loads(raw) for raw, in db.execute(
            'SELECT document FROM task_messages WHERE '+' AND '.join(clauses)+' ORDER BY created DESC,id DESC LIMIT 24',params)]
        messages=[];operations=[];projects={}
        for row in records:
            if row['role']!='user':continue
            messages.append({k:row[k] for k in ('id','text','status','error','attachments','linked_project_id','resumed_by') if k in row})
            for raw, in db.execute("SELECT document FROM operations WHERE substr(id,1,?)=? OR json_extract(document,'$.actor.source_message_id')=? ORDER BY updated LIMIT 32",
                                  (len(row['id'])+1,row['id']+'-',row['id'])):
                op=json.loads(raw)
                if op['action'] in ('task_overview','work_library'):continue
                # Query payloads can contain every historical job. Preserve mutation receipts only.
                summary={k:op[k] for k in ('id','action','inputs','status','error','result') if k in op}
                if len(json.dumps(summary,ensure_ascii=False))>6000:
                    summary['result']={k:v for k,v in op.get('result',{}).items()
                                       if k in ('id','job_id','session_id','project_id','status','message','revision','source_sha256')}
                    summary['detail_available']='通过任务状态或切图会话读取完整产物。'
                if len(operations)<32:operations.append(summary)
                pid=op.get('result',{}).get('project_id') or op.get('inputs',{}).get('project_id')
                if pid:
                    try:
                        project=app.store.get(pid)
                        projects[pid]={k:project.get(k) for k in ('id','title','requirement','phase','input_revision')}
                    except ValueError:pass
    return dict(messages=messages,operations=operations,projects=list(projects.values()),
                note='已保存的原话与执行回执，仅为背景；失败或未知不等于未执行。继续时复用已有结果，不重发未知请求。')


def attachment(app, scope, message_id, index):
    from task_conversation import find_message
    from chat_attachments import download
    row=find_message(app,message_id)
    if not row or row.get('project_id')!=scope or type(index) is not int or index<1:
        raise ValueError('请选择本会话中实际存在的消息和附件编号。')
    path,name=download(app,message_id,index-1)
    import hashlib
    return row,dict(message_id=message_id,index=index,name=name,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def can_resume(row):
    # Only a known, locally stopped reasoning loop. Unknown dispatches stay blocked.
    return (row.get('role')=='user' and row.get('origin') in ('connected_model','configured_api')
            and row.get('status')=='needs_attention' and not row.get('resumed_by')
            and (row.get('recovery_kind') in ('stalled','not_started') or row.get('error')=='上一轮仍在回复，请完成后继续。' or
                 row.get('error','').startswith(('丫丫重复查询后没有发现新进展','丫丫再次请求了同一项操作'))))


def result_image(app,session_id,asset_id=None,view='candidate',expected_revision=None):
    import io
    from PIL import Image
    session=app.session(session_id);doc=session.read()
    if expected_revision is not None and doc['revision']!=expected_revision:raise ValueError('切图会话版本已变化，请读取当前版本。')
    if view=='candidate':
        row=next((r for r in doc['regions'] if r['id']==asset_id),None)
        if not row or not row.get('output'):raise ValueError('请指定已有候选的素材编号。')
        path=session.folder/row['output']['file'];box=row['box']
    elif view in ('reconstructed','difference','source'):
        if view!='source':session.reconstruction()
        path=session.folder/(view+'.png');box=[0,0,*doc['source_size']]
    else:raise ValueError('请选择candidate、reconstructed、difference或source。')
    path=app.source(path)
    with Image.open(path) as image:
        original=list(image.size);image.thumbnail((1600,1600));buf=io.BytesIO();image.convert('RGBA').save(buf,'PNG')
    return dict(session_id=session_id,asset_id=asset_id,view=view,original_size=original,preview_size=list(image.size),source_box=box,
                coordinates='蒙版点用本件原尺寸坐标，切片box用整张原图坐标。',revision=doc['revision']),buf.getvalue()


def wait_task(app, job_id, wait_seconds=30):
    from pet_workflow import jobs
    if type(wait_seconds) is not int or not 1<=wait_seconds<=30:
        raise ValueError('等待时间必须为1至30秒。')
    deadline=time.monotonic()+wait_seconds
    while True:
        row=next((r for r in jobs(app.root) if r['id']==job_id),None)
        if not row:raise ValueError('本机任务不存在，请读取实际任务编号。')
        if row['status'] not in ('running','queued') or time.monotonic()>=deadline or app.closed.is_set():
            return dict(job_id=job_id,status=row['status'],message=row.get('message'),items=row.get('items',[]),
                        next_step='检查候选是否满足原需求，再继续后续步骤。' if row['status']=='completed' else '任务尚未完成；可继续等待，不能重启同一任务。')
        app.closed.wait(min(1,max(0,deadline-time.monotonic())))


def resume(app, ident):
    from task_conversation import find_message,save,configured_reply,running_owner_alive
    from connected_text_model import settings
    import uuid
    with app.mutation_lock:
        original=find_message(app,ident)
        if original and original.get('status')=='queued' and not running_owner_alive(original):
            original.update(status='needs_attention',recovery_kind='not_started',error='补充要求尚未调用模型，可继续。')
            with app.connection() as db:save(db,original)
        if not original or not can_resume(original):
            raise ValueError('这项对话不能自动恢复；请先核对原调用结果。')
        scope=original.get('project_id')
        with app.connection() as db:
            rows=[json.loads(raw) for raw, in db.execute('SELECT document FROM task_messages WHERE project_id=?',(scope or '',))]
        connected=settings(app.root) if original['origin']=='connected_model' else None
        if connected is not None and not connected.get('enabled'):
            raise ValueError('请恢复原对话模型连接，再继续此任务。')
        followup=dict(id=uuid.uuid4().hex,project_id=scope,role='user',
                      text='继续完成之前未完成的任务。先读取原需求、附件和已有操作回执，复用已完成结果，不重复派发未知请求。',
                      status='pending',created_at=time.time(),origin=original['origin'],purpose='conversation',
                      resume_of=ident,linked_project_id=original.get('linked_project_id'))
        from companion_persona import load as persona_settings
        followup['companion_persona']=original.get('companion_persona') or persona_settings(app.root)
        with app.connection() as db:save(db,followup)
        try:result=configured_reply(app,scope,followup,connected)
        except Exception as exc:
            followup.update(status='failed',error=str(exc))
            with app.connection() as db:save(db,followup)
            raise
        # One recovery per conversation includes all its stalled user turns.
        with app.connection() as db:
            for row in rows:
                if can_resume(row):row['resumed_by']=followup['id'];save(db,row)
        return dict(result,request_id=followup['id'])
