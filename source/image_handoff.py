"""Prepare one complete image locally, then hand the compiled prompt to an Agent."""
import json
import threading
import time

from workbench_requests import database, public


def rework_request(project, asset, version, path, reason, ident, target):
    from creation_workflows import resolve
    from prompt_engine import context, record_execution
    from PIL import Image

    with Image.open(path) as image:
        if image.format != 'PNG' or getattr(image, 'n_frames', 1) != 1:
            raise ValueError('返工需要单张 PNG 原图。')
        original_size = 'x'.join(map(str, image.size))
    target_size = asset.get('delivery_size', asset['size']) if asset else project['settings'].get('design_size', 'auto')
    size = original_size if target_size == 'auto' else target_size
    canvas = (f'保留原像素尺寸 {original_size}。' if size == original_size else
              f'原图为 {original_size}，本次交付画布须为 {size} 像素。调整画布时保持原构图与内容。')
    label = asset['name'] if asset else '整体设计图'
    source = asset['prompt'] if asset else project['requirement']
    requirements = '\n'.join(asset['requirements']) if asset else ''
    transparency = '保留透明背景。' if asset and asset.get('transparent') else ''
    brief = (f'只修改这一张{label}，第一张参考图就是待修改原图。\n'
             f'原始要求\n{source}\n{requirements}\n人工检查的返工说明\n{reason}\n'
             f'{canvas}保留未要求修改的内容与构图。{transparency}返回一张完整 PNG。')
    refs = [dict(path=str(path), role='target', sha256=version['sha256'])]
    roles = [dict(role='target', sha256=version['sha256'])]
    trace = record_execution(dict(spec={'prompt':brief}, prompt_engine_context=context(
        {'execution_backend':'image_handoff','models':{'text':'人工返工说明','image':'Agent 生图工具'}}, size, roles)), brief)
    inputs = dict(size=size, references=refs, original=brief, prompt=brief, prompt_engine=trace,
                  project_title=project['title'], workflow=resolve(project)['kind'],
                  review_target=dict(target, asset_revision=asset['revision'] if asset else None),
                  instruction='先用 workbench(action=begin_image_handoff) 确认可以派发。以第一张图为修改目标，只执行一次。用 complete_workbench_request 回传 PNG，等待人工复检。')
    row = dict(id=ident, project_id=project['id'], kind='image_handoff', status='pending',
               created_at=time.time(), input_revision=project['input_revision'],
               style_revision=project.get('style_revision',0), text_route='human_feedback', inputs=inputs)
    row['context_sha256'] = context_digest(row)
    return row


def text_route(app):
    from connected_text_model import settings
    from configured_production import text_readiness
    model=settings(app.root)
    if model.get('enabled'):return 'connected_model'
    if text_readiness(app)['ready']:return 'configured_api'
    return None


def prepare(app,project,settings,ident):
    from aesthetic_direction import guidance
    from creation_workflows import resolve,count_from_request,rules,story_prompt
    from design_inputs import get_design_input
    from production_store import _process_state,_target_size,identifier
    from robot import safe_text
    import os

    if resolve(project)['kind'] not in ('image','posters','novel','game_ui') or (count_from_request(project) or 1)>1:
        raise ValueError('Agent 生图接力每次制作一张完整作品或整体设计图。')
    route=text_route(app)
    if not route:raise ValueError('请先连接对话模型，或保存可用的内部文字 API。')
    identifier(ident)
    pid=project['id'];size=_target_size(settings.get('design_size','auto'),'设计图')
    initial=get_design_input(app.store,project)
    refs=[]
    if initial and initial['stage']=='initial':
        canvas='x'.join(map(str,initial['size']))
        if size not in ('auto',canvas):raise ValueError('目标尺寸与初稿原尺寸不同，请先明确画布。')
        size=canvas
        refs.append(dict(path=str(app.store.file(pid,initial['file'])),role='target',sha256=initial['sha256']))
    if len(project['attachments'])+len(refs)>4:
        raise ValueError('一次接力最多携带四张参考图，初稿也计入。请先明确本轮使用的参考图。')
    for row in project['attachments']:
        refs.append(dict(path=str(app.store.file(pid,row['file'])),role=row['role'],sha256=row['sha256']))
    brief=project['requirement']+'\n统一风格：'+(project['style'] or project.get('inferred_style',''))+'\n'+rules(project)+story_prompt(project)
    aesthetic=guidance(project)
    if aesthetic:brief+='\n'+aesthetic
    from work_memory import guidance as memory_guidance
    brief+='\n'+memory_guidance(app.root,project['requirement']+' '+project['style'],pid)
    brief+='\n只生成一张完整作品。'
    if size!='auto':brief+='画布必须为 '+size+' 像素。'
    if initial and initial['stage']=='initial':brief+='第一张输入图是需要编辑的原初稿。'
    brief=safe_text(brief,24000,'生图接力需求')
    from acceptance import build_criteria
    from prompt_engine import quality_recipe
    quality_contract={'schema':1,'criteria':build_criteria(brief),
        'canvas':size,'reference_hashes':[ref['sha256'] for ref in refs],
        'recipe':quality_recipe({'execution_backend':'image_handoff'}),
        'dispatch_limit':1,'human_review_stage':'task_final',
        'selection_rule':'compare_against_same_criteria_preserve_satisfied_items'}
    now=time.time()
    row=dict(id=ident,project_id=pid,kind='image_handoff',status='preparing',created_at=now,
             input_revision=project['input_revision'],style_revision=project.get('style_revision',0),text_route=route,
             preparation_owner={'pid':os.getpid(),'started':_process_state(os.getpid())[1]},
             optimization_outcome='not_sent',
             inputs=dict(size=size,references=refs,original=brief,project_title=project['title'],workflow=resolve(project)['kind'],quality_contract=quality_contract))
    with database(app.root) as db,db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT document FROM host_requests WHERE id=?',(ident,)).fetchone()
        if old:return public(json.loads(old[0]))
        pending=db.execute("SELECT document FROM host_requests WHERE status IN ('preparing','pending','claimed','needs_attention') AND json_extract(document,'$.project_id')=?",(pid,))
        for (raw,) in pending:
            other=json.loads(raw)
            if other['kind']=='image_handoff' and other['status']=='preparing':
                from task_conversation import running_owner_alive
                if not running_owner_alive({'owner':other.get('preparation_owner',{})}):
                    unknown=other.get('optimization_outcome')!='not_sent'
                    other.update(status='needs_attention',optimization_outcome='unknown' if unknown else 'not_sent',
                                 summary='原提示词调用结果未知，请核对原模型记录。' if unknown else '原准备进程已退出，提示词尚未派发。')
                    db.execute('UPDATE host_requests SET status=?,updated=?,document=? WHERE id=?',
                               (other['status'],time.time(),json.dumps(other,ensure_ascii=False),other['id']))
                    return public(other)
            if other['kind']=='image_handoff' and (other['status']!='needs_attention' or
                    (other.get('dispatched_at') and not other.get('receipt',{}).get('size_mismatch')) or
                    other.get('optimization_outcome')=='unknown'):
                return public(other)
        db.execute('INSERT INTO host_requests VALUES (?,?,?,?)',(ident,now,'preparing',json.dumps(row,ensure_ascii=False)))

    def work():
        try:
            validate_binding(app.store,row)
            compile_prompt(app,row)
            row['context_sha256']=context_digest(row)
            validate_binding(app.store,row)
            row['status']='pending'
        except Exception as exc:
            from errors import ProviderError
            if row.get('optimization_outcome')=='unknown' and isinstance(exc,ProviderError):
                row['optimization_outcome']=exc.outcome
            row.update(status='needs_attention',summary=str(exc) if isinstance(exc,ProviderError) else '提示词未完成或项目资料已更新，未交给 Agent。')
        finally:
            row.pop('preparation_owner',None)
            with database(app.root) as db,db:
                db.execute('UPDATE host_requests SET status=?,updated=?,document=? WHERE id=? AND status=?',
                           (row['status'],time.time(),json.dumps(row,ensure_ascii=False),ident,'preparing'))
            with app.lock:app.workers.discard(threading.current_thread())

    worker=threading.Thread(target=work,daemon=True,name='Yingzao-image-handoff')
    with app.lock:app.workers.add(worker)
    worker.start()
    return dict(request_id=ident,status='preparing',message='正在优化提示词。保存成功后交给 Agent 领取。')


def compile_prompt(app,row):
    from budgeted_executor import BudgetedApiExecutor
    from connected_text_model import ConnectedTextExecutor,reasoning_effort,settings
    from configured_production import configuration
    from production_engine import response_text
    from prompt_engine import context,optimization_prompt,record_optimization,record_execution
    from prompt_quality import image_prompt
    from prompt_skills import bundle
    from provider_features import reasoning_payload
    from robot import Provider

    if row['text_route']=='connected_model':
        selected=settings(app.root)
        if not selected.get('enabled'):raise ValueError('对话连接已变更。')
        provider=ConnectedTextExecutor(app.root);model=selected['model']
    else:
        values,config=configuration(app)
        provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
        model=config['models']['text']
    if model.lower().startswith(('gpt-image','dall-e','imagen-')):raise ValueError('提示词优化需要文字模型。')
    inputs=row['inputs']
    roles=[dict(role=ref['role'],sha256=ref['sha256']) for ref in inputs['references']]
    task=dict(spec=dict(prompt=inputs['original'],size=inputs['size'],prompt_skill=bundle('smart')),
              prompt_engine_context=context(dict(execution_backend='image_handoff',models={'text':model,'image':'Agent 自选已接入的生图工具'}),inputs['size'],roles))
    executor=BudgetedApiExecutor(provider,app.store,row['project_id'])
    payload=dict(model=model,input=optimization_prompt(task),store=False,max_output_tokens=4000,
                 **reasoning_payload({'reasoning_effort':reasoning_effort(app.root)}))
    from workbench_requests import database
    with database(app.root) as db,db:
        saved=db.execute("UPDATE host_requests SET document=json_set(document,'$.optimization_outcome','unknown') WHERE id=? AND status='preparing' AND json_extract(document,'$.optimization_outcome')='not_sent'",(row['id'],))
        if saved.rowcount!=1:raise ValueError('原提示词任务状态已变化，请核对原记录。')
    row['optimization_outcome']='unknown'
    response=executor.call('responses',payload)
    row['optimization_outcome']='returned'
    record_optimization(task,response_text(response))
    prompt=image_prompt(task)
    if len(prompt)>32000:raise ValueError('最终提示词过长。')
    inputs.update(prompt=prompt,prompt_engine=record_execution(task,prompt),
                  instruction='映造已完成提示词优化。先以 workbench(action=begin_image_handoff) 取得 dispatch_allowed=true，再用你的生图工具执行一次。按 reference 的 role 使用附图。用 complete_workbench_request 提交实际 PNG 的 image_path。未知结果先核对原调用。')


def validate_binding(store,row):
    from open_source_jobs import sha
    fingerprint=row.get('context_sha256')
    if (not fingerprint and row['status']!='preparing') or (fingerprint and fingerprint!=context_digest(row)):
        raise ValueError('生图接力上下文已变化，请核对原任务。')
    pid=row['project_id']
    lease=store.execution_lease(pid)
    project=store.get(pid)
    if (project['input_revision']!=row['input_revision'] or project.get('style_revision',0)!=row['style_revision']
            or (lease and lease['owner']!=row['id'])):
        raise ValueError('原项目需求已变更或已有制作执行。请核对原任务。')
    target = row['inputs'].get('review_target')
    if target:
        from human_review import review_target
        asset, version, _ = review_target(store, project, target)
        if (asset and (asset['locked'] or asset['revision'] != target['asset_revision'])
                or version.get('human_review',{}).get('request_id') != row['id']):
            raise ValueError('人工驳回的原版本已变化，请核对返工记录。')
    for ref in row['inputs']['references']:
        if sha(ref['path'])!=ref['sha256']:raise ValueError('原参考图已变更。')


def context_digest(row):
    from execution_backend import digest
    return digest({key:row[key] for key in ('id','project_id','input_revision','style_revision','text_route','inputs')})


def agent_content(row):
    """Expose the exact task and bounded previews as native MCP content."""
    inputs=row['inputs']
    context=inputs['prompt_engine']
    blocks=[{'type':'text','text':(
        f"映造生图接力 · {row['id']}\n项目：{inputs['project_title']}（{row['project_id']}）\n"
        f"项目版本：{row['input_revision']} · 流程：{inputs['workflow']}\n上下文 SHA-256：{row['context_sha256']}\n"
        f"优化模型：{context['text_model']}\n目标画布：{inputs['size']}\n"
        f"领取凭据：{row['claim_token']}\nPNG 回传目录：{row['output_directory']}\n{inputs['instruction']}\n"
        "指定像素时优先通过工具的尺寸参数传入。工具不支持精确像素时，选最接近的画面比例。"
        "回传原始 PNG。映造会保留原返，并在需要时等比缩放、补透明边至交付尺寸。\n\n"
        f"原始要求\n{inputs['original']}\n\n最终绘图提示词\n{inputs['prompt']}\n\n"
        '本轮共享质量契约（保持原一次派发额度；模型建议不能代替人工验收）：\n'+json.dumps(inputs.get('quality_contract',{}),ensure_ascii=False))}]
    return blocks+reference_content(inputs['references'])


def reference_content(references):
    import base64
    import io
    from PIL import Image
    from open_source_jobs import sha

    blocks=[]
    for index,ref in enumerate(references,1):
        label=f"参考图 {index} · {ref['role']} · 原图 {ref['path']} · SHA-256 {ref['sha256']}"
        try:
            if sha(ref['path'])!=ref['sha256']:raise ValueError('reference changed')
            with Image.open(ref['path']) as source:
                preview=source.convert('RGBA');preview.thumbnail((512,512))
            data=io.BytesIO();preview.save(data,format='PNG')
        except (OSError,ValueError):
            blocks.append({'type':'text','text':label+' · 原图无法验证，请核对后再派发。'})
            continue
        blocks.extend([{'type':'text','text':label+' · 下方是预览，实际生图请使用原图。'},
                       {'type':'image','mimeType':'image/png','data':base64.b64encode(data.getvalue()).decode('ascii')}])
    return blocks


def save_image(bridge,row,image_path):
    from host_identity import import_output
    from open_source_jobs import sha
    from production_engine import import_design

    raw=import_output(bridge,image_path)
    pixels, adaptation = fit_delivery_canvas(raw, row['inputs']['size'])
    if row['inputs'].get('review_target'):
        from human_review import save_rework
        return save_rework(bridge, row, raw, pixels=pixels, adaptation=adaptation)
    existing=next((v for v in bridge.store.get(row['project_id'])['design_versions'] if v['id']==row['id']),None)
    if existing:
        if existing.get('canvas_adaptation',{}).get('source_sha256',existing['sha256'])!=sha(raw):
            raise ValueError('已回传的原图不能替换。')
        return existing
    profile=bridge.host_profile
    source=dict(host=profile['id'],**{k:profile['models']['image'].get(k) for k in ('model','tool')})
    validate_binding(bridge.store,row)
    project=import_design(bridge.store,row['project_id'],raw,handoff=dict(id=row['id'],input_revision=row['input_revision'],
        pixels=pixels,canvas_adaptation=adaptation,
        size=row['inputs']['size'],prompt_engine=row['inputs']['prompt_engine'],provenance=source,
        context=dict(sha256=row['context_sha256'],input_revision=row['input_revision'],style_revision=row['style_revision'],workflow=row['inputs']['workflow'],
                     references=[{k:ref[k] for k in ('role','sha256')} for ref in row['inputs']['references']])))
    return next(version for version in project['design_versions'] if version['id']==row['id'])


def fit_delivery_canvas(raw, size):
    """Retain the original and produce an exact canvas without cropping content."""
    if size == 'auto':
        return None, None
    from io import BytesIO
    from PIL import Image
    from open_source_jobs import sha

    width, height = map(int, size.split('x'))
    with Image.open(raw) as source:
        if source.size == (width, height):
            return None, None
        scale = min(width / source.width, height / source.height)
        fitted = (max(1, round(source.width * scale)), max(1, round(source.height * scale)))
        offset = ((width - fitted[0]) // 2, (height - fitted[1]) // 2)
        canvas = Image.new('RGBA', (width, height))
        canvas.paste(source.convert('RGBA').resize(fitted, Image.Resampling.LANCZOS), offset)
        data = BytesIO()
        canvas.save(data, format='PNG')
        return data.getvalue(), dict(source_sha256=sha(raw), source_file=raw.name,
            source_size=list(source.size), output_size=[width,height], fitted_size=list(fitted),
            offset=list(offset), method='contain')
