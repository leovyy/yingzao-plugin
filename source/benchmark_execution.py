"""Isolated, prospective A/B/C sampling using the existing API and prompt core.

No production entry points, credentials, defaults or human acceptance are changed.
Every external attempt is journaled before dispatch and is never replayed.
"""
import base64
import copy
import hashlib
import io
import json
from pathlib import Path
import random
import time
import uuid

from production_budget import ProjectBudget
from production_store import ProductionStore
from quality_benchmark import bind, contract, report


LIMITS = dict(max_calls=24, max_images=3, max_text_calls=21, max_usd=None)
ARMS = ('direct', 'agent', 'optimized')
AGENT_INSTRUCTION = ('按原始任务整理一份直接用于图片生成或编辑的提示词。保留全部硬要求、'
                     '参考身份、透明及像素边界，不增加内容，不更换模型。只返回提示词。')


def digest(value):
    return hashlib.sha256(value).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def load_configuration(path):
    from api_settings import load_api_settings
    from robot import Provider, configured_config
    values = load_api_settings(path)
    # No ambient credential, account login or alternate assistant service.
    if not values.get('OPENAI_API_KEY'):
        raise ValueError('现有图片 API 未保存可用凭据；未使用环境变量或其他服务替代。')
    if values.get('IMAGE_ROBOT_ASSISTANT_ENABLED') == '1':
        raise ValueError('当前契约只授权原图片 API；独立辅助服务已启用，须先明确实验路由。')
    if any(not values.get(k) for k in ('OPENAI_IMAGE_MODEL', 'OPENAI_TEXT_MODEL', 'OPENAI_VISION_MODEL')):
        raise ValueError('现有配置缺少实际图片/文字/看图模型标识，不能使用默认值冒充。')
    config = configured_config(values)
    if not config['live_available'] or not config['review_available'] or config['text_mode'] != 'responses':
        raise ValueError('现有 API 未完整配置图片与文字/看图能力；未发送。')
    if config.get('image_stream'):
        raise ValueError('当前采样器要求原配置为非流式，以持久保存原返回；未改配置。')
    return config, Provider(config, credential=values['OPENAI_API_KEY'], assistant_credential='')


def public_configuration(config):
    return dict(base_url=config['base_url'], models=copy.deepcopy(config['models']),
                image_tool='images.generations/edits', quality=config.get('quality', 'auto'),
                supported_quality=copy.deepcopy(config.get('supported_quality', [])),
                reasoning_effort=config.get('reasoning_effort', 'off'),
                image_stream=bool(config.get('image_stream')), text_mode=config['text_mode'],
                image_reserve=config.get('image_reserve'), text_reserve=config.get('text_reserve'),
                backend='configured_api', underlying_version='底层版本无法确认',
                seed='无法确认：当前图片适配器没有种子参数',
                hardware='服务端无法确认', workflow='服务内部无法确认')


def prepare(root, config, tasks, *, reference_authorization):
    root = Path(root).resolve()
    if root.exists():
        raise ValueError('实验目录必须全新；恢复使用原目录，不重新 prepare。')
    if len(tasks) != 10 or len({t['id'] for t in tasks}) != 10:
        raise ValueError('必须恰好十个逐张子任务。')
    if not reference_authorization:
        raise ValueError('需要记录参考使用授权。')
    public = public_configuration(config)
    # Validate and freeze all inputs before creating any project or binding.
    frozen = []
    for task in tasks:
        row = copy.deepcopy(task)
        refs = []
        for path in row.pop('reference_paths', []):
            p = Path(path).resolve(strict=True)
            data = p.read_bytes()
            from PIL import Image
            with Image.open(io.BytesIO(data)) as picture:
                if picture.format != 'PNG' or len(data) > 5 * 1024 * 1024:
                    raise ValueError('参考必须为不超过5MiB的PNG。')
            refs.append(dict(source=str(p), sha256=digest(data), bytes=len(data)))
        row['reference_files'] = refs
        row['contract'] = contract(brief=row['brief'], references=[r['sha256'] for r in refs],
                                   canvas='1024x1024', image_model=public['models']['image'],
                                   image_tool=public['image_tool'], review_model=public['models']['vision'],
                                   limits=copy.deepcopy(LIMITS), criteria=row['criteria'])
        frozen.append(row)
    root.mkdir(parents=True)
    (root / 'EXPERIMENT_ONLY').write_text('独立实验数据，禁止作为生产目录。', encoding='utf-8')
    store = ProductionStore(root / 'data')
    entries = []
    for task in frozen:
        for repeat in range(1, 4):
            for arm in ARMS:
                project = store.create(task['brief'], title=f"{task['id']}-r{repeat}-{arm}")
                pid = project['id']
                attachments = []
                for index, ref in enumerate(task['reference_files']):
                    relative = f'attachments/{index}.png'
                    target = store.file(pid, relative)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    data = Path(ref['source']).read_bytes()
                    if digest(data) != ref['sha256']:
                        raise ValueError('准备过程中参考变化。')
                    target.write_bytes(data)
                    attachments.append(dict(id=uuid.uuid4().hex, file=relative, sha256=ref['sha256'],
                                            name=Path(ref['source']).name, roles=[task.get('reference_role', 'reference')]))
                store.change(pid, lambda doc: doc.update(attachments=attachments))
                project = store.add_asset(pid, dict(name=task['id'], prompt=task['brief'],
                                                    kind='illustration', size='1024x1024',
                                                    transparent=bool(task.get('selection')),
                                                    requirements=task['criteria']))
                aid = project['assets'][0]['id']
                bind(store, pid, task['contract'], arm)
                entries.append(dict(task_id=task['id'], family=task['family'], repeat=repeat,
                                    arm=arm, project_id=pid, asset_id=aid))
    orders = (ARMS, ('agent','optimized','direct'), ('optimized','direct','agent'),
              ('direct','optimized','agent'), ('agent','direct','optimized'), ('optimized','agent','direct'))
    ordering = []
    for index, task in enumerate(frozen):
        for repeat in range(1,4):
            order = orders[(index * 3 + repeat - 1) % len(orders)]
            ordering.extend(next(e for e in entries if e['task_id']==task['id'] and
                                 e['repeat']==repeat and e['arm']==arm) for arm in order)
    manifest = dict(schema=1, created_at=time.time(), configuration=public, tasks=frozen,
                    entries=ordering, reference_authorization=reference_authorization,
                    criteria_decision='完整采集，不作阈值归类，最终由用户独立盲评',
                    memory_policy='隔离空记忆，不写实验偏好，不在线补案例',
                    strategy=dict(direct='原始brief一次直发，零文字/看图调用',
                                  agent=AGENT_INSTRUCTION,
                                  optimized='复用prompt_engine/prompt_quality及acceptance复核，原参考定向重做，最多三图'),
                    limits=LIMITS, production_data_modified=False)
    modules=('benchmark_execution.py','benchmark_tasks.py','robot.py','provider_extras.py',
             'provider_features.py','prompt_engine.py','prompt_quality.py','prompt_skills.py',
             'region_edit.py','acceptance.py','provider_config.py')
    manifest['source_sha256']={name:digest((Path(__file__).parent/name).read_bytes()) for name in modules}
    write(root / 'manifest.json', manifest)
    write(root / 'manifest-lock.json', dict(sha256=digest((root/'manifest.json').read_bytes())))
    return manifest


class PendingAttempt(RuntimeError):
    pass


class Sampler:
    def __init__(self, root, config, provider):
        self.root = Path(root).resolve()
        if not (self.root/'EXPERIMENT_ONLY').is_file():
            raise ValueError('缺少独立实验标记。')
        if digest((self.root/'manifest.json').read_bytes()) != read(self.root/'manifest-lock.json')['sha256']:
            raise ValueError('冻结的实验清单已变化。')
        self.manifest = read(self.root/'manifest.json')
        for name,expected in self.manifest['source_sha256'].items():
            if digest((Path(__file__).parent/name).read_bytes())!=expected:
                raise ValueError('实验执行源码变化，不能混入已冻结实验：'+name)
        if public_configuration(config) != self.manifest['configuration']:
            raise ValueError('原API配置已变化；不在同一实验中静默换配置。')
        self.config = config
        self.provider = provider
        self.store = ProductionStore(self.root/'data')
        self.active_folder = None
        self.active_request = None
        self.provider.benchmark_request_observer = self.observe_request
        self.provider.benchmark_response_observer = self.observe_response

    def observe_response(self,endpoint,value):
        if self.active_folder is None:
            raise ValueError('服务原返回缺少已保存尝试。')
        write(self.active_folder/'provider-response.json',dict(endpoint=endpoint,response=value))

    def observe_request(self, endpoint, payload):
        if self.active_folder is None:
            raise ValueError('实际请求缺少已保存的实验尝试。')
        expected=self.active_request
        if endpoint.startswith('images/'):
            if payload.get('prompt')!=expected['prompt'] or payload.get('model')!=expected['model']:
                raise ValueError('最终发送边界提示词或模型与预留请求不同。')
            if str(payload.get('n'))!='1' or payload.get('size')!='1024x1024':
                raise ValueError('最终发送边界张数或尺寸发生变化。')
            write(self.active_folder/'transport.json',dict(endpoint=endpoint,payload=payload,
                prompt_sha256=digest(payload['prompt'].encode()),
                direct_equal_original=payload['prompt']==expected.get('original_brief')))
        else:
            # Input images in vision requests are represented by hashes, never copied as data URLs.
            def clean(value):
                if isinstance(value,str) and value.startswith('data:image/png;base64,'):
                    data=base64.b64decode(value.partition(',')[2]);return dict(sha256=digest(data),bytes=len(data))
                if isinstance(value,dict):return {k:clean(v) for k,v in value.items()}
                if isinstance(value,list):return [clean(v) for v in value]
                return value
            write(self.active_folder/'transport.json',dict(endpoint=endpoint,payload=clean(payload)))

    def call(self, entry, name, kind, request, callback, *, image=False):
        pid = entry['project_id']
        folder = self.root/'attempts'/pid/name
        folder.mkdir(parents=True, exist_ok=True)
        state = folder/'state.json'
        request_digest = digest(json.dumps(request,ensure_ascii=False,sort_keys=True).encode())
        if state.exists():
            previous = read(state)
            if previous['request_digest'] != request_digest:
                raise ValueError('同一尝试不能更换输入。')
            if previous['status'] == 'returned':
                data = (folder/'return.png').read_bytes() if image else read(folder/'return.json')
                if digest(data if image else json.dumps(data,ensure_ascii=False,sort_keys=True).encode()) != previous['return_sha256']:
                    raise ValueError('已保存返回被修改。')
                ProjectBudget(self.store,pid).finish(name,usage=previous.get('usage',{}))
                return data, previous.get('usage', {})
            raise PendingAttempt('原尝试已有派发或失败记录；不会自动重发。')
        budget = ProjectBudget(self.store,pid)
        estimate = self.config.get('image_reserve' if kind=='image' else 'text_reserve') or None
        reservation = budget.reserve(name,kind,estimate)
        if not reservation['dispatch_allowed']:
            raise PendingAttempt('原预算已预留，不能重复派发。')
        write(folder/'request.json', request)
        record = dict(status='dispatching', request_digest=request_digest, started_at=time.time(),
                      call_id=name, kind=kind, estimate_usd=estimate, actual_usd=None)
        write(state,record)
        try:
            self.active_folder=folder
            self.active_request=request
            data, usage = callback()
            if image:
                (folder/'return.png').write_bytes(data)
                returned_digest = digest(data)
            else:
                write(folder/'return.json', data)
                returned_digest = digest(json.dumps(data,ensure_ascii=False,sort_keys=True).encode())
            # Persist the paid return before a later bookkeeping operation can fail.
            record.update(status='returned',ended_at=time.time(),return_sha256=returned_digest,usage=usage)
            write(state,record)
        except Exception as exc:
            outcome = getattr(exc,'outcome','unknown')
            if outcome not in ('not_sent','rejected','unknown'):
                outcome='unknown'
            record.update(status=outcome,ended_at=time.time(),error_type=type(exc).__name__,
                          code=getattr(exc,'code',None),http_status=getattr(exc,'http_status',None),
                          request_id=getattr(exc,'request_id',None))
            write(state,record)
            budget.fail(name,outcome)
            raise
        finally:
            self.active_folder=None
            self.active_request=None
        budget.finish(name,usage=usage)
        return data,usage

    def sample(self, entry):
        task = next(t for t in self.manifest['tasks'] if t['id']==entry['task_id'])
        pid = entry['project_id']
        result_path = self.root/'results'/f'{pid}.json'
        if result_path.exists():
            return read(result_path)
        project = self.store.get(pid)
        if project['requirement'] != task['brief'] or project['quality_benchmark']['contract'] != task['contract']:
            raise ValueError('项目原始输入或契约发生变化。')
        refs=[]
        if [a['sha256'] for a in project['attachments']] != task['contract']['references']:
            raise ValueError('参考顺序改变。')
        for attachment in project['attachments']:
            data=self.store.file(pid,attachment['file']).read_bytes()
            if digest(data)!=attachment['sha256']:raise ValueError('参考文件改变。')
            refs.append(data)
        tid = pid  # globally unique project ID; task and attempt roots remain separate
        task_path=self.root/'data'/tid/'task.json'
        from prompt_engine import context, record_optimization, record_execution, optimization_prompt
        from prompt_quality import image_prompt, build_execution_brief
        from prompt_skills import bundle
        if task_path.exists():
            work=read(task_path)
        else:
            work=dict(id=tid,models=copy.deepcopy(self.config['models']),
                      brief=task['brief'],spec=dict(prompt=task['brief'],requirements=task['criteria'],
                      has_reference=bool(refs),reference_role=task.get('prompt_reference_role','description'),
                      prompt_skill=bundle('smart' if entry['arm']=='optimized' else 'none')),
                      memory_context=dict(text='',case_ids=[]),artifacts=[],reviews=[],calls=[],
                      prompt_engine_context=context(self.config,'1024x1024',[[task.get('reference_role','reference')]] if refs else []))
            write(task_path,work)
        feedback=''
        first=None
        final=None
        from provider_extras import edit_image, review_image
        from acceptance import build_criteria
        expected=build_criteria(task['brief'],task['criteria'])
        for index in range(1,2 if entry['arm']=='direct' else 4):
            if entry['arm']=='direct':
                prompt=task['brief']
            elif entry['arm']=='agent':
                request=dict(prompt=AGENT_INSTRUCTION+'\n\n原始任务：\n'+task['brief']+
                             ('\n复核问题：\n'+feedback if feedback else ''),model=self.config['models']['text'])
                direction,_=self.call(entry,f'text-{index}','text',request,
                    lambda:(lambda result:(result[0],result[2]))(self.provider.expand(request['prompt'])))
                prompt=direction
            else:
                if index==1:
                    request=dict(prompt=optimization_prompt(work),model=self.config['models']['text'])
                    direction,_=self.call(entry,'text-1','text',request,
                        lambda:(lambda result:(result[0],result[2]))(self.provider.expand(request['prompt'])))
                    record_optimization(work,direction)
                prompt=image_prompt(work,feedback=feedback)
                work['current_brief']=build_execution_brief(work,feedback=feedback)
            record_execution(work,prompt)
            write(task_path,work)
            if entry['arm']=='direct' and prompt != task['contract']['brief']:
                raise ValueError('A组发送文本不等于契约原文。')
            request=dict(prompt=prompt,prompt_sha256=digest(prompt.encode()),
                         original_brief=task['brief'],
                         original_sha256=digest(task['brief'].encode()),size='1024x1024',n=1,
                         model=self.config['models']['image'],tool='images.generations/edits',
                         endpoint='images/edits' if refs else 'images/generations',
                         quality=self.config.get('quality','auto'),reference_sha256=[digest(r) for r in refs],
                         selection=task.get('selection'),reference_roles=[task.get('reference_role','reference')]*len(refs))
            def generate():
                return edit_image(self.provider,prompt,'1024x1024',refs[0],reference_images=refs[1:]) if refs else self.provider.image(prompt,'1024x1024')
            started=time.time()
            raw,usage=self.call(entry,f'image-{index}','image',request,generate,image=True)
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as picture:
                actual_size=list(picture.size)
                is_png=picture.format=='PNG'
            technical=dict(actual_size=actual_size,png=is_png,canvas_ok=actual_size==[1024,1024],
                           alpha_ok=not task.get('selection'))
            output=raw
            if task.get('selection') and technical['canvas_ok'] and is_png:
                from region_edit import composite
                output=composite(refs[0],raw,task['selection'])
                with Image.open(io.BytesIO(output)) as picture:
                    technical['alpha_ok']=picture.convert('RGBA').getchannel('A').getextrema()[0]<255
            relative=f"assets/{entry['asset_id']}/candidate-{index}.png"
            path=self.store.file(pid,relative)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(output)
            artifact=dict(index=index,file=relative,raw_file=str((self.root/'attempts'/pid/f'image-{index}'/'return.png').relative_to(self.root)),
                          sha256=digest(output),raw_sha256=digest(raw),technical=technical)
            # Save a unique immutable version once, even when recovering a returned call.
            project=self.store.get(pid)
            existing=next((v for v in self.store.asset(project,entry['asset_id'])['versions'] if v.get('benchmark_attempt')==index),None)
            if not existing:
                rid=self.store.start(pid,'benchmark_generation',entry['asset_id'])
                self.store.link_task(pid,rid,tid)
                self.store.change(pid,lambda doc:next(r for r in doc['runs'] if r['id']==rid).update(started_at=started))
                self.store.finish(pid,rid,version=dict(file=relative,task_id=tid,source='generation',
                    benchmark_attempt=index,sha256=digest(output),pixel_size=actual_size,demo=False,issues=[],
                    raw_return=artifact['raw_file']))
            work['artifacts']=[a for a in work['artifacts'] if a['index']!=index]+[artifact]
            write(task_path,work)
            first=first or artifact
            final=artifact
            if entry['arm']=='direct':break
            request=dict(prompt=task['brief'],criteria=expected,model=self.config['models']['vision'],
                         candidate_sha256=digest(output),reference_sha256=[digest(r) for r in refs])
            assessment,_=self.call(entry,f'review-{index}','vision',request,
                lambda:(lambda result:(json.loads(result[0]),result[1]))(
                    review_image(self.provider,task['brief'],output,refs,criteria=expected)))
            work['reviews']=[r for r in work['reviews'] if r['index']!=index]+[dict(index=index,assessment=assessment)]
            write(task_path,work)
            satisfied=(all(c['status']=='satisfied' for c in assessment['criteria']) and
                       technical['png'] and technical['canvas_ok'] and technical['alpha_ok'])
            if satisfied:break
            feedback=assessment.get('suggested_correction') or '；'.join(assessment.get('issues',[])) or '原始要求尚有未知项，保持已满足项，仅修正未满足项。'
        result=dict(**entry,status='sampled',first=first,final=final,human_accepted=False,
                    model_review_is_advisory=True,budget=ProjectBudget(self.store,pid).snapshot())
        write(result_path,result)
        return result

    def run(self, maximum=None):
        completed=0
        for entry in self.manifest['entries']:
            if (self.root/'results'/f"{entry['project_id']}.json").is_file():continue
            try:
                result=self.sample(entry)
                print(json.dumps(dict(task=entry['task_id'],repeat=entry['repeat'],arm=entry['arm'],status=result['status']),ensure_ascii=False),flush=True)
            except Exception as exc:
                # A systemic permission/configuration/unknown outcome must not fan out 90 paid failures.
                block=dict(**entry,status='blocked',error_type=type(exc).__name__,
                           code=getattr(exc,'code',None),outcome=getattr(exc,'outcome','unknown'),
                           http_status=getattr(exc,'http_status',None),request_id=getattr(exc,'request_id',None),
                           at=time.time(),automatic_retry=False)
                write(self.root/'BLOCKED.json',block)
                print(json.dumps(block,ensure_ascii=False),flush=True)
                return False
            completed+=1
            if maximum is not None and completed>=maximum:break
        return True


def export(root):
    """Create blinded local images and empty human forms, never model acceptance."""
    root=Path(root)
    manifest=read(root/'manifest.json')
    store=ProductionStore(root/'data')
    rows=[]
    for entry in manifest['entries']:
        path=root/'results'/f"{entry['project_id']}.json"
        if path.exists():
            result=read(path)
            for stage in ('first','final'):
                rows.append(dict(entry=entry,stage=stage,candidate=result[stage]))
    random.Random(20261111).shuffle(rows)
    mapping=[]
    for index,row in enumerate(rows,1):
        anonymous=f'candidate-{index:04d}'
        target=root/'blind'/row['stage']/(anonymous+'.png')
        target.parent.mkdir(parents=True,exist_ok=True)
        from PIL import Image
        with Image.open(store.file(row['entry']['project_id'],row['candidate']['file'])) as picture:
            pixels=picture.convert('RGBA')
            # Rebuild from pixels to remove prompt/model comments in PNG metadata.
            Image.frombytes('RGBA',pixels.size,pixels.tobytes()).save(target,'PNG')
        mapping.append(dict(anonymous=anonymous,**row))
    write(root/'private-unblind-map.json',mapping)
    # One form per stage, with original criteria but no arm/prompt/model comments.
    for stage in ('first','final'):
        form=[]
        for row in mapping:
            if row['stage']!=stage:continue
            task=next(t for t in manifest['tasks'] if t['id']==row['entry']['task_id'])
            form.append(dict(anonymous=row['anonymous'],task=task['id'],repeat=row['entry']['repeat'],
                             criteria=[dict(requirement=c,status='unknown') for c in task['criteria']],
                             use_decision=None,reason='',set_usable=None,preference=None))
        target=root/'blind'/stage/'human-review.json'
        if not target.exists():write(target,form)
        sets=[]
        for family in ('T5','T6'):
            for repeat in range(1,4):
                for arm in ARMS:
                    members=[r for r in mapping if r['stage']==stage and r['entry']['family']==family
                             and r['entry']['repeat']==repeat and r['entry']['arm']==arm]
                    if len(members)==3:
                        sets.append(dict(family=family,repeat=repeat,
                            members=[dict(task=r['entry']['task_id'],anonymous=r['anonymous']) for r in sorted(members,key=lambda x:x['entry']['task_id'])],
                            set_usable=None,identity_consistency=None,style_consistency=None,reason=''))
        random.Random(20261112).shuffle(sets)
        for index,row in enumerate(sets,1):row['anonymous_set']=f'set-{index:03d}'
        target=root/'blind'/stage/'human-set-review.json'
        if not target.exists():write(target,sets)
    for task in manifest['tasks']:
        for repeat in range(1,4):
            entries=[e for e in manifest['entries'] if e['task_id']==task['id'] and e['repeat']==repeat]
            result=report(store,[e['project_id'] for e in entries])
            write(root/'reports'/f"{task['id']}-r{repeat}.json",result)
    journal=[read(p) for p in (root/'attempts').glob('*/*/state.json')]
    summary=dict(expected_projects=90,sampled_projects=sum((root/'results'/f"{e['project_id']}.json").exists() for e in manifest['entries']),
                 dispatched_attempts=len(journal),image_attempts=sum(r['kind']=='image' for r in journal),
                 text_vision_attempts=sum(r['kind']!='image' for r in journal),
                 unknown_outcomes=sum(r['status'] in ('unknown','dispatching') for r in journal),
                 reported_actual_usd=None,cost_status='未取得账单实际金额，不视为零费用',
                 human_review_pending=True,threshold_classification=None)
    write(root/'SUMMARY.json',summary)
    return summary
