"""Region-bound surface rework and evidence, never an automatic beauty detector."""
import copy,hashlib,json,math,re,time
from pathlib import Path
from PIL import Image,ImageChops
from task_contracts import digest,input_binding

DEFECTS=('pseudo_texture','fused_structure','edge_noise','lighting','typography')


def regions(value):
    if not isinstance(value,list) or not 1<=len(value)<=20:raise ValueError('需要1至20处明确缺陷区域。')
    seen=set()
    for r in value:
        if not isinstance(r,dict) or set(r)!={'id','box','defect','finding','change','preserve'}:raise ValueError('区域需要id、归一化box、defect、finding、change和preserve。')
        if not re.fullmatch('[a-z][a-z0-9_-]{0,39}',str(r['id'])) or r['id'] in seen:raise ValueError('缺陷区域编号重复或无效。')
        seen.add(r['id']);b=r['box']
        if not isinstance(b,list) or len(b)!=4 or any(type(v) not in (float,int) or not math.isfinite(v) for v in b) or not 0<=b[0]<b[2]<=1 or not 0<=b[1]<b[3]<=1:raise ValueError('缺陷坐标须为原图归一化左上右下。')
        if r['defect'] not in DEFECTS or any(not isinstance(r[k],str) or not r[k].strip() or len(r[k])>1800 for k in ('finding','change','preserve')):raise ValueError('缺陷类别或具体处理无效。')
    return copy.deepcopy(value)


def refine(app,pid,value):
    """Explicit user correction replaces idle downstream work, retaining history.

    Reuses the existing diagnosis/edit/review/export/compress/animate adapters.
    No model call, false approval, unknown retry, or unbounded budget increase.
    """
    from workflow_composition import _load,_compile,execution_lock,advance,snapshot
    from workflow_engine import save
    from creative_quality import verify_files
    if not isinstance(value,dict) or (set(value)-{'request_id','finding','deliverables','preserve_outside'} or not {'request_id','finding','deliverables'}<=set(value) or type(value.get('preserve_outside', False)) is not bool) or not isinstance(value['request_id'],str) or not 1<=len(value['request_id'])<=160 or not isinstance(value['finding'],str) or not value['finding'].strip():raise ValueError('分区返工需要稳定request_id、具体finding与deliverables。')
    entries=value['deliverables']
    if not isinstance(entries,list) or not entries or len(entries)>32 or len({v.get('id') for v in entries})!=len(entries):raise ValueError('分区返工作品列表无效。')
    with app.lock,execution_lock(app,pid):
        run=_load(app,pid);project=app.store.get(pid)
        if not run or run['input_digest']!=digest(input_binding(project)):raise ValueError('须沿当前原任务返工。')
        old=next((e for e in run['events'] if e.get('kind')=='surface_revision' and e.get('request_id')==value['request_id']),None)
        if old:
            if old['digest']!=digest(value):raise ValueError('返工编号已绑定不同要求。')
            return snapshot(app,pid)
        if value.get('preserve_outside') and (project.get('api_plugin', {}).get('route') != 'configured_api' or project.get('api_plugin', {}).get('kind') != 'posters'):
            raise ValueError('当前分区外锁定支持内部 API 的满版海报返工。')
        by_id={n['id']:n for n in run['plan']['nodes']};items={d['id']:d for d in run['plan']['deliverables']};contracts={};additions=[]
        for entry in entries:
            if not isinstance(entry,dict) or set(entry)-{'id','source_candidate_id','regions','sequence'} or not {'id','source_candidate_id','regions'}<=set(entry) or entry['id'] not in items:raise ValueError('返工需要本款来源候选与regions。')
            key=entry['id'];item=items[key]
            source=next((s for s in project['external_steps'].values() if s.get('candidate_id')==entry['source_candidate_id']),None)
            if not source or source['status']!='returned' or source.get('target_profile',{}).get('deliverable_id')!=key or source.get('tool_receipt',{}).get('sequence'):raise ValueError('缺陷来源必须是本款真实完整静态候选。')
            verify_files(source['files'])
            owned=[s for s in project['external_steps'].values() if s.get('target_profile',{}).get('deliverable_id')==key and s['status'] in ('claimed','running','needs_reconciliation')]
            if owned:raise ValueError('本款仍有在途或未知工序，先核对，不替换和重放。')
            with Image.open(source['files'][0]['file']) as im:size=list(im.size)
            # Review against the candidate's native dimensions. Delivery alone uses the requested canvas.
            contract=dict(schema=1,id=digest([run['id'],value['request_id'],key]),source_candidate_id=source['candidate_id'],source_file=source['files'][0]['file'],source_sha256=source['files'][0]['sha256'],source_size=size,regions=regions(entry['regions']),finding=value['finding'])
            if value.get('preserve_outside'):
                contract['preserve_outside']=True
            contracts[key]=contract;source_node=source['target_profile']['workflow_binding']['node_id']
            keep={source_node};todo=[source_node]
            while todo:
                for dep in by_id[todo.pop()]['depends_on']:
                    if dep not in keep:keep.add(dep);todo.append(dep)
            for n in run['plan']['nodes']:
                if n['deliverable_id']==key and n['id'] not in keep:run['nodes'][n['id']]['status']='superseded'
            if entry.get('sequence'):
                from sequence_composition import normalize
                item['sequence']=normalize(entry['sequence'],item['name'])
            item['max_reworks']=min(12,max(item['max_reworks'],2+sum(e.get('kind')=='targeted_rework' and e.get('deliverable_id')==key for e in run['events'])))
            batch=1+sum(e.get('kind')=='surface_revision' and key in e.get('deliverable_ids',[]) for e in run['events']);base=key+'-surface'+str(batch);previous=source_node
            for suffix,unit in (('','host_artifact_refine'),('-review','host_review'),('-export','host_export'),('-compress','host_compress'),('-final','host_review')):
                ident=base+suffix;additions.append(dict(id=ident,unit=unit,project_id=pid,deliverable_id=key,depends_on=[previous],parameters=dict(attempt=1,surface_contract=contract)));run['nodes'][ident]=dict(status='queued',repair_feedback=value['finding']);previous=ident
            if item.get('sequence'):
                from sequence_composition import append_nodes
                append_nodes(additions,run['nodes'],base,previous,pid,item['sequence'],key)
        run['plan']['nodes'].extend(additions);run['plan']=_compile(run['plan'],pid);run.update(control='resume',status='awaiting_host')
        def change(doc):
            doc.setdefault('surface_revisions',{}).update(contracts);doc['pause_requested']=False
            for key in contracts:
                old=doc.setdefault('selected_deliveries',{}).pop(key,None)
                if old:doc.setdefault('delivery_selection_history',[]).append(old)
                doc.get('sequence_sources',{}).pop(key,None)
                if items[key].get('sequence'):doc.setdefault('sequence_progress',{})[key]=dict(stage='keyframe_rework',completed=0,total=items[key]['sequence']['frames'])
            doc.pop('selected_delivery',None)
            doc['delivery_scope']=dict(media='title_animation' if any(i.get('sequence') for i in items.values()) else 'image',finding=value['finding'])
        app.store.change(pid,change)
        run['events'].append(dict(kind='surface_revision',at=time.time(),request_id=value['request_id'],digest=digest(value),deliverable_ids=list(contracts),finding=value['finding']));save(app,run,preserve_control=False)
    return advance(app,pid)


def apply_locked_regions(data, contract):
    """Compose the provider's patch over the registered full-bleed original."""
    import io
    from PIL import ImageFilter
    source = Path(contract['source_file'])
    if hashlib.sha256(source.read_bytes()).hexdigest() != contract['source_sha256']:
        raise ValueError('返工基准像素已经变化。')
    with Image.open(source) as picture:
        before = picture.convert('RGBA')
        icc = picture.info.get('icc_profile')
    with Image.open(io.BytesIO(data)) as picture:
        after = picture.convert('RGBA')
    if after.size != before.size:
        raise ValueError('分区合成要求原图画幅，回图已保留，未裁切或拉伸。')
    mask = Image.new('L', before.size)
    width, height = before.size
    boxes = []
    for region in contract['regions']:
        x0, y0, x1, y1 = region['box']
        box = (round(x0*width), round(y0*height), round(x1*width), round(y1*height))
        w, h = box[2]-box[0], box[3]-box[1]
        margin = min(16, w//6, h//6)
        if margin < 1:
            raise ValueError('分区太小，无法保持接缝。')
        part = Image.new('L', (w, h))
        part.paste(255, (margin, margin, w-margin, h-margin))
        part = part.filter(ImageFilter.GaussianBlur(margin/2))
        mask.paste(ImageChops.lighter(mask.crop(box), part), box)
        boxes.append(list(box))
    merged = Image.composite(after, before, mask)
    outside = mask.point(lambda value: 0 if value else 255)
    for channel in ImageChops.difference(before, merged).split():
        if ImageChops.multiply(channel, outside).getbbox():
            raise ValueError('返工分区外像素变化，不能提交。')
    buffer = io.BytesIO()
    merged.save(buffer, 'PNG', **({'icc_profile':icc} if icc else {}))
    proof = dict(source_sha256=contract['source_sha256'], raw_sha256=hashlib.sha256(data).hexdigest(),
                 pixel_boxes=boxes, outside_rgba_unchanged=True)
    return buffer.getvalue(), proof


def current(project,row):
    """Every downstream adapter must bind the latest real surface revision."""
    target=row.get('target_profile',{});expected=project.get('surface_revisions',{}).get(target.get('deliverable_id'))
    if expected and target.get('surface_contract',{}).get('id')!=expected['id']:raise ValueError('关键画面分区返工已更新，旧候选及下游动画不得领取、通过或交付。')


def evidence(directory,row):
    contract=row.get('surface_contract') or row.get('target_profile',{}).get('surface_contract')
    if not contract:return None
    from creative_quality import verify_files
    verify_files([dict(file=contract['source_file'],sha256=contract['source_sha256'])])
    candidate=row['files'][0] if row.get('status')=='returned' and row.get('files') else None
    if candidate:verify_files([candidate])
    # Bounded paths also work in Windows profiles with a long TEMP prefix.
    # Full hashes remain in the evidence and existing crops are pixel-verified.
    folder=Path(directory)/'external'/'region-evidence'/contract['id'][:16]/(candidate['sha256'][:16] if candidate else 'source');folder.mkdir(parents=True,exist_ok=True)
    result=dict(schema=1,contract_id=contract['id'],source_sha256=contract['source_sha256'],candidate_sha256=candidate['sha256'] if candidate else None,regions=[])
    with Image.open(contract['source_file']) as im:before=im.convert('RGBA')
    after=None
    if candidate:
        with Image.open(candidate['file']) as im:after=im.convert('RGBA')
        if after.size!=before.size:return dict(result,error='分区对照需要与来源相同的原生画布；先按明确导出契约处理，不静默拉伸。')
    w,h=before.size
    for region in contract['regions']:
        box=[round(region['box'][0]*w),round(region['box'][1]*h),round(region['box'][2]*w),round(region['box'][3]*h)]
        item=dict(region,pixel_box=box)
        for key,source in [('before',before),('after',after)]:
            if source is None:continue
            part=source.crop(box);path=folder/(region['id']+'-'+key+'.png')
            if not path.exists():part.save(path,'PNG')
            with Image.open(path) as saved:
                if saved.convert('RGBA').tobytes()!=part.tobytes():raise ValueError('分区证据被改写。')
            item[key]=dict(file=str(path.resolve()),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),size=list(part.size))
        if after is not None:
            # This proves a change occurred, not that its aesthetics improved.
            import numpy as np
            a=np.array(before.crop(box));b=np.array(after.crop(box));item['changed_pixels']=int(np.any(a!=b,axis=2).sum())
            item['before_covered_pixels']=int((a[:,:,3]>=64).sum());item['after_covered_pixels']=int((b[:,:,3]>=64).sum())
        result['regions'].append(item)
    return result


def validate(directory,row,quality):
    proof=evidence(directory,row)
    if not proof:return []
    if proof.get('error'):raise ValueError(proof['error'])
    reviews=quality.get('region_reviews',[])
    expected={r['id']:r for r in proof['regions']}
    if not isinstance(reviews,list) or len(reviews)!=len(expected) or {r.get('id') for r in reviews}!=set(expected):raise ValueError('每处缺陷都需要同位置前后局部图和独立region_reviews；不能只看整体后放行。')
    statuses=[]
    for review in reviews:
        region=expected[review['id']]
        if review.get('before_sha256')!=region['before']['sha256'] or review.get('after_sha256')!=region['after']['sha256']:raise ValueError('区域复审未绑定实际修改前后局部。')
        from creative_quality import STATUSES,_text
        if review.get('status') not in STATUSES:raise ValueError('区域复审状态无效。')
        _text(review.get('finding'))
        if review['status']=='satisfied' and region['changed_pixels']==0:raise ValueError('缺陷区像素未改变，不能声称已经修复。')
        if review['status']=='satisfied' and region['before_covered_pixels']>=16 and region['after_covered_pixels']<region['before_covered_pixels']*.25:raise ValueError('缺陷区主体被移走或清空；不能以像素改变冒充修复。先修正取景或结构再复审。')
        if review['status']!='satisfied':_text(review.get('repair'))
        statuses.append(review['status'])
    return statuses


def validate_canvas_fit(value,source,canvas):
    """An explicitly inspected alpha crop and contain export, not content redraw."""
    if not isinstance(value,dict) or set(value)!={'source_sha256','source_box','target_box'}:raise ValueError('画布修整需要已登记来源SHA、源像素框和目标像素框。')
    raw=next((f for f in source['files'] if f['sha256']==value['source_sha256'] and f['format']=='png'),None)
    if not raw:raise ValueError('只能修整本候选已保存的真实PNG来源，不读取任意路径。')
    with Image.open(raw['file']) as im:size=im.size
    for key,bounds in [('source_box',size),('target_box',canvas)]:
        b=value[key]
        if not isinstance(b,list) or len(b)!=4 or any(type(v) is not int for v in b) or not 0<=b[0]<b[2]<=bounds[0] or not 0<=b[1]<b[3]<=bounds[1]:raise ValueError('画布修整的像素框越界。')
    from creative_quality import verify_files
    verify_files([raw])
    with Image.open(raw['file']) as im:
        import numpy as np
        alpha=np.array(im.convert('RGBA').getchannel('A'));outside=np.ones(alpha.shape,dtype=bool);b=value['source_box'];outside[b[1]:b[3],b[0]:b[2]]=False
        if outside.any() and int(alpha[outside].max())>16:raise ValueError('声明的裁框会丢弃明显可见主体；内容缺失必须重新编辑，不能靠裁切。')
    return raw


def fit_candidate(app,run,node,item,project,parent):
    """Reuse Pillow uniform containment on a known returned raster only."""
    from PIL import ImageOps
    import PIL
    from creative_quality import verify_files
    from code_assets import code_asset
    from workflow_composition import _create_external
    from external_steps import operate
    verify_files(parent['files']);spec=node['parameters']['canvas_fit'];raw=validate_canvas_fit(spec,parent,item['canvas'])
    with Image.open(raw['file']) as im:source=im.convert('RGBA')
    source_box=spec['source_box'];target=spec['target_box'];body=source.crop(source_box)
    # Explicit clipping is an export decision. Count the discarded alpha so the
    # Agent must explain it; no claim of source or outside RGBA invariance.
    import numpy as np
    alpha=np.array(source.getchannel('A'));outside=np.ones(alpha.shape,dtype=bool);outside[source_box[1]:source_box[3],source_box[0]:source_box[2]]=False
    max_discarded=int(alpha[outside].max()) if outside.any() else 0
    if max_discarded>16:raise ValueError('声明的裁框会丢弃明显可见主体；内容缺失必须重新编辑，不能靠裁切。')
    fitted=ImageOps.contain(body,(target[2]-target[0],target[3]-target[1]),Image.Resampling.LANCZOS)
    offset=(target[0]+(target[2]-target[0]-fitted.width)//2,target[1]+(target[3]-target[1]-fitted.height)//2)
    output=Image.new('RGBA',tuple(item['canvas']));output.alpha_composite(fitted,offset)
    row=_create_external(app,run,node,item,project);claim=operate(app.store,project['id'],'claim',row['id'],owner='native-canvas-fit',scene_id=row['id'],session_id=run['id'])
    folder=app.root/'workflow-results'/run['id']/node['id'];folder.mkdir(parents=True,exist_ok=False)
    output.save(folder/'master.png');small=Image.new('RGBA',tuple(item['display_size']));view=ImageOps.contain(output,small.size,Image.Resampling.LANCZOS);small.alpha_composite(view,((small.width-view.width)//2,(small.height-view.height)//2));small.save(folder/'display.png')
    files=[dict(path=str(f.resolve()),sha256=hashlib.sha256(f.read_bytes()).hexdigest(),format='png') for f in (folder/'master.png',folder/'display.png')]
    receipt=dict(application='Pillow.ImageOps.contain',version=PIL.__version__,implementation_sha256=hashlib.sha256(code_asset('surface_refinement.py').read_bytes()).hexdigest(),operation_id=row['id'],canvas_fit=dict(spec,fitted_size=list(fitted.size),offset=list(offset),output_size=item['canvas'],max_discarded_alpha=max_discarded,discarded_nonzero_alpha_pixels=int(((alpha>0)&outside).sum()),uniform_scale=True),outside_rgba_unchanged=False,model_calls=0,finding=node['parameters']['finding'])
    return operate(app.store,project['id'],'submit',row['id'],claim_token=claim['claim_token'],files=files,tool_receipt=receipt)
