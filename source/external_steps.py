"""Transactional handoffs to the host Agent. No external application is launched."""
import copy,hashlib,json,secrets,time,uuid,os
import re
from pathlib import Path
from task_contracts import digest,input_binding
from production_store import identifier

PHASES={'waiting','executing','internal_review','saving','preview_saved','paused','failed'}
LEASE_SECONDS=1800
EXTENSIONS={'.png','.jpg','.jpeg','.webp','.gif','.glb','.blend','.bmd','.json','.zip','.txt','.shader','.mat','.meta','.anim','.asset','.bytes'}

def _text(value,label):
    if not isinstance(value,str) or not value.strip() or len(value)>160:raise ValueError(label+'无效。')
    return value

def _receipt(row):
    result=copy.deepcopy(row);result.pop('claim_token',None)
    if row.get('status') in ('claimed','running','needs_reconciliation'):
        result.update(lease_state='expired' if row.get('lease_until',0)<=time.time() else 'active',
            heartbeat_interval_seconds=60,recovery_contract=dict(
                instruction='先核实原工具，不能伪造检查点。get只读；heartbeat续租不代表新的制作进度；同一令牌的真实晚到产物可直接submit。',
                required=['execution_state','operation_id','observation'],
                modes={'not_started':['outcome=not_sent（须真实确认从未调用，无在途结果）'],
                       'checkpoint':['checkpoint_path（实际文件绝对路径）','checkpoint_sha256（实际文件SHA256）'],
                       'running':['tool_receipt（原工具operation_id和request_id）']},
                same_claim_token_required=True,no_automatic_redispatch=True))
    return result

def _duration(value):
    if value is None:return LEASE_SECONDS
    if type(value) is not int or not 120<=value<=7200:raise ValueError('lease_seconds须为120～7200秒；长工具按真实预计耗时预先延长。')
    return value

def _reconciliation(row,evidence):
    if not isinstance(evidence,dict) or evidence.get('operation_id')!=row['id'] or not isinstance(evidence.get('observation'),str) or not evidence['observation'].strip():
        raise ValueError('核对证据需要execution_state、原operation_id和实际observation；先get读取recovery_contract。')
    state=evidence.get('execution_state')
    if state=='not_started':
        if evidence.get('outcome')!='not_sent' or any(e['event']['phase'] in ('executing','saving','internal_review','preview_saved') for e in row['events']):
            raise ValueError('不能把已登记执行或未知请求改成未派发；请提供原工具回执或实际检查点。')
    elif state=='checkpoint':
        path=Path(evidence.get('checkpoint_path',''));sha=evidence.get('checkpoint_sha256','')
        if not path.is_absolute() or path.is_symlink() or not path.is_file() or not re.fullmatch('[a-f0-9]{64}',sha):raise ValueError('检查点须为实际绝对文件路径及64位SHA256，不能编造占位值。')
        with path.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=sha:raise ValueError('检查点SHA256不符。')
    elif state=='running':
        receipt=evidence.get('tool_receipt')
        if not isinstance(receipt,dict) or receipt.get('operation_id')!=row['id'] or not receipt.get('application') or not receipt.get('request_id'):
            raise ValueError('仍在执行的工具须提供原application、operation_id与request_id；不创建另一次调用。')
    else:raise ValueError('execution_state须为not_started、checkpoint或running；结果未知时不得伪装为未调用。')
    abandoned=evidence.get('abandoned_assets',[])
    if not isinstance(abandoned,list):raise ValueError('未派发素材核对须为明确列表。')
    for entry in abandoned:
        if not isinstance(entry,dict) or set(entry)!={'asset_id','prompt_sha256','outcome','reason'} or entry['outcome']!='not_sent' or not isinstance(entry['reason'],str) or not entry['reason'].strip():raise ValueError('仅可核对明确未派发的素材，不得把未知请求改为未调用。')
        prepared=row.get('asset_prompt_executions',{}).get(entry['asset_id'])
        if not prepared or prepared.get('prompt_sha256')!=entry['prompt_sha256'] or prepared.get('status') not in ('prepared_not_dispatched','cancelled_not_dispatched'):raise ValueError('已执行或不匹配的素材提示词不能取消。')
        prepared.update(status='cancelled_not_dispatched',cancellation=copy.deepcopy(entry),verification='agent_reported_not_sent_not_independent_dispatch_observation')

def operate(store,project_id,action,step_id,*,validate_configured_prompt=None,**args):
    identifier(project_id);_text(step_id,'step_id')
    if action not in {'create','claim','prompt','heartbeat','progress','submit','reconcile','review','reassess','get'}:raise ValueError('外部步骤操作无效。')
    now=time.time();staged=None
    if action=='submit':
        staged=_stage(store,project_id,args.get('files'))
        receipt = args.get('tool_receipt') or {}
        if isinstance(receipt, dict) and receipt.get('prompt_sha256') and len(staged) == 1:
            item = staged[0]
            path = Path(item['file'])
            if path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                from workbench_media import image_preview
                try:
                    image_preview(store, project_id, path, item['sha256'])
                except (OSError, ValueError):
                    pass
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS external_scene_leases(scene TEXT PRIMARY KEY,project_id TEXT,step_id TEXT,token TEXT)')
        raw=db.execute('SELECT document FROM projects WHERE id=?',(project_id,)).fetchone()
        if not raw:raise ValueError('项目不存在。')
        doc=store.upgrade_document(json.loads(raw[0]));steps=doc.setdefault('external_steps',{});row=steps.get(step_id)
        if action=='get':
            if not row:return None
            result=_receipt(row)
            if row.get('quality_contract'):
                from creative_quality import guidance,baselines
                result['visual_review_contract']=guidance()
                result['baseline_sources']=list(baselines(doc,store.directory(project_id),row).values())
            if row.get('surface_contract') or row.get('target_profile',{}).get('surface_contract'):
                from surface_refinement import evidence
                result['region_evidence']=evidence(store.directory(project_id),row)
            result['presentation']=doc.get('workbench_presentation',dict(status='not_requested',next_action='plugin_workbench',internal_api_required=False))
            return result
        if action=='create':
            asset_id=args.get('asset_id');binding=input_binding(doc,asset_id);fingerprint=digest(binding)
            target=args.get('target_profile') or {}
            if not isinstance(target,dict):raise ValueError('target_profile须为对象。')
            spec=dict(input_digest=fingerprint,asset_id=asset_id,target_profile=target,capabilities=args.get('capabilities',[]))
            if row:
                if row['spec_digest']!=digest(spec):raise ValueError('同一步骤编号不能绑定不同输入。')
                return _receipt(row)
            row=dict(id=step_id,project_id=project_id,operation_id=step_id,attempt_id=uuid.uuid4().hex,
                input_revision=doc['input_revision'],input_digest=fingerprint,asset_id=asset_id,
                spec_digest=digest(spec),target_profile=target,capabilities=spec['capabilities'],input=binding,
                status='queued',events=[],sequence=0,created_at=now,execution_backend='codex_external_v1',review={'status':'pending'})
            from creative_quality import step_contract
            quality=step_contract(doc,target,spec['capabilities'])
            if quality:row['quality_contract']=quality
            steps[step_id]=row
        else:
            if not row:raise ValueError('步骤未登记。')
            current=digest(input_binding(doc,row.get('asset_id')))==row['input_digest']
            if action=='claim':
                if not current:raise ValueError('输入版本已变化。')
                if row.get('target_profile',{}).get('workflow_binding') and row['status']=='queued':
                    from creative_quality import step_contract
                    row['quality_contract']=step_contract(doc,row['target_profile'],row['capabilities'])
                from workflow_composition import check_binding
                check_binding(store,db,doc,row)
                from reference_grounding import scope, validate_ready
                from task_contracts import staged_references
                if staged_references(doc) and 'reference_sha256' in row['target_profile']:
                    validate_ready(scope(doc,row['target_profile']['reference_sha256']), require_grounding=True)
                else:
                    validate_ready(doc)
                from creative_quality import before_claim
                before_claim(doc,row)
                owner = _text(args.get('owner'), 'owner')
                scene = args.get('scene_id')
                session = args.get('session_id')
                from workflow_composition import configured_image_scene, configured_image_step
                if configured_image_step(doc, row):
                    if scene is None:
                        scene = row.get('scene_id') or configured_image_scene(doc, row)
                    if session is None:
                        session = row.get('session_id') or project_id
                scene = _text(scene, 'scene_id')
                session = _text(session, 'session_id')
                if row['status'] in ('claimed','running'):
                    if (row.get('owner'),row.get('scene_id'),row.get('session_id'))!=(owner,scene,session):raise ValueError('步骤已被其他执行者领取。')
                    if row.get('lease_until',0)<=now:
                        return dict(_receipt(row),status='needs_reconciliation',claim_token=row['claim_token'],automatic_dispatch=False,
                                    message='仅返回原领取回执与令牌，未延长租约、未再次派发；按recovery_contract核对后reconcile。')
                    return dict(_receipt(row),claim_token=row['claim_token'])
                if row['status']!='queued':raise ValueError('该步骤不能重新领取；请核对原回执。')
                token=secrets.token_hex(32)
                if db.execute('SELECT 1 FROM external_scene_leases WHERE scene=?',(scene,)).fetchone():raise ValueError('场景已有写入者。')
                db.execute('INSERT INTO external_scene_leases VALUES(?,?,?,?)',(scene,project_id,step_id,token))
                seconds=_duration(args.get('lease_seconds'))
                row.update(status='claimed',owner=owner,scene_id=scene,session_id=session,claim_token=token,lease_until=now+seconds,lease_seconds=seconds)
                parent_id=row.get('target_profile',{}).get('parent_candidate_id')
                if parent_id and row.get('target_profile',{}).get('workflow_binding') and 'image_generation' in row['capabilities']:
                    from artifact_refinement import prepare_edit_input
                    parent=next(s for s in doc['external_steps'].values() if s.get('candidate_id')==parent_id)
                    edit_row = row
                    kind = doc.get('api_plugin', {}).get('kind') or doc.get('workflow_context', {}).get('kind')
                    if kind == 'posters':
                        edit_row = dict(row, target_profile=dict(row['target_profile'], full_bleed=True))
                    row['edit_input']=prepare_edit_input(store,project_id,edit_row,parent)
            elif action=='prompt':
                if not current or args.get('claim_token')!=row.get('claim_token') or row['status']!='claimed' or row.get('lease_until',0)<=now:
                    raise ValueError('提示词须绑定当前输入及有效领取令牌；已执行工序不能改写提示词。')
                from workflow_composition import check_binding
                check_binding(store,db,doc,row)
                from prompt_engine import host_prompt
                source=copy.deepcopy(doc);source['_directory']=str(store.directory(project_id))
                target=row.get('target_profile',{})
                edit_inputs=[]
                source['_workflow_methods']=target.get('workflow_methods',[])
                source['_workflow_feedback']=target.get('workflow_feedback','')
                source['_artifact_preflight']=target.get('artifact_preflight')
                source['_visual_brief']=target.get('visual_brief')
                source['_feature_poster']=target.get('feature_poster')
                from artifact_refinement import bound_diagnosis
                source['_artifact_diagnosis']=bound_diagnosis(store,row)
                if 'reference_sha256' in target:
                    source['attachments']=[r for r in source.get('attachments',[]) if r['sha256'] in target['reference_sha256']]
                if target.get('style_review_only'):
                    unexpected = set(args.get('tool_arguments', {})) - {'size','background','quality','transparent_background','referenced_image_paths'}
                    if unexpected:
                        raise ValueError('独立设计的工具参数不能隐式传入参考图。')
                    style_hashes = {r['sha256'] for r in source['attachments'] if r.get('role') == 'style'}
                    for path in args.get('tool_arguments', {}).get('referenced_image_paths') or []:
                        with Path(path).open('rb') as image:
                            if hashlib.file_digest(image,'sha256').hexdigest() in style_hashes:
                                raise ValueError('风格参考图仅用于预检与复审，不派发其像素。')
                    source['attachments']=[r for r in source['attachments'] if r.get('role') != 'style']
                    source['_style_review_only']=True
                if target.get('parent_candidate_id'):
                    parent=next((s for s in doc.get('external_steps',{}).values() if s.get('candidate_id')==target['parent_candidate_id']),None)
                    if not parent or parent.get('target_profile',{}).get('deliverable_id')!=target.get('deliverable_id'):
                        raise ValueError('编辑父候选不属于本款作品。')
                    from creative_quality import verify_files
                    verify_files(parent['files'])
                    f=next(f for f in parent['files'] if Path(f['file']).suffix.lower() in ('.png','.jpg','.webp','.jpeg'))
                    edit_inputs.append(copy.deepcopy(row.get('edit_input')) or dict(id=parent['candidate_id'],file=f['file'],sha256=f['sha256'],role='edit_target'))
                    # Reference originals remain review baselines. A repair edits its
                    # actual parent alone, avoiding two competing image identities.
                    source['attachments']=[]
                from model_texture import prompt_inputs
                frozen_inputs=prompt_inputs(store,project_id,row.get('target_profile',{}))
                binding=row.get('target_profile',{}).get('workflow_binding')
                target_tool = args.get('target_tool')
                if binding:
                    import sqlite3
                    from contextlib import closing
                    with closing(sqlite3.connect(store.root.parent/'workbench.sqlite3')) as engine_db:
                        run=json.loads(engine_db.execute('SELECT document FROM workflow_runs WHERE id=?',(binding['run_id'],)).fetchone()[0])
                    item=next(i for i in run['plan']['deliverables'] if i['id']==binding['deliverable_id'])
                    source['_workflow_name']=item['name']
                    allowed_tools = item['host_tools']
                    if target_tool is None and len(allowed_tools) == 1:
                        target_tool = allowed_tools[0]
                    if target_tool not in allowed_tools:
                        raise ValueError('目标工具未在当前组合计划声明。使用：' + '、'.join(allowed_tools))
                    covered={a['id'] for a in source.get('attachments',[])}
                    if item.get('staged_references'):
                        # A repair can replace the generation input with its parent
                        # while retaining the original references as review evidence.
                        from reference_grounding import scope
                        scoped = scope(doc, item['reference_sha256'])
                        covered.update(a['id'] for a in scoped['attachments'])
                    refs=source.get('workflow_context',{}).get('reference_sources',[])
                    source['workflow_context']['reference_sources']=[s for s in refs if source.get('grounded_reference_bindings',{}).get(s['id']) in covered]
                asset=args.get('asset_id')
                if asset is not None and ('code_implementation' not in row['capabilities'] or not re.fullmatch('[a-z][a-z0-9_-]{0,63}',str(asset)) or asset=='default'):
                    raise ValueError('素材提示词需要代码制作工序及独立asset_id，不能覆盖默认请求。')
                prepared=host_prompt(source,args.get('optimized_prompt'),target_tool,args.get('tool_arguments'),frozen_inputs=frozen_inputs,edit_inputs=edit_inputs,component_asset=asset is not None)
                destination=row.setdefault('asset_prompt_executions',{}) if asset is not None else row
                field=asset if asset is not None else 'prompt_execution'
                if source.get('_style_review_only') and prepared.get('supporting_inputs'):
                    raise ValueError('独立设计只接受已登记的非风格图片或原候选，不接受额外图片。')
                from composed_image_route import TOOL, can_correct_prompt, validate_prompt
                if target_tool == TOOL:
                    validate_prompt(prepared)
                    if validate_configured_prompt:
                        validate_configured_prompt(prepared)
                previous = destination.get(field)
                if previous and digest(previous['tool_arguments']) != digest(prepared['tool_arguments']):
                    if asset is not None or target_tool != TOOL or not can_correct_prompt(row):
                        raise ValueError('原工序已绑定其他提示词；不能覆盖或自动重发。')
                    row.setdefault('prompt_corrections', []).append(dict(
                        prompt_execution=previous, dispatch=row['configured_dispatch'], corrected_at=now))
                    destination[field] = prepared
                destination.setdefault(field,prepared)
            elif action=='reconcile':
                if args.get('claim_token')!=row.get('claim_token') or not row.get('claim_token'):raise ValueError('领取令牌无效。')
                if not current:raise ValueError('输入已修订，不能恢复旧输入的写入权。')
                lease=db.execute('SELECT token FROM external_scene_leases WHERE scene=?',(row['scene_id'],)).fetchone()
                if not lease or lease[0]!=row['claim_token']:raise ValueError('原场景写入权已变化，不能覆盖其他执行者。')
                evidence=args.get('evidence')
                _reconciliation(row,evidence)
                if row['status'] not in ('claimed','running','needs_reconciliation'):raise ValueError('当前步骤无需核对。')
                seconds=_duration(args.get('lease_seconds'));row.update(status='running' if evidence['execution_state']=='running' else 'claimed',lease_until=now+seconds,lease_seconds=seconds,reconciliation=copy.deepcopy(evidence))
            elif action in ('heartbeat','progress','submit'):
                if args.get('claim_token')!=row.get('claim_token') or not row.get('claim_token'):raise ValueError('领取令牌无效。')
                if not current:raise ValueError('迟到结果属于旧修订；文件已保全，但不能覆盖当前候选。')
                if action=='submit' and row['status']=='returned':
                    if digest(staged)!=digest(row['files']):raise ValueError('同一步骤回写不能更换产物。')
                    return _receipt(row)
                lease=db.execute('SELECT token FROM external_scene_leases WHERE scene=?',(row.get('scene_id'),)).fetchone()
                if not lease or lease[0]!=row['claim_token']:raise ValueError('场景写入权已变化；不能覆盖其他执行。')
                expired=row.get('lease_until',0)<=now
                if row['status'] not in ('claimed','running') or expired and action!='submit':raise ValueError('租约已过期；先get读取recovery_contract核对原执行，不能重新派发。')
                if action=='heartbeat':
                    seconds=_duration(args.get('lease_seconds'));row.update(lease_until=now+seconds,lease_seconds=seconds,last_heartbeat=now)
                if action=='progress':
                    sequence=args.get('sequence');event=copy.deepcopy(args.get('event'))
                    if type(sequence)!=int or not isinstance(event,dict) or event.get('phase') not in PHASES:raise ValueError('进度需要整数sequence和真实阶段。')
                    if event.get('phase')=='executing' and _image_prompt_required(doc,row) and not row.get('prompt_execution'):
                        raise ValueError('生图前先prompt登记当前Agent整理的绘图说明和真实工具参数，再执行返回的tool_arguments。')
                    if event.get('phase')=='executing' and row.get('prompt_execution'):
                        from workflow_composition import check_binding
                        check_binding(store,db,doc,row)
                        _verify_prompt_images(row['prompt_execution'])
                    if event.get('session_id')!=row['session_id'] or event.get('scene_id')!=row['scene_id']:raise ValueError('进度场景归属不匹配。')
                    if sequence<=row['sequence']:
                        old=next((e for e in row['events'] if e['sequence']==sequence),None)
                        if not old or old['digest']!=digest(event):raise ValueError('重复sequence不能更换内容。')
                        return _receipt(row)
                    if sequence!=row['sequence']+1:raise ValueError('进度存在缺口；请按原sequence补齐。')
                    observed=event.get('observed_at')
                    if not isinstance(observed,(int,float)) or not 0<observed<=now+5:raise ValueError('观察时间无效。')
                    is_image = row.get('prompt_execution') and (row['prompt_execution'].get('target_tool') == 'image_gen.imagegen'
                        or set(row.get('capabilities', ())).intersection(('image_generation','image_edit','image_editing','texture_view_edit')))
                    if is_image and (event['phase']=='executing' or event.get('reservation_id') and event['phase']=='waiting' and sequence==1):
                        from image_concurrency import reserve
                        if not reserve(db,project_id,step_id,now+row.get('lease_seconds',LEASE_SECONDS),now):
                            if event.get('wait_for_capacity'):
                                return dict(_receipt(row),image_admission='waiting')
                            raise ValueError('宿主生图并发已满，请稍后重新申请派发名额。')
                    row['events'].append(dict(sequence=sequence,digest=digest(event),event=event,received_at=now))
                    row.update(status='running',sequence=sequence,lease_until=now+row.get('lease_seconds',LEASE_SECONDS))
                elif action=='submit':
                    receipt=args.get('tool_receipt')
                    if not isinstance(receipt,dict) or not all(receipt.get(k) for k in ('application','version','implementation_sha256','operation_id')):raise ValueError('缺少真实工具版本与命令回执。')
                    if receipt['operation_id']!=step_id:raise ValueError('命令回执不属于此步骤。')
                    from creative_quality import validate_execution
                    validate_execution(doc,row,receipt,staged)
                    if _image_prompt_required(doc,row):
                        prepared=row.get('prompt_execution')
                        if not prepared or receipt.get('prompt_sha256')!=prepared['prompt_sha256'] or receipt.get('application')!=prepared['target_tool']:
                            raise ValueError('生图回执须绑定已准备的实际工具及prompt_sha256；不能以展示提示词代替传入工具。')
                        if receipt.get('tool_arguments')!=prepared['tool_arguments'] or not receipt.get('request_id'):
                            raise ValueError('需要原生图请求ID与实际tool_arguments，逐项核对prompt及真实参数。未知请求不得重发。')
                        prepared.update(status='tool_input_reported',verification='agent_reported_tool_input_not_independent_dispatch_observation',request_id=receipt['request_id'])
                    assets=row.get('asset_prompt_executions',{})
                    if assets:
                        expected={k:v for k,v in assets.items() if v.get('status')!='cancelled_not_dispatched'}
                        if row.get('prompt_execution'):expected['default']=row['prompt_execution']
                        observed=receipt.get('asset_generations')
                        if not isinstance(observed,list) or len(observed)!=len(expected) or {r.get('asset_id') for r in observed}!=set(expected):raise ValueError('须逐个回写已登记素材的真实工具输入与产物，未知请求不自动重发。')
                        requests=set();outputs={f['sha256'] for f in staged}
                        for result in observed:
                            prepared=expected[result['asset_id']];request=result.get('request_id')
                            if not request or request in requests or result.get('application')!=prepared['target_tool'] or result.get('prompt_sha256')!=prepared['prompt_sha256'] or result.get('tool_arguments')!=prepared['tool_arguments'] or result.get('output_sha256') not in outputs:raise ValueError('素材工具回执、提示词或真实回写产物不匹配。')
                            _verify_prompt_images(prepared);requests.add(request)
                        for prepared in expected.values():prepared.update(status='tool_input_reported',verification='agent_reported_tool_input_not_independent_dispatch_observation')
                    row.update(status='returned',files=staged,tool_receipt=copy.deepcopy(receipt),candidate_id=digest(dict(step=step_id,files=staged,input=row['input_digest'])),returned_at=now)
                    sequence=receipt.get('sequence',{});frame_hashes=sequence.get('native_frame_sha256') or sequence.get('frame_sha256')
                    deliverable=row.get('target_profile',{}).get('deliverable_id')
                    if deliverable and isinstance(frame_hashes,list) and len(frame_hashes)==sequence.get('frames') and all(h in {f['sha256'] for f in staged} for h in frame_hashes):
                        doc.setdefault('sequence_progress',{})[deliverable]=dict(stage='awaiting_visual_review' if sequence.get('native_frame_sha256') else 'animation_frames_returned',completed=len(frame_hashes),total=sequence['frames'],source_sha256=sequence.get('base_sha256'),verification='actual returned file hashes, not prompt preparation')
                    if expired:row['late_return_reconciled']=True
                    db.execute('DELETE FROM external_scene_leases WHERE token=?',(row['claim_token'],))
            elif action in ('review','reassess'):
                if not current or row['status']!='returned':raise ValueError('仅审查当前输入的已返回候选。')
                if args.get('candidate_id')!=row.get('candidate_id'):raise ValueError('候选版本不匹配。')
                review=args.get('review');request_id=_text(args.get('request_id'),'request_id')
                if not isinstance(review,dict) or review.get('reviewer',{}).get('kind')!='agent':raise ValueError('须记录真实智能体审查。')
                criteria=review.get('criteria',[])
                if not criteria or any(c.get('status') not in ('satisfied','not_satisfied','uncertain') or not c.get('evidence') for c in criteria):raise ValueError('审查须逐项结论与证据。')
                old=row['review']
                if action=='reassess':
                    reason=_text(args.get('reason'),'复审原因')
                    if not old.get('request_id'):raise ValueError('尚无原审查，使用review。')
                    prior=next((r for r in row.get('review_history',[])+[old] if r.get('request_id')==request_id),None)
                    if prior:
                        if prior['digest']!=digest(review):raise ValueError('复审编号不能绑定不同判断。')
                        return _receipt(row)
                elif old.get('request_id'):
                    if row['review']['request_id']!=request_id or row['review']['digest']!=digest(review):raise ValueError('原审查已经绑定，不覆盖。')
                    return _receipt(row)
                from creative_quality import validate_review
                quality=validate_review(doc,store.directory(project_id),row,review)
                outcome='not_satisfied' if any(c['status']=='not_satisfied' for c in criteria) else 'uncertain' if any(c['status']=='uncertain' for c in criteria) else 'satisfied'
                technical_checks=[c['status'] for c in criteria if c.get('domain','technical')=='technical']
                technical='not_satisfied' if 'not_satisfied' in technical_checks else 'uncertain' if 'uncertain' in technical_checks or not technical_checks else 'satisfied'
                if not quality:
                    visual_checks=[c['status'] for c in criteria if c.get('domain')=='visual']
                    if visual_checks:quality=dict(visual_outcome='not_satisfied' if 'not_satisfied' in visual_checks else 'uncertain' if 'uncertain' in visual_checks else 'satisfied',quality_verification='agent_reported_legacy_review')
                if quality and quality['visual_outcome']!='satisfied':
                    outcome='not_satisfied' if outcome=='not_satisfied' or quality['visual_outcome']=='not_satisfied' else 'uncertain'
                if action=='reassess':row.setdefault('review_history',[]).append(copy.deepcopy(old))
                row['review']=dict(status='completed',outcome=outcome,technical_outcome=technical,request_id=request_id,digest=digest(review),evidence=copy.deepcopy(review),at=now,**(quality or {}))
                if action=='reassess':row['review']['reassessment_reason']=reason
        if action in ('submit','heartbeat','reconcile','progress'):
            from image_concurrency import update_slot
            update_slot(db,project_id,step_id,None if action=='submit' else row.get('lease_until'))
        row['updated_at']=now;doc['updated_at']=now
        db.execute('UPDATE projects SET document=?,updated=? WHERE id=?',(json.dumps(doc,ensure_ascii=False),now,project_id))
        return dict(_receipt(row),**({'claim_token':row['claim_token']} if action=='claim' else {}))


def _image_prompt_required(project,step=None):
    capabilities=set((step or {}).get('capabilities',[]))
    target=(step or {}).get('target_profile',{})
    if 'texture_view_edit' in capabilities or target.get('texture_view'):return True
    if target.get('workflow_binding') and 'image_generation' in capabilities:return True
    if project.get('api_plugin',{}).get('route')=='host_session' and project.get('workflow_context',{}).get('reference_protocol')==1:
        if capabilities.intersection(('image_generation','image_edit','image_editing','image_assets')):return True
        if capabilities.intersection(('code_generation','code_implementation','local_layout','local_pixels','file_export')):return False
        if project.get('settings',{}).get('requires_image_generation') is False:return False
    return (project.get('api_plugin',{}).get('route')=='host_session'
            and project.get('api_plugin',{}).get('kind') in ('image','ui','game_ui','web_ui','posters','novel','animation')
            and project.get('workflow_context',{}).get('reference_protocol')==1)

def _verify_prompt_images(prepared):
    for ref in prepared.get('references',[])+prepared.get('supporting_inputs',[]):
        path=Path(ref['path'])
        if path.is_symlink() or not path.is_file():raise ValueError('实际参考图片已缺失或被替换，不能派发生图。')
        with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
        if actual!=ref['sha256']:raise ValueError('实际参考图片SHA256已变化，不能沿原提示词派发。')


def _stage(store,pid,files):
    if not isinstance(files,list) or not 1<=len(files)<=160:raise ValueError('须提供1至160个真实产物文件。')
    folder=store.directory(pid)/'external'/'artifacts';folder.mkdir(parents=True,exist_ok=True);result=[]
    for item in files:
        if not isinstance(item,dict) or set(item)!={'path','sha256','format'}:raise ValueError('文件需要path、sha256、format。')
        path=Path(item['path'])
        if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.suffix.lower() not in EXTENSIONS:raise ValueError('产物类型或路径无效。')
        if path.stat().st_size>1024**3:raise ValueError('单文件超过归档上限。')
        with path.open('rb') as stream:sha=hashlib.file_digest(stream,'sha256').hexdigest()
        if sha!=item['sha256']:raise ValueError('产物SHA不匹配。')
        if path.suffix.lower() in ('.png','.jpg','.jpeg','.webp'):
            from PIL import Image
            with Image.open(path) as image:image.verify()
        with path.open('rb') as stream:header=stream.read(12)
        if path.suffix.lower()=='.glb' and (header[:4]!=b'glTF' or int.from_bytes(header[4:8],'little')!=2 or int.from_bytes(header[8:12],'little')!=path.stat().st_size):raise ValueError('GLB头或长度无效。')
        if path.suffix.lower()=='.blend' and not header.startswith((b'BLENDER',b'\x28\xb5\x2f\xfd')):raise ValueError('BLEND文件头无效。')
        target=folder/(sha+path.suffix.lower())
        if target.is_symlink():raise ValueError('归档目标不能为链接。')
        if not target.exists():
            temporary=folder/(uuid.uuid4().hex+'.tmp')
            import shutil
            try:
                shutil.copyfile(path,temporary)
                with temporary.open('rb') as stream:copied=hashlib.file_digest(stream,'sha256').hexdigest()
                if copied!=sha:raise ValueError('复制期间文件变化。')
                os.replace(temporary,target)
            finally:
                temporary.unlink(missing_ok=True)
        with target.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=sha:raise ValueError('已归档文件损坏，未登记成功。')
        result.append(dict(file=str(target.resolve()),sha256=sha,format=item['format'],bytes=target.stat().st_size))
    return result
