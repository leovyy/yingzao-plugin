"""One vision analysis per fed example, routed to the current agent or saved API."""
import base64,hashlib,json,os,threading,time,uuid
from aesthetic_library import database,get,_save,image_path,PROMPT,commit_analysis


_CURRENT=object()
def request_analysis(app,case_id,project_id=_CURRENT,*,expected_job_id=None):
    pid=app.active.get('project_id') if project_id is _CURRENT else project_id
    row=get(app.root,case_id,pid)
    if expected_job_id is not None and (row.get('analysis_job') or {}).get('id')!=expected_job_id:
        return dict(status=row['status'],idempotent=True,message='分析状态已变化。')
    if row.get('analysis_job') and row['analysis_job'].get('outcome')!='not_sent':
        job=row['analysis_job']
        return dict(status=row['status'],job_id=job['id'],idempotent=True,message='复用原分析记录；不会重复调用模型。')
    from reference_grounding import recognition_instruction
    instructions=PROMPT+'\n新版识别约定优先：'+recognition_instruction()
    if row.get('video'):
        instructions+='\n这张图是视频按时间顺序抽取的带时间标注的画面。针对整段视频的可见风格总结，区分实际观察与猜测。没有收到音轨，不分析对白、音乐或音效。单凭抽样帧无法判断的运动细节填无法确定。'
    from host_connections import connections
    from configured_production import configuration,text_readiness
    from connected_text_model import settings,ConnectedTextExecutor,reasoning_effort
    from provider_features import reasoning_payload
    reasoning=reasoning_payload({'reasoning_effort':reasoning_effort(app.root)})
    connected=settings(app.root)
    model=connected.get('model')
    can_use_connected=connected.get('enabled') and model and (
        'vision_models' not in connected or model in connected['vision_models'])
    if can_use_connected:
        backend='connected_model'
    else:
        hosts=connections(app.root)
        if any('vision' in h.get('capabilities',[]) for h in hosts):
            backend='host_session'
        elif hosts:
            return dict(status='needs_capability',message='图片已收藏。请连接支持看图的模型，再继续分析。')
        else:
            backend='configured_api'
            if not text_readiness(app)['ready']:
                return dict(status='needs_configuration',message='图片已收藏。连接支持看图的模型或配置视觉 API 后，可继续分析。')
            values,config=configuration(app)
            model=config.get('models',{}).get('vision')
            if not model:
                return dict(status='needs_configuration',message='图片已收藏，请配置可用的视觉模型。')
    if not pid:
        project=app.store.create('整理用户主动喂入的审美案例；不是生图需求。','丫丫审美案例');pid=project['id']
        if project_id is _CURRENT:app.select(project_id=pid)
    app.store.get(pid)
    with app.connection() as requests, database(app.root) as db:
        requests.execute('BEGIN IMMEDIATE')
        db.execute('BEGIN IMMEDIATE')
        found=db.execute('SELECT document FROM cases WHERE id=?',(case_id,)).fetchone()
        if not found:raise ValueError('参考图已删除。')
        row=json.loads(found[0])
        old=row.get('analysis_job')
        if expected_job_id is not None and (not old or old['id']!=expected_job_id):
            return dict(status=row['status'],idempotent=True,message='分析状态已变化。')
        if old and old.get('outcome')!='not_sent':return dict(status=old['status'],job_id=old['id'],idempotent=True,message='复用原分析记录；不会重复调用模型。')
        preview=image_path(app.root,row,db=db)
        from production_store import _process_state
        job=dict(id=uuid.uuid4().hex,backend=backend,project_id=pid,status='pending',created_at=time.time(),recognition_version=2,
                 owner=dict(pid=os.getpid(),started=_process_state(os.getpid())[1]))
        row.update(analysis_job=job,status='waiting_agent' if backend=='host_session' else 'pending');_save(db,row)
        if backend=='host_session':
            request=dict(id=job['id'],project_id=pid,kind='aesthetic',status='pending',created_at=time.time(),inputs=dict(
                case_id=case_id,image_path=str(preview),original_sha256=row['sha256'],preview_sha256=hashlib.sha256(preview.read_bytes()).hexdigest(),
                preview_size=row['preview_size'],original_size=row['size'],collection=row['collection'],
                instruction=instructions+'\n先用宿主实际看图工具查看image_path；使用complete_workbench_request提交analysis结构和简短summary。不自动生成图片，不把观察写成确定的长期偏好。'))
            requests.execute('INSERT INTO host_requests VALUES (?,?,?,?)',(job['id'],time.time(),'pending',json.dumps(request,ensure_ascii=False)))
    if backend=='host_session':
        return dict(status='waiting_agent',job_id=job['id'],message='案例已保存，等待当前Agent看图分析；MCP连接不会自动唤醒宿主。')
    from robot import Provider
    from budgeted_executor import BudgetedApiExecutor
    provider=(ConnectedTextExecutor(app.root,image=preview) if backend=='connected_model' else
              Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY','')))
    executor=BudgetedApiExecutor(provider,app.store,pid)
    def update_job(status=None,**fields):
        with database(app.root) as db:
            db.execute('BEGIN IMMEDIATE')
            found=db.execute('SELECT document FROM cases WHERE id=?',(case_id,)).fetchone()
            if not found:return False
            saved=json.loads(found[0])
            current=saved.get('analysis_job') or {}
            if current.get('id')!=job['id']:return False
            current.update(fields)
            if status:
                saved['status']=status
                current['status']='running' if status=='analyzing' else status
            _save(db,saved)
            return True
    def analyze():
        response_received=False
        try:
            if not update_job('analyzing',model=model):return
            prompt='请根据图像自动识别风格标签、视觉特征和适用场景。'
            mime='image/webp' if preview.suffix=='.webp' else 'image/png'
            inputs=prompt if backend=='connected_model' else [{'role':'user','content':[
                {'type':'input_text','text':prompt},
                {'type':'input_image','image_url':f'data:{mime};base64,'+base64.b64encode(preview.read_bytes()).decode('ascii')}]}]
            response=executor.call('responses',dict(model=model,store=False,max_output_tokens=2200,instructions=instructions,input=inputs,**reasoning))
            response_received=True
            from production_engine import response_text
            raw=response_text(response)
            if not update_job(raw_response=raw[:20000]):return
            clean=raw.strip()
            if clean.startswith('```'):clean='\n'.join(clean.splitlines()[1:-1])
            commit_analysis(app.root,case_id,job['id'],json.loads(clean),{'backend':backend,'model':model,'tool':'responses','usage':response.get('usage',{})})
        except Exception as exc:
            outcome=getattr(exc,'outcome','unknown')
            status='uncertain' if not response_received and outcome=='unknown' else 'needs_attention'
            update_job(status,outcome=outcome,error=str(exc)[:600],
                       error_code=getattr(exc,'code',None),error_stage=getattr(exc,'stage',None))
    def work():
        try:analyze()
        finally:
            with app.lock:app.workers.discard(threading.current_thread())
    worker=threading.Thread(target=work,daemon=True,name='Yingzao-Aesthetic-Analysis')
    with app.lock:app.workers.add(worker)
    try:worker.start()
    except RuntimeError:
        with app.lock:app.workers.discard(worker)
        message='系统暂时无法启动新的分析，请稍后继续。'
        update_job('needs_attention',outcome='not_sent',error=message)
        return dict(status='needs_attention',job_id=job['id'],message=message)
    return dict(status='started',job_id=job['id'],message='图片已收藏，正在识别风格和适用场景。')
