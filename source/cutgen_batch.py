"""One host image job repairs multiple native-size pieces through a declared atlas.

Every piece retains its own binary repair mask. Returned atlas geometry is
strict; wrong-size originals are saved by the broker but never stretched.
"""
import copy,hashlib,io,json,time,uuid
from pathlib import Path
from PIL import Image,ImageDraw
from collaboration_actions import session
from cutgen_workflow import pixels,difference
from open_source_jobs import sha,write
from open_source_tools import digest

CANVAS=(1536,1024)

def request_batch(bridge,run_id,session_id,items,expected_revision,prompt,grid=None,retry_of=None):
    run=bridge._get_run(run_id)
    grid=grid or [3,4]
    request_key=digest(dict(run_id=run_id,session_id=session_id,items=items,expected_revision=expected_revision,prompt=prompt,grid=grid,retry_of=retry_of))
    jobs=bridge.broker.list(run_id)
    previous=next((j for j in reversed(jobs) if j['payload'].get('cutgen_batch_binding',{}).get('request_digest')==request_key),None)
    if previous:
        if retry_of:record_retry(bridge,run_id,retry_of,previous)
        return dict(job_id=previous['id'],run_id=run_id,status=previous['status'],local_apply=previous.get('local_apply'),piece_count=len(previous['payload']['cutgen_batch_binding']['items']),idempotent=True,model_calls_submitted=0)
    if any(j['status'] in ('pending','claimed','dispatched','uncertain') for j in jobs):
        raise ValueError('原运行仍有排队或未核对作业；先核对原请求，不能并行派发旧请求与新批次。')
    if retry_of:
        old=bridge.broker.get(retry_of);scope=old['payload'].get('cutgen_batch_binding') or old['payload'].get('cutgen_binding',{})
        required={i['slice_id'] for i in scope.get('items',[])} if scope.get('items') else {scope.get('asset_id')}
        if old['run_id']!=run_id or scope.get('session_id')!=session_id or not required<={i['slice_id'] for i in items}:raise ValueError('重试必须覆盖原批次相同会话中的全部失败素材。')
    run=bridge._idle_action(run_id,local_retry_of=retry_of)
    if not bridge.store.get(run['project_id']).get('pause_requested'):raise ValueError('先暂停原项目，再安排明确的批次补图。')
    if not isinstance(prompt,str) or not 1<=len(prompt)<=20000:raise ValueError('批次补图需要明确说明。')
    if type(expected_revision) is not int or not isinstance(items,list) or not 1<=len(items)<=16:raise ValueError('请提供会话版本及1～16个明确选区。')
    if not isinstance(grid,list) or len(grid)!=2 or any(type(n) is not int or not 1<=n<=4 for n in grid) or grid[0]*grid[1]<len(items):raise ValueError('图集网格为1～4行列，须容纳全部素材。')
    if any(not isinstance(x,dict) or set(x)!={'slice_id','base_sha256','repair_boxes'} for x in items):raise ValueError('每件需要slice_id、base_sha256和本件repair_boxes。')
    if len({x['slice_id'] for x in items})!=len(items):raise ValueError('同件素材不能在一个批次中重复。')
    cut=session(bridge,session_id)
    with cut.connection() as db:
        db.execute('BEGIN IMMEDIATE');doc=json.loads(db.execute('SELECT document FROM session WHERE id=1').fetchone()[0])
        if doc['revision']!=expected_revision:raise ValueError('切图会话已改变，请重新核对本批选区。')
        cut.check_source();rows={r['id']:r for r in doc['regions']};atlas=Image.new('RGBA',CANVAS);mask_atlas=Image.new('L',CANVAS);bound=[]
        for index,item in enumerate(items):
            row=rows.get(item['slice_id']);output=(row or {}).get('output')
            if not output or output['sha256']!=item['base_sha256']:raise ValueError('所选素材基准已改变。')
            source=cut.folder/output['file']
            if sha(source)!=output['sha256']:raise ValueError('素材文件指纹变化。')
            with Image.open(source) as original:base=original.convert('RGBA')
            width,height=base.size;mask=Image.new('L',base.size);draw=ImageDraw.Draw(mask);boxes=item['repair_boxes']
            if not isinstance(boxes,list) or not 1<=len(boxes)<=128:raise ValueError('每件须有1～128个明确修补框。')
            for box in boxes:
                if not isinstance(box,list) or len(box)!=4 or any(type(v) is not int for v in box) or not 0<=box[0]<box[2]<=width or not 0<=box[1]<box[3]<=height:raise ValueError('修补框必须为本件原生像素半开矩形。')
                draw.rectangle((box[0],box[1],box[2]-1,box[3]-1),fill=255)
            col=index%grid[0];line=index//grid[0];x0=col*CANVAS[0]//grid[0];x1=(col+1)*CANVAS[0]//grid[0];y0=line*CANVAS[1]//grid[1];y1=(line+1)*CANVAS[1]//grid[1]
            if width>x1-x0 or height>y1-y0:raise ValueError('单件超出所选网格单元；请选择较少行列，不会缩放原件。')
            left=x0+(x1-x0-width)//2;top=y0+(y1-y0-height)//2;box=[left,top,left+width,top+height]
            atlas.paste(base,(left,top));mask_atlas.paste(mask,(left,top))
            entry=dict(slice_id=row['id'],name=row['name'],base_sha256=output['sha256'],spec_digest=row['spec_digest'],size=[width,height],source_box=row['box'],atlas_box=box,repair_boxes=copy.deepcopy(boxes))
            encoded=io.BytesIO();mask.save(encoded,'PNG');entry['mask_sha256']=hashlib.sha256(encoded.getvalue()).hexdigest();entry['_mask_bytes']=encoded.getvalue();bound.append(entry)
        identity=digest(dict(source=doc['source_sha256'],revision=expected_revision,items=items,grid=grid,prompt=prompt));folder=cut.folder/'batch-repairs'/identity;folder.mkdir(parents=True,exist_ok=True)
        atlas_file=folder/'reference.png';atlas.save(atlas_file);mask_file=folder/'repair-mask.png';mask_atlas.save(mask_file)
        for index,entry in enumerate(bound):
            path=folder/('mask-'+str(index)+'.png');path.write_bytes(entry.pop('_mask_bytes'));entry['mask_file']=path.relative_to(cut.folder).as_posix()
        binding=dict(session_id=session_id,source_sha256=doc['source_sha256'],expected_revision=expected_revision,canvas=list(CANVAS),grid=grid,items=bound,request_digest=request_key)
        reference=bridge.broker.store_image(atlas_file.read_bytes());reference.update(role='target',roles=['target'])
        repair_mask=bridge.broker.store_image(mask_file.read_bytes());repair_mask.update(role='repair_mask',roles=['repair_mask'])
        layout=[dict(name=e['name'],native_size=e['size'],atlas_box=e['atlas_box'],repair_boxes=e['repair_boxes']) for e in bound]
        instructions=prompt+'\n输出一张1536×1024透明PNG图集。每件保持原生尺寸和下面的精确atlas_box，不重新排版、不合成整条HUD、不在图中写标签。第二张图为修补区域说明；白色范围内修补，黑色范围为保护像素。各格独立，还原正确造型，不在形状不同的格子间复制同一图。未使用的格子保持透明。原返尺寸不符将保留文件并拒绝回贴。\n'+json.dumps(layout,ensure_ascii=False)
        payload=dict(prompt=instructions,size='1536x1024',retry_of=retry_of,images=[reference,repair_mask],expected_result={'image':'当前宿主生图工具实际返回的1536x1024透明PNG；保存原返后提交。'},cutgen_batch_binding=binding)
        old_lease=bridge.store.execution_lease(run['project_id']);bridge.store.acquire_execution(run['project_id'],run_id,'host_session',sticky=True)
        from prompt_image_jobs import submit
        try:job=submit(bridge,run,payload,run_id+':cutgen-batch:'+request_key)
        except Exception:
            if not old_lease:bridge.store.release_execution(run['project_id'],run_id,force=True)
            raise
        if retry_of:record_retry(bridge,run_id,retry_of,job)
        write(folder/'request.json',dict(job_id=job['id'],binding=binding,reference_sha256=sha(atlas_file),mask_sha256=sha(mask_file)))
        return dict(job_id=job['id'],run_id=run_id,status=job['status'],piece_count=len(bound),atlas_path=str(atlas_file),mask_path=str(mask_file),binding=binding,model_calls_submitted=0)


def record_retry(bridge,run_id,old_id,new):
    with bridge.broker.connection() as db:
        db.execute('BEGIN IMMEDIATE');raw=db.execute('SELECT document FROM jobs WHERE id=?',(old_id,)).fetchone()
        if not raw:raise ValueError('原修补作业不存在。')
        old=json.loads(raw[0])
        from prompt_image_jobs import retryable_unsubmitted
        eligible=old['status']=='completed' and old.get('local_apply',{}).get('status')=='failed' or retryable_unsubmitted(old)
        if old['run_id']!=run_id or not eligible or new['payload'].get('retry_of')!=old_id:raise ValueError('修补重试关系不匹配，原结果未改写。')
        if retryable_unsubmitted(old):old['prompt_retry_job_id']=new['id']
        else:old['local_apply'].update(retry_job_id=new['id'],resolution='explicit_retry_submitted')
        db.execute('UPDATE jobs SET document=? WHERE id=?',(json.dumps(old,ensure_ascii=False),old_id))

def finish_batch(bridge,job,saved,*,_mapped_atlas=None,_mapping=None):
    cut=session(bridge,job['payload']['cutgen_batch_binding']['session_id'])
    with cut.edit_scope('批量补图回贴'):
        return _finish_batch(bridge,job,saved,_mapped_atlas=_mapped_atlas,_mapping=_mapping,_cut=cut)

def _finish_batch(bridge,job,saved,*,_mapped_atlas=None,_mapping=None,_cut=None):
    binding=job['payload']['cutgen_batch_binding'];cut=_cut or session(bridge,binding['session_id']);source=Path(saved['result']['image']['path']);fingerprint=sha(source)
    if fingerprint!=saved['result']['image']['sha256']:raise ValueError('批次原返指纹改变。')
    if job.get('cutgen_donor_receipt') and _mapped_atlas is None:return dict(idempotent=True,explicit_donor=True)
    if _mapped_atlas is not None:
        if list(_mapped_atlas.size)!=binding['canvas'] or not _mapping:raise ValueError('明确映射图集无效。')
        atlas=_mapped_atlas
    else:
        with Image.open(source) as image:
            image.load()
            if image.format!='PNG' or list(image.size)!=binding['canvas']:raise ValueError('批次原返必须符合声明的1536×1024图集；原返已保留，未拉伸或自动裁猜。')
            atlas=image.convert('RGBA')
    with cut.connection() as db:
        if not db.in_transaction:db.execute('BEGIN IMMEDIATE')
        doc=json.loads(db.execute('SELECT document FROM session WHERE id=1').fetchone()[0]);cut.check_source()
        if doc['source_sha256']!=binding['source_sha256']:raise ValueError('原设计图变化，未回贴。')
        rows={r['id']:r for r in doc['regions']}
        if all(rows.get(i['slice_id'],{}).get('output',{}).get('generated_job_id')==job['id'] and rows[i['slice_id']]['output'].get('generated_atlas_sha256')==fingerprint for i in binding['items']):return dict(idempotent=True)
        prepared=[]
        for entry in binding['items']:
            row=rows.get(entry['slice_id']);output=(row or {}).get('output',{})
            if not row or row['spec_digest']!=entry['spec_digest'] or output.get('sha256')!=entry['base_sha256']:raise ValueError('等待期间有素材已改变，整批未回贴；原返保留。')
            base_file=cut.folder/output['file'];mask_file=cut.folder/entry['mask_file']
            if sha(base_file)!=entry['base_sha256'] or sha(mask_file)!=entry['mask_sha256']:raise ValueError('本批基准或修补蒙版已变化，整批未回贴。')
            with Image.open(base_file) as image:base=image.convert('RGBA')
            with Image.open(mask_file) as image:mask=image.convert('L')
            if list(base.size)!=entry['size'] or mask.size!=base.size:raise ValueError('本件尺寸变化，整批未回贴。')
            donor=atlas.crop(entry['atlas_box']);result=Image.composite(donor,base,mask);protected=mask.point(lambda n:255 if n==0 else 0)
            protection=difference(base,result,protected) if protected.getbbox() else None
            if protection and not protection['pixel_exact']:raise ValueError('保护像素发生变化，整批未回贴。')
            destination=cut.folder/'candidates'/(row['id']+'-batch-'+digest([job['id'],fingerprint,entry])[:16]+'.png');result.save(destination)
            receipt=dict(file=destination.relative_to(cut.folder).as_posix(),sha256=sha(destination),rgba_sha256=pixels(result),size=list(result.size),method='batch_cut_and_generate',state='needs_review',
                source_sha256=doc['source_sha256'],source_box=row['box'],generated_source_sha256=fingerprint,generated_atlas_sha256=fingerprint,generated_atlas_box=entry['atlas_box'],generated_job_id=job['id'],
                protected_pixel_check=protection,provenance=copy.deepcopy(saved['result'].get('provenance')),explicit_donor_mapping=copy.deepcopy(_mapping),created_at=time.time())
            prepared.append((row['id'],receipt))
        # Publish every row in one session transaction. Files stay immutable.
        for ident,receipt in prepared:
            row=rows[ident];row.setdefault('history',[]).append(row['output']);row['output']=receipt
        doc.update(revision=doc['revision']+1,updated_at=time.time());db.execute('UPDATE session SET revision=?,document=? WHERE id=1',(doc['revision'],json.dumps(doc,ensure_ascii=False)))
    cut.reconstruction();return dict(piece_count=len(prepared),model_calls=0,idempotent=False)
