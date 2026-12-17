"""Current input, review and delivery facts; history is never rewritten."""
import copy,hashlib,json,time
from pathlib import Path

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def staged_references(project):
    plan = project.get('work_plan', {})
    return plan.get('mode') == 'host_composed_v1' and any(
        item.get('staged_references') for item in plan.get('deliverables', []))


def input_binding(project,asset_id=None):
    assets=project.get('assets',[])
    if asset_id:
        assets=[a for a in assets if a['id']==asset_id]
        if not assets:raise ValueError('素材不属于当前任务。')
    binding=dict(project_id=project['id'],input_revision=project['input_revision'],requirement=project['requirement'],
        settings=project.get('settings',{}),design_version=project.get('design_version'),
        references=[{k:r.get(k) for k in ('id','file','sha256','role')} for r in project.get('attachments',[])],
        assets=[{k:a.get(k) for k in ('id','revision','current_version','model_views','pixel_checks')} for a in assets])
    workflow=project.get('workflow_context',{})
    if workflow.get('quality_policy')==1:
        # Guide-read/UI heartbeats do not invalidate work; changed visual decisions do.
        sources = workflow.get('reference_sources', [])
        if staged_references(project):
            # Only the first binding of an unobserved reference can change in this
            # mode. Each dependent node waits for that binding before admission.
            sources = [{key: source.get(key) for key in ('id','sha256','role','purpose','inspection_sha256')}
                       for source in sources]
        binding['visual_workflow']=dict(context_id=workflow.get('id'),policy=1,
            design_digest=digest(workflow.get('design_plan')),
            references_digest=digest(sources))
    return binding

def review_state(project):
    review=project.get('task_review',{})
    # Older review records are bound by their asset approvals, not by timestamps.
    bound=review.get('input_revision')==project['input_revision']
    approvals=[a.get('agent_approval',{}) for a in project.get('assets',[])]
    if 'input_revision' not in review and review:
        bound=not approvals or all(a.get('input_revision')==project['input_revision'] for a in approvals)
    if bound and project.get('assets'):
        for asset in project['assets']:
            approval=asset.get('agent_approval',{});version=next((v for v in asset.get('versions',[]) if v['id']==asset.get('current_version')),None)
            if not version or approval.get('version_id')!=asset.get('current_version') or approval.get('artifact_sha256')!=version.get('sha256'):bound=False
    outcome=review.get('outcome') if bound else None
    return dict(status='completed' if bound and review.get('status')=='agent_completed' else 'pending',
                outcome=outcome,bound_to_current_input=bound,human_approved=False)

def delivery_state(project):
    selected=project.get('selected_delivery')
    if not selected:return dict(status='unselected',source=None,engine_acceptance=False)
    if selected.get('input_digest')!=digest(input_binding(project)):
        return dict(status='stale',source=copy.deepcopy(selected),engine_acceptance=False)
    row=next((r for r in project.get('external_steps',{}).values() if r.get('candidate_id')==selected.get('candidate_id')),None)
    if row and (row.get('quality_contract') or row.get('review',{}).get('status')=='completed'):
        from creative_quality import require_delivery_review
        try:require_delivery_review(project,row)
        except ValueError as exc:return dict(status='review_blocked',source=copy.deepcopy(selected),engine_acceptance=False,reason=str(exc))
    try:
        path=Path(selected['file'])
        from creative_quality import file_digest_for_view
        sha=file_digest_for_view(path)
        valid=sha==selected['sha256']
    except (OSError,KeyError):valid=False
    return dict(status='verified' if valid else 'missing_or_changed',source=copy.deepcopy(selected),
                engine_acceptance=False,format=selected.get('format','source'))

def facts(project,job=None):
    review=review_state(project);delivery=delivery_state(project)
    unknown=any(r.get('status')=='uncertain' and not r.get('resolved') for r in project.get('runs',[]))
    external=[copy.deepcopy(r) for r in project.get('external_steps',{}).values() if r.get('input_revision')==project['input_revision']]
    for row in external:row.pop('claim_token',None)
    unknown=unknown or any(r['status']=='needs_reconciliation' or r['status'] in ('claimed','running') and r.get('lease_until',0)<time.time() for r in external)
    running=any(r['status'] in ('claimed','running') for r in external)
    checks=project.get('technical_checks',[])
    hard_failure=any(c.get('status')=='not_satisfied' and c.get('input_revision',project['input_revision'])==project['input_revision'] for c in checks)
    selected=next((r for r in external if r.get('candidate_id')==(project.get('selected_delivery') or {}).get('candidate_id')),None)
    current_digest=digest(input_binding(project))
    current_external=[r for r in external if r.get('input_digest')==current_digest]
    if selected and selected.get('input_digest')!=current_digest:selected=None
    if selected and selected.get('review',{}).get('status')=='completed':
        review=dict(status='completed',outcome=selected['review']['outcome'],bound_to_current_input=True,human_approved=False,
                    basis='selected_external_candidate',candidate_id=selected['candidate_id'])
    relevant=[selected] if selected else [r for r in current_external if (r.get('quality_contract') or {}).get('stage')=='delivery']
    if not relevant:relevant=current_external
    status=(job or {}).get('status') or project.get('phase','draft')
    if unknown:status='needs_reconciliation'
    elif hard_failure or review['outcome']=='not_satisfied' or any(r.get('review',{}).get('outcome')=='not_satisfied' for r in relevant):status='review_failed'
    elif review['outcome']=='uncertain' or any(r.get('review',{}).get('outcome')=='uncertain' for r in relevant):status='review_uncertain'
    elif running:status='running'
    elif selected and review['status']=='completed' and review['outcome']=='satisfied':status='agent_completed' if delivery['status']=='verified' else 'reviewed_awaiting_delivery'
    elif review['status']=='completed' and review['outcome']=='satisfied':status='agent_completed'
    return dict(input_revision=project['input_revision'],input_digest=digest(input_binding(project)),
                status=status,execution='unknown' if unknown else 'running' if running else (job or {}).get('status',project.get('phase')),
                candidate='invalid' if hard_failure or review['outcome']=='not_satisfied' else 'pending_verification',review=review,delivery=delivery,
                legacy_job_delivery=copy.deepcopy((job or {}).get('delivery')),external_steps=copy.deepcopy(external),
                quality=dict(policy=project.get('workflow_context',{}).get('quality_policy'),
                    technical_outcome=selected.get('review',{}).get('technical_outcome') if selected else None,
                    visual_outcome=selected.get('review',{}).get('visual_outcome') if selected else None,
                    human_accepted=False,independently_judged=False))

def select_delivery(store,pid,candidate_id,source,sha256,format='source'):
    """Select a registered current candidate, never newest-by-time."""
    p=store.get(pid)
    from composed_image_route import required
    if required(p) and not p.get('active_workflow_run'):
        raise ValueError('须先完成当前作品的组合流程。')
    known=[r for r in p.get('title_animations',[]) if r.get('key')==candidate_id and r.get('input_revision')==p['input_revision']]
    known += [r for r in p.get('external_steps',{}).values() if r.get('candidate_id')==candidate_id and r.get('input_revision')==p['input_revision']]
    reviewed=p.get('task_review',{})
    if reviewed.get('fingerprint')==candidate_id and reviewed.get('input_revision')==p['input_revision']:known.append(reviewed)
    if not known:raise ValueError('交付必须绑定当前修订的已登记候选。')
    if p.get('active_workflow_run'):
        scoped=next((r for r in known if r.get('candidate_id')==candidate_id),{})
        target=scoped.get('target_profile',{})
        if target.get('workflow_binding',{}).get('run_id')!=p['active_workflow_run'] or target.get('quality_stage')!='delivery':
            raise ValueError('组合任务须选择本计划的已审交付节点，关键画面不能跳过导出。')
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(store.root.parent/'workbench.sqlite3')) as db:
            run=json.loads(db.execute('SELECT document FROM workflow_runs WHERE id=?',(p['active_workflow_run'],)).fetchone()[0])
        node=next((n for n in run['plan']['nodes'] if n['id']==target['workflow_binding']['node_id']),{})
        item=next((d for d in run['plan'].get('deliverables',[]) if d['id']==target.get('deliverable_id')), {})
        if item.get('sequence'):
            sequence=scoped.get('tool_receipt',{}).get('sequence',{})
            if target.get('media')!='title_animation' or sha256!=sequence.get('archive_sha256'):raise ValueError('序列帧需求只能选择实际动画完整包，不能交付静态关键画面。')
        if node.get('unit')!='host_compress':raise ValueError('交付必须经过本款固定无损压缩，规格导出不能跳过此节点。')
        from workflow_composition import verify_compression
        parent_step=run['nodes'][node['depends_on'][0]].get('source_step')
        verify_compression(p['external_steps'][parent_step],scoped)
    from creative_quality import require_delivery_review
    for row in known:
        if row.get('candidate_id'):require_delivery_review(p,row)
        elif p.get('workflow_context',{}).get('quality_policy')==1 and review_state(p)['outcome']!='satisfied':
            raise ValueError('完整产物尚未完成当前修订的美术审查，不能选择为交付。')
    permitted=[]
    for row in known:
        permitted.extend(row.get(k) for k in ('archive','runtime_archive') if row.get(k))
        permitted.extend(f['file'] for f in row.get('files',[]))
        if row.get('unity_game',{}).get('archive'):permitted.append(row['unity_game']['archive'])
    path=Path(source).resolve()
    if str(path) not in [str(Path(f).resolve()) for f in permitted]:raise ValueError('文件不属于此候选。')
    with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
    if actual!=sha256:raise ValueError('交付文件已变化。')
    binding=digest(input_binding(p))
    def save(doc):
        if digest(input_binding(doc))!=binding:raise ValueError('交付选择期间输入变化。')
        doc.setdefault('delivery_selection_history',[]).append(doc.get('selected_delivery'))
        doc['selected_delivery']=dict(candidate_id=candidate_id,file=str(path),sha256=sha256,format=format,input_revision=doc['input_revision'],input_digest=binding)
        did=next((r.get('target_profile',{}).get('deliverable_id') for r in known if r.get('candidate_id')==candidate_id),None)
        if did:doc.setdefault('selected_deliveries',{})[did]=copy.deepcopy(doc['selected_delivery'])
    return store.change(pid,save)['selected_delivery']
