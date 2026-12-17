"""Explicit, versioned reanalysis of local and packaged references.

Queue/history share the existing local aesthetic database. Packaged analyses
are local overlays; source packages and personal choices are never overwritten.
"""
import base64,copy,hashlib,io,json,os,time
from pathlib import Path
from PIL import Image,ImageOps
from aesthetic_library import database,get,image_path,_save,validate_analysis,PROMPT

VERSION=2

def _tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS reference_reanalysis_batches(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS reference_reanalysis_jobs(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS case_analysis_history(case_id TEXT,job_id TEXT,document TEXT,PRIMARY KEY(case_id,job_id))')

def _put(db,row):
    db.execute('INSERT OR REPLACE INTO reference_reanalysis_jobs VALUES(?,?)',(row['id'],json.dumps(row,ensure_ascii=False)))

def completed_at(root,job_id):
    with database(root) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='reference_reanalysis_jobs'").fetchone():
            return None
        found=db.execute('SELECT document FROM reference_reanalysis_jobs WHERE id=?',(job_id,)).fetchone()
    job=json.loads(found[0]) if found else {}
    return job.get('completed_at') if job.get('status')=='completed' else None

def status(root,batch_id=None):
    with database(root) as db:
        _tables(db)
        jobs=[json.loads(r[0]) for r in db.execute('SELECT document FROM reference_reanalysis_jobs')]
    if batch_id:jobs=[r for r in jobs if r['batch_id']==batch_id]
    from production_store import _process_state
    for job in jobs:
        if job['status']=='running' and job.get('owner'):
            alive,started=_process_state(job['owner']['pid'])
            if alive is False or started is not None and job['owner'].get('started') is not None and started!=job['owner']['started']:
                job.update(status='uncertain',error='原分析进程已退出，原请求结果待核对，不自动重发。')
    counts={s:sum(r['status']==s for r in jobs) for s in ('queued','running','completed','blocked','uncertain','needs_attention','awaiting_host_inspection')}
    references={(t['kind'],t['id'],t['source_sha256']) for r in jobs for t in r['targets']}
    completed={(t['kind'],t['id'],t['source_sha256']) for r in jobs if r['status']=='completed' for t in r['targets']}
    return dict(batch_id=batch_id,recognition_version=VERSION,counts=counts,total=len(jobs),coverage=dict(total=len(references),completed=len(completed)),historical_preserved=sum(bool(r.get('superseded_by_inspection')) for r in jobs),open_issues=sum(r['status'] in ('blocked','uncertain','needs_attention','awaiting_host_inspection') and not r.get('superseded_by_inspection') for r in jobs),
        items=[{k:r.get(k) for k in ('id','batch_id','status','error','targets','superseded_by_inspection')} for r in jobs],model_calls=0,
        policy='Unknown original requests remain blocked. No automatic replay.')

def plan(app,source_id):
    if not isinstance(source_id,str) or not source_id.strip() or len(source_id)>300:raise ValueError('全量重分析需要明确的原消息或操作source_id。')
    batch_id=hashlib.sha256(('reanalysis-v2:'+source_id).encode()).hexdigest()[:32]
    with database(app.root) as db:
        _tables(db)
        if db.execute('SELECT 1 FROM reference_reanalysis_batches WHERE id=?',(batch_id,)).fetchone():return status(app.root,batch_id)
        local=[json.loads(r[0]) for r in db.execute('SELECT document FROM cases')]
    candidates=[]
    for row in local:
        candidates.append((dict(kind='local',id=row['id'],scope=row['scope'],source_sha256=row['sha256']),image_path(app.root,row,False),row.get('analysis_job') or {}))
    from bundled_preferences import rows,image as bundle_image
    for row in rows(app.root,include_hidden=True):
        candidates.append((dict(kind='bundled',id=row['id'],source_sha256=row['sha256']),bundle_image(row['id']),{}))
    groups={}
    from aesthetic_library import _normalized_pixels
    for target,path,old in candidates:
        with Image.open(path) as pic:_,pixels=_normalized_pixels(pic)
        group=groups.setdefault(pixels,dict(path=str(path),targets=[],blocked=False))
        group['targets'].append(target)
        group['blocked']|=bool(old and old.get('status') in ('pending','running','uncertain') and old.get('outcome')!='not_sent')
    import shutil
    required=sum(Path(g['path']).stat().st_size for g in groups.values())+128*1024*1024
    if shutil.disk_usage(app.root).free<required:raise ValueError('磁盘空间不足，未建立重分析批次、未调用模型；请释放空间，宿主其他工作可继续。')
    with database(app.root) as db:
        _tables(db);db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM reference_reanalysis_batches WHERE id=?',(batch_id,)).fetchone():return status(app.root,batch_id)
        active=[json.loads(r[0]) for r in db.execute('SELECT document FROM reference_reanalysis_jobs')]
        busy={t['id'] for r in active if r['status'] in ('queued','running','uncertain','awaiting_host_inspection') and not r.get('superseded_by_inspection') for t in r['targets']}
        if any(t['id'] in busy for g in groups.values() for t in g['targets']):raise ValueError('原重分析任务仍排队、执行或结果未知；复用原batch_id，不创建重复请求。')
        for pixels,g in groups.items():
            ident=hashlib.sha256((batch_id+pixels).encode()).hexdigest()[:32]
            source=Path(g['path']);raw=source.read_bytes();folder=Path(app.root)/'memory/aesthetics/analysis-requests'/ident;folder.mkdir(parents=True,exist_ok=True)
            snapshot=folder/('source'+source.suffix.lower());snapshot.write_bytes(raw)
            row=dict(id=ident,batch_id=batch_id,status='blocked' if g['blocked'] else 'queued',targets=g['targets'],
                source_path=str(snapshot),source_sha256=hashlib.sha256(raw).hexdigest(),recognition_version=VERSION,created_at=time.time(),source_id=source_id)
            if g['blocked']:row['error']='原分析在途或结果未知；保留原回执，未再次派发。'
            _put(db,row)
        db.execute('INSERT INTO reference_reanalysis_batches VALUES(?,?)',(batch_id,json.dumps(dict(source_id=source_id,version=VERSION,created_at=time.time()))))
    return status(app.root,batch_id)

def queued(root):
    with database(root) as db:
        _tables(db)
        return [json.loads(r[0])['id'] for r in db.execute("SELECT document FROM reference_reanalysis_jobs WHERE json_extract(document,'$.status')='queued'")]

def reserved_local_ids(root):
    with database(root) as db:
        _tables(db)
        return {t['id'] for r in db.execute('SELECT document FROM reference_reanalysis_jobs') for job in [json.loads(r[0])] if job['status'] in ('queued','running','uncertain','awaiting_host_inspection') and not job.get('superseded_by_inspection') for t in job['targets'] if t['kind']=='local'}

def run(app,ident):
    import shutil
    if shutil.disk_usage(app.root).free<512*1024*1024:return dict(state='storage_full',id=ident,dispatched=False)
    from plugin_desktop import enabled
    if not enabled(app.root):return dict(state='paused')
    with database(app.root) as db:
        _tables(db);db.execute('BEGIN IMMEDIATE');found=db.execute('SELECT document FROM reference_reanalysis_jobs WHERE id=?',(ident,)).fetchone()
        if not found:raise ValueError('重分析任务不存在。')
        job=json.loads(found[0])
        if job['status']!='queued':return dict(state=job['status'],id=ident)
        from production_store import _process_state
        job.update(status='running',owner=dict(pid=os.getpid(),started=_process_state(os.getpid())[1]),started_at=time.time());_put(db,job)
    folder=Path(job['source_path']).parent;client=None;received=False;sent=False
    try:
        from reference_grounding import recognition_instruction
        source=Path(job['source_path'])
        if hashlib.sha256(source.read_bytes()).hexdigest()!=job['source_sha256']:raise ValueError('原图快照指纹变化。')
        with Image.open(source) as pic:
            full=ImageOps.exif_transpose(pic).convert('RGBA');overview=full.copy();overview.thumbnail((3072,3072));preview=folder/'inspection.png';overview.save(preview,'PNG')
            images=[preview];boxes=[]
            if max(full.size)>2048:
                for i,(x,y) in enumerate(((0,0),(.5,0),(0,.5),(.5,.5))):
                    w,h=full.size;crop=full.crop((int(x*w),int(y*h),int((x+.5)*w),int((y+.5)*h)));crop.thumbnail((1536,1536))
                    path=folder/('detail-'+str(i)+'.png');crop.save(path,'PNG');images.append(path);boxes.append([x,y,.5,.5])
        instructions=PROMPT+'\n新版协议优先：'+recognition_instruction()+'\n附图第一张完整图，后续局部坐标：'+json.dumps(boxes)+'。所有识别区域仍基于完整图。'
        payload=dict(store=False,max_output_tokens=4200,instructions=instructions,input=[dict(role='user',content=[dict(type='input_text',text='重新分析真实原图，输出约定JSON，不猜偏好。')])])
        from desktop_settings import read
        backend=read(app.root)['analysis_backend']
        if backend=='codex_agent':
            from connected_text_model import Client
            client=Client(app.root,reference_analysis=True);models=client.models();model=models.get('default_model')
            if 'medium' in models.get('reasoning_efforts',{}).get(model,[]):payload['reasoning']={'effort':'medium'}
            if model not in models.get('vision_models',[]):raise ValueError('当前Codex未声明看图能力，未改用其他服务。')
        else:
            from api_plugin import status as flags
            if not flags(app)['use_internal_api']:raise ValueError('内部API关闭，未派发重分析。')
            from automatic_reference_analysis import readiness
            ready,message=readiness(app)
            if not ready:raise ValueError(message)
            from configured_production import configuration
            from robot import Provider
            values,config=configuration(app);model=config['models']['vision']
            provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
            payload['input'][0]['content'].extend(dict(type='input_image',image_url='data:image/png;base64,'+base64.b64encode(p.read_bytes()).decode('ascii')) for p in images)
        payload['model']=model
        request=dict(id=ident,backend=backend,model=model,source_sha256=job['source_sha256'],images=[dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in images],instructions=instructions,source_id=job['source_id'])
        from plugin_aesthetics import _write,_analysis_json
        _write(folder/'request.json',request);job.update(backend=backend,model=model)
        from ledger import LedgerStore
        def account(state,usage=None):
            LedgerStore(app.root).sync_tasks([dict(id=ident,spec={'mode':'live'},provider={'base_url':'codex_app_server' if client else config.get('base_url','')},calls=[dict(kind='text',operation='aesthetic_reanalysis',stage='aesthetic_analysis',status=state,model=model,billing_route='host_plan' if client else 'api',started_at=job['started_at'],reservation_usd=None,usage=usage or {})])])
        with database(app.root) as db:_put(db,job)
        import shutil
        if shutil.disk_usage(app.root).free<64*1024*1024:raise OSError('Insufficient space for the original response receipt')
        account('started');sent=True
        response=client.generate(model,payload,image=images) if client else provider.call('responses',payload)
        received=True;_write(folder/'provider-response.json',response);account('returned',response.get('usage'))
        from production_engine import response_text
        value=_analysis_json(response_text(response));analysis=validate_analysis(value)
        if analysis.get('recognition',{}).get('version')!=VERSION:raise ValueError('未返回新版区域识别。')
        job.update(status='completed',outcome='received',analysis=analysis,request=request,codex_receipt=response.get('codex_receipt'),completed_at=time.time())
        _apply(app,job)
    except Exception as error:
        outcome='received' if received else getattr(error,'outcome','unknown' if sent else 'not_sent')
        job.update(status='uncertain' if outcome=='unknown' else 'needs_attention',outcome=outcome,error='重分析未完成；旧分析、偏好和原请求保留，未自动重发。',error_type=type(error).__name__,error_code=getattr(error,'code',None))
    finally:
        if client:client.close()
        with database(app.root) as db:_tables(db);_put(db,job)
    return dict(state=job['status'],id=ident)

def resume_unsent(app,batch_id,reason):
    if not isinstance(reason,str) or not reason.strip() or len(reason)>500:raise ValueError('需要已修复的未派发原因。')
    resumed=[]
    with database(app.root) as db:
        _tables(db);db.execute('BEGIN IMMEDIATE')
        jobs=[json.loads(r[0]) for r in db.execute('SELECT document FROM reference_reanalysis_jobs')]
        for job in jobs:
            if job['batch_id']!=batch_id or job['status']!='needs_attention' or job.get('outcome')!='not_sent':continue
            folder=Path(job['source_path']).parent
            if (folder/'provider-response.json').exists():continue
            job.setdefault('resume_history',[]).append(dict(reason=reason,at=time.time(),prior_status=job['status'],prior_outcome=job['outcome']))
            job.update(status='queued');_put(db,job);resumed.append(job['id'])
    return dict(resumed=resumed,model_calls=0,unknown_requests_replayed=False)

def reconcile_saved(app,batch_id):
    """Apply a real already-saved response after its original worker exited."""
    from production_store import _process_state
    from plugin_aesthetics import _analysis_json
    from production_engine import response_text
    with database(app.root) as db:
        _tables(db);jobs=[json.loads(r[0]) for r in db.execute('SELECT document FROM reference_reanalysis_jobs')]
    recovered=[];unresolved=[]
    for job in jobs:
        if job['batch_id']!=batch_id or job['status'] not in ('running','uncertain','needs_attention'):continue
        owner=job.get('owner') or {};alive,started=_process_state(owner.get('pid')) if owner.get('pid') else (False,None)
        if alive is not False and (started is None or owner.get('started') is None or started==owner.get('started')):continue
        folder=Path(job['source_path']).parent;response_file=folder/'provider-response.json'
        if not response_file.is_file():continue
        try:
            request=json.loads((folder/'request.json').read_text(encoding='utf-8'))
            if request['id']!=job['id'] or request['source_sha256']!=job['source_sha256']:raise ValueError('原请求绑定不一致。')
            if hashlib.sha256(Path(job['source_path']).read_bytes()).hexdigest()!=job['source_sha256']:raise ValueError('原图快照已变化。')
            response=json.loads(response_file.read_text(encoding='utf-8'));analysis=validate_analysis(_analysis_json(response_text(response)))
            if analysis.get('recognition',{}).get('version')!=VERSION:raise ValueError('不是新版识别结果。')
            job.update(status='completed',outcome='received',analysis=analysis,request=request,backend=request['backend'],model=request['model'],codex_receipt=response.get('codex_receipt'),completed_at=time.time(),locally_reconciled=True)
            _apply(app,job)
            with database(app.root) as db:_put(db,job)
            recovered.append(job['id'])
        except (ValueError,OSError,KeyError,TypeError):unresolved.append(job['id'])
    return dict(recovered=recovered,unresolved=unresolved,model_calls=0,original_requests_replayed=False)

def _apply(app,job):
    # Validate every current local source before committing any local replacement.
    with database(app.root) as db:
        _tables(db);db.execute('BEGIN IMMEDIATE')
        for t in job['targets']:
            if t['kind']!='local':continue
            found=db.execute('SELECT document FROM cases WHERE id=?',(t['id'],)).fetchone()
            if not found:continue # A user deletion must not be resurrected.
            row=json.loads(found[0])
            if row['sha256']!=t['source_sha256']:raise ValueError('分析期间案例原图已变化。')
            image_path(app.root,row,False,db=db)
            from aesthetic_library import preference_options
            retained={o['id']:o for o in row.get('retained_preference_options',[])}
            retained.update({o['id']:{k:o[k] for k in ('id','text')} for o in preference_options(row) if o['choice'] in ('liked','disliked')})
            row['retained_preference_options']=list(retained.values())
            history=dict(analysis=row.get('analysis'),analysis_job=row.get('analysis_job'),source_sha256=row['sha256'],at=time.time())
            db.execute('INSERT OR IGNORE INTO case_analysis_history VALUES(?,?,?)',(row['id'],job['id'],json.dumps(history,ensure_ascii=False)))
            row.update(analysis=copy.deepcopy(job['analysis']),status='analyzed',revision=row['revision']+1,
                analysis_job=dict(id=job['id'],status='completed',recognition_version=VERSION,backend=job['backend'],model=job['model'],source_sha256=t['source_sha256'],completed_at=job['completed_at']))
            _save(db,row)
    from bundled_preferences import database as bundle_db
    with bundle_db(app.root) as db:
        for t in job['targets']:
            if t['kind']=='bundled':db.execute('INSERT OR REPLACE INTO analysis_overrides VALUES(?,?,?,?)',(t['id'][7:],t['source_sha256'],json.dumps(job['analysis'],ensure_ascii=False),job['id']))


def restore_confirmed_options(root):
    """Repair display bindings from original local history; choices stay untouched."""
    restored=[]
    with database(root) as db:
        _tables(db);db.execute('BEGIN IMMEDIATE')
        jobs={r[0]:json.loads(r[1]) for r in db.execute('SELECT id,document FROM reference_reanalysis_jobs')}
        for ident,job_id,raw in db.execute('SELECT case_id,job_id,document FROM case_analysis_history').fetchall():
            found=db.execute('SELECT document FROM cases WHERE id=?',(ident,)).fetchone()
            if not found:continue
            row=json.loads(found[0]);old=json.loads(raw);target=next((t for t in jobs.get(job_id,{}).get('targets',[]) if t['kind']=='local' and t['id']==ident),None)
            if not target or row['sha256']!=target['source_sha256']:continue
            choices=row.get('preference_choices',{});retained={o['id']:o for o in row.get('retained_preference_options',[])};before=len(retained)
            for idea in (old.get('analysis') or {}).get('preference_hypotheses',[]):
                key=hashlib.sha256(idea['text'].encode('utf-8')).hexdigest()
                if choices.get(key) in ('liked','disliked'):retained.setdefault(key,dict(id=key,text=idea['text']))
            if len(retained)!=before:
                row['retained_preference_options']=list(retained.values());row['revision']+=1;_save(db,row);restored.append(ident)
    return dict(restored=restored,model_calls=0)


def prepare_host_inspection(app,ident,source_id):
    if not isinstance(source_id,str) or not source_id.strip():raise ValueError('需要本次实际Agent看图的来源说明。')
    with database(app.root) as db:
        _tables(db);db.execute('BEGIN IMMEDIATE')
        found=db.execute('SELECT document FROM reference_reanalysis_jobs WHERE id=?',(ident,)).fetchone()
        if not found:raise ValueError('原任务不存在。')
        parent=json.loads(found[0]);_host_recovery_allowed(parent)
        child_id=hashlib.sha256((ident+':current-host-inspection-v2').encode()).hexdigest()[:32]
        saved=db.execute('SELECT document FROM reference_reanalysis_jobs WHERE id=?',(child_id,)).fetchone()
        if saved:child=json.loads(saved[0])
        else:
            child=dict(id=child_id,parent_job_id=ident,batch_id=parent['batch_id'],targets=parent['targets'],source_path=parent['source_path'],source_sha256=parent['source_sha256'],recognition_version=VERSION,status='awaiting_host_inspection',backend='current_host_agent',model='host_current_unspecified',source_id=source_id,created_at=time.time())
            _put(db,child)
    data=Path(child['source_path']).read_bytes()
    if hashlib.sha256(data).hexdigest()!=child['source_sha256']:raise ValueError('原图指纹不符。')
    with Image.open(io.BytesIO(data)) as image:
        view=ImageOps.exif_transpose(image).convert('RGBA');view.thumbnail((2048,2048));out=io.BytesIO();view.save(out,'PNG')
    viewed=out.getvalue();inspection=hashlib.sha256(viewed).hexdigest()
    child['inspection_sha256']=inspection
    with database(app.root) as db:_put(db,child)
    from reference_grounding import recognition_instruction
    return dict(job_id=child_id,parent_job_id=ident,original_path=child['source_path'],source_sha256=child['source_sha256'],inspection_sha256=inspection,
        instruction=PROMPT+'\n'+recognition_instruction()+'当前Agent实际看图提炼；这是独立补充，不重发或伪造原模型请求成功。',
        inspection_image=dict(type='image',mimeType='image/png',data=base64.b64encode(viewed).decode()),model_calls=0)


def _host_recovery_allowed(parent):
    if parent['status']=='running':
        from production_store import _process_state
        owner=parent.get('owner') or {};alive,started=_process_state(owner.get('pid')) if owner.get('pid') else (None,None)
        if alive is not False and not (started is not None and owner.get('started') is not None and started!=owner['started']):raise ValueError('原执行者仍存活或无法确认；不能抢占分析。')
    elif parent['status'] not in ('blocked','uncertain','needs_attention'):raise ValueError('仅补充已经结束但未完成的原工序。')


def commit_host_inspection(app,ident,value,inspection_sha256,source_id):
    analysis=validate_analysis(value)
    if analysis.get('recognition',{}).get('version')!=VERSION:raise ValueError('需要新版区域观察。')
    with database(app.root) as db:
        _tables(db);saved=db.execute('SELECT document FROM reference_reanalysis_jobs WHERE id=?',(ident,)).fetchone()
        if not saved:raise ValueError('先准备真实原图检查。')
        child=json.loads(saved[0]);parent=json.loads(db.execute('SELECT document FROM reference_reanalysis_jobs WHERE id=?',(child['parent_job_id'],)).fetchone()[0])
    if child.get('inspection_sha256')!=inspection_sha256 or child.get('source_id')!=source_id:raise ValueError('实际检查回执不匹配。')
    if hashlib.sha256(Path(child['source_path']).read_bytes()).hexdigest()!=child['source_sha256']:raise ValueError('原图指纹已变化。')
    if child['status']=='completed':
        if child['analysis']!=analysis:raise ValueError('原补充已有其他分析，不能覆盖。')
        return dict(job_id=ident,status='completed',idempotent=True,model_calls=0)
    _host_recovery_allowed(parent)
    child.update(status='completed',analysis=analysis,completed_at=time.time(),outcome='host_image_inspected',evidence=dict(kind='current_agent_actual_image_inspection',verification='agent_reported_inspection_image_bytes_verified',source_id=source_id,source_sha256=child['source_sha256'],inspection_sha256=inspection_sha256,original_request_replayed=False))
    _apply(app,child)
    with database(app.root) as db:
        db.execute('BEGIN IMMEDIATE');_put(db,child)
        parent['superseded_by_inspection']=ident;_put(db,parent)
    return dict(job_id=ident,status='completed',original_request_status_preserved=parent['status'],model_calls=0)
