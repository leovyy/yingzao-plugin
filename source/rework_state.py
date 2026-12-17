"""Explicit revision-bound rework requests; no production is started here."""
import copy,hashlib,json,time


def candidate_binding(project):
    from model_workflow import current_model
    from vfx_workflow import current_output
    rows=[]
    for asset in project.get('assets',[]):
        rows.append(dict(id=asset['id'],version=asset.get('current_version'),
            model=current_model(project,asset),vfx=current_output(project,asset)))
    value=dict(revision=project.get('input_revision'),design=project.get('design_version'),assets=rows,
               title=project.get('title_animations',[])[-1:] or None)
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def request(app,pid,reason,request_id,*,integration_issue=None,rejected_binding=None):
    """Record the user's rejection without replacing assets or their receipts."""
    if not isinstance(reason,str) or not reason.strip():raise ValueError('返工须保留实际原因。')
    if not isinstance(request_id,str) or not request_id.strip():raise ValueError('返工须有稳定请求编号。')
    project=app.store.get(pid);old=project.get('rework_request',{})
    if old.get('id')==request_id:return old
    record=dict(schema=1,id=request_id,reason=reason.strip(),requested_at=time.time(),
        input_revision=project['input_revision'],status='requested',review_status='pending',
        rejected_binding=rejected_binding or candidate_binding(project),human_approved=False)
    if integration_issue:record['integration_issue']=str(integration_issue)
    def save(doc):
        if doc.get('rework_request'):doc.setdefault('rework_history',[]).append(copy.deepcopy(doc['rework_request']))
        doc['rework_request']=copy.deepcopy(record)
        app.store.event(doc,'用户要求返工：'+reason.strip())
    app.store.change(pid,save)
    from configured_production import tracked_job,save_job
    job=tracked_job(app,pid)
    if job and job.get('status') not in ('queued','running','needs_reconciliation'):
        job.setdefault('rework_history',[]).append(dict(at=record['requested_at'],previous_status=job.get('status'),request_id=request_id))
        job.update(status='integration_pending' if integration_issue else 'rework_required',rework_request=copy.deepcopy(record))
        save_job(app,job)
    return record


def candidate_ready(app,pid,request_id,*,evidence):
    if not evidence:raise ValueError('候选须有实际保存证据。')
    project=app.store.get(pid)
    if project.get('rework_request',{}).get('id')!=request_id:raise ValueError('返工请求已变化。')
    proof=validate_goal(app,project)
    if not proof['ok']:raise ValueError('最终交付尚未齐备：'+'；'.join(proof['issues']))
    binding=candidate_binding(project)
    def save(doc):
        doc['rework_request'].update(status='candidate_pending_review',candidate_binding=binding,
            candidate_evidence=dict(provided=copy.deepcopy(evidence),verified=proof),candidate_saved_at=time.time())
    app.store.change(pid,save)


def validate_goal(app,project):
    """Read/inspect the current final artifact; never renders or calls providers."""
    from pathlib import Path
    from creation_workflows import resolve
    kind=resolve(project)['kind'];issues=[];proof=[]
    try:
        if project['settings'].get('title_animation'):
            from animation_surface import snapshot
            from title_animation import inspect,contract
            motion=snapshot(app,project['id'],project)['current']
            if not motion:raise ValueError('缺少绑定当前输入及全部图层的称号动画')
            folder=Path(motion['folder']);manifest=inspect(folder)
            # inspect returns a report on some versions; manifest is the durable contract.
            manifest=json.loads((folder/'animation.json').read_text('utf-8'))
            if manifest.get('created_at',0)<=project['rework_request']['requested_at']:raise ValueError('称号动画仍为本次拒绝前的旧候选')
            if contract(manifest['contract'])!=contract(project['settings']['title_animation']):raise ValueError('称号时序契约不是当前版本')
            composition=project.get('title_layer_composition')
            if composition:
                keys=('letters','gate','sword') if composition.get('schema')==2 else ('letters','gate')
                expected={}
                for key in keys:
                    asset=next(a for a in project['assets'] if a['id']==composition[key])
                    version=next(v for v in asset['versions'] if v['id']==asset['current_version'])
                    expected[key]=version['sha256']
                if {k:v['sha256'] for k,v in manifest.get('layer_sources',{}).items()}!=expected:raise ValueError('动画未消费当前全部图层')
            proof.append(dict(kind='title_animation',key=motion['key'],manifest_sha256=hashlib.sha256((folder/'animation.json').read_bytes()).hexdigest(),input_revision=project['input_revision']))
        elif kind=='models':
            from model_workflow import delivery_check
            for asset in project['assets']:
                model=delivery_check(app.store,project,asset)
                if model.get('at',0)<=project['rework_request']['requested_at']:raise ValueError('当前模型仍为返工前的旧产物')
                if model.get('backend')=='qijimu_rock_golem' or any(t in project['requirement'] for t in ('行走','攻击','休息','静置')):
                    if not all(model.get(key) for key in ('manifest','validation','walk','attack','idle')):raise ValueError('完整BOSS缺少骨架动作与导出验证')
                proof.append(dict(kind='model',asset_id=asset['id'],sha256=model['sha256']))
        elif kind=='vfx':
            from vfx_workflow import delivery_check
            for asset in project['assets']:
                manifest,output=delivery_check(app.store,project,asset)
                if output.get('at',0)<=project['rework_request']['requested_at']:raise ValueError('当前特效仍为返工前旧产物')
                proof.append(dict(kind='vfx',manifest_sha256=output['manifest_sha256']))
            if project['rework_request'].get('integration_issue'):raise ValueError(project['rework_request']['integration_issue'])
        else:
            from delivery_validation import validate_delivery
            validation=validate_delivery(app.store,project,require_approval=False)
            if not validation['ok']:raise ValueError('当前素材技术检查未通过')
            if not project.get('assets') and not project.get('design_version'):raise ValueError('没有实际产物')
            proof.append(dict(kind=kind,input_revision=project['input_revision']))
    except (OSError,ValueError,KeyError,TypeError,StopIteration) as exc:issues.append(str(exc))
    return dict(ok=bool(proof) and not issues,issues=issues,artifacts=proof,input_revision=project['input_revision'])


def review_result(doc,outcome,reviewer,at):
    request=doc.get('rework_request')
    if request:
        request.update(status='reviewed' if outcome=='satisfied' else 'review_failed',review_status=outcome,
            reviewed_binding=candidate_binding(doc),reviewer=copy.deepcopy(reviewer),reviewed_at=at)
