"""Evidence export for equal-budget direct/agent/optimized comparisons.

This reads real projects and call reservations. It never generates mock scores,
changes model settings, dispatches images, or treats model advice as preference.
"""
import hashlib
import json
from decimal import Decimal

from production_budget import ProjectBudget
from production_engine import selected_version
from production_quality import get_set_review
from delivery_validation import inspect_asset,agent_approved

ARMS=('direct','agent','optimized')


def contract(*,brief,references,canvas,image_model,image_tool,review_model,limits,criteria):
    if any(not isinstance(v,str) or not v.strip() for v in (brief,canvas,image_model,image_tool,review_model)):
        raise ValueError('对照实验须明确原始需求、画布、实际生图模型/工具和复核模型。')
    if not isinstance(references,list) or any(not isinstance(v,str) or len(v)!=64 for v in references):raise ValueError('参考须为原始文件SHA-256。')
    if not isinstance(criteria,list) or not criteria or any(not isinstance(v,str) or not v.strip() for v in criteria):raise ValueError('对照实验须保存共同验收要求。')
    if not isinstance(limits,dict) or set(limits)!={'max_calls','max_images','max_text_calls','max_usd'}:raise ValueError('须明确图片、总调用、文字/视觉及金额预算。')
    for key in ('max_calls','max_images','max_text_calls'):
        if type(limits[key]) is not int or limits[key]<1:raise ValueError('对照实验调用额度须为正整数。')
    if limits['max_usd'] is not None and (not Decimal(str(limits['max_usd'])).is_finite() or Decimal(str(limits['max_usd']))<=0):raise ValueError('金额预算须为正数或未知。')
    value={'schema':1,'brief':brief,'references':references,'canvas':canvas,'image_model':image_model,
           'image_tool':image_tool,'review_model':review_model,'limits':limits,'criteria':criteria}
    value['digest']=hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return value


def bind(store,pid,spec,arm):
    if arm not in ARMS:raise ValueError('实验分组须为direct、agent或optimized。')
    spec=contract(**{key:spec[key] for key in ('brief','references','canvas','image_model','image_tool','review_model','limits','criteria')})
    project=store.get(pid)
    if project['runs'] or project.get('connected_image_jobs') or any(a['versions'] for a in project['assets']):raise ValueError('实验必须在实际执行前绑定，不能回填预算基线。')
    if project['requirement']!=spec['brief']:raise ValueError('实验原始需求不一致。')
    if [a['sha256'] for a in project['attachments']]!=spec['references']:raise ValueError('实验原始参考不一致。')
    budget=ProjectBudget(store,pid)
    if budget.snapshot()['calls']:raise ValueError('实验开始前已有计费调用，不能忽略。')
    budget.configure(**spec['limits'])
    store.change(pid,lambda doc:doc.update(quality_benchmark={'arm':arm,'contract':spec}))


def report(store,project_ids,*,preference=None):
    if len(project_ids)!=3 or len(set(project_ids))!=3:raise ValueError('需要三个不同项目：直接生图、同预算Agent、映造优化。')
    arms={};digests=set()
    for pid in project_ids:
        project=store.get(pid);binding=project.get('quality_benchmark',{})
        if binding.get('arm') not in ARMS or binding['arm'] in arms:raise ValueError('实验分组缺失或重复。')
        spec=binding['contract'];digests.add(spec['digest']);budget=ProjectBudget(store,pid).snapshot()
        observations=[];identities=[];all_tasks={}
        for asset in project['assets']:
            checked=inspect_asset(store,project,asset);version=selected_version(asset)
            task=None
            if version and version.get('task_id'):
                path=store.root.parent/version['task_id']/'task.json'
                if path.is_file():task=json.loads(path.read_text(encoding='utf-8'))
            if task:
                all_tasks[task['id']]=task
            observations.append({'asset_id':asset['id'],'version_id':asset.get('current_version'),
                'sha256':checked.get('artifact_sha256'),'actual':checked.get('actual'),
                'technical_status':checked['technical_status'],'visual_status':checked['visual']['status'],
                'human_accepted':bool(checked.get('human',{}).get('accepted')),
                'agent_satisfied':agent_approved(project,asset,version,checked.get('artifact_sha256')),
                'agent_review_outcome':project.get('task_review',{}).get('outcome') if project.get('task_review',{}).get('status')=='agent_completed' else None})
        for run in project['runs']:
            if run.get('task_id') and run['task_id'] not in all_tasks:
                path=store.root.parent/run['task_id']/'task.json'
                if path.is_file():all_tasks[run['task_id']]=json.loads(path.read_text(encoding='utf-8'))
        for task in all_tasks.values():
            identity=task.get('execution',{}).get('host',task.get('host_identity',{}))
            identities.append({'image_model':task.get('models',{}).get('image'),
                'image_tool':identity.get('models',{}).get('image',{}).get('tool') or task.get('prompt_engine_context',{}).get('image_tool'),
                'review_model':task.get('models',{}).get('vision')})
        for job in project.get('connected_image_jobs',[]):
            if job['status'] not in ('prepared','not_sent'):
                identities.append({'image_model':job['model'],'image_tool':job['tool'],'review_model':job['model']})
        # Actual model identity must be auditable; missing tool IDs invalidate
        # fairness rather than guessing a model from a product name.
        identity_verified=bool(identities) and all(all(row.get(k)==spec[k] for k in ('image_model','image_tool','review_model')) for row in identities)
        accepted=sum(row['human_accepted'] for row in observations)
        agent_satisfied=sum(row['agent_satisfied'] for row in observations)
        intervals=[(row['started_at'],row['ended_at']) for row in project['runs'] if row.get('ended_at')]
        intervals.extend((job['dispatched_at'],job['completed_at']) for job in project.get('connected_image_jobs',[]) if job.get('completed_at'))
        wall=max((end for _,end in intervals),default=0)-min((start for start,_ in intervals),default=0) if intervals else None
        pending=any(row['status'] in ('reserved','unknown') for row in budget['records'])
        actual=budget['reported_actual_usd'] if all(row.get('actual_usd') is not None for row in budget['records']) and budget['records'] else None
        set_review=get_set_review(store,project)
        canvas=spec['canvas'];actual_canvas_ok=bool(observations) and all(canvas=='auto' or (row.get('actual') or {}).get('size')==list(map(int,canvas.split('x'))) for row in observations)
        unchanged_inputs=project['requirement']==spec['brief'] and [a['sha256'] for a in project['attachments']]==spec['references']
        arms[binding['arm']]={'project_id':pid,'calls':budget['calls'],'image_calls':budget['images'],
            'text_and_vision_calls':budget['text_calls'],'actual_usd':actual,'wall_seconds':wall,
            'accepted':accepted,'assets':observations,'pass_rate':accepted/len(observations) if observations else None,
            'cost_per_accepted':str(Decimal(actual)/accepted) if actual is not None and accepted else None,
            'accepted_subject':'human','agent_satisfied_count':agent_satisfied,
            'agent_satisfied_rate':agent_satisfied/len(observations) if observations else None,
            'cost_per_agent_satisfied':str(Decimal(actual)/agent_satisfied) if actual is not None and agent_satisfied else None,
            'set_consistency':set_review['quality_status'] if set_review else 'unreviewed',
            'identity_verified':identity_verified,'reported_identities':identities,'pending_or_unknown':pending,
            'canvas_verified':actual_canvas_ok,'original_inputs_unchanged':unchanged_inputs,
            'within_budget':budget['calls']<=spec['limits']['max_calls'] and budget['images']<=spec['limits']['max_images'] and budget['text_calls']<=spec['limits']['max_text_calls']}
    if len(digests)!=1:raise ValueError('三个项目的原始需求、参考、画布、模型、验收或预算不同，不能公平比较。')
    if preference is not None and (not isinstance(preference,dict) or preference.get('reviewer') not in ('human','agent') or preference.get('preferred') not in (*ARMS,'tie') or not preference.get('reason') or (preference.get('reviewer')=='agent' and not preference.get('review_id'))):
        raise ValueError('偏好结论须记录实际审查主体、原因；智能体审查另需锁定记录编号。')
    fair=all(row['identity_verified'] and row['canvas_verified'] and row['original_inputs_unchanged'] and row['within_budget'] and not row['pending_or_unknown'] for row in arms.values())
    return {'schema':1,'contract_digest':digests.pop(),'arms':arms,'fairness_verified':fair,
            'preference':preference,'quality_uplift_proven':False,
            'optimized_preferred_in_this_sample':bool(fair and preference and preference['preferred']=='optimized'),
            'quality_thresholds_approved':False,'review_subject':(preference or {}).get('reviewer'),
            'note':'智能体与人工判断分别记录；无预先批准的阈值不作效果归类，测试通过不证明产物提升。'}
