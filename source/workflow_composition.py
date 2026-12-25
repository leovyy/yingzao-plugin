"""Demand-driven host plans over the existing typed library and durable DAG store.

No model calls or autonomous agents live here. Host tools fulfill ready nodes;
their real receipts drive review, targeted repair and explicit delivery.
"""
import copy
import json
import re
import time
import uuid
import threading
from pathlib import Path

from task_contracts import digest, input_binding

MODE = 'host_composed_v1'
CANVAS_UNITS = ('canvas_inputs','canvas_compose','canvas_export')
_PROCESS_LOCKS={}
_LOCK_GUARD=threading.Lock()


def execution_lock(app,pid):
    # Reuse the existing reentrant Windows/POSIX lock, independently of ledgers.
    from ledger import _ProcessLock
    path=app.store.directory(pid)/'workflow-state'
    with _LOCK_GUARD:return _PROCESS_LOCKS.setdefault(str(path.resolve()),_ProcessLock(path))
METHODS = {
    'image_edit': '以本款参考为依据实际制作完整画面；参考用途与用户修改边界优先。',
    'structural_design': '按题意组织轮廓、重心、留白及前后遮挡；结构反馈不能仅靠换色或加纹理修复。',
    'lettering_design': '分别检查文字准确与题字设计；组织笔画粗细、字势、收锋、字间呼应，不以厚倒角和纹理代替字形。',
    'material_refinement': '区分金属、石材、花瓣、羽毛等反光与边缘；精细度来自结构和工艺，避免重复噪声。',
    'artifact_refinement': '调用现有prompt_quality.refinement_guidance，保留身份与画风，按实际反馈改善生成痕迹。',
}


def method_guidance(methods):
    if any(m not in METHODS for m in methods):
        raise ValueError('未知工作库工序。')
    return '\n'.join(m + ': ' + METHODS[m] for m in methods)


def choose_methods(requirement, feedback):
    from prompt_quality import reducing_artifacts
    text = requirement + '\n' + feedback
    selected = ['image_edit']
    if re.search('重设计|重新设计|构图|轮廓|结构', text):
        selected.append('structural_design')
    if re.search('称号|字体|字形|题字|logo|letter', text, re.I):
        selected.append('lettering_design')
    if re.search('精细|材质|工艺|塑料|金属|雕刻', text):
        selected.append('material_refinement')
    selected.append('artifact_refinement')
    return selected


def validate_plan(plan, pid):
    items = plan.get('deliverables')
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise ValueError('组合流程需要1至32件明确作品。')
    ids = set()
    for item in items:
        if (not isinstance(item, dict) or not re.fullmatch('[a-z][a-z0-9_-]{0,23}', str(item.get('id')))
                or item['id'] in ids or not isinstance(item.get('name'), str) or not item['name'].strip()):
            raise ValueError('作品编号或名称无效。')
        ids.add(item['id'])
        method_guidance(item.get('methods', []))
        if not item.get('methods'):raise ValueError('作品没有可执行工序。')
        for key in ('canvas', 'display_size'):
            size=item.get(key)
            if not isinstance(size,list) or len(size)!=2 or any(type(n) is not int or not 1<=n<=8192 for n in size):
                raise ValueError('作品目标尺寸无效。')
        if type(item.get('max_reworks')) is not int or not 1<=item['max_reworks']<=12:
            raise ValueError('返工预算须为1至12轮；耗尽须明确报告而非交付。')
        if not isinstance(item.get('reference_sha256'),list) or len(item['reference_sha256'])>12:
            raise ValueError('作品参考范围无效。')
        for key in ('editable_canvas','local_only'):
            if key in item and type(item[key]) is not bool:
                raise ValueError(f'{key} 须为布尔值。')
        if 'visual_brief' in item:
            from image_brief import validate
            validate(item['visual_brief'])
        if 'style_review_only' in item and type(item['style_review_only']) is not bool:
            raise ValueError('风格图仅审查选项须为布尔值。')
        if item.get('sequence'):
            from sequence_composition import normalize
            if normalize(item['sequence'],item['name'])!=item['sequence']:raise ValueError('序列规格不完整。')
    for node in plan['nodes']:
        if node['project_id'] != pid or node.get('deliverable_id') not in ids:
            raise ValueError('组合节点须属于当前项目和已声明作品。')
        if node['unit'] not in ('host_research','host_design','host_artifact_preflight','host_artifact_diagnose','host_image','host_artifact_refine','host_mask','host_compress','host_review','host_export','host_animate',*CANVAS_UNITS):
            raise ValueError('组合计划只能使用已声明宿主适配器。')
    for ident in ids:
        units={n['unit'] for n in plan['nodes'] if n['deliverable_id']==ident}
        item=next(row for row in items if row['id']==ident)
        if item.get('editable_canvas') or item.get('local_only'):
            local = [node['unit'] for node in plan['nodes']
                     if node['deliverable_id']==ident and node['unit'] in CANVAS_UNITS]
            if tuple(local) != CANVAS_UNITS:
                raise ValueError('本地合成必须包含输入、画布、导出。')
        elif units.intersection(CANVAS_UNITS):
            raise ValueError('作品未声明本地画布。')
        if item.get('local_only'):
            if units != set(CANVAS_UNITS) or item.get('sequence'):
                raise ValueError('本地作品使用素材、画布和导出。')
            continue
        if not {'host_artifact_refine','host_compress'}<=units:raise ValueError('每件制作需求必须拼接去AI处理和无损压缩。')
        if item.get('artifact_policy')==2:
            if not {'host_artifact_preflight','host_artifact_diagnose','host_review'} <= units:
                raise ValueError('每件作品必须有生图前预检、生图后诊断和修后美术审查。')
            stages=[n for n in plan['nodes'] if n['deliverable_id']==ident]
            for node in stages:
                if node['unit']=='host_artifact_diagnose':
                    followers=[n for n in stages if n['depends_on']==[node['id']]]
                    if len(followers)!=1 or followers[0]['unit']!='host_artifact_refine':
                        raise ValueError('首稿诊断必须接本款的实际修整工序。')
    by_id={n['id']:n for n in plan['nodes']}
    for node in plan['nodes']:
        if any(by_id[d]['deliverable_id']!=node['deliverable_id'] for d in node['depends_on']):
            raise ValueError('不同作品不能串用上游候选。')
        previous=[by_id[d]['unit'] for d in node['depends_on']]
        allowed={'canvas_inputs':[[]],'canvas_compose':[['canvas_inputs']],'canvas_export':[['canvas_compose']],
                 'host_research':[[]],'host_design':[['host_research']],
                 'host_artifact_preflight':[['host_design']],
                 'host_artifact_diagnose':[['host_image']],
                 'host_image':[['host_design'],['host_artifact_preflight'],['host_artifact_refine'],['host_mask'],['host_compress']],
                 'host_artifact_refine':[['host_artifact_diagnose'],['host_image'],['host_artifact_refine'],['host_mask'],['host_compress']], 'host_mask':[['host_artifact_refine']], 'host_export':[['host_review']]}
        item=next(row for row in items if row['id']==node['deliverable_id'])
        if item.get('artifact_policy')==2 and node['unit']=='host_image' and previous==['host_design']:
            raise ValueError('新组合首稿须先完成去 AI 专项预检。')
        if node['unit'] in allowed and previous not in allowed[node['unit']]:
            raise ValueError('节点必须沿本款研究、设计、制作、去AI处理、自审与导出顺序。')
        if node['unit']=='host_review' and previous not in (['host_artifact_refine'],['host_mask'],['host_compress']):
            raise ValueError('审查须沿必经去AI处理或压缩节点，不能用孤立节点绕过。')
        if node['unit']=='host_animate' and (previous not in (['host_compress'],['host_review']) or not node['parameters'].get('sequence')):raise ValueError('动画须接在本款已审关键画面后并声明规格。')
        if node['unit']=='host_compress' and previous not in (['host_export'],['host_animate']):raise ValueError('无损压缩须接在本款规格导出或序列制作后。')


def compose(app, pid, specification):
    from work_library import compile_plan
    from workflow_engine import set_plan
    project=app.store.get(pid)
    route = project.get('api_plugin',{}).get('route')
    if route not in ('host_session','configured_api'):
        raise ValueError('项目没有选定制作路线。')
    if not isinstance(specification,dict) or set(specification)-{'deliverables','feedback','max_reworks','host_tools','staged_references'}:
        raise ValueError('组合参数需要deliverables、feedback、max_reworks和实际host_tools。')
    if not isinstance(specification.get('deliverables'),list) or not 1<=len(specification['deliverables'])<=32:
        raise ValueError('需要1至32件明确作品。')
    staged = specification.get('staged_references', False)
    if type(staged) is not bool:
        raise ValueError('staged_references 须为布尔值。')
    tools=specification.get('host_tools',[])
    local_only=all(isinstance(item,dict) and item.get('local_only') is True
                   for item in specification['deliverables'])
    if local_only:
        tools=[]
    elif route == 'configured_api':
        from composed_image_route import TOOL
        tools = [TOOL]
    elif not isinstance(tools,list) or not 1<=len(tools)<=16 or any(not isinstance(t,str) or not t.strip() or len(t)>250 for t in tools):
        raise ValueError('先声明当前实际可用的宿主生图/编辑工具，不根据模型名称猜测能力。')
    items=[];nodes=[]
    references={a['sha256'] for a in project.get('attachments',[])}
    allowed = {'id','name','reference_sha256','canvas','display_size','feedback','sequence','hand_review','style_review_only','visual_brief','editable_canvas','local_only'}
    for position, value in enumerate(specification['deliverables'], 1):
        if not isinstance(value, dict):
            raise ValueError(f'作品 {position} 需要包含 id 和 name 的对象。')
        missing = {'id','name'} - value.keys()
        extra = value.keys() - allowed
        if missing or extra:
            issues = []
            if missing:
                issues.append('缺少 ' + ', '.join(sorted(missing)))
            if extra:
                issues.append('不支持 ' + ', '.join(sorted(extra)))
            raise ValueError(f'作品 {position}：' + '；'.join(issues) + '。可用字段：' + ', '.join(sorted(allowed)))
        item=copy.deepcopy(value)
        item.setdefault('canvas',[1920,832]);item.setdefault('display_size',[188,88])
        # 宿主和配置路线同样要求逐款选择参考。省略与明确不传图必须可区分。
        if (staged or references) and not item.get('local_only') and 'reference_sha256' not in item:
            raise ValueError(f"作品 {item['id']} 须填写 reference_sha256，使用本款参考图的 SHA256 列表。明确无参考时填 []。")
        item.setdefault('reference_sha256',[])
        if not isinstance(item['reference_sha256'],list) or any(not isinstance(sha,str) for sha in item['reference_sha256']):
            raise ValueError(f"作品 {item['id']} 的 reference_sha256 须为 SHA256 列表。")
        if not set(item['reference_sha256'])<=references:raise ValueError('作品参考不属于当前项目。')
        if staged:
            item['staged_references'] = True
        item['feedback']=value.get('feedback',specification.get('feedback',''))
        if not isinstance(item['feedback'],str) or len(item['feedback'])>12000:raise ValueError('反馈须为最多12000字的原意描述。')
        item['methods']=choose_methods(project['requirement'],item['feedback'])
        item['max_reworks']=specification.get('max_reworks',4)
        item['host_tools']=list(tools)
        item['region_audit']=1
        item['artifact_policy']=2
        if 'hand_review' in item and type(item['hand_review']) is not bool:
            raise ValueError('手部审查标记须为布尔值。')
        requested=project.get('workflow_context',{}).get('kind')=='animation' and '称号' in project['requirement']
        if 'sequence' in item or requested:
            from sequence_composition import normalize
            item['sequence']=normalize(item.get('sequence'),item['name'])
        key=item['id'];previous=None
        if item.get('editable_canvas') or item.get('local_only'):
            for unit in CANVAS_UNITS:
                ident=key+'-'+unit
                nodes.append(dict(id=ident,unit=unit,project_id=pid,deliverable_id=key,
                                  depends_on=[previous] if previous else [],parameters={}))
                previous=ident
        if item.get('local_only'):
            items.append(item)
            continue
        previous=None
        for suffix,unit in [('research','host_research'),('design','host_design'),('preflight','host_artifact_preflight'),
                            ('make1','host_image'),('diagnose1','host_artifact_diagnose'),
                            ('finish1','host_artifact_refine'),('review1','host_review'),('export','host_export'),
                            ('compress','host_compress'),('final','host_review')]:
            ident=key+'-'+suffix
            nodes.append(dict(id=ident,unit=unit,project_id=pid,deliverable_id=key,
                              depends_on=[previous] if previous else [],parameters=dict(attempt=1)))
            previous=ident
        if item.get('sequence'):
            from sequence_composition import append_nodes
            append_nodes(nodes,{},key,previous,pid,item['sequence'])
        items.append(item)
    planned_project = dict(project, work_plan=dict(mode=MODE, deliverables=items))
    value=dict(title=project['title']+' · 需求组合',mode=MODE,requirement_digest=digest(input_binding(planned_project)),
               deliverables=items,nodes=nodes,concurrency='auto')
    plan=compile_plan(value,pid)
    set_plan(app,pid,value,project['input_revision'])
    return dict(plan=plan,selection=dict(methods=METHODS,verification='declared_host_capabilities_not_dispatch_proof'),model_calls=0)


def _compile(plan, pid):
    from work_library import compile_plan
    value={k:copy.deepcopy(plan[k]) for k in ('title','mode','deliverables','requirement_digest','concurrency')}
    value['nodes']=[{k:copy.deepcopy(n[k]) for k in ('id','unit','project_id','depends_on','deliverable_id','parameters')} for n in plan['nodes']]
    return compile_plan(value,pid)


def start(app,pid):
    from workflow_engine import runs,save
    with app.lock,execution_lock(app,pid):
        project=app.store.get(pid);plan=_compile(project['work_plan'],pid)
        if plan['requirement_digest']!=digest(input_binding(project)):raise ValueError('组合计划已过期；沿新需求重新组合。')
        for old in runs(app,pid):
            if old.get('mode')==MODE and old['id']==digest([pid,plan['sha256'],digest(input_binding(project))])[:32]:
                return snapshot(app,pid,old['id'])
            if old['status'] in ('running','paused','needs_attention','awaiting_host','needs_evidence','budget_exhausted'):
                raise ValueError('原流程仍活动或待处理；不能新建运行重复派发。')
        if any(s['status'] in ('claimed','running','needs_reconciliation') for s in project.get('external_steps',{}).values()):
            raise ValueError('原外部工序尚未核对，不能启动新计划。')
        run=dict(id=digest([pid,plan['sha256'],digest(input_binding(project))])[:32],mode=MODE,project_id=pid,plan=plan,bindings={pid:project['input_revision']},
                 input_digest=digest(input_binding(project)),owner={},route=project['api_plugin']['route'],created_at=time.time(),
                 status='awaiting_host',control='resume',nodes={n['id']:dict(status='queued') for n in plan['nodes']},events=[])
        from workflow_engine import database
        database(app)
        with app.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO workflow_runs VALUES(?,?,?)',(run['id'],pid,json.dumps(run,ensure_ascii=False)))
        app.store.change(pid,lambda doc:doc.update(active_workflow_run=run['id']))
    return advance(app,pid)


def _load(app,pid,run_id=None):
    from workflow_engine import runs
    ident=run_id or app.store.get(pid).get('active_workflow_run')
    return next((r for r in runs(app,pid) if r['id']==ident and r.get('mode')==MODE),None)


def _step_id(run,node):return 'wf-'+run['id'][:12]+'-'+node['id']


def _previous(run,node,project):
    override=run['nodes'][node['id']].get('parent_candidate_id')
    if override:
        row=next((s for s in project.get('external_steps',{}).values() if s.get('candidate_id')==override),None)
        if not row or row.get('target_profile',{}).get('deliverable_id')!=node['deliverable_id']:
            raise ValueError('返工底图须属于本款真实候选。')
        return row
    for dep in node['depends_on']:
        state=run['nodes'][dep]
        if state.get('source_step'):
            return project.get('external_steps',{}).get(state['source_step'])
    return None


def check_binding(store,db,project,row):
    binding=row.get('target_profile',{}).get('workflow_binding')
    if not binding:
        from composed_image_route import required
        if project.get('active_workflow_run') or required(project):
            raise ValueError('当前项目须先compose/start，并执行组合计划返回的原工序，不能另起自由路径。')
        return
    import sqlite3
    from contextlib import closing
    # Projects and the existing DAG engine intentionally use separate databases.
    with closing(sqlite3.connect('file:'+(store.root.parent/'workbench.sqlite3').as_posix()+'?mode=ro',uri=True)) as engine_db:
        raw=engine_db.execute('SELECT document FROM workflow_runs WHERE id=?',(binding.get('run_id'),)).fetchone()
    run=json.loads(raw[0]) if raw else None
    if (not run or run.get('project_id')!=project['id'] or project.get('active_workflow_run')!=run['id']
            or run['input_digest']!=digest(input_binding(project)) or run.get('control')!='resume'):
        raise ValueError('工序不属于当前有效组合运行。')
    node=next((n for n in run['plan']['nodes'] if n['id']==binding.get('node_id')),None)
    if not node or _step_id(run,node)!=row['id'] or node.get('deliverable_id')!=binding.get('deliverable_id'):
        raise ValueError('工序与计划节点或作品不匹配。')
    for dep in node['depends_on']:
        upstream=run['nodes'][dep]
        # An editor may reserve this row to present its crop contract while diagnosis is open.
        if upstream['status']=='awaiting_diagnosis' and upstream.get('diagnosis_step')==row['id']:
            continue
        if upstream['status']!='completed':
            raise ValueError('组合计划上游节点未完成。')
    item=next(d for d in run['plan']['deliverables'] if d['id']==node['deliverable_id'])
    target=row['target_profile']
    state=run['nodes'][node['id']]
    feedback=item['feedback']+'\n'+state.get('repair_feedback','')
    methods=list(dict.fromkeys(item['methods']+choose_methods('',state.get('repair_feedback',''))))
    previous=_previous(run,node,project)
    expected,capabilities=_target(run,node,item,project)
    if target!=expected or sorted(row.get('capabilities',[]))!=sorted(capabilities):
        raise ValueError('不能绕过组合计划的参考、反馈、规格、审查阶段或选定工序。')


def _target(run,node,item,project):
    previous=_previous(run,node,project)
    state=run['nodes'][node['id']]
    methods=list(dict.fromkeys(item['methods']+choose_methods('',state.get('repair_feedback',''))))
    target=dict(deliverable_id=item['id'],reference_sha256=item['reference_sha256'],workflow_methods=methods,
                workflow_feedback=item['feedback']+'\n'+state.get('repair_feedback',''),display_size=item['display_size'],width=item['canvas'][0],height=item['canvas'][1],
                quality_stage='delivery' if node['unit'] in ('host_export','host_compress') else 'keyframe',
                workflow_binding=dict(run_id=run['id'],node_id=node['id'],deliverable_id=item['id']))
    from game_feature_poster import profile
    kind = project.get('api_plugin', {}).get('kind') or project.get('workflow_context', {}).get('kind')
    feature_poster = profile(kind, project.get('requirement', ''), target['workflow_feedback'])
    if feature_poster and not item.get('sequence'):
        target['feature_poster'] = feature_poster
    if state.get('reference_rebase'):
        if node['unit']!='host_image':raise ValueError('只有结构返工可重新绑定原参考。')
        target['reference_rebase']=True
    elif previous:target['parent_candidate_id']=previous.get('candidate_id')
    surface=node.get('parameters',{}).get('surface_contract') or (previous or {}).get('surface_contract') or (previous or {}).get('target_profile',{}).get('surface_contract')
    if surface:target['surface_contract']=copy.deepcopy(surface)
    if node['unit'] in ('host_export','host_compress'):target['require_exact_canvas']=True
    if item.get('visual_brief') and node['unit']=='host_image' and not previous:
        target['visual_brief']=copy.deepcopy(item['visual_brief'])
    if item.get('style_review_only') and node['unit'] in ('host_image','host_artifact_refine'):
        target['style_review_only']=True
    if item.get('hand_review'):
        target['hand_review']=True
    if node['unit']=='host_image' and not previous:
        preflight=next((run['nodes'][n['id']].get('preflight') for n in run['plan']['nodes']
                       if n['deliverable_id']==item['id'] and n['unit']=='host_artifact_preflight'),None)
        if preflight:
            target['artifact_preflight']=copy.deepcopy(preflight)
    target['mandatory_artifact_refinement']=node['unit'] in ('host_artifact_refine','host_mask')
    if node['unit']=='host_artifact_refine' and item.get('region_audit')==1:target['require_region_diagnosis']=True
    sequence=node.get('parameters',{}).get('sequence')
    if sequence:
        target.update(media='title_animation',frames=sequence['frames'],fps=sequence['fps'],quality_stage='animation' if node['unit']=='host_animate' else 'delivery')
    elif item.get('sequence') and node['unit'] in ('host_export','host_compress'):
        target['quality_stage']='keyframe'
    capabilities=['file_export','code_implementation'] if node['unit'] in ('host_export','host_compress','host_mask','host_animate') else ['image_generation']
    return target,capabilities


def _create_external(app,run,node,item,project):
    from external_steps import operate
    target,capabilities=_target(run,node,item,project)
    row=operate(app.store,project['id'],'create',_step_id(run,node),target_profile=target,capabilities=capabilities)
    return row


def configured_image_step(project, row):
    binding = row.get('target_profile', {}).get('workflow_binding', {})
    return (project.get('api_plugin', {}).get('route') == 'configured_api'
            and bool(binding.get('deliverable_id'))
            and 'image_generation' in row.get('capabilities', ()))


def configured_image_scene(project, row):
    deliverable_id = row['target_profile']['workflow_binding']['deliverable_id']
    return f"configured-image:{project['id']}:{deliverable_id}"


def _repair(run,node,item,project,row):
    if node.get('parameters',{}).get('sequence'):
        run['nodes'][node['id']]['status']='animation_rework'
        run['events'].append(dict(kind='animation_rework_required',at=time.time(),deliverable_id=item['id'],failed_candidate=row.get('candidate_id'),finding=row.get('review',{}).get('evidence')))
        return True
    attempt=1+sum(e.get('kind')=='targeted_rework' and e.get('deliverable_id')==item['id'] for e in run.get('events',[]))
    if attempt>=item['max_reworks']+1:return False
    # Preserve failed graph history and replace only this work's downstream edge.
    base=item['id']+'-repair'+str(attempt)
    prior=next(n for n in run['plan']['nodes'] if n['id']==node['depends_on'][0])
    exporting=prior['unit'] in ('host_export','host_compress') and row['review'].get('technical_outcome')!='satisfied'
    export_source=next((n for n in run['plan']['nodes'] if n['id']==prior['depends_on'][0]),None) if prior['unit']=='host_compress' else prior
    repair_unit='host_export' if exporting else 'host_artifact_refine' if prior['unit']=='host_artifact_refine' else 'host_image'
    image=dict(id=base,unit=repair_unit,project_id=project['id'],deliverable_id=item['id'],
               depends_on=list(export_source['depends_on'] if exporting else node['depends_on']),parameters=dict(attempt=attempt+1))
    review=dict(id=base+'-review',unit='host_review',project_id=project['id'],deliverable_id=item['id'],
                depends_on=[base],parameters=dict(attempt=attempt+1))
    by_id={n['id']:n for n in run['plan']['nodes']}
    preserve=set(image['depends_on']);pending=list(preserve)
    while pending:
        for dep in by_id[pending.pop()]['depends_on']:
            if dep not in preserve:preserve.add(dep);pending.append(dep)
    for future in run['plan']['nodes']:
        if future['deliverable_id']==item['id'] and future['unit'] in ('host_export','host_compress','host_review','host_animate') and future['id']!=node['id'] and future['id'] not in preserve:
            run['nodes'][future['id']]['status']='superseded'
    findings=row['review'].get('evidence',{}).get('visual_quality',{}).get('criteria',[])
    failure='; '.join(str(c.get('finding',''))+' '+str(c.get('repair','')) for c in findings if c.get('status')!='satisfied')
    if not failure:
        failure='; '.join(str(c.get('evidence','')) for c in row['review'].get('evidence',{}).get('criteria',[]) if c.get('status')!='satisfied')
    repair_parent=row.get('candidate_id')
    previous=next((s for s in project.get('external_steps',{}).values() if s.get('candidate_id')==row.get('target_profile',{}).get('parent_candidate_id')),None)
    comparisons=row['review'].get('evidence',{}).get('visual_quality',{}).get('comparisons',[])
    originals={a['sha256'] for a in project.get('attachments',[]) if a.get('role')=='reference' and a['sha256'] in item['reference_sha256']}
    reference_rebase=(not exporting and any(c.get('outcome')=='regressed' and c.get('baseline_sha256') in originals for c in comparisons)
                      and any(c.get('id') in ('composition','reference_quality') and c.get('status')!='satisfied' for c in findings))
    if reference_rebase:
        repair_unit=image['unit']='host_image'
        failure+='\n本轮结构返工以本款已登记原参考为唯一底图，恢复原构图和装饰层次；不沿用被否决候选。'
    if previous and any(c.get('outcome')=='regressed' and c.get('baseline_sha256')==previous['files'][0]['sha256'] for c in comparisons):
        repair_parent=previous['candidate_id']
    run['nodes'][base]=dict(status='queued',repair_feedback=failure,parent_candidate_id=repair_parent)
    if reference_rebase:run['nodes'][base]['reference_rebase']=True
    run['nodes'][review['id']]=dict(status='queued')
    additions=[image,review]
    if not exporting:
        if repair_unit=='host_image':
            finish=dict(id=base+'-finish',unit='host_artifact_refine',project_id=project['id'],deliverable_id=item['id'],depends_on=[base],parameters=dict(attempt=attempt+1))
            review['depends_on']=[finish['id']];additions.insert(1,finish);run['nodes'][finish['id']]=dict(status='queued')
        export=dict(id=base+'-export',unit='host_export',project_id=project['id'],deliverable_id=item['id'],depends_on=[review['id']],parameters=dict(attempt=attempt+1))
        compression=dict(id=base+'-compress',unit='host_compress',project_id=project['id'],deliverable_id=item['id'],depends_on=[export['id']],parameters=dict(attempt=attempt+1))
        final=dict(id=base+'-final',unit='host_review',project_id=project['id'],deliverable_id=item['id'],depends_on=[compression['id']],parameters=dict(attempt=attempt+1))
        additions.extend([export,compression,final])
        for n in (export,compression,final):run['nodes'][n['id']]=dict(status='queued')
    else:
        compression=dict(id=base+'-compress',unit='host_compress',project_id=project['id'],deliverable_id=item['id'],depends_on=[base],parameters=dict(attempt=attempt+1))
        review['depends_on']=[compression['id']];additions.insert(1,compression);run['nodes'][compression['id']]=dict(status='queued')
    if item.get('sequence'):
        from sequence_composition import append_nodes
        append_nodes(additions,run['nodes'],base,additions[-1]['id'],project['id'],item['sequence'],item['id'])
    run['plan']['nodes'].extend(additions);run['plan']=_compile(run['plan'],project['id'])
    run['events'].append(dict(at=time.time(),kind='targeted_rework',deliverable_id=item['id'],failed_candidate=row.get('candidate_id'),next_node=base,finding=failure))
    return True


def advance(app,pid,native_resume=None):
    from workflow_engine import save
    from creative_quality import verify_files
    with app.lock,execution_lock(app,pid):
        run=_load(app,pid)
        if not run:return dict(status='not_started',next_actions=[])
        project=app.store.get(pid)
        if run['input_digest']!=digest(input_binding(project)):
            run.update(status='stale',message='需求或参考已变化，原运行停止新派发。');save(app,run);return snapshot(app,pid)
        if run['control']!='resume':return snapshot(app,pid)
        # Repair old runs where final-review rejection incorrectly superseded
        # the real compression used as the new branch's input. Never redispatch.
        by_id={n['id']:n for n in run['plan']['nodes']}
        for event in list(run.get('events',[])):
            ident=event.get('next_node')
            if event.get('kind')!='targeted_rework' or ident not in by_id or run['nodes'][ident]['status'] not in ('queued','awaiting_host'):continue
            for dep in by_id[ident]['depends_on']:
                parent=by_id[dep];state=run['nodes'][dep]
                if parent['unit']!='host_compress' or state['status']!='superseded':continue
                row=project.get('external_steps',{}).get(state.get('source_step'))
                if not row or row['status']!='returned':raise ValueError('返工输入缺少真实压缩回执，不能恢复。')
                verify_files(row['files']);verify_compression(_previous(run,parent,project),row)
                state['status']='completed'
                run['events'].append(dict(kind='rework_dependency_restored',at=time.time(),node_id=dep,source_step=row['id'],candidate_id=row['candidate_id']))
        if native_resume is not None:
            if not isinstance(native_resume,dict) or set(native_resume)!={'node_id','request_id'} or not all(isinstance(v,str) and v.strip() for v in native_resume.values()):
                raise ValueError('本机恢复需要原node_id与稳定request_id。')
            node=next((n for n in run['plan']['nodes'] if n['id']==native_resume['node_id']),None)
            if not node or node['unit'] not in ('host_compress','host_mask'):raise ValueError('只能显式恢复本机压缩或选区处理，不重放模型请求。')
            row=project.get('external_steps',{}).get(_step_id(run,node))
            if not row:raise ValueError('原本机工序不存在。')
            prior=next((e for e in run['events'] if e.get('kind')=='native_resume' and e.get('request_id')==native_resume['request_id']),None)
            if prior:
                if prior['node_id']!=node['id']:raise ValueError('恢复编号已绑定其他节点。')
            elif row['status']!='returned':
                evidence=row.get('reconciliation',{})
                if row['status']!='claimed' or row.get('lease_until',0)<=time.time() or evidence.get('execution_state') not in ('checkpoint','not_started'):
                    raise ValueError('先核对原进程及实际检查点并reconcile，再显式恢复本机工序。')
                stamp=digest(evidence)
                if any(e.get('kind')=='native_resume' and e.get('node_id')==node['id'] and e.get('reconciliation_digest')==stamp for e in run['events']):raise ValueError('原核对证据已用于恢复；再次失败须重新核对，不能自动重试。')
                run['events'].append(dict(kind='native_resume',at=time.time(),request_id=native_resume['request_id'],node_id=node['id'],reconciliation_digest=stamp))
                save(app,run)  # Persist deduplication before invoking the local side effect.
                item=next(d for d in run['plan']['deliverables'] if d['id']==node['deliverable_id'])
                (_compress if node['unit']=='host_compress' else _mask)(app,run,node,item,project)
        changed=True
        while changed:
            changed=False;project=app.store.get(pid)
            for node in list(run['plan']['nodes']):
                state=run['nodes'][node['id']]
                if node['unit'] in CANVAS_UNITS:
                    continue
                if node['unit']=='host_review' and state['status']=='completed':
                    prior=project.get('external_steps',{}).get(state.get('source_step'),{})
                    if prior.get('review',{}).get('outcome')!='satisfied':state['status']='queued'
                if state['status'] in ('completed','superseded','budget_exhausted','animation_rework'):continue
                if not all(run['nodes'][d]['status']=='completed' for d in node['depends_on']):continue
                item=next(d for d in run['plan']['deliverables'] if d['id']==node['deliverable_id'])
                if node['unit']=='host_research':
                    from creative_research import validate_research
                    from reference_grounding import validate_ready
                    validate_research(project.get('workflow_context',{}))
                    validate_ready(project, preparation_only=item.get('staged_references',False))
                    state.update(status='completed',evidence=digest(project['workflow_context'].get('web_search')));changed=True
                elif node['unit']=='host_design':
                    from creative_research import validate_design
                    context=project.get('workflow_context',{});validate_design(context,context.get('design_plan',{}))
                    if not context.get('design_plan'):raise ValueError('先保存真实设计取舍，不能只登记空计划。')
                    state.update(status='completed',evidence=digest(context['design_plan']),methods=item['methods']);changed=True
                elif node['unit']=='host_artifact_preflight':
                    from artifact_refinement import preflight
                    if item.get('staged_references'):
                        from reference_grounding import scope, validate_ready
                        scoped = scope(project, item['reference_sha256'])
                        waiting = [ref['id'] for ref in scoped['workflow_context']['reference_sources']
                                   if ref['status'] == 'awaiting_observations']
                        if waiting:
                            state.update(status='awaiting_references', reference_ids=waiting)
                            continue
                        validate_ready(scoped, require_grounding=True)
                        state.pop('reference_ids', None)
                    record=preflight(app.store,pid,project,item)
                    state.update(status='completed',preflight=record,evidence=digest(record));changed=True
                elif node['unit']=='host_artifact_diagnose':
                    parent=_previous(run,node,project)
                    verify_files(parent['files'])
                    state['source_step']=parent['id']
                    editor=next(n for n in run['plan']['nodes'] if n['depends_on']==[node['id']])
                    edit_state=run['nodes'][editor['id']]
                    receipt=edit_state.get('artifact_diagnosis')
                    if receipt:
                        if receipt['parent_file_sha256']!=parent['files'][0]['sha256']:
                            raise ValueError('首稿诊断必须绑定当前真实图像。')
                        state.update(status='completed',evidence=receipt['sha256']);changed=True
                    else:
                        eid=_step_id(run,editor)
                        if eid not in project.get('external_steps',{}):
                            _create_external(app,run,editor,item,project)
                        state.update(status='awaiting_diagnosis',diagnosis_step=eid)
                        edit_state.update(status='awaiting_host',source_step=eid)
                elif node['unit'] in ('host_image','host_artifact_refine','host_export','host_animate'):
                    row=project.get('external_steps',{}).get(_step_id(run,node))
                    diagnosis=state.get('artifact_diagnosis',{})
                    if node['unit']=='host_artifact_refine' and diagnosis.get('verdict')=='no_defects':
                        parent=_previous(run,node,project)
                        verify_files(parent['files'])
                        if parent['files'][0]['sha256']!=diagnosis['parent_file_sha256']:
                            raise ValueError('审查来源发生变化。')
                        state.update(status='completed',source_step=parent['id'],edit_skipped=True,
                                     evidence=diagnosis['sha256'],outputs=copy.deepcopy(parent['files']))
                        if row and row['status']=='queued':
                            app.store.change(pid,lambda doc:doc['external_steps'][row['id']].update(status='skipped'))
                        changed=True
                        continue
                    if row is None:
                        save(app,run)
                        row=_create_external(app,run,node,item,project)
                        state.update(status='awaiting_host',source_step=row['id']);changed=True
                    elif row['status']=='returned':
                        verify_files(row['files']);state.update(status='completed',source_step=row['id'],outputs=copy.deepcopy(row['files']));changed=True
                    elif row['status'] in ('needs_reconciliation','failed'):
                        state['status']=row['status']
                    else:state['status']='awaiting_host'
                elif node['unit']=='host_compress':
                    row=project.get('external_steps',{}).get(_step_id(run,node))
                    if row is None or (row['status']=='claimed' and row.get('owner')=='native-lossless'
                                       and not node.get('parameters',{}).get('sequence')):
                        save(app,run);row=_compress(app,run,node,item,project,claimed=row)
                    if row.get('status')!='returned':state.update(status='needs_reconciliation',source_step=row['id']);continue
                    verify_compression(_previous(run,node,project),row)
                    verify_files(row['files'])
                    state.update(status='completed',source_step=row['id'],outputs=copy.deepcopy(row['files']),compression=row.get('tool_receipt',{}).get('compression_proofs'));changed=True
                    project=app.store.get(pid)
                elif node['unit']=='host_mask':
                    row=project.get('external_steps',{}).get(_step_id(run,node))
                    if row is None:
                        save(app,run);row=_mask(app,run,node,item,project)
                    if row.get('status')!='returned':state.update(status='needs_reconciliation',source_step=row['id']);continue
                    verify_files(row['files']);state.update(status='completed',source_step=row['id'],outputs=copy.deepcopy(row['files']),pixel_proof=row['tool_receipt']);changed=True
                    project=app.store.get(pid)
                elif node['unit']=='host_review':
                    row=_previous(run,node,project)
                    if not row:raise ValueError('审查节点缺少本款真实上游候选。')
                    state.update(status='awaiting_review',source_step=row['id'])
                    upstream=run['nodes'][node['depends_on'][0]]
                    if row.get('target_profile',{}).get('mandatory_artifact_refinement') or upstream.get('edit_skipped'):
                        state['artifact_stage']='post_edit_visual_review' if not upstream.get('edit_skipped') else 'unchanged_candidate_visual_review'
                    review=row.get('review',{})
                    if review.get('status')!='completed':continue
                    if review.get('outcome')=='satisfied':
                        state['evidence']=review['digest']
                        from creative_quality import require_delivery_review,require_visual_review
                        (require_visual_review if (row.get('quality_contract') or {}).get('stage')=='keyframe' else require_delivery_review)(project,row)
                        state.update(status='completed',candidate_id=row['candidate_id'],outputs=copy.deepcopy(row['files']));changed=True
                        if row['target_profile'].get('quality_stage')=='delivery' and row.get('tool_receipt',{}).get('compression_proofs'):
                            from task_contracts import select_delivery
                            sequence=row.get('tool_receipt',{}).get('sequence')
                            primary=next(f for f in row['files'] if f['sha256']==sequence['archive_sha256']) if sequence else row['files'][0]
                            select_delivery(app.store,pid,row['candidate_id'],primary['file'],primary['sha256'],format='sequence' if sequence else 'source')
                    elif review.get('outcome')=='uncertain':state['status']='needs_evidence'
                    else:
                        def revoke(doc):
                            old=doc.get('selected_deliveries',{}).get(item['id'])
                            if old and old.get('candidate_id')==row.get('candidate_id'):
                                doc.setdefault('delivery_selection_history',[]).append(copy.deepcopy(old));doc['selected_deliveries'].pop(item['id'],None)
                                if doc.get('selected_delivery',{}).get('candidate_id')==row.get('candidate_id'):doc.pop('selected_delivery',None)
                        app.store.change(pid,revoke)
                        state['status']='superseded'
                        if not _repair(run,node,item,project,row):state['status']='budget_exhausted'
                        changed=True;break
            save(app,run)
        states=[s['status'] for s in run['nodes'].values()]
        run['status']='budget_exhausted' if 'budget_exhausted' in states else 'needs_reconciliation' if 'needs_reconciliation' in states else 'needs_attention' if 'animation_rework' in states or 'failed' in states else 'needs_evidence' if 'needs_evidence' in states else 'awaiting_host'
        if all(item.get('local_only') for item in run['plan']['deliverables']):
            run['status']='awaiting_canvas'
        dependencies={d for n in run['plan']['nodes'] for d in n['depends_on']}
        finals=[n for n in run['plan']['nodes'] if n['unit']=='host_review' and n['id'] not in dependencies and run['nodes'][n['id']]['status']!='superseded']
        selected=app.store.get(pid).get('selected_deliveries',{})
        if finals and {n['deliverable_id'] for n in finals}=={d['id'] for d in run['plan']['deliverables'] if not d.get('local_only')} and all(run['nodes'][n['id']]['status']=='completed' and selected.get(n['deliverable_id'],{}).get('candidate_id')==run['nodes'][n['id']].get('candidate_id') for n in finals):
            run.update(status='completed',finished_at=time.time())
        save(app,run)
        return snapshot(app,pid,run['id'])


def optimize_delivery(app,pid,value):
    """Refresh native compression on known exports, without rerunning generation."""
    from workflow_engine import save
    from creative_quality import require_delivery_review,require_visual_review
    if not isinstance(value,dict) or set(value)!={'deliverable_ids','request_id'} or not isinstance(value['request_id'],str) or not 1<=len(value['request_id'])<=160:raise ValueError('优化需要作品编号列表与稳定request_id。')
    with app.lock,execution_lock(app,pid):
        run=_load(app,pid);project=app.store.get(pid)
        if not run or run.get('control')!='resume' or run['input_digest']!=digest(input_binding(project)):raise ValueError('组合运行无效，不能优化旧输入。')
        if any(e.get('kind')=='delivery_optimization' and e.get('request_id')==value['request_id'] for e in run['events']):return snapshot(app,pid)
        keys=value['deliverable_ids']
        if not isinstance(keys,list) or not keys or len(keys)!=len(set(keys)) or not set(keys)<=set(project.get('selected_deliveries',{})):raise ValueError('仅优化已审交付的明确作品，不重发未知结果。')
        for key in keys:
            selected=project['selected_deliveries'][key];row=next(r for r in project['external_steps'].values() if r.get('candidate_id')==selected['candidate_id']);require_delivery_review(project,row)
            binding=row['target_profile']['workflow_binding'];old=next(n for n in run['plan']['nodes'] if n['id']==binding['node_id'])
            if old['unit']!='host_compress':raise ValueError('原交付不是压缩节点。')
            export=next(n for n in run['plan']['nodes'] if n['id']==old['depends_on'][0])
            batch=1+sum(e.get('kind')=='delivery_optimization' for e in run['events']);base=key+'-opt'+str(batch)
            compress=dict(id=base+'-compress',unit='host_compress',project_id=pid,deliverable_id=key,depends_on=[export['id']],parameters=dict(attempt=1))
            final=dict(id=base+'-final',unit='host_review',project_id=pid,deliverable_id=key,depends_on=[compress['id']],parameters=dict(attempt=1))
            run['nodes'][old['id']]['status']='superseded'
            for n in run['plan']['nodes']:
                if n['unit']=='host_review' and old['id'] in n['depends_on']:run['nodes'][n['id']]['status']='superseded'
            run['plan']['nodes'].extend([compress,final]);run['nodes'].update({compress['id']:dict(status='queued'),final['id']:dict(status='queued')})
        run['plan']=_compile(run['plan'],pid);run['status']='awaiting_host'
        def clear(doc):
            for key in keys:
                old=doc['selected_deliveries'].pop(key);doc.setdefault('delivery_selection_history',[]).append(old)
                if doc.get('selected_delivery',{}).get('candidate_id')==old['candidate_id']:doc.pop('selected_delivery',None)
        app.store.change(pid,clear)
        run['events'].append(dict(at=time.time(),kind='delivery_optimization',request_id=value['request_id'],deliverable_ids=keys))
        save(app,run)
    return advance(app,pid)


def native_repair(app,pid,value):
    """Select a precise native repair for a diagnosed failed finishing branch."""
    from workflow_engine import save
    if not isinstance(value,dict) or set(value)-{'node_id','source_step_id','remove_boxes','remove_colors','smooth','finding','canvas_fit','donor_restore'} or not {'node_id','source_step_id','remove_boxes','finding'}<=set(value):raise ValueError('原生修整需要节点、已完成去AI底图、像素选区和观察。')
    with app.lock,execution_lock(app,pid):
        run=_load(app,pid);project=app.store.get(pid)
        if not run or run.get('control')!='resume' or run['input_digest']!=digest(input_binding(project)):raise ValueError('当前组合运行不可修改。')
        node=next((n for n in run['plan']['nodes'] if n['id']==value['node_id']),None)
        if not node or node['unit']!='host_artifact_refine' or run['nodes'][node['id']]['status']!='awaiting_host':raise ValueError('仅能为尚未领取的完成度返工节点选原生修法。')
        pending=project['external_steps'].get(_step_id(run,node))
        if pending and pending['status']!='queued':raise ValueError('原节点已领取，不能更换或重发。')
        source=project['external_steps'].get(value['source_step_id'],{})
        binding=source.get('target_profile',{}).get('workflow_binding',{})
        source_node=next((n for n in run['plan']['nodes'] if n['id']==binding.get('node_id')),None)
        if not source_node or binding.get('run_id')!=run['id'] or source_node['deliverable_id']!=node['deliverable_id'] or source_node['unit']!='host_artifact_refine' or run['nodes'][source_node['id']]['status']!='completed':raise ValueError('原生修整底图必须是本款真实完成的去AI候选。')
        if not isinstance(value['finding'],str) or not value['finding'].strip():raise ValueError('需具体观察，不能用处理成功代替。')
        from PIL import Image
        boxes=value['remove_boxes']
        with Image.open(source['files'][0]['file']) as im:w,h=im.size
        if not isinstance(boxes,list) or not 0<=len(boxes)<=16 or any(not isinstance(b,list) or len(b)!=4 or any(type(v) is not int for v in b) or not 0<=b[0]<b[2]<=w or not 0<=b[1]<b[3]<=h for b in boxes) or sum((b[2]-b[0])*(b[3]-b[1]) for b in boxes)>w*h*.25:raise ValueError('选区须在原生图内，总面积不超过25%；内容重绘使用图像工具。')
        smooth=value.get('smooth',[])
        clear=value.get('remove_colors',[])
        if not isinstance(smooth,list) or len(smooth)>8 or not isinstance(clear,list) or len(clear)>8 or not (smooth or boxes or clear or value.get('canvas_fit') or value.get('donor_restore')):raise ValueError('需要明确像素处理选区。')
        if value.get('canvas_fit'):
            if smooth or boxes or clear:raise ValueError('画布修整与颜色/滤波修法分开，不能混用。')
            from surface_refinement import validate_canvas_fit
            item=next(d for d in run['plan']['deliverables'] if d['id']==node['deliverable_id']);validate_canvas_fit(value['canvas_fit'],source,item['canvas'])
        if value.get('donor_restore'):
            if smooth or boxes or clear or value.get('canvas_fit'):raise ValueError('原图材质回填与其他原生修法分开，不能混用。')
            from original_material_transfer import validate
            item=next(d for d in run['plan']['deliverables'] if d['id']==node['deliverable_id']);validate(app.store,pid,project,item,source,value['donor_restore'])
        for spec in smooth+clear:
            if not isinstance(spec,dict) or set(spec)!={'box','rgb_min','rgb_max'}:raise ValueError('表面滤波需要像素box及明确RGB颜色范围。')
            b=spec['box']
            if not isinstance(b,list) or len(b)!=4 or any(type(v) is not int for v in b) or not 0<=b[0]<b[2]<=w or not 0<=b[1]<b[3]<=h:raise ValueError('滤波选区超出原图。')
            for key in ('rgb_min','rgb_max'):
                if not isinstance(spec[key],list) or len(spec[key])!=3 or any(type(v) is not int or not 0<=v<=255 for v in spec[key]):raise ValueError('RGB范围无效。')
            if any(a>b for a,b in zip(spec['rgb_min'],spec['rgb_max'])):raise ValueError('RGB范围上下界无效。')
        surface=copy.deepcopy(node.get('parameters',{}).get('surface_contract'))
        node.update(unit='host_mask',depends_on=[source_node['id']],parameters=dict(remove_boxes=copy.deepcopy(boxes),remove_colors=copy.deepcopy(clear),smooth=copy.deepcopy(smooth),finding=value['finding']))
        if surface:node['parameters']['surface_contract']=surface
        if value.get('canvas_fit'):node['parameters']['canvas_fit']=copy.deepcopy(value['canvas_fit'])
        if value.get('donor_restore'):node['parameters']['donor_restore']=copy.deepcopy(value['donor_restore'])
        run['nodes'][node['id']]=dict(status='queued',repair_feedback=value['finding'])
        run['plan']=_compile(run['plan'],pid)
        # The never-claimed provisional row has no request/receipt to discard.
        if pending:
            def replace(doc):
                old=doc['external_steps'][pending['id']]
                if old['status']!='queued' or old.get('claim_token'):raise ValueError('工序已领取，保留原执行。')
                del doc['external_steps'][pending['id']]
            app.store.change(pid,replace)
        run['events'].append(dict(at=time.time(),kind='native_repair_selected',node_id=node['id'],source_step=source['id'],finding=value['finding']))
        save(app,run)
    return advance(app,pid)


def _mask(app,run,node,item,project):
    import hashlib,io
    from PIL import Image,ImageDraw,ImageOps
    from asset_segmentation import apply_mask
    from external_steps import operate
    from creative_quality import verify_files
    parent=_previous(run,node,project);verify_files(parent['files'])
    if node['parameters'].get('canvas_fit'):
        from surface_refinement import fit_candidate
        return fit_candidate(app,run,node,item,project,parent)
    if node['parameters'].get('donor_restore'):
        from original_material_transfer import repair
        return repair(app,run,node,item,project,parent)
    with Image.open(parent['files'][0]['file']) as pic:original=pic.convert('RGBA')
    mask=Image.new('L',original.size,255);draw=ImageDraw.Draw(mask)
    for x0,y0,x1,y1 in node['parameters']['remove_boxes']:draw.rectangle((x0,y0,x1-1,y1-1),fill=0)
    output=apply_mask(original,mask)
    from asset_segmentation import dependencies
    cv,np=dependencies();pixels=np.asarray(output).copy();selected=np.asarray(mask)==0
    for spec in node['parameters'].get('remove_colors',[]):
        x0,y0,x1,y1=spec['box'];area=np.zeros(selected.shape,dtype=bool);area[y0:y1,x0:x1]=True
        chosen=area & (pixels[:,:,3]>0) & np.all(pixels[:,:,:3]>=np.array(spec['rgb_min']),axis=2) & np.all(pixels[:,:,:3]<=np.array(spec['rgb_max']),axis=2)
        pixels[:,:,3][chosen]=0;selected|=chosen
    output=Image.fromarray(pixels,'RGBA')
    if node['parameters'].get('smooth'):
        rgb=pixels[:,:,:3].copy();filtered=cv.bilateralFilter(rgb,7,55,4)
        for spec in node['parameters']['smooth']:
            x0,y0,x1,y1=spec['box'];area=np.zeros(selected.shape,dtype=bool);area[y0:y1,x0:x1]=True
            chosen=area & (pixels[:,:,3]>0) & np.all(rgb>=np.array(spec['rgb_min']),axis=2) & np.all(rgb<=np.array(spec['rgb_max']),axis=2)
            pixels[:,:,:3][chosen]=filtered[chosen];selected|=chosen
        output=Image.fromarray(pixels,'RGBA')
    # Prove every unselected RGBA pixel is preserved, including transparent RGB.
    if not np.array_equal(np.asarray(output)[~selected],np.asarray(original)[~selected]):raise ValueError('选区外像素变化，停止原生修整。')
    row=_create_external(app,run,node,item,project)
    claim=operate(app.store,project['id'],'claim',row['id'],owner='native-mask',scene_id=row['id'],session_id=run['id'])
    folder=app.root/'workflow-results'/run['id']/node['id'];folder.mkdir(parents=True,exist_ok=True)
    output.save(folder/'master.png');small=Image.new('RGBA',tuple(item['display_size']));view=ImageOps.contain(output,small.size);small.paste(view,((small.width-view.width)//2,(small.height-view.height)//2));small.save(folder/'display.png')
    files=[dict(path=str(f.resolve()),sha256=hashlib.sha256(f.read_bytes()).hexdigest(),format='png') for f in (folder/'master.png',folder/'display.png')]
    receipt=dict(application='asset_segmentation.apply_mask + OpenCV.bilateralFilter',version='existing-native-adapters',implementation_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),operation_id=row['id'],source_sha256=parent['files'][0]['sha256'],remove_boxes=node['parameters']['remove_boxes'],remove_colors=node['parameters'].get('remove_colors',[]),smooth=node['parameters'].get('smooth',[]),selected_pixels=int(selected.sum()),changed_pixels=int(np.any(np.asarray(output)!=np.asarray(original),axis=2).sum()),outside_rgba_unchanged=True,model_calls=0)
    return operate(app.store,project['id'],'submit',row['id'],claim_token=claim['claim_token'],files=files,tool_receipt=receipt)


def verify_compression(parent,row):
    if row.get('target_profile',{}).get('media')=='title_animation':
        from sequence_composition import verify
        return verify(parent,row)
    from compression_pipeline import rgba,digest as file_digest
    from creative_quality import verify_files
    verify_files(parent['files']);verify_files(row['files'])
    proofs=row.get('tool_receipt',{}).get('compression_proofs',[])
    if len(parent['files'])!=len(row['files']) or len(proofs)!=len(row['files']):raise ValueError('压缩工序缺少逐文件无损证明。')
    for original,result,proof in zip(parent['files'],row['files'],proofs):
        before=Path(original['file']).read_bytes();after=Path(result['file']).read_bytes()
        if len(after)>len(before) or rgba(before)!=rgba(after) or not proof.get('lossless') or proof.get('before_sha256')!=file_digest(before) or proof.get('after_sha256')!=file_digest(after):raise ValueError('真实压缩文件未满足像素、ICC、尺寸与不增大条件。')


def _compress(app,run,node,item,project,claimed=None):
    """Execute the existing lossless encoder; never simulate a compression node."""
    import hashlib
    from compression_pipeline import optimize_png
    from external_steps import operate
    parent=_previous(run,node,project)
    if not parent:raise ValueError('压缩缺少本款导出文件。')
    if node.get('parameters',{}).get('sequence'):
        from sequence_composition import compress
        return compress(app,run,node,item,project,parent)
    row=claimed or _create_external(app,run,node,item,project)
    claim=claimed or operate(app.store,project['id'],'claim',row['id'],owner='native-lossless',scene_id=row['id'],session_id=run['id'])
    folder=app.root/'workflow-results'/run['id']/node['id'];folder.mkdir(parents=True,exist_ok=True)
    files=[];proofs=[]
    from creative_quality import verify_files
    verify_files(parent['files'])
    for index,f in enumerate(parent['files']):
        if Path(f['file']).suffix.lower()!='.png':raise ValueError('当前无损适配器需要PNG；不静默丢失帧或更换格式。')
        data,proof=optimize_png(Path(f['file']).read_bytes())
        if not proof['lossless'] or len(data)>proof['before_bytes']:raise ValueError('无损或不增大条件未满足。')
        path=folder/(str(index)+'.png')
        temporary=path.with_suffix('.tmp')
        temporary.write_bytes(data)
        temporary.replace(path)
        files.append(dict(path=str(path.resolve()),sha256=hashlib.sha256(data).hexdigest(),format='png'));proofs.append(proof)
    receipt=dict(application='compression_pipeline.optimize_png',version='existing-native-adapter',
                 implementation_sha256=hashlib.sha256(__import__('code_assets').code_asset('compression_pipeline.py').read_bytes()).hexdigest(),
                 operation_id=row['id'],compression_proofs=proofs)
    return operate(app.store,project['id'],'submit',row['id'],claim_token=claim['claim_token'],files=files,tool_receipt=receipt)


def snapshot(app,pid,run_id=None):
    run=_load(app,pid,run_id)
    if not run:return dict(status='not_started',next_actions=[])
    project=app.store.get(pid);actions=[]
    from creative_quality import require_delivery_review,require_visual_review
    from composed_image_route import TOOL, queued_status
    valid=run['input_digest']==digest(input_binding(project))
    for node in run['plan']['nodes']:
        state=run['nodes'][node['id']]
        if state['status'] in ('awaiting_host','awaiting_review','needs_evidence','needs_reconciliation','animation_rework','failed'):
            step_id = state.get('source_step')
            action = dict(node_id=node['id'],unit=node['unit'],deliverable_id=node['deliverable_id'],
                          step_id=step_id,status=state['status'],parameters=copy.deepcopy(node['parameters']))
            row = project.get('external_steps', {}).get(step_id, {})
            if configured_image_step(project, row):
                action.update(target_tool=TOOL, step_status=row['status'],
                              scene_id=row.get('scene_id') or configured_image_scene(project,row),
                              reference_sha256=row['target_profile']['reference_sha256'])
                marker = row.get('configured_dispatch', {})
                if marker:
                    receipt = queued_status(app.store, pid, dict(status='queued', step_id=step_id,
                                           request_id=marker['request_id']), step=row)
                    action['dispatch_receipt'] = receipt
                    if receipt['status'] == 'needs_reconciliation':
                        action.update(status='needs_reconciliation', step_status='needs_reconciliation')
            actions.append(action)
        if node['unit']=='host_review' and state['status']=='completed':
            row=project.get('external_steps',{}).get(state.get('source_step'),{})
            revision=project.get('surface_revisions',{}).get(node['deliverable_id'])
            if revision and row.get('target_profile',{}).get('surface_contract',{}).get('id')!=revision['id']:
                # The old source chain is retained as provenance for the new
                # rework. Its withdrawn approval is not the new final gate.
                continue
            try:(require_visual_review if (row.get('quality_contract') or {}).get('stage')=='keyframe' else require_delivery_review)(project,row)
            except (ValueError,KeyError):valid=False
    status=run['status'] if valid else 'review_invalidated'
    view_nodes=copy.deepcopy(run['nodes'])
    for action in actions:
        if action.get('dispatch_receipt', {}).get('status') == 'needs_reconciliation':
            view_nodes[action['node_id']]['status'] = 'needs_reconciliation'
            if status == 'awaiting_host':
                status = 'needs_reconciliation'
    from workbench_graph_canvas import node_states
    canvas_states={d['id']:node_states(project,d['id']) for d in run['plan']['deliverables'] if
                   d.get('editable_canvas') or d.get('local_only')}
    for node in run['plan']['nodes']:
        if node['unit'] in CANVAS_UNITS:
            view_nodes[node['id']]=canvas_states[node['deliverable_id']][node['unit']]
    local_done=all(canvas_states[d['id']]['canvas_export']['status']=='completed'
                   for d in run['plan']['deliverables'] if d.get('local_only'))
    only_local=all(item.get('local_only') for item in run['plan']['deliverables'])
    if valid and run.get('control')=='resume' and only_local:
        status='local_exported' if local_done else 'awaiting_canvas'
    elif status=='completed' and not local_done:
        status='awaiting_canvas'
    if run['input_digest']!=digest(input_binding(project)):status='stale';actions=[]
    if run.get('control')!='resume':actions=[]
    host_calls=sum(int(s.get('prompt_execution',{}).get('status')=='tool_input_reported')+sum(v.get('status')=='tool_input_reported' for v in s.get('asset_prompt_executions',{}).values()) for s in project.get('external_steps',{}).values() if s.get('status')=='returned' and s.get('target_profile',{}).get('workflow_binding',{}).get('run_id')==run['id'])
    return dict(id=run['id'],status=status,production_completed=status=='completed',plan=copy.deepcopy(run['plan']),
                nodes=view_nodes,next_actions=actions,events=copy.deepcopy(run.get('events',[])),
                selected_deliveries=copy.deepcopy(project.get('selected_deliveries',{})),human_accepted=False,
                model_calls=0,model_calls_scope='orchestrator_only',host_tool_invocations_recorded=host_calls,
                verification='host_reports_with_verified_files_not_independent_aesthetic_judgment')
