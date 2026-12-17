"""Explicit terminal-not_sent cleanup. Never starts a worker or a model request."""
import copy,hashlib,json,os,time
from pathlib import Path
from production_store import identifier,execution_owner_alive,_process_state
from open_source_jobs import sha,write

def evidence(bridge,run,job_id,*,require_paused=True,allow_current_worker=False):
    pid=run['project_id'];project=bridge.store.get(pid);jobs=bridge.broker.list(run['id'])
    if run.get('owner_connection')!=bridge.connection_id:raise ValueError('先显式接管原执行，不能结清另一连接。')
    worker=bridge.workers.get(run['id'])
    if worker and worker.is_alive() and not (allow_current_worker and worker is __import__('threading').current_thread()):raise ValueError('原执行仍有工作器，未结清。')
    if require_paused and not project.get('pause_requested'):raise ValueError('先暂停原项目，再结清确认未派发的步骤。')
    if project.get('execution_context',{}).get('run_id')!=run['id']:raise ValueError('项目已绑定另一执行，未结清。')
    if any(s['status']=='uncertain' and not s.get('resolved') for s in project['runs']):raise ValueError('项目仍有未知步骤，未结清。')
    if any(j['status'] in ('pending','claimed','dispatched','uncertain') for j in jobs):raise ValueError('原执行仍有未核对模型作业，未结清。')
    job=next((j for j in jobs if j['id']==job_id),None)
    if not job or job['project_id']!=pid or job['session_id']!=bridge.session_id:raise ValueError('原作业不属于当前已接管执行。')
    if job['kind']!='image' or job['status']!='failed' or job.get('failure',{}).get('outcome')!='not_sent' or job.get('dispatched_at') is not None or job.get('result') or job.get('result_digest') or job.get('materialized'):raise ValueError('必须有原作业已确认未派发且无原返的持久证据。')
    binding=job.get('payload',{}).get('binding',{});step=next((s for s in project['runs'] if s['id']==binding.get('step_id')),None)
    if not step or binding.get('project_id')!=pid or binding.get('call_index') not in (0,1) or binding.get('artifact_index')!=0 or binding.get('version_id') is not None or binding.get('artifact_id') is not None or step['stage']!='generating' or not step.get('task_id') or any(binding.get(k)!=step.get(k) for k in ('stage','asset_id','task_id','input_revision','asset_revision')):raise ValueError('原作业与步骤绑定不完整，未结清。')
    settled=step['status']=='failed' and step.get('result',{}).get('outcome')=='not_sent' and step.get('result',{}).get('host_job_id')==job_id
    if not settled and (step['status']!='running' or step.get('result')):raise ValueError('步骤不是无结果的原生图遗留步骤。')
    running=[s for s in project['runs'] if s['status']=='running']
    if any(s['id']!=step['id'] for s in running):raise ValueError('另有执行中步骤，未结清。')
    if any(v.get('run_id')==step['id'] for a in project['assets'] for v in a.get('versions',[])) or any(v.get('run_id')==step['id'] for v in project.get('design_versions',[])):raise ValueError('该步骤已有素材版本，保留产物并等待核对。')
    for asset in project['assets']:
        if any(v.get('run_id')==step['id'] for key in ('model_outputs','vfx_outputs') for v in asset.get(key,[])):raise ValueError('该步骤已有其他交付产物，未结清。')
    taskfile=(bridge.data_root/identifier(step['task_id'])/'task.json').resolve(strict=True)
    if taskfile.parent.parent!=bridge.data_root:raise ValueError('任务文件超出原执行目录。')
    task=json.loads(taskfile.read_text(encoding='utf-8'));calls=task.get('calls',[]);index=binding['call_index']
    if index==1:
        prior=[j for j in jobs if j['payload'].get('binding',{}).get('step_id')==step['id'] and j['id']!=job_id]
        if (len(prior)!=1 or prior[0]['kind']!='text' or prior[0]['status']!='completed' or prior[0]['payload'].get('purpose')!='prompt_optimization'
                or prior[0]['payload']['binding'].get('call_index')!=0 or not prior[0].get('result',{}).get('text')
                or prior[0]['result']['text'].strip()!=task.get('expanded_direction','').strip()
                or any(prior[0]['payload']['binding'].get(k)!=binding.get(k) for k in ('project_id','step_id','task_id','asset_id','input_revision','asset_revision'))
                or not calls or calls[0].get('kind')!='text' or calls[0].get('status')!='returned'):
            raise ValueError('前置提示词优化回执与原任务不匹配，未结清。')
    if task.get('id')!=step['task_id'] or task.get('status') not in ('running','failed','needs_resume') or any(task.get(k) for k in ('artifacts','local_edit_returns','live_preview','result','output','response','raw_returns')) or len(calls)!=index+1 or calls[index].get('kind')!='image' or calls[index].get('status') not in ('started','failed') or calls[index].get('result') or calls[index].get('usage') or calls[index].get('error',{}).get('outcome') not in (None,'not_sent'):raise ValueError('任务已有返回、产物或未知调用状态，未结清。')
    associated=task.get('project',{})
    if associated and (associated.get('project_id',associated.get('id'))!=pid or associated.get('asset_id')!=step['asset_id']):raise ValueError('原任务所属素材不匹配。')
    allowed={'task.json'};reference=task.get('reference')
    if reference:
        if not isinstance(reference,dict) or not reference.get('sha256'):raise ValueError('输入参考图缺少指纹，未结清。')
        file=taskfile.parent/'reference.png'
        if not file.is_file() or sha(file)!=reference['sha256']:raise ValueError('原输入参考图指纹改变，未结清。')
        image=next((i for i in job['payload'].get('images',[]) if i.get('sha256')==reference['sha256']),None)
        if not image:raise ValueError('输入参考图未绑定到原宿主作业。')
        saved=Path(image['path']).resolve(strict=True)
        if not saved.is_relative_to(bridge.broker.root/'images') or sha(saved)!=reference['sha256']:raise ValueError('原宿主输入文件指纹改变，未结清。')
        allowed.add('reference.png')
    for reference in task.get('references',[]):
        relative=reference.get('file') if isinstance(reference,dict) else None
        if not relative or not reference.get('sha256'):raise ValueError('多图参考缺少明确文件与指纹。')
        file=(taskfile.parent/relative).resolve(strict=True)
        if not file.is_relative_to(taskfile.parent) or sha(file)!=reference['sha256']:raise ValueError('原多图参考改变，未结清。')
        allowed.add(file.relative_to(taskfile.parent).as_posix())
    allowed_dirs={str(parent).replace('\\','/') for name in allowed for parent in Path(name).parents if str(parent)!='.'}
    for file in taskfile.parent.rglob('*'):
        relative=file.relative_to(taskfile.parent).as_posix()
        if not file.resolve().is_relative_to(taskfile.parent) or file.is_file() and relative not in allowed or file.is_dir() and relative not in allowed_dirs:raise ValueError('任务目录有未登记文件，保留原物等待核对：'+file.name)
    lease=bridge.store.execution_lease(pid)
    if lease:
        if lease['owner']!=run['id'] or lease['backend']!='host_session' or lease['status']!='active':raise ValueError('租约属于另一执行或仍待核对，未结清。')
        alive=execution_owner_alive(lease);identity=lease.get('owner_identity') or {};current=identity.get('pid')==os.getpid() and identity.get('started')==_process_state(os.getpid())[1]
        if alive is None or alive and not current:raise ValueError('旧租约仍有执行者或无法确认结束，未结清。')
        if alive is False and not run.get('adoptions'):raise ValueError('旧执行已结束，但当前连接尚未显式接管。')
    with bridge.broker.connection() as db:other=db.execute('SELECT run_id FROM host_project_leases WHERE project_id=?',(pid,)).fetchone()
    if other and other[0]!=run['id']:raise ValueError('宿主项目归属已切换，未结清。')
    return dict(project=project,job=job,step=step,task=task,taskfile=taskfile,lease=lease,already_settled=settled,call_index=index)

def settle(bridge,run_id,job_id,dry_run=False):
    bridge._require_session()
    if type(dry_run) is not bool:raise ValueError('dry_run 必须为布尔值。')
    with bridge.guard:
        run=bridge._get_run(run_id);info=evidence(bridge,run,job_id);step=info['step'];task=info['task'];taskfile=info['taskfile'];pid=run['project_id']
        receipt=dict(run_id=run_id,project_id=pid,job_id=job_id,step_id=step['id'],task_id=task['id'],model_calls=0,worker_started=False,broker_unchanged=True,accepted=False)
        previous=run.get('not_sent_settlements',{}).get(job_id)
        if info['already_settled'] and previous and task.get('status')=='failed':return dict(previous,status='already_settled',idempotent=True)
        if dry_run:return dict(receipt,status='ready_to_settle',dry_run=True,changes=['end original step as not_sent','close original task call','release only own idle lease','keep project paused'])
        # Acquire only this run's already-proven idle lease; never steal another owner.
        bridge.store.acquire_execution(pid,run_id,'host_session',sticky=True)
        with bridge.store.execution_scope(run_id):
            latest=evidence(bridge,run,job_id)
            # Durable proof precedes both local state updates; retry is idempotent.
            if not latest['already_settled']:
                bridge.store.finish(pid,step['id'],error='宿主确认此步骤未发送；保持暂停，不重试。',extra={'host_job_id':job_id,'outcome':'not_sent'})
            task=json.loads(taskfile.read_text(encoding='utf-8'));index=latest['call_index']
            task.setdefault('local_recoveries',[]).append(dict(kind='host_not_sent',job_id=job_id,step_id=step['id'],original_status=task.get('status'),original_call_status=task['calls'][index]['status'],model_calls=0,at=time.time()))
            task['calls'][index].update(status='failed',error=dict(code='host_job',stage='image',outcome='not_sent',message='原宿主已确认未发送；未重试、未派发。'))
            task.update(status='failed',automatic_stop_reason='原宿主确认未派发，已安全结清；项目保持暂停。');write(taskfile,task)
        run['status']='paused';receipt.update(status='settled',idempotent=False,at=time.time());run.setdefault('not_sent_settlements',{})[job_id]=receipt;bridge._save_run(run)
        with bridge.broker.connection() as db:db.execute("UPDATE host_project_leases SET status='paused' WHERE project_id=? AND run_id=?",(pid,run_id))
        bridge.store.release_execution(pid,run_id,force=True)
        return receipt
