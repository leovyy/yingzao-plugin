"""Durable prompt-optimization -> image stages for direct cut/repair jobs."""
import copy
from pathlib import Path
from execution_backend import digest
from errors import ProviderError
from open_source_jobs import sha


def _models(execution):
    return {key:row.get('model') or ('当前宿主'+key+'（型号未公开）') for key,row in execution.get('host',{}).get('models',{}).items()}


def submit(bridge,run,payload,key):
    from prompt_engine import context,optimization_prompt
    from prompt_skills import bundle
    from robot import safe_text as text
    text(payload['prompt'],24000,'补图说明')
    jobs=bridge.broker.list(run['id'])
    old=next((j for j in reversed(jobs) if j['payload'].get('prompt_request_key')==key),None)
    if old:return old
    if any(j['status'] in ('pending','claimed','dispatched','uncertain') for j in jobs):
        raise ValueError('原执行仍有待处理或未知作业，请先处理原请求；不并行提交另一补图。')
    bridge._idle_action(run['id'],local_retry_of=payload.get('retry_of'))
    counted=[j for j in jobs if not (j['status']=='failed' and j.get('failure',{}).get('outcome')=='not_sent')]
    execution=run['execution']
    if len(counted)+2>execution['max_model_calls'] or sum(j['kind']=='image' for j in counted)>=execution['max_image_calls']:
        raise ProviderError('剩余额度不足以完成提示词优化与补图；未提交新模型作业。',code='project_budget',stage='image',outcome='not_sent')
    target=context(dict(execution_backend='host_session',models=_models(execution)),payload['size'],
        [dict(roles=row.get('roles',[row.get('role','reference')]),sha256=row.get('sha256')) for row in payload.get('images',[])])
    task=dict(spec={'prompt':payload['prompt'],'size':payload['size'],'prompt_skill':bundle('smart'),
                    'has_reference':bool(payload.get('images')),'reference_role':'description'},prompt_engine_context=target)
    draft=dict(payload=copy.deepcopy(payload),context=target,key=key,host_id=execution.get('host',{}).get('id'))
    request=dict(prompt=optimization_prompt(task),purpose='prompt_optimization',prompt_request_key=key,prompt_engine_image=draft,retry_of=payload.get('retry_of'),
        expected_result={'text':'只返回适配本轮目标模型的绘图说明，完整保留原生尺寸、图集、修补范围和保护约束。'})
    # Bindings remain top-level so request/retry lookup retains its original identity.
    for name in ('cutgen_binding','cutgen_batch_binding'): 
        if name in payload:request[name]=copy.deepcopy(payload[name])
    return bridge.broker.submit(execution,run['id'],run['project_id'],'text',request,idempotency_key=key+':prompt')


def _validate_inputs(bridge,payload):
    from collaboration_actions import session
    single=payload.get('cutgen_binding');batch=payload.get('cutgen_batch_binding')
    binding=single or batch
    if not binding:raise ValueError('优化请求缺少原补图绑定，未派发生图。')
    cut=session(bridge,binding['session_id']);doc=cut.read();cut.check_source();rows={row['id']:row for row in doc['regions']}
    if single:
        row=rows.get(single['asset_id'])
        if not row or row.get('output',{}).get('sha256')!=single['base_sha256'] or sha(cut.folder/single['mask_file'])!=single['mask_sha256']:
            raise ValueError('提示词优化期间素材或修补蒙版已变更，未派发生图。')
    else:
        if doc['revision']!=batch['expected_revision'] or doc['source_sha256']!=batch['source_sha256']:raise ValueError('提示词优化期间切图会话已变更，未派发生图。')
        for item in batch['items']:
            row=rows.get(item['slice_id'])
            if not row or row.get('output',{}).get('sha256')!=item['base_sha256'] or row.get('spec_digest')!=item['spec_digest'] or sha(cut.folder/item['mask_file'])!=item['mask_sha256']:
                raise ValueError('提示词优化期间批次素材或蒙版已变更，未派发生图。')
    for row in payload.get('images',[]):
        path=Path(row['path']).resolve(strict=True)
        if not path.is_relative_to(bridge.broker.root/'images') or sha(path)!=row['sha256']:raise ValueError('原宿主输入图指纹变化，未派发生图。')


def after_optimization(bridge,job,saved):
    from prompt_engine import record_optimization,record_execution
    from prompt_quality import image_prompt
    from prompt_skills import bundle
    draft=job['payload'].get('prompt_engine_image')
    if job['kind']!='text' or not draft:return None
    existing=next((j for j in bridge.broker.list(job['run_id']) if j['payload'].get('optimized_from_job')==job['id']),None)
    if existing:
        _mark_derived(bridge,job,existing)
        return existing
    run=bridge._get_run(job['run_id']);payload=copy.deepcopy(draft['payload']);_validate_inputs(bridge,payload)
    if draft.get('host_id')!=run['execution'].get('host',{}).get('id') or draft['context']['image_model']!=_models(run['execution']).get('image'):
        raise ValueError('接管后的宿主或生图模型已改变；原优化回执保留，未自动派发另一模型。')
    task=dict(spec={'prompt':payload['prompt'],'size':payload['size'],'prompt_skill':bundle('smart'),
        'has_reference':bool(payload.get('images')),'reference_role':'description'},prompt_engine_context=copy.deepcopy(draft['context']))
    record_optimization(task,saved['result']['text']);compiled=image_prompt(task)
    if len(compiled)>32000:raise ValueError('优化后的完整补图要求超过限制；没有截断或派发生图。')
    payload.update(prompt=compiled,prompt_engine=record_execution(task,compiled),optimized_from_job=job['id'],prompt_request_key=draft['key'])
    image=bridge.broker.submit(run['execution'],run['id'],run['project_id'],'image',payload,idempotency_key=draft['key']+':image:'+digest(payload))
    if payload.get('retry_of'):
        from cutgen_batch import record_retry
        record_retry(bridge,run['id'],payload['retry_of'],image)
    _mark_derived(bridge,job,image)
    return image


def _mark_derived(bridge,job,image):
    with bridge.broker.connection() as db:
        current=bridge.broker.get(job['id']);current.update(materialized=True,derived_image_job_id=image['id'])
        if current.get('local_apply',{}).get('status')=='failed':current['local_apply'].update(status='completed',resolution='prompt_stage_continued')
        bridge.broker._save(db,current)


def retryable_unsubmitted(job):
    return bool(job.get('kind')=='text' and job.get('payload',{}).get('prompt_engine_image') and job.get('status')=='failed'
        and job.get('failure',{}).get('outcome')=='not_sent' and job.get('dispatched_at') is None and not job.get('result') and not job.get('result_digest'))
