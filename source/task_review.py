"""One version-bound final decision for a task, after automatic processing."""
import copy,hashlib,json,time,zipfile,uuid
from pathlib import Path


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def _file_hash(app,path):
    path=Path(path);stat=path.stat();key=(str(path),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
    cache=getattr(app,'review_file_hashes',{})
    if key not in cache:
        with path.open('rb') as stream:value=hashlib.file_digest(stream,'sha256').hexdigest()
        if len(cache)>2048:cache.clear()
        cache[key]=value;app.review_file_hashes=cache
    return cache[key]


def _session(app,pid):
    try:views=json.loads((app.root/'project-views.json').read_text('utf-8'))
    except (OSError,ValueError):views={}
    sid=app.active.get('session_id') if app.active.get('project_id')==pid else views.get(pid,{}).get('session_id')
    return app.session(sid) if sid else None


def _item_path(app,pid,item):
    return Path(item['file']) if item['kind'] in ('slice','layout_composite','title_animation') else app.store.file(pid,item['file'])


def state(app,pid,*,review_request=None,review_workflow=None):
    if not pid:return None
    project=app.store.get(pid);items=[];blockers=[];differences=[]
    from workflow_engine import runs
    active=[r for r in runs(app) if pid in r['bindings'] and r['status'] in ('running','paused','needs_attention')]
    if review_workflow:
        own=next((r for r in active if r['id']==review_workflow),None)
        if (not own or not own.get('reviewing') or own['status']!='running' or own.get('control')!='resume'
                or own['bindings'].get(pid)!=project['input_revision']
                or any(n['status']!='completed' for n in own['nodes'].values())):
            raise ValueError('工作流尚未进入终审阶段，不能跳过执行检查。')
        active=[r for r in active if r['id']!=review_workflow]
    if active:blockers.append('制作流程尚未结束。')
    from creation_workflows import host_chat_review
    if host_chat_review(project):
        from configured_production import tracked_job
        job=tracked_job(app,pid)
        if job and job['status'] in ('queued','running','needs_reconciliation'):
            blockers.append('插件制作仍在排队、执行或需要核对原请求。')
    if app.store.execution_lease(pid):blockers.append('项目仍在执行。')
    with app.connection() as db:
        requests=[json.loads(raw) for raw, in db.execute("SELECT document FROM host_requests WHERE status IN ('preparing','pending','claimed','needs_attention') AND json_extract(document,'$.project_id')=?",(pid,))]
        from task_conversation import initialize
        initialize(db)
        busy=db.execute("SELECT 1 FROM task_messages WHERE (project_id=? OR json_extract(document,'$.linked_project_id')=?) AND json_extract(document,'$.role')='user' AND json_extract(document,'$.status') IN ('pending','running','uncertain') LIMIT 1",(pid,pid)).fetchone()
    if review_request:
        with app.connection() as db:
            busy=db.execute("SELECT 1 FROM task_messages WHERE project_id=? AND id<>? AND json_extract(document,'$.role')='user' AND json_extract(document,'$.status') IN ('pending','running','uncertain') LIMIT 1",(pid,review_request)).fetchone()
        requests=[r for r in requests if r['id']!=review_request and r.get('inputs',{}).get('message_id')!=review_request]
    if busy:blockers.append('任务对话仍在执行或结果待核对。')
    if requests:blockers.append('还有制作请求等待处理或核对。')
    if any(r.get('status') in ('running','uncertain') and not r.get('resolved') for r in project['runs']):blockers.append('原制作执行尚未结束或结果待核对。')
    from production_budget import ProjectBudget
    budget=ProjectBudget(app.store,pid).snapshot()
    if budget['reserved'] or budget['unknown_outcomes']:blockers.append('项目仍有在途预留或未知调用，须先核对原请求。')
    from pet_workflow import jobs
    if any(r.get('project_id')==pid and r['status'] in ('queued','running') for r in jobs(app.root)):
        blockers.append('本机处理尚未结束。')
    execution_blockers=list(blockers)
    for asset in project['assets']:
        version=next((v for v in asset['versions'] if v['id']==asset.get('current_version')),None)
        if not version or version.get('demo') or version.get('stale') or asset['state'] in ('draft','uncertain'):
            blockers.append('尚未完成：'+asset['name']);continue
        items.append(dict(kind='asset',id=asset['id'],name=asset['name'],version_id=version['id'],sha256=version.get('sha256'),file=version['file']))
    session=_session(app,pid)
    if session:
        doc=session.read()
        for region in doc['regions']:
            output=region.get('output')
            if not region.get('ui_metadata',{}).get('enabled',True):continue
            from slice_completion import blocker
            if issue:=blocker(region):blockers.append(issue)
            if not output or output.get('state') not in ('ready','needs_review'):blockers.append('切片尚需处理：'+region['name'])
            if output:items.append(dict(kind='slice',id=region['id'],name=region['name'],sha256=output['sha256'],file=str(session.folder/output['file'])))
        if doc['regions']:
            try:
                try:comparison=json.loads((session.folder/'reconstruction.json').read_text('utf-8'))
                except (OSError,ValueError):comparison={}
                if comparison.get('revision')!=doc['revision']:comparison=session.reconstruction()
                if comparison.get('different_pixels'):differences.append('回贴与原图的已覆盖范围有 '+str(comparison['different_pixels'])+' 个不同像素，请查看差分后决定返工或接受。')
                if not comparison.get('complete_coverage'):differences.append('当前切片未覆盖整张原图；请核对是否遗漏需要交付的控件，不能据此声称整页完全还原。')
            except (OSError,ValueError):blockers.append('回贴检查未完成，请先核对切片文件。')
    design=next((v for v in project['design_versions'] if v['id']==project.get('design_version')),None)
    from creation_workflows import resolve,count_from_request
    profile=resolve(project)['kind']
    title_animation=bool(project['settings'].get('title_animation'))
    if not items and design and not design.get('demo') and not design.get('stale') and (profile in ('image','posters','novel') or title_animation):
        items.append(dict(kind='design',id='design',name=project['title'],version_id=design['id'],sha256=design['sha256'],file=design['file']))
    if not items:blockers.append('尚未形成可审核的实际产出。')
    if project.get('review_policy','human')=='human' and profile in ('game_ui','models','vfx') and design and design.get('human_review',{}).get('status')!='accepted':
        blockers.append('设计图终稿尚未确认。')
    artifacts=[]
    if project['assets']:
        from delivery_validation import validate_delivery
        report=validate_delivery(app.store,project,require_approval=False)
        for inspected in report['assets']:
            for check in inspected['blocking']:
                (differences if check.get('overridable') else blockers).append(check.get('message') or '产物技术检查未通过。')
        from model_workflow import wants_model,current_model
        from vfx_workflow import wants_vfx,current_output
        for asset in project['assets']:
            if wants_model(project):artifacts.append(current_model(project,asset))
            if wants_vfx(project):artifacts.append(current_output(project,asset))
    if profile=='animation' and title_animation:
        from animation_surface import snapshot
        from title_animation import inspect
        motion=snapshot(app,pid,project)['current']
        if not motion:blockers.append('称号动画尚未完成或与当前底图/参数不一致。')
        else:
            try:
                folder=Path(motion['folder']);inspect(folder)
                manifest=json.loads((folder/'animation.json').read_text('utf-8'))
                items.append(dict(kind='title_animation',id='title_animation',name='称号真实动画 · '+str(len(manifest['frames']))+'帧',
                    file=str(folder/'preview.webp'),sha256=manifest['files']['preview.webp'],
                    animation_manifest=str(folder/'animation.json'),animation_key=motion['key']))
                artifacts.append(dict(key=motion['key'],manifest_sha256=_file_hash(app,folder/'animation.json'),
                                      source_sha256=manifest['source_sha256'],contract=manifest['contract']))
            except (OSError,ValueError,KeyError) as exc:blockers.append('称号动画文件未通过检查：'+str(exc))
    elif profile=='animation':
        from creative_delivery import _key,sources
        # Final review must include the real playable animation, not just its sheet.
        try:
            _,motion_rows=sources(app,pid)
            motion=next((m for m in project.get('motion_packages',[]) if m['key']==_key(project,motion_rows,'motion-v1')),None)
        except (OSError,ValueError):motion=None
        if not motion:blockers.append('动作动画尚未制作播放预览。')
        else:
            try:
                from creative_delivery import prepare_motion
                prepare_motion(app,pid)
            except (OSError,ValueError):blockers.append('动作动画文件已变化或无法读取。')
        artifacts.append(motion)
    from acceptance import build_criteria
    from api_plugin_review import protocol,prepare
    layout_binding=None
    if 'layout_design' in project:
        from layout_first import snapshot,export,STATES
        layout=snapshot(app.store,project)
        # Bind the full frozen geometry as well as the model-return images.
        layout_binding=project['layout_design']
        if not layout['geometry_complete']:blockers.append('布局素材未全部通过原生尺寸与透明边界检查。')
        else:
            try:
                delivery=export(app.store,pid)
                folder=Path(delivery['directory'])
                for variant in STATES:
                    name='composite.png' if variant=='normal' else 'composite-'+variant+'.png'
                    path=folder/name
                    items.append(dict(kind='layout_composite',id='layout_'+variant,name='布局终稿 · '+variant,
                        sha256=_file_hash(app,path),file=str(path),layout_digest=layout['digest'],state=variant))
                # A wholly local layout is still a real exported composition.
                blockers=[b for b in blockers if b!='尚未形成可审核的实际产出。']
            except (OSError,ValueError,KeyError,TypeError) as exc:blockers.append('布局交付包不可核对：'+str(exc))
    expected=count_from_request(project)
    if expected and len(items)<expected:blockers.append(f'需求要求 {expected} 件产出，当前只有 {len(items)} 件。')
    for item in items:
        asset=next((a for a in project['assets'] if a['id']==item['id']),None)
        if asset:
            from delivery_validation import review_inputs
            try:item['criteria']=review_inputs(app.store,project,asset)[1]
            except (OSError,ValueError) as exc:
                if protocol(project)!=2:raise
                item['criteria']=build_criteria(asset['prompt'],asset['requirements'])
                differences.append('审查输入不可核对：'+str(exc))
        else:item['criteria']=build_criteria(project['requirement'])
    review_evidence=prepare(app,project,items) if protocol(project)==2 else None
    binding=dict(input_revision=project['input_revision'],references=[a['sha256'] for a in project['attachments']],items=items,review_policy=project.get('review_policy','human'),
                 artifacts=artifacts,session_revision=session.read()['revision'] if session else None)
    if layout_binding is not None:binding['layout_design']=layout_binding
    if review_evidence is not None:
        # file_id is a display handle, not evidence identity.
        evidence_binding={k:v for k,v in review_evidence.items() if k!='sources'}
        evidence_binding['sources']=[{k:v for k,v in row.items() if k!='file_id'} for row in review_evidence['sources']]
        review_evidence_digest=_digest(evidence_binding)
        binding['review_evidence_digest']=review_evidence_digest
    fingerprint=_digest(binding)
    final=project.get('task_review',{})
    if final.get('status')=='rework':
        from task_conversation import find_message
        message=find_message(app,final.get('request_id',''))
        if not message or message.get('status')!='completed':blockers.append('返工任务尚未完成，请查看原对话进度。')
        elif final.get('fingerprint')==fingerprint:blockers.append('返工尚未产生新的产出版本。')
    agent_completed=final.get('status')=='agent_completed' and final.get('fingerprint')==fingerprint
    accepted=(final.get('status')=='accepted' or agent_completed) and final.get('fingerprint')==fingerprint
    unreadable=False
    outputs=[]
    for item in items:
        path=_item_path(app,pid,item)
        try:
            if _file_hash(app,path)!=item['sha256']:raise ValueError('产出已变化')
            outputs.append(dict(name=item['name'],file_id=app.register_file(path)))
        except (OSError,ValueError):unreadable=True;blockers.append('产出不可读取：'+item['name'])
    if accepted:
        try:
            if _file_hash(app,final['archive'])!=final.get('archive_sha256'):raise ValueError('交付包已变化')
            archive_id=app.register_file(final['archive'])
        except (OSError,ValueError):archive_id=None;accepted=False;blockers.append('最终交付包不可读取。')
    else:archive_id=None
    if (blockers and not agent_completed) or unreadable or execution_blockers:accepted=False;archive_id=None
    result=dict(project_id=pid,fingerprint=fingerprint,ready=bool(items) and not blockers,
                status='completed' if accepted else 'needs_attention' if blockers else 'awaiting_review',
                blockers=blockers,differences=differences,items=items,outputs=outputs,archive_id=archive_id,
                execution_blockers=execution_blockers,review_policy=project.get('review_policy','human'),
                outcome=final.get('outcome') if accepted else None,reviewer=final.get('reviewer') if accepted else None,
                label=('智能体审查已结束 · '+str(final.get('outcome'))) if accepted and agent_completed else '任务已完成' if accepted else '任务最终审核')
    if review_evidence is not None:result.update(review_protocol=2,review_evidence=review_evidence,review_evidence_digest=review_evidence_digest)
    return result


def complete_agent(app,args,ident,*,review_request=None,review_workflow=None):
    """Finish review with an explicit outcome; never fabricates human approval."""
    from acceptance import validate_assessment,image_fingerprint
    app.review_file_hashes={};pid=args['project_id'];project=app.store.get(pid)
    from creation_workflows import host_chat_review
    if project.get('review_policy','human')!='agent' and not (project.get('review_policy')=='host_chat' and host_chat_review(project)):
        raise ValueError('此历史任务仍采用人工终审；须明确修改任务策略后再使用智能体终审。')
    current=state(app,pid,review_request=review_request,review_workflow=review_workflow)
    if current['fingerprint']!=args.get('fingerprint'):raise ValueError('产出或需求已经变化，请重新审查。')
    if current['status']=='completed':
        result=dict(status='completed',outcome=current['outcome'],archive_id=current['archive_id'],reused=True)
        plan=project.get('task_review',{}).get('inspection',{}).get('repair_plan')
        if plan:result['repair_plan']=copy.deepcopy(plan)
        return result
    if current['execution_blockers'] or not current['items']:raise ValueError('执行或未知请求尚未结束，不能代替核对原请求。')
    reviewer=args.get('reviewer',{})
    if not isinstance(reviewer,dict) or reviewer.get('kind')!='agent' or not reviewer.get('name') or not reviewer.get('tool'):raise ValueError('须记录真实智能体名称与审查工具；未知型号可为null。')
    judgments=args.get('judgments')
    if not isinstance(judgments,list) or len(judgments)!=len(current['items']):raise ValueError('智能体必须逐件审查全部当前产物。')
    bound=[];statuses=[]
    for item in current['items']:
        matches=[j for j in judgments if j.get('id')==item['id'] and j.get('sha256')==item['sha256']]
        if len(matches)!=1:raise ValueError('逐件判断必须绑定当前产物指纹，不得重复或缺件。')
        assessment=validate_assessment(matches[0].get('assessment'),item['criteria'])
        if not assessment['validation']['complete']:raise ValueError('智能体审查清单不完整。')
        if any(not str(c.get('evidence','')).strip() for c in assessment['criteria']):raise ValueError('每条判断必须带可回查证据，无法确认也须说明原因。')
        path=_item_path(app,pid,item)
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('产出指纹已经变化。')
        statuses.extend(c['status'] for c in assessment['criteria'])
        bound.append(dict(id=item['id'],fingerprint=image_fingerprint(data),assessment=assessment))
    outcome=('not_satisfied' if current['blockers'] or current['differences'] or 'not_satisfied' in statuses else 'uncertain' if 'uncertain' in statuses else 'satisfied')
    record=dict(schema=1,kind='agent',input_revision=project['input_revision'],reviewer=reviewer,fingerprint=current['fingerprint'],judgments=bound,
                technical_blockers=current['blockers'],differences=current['differences'],outcome=outcome,human_accepted=False,at=time.time())
    if current.get('review_protocol')==2:
        from api_plugin_review import validate_evidence
        record.update(schema=2,inspection=validate_evidence(current,judgments))
        from design_self_review import aesthetic_usage
        record['aesthetic_usage']=aesthetic_usage(project,current,judgments)
    parent=app.root/'exports';parent.mkdir(exist_ok=True)
    folder=parent/('agent-task-'+hashlib.sha256(ident.encode()).hexdigest());folder.mkdir(exist_ok=True)
    archive_path=folder/'产出.zip'
    bundle=None;creative=None;layout_delivery=None
    if current['ready']:
        from creation_workflows import resolve
        if 'layout_design' in project:
            from layout_first import export
            layout_delivery=export(app.store,pid)
        elif resolve(project)['kind'] in ('image','posters','novel','animation'):
            from creative_delivery import export_creation
            creative=export_creation(app,pid)
        elif project['assets']:
            from production_engine import export_pack
            bundle=export_pack(app.store,pid,folder,require_approval=False)
    if project.get('api_plugin',{}).get('design_self_review'):
        from delivery_archive import write as write_delivery
        write_delivery(app,pid,archive_path,current,record,creative=creative,bundle=bundle,layout=layout_delivery)
    else:
        with zipfile.ZipFile(archive_path,'w',zipfile.ZIP_DEFLATED) as archive:
            for i,item in enumerate(current['items'],1):
                path=_item_path(app,pid,item)
                data=path.read_bytes()
                if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('归档期间产物变化。')
                archive.writestr(f'{i:03d}-{item["id"]}'+path.suffix,data)
            if creative:archive.write(creative['archive'],'作品.zip')
            for source in record.get('inspection',{}).get('sources',[]):
                if not source.get('file_id'):continue
                data=app.file(source['file_id']).read_bytes()
                if hashlib.sha256(data).hexdigest()!=source['sha256']:raise ValueError('归档期间审查证据已变化。')
                archive.writestr(source['archive_file'],data)
            if bundle:
                for path in Path(bundle).rglob('*'):
                    if path.is_file():archive.write(path,'素材包/'+path.relative_to(bundle).as_posix())
            if layout_delivery:
                folder_path=Path(layout_delivery['directory'])
                for path in folder_path.rglob('*'):
                    if path.is_file():archive.write(path,'布局交付/'+path.relative_to(folder_path).as_posix())
            session=_session(app,pid)
            if current['ready'] and session and session.read()['regions']:
                exported=session.export(folder)
                for path in exported.rglob('*'):
                    if path.is_file():archive.write(path,'切图/'+path.relative_to(exported).as_posix())
            archive.writestr('manifest.json',json.dumps(dict(project_id=pid,items=current['items'],review=record,human_accepted=False),ensure_ascii=False,indent=2))
    latest=state(app,pid,review_request=review_request,review_workflow=review_workflow)
    if latest['fingerprint']!=current['fingerprint'] or latest['execution_blockers']:raise ValueError('审查期间项目发生变化。')
    archive_sha=hashlib.sha256(archive_path.read_bytes()).hexdigest()
    def save(doc):
        if doc['input_revision']!=project['input_revision'] or any(a.get('current_version')!=next(b for b in project['assets'] if b['id']==a['id']).get('current_version') for a in doc['assets']):raise ValueError('提交审查期间产物变化。')
        doc.setdefault('task_review_history',[]).append(doc.get('task_review',{}))
        from delivery_validation import contract_digest
        for asset in doc['assets']:
            version=next((v for v in asset['versions'] if v['id']==asset.get('current_version')),None)
            if version:
                asset['agent_approval']=dict(version_id=version['id'],artifact_sha256=version['sha256'],
                    input_revision=doc['input_revision'],references=[a['sha256'] for a in doc['attachments']],
                    contract_digest=contract_digest(asset),outcome=outcome,reviewer=reviewer,at=record['at'])
        doc.update(phase='completed' if outcome=='satisfied' else 'review_failed' if outcome=='not_satisfied' else 'review_uncertain',task_review=dict(record,status='agent_completed',archive=str(archive_path),archive_sha256=archive_sha))
        if outcome=='satisfied':
            from task_contracts import digest,input_binding
            doc['selected_delivery']=dict(candidate_id=current['fingerprint'],file=str(archive_path),sha256=archive_sha,format='reviewed_source_archive',input_revision=doc['input_revision'],input_digest=digest(input_binding(doc)))
        from rework_state import review_result
        review_result(doc,outcome,reviewer,record['at'])
    app.store.change(pid,save)
    result=dict(status='completed',outcome=outcome,archive_id=app.register_file(archive_path),human_accepted=False)
    if record.get('inspection',{}).get('repair_plan'):result['repair_plan']=copy.deepcopy(record['inspection']['repair_plan'])
    return result


def run_agent_review(app,pid,*,review_request=None,review_workflow=None,runtime=None,expected_configuration=None):
    """One-use content-bound review calls; reuse production evidence first."""
    from configured_production import configuration
    from acceptance import review_applies,validate_assessment
    from production_budget import ProjectBudget
    from errors import provider_error
    from robot import Provider
    from provider_extras import review_image
    project=app.store.get(pid)
    from creation_workflows import host_chat_review
    if host_chat_review(project):raise ValueError('此插件任务由宿主聊天提交审查；不使用内部API终审或自动追加调用。')
    if project.get('production_backend')!='configured_api':raise ValueError('内部终审仅用于已明确选择内部服务的任务；宿主任务请由当前Agent提交agent_task_review，不切换服务。')
    current=state(app,pid,review_request=review_request,review_workflow=review_workflow)
    if current['status']=='completed':return dict(status='completed',outcome=current['outcome'],archive_id=current['archive_id'],reused=True)
    if current['execution_blockers'] or not current['items']:raise ValueError('执行或未知请求尚未结束。')
    if runtime:
        provider,config=runtime
    else:
        values,config=configuration(app)
        if expected_configuration is not None and hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()!=expected_configuration:
            raise ValueError('模型配置已变化，未切换服务进行终审。')
        provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
    if not config.get('review_available') or config.get('text_mode')!='responses':raise ValueError('当前配置没有可确认的看图能力；未伪造审查。')
    budget=ProjectBudget(app.store,pid);judgments=[];sources=[]
    for item in current['items']:
        path=_item_path(app,pid,item);data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('当前图片已变化。')
        asset=next((a for a in project['assets'] if a['id']==item['id']),None)
        references=[];context={};content=project['requirement'];record=None
        if asset:
            from delivery_validation import review_inputs,selected_version
            content,criteria,references,context=review_inputs(app.store,project,asset)
            from pixel_contract import review_crops
            crops=review_crops(data,asset,5-len(references))
            if crops:
                references=list(references)+[c['data'] for c in crops]
                content+='\n最后'+str(len(crops))+'张为当前候选的原尺寸局部检查视图，框坐标为'+str([c['box'] for c in crops])+'；不是新参考。全图和共同参考仍需一起核对，看不清须记uncertain。'
                context=dict(context,inspection_crops=[dict(box=c['box'],sha256=c['sha256'],scale=1) for c in crops])
            version=selected_version(asset)
            record=next((r for r in reversed(version.get('visual_reviews',[])) if review_applies(r,data,references,criteria=item['criteria'],context=context)),None)
        if record:
            assessment=validate_assessment(record['assessment'],item['criteria']);sources.append('production_visual_review')
        else:
            key='agent-final:'+current['fingerprint']+':'+item['id']
            attempt=next((a for a in project.get('agent_review_attempts',[]) if a['key']==key),None)
            if attempt:
                if attempt['status']!='returned':raise ValueError('本版本终审已有失败、在途或未知请求；须先核对原回执，不自动重发。')
                assessment=attempt['assessment']
            else:
                reservation=budget.reserve(key,'vision',config.get('text_reserve'))
                if not reservation['dispatch_allowed']:raise ValueError('终审请求已有额度记录，请核对，不重复派发。')
                attempt=dict(key=key,status='dispatched',model=config['models']['vision'],tool='Provider.responses',fingerprint=current['fingerprint'],sha256=item['sha256'],at=time.time())
                app.store.change(pid,lambda doc:doc.setdefault('agent_review_attempts',[]).append(attempt))
                try:
                    raw,usage=review_image(provider,content,data,reference_images=references,criteria=item['criteria'])
                    assessment=validate_assessment(raw,item['criteria'])
                    budget.finish(key,usage)
                    app.store.change(pid,lambda doc:next(a for a in doc['agent_review_attempts'] if a['key']==key).update(status='returned',assessment=assessment,usage=usage))
                except Exception as exc:
                    error=provider_error(exc,stage='vision');budget.fail(key,error.outcome)
                    app.store.change(pid,lambda doc:next(a for a in doc['agent_review_attempts'] if a['key']==key).update(status=error.outcome,failure=error.as_dict()))
                    raise
            sources.append('configured_vision')
        if not assessment['validation']['complete']:raise ValueError('终审清单不完整，已保存实际返回；不自动重试。')
        judgments.append(dict(id=item['id'],sha256=item['sha256'],assessment=assessment))
    return complete_agent(app,dict(project_id=pid,fingerprint=current['fingerprint'],judgments=judgments,
        reviewer=dict(kind='agent',name='映造智能体终审',tool='production evidence / Provider.responses',model=config['models']['vision'],sources=sources)),
        'auto-'+current['fingerprint'],review_request=review_request,review_workflow=review_workflow)


def decide(app,args,ident):
    app.review_file_hashes={}
    pid=args['project_id'];decision=args['decision']
    if decision not in ('accept','rework'):raise ValueError('请选择确定或返工。')
    current=state(app,pid)
    if current['fingerprint']!=args.get('fingerprint'):raise ValueError('任务产出已经变化，请重新查看后审核。')
    if current['status']=='completed' and decision=='accept':
        return dict(status='completed',archive_id=current['archive_id'],message='此版本已经完成。')
    if not current['ready']:raise ValueError('；'.join(current['blockers']))
    if decision=='rework':
        reason=str(args.get('reason','')).strip()
        if not reason or len(reason)>1600:raise ValueError('请填写1600字以内的返工意见。')
        from task_conversation import send
        request_id=uuid.uuid5(uuid.NAMESPACE_URL,'yingzao:rework:'+ident).hex
        def reopen(doc):
            doc.update(task_review=dict(status='rework',fingerprint=current['fingerprint'],reason=reason,request_id=request_id),phase='rework')
            for asset in doc['assets']:
                asset.update(locked=False,state='review',revision=asset['revision']+1)
        backend=app.store.get(pid).get('production_backend','auto')
        result=send(app,dict(project_id=pid,backend=backend,message='任务最终审核：返工。保留本项目、原需求和已有产物，按以下意见继续制作，完成全部处理后再提交最终审核：'+reason),request_id)
        app.store.change(pid,reopen)
        return dict(result,message='返工意见已交给丫丫，继续原任务；完成后重新提交最终审核。')
    project=app.store.get(pid)
    if current['differences']:
        if args.get('accept_visible_differences') is not True:raise ValueError('请明确接受显示的规格差异，或选择返工。')
        app.store.accept_delivery_deviations(pid,[a['id'] for a in project['assets']],'任务最终审核明确接受显示的规格差异。')
        project=app.store.get(pid)
    # Validate every asset before recording any human approval.
    if project['assets']:
        from delivery_validation import validate_delivery,require_delivery
        report=require_delivery(validate_delivery(app.store,project,require_approval=False))
    session=_session(app,pid)
    if session and session.read()['regions']:
        comparison=session.reconstruction()
    parent=app.root/'exports';parent.mkdir(exist_ok=True)
    folder=parent/('task-'+ident);folder.mkdir(exist_ok=False)
    for item in current['items']:
        path=_item_path(app,pid,item)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:raise ValueError('审核期间产出指纹变化。')
    bundle=None
    from creation_workflows import resolve
    if resolve(project)['kind'] in ('image','posters','novel','animation'):
        from creative_delivery import export_creation
        creative=export_creation(app,pid)
    else:creative=None
    if project['assets'] and not creative:
        from production_engine import export_pack
        bundle=export_pack(app.store,pid,folder,require_approval=False)
    with zipfile.ZipFile(folder/'产出.zip','w',zipfile.ZIP_DEFLATED) as archive:
        for i,item in enumerate(current['items'],1):
            path=_item_path(app,pid,item)
            archive.write(path,f'{i:03d}-{item["id"]}.png')
        if bundle:
            for path in Path(bundle).rglob('*'):
                if path.is_file():archive.write(path,'素材包/'+path.relative_to(bundle).as_posix())
        if creative:archive.write(creative['archive'],'作品.zip')
        if session and session.read()['regions']:
            exported=session.export(folder)
            for path in exported.rglob('*'):
                if path.is_file():archive.write(path,'切图/'+path.relative_to(exported).as_posix())
        archive.writestr('manifest.json',json.dumps(dict(project_id=pid,fingerprint=current['fingerprint'],items=current['items'],human_accepted=True),ensure_ascii=False,indent=2))
    latest_review=state(app,pid)
    if latest_review['fingerprint']!=current['fingerprint'] or not latest_review['ready']:raise ValueError('导出期间产出或执行状态变化，请重新审核。')
    def approve(doc):
        if doc['input_revision']!=project['input_revision']:raise ValueError('任务需求已经变化。')
        for asset in doc['assets']:
            prior=app.store.asset(project,asset['id'])
            if asset['current_version']!=prior['current_version'] or asset['revision']!=prior['revision']:raise ValueError('素材已经变化。')
            inspected=next(r for r in report['assets'] if r['asset_id']==asset['id'])
            asset.update(locked=True,state='approved',revision=asset['revision']+1,
                         human_approval=dict(version_id=asset['current_version'],artifact_sha256=inspected['artifact_sha256'],at=time.time(),technical_status=inspected['technical_status'],review_status=inspected['visual']['status']))
            if 'animation' in inspected:asset['human_animation_approval']=dict(manifest_sha256=inspected['animation']['manifest_sha256'],at=time.time())
        doc.update(phase='completed' if outcome=='satisfied' else 'review_failed' if outcome=='not_satisfied' else 'review_uncertain',task_review=dict(status='accepted',fingerprint=current['fingerprint'],archive=str(folder/'产出.zip'),archive_sha256=hashlib.sha256((folder/'产出.zip').read_bytes()).hexdigest(),at=time.time()))
    app.store.change(pid,approve)
    return dict(status='completed',archive_id=app.register_file(folder/'产出.zip'),message='已确定，任务完成，产出包已保存。')
