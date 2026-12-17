from code_assets import code_asset
"""Thin prospective runner over production generation/review/selection/stop.

Only fresh, pre-bound isolated projects are accepted. Historical Sampler output
is read by benchmark_replay, never reinterpreted as a production experiment.
"""
import copy,hashlib,json,time
from pathlib import Path
from production_engine import ProjectRunner,selected_version
from production_budget import ProjectBudget
from robot import Robot

CORE_FILES=('robot.py','production_engine.py','production_quality.py','production_benchmark.py','provider_extras.py','prompt_engine.py','prompt_quality.py')

def core_fingerprints():
    return {name:hashlib.sha256(code_asset(name).read_bytes()).hexdigest() for name in CORE_FILES}


def prepare(root,config,task_rows,reference_authorization):
    """Freeze all groups before execution, using independent production stores."""
    import uuid
    from production_store import ProductionStore
    from quality_benchmark import contract,bind,ARMS
    from benchmark_execution import public_configuration
    from creation_workflows import set_recipe
    root=Path(root).resolve()
    if root.exists():raise ValueError('必须使用全新实验目录，不覆盖历史实验。')
    if not reference_authorization:raise ValueError('须记录真实参考使用授权。')
    if not isinstance(task_rows,list) or not task_rows or len({r['id'] for r in task_rows})!=len(task_rows):raise ValueError('子任务编号必须非空且不重复。')
    frozen=[];public=public_configuration(config)
    for row in task_rows:
        spec=contract(**{k:row['contract'][k] for k in ('brief','references','canvas','image_model','image_tool','review_model','limits','criteria')})
        if (spec['image_model'],spec['review_model'],spec['image_tool'])!=(public['models']['image'],public['models']['vision'],public['image_tool']):raise ValueError('实际配置与共同契约不一致。')
        from output_size import normalize_size
        normalize_size(spec['canvas'])
        refs=[]
        for path in row.get('reference_paths',[]):
            source=Path(path).resolve(strict=True);raw=source.read_bytes()
            from region_edit import png_image
            png_image(raw)
            refs.append(dict(source=str(source),sha256=hashlib.sha256(raw).hexdigest(),bytes=raw))
        if [r['sha256'] for r in refs]!=spec['references']:raise ValueError('原始参考字节及顺序与契约不一致。')
        frozen.append((row,spec,refs))
    root.mkdir(parents=True);(root/'EXPERIMENT_ONLY').write_text('独立生产核心对照；不写实验偏好。','utf-8')
    store=ProductionStore(root/'data');entries=[]
    for row,spec,refs in frozen:
        for repeat in range(1,4):
            # Counterbalance group execution order, without changing group budgets.
            arms=ARMS[repeat-1:]+ARMS[:repeat-1]
            for arm in arms:
                p=store.create(spec['brief'],title=str(row['id'])+'-r'+str(repeat)+'-'+arm);pid=p['id']
                set_recipe(store,pid,'image');attachments=[]
                for index,ref in enumerate(refs):
                    relative='attachments/'+str(index)+'.png';path=store.file(pid,relative);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(ref['bytes'])
                    attachments.append(dict(id=uuid.uuid4().hex,file=relative,sha256=ref['sha256'],name=Path(ref['source']).name,roles=[row.get('reference_role','reference')]))
                store.change(pid,lambda p:p.update(attachments=attachments))
                store.add_asset(pid,dict(name=str(row['id']),prompt=spec['brief'],size=spec['canvas'],kind='illustration',requirements=spec['criteria'],
                    reference_ids=[r['id'] for r in attachments],transparent=row.get('transparent',False)))
                # No post-hoc changes to the caller-owned acceptance contract.
                bind(store,pid,spec,arm);entries.append(dict(task_id=row['id'],repeat=repeat,arm=arm,project_id=pid,contract_digest=spec['digest']))
    manifest=dict(schema=2,runner='ProjectRunner.run',configuration=public,core_sha256=core_fingerprints(),entries=entries,
        reference_authorization=reference_authorization,review_subject='agent',quality_thresholds_approved=False,
        baseline='B is one generic text-only organization followed by direct generation; no claim of a full generic agent loop',
        memory_policy='isolated empty memory; no preference writes')
    data=json.dumps(manifest,ensure_ascii=False,indent=2).encode();(root/'production-contract.json').write_bytes(data)
    (root/'production-contract.sha256').write_text(hashlib.sha256(data).hexdigest(),'ascii')
    return manifest


class ProductionBenchmark:
    def __init__(self,root,config,provider):
        from production_store import ProductionStore
        self.root=Path(root).resolve();self.config=copy.deepcopy(config);self.provider=provider
        if (self.root/'manifest-lock.json').exists() or (self.root/'blind/FROZEN.json').exists():raise ValueError('旧冻结实验不能换用新入口执行；请使用独立的新实验目录。')
        self.store=ProductionStore(self.root/'data')

    def run_one(self,pid):
        manifest=self.root/'production-contract.json'
        if not manifest.is_file() or hashlib.sha256(manifest.read_bytes()).hexdigest()!=(self.root/'production-contract.sha256').read_text().strip():raise ValueError('生产实验清单缺失或指纹变化。')
        document=json.loads(manifest.read_bytes())
        if document['core_sha256']!=core_fingerprints():raise ValueError('生产核心与执行前冻结版本不同，不能混入同一实验。')
        if not any(e['project_id']==pid for e in document['entries']):raise ValueError('任务不属于冻结生产实验。')
        from benchmark_execution import public_configuration
        if document['configuration']!=public_configuration(self.config):raise ValueError('执行配置与冻结清单不一致。')
        calls=[];responses=[]
        previous=getattr(self.provider,'benchmark_request_observer',None)
        previous_response=getattr(self.provider,'benchmark_response_observer',None)
        def request(path,payload):
            # HTTP auth is never part of payload. Do not duplicate embedded images.
            body=json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()
            calls.append(dict(path=path,payload_sha256=hashlib.sha256(body).hexdigest(),model=payload.get('model'),
                prompt=payload.get('prompt'),size=payload.get('size'),at=time.time()))
            if callable(previous):previous(path,payload)
        def response(path,payload):
            responses.append(dict(path=path,id=payload.get('id'),usage=payload.get('usage'),at=time.time()))
            if callable(previous_response):previous_response(path,payload)
        self.provider.benchmark_request_observer=request;self.provider.benchmark_response_observer=response
        try:return self._run_bound(pid,calls,responses)
        finally:
            self.provider.benchmark_request_observer=previous;self.provider.benchmark_response_observer=previous_response

    def _run_bound(self,pid,calls,responses):
        project=self.store.get(pid);binding=project.get('quality_benchmark',{});contract=binding.get('contract',{});arm=binding.get('arm')
        if arm not in ('direct','agent','optimized') or not contract:raise ValueError('必须执行前绑定共同契约和真实分组。')
        if project['requirement']!=contract['brief'] or [r['sha256'] for r in project['attachments']]!=contract['references']:raise ValueError('原始需求或参考顺序已经变化。')
        if contract['image_model']!=self.config['models']['image'] or contract['review_model']!=self.config['models']['vision']:raise ValueError('当前模型与契约不一致。')
        if contract['image_tool']!='images.generations/edits':raise ValueError('此入口仅适用于已实现的黑盒图片API；白盒作业须独立契约，不混组。')
        for ref in project['attachments']:
            if hashlib.sha256(self.store.file(pid,ref['file']).read_bytes()).hexdigest()!=ref['sha256']:raise ValueError('原始参考字节发生变化。')
        if len(project['assets'])!=1 or project['runs'] or project.get('connected_image_jobs') or any(a['versions'] for a in project['assets']) or ProjectBudget(self.store,pid).snapshot()['calls']:
            raise ValueError('新实验只接受未执行的独立单张子任务；中断结果须核对，不能自动重跑。')
        aid=project['assets'][0]['id'];settings=copy.deepcopy(project['settings'])
        settings.update(mode='live',make_design=False,design_only=False,review=arm=='optimized',
            reworks=min(5,contract['limits']['max_images']-1) if arm=='optimized' else 0,
            prompt_mode='compiled' if arm=='optimized' else 'original',organize_prompt=arm=='optimized',
            search_enabled=False,auto_tools=False,process_transparency=False,image_backend='api')
        self.store.change(pid,lambda p:p.update(settings=settings))
        root=self.root/'execution'/pid;root.mkdir(parents=True,exist_ok=False)
        identity=dict(schema=2,arm=arm,contract_digest=contract['digest'],runner='ProjectRunner.run',
            core_sha256={name:hashlib.sha256(code_asset(name).read_bytes()).hexdigest() for name in ('robot.py','production_engine.py','production_quality.py')},started_at=time.time(),
            local_processing='common_declared_contract_only',quality_thresholds_approved=False)
        (root/'binding.json').write_text(json.dumps(identity,ensure_ascii=False,indent=2),'utf-8')
        robot=Robot(self.root/'data',provider=self.provider,config=self.config,recover=False)
        runner=ProjectRunner(self.store,robot)
        try:
            self._baseline(pid,arm,contract)
            runner.run(pid,aid)
            latest=self.store.get(pid);asset=self.store.asset(latest,aid);selected=selected_version(asset)
            if not selected:raise ValueError('生产核心没有保存可供观察的实际候选。')
            budget=ProjectBudget(self.store,pid).snapshot()
            incomplete=bool(budget['unknown_outcomes'] or budget['reserved'] or any(r['status'] in ('running','uncertain','failed') for r in latest['runs']))
            images=[r for r in calls if r['path'].startswith('images/')]
            from painting_baseline import apply as apply_painting_baseline
            expected_direct=apply_painting_baseline(contract['brief'])
            outgoing_verified=bool(images) and (arm!='direct' or len(images)==1 and images[0]['prompt']==expected_direct)
            result=dict(identity,finished_at=time.time(),selected_version_id=selected['id'],versions=asset['versions'],
                runs=latest['runs'],budget=budget,status='needs_attention' if incomplete or not outgoing_verified else 'collected',
                actual_requests=calls,actual_responses=responses,outgoing_verified=outgoing_verified,human_accepted=False)
        except Exception as exc:
            result=dict(identity,finished_at=time.time(),status='needs_attention',actual_requests=calls,actual_responses=responses,
                failure=dict(type=type(exc).__name__,code=getattr(exc,'code',None),outcome=getattr(exc,'outcome','unknown')),budget=ProjectBudget(self.store,pid).snapshot())
            (root/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8');raise
        result['wall_seconds']=result['finished_at']-identity['started_at']
        (root/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')
        return result

    def _baseline(self,pid,arm,contract):
        if arm=='agent':
            # A frozen generic text-only baseline, not a second optimization
            # loop pretending to be production. Its one call uses the same ledger.
            from budgeted_executor import BudgetedApiExecutor
            from benchmark_execution import AGENT_INSTRUCTION
            from production_engine import response_text
            executor=BudgetedApiExecutor(self.provider,self.store,pid)
            result=executor.call('responses',dict(model=self.config['models']['text'],store=False,max_output_tokens=4000,
                input=AGENT_INSTRUCTION+'\n'+contract['brief']+'\n必须满足：'+'；'.join(contract['criteria'])))
            prompt=response_text(result)
            if not prompt.strip():raise ValueError('基线文字整理没有返回真实提示词；不继续生图。')
            self.store.change(pid,lambda p:p['assets'][0].update(prompt=prompt))
