"""Version-bound semantic completion, separate from visible-pixel extraction.

The host supplies the actual image tool. This module never calls a model or
silently substitutes a backend, resizes a return, or grants human approval.
"""
import copy,hashlib,time
from pathlib import Path
from PIL import Image,ImageDraw
from asset_segmentation import encode_mask
from open_source_jobs import sha

CHECKS=('complete_shape','no_foreign_parts','style_matches','alpha_edges','reconstruction_checked')

def _row(session,ident):
    doc=session.check_source();row=next((r for r in doc['regions'] if r['id']==ident),None)
    if not row or not row.get('output'):raise ValueError('先切出并检查当前素材。')
    return doc,row

def _save(session,doc,ident,plan):
    return session.change(doc['revision'],lambda d:next(r for r in d['regions'] if r['id']==ident).setdefault('ui_metadata',{}).update(completion=plan))

def prepare(session,asset_id,expected_revision,source_sha256,desired_shape,repair_boxes,prompt):
    doc,row=_row(session,asset_id)
    previous=row.get('ui_metadata',{}).get('completion',{})
    if previous.get('status') in ('dispatched','uncertain'):raise ValueError('原生图结果仍在执行或未知，禁止另建计划重发。')
    if doc['revision']!=expected_revision or doc['source_sha256']!=source_sha256:raise ValueError('补全基准已变化，请刷新。')
    if not isinstance(desired_shape,str) or not desired_shape.strip() or len(desired_shape)>1200:raise ValueError('请描述完整独立控件轮廓。')
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>12000:raise ValueError('请提供补全提示词。')
    w,h=row['output']['size'];mask=Image.new('L',(w,h));draw=ImageDraw.Draw(mask)
    if not isinstance(repair_boxes,list) or not 1<=len(repair_boxes)<=64:raise ValueError('需明确1至64个局部原尺寸修补框。')
    for box in repair_boxes:
        if not isinstance(box,list) or len(box)!=4 or any(type(v) is not int for v in box):raise ValueError('修补框须为整数像素。')
        a,b,c,d=box
        if not 0<=a<c<=w or not 0<=b<d<=h:raise ValueError('修补框越界。')
        draw.rectangle((a,b,c-1,d-1),fill=255)
    raw=encode_mask(mask);key=hashlib.sha256(raw).hexdigest();folder=session.folder/'repair-masks';folder.mkdir(exist_ok=True)
    file=folder/(key+'.png');file.write_bytes(raw)
    plan=dict(status='prepared',required=True,desired_shape=desired_shape.strip(),prompt=prompt.strip(),repair_boxes=repair_boxes,
        mask_file=file.relative_to(session.folder).as_posix(),mask_sha256=key,base_sha256=row['output']['sha256'],
        source_sha256=doc['source_sha256'],source_box=row['box'],size=[w,h],reference=str(session.folder/row['output']['file']),
        original_reference=str(session.folder/'source.png'),checks=list(CHECKS),created_at=time.time(),automatic_dispatch=False)
    with session.edit_scope('准备独立控件生图补全',expected_revision):
        _save(session,doc,asset_id,plan)
    return copy.deepcopy(plan)

def failed(session,asset_id,error,tool):
    doc,row=_row(session,asset_id);plan=copy.deepcopy(row.get('ui_metadata',{}).get('completion'))
    if not plan or plan['status'] not in ('prepared','failed'):raise ValueError('没有待补全计划，或已有实际原返，请先核对。')
    if not isinstance(error,str) or not error.strip() or len(error)>2000 or not isinstance(tool,str) or not tool.strip() or len(tool)>160:raise ValueError('须保存实际工具和错误。')
    plan.update(status='failed',error=error,tool=tool,failed_at=time.time(),image_received=False)
    _save(session,doc,asset_id,plan);return plan

def apply(session,asset_id,image_path,provenance):
    doc,row=_row(session,asset_id);plan=copy.deepcopy(row.get('ui_metadata',{}).get('completion'))
    if not plan:raise ValueError('先准备版本绑定的补全计划。')
    source=Path(image_path).resolve(strict=True);fingerprint=sha(source)
    if plan.get('raw_sha256')==fingerprint and plan['status'] in ('needs_review','reviewed'):return plan
    if row['output']['sha256']!=plan['base_sha256']:raise ValueError('补全基准已更新，未覆盖当前素材。')
    mask=session.folder/plan['mask_file']
    if sha(mask)!=plan['mask_sha256']:raise ValueError('修补范围指纹变化。')
    if not isinstance(provenance,dict) or not provenance.get('tool'):raise ValueError('须记录实际生图工具来源。')
    with Image.open(source) as im:
        if im.format!='PNG' or list(im.size)!=plan['size']:raise ValueError('生图原返尺寸不符，保留原返且禁止自动缩放；请重新生成原尺寸候选。')
    raw_dir=session.folder/'completion-originals';raw_dir.mkdir(exist_ok=True);raw=raw_dir/(fingerprint+'.png')
    if not raw.exists():raw.write_bytes(source.read_bytes())
    with session.edit_scope('保存实际生图补全候选',doc['revision']):
        state=session.apply_generated(asset_id,raw,mask=mask.read_bytes(),provenance=provenance,expected_sha256=fingerprint,expected_base_sha256=plan['base_sha256'])
        output=next(r for r in state['regions'] if r['id']==asset_id)['output']
        plan.update(status='needs_review',raw_file=raw.relative_to(session.folder).as_posix(),raw_sha256=fingerprint,output_sha256=output['sha256'],provenance=copy.deepcopy(provenance),image_received=True)
        _save(session,state,asset_id,plan)
    session.reconstruction();return plan

def review(session,asset_id,output_sha256,checks):
    doc,row=_row(session,asset_id);plan=copy.deepcopy(row.get('ui_metadata',{}).get('completion'))
    if not plan or plan['status'] not in ('needs_review','reviewed') or row['output']['sha256']!=output_sha256 or plan.get('output_sha256')!=output_sha256:raise ValueError('先保存并查看当前生图候选，不能审核旧版本。')
    if not isinstance(checks,dict) or set(checks)!=set(CHECKS):raise ValueError('须逐项检查完整形状、异物、风格、透明边缘和回贴。')
    for check in checks.values():
        if not isinstance(check,dict) or type(check.get('passed')) is not bool or not isinstance(check.get('evidence'),str) or not check['evidence'].strip() or len(check['evidence'])>1200:raise ValueError('每项须有明确结果和实际看图证据。')
    plan.update(status='reviewed' if all(c['passed'] for c in checks.values()) else 'needs_rework',assessment=copy.deepcopy(checks),human_accepted=False)
    if plan['status']=='reviewed' and plan.get('error'):
        plan.setdefault('resolved_issues',[]).append(plan.pop('error'))
    _save(session,doc,asset_id,plan);return plan

def blocker(row):
    plan=row.get('ui_metadata',{}).get('completion')
    if plan and plan.get('required') and (plan.get('status')!='reviewed' or plan.get('output_sha256')!=row.get('output',{}).get('sha256')):
        return '独立控件尚未补全并检查：'+row['name']+('；'+plan.get('error','') if plan.get('status')=='failed' else '')

def adapt_return(session,asset_id,polygon,reason):
    """Explicit, recorded adaptation of a generated donor, never a source crop.

    The caller must inspect the actual raw return and trace its subject. No
    colour keying, background estimation or automatic coordinate guessing.
    """
    from PIL import ImageChops
    doc,row=_row(session,asset_id);plan=copy.deepcopy(row.get('ui_metadata',{}).get('completion'))
    if not plan or plan.get('status')!='needs_rework' or not plan.get('working_raw_sha256'):raise ValueError('先查看已保存且需要适配的实际生图原返。')
    if not isinstance(reason,str) or not reason.strip() or len(reason)>1200:raise ValueError('须明确记录生成候选适配原因，不能静默缩放。')
    source=Path(plan['working_raw_file']).resolve(strict=True)
    if not source.is_relative_to(session.folder/'completion-originals') or sha(source)!=plan['working_raw_sha256']:raise ValueError('生图原返指纹变化。')
    with Image.open(source) as im:image=im.convert('RGBA')
    if not isinstance(polygon,list) or not 3<=len(polygon)<=128:raise ValueError('须按实际图像描出主体轮廓。')
    for point in polygon:
        if not isinstance(point,list) or len(point)!=2 or any(type(v) is not int for v in point) or not 0<=point[0]<image.width or not 0<=point[1]<image.height:raise ValueError('主体轮廓越过实际原返。')
    mask=Image.new('L',image.size);ImageDraw.Draw(mask).polygon(polygon,fill=255)
    image.putalpha(ImageChops.multiply(image.getchannel('A'),mask));box=mask.getbbox();subject=image.crop(box)
    w,h=plan['size'];scale=min((w-12)/subject.width,(h-12)/subject.height);size=[max(1,round(subject.width*scale)),max(1,round(subject.height*scale))]
    resized=subject.resize(tuple(size),Image.Resampling.LANCZOS);canvas=Image.new('RGBA',(w,h));offset=[(w-size[0])//2,(h-size[1])//2];canvas.paste(resized,offset)
    provenance=dict(backend=plan.get('backend'),tool='映造 Provider.images/edits',model=plan.get('model'),working_raw_sha256=plan['working_raw_sha256'],adaptation=dict(mode='explicit_generated_subject_contain',reason=reason,subject_box=list(box),subject_polygon=polygon,scale=scale,output_subject_size=size,offset=offset,output_canvas=[w,h],source_design_resized=False),resized=True)
    file=session.folder/'completion-originals'/(plan['working_raw_sha256']+'-adapted-native.png');canvas.save(file)
    return apply(session,asset_id,file,provenance)

def generate_configured(app,session,asset_id,operation_id):
    """Explicitly selected application API, one durable dispatch, no fallback.

    Small controls are padded, never enlarged. The exact native rectangle is
    cropped out of the returned working canvas; both returns are retained.
    """
    import io
    from configured_production import configuration
    from robot import Provider
    from provider_extras import edit_image
    from production_budget import ProjectBudget
    from errors import ProviderError
    doc,row=_row(session,asset_id);plan=copy.deepcopy(row.get('ui_metadata',{}).get('completion'))
    if not plan or plan['status'] not in ('prepared','failed'):raise ValueError('补全正在执行、有未知结果或已有原返，请先核对原操作。')
    if plan.get('configured_operation_id')==operation_id:raise ValueError('本次API操作已执行过，请核对回执；禁止重复派发。')
    if row['output']['sha256']!=plan['base_sha256']:raise ValueError('素材基准已变化，未派发。')
    values,config=configuration(app)
    if not config.get('live_available'):raise ValueError('软件生图服务配置不可用，未派发。')
    w,h=plan['size'];cw=max(1024,(w+15)//16*16);ch=max(1024,(h+15)//16*16);x=(cw-w)//2;y=(ch-h)//2
    canvas=Image.new('RGBA',(cw,ch));target=session.folder/row['output']['file']
    with Image.open(target) as image:canvas.paste(image,(x,y))
    data=io.BytesIO();canvas.save(data,'PNG')
    prompt=plan['prompt']+f'\n生产画布严格为{cw}x{ch} RGBA。输入控件原生尺寸{w}x{h}，固定置于画布矩形[{x},{y},{x+w},{y+h})；保持位置、尺寸、比例，禁止放大或移动。完整宝石边界必须在[{x+6},{y+6},{x+w-6},{y+h-6})内，四边各留6像素真透明边距。不要把宝石填满1024画布。只在这个矩形内补全完整控件。外部透明，不要画棋盘格、标注或其他部件。'
    from painting_baseline import apply as apply_painting_baseline
    prompt=apply_painting_baseline(prompt, editing=True)
    pid=app.active.get('project_id')
    if not pid:raise ValueError('先选择所属项目。')
    budget=ProjectBudget(app.store,pid)
    call_id='slice-completion-'+operation_id
    reservation=budget.reserve(call_id,'image',estimate=config.get('image_reserve'))
    if not reservation['dispatch_allowed']:raise ValueError('原调用已有预留或结果，请核对，未重复派发。')
    plan.update(status='dispatched',configured_operation_id=operation_id,backend='configured_api',model=config['models']['image'],working_canvas=[cw,ch],native_rect=[x,y,x+w,y+h],dispatched_at=time.time())
    _save(session,doc,asset_id,plan)
    provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
    folder=session.folder/'completion-originals';folder.mkdir(exist_ok=True)
    try:
        raw,usage=edit_image(provider,prompt,f'{cw}x{ch}',data.getvalue(),reference_images=[(session.folder/'source.png').read_bytes()],background='transparent')
        raw_sha=hashlib.sha256(raw).hexdigest();file=folder/(raw_sha+'.png');file.write_bytes(raw)
        budget.finish(call_id,usage=usage)
    except Exception as exc:
        outcome=getattr(exc,'outcome','unknown');budget.fail(call_id,outcome)
        now,current=_row(session,asset_id)
        plan.update(status='uncertain' if outcome=='unknown' else 'failed',error=str(exc)[:1500],failure=exc.as_dict() if isinstance(exc,ProviderError) else dict(outcome=outcome),outcome=outcome,image_received=False)
        _save(session,now,asset_id,plan);raise
    now,current=_row(session,asset_id)
    if current['output']['sha256']!=plan['base_sha256']:
        plan.update(status='needs_rework',error='生成期间基准改变，原返已保存，未覆盖。',working_raw_file=str(file),image_received=True)
        _save(session,now,asset_id,plan);return plan
    with Image.open(file) as image:
        if image.size!=(cw,ch):
            plan.update(status='needs_rework',error=f'生图画布尺寸不符：{list(image.size)}，要求{[cw,ch]}；保留原返且未缩放。',working_raw_file=str(file),image_received=True)
            _save(session,now,asset_id,plan);return plan
        native=image.convert('RGBA').crop((x,y,x+w,y+h))
    alpha=native.getchannel('A');bounds=alpha.getbbox()
    if not bounds or alpha.getextrema()[0]==255 or bounds[0]==0 or bounds[1]==0 or bounds[2]==w or bounds[3]==h:
        plan.update(status='needs_rework',error='实际原返缺少真实透明边缘或超出控件画布；已保留原返，未采用。',working_raw_file=str(file),working_raw_sha256=raw_sha,image_received=True)
        _save(session,now,asset_id,plan);return plan
    native_file=folder/(raw_sha+'-native.png');native.save(native_file)
    plan.update(working_raw_file=str(file),working_raw_sha256=raw_sha,usage=usage)
    _save(session,now,asset_id,plan)
    return apply(session,asset_id,native_file,dict(backend='configured_api',tool='映造 Provider.images/edits',model=config['models']['image'],working_raw_sha256=raw_sha,canvas_crop=[x,y,x+w,y+h],resized=False))
