"""Evidence-bound intermediate design review; final human review stays separate."""
import copy,hashlib,json,time
from api_plugin_review import prepare,validate_evidence
from acceptance import validate_assessment
from task_contracts import digest

def state(bridge,project_id):
    from configured_mcp import _app
    from creation_workflows import resolve
    from delivery_validation import selected_version,review_inputs
    project=bridge.store.get(project_id);kind=resolve(project)['kind'];app=_app(bridge)
    if not project.get('api_plugin') or kind not in ('models','vfx'):raise ValueError('此入口只用于插件模型或特效的中间设计自审。')
    if any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in project['runs']):raise ValueError('设计请求仍在途或未知，先核对原请求。')
    items=[]
    for asset in project['assets']:
        version=selected_version(asset)
        if not version or version.get('demo'):raise ValueError('尚无可审查的真实设计图。')
        content,criteria,references,context=review_inputs(bridge.store,project,asset,version)
        path=bridge.store.file(project_id,version['file']);sha=hashlib.sha256(path.read_bytes()).hexdigest()
        if sha!=version['sha256']:raise ValueError('设计文件已变化，不能沿旧版本审查。')
        items.append(dict(id=asset['id'],kind='asset',name=asset['name'],file=version['file'],version_id=version['id'],sha256=sha,criteria=criteria))
    if not items:raise ValueError('尚无逐件设计图，AI须先沿原任务生成设计。')
    evidence=prepare(app,project,items)
    # The downstream model/effect does not exist at this design gate yet.
    # Preserve actual image/constraint failures; defer only final native files.
    for row in evidence['technical_checks']:
        row['checks']=[c for c in row.get('checks',[]) if c.get('check_id') not in ('model_files','vfx_files','animation_files')]
        row['technical_status']='not_satisfied' if any(c.get('status')=='not_satisfied' for c in row['checks']) else 'satisfied'
    evidence['deferred_checks']=['最终模型/特效原生文件、消费读回和整体质量在制作完成后另行验收。']
    fingerprint=digest(dict(input_revision=project['input_revision'],kind=kind,items=items,evidence=evidence))
    return dict(project_id=project_id,input_revision=project['input_revision'],kind=kind,fingerprint=fingerprint,items=items,
        review_evidence=evidence,review_evidence_digest=digest(evidence),human_accepted=False,model_calls=0,
        instruction='这是中间设计自审，由当前AI实际看全图、原尺寸局部、参考和上一候选，按每项criteria提交judgments。通过后自动继续原制作，不向用户索要中间批准；问题先定向修复并重审。只有最终交付留给人工审查。')

def submit(bridge,project_id,fingerprint,judgments,reviewer,request_id):
    from configured_mcp import _app
    app=_app(bridge)
    if not isinstance(request_id,str) or not 1<=len(request_id)<=160:raise ValueError('中间自审需要稳定request_id。')
    if not isinstance(reviewer,dict) or reviewer.get('kind')!='agent' or not reviewer.get('name') or not reviewer.get('tool'):raise ValueError('中间自审须标记真实智能体审查来源。')
    signature=digest(dict(project_id=project_id,fingerprint=fingerprint,judgments=judgments,reviewer=reviewer))
    with bridge.guard:
        with app.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS plugin_design_review_receipts(id TEXT PRIMARY KEY,signature TEXT,document TEXT)')
            old=db.execute('SELECT signature,document FROM plugin_design_review_receipts WHERE id=?',(request_id,)).fetchone()
            if old:
                if old[0]!=signature:raise ValueError('自审编号已绑定其他内容。')
                if not old[1]:return dict(status='needs_reconciliation',automatic_replay=False,model_calls=0)
                prior=json.loads(old[1])
                if state(bridge,project_id)['fingerprint']!=fingerprint:return dict(prior,status='stale_review',historical=True,idempotent=True,automatic_replay=False)
                return dict(prior,idempotent=True)
        current=state(bridge,project_id)
        if current['fingerprint']!=fingerprint:raise ValueError('需求、设计或参考已变化，请重新审查。')
        if not isinstance(judgments,list) or {j.get('id') for j in judgments}!={i['id'] for i in current['items']} or len(judgments)!=len(current['items']):raise ValueError('须逐件审查当前设计。')
        statuses=[]
        for item in current['items']:
            j=next(j for j in judgments if j['id']==item['id'])
            if j.get('sha256')!=item['sha256']:raise ValueError('设计审查图片指纹不符。')
            assessment=validate_assessment(j.get('assessment'),item['criteria'])
            if not assessment['validation']['complete']:raise ValueError('设计标准未全部审查。')
            statuses.extend(c['status'] for c in assessment['criteria'])
        inspection=validate_evidence(current,judgments)
        technical=[c for row in current['review_evidence']['technical_checks'] for c in row.get('checks',[])]
        if any(c.get('status')=='not_satisfied' for c in technical):statuses.append('not_satisfied')
        outcome='not_satisfied' if 'not_satisfied' in statuses else 'uncertain' if 'uncertain' in statuses else 'satisfied'
        record=dict(fingerprint=fingerprint,outcome=outcome,inspection=inspection,reviewer=reviewer,judgments=copy.deepcopy(judgments),human_accepted=False,at=time.time())
        with app.connection() as db:db.execute('INSERT INTO plugin_design_review_receipts VALUES(?,?,NULL)',(request_id,signature))
        def save(project):
            if project['input_revision']!=current['input_revision']:raise ValueError('审查期间需求变化。')
            for item in current['items']:
                asset=bridge.store.asset(project,item['id'])
                if asset['current_version']!=item['version_id']:raise ValueError('审查期间候选变化。')
                if outcome=='satisfied':
                    if current['kind']=='models':
                        from model_workflow import signature as bound_signature
                        key='model_approval'
                    else:
                        from vfx_workflow import signature as bound_signature
                        key='animation_approval'
                    asset[key]=dict(version=item['version_id'],sha256=item['sha256'],signature=bound_signature(asset),input_revision=project['input_revision'],at=time.time(),reviewer=reviewer,evidence_digest=current['review_evidence_digest'],human_accepted=False)
            project.setdefault('agent_design_reviews',[]).append(record)
            project['pause_requested']=False
            bridge.store.event(project,'AI中间设计自审：'+outcome+'；最终人工验收尚未进行。')
        bridge.store.change(project_id,save)
        result=dict(status='reviewed',fingerprint=fingerprint,input_revision=current['input_revision'],outcome=outcome,repair_plan=inspection['repair_plan'],human_accepted=False,model_calls=0)
        if outcome=='satisfied':
            from api_plugin import continue_task
            try:result['continuation']=continue_task(bridge,project_id,'design-auto:'+hashlib.sha256(request_id.encode()).hexdigest())
            except Exception as exc:result['continuation']=dict(status='needs_attention',message=str(exc)[:800],automatic_replay=False)
        with app.connection() as db:db.execute('UPDATE plugin_design_review_receipts SET document=? WHERE id=?',(json.dumps(result,ensure_ascii=False),request_id))
        return result
