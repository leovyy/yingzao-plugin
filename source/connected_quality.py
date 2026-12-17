"""Durable asset steps for an active agent with its own native image tool.

No API selection, queue to a second agent, automatic resend or human approval.
The current agent reads the returned references, dispatches its native tool,
and commits the real unchanged PNG and content-bound visual assessment.
"""
import copy
import hashlib
import json
import time
import uuid
import re

from production_budget import ProjectBudget


def prepare(app,pid,aid,operation_id,tool,model):
    from delivery_validation import reference_plan,review_inputs,contract_digest
    from aesthetic_direction import guidance,rubric
    from production_optimization import generated_count
    project=app.store.get(pid);asset=app.store.asset(project,aid)
    if asset['locked']:raise ValueError('已确认素材保持锁定，请明确解锁后再修改。')
    if not isinstance(operation_id,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}',operation_id):raise ValueError('制作步骤编号无效。')
    for value in (tool,model):
        if not isinstance(value,str) or not value.strip() or len(value)>160:raise ValueError('须声明本次实际工具与模型；未公开型号请如实填写。')
    existing=next((row for row in project.get('connected_image_jobs',[]) if row['operation_id']==operation_id),None)
    if existing:
        if (existing['asset_id'],existing['tool'],existing['model'])!=(aid,tool,model):raise ValueError('同一制作步骤不能更换素材、工具或模型。')
        return copy.deepcopy(existing)
    previous=next((row for row in reversed(project.get('connected_image_jobs',[])) if row['asset_id']==aid and row['status'] in ('prepared','dispatched')),None)
    if previous:return copy.deepcopy(previous)
    if app.store.execution_lease(pid):raise ValueError('原项目仍有执行，请核对原步骤，不另行派发。')
    attempts=generated_count(project,asset)
    if attempts>=1+project['settings']['reworks']:raise ValueError('当前素材原有图片预算已用完，保留候选；请明确调整预算后再制作。')
    refs=reference_plan(app.store,project,asset,max_images=5)
    content,criteria,_,_=review_inputs(app.store,project,asset)
    prompt=content+'\n'+guidance(project)+'\n仅制作当前一件，主体完整，遵循参考角色，不增加场景或无关元素。'
    from painting_baseline import apply as apply_painting_baseline
    prompt=apply_painting_baseline(prompt)
    from acceptance import validate_assessment
    from production_engine import selected_version
    source=selected_version(asset)
    for record in (source or {}).get('visual_reviews',[])[-1:]+(source or {}).get('quality_reviews',[])[-1:]:
        correction=validate_assessment(record['assessment'],record['expected_criteria']).get('suggested_correction','')
        if correction:prompt+='\n仅定向改进已发现问题，保留已满足项：'+correction
    jid=uuid.uuid4().hex;references=[]
    for index,ref in enumerate(refs['images']):
        relative='connected-inputs/'+jid+'-'+str(index)+'.png';path=app.store.file(pid,relative)
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(app.store.file(pid,ref['file']).read_bytes())
        references.append(dict(ref,file=relative,path=str(path)))
    row={'id':jid,'operation_id':operation_id,'asset_id':aid,'status':'prepared',
         'input_revision':project['input_revision'],'asset_revision':asset['revision'],
         'source_version_id':asset.get('current_version'),'contract_digest':contract_digest(asset),
         'tool':tool,'model':model,'prompt':prompt,'criteria':criteria,'aesthetic_criteria':rubric(project,asset),
         'size':asset['size'],'delivery_size':asset.get('delivery_size',asset['size']),'transparent':asset['transparent'],
         'references':references,'review_dependency_digest':refs['dependency_digest'],
         'output_directory':str(app.store.directory(pid)/'connected-output'),
         'created_at':time.time(),'instruction':'参考图片随工具结果提供。先调用dispatch_connected_asset取得dispatch_allowed=true，再用本轮实际工具仅执行一次。将真实PNG原样保存或复制到output_directory后complete_connected_asset，禁止重编码或改变alpha；软件只读入本项目已保存路径。失败调用fail_connected_asset如实记录rejected/not_sent/unknown，未知结果核对原调用，不重发。完成后inspect_connected_asset看实际图，再逐项提交review_connected_asset。先完成全部素材并分组检查整套一致性，再进行任务最终人工审核。'}
    (app.store.directory(pid)/'connected-output').mkdir(parents=True,exist_ok=True)
    owner='connected:'+row['id'];app.store.acquire_execution(pid,owner,'host_session',sticky=True)
    try:app.store.change(pid,lambda doc:doc.setdefault('connected_image_jobs',[]).append(copy.deepcopy(row)))
    except Exception:
        app.store.release_execution(pid,owner,force=True);raise
    return row


def _job(app,pid,jid):
    project=app.store.get(pid);job=next((row for row in project.get('connected_image_jobs',[]) if row['id']==jid),None)
    if not job:raise ValueError('当前任务没有此素材调用。')
    return project,job


def dispatch(app,pid,jid):
    project,job=_job(app,pid,jid)
    if job['status']!='prepared':return dict(job,dispatch_allowed=False)
    app.store.assert_execution_owner(pid,'connected:'+jid)
    asset=app.store.asset(project,job['asset_id'])
    if (project['input_revision']!=job['input_revision'] or asset['revision']!=job['asset_revision'] or
        asset['locked'] or asset['current_version']!=job['source_version_id']):raise ValueError('素材输入或版本已变化，未派发。')
    for ref in job['references']:
        if hashlib.sha256(app.store.file(pid,ref['file']).read_bytes()).hexdigest()!=ref['sha256']:raise ValueError('参考图已变化，未派发。')
    reserved=ProjectBudget(app.store,pid).reserve(jid,'image')
    if not reserved['dispatch_allowed']:return dict(job,dispatch_allowed=False)
    def mark(doc):
        row=next(row for row in doc['connected_image_jobs'] if row['id']==jid)
        if row['status']!='prepared':raise ValueError('原调用已登记，请核对，不重复派发。')
        row.update(status='dispatched',dispatched_at=time.time())
    app.store.change(pid,mark)
    return dict(job,status='dispatched',dispatch_allowed=True)


def complete(app,pid,jid,image_path,sha256):
    from production_engine import thumbnail
    from acceptance import image_fingerprint
    project,job=_job(app,pid,jid)
    if job['status']=='completed':
        if sha256!=job['sha256']:raise ValueError('此调用已有不同原返，不能覆盖。')
        return {'version_id':job['version_id'],'idempotent':True}
    if job['status'] not in ('dispatched','unknown','returned'):raise ValueError('尚未登记实际派发，不能提交原返。')
    if job.get('sha256') and job['sha256']!=sha256:raise ValueError('此调用已有不同原返，不能覆盖。')
    path=app.source(image_path);data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=sha256 or not image_fingerprint(data)['decoded']:raise ValueError('原返图片指纹不符或无法解码。')
    # Retain the paid original before revision checks or local import.
    saved=app.store.file(pid,'connected-returns/'+jid+'.png');saved.parent.mkdir(parents=True,exist_ok=True)
    if saved.exists() and saved.read_bytes()!=data:raise ValueError('原调用已经保存另一返回，不覆盖。')
    saved.write_bytes(data)
    budget=ProjectBudget(app.store,pid)
    if job['status']=='unknown':budget.reconcile(jid,outcome='returned',evidence='已核对本次工具原返文件SHA256：'+sha256)
    elif job['status']!='returned':budget.finish(jid)
    app.store.change(pid,lambda doc:next(row for row in doc['connected_image_jobs'] if row['id']==jid).update(status='returned',sha256=sha256,original_file='connected-returns/'+jid+'.png'))
    asset=app.store.asset(project,job['asset_id'])
    fingerprint=image_fingerprint(data);issues=[]
    if job['delivery_size']!='auto' and fingerprint['size']!=list(map(int,job['delivery_size'].split('x'))):issues.append('原返尺寸与交付要求不符，未静默缩放。')
    from PIL import Image
    with Image.open(saved) as image:
        if job['transparent'] and image.convert('RGBA').getchannel('A').getextrema()[0]==255:issues.append('需要透明底，原返尚不透明。')
    version={'id':uuid.uuid4().hex,'file':'connected-returns/'+jid+'.png','at':time.time(),'source':'connected_agent',
        'processed':False,'demo':False,'stale':False,'issues':issues,'pixel_size':fingerprint['size'],'sha256':sha256,
        'thumbnail':thumbnail(app.store,pid,'connected-returns/'+jid+'.png'),'connected_job_id':jid,
        'provenance':{'backend':job.get('backend','host_session'),'tool':job['tool'],'model':job['model'],'source_sha256':sha256,'operation_id':job['operation_id'],'attempt_id':job.get('attempt_id'),'retry_of':job.get('retry_of'),'route_reason':job.get('route_reason')}}
    version.update(review_reference_files=[{k:v for k,v in ref.items() if k!='path'} for ref in job['references']],
        review_dependency_digest=job['review_dependency_digest'])
    def commit(doc):
        output=app.store.asset(doc,job['asset_id'])
        if doc['input_revision']!=job['input_revision'] or output['revision']!=job['asset_revision'] or output['current_version']!=job['source_version_id'] or output['locked']:
            raise ValueError('原返回已保存但输入已变化，未覆盖当前候选。')
        output['versions'].append(copy.deepcopy(version));output.update(current_version=version['id'],state='review',revision=output['revision']+1)
        next(row for row in doc['connected_image_jobs'] if row['id']==jid).update(status='completed',version_id=version['id'],sha256=sha256,completed_at=time.time())
    try:app.store.change(pid,commit)
    finally:app.store.release_execution(pid,'connected:'+jid,force=True)
    return {'project_id':pid,'asset_id':job['asset_id'],'version_id':version['id'],'status':'candidate','human_accepted':False}


def review(app,pid,jid,assessment,aesthetic_assessment):
    from acceptance import make_review_record,review_status
    from production_engine import selected_version
    from delivery_validation import review_inputs
    from aesthetic_review import prepare as prepare_aesthetic,commit
    project,job=_job(app,pid,jid);asset=app.store.asset(project,job['asset_id']);version=selected_version(asset)
    signature=hashlib.sha256(json.dumps([assessment,aesthetic_assessment],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    if job.get('review_committed'):
        if signature!=job['review_signature']:raise ValueError('本轮已保存不同检查回执，不能覆盖。')
        return job['review_committed']
    if job['status']!='completed' or not version or version['id']!=job['version_id']:raise ValueError('检查必须对应当前真实返回。')
    if job.get('viewed_sha256')!=version['sha256']:raise ValueError('请先用inspect_connected_asset查看本次真实返回及参考，再提交逐项检查。')
    _,criteria,refs,context=review_inputs(app.store,project,asset)
    data=app.store.file(pid,version['file']).read_bytes()
    record=make_review_record(assessment,data,refs,criteria=criteria,context=context)
    record.update(scope='active_agent_advice',independent=False,tool=job['tool'],model=job['model'])
    prepared=prepare_aesthetic(app.store,pid,asset['id'])
    advice=prepared['cached'] if 'cached' in prepared else commit(app.store,pid,prepared['job']['job_id'],aesthetic_assessment)
    result={'visual_status':review_status(record),'aesthetic_status':advice['status'],'human_accepted':False,
        'review_source':'active_agent_advice','independent':False,'additional_model_dispatch':False,'review_cost_usd':None}
    def save(doc):
        output=selected_version(app.store.asset(doc,job['asset_id']))
        if output['id']!=version['id']:raise ValueError('检查期间版本已经变化，不能覆盖当前意见。')
        output.setdefault('visual_reviews',[]).append(record)
        output.setdefault('quality_reviews',[]).append(dict(advice,scope='active_agent_advice',independent=False))
        for row in doc.get('aesthetic_reviews',[]):
            if row['job_id']==advice['job_id']:row.update(review_source='active_agent_advice',independent=False,additional_model_dispatch=False)
        source=next((v for v in app.store.asset(doc,job['asset_id'])['versions'] if v['id']==job['source_version_id']),None)
        if source:
            from production_quality import choose_candidate,candidate_evidence
            candidates=[source,output]
            task={'artifacts':candidates,'spec':{'quality_criteria':job['aesthetic_criteria']},
                'visual_reviews':[dict(r,artifact_id=v['id']) for v in candidates for r in v.get('visual_reviews',[])],
                'quality_reviews':[dict(r,artifact_id=v['id']) for v in candidates for r in v.get('quality_reviews',[])]}
            if candidate_evidence(task,source):
                selection=choose_candidate(task)
                app.store.asset(doc,job['asset_id'])['current_version']=selection['artifact_id']
                result['automatic_selection']=selection
        if source:
            from delivery_validation import inspect_asset
            latest_asset=app.store.asset(doc,job['asset_id'])
            old=inspect_asset(app.store,doc,dict(latest_asset,current_version=source['id']))
            new=inspect_asset(app.store,doc,dict(latest_asset,current_version=output['id']))
            protected={r['check_id'] for r in old['checks'] if r['status']=='satisfied'}
            current_ok={r['check_id'] for r in new['checks'] if r['status']=='satisfied'}
            if not protected<=current_ok:
                latest_asset['current_version']=source['id'];result['technical_regression_retained']=True
        next(row for row in doc['connected_image_jobs'] if row['id']==jid).update(review_committed=copy.deepcopy(result),review_signature=signature)
    app.store.change(pid,save)
    return result


def inspect(app,pid,jid):
    from production_engine import selected_version
    project,job=_job(app,pid,jid);version=selected_version(app.store.asset(project,job['asset_id']))
    if job['status']!='completed' or not version or version['id']!=job['version_id']:raise ValueError('请先保存并选择本次实际原返。')
    path=app.store.file(pid,version['file']);data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=version['sha256']:raise ValueError('原返指纹已变化，请核对。')
    app.store.change(pid,lambda doc:next(row for row in doc['connected_image_jobs'] if row['id']==jid).update(viewed_sha256=version['sha256']))
    return {'job_id':jid,'version_id':version['id'],'sha256':version['sha256'],'criteria':job['criteria'],
        'aesthetic_criteria':job['aesthetic_criteria'],'image_paths':[str(path)]+[row['path'] for row in job['references']],
        'review_source':'active_agent_advice','independent':False}


def fail(app,pid,jid,outcome,failure=None):
    project,job=_job(app,pid,jid)
    if job['status']==outcome:return dict(job,dispatch_allowed=False)
    if job['status'] not in ('prepared','dispatched'):raise ValueError('原调用已经保存，不能改判。')
    if job['status']=='prepared' and outcome!='not_sent':raise ValueError('未派发只能记录not_sent。')
    if outcome not in ('not_sent','rejected','unknown'):raise ValueError('失败分类无效。')
    if job['status']=='dispatched':ProjectBudget(app.store,pid).fail(jid,outcome)
    from image_attempts import failure_record
    details=failure_record(failure,outcome)
    app.store.change(pid,lambda doc:next(row for row in doc['connected_image_jobs'] if row['id']==jid).update(status=outcome,failure=details))
    app.store.release_execution(pid,'connected:'+jid,uncertain=outcome=='unknown',force=outcome!='unknown')
    return {'job_id':jid,'status':outcome,'dispatch_allowed':False}


def prepare_set(app,pid,group_index=0):
    from production_quality import prepare_set_review_groups,prepare_set_review,get_set_review
    if app.store.execution_lease(pid):raise ValueError('请先保存原调用结果，再检查整套。')
    groups=prepare_set_review_groups(app.store,pid)
    if type(group_index) is not int or not 0<=group_index<len(groups):raise ValueError('分组索引超出当前清单。')
    cached=get_set_review(app.store,app.store.get(pid),groups[group_index])
    if cached:return {'cached':cached,'group_count':len(groups),'group_index':group_index}
    job=prepare_set_review(app.store,pid,groups[group_index])
    return dict(job,group_count=len(groups),group_index=group_index,
        review_source='active_agent_advice',independent=False,
        image_paths=[str(app.store.file(pid,job['contact_sheet']))]+[str(app.store.file(pid,p)) for p in job['reference_files']])


def commit_set(app,pid,jid,assessment):
    from production_quality import commit_set_review
    record=commit_set_review(app.store,pid,jid,assessment)
    def mark(doc):
        row=next(row for row in doc['set_reviews'] if row['job_id']==jid)
        row.update(review_source='active_agent_advice',independent=False,additional_model_dispatch=False)
    app.store.change(pid,mark)
    return dict(record,review_source='active_agent_advice',independent=False,human_accepted=False)
