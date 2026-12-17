"""Explicitly map saved model return pieces; never guess a grid or call a model."""
import json,time
from PIL import Image,ImageOps
from open_source_jobs import sha
from open_source_tools import digest

def apply(bridge,run_id,job_id,expected_sha256,mappings):
    run=bridge._get_run(run_id);job=bridge.broker.get(job_id);binding=job['payload'].get('cutgen_batch_binding')
    if job['run_id']!=run_id or not binding or job['status']!='completed':raise ValueError('仅能处理当前执行已保存的批次原返。')
    if any(j['status'] in ('pending','claimed','dispatched','uncertain') for j in bridge.broker.list(run_id)):raise ValueError('先核对原执行中未结算的模型作业。')
    saved=job.get('result',{}).get('image',{})
    if saved.get('sha256')!=expected_sha256 or sha(__import__('pathlib').Path(saved['path']))!=expected_sha256:raise ValueError('批次原返指纹不符。')
    key=digest(dict(raw=expected_sha256,mappings=mappings));prior=job.get('cutgen_donor_receipt')
    if prior:
        if prior['mapping_digest']!=key:raise ValueError('该原返已按另一组明确映射回贴。')
        return dict(prior,idempotent=True)
    if job.get('local_apply',{}).get('status')!='failed':raise ValueError('本操作用于原返已保存、严格图集回贴失败的作业。')
    bridge._idle_action(run_id,local_retry_of=job_id)
    if not bridge.store.get(run['project_id']).get('pause_requested'):raise ValueError('先暂停原项目，再回贴已保存原返。')
    if not isinstance(mappings,list) or any(not isinstance(m,dict) or set(m)!={'slice_id','donor_box','fit'} for m in mappings):raise ValueError('逐件明确指定 slice_id、donor_box 和 fit。')
    if len(mappings)!=len(binding['items']) or len({m['slice_id'] for m in mappings})!=len(mappings) or {m['slice_id'] for m in mappings}!={e['slice_id'] for e in binding['items']}:raise ValueError('必须逐件覆盖本批素材，不能重复或遗漏。')
    with Image.open(saved['path']) as image:
        if image.format!='PNG':raise ValueError('保留的原返必须为 PNG。')
        raw=image.convert('RGBA')
    atlas=Image.new('RGBA',tuple(binding['canvas']));entries={e['slice_id']:e for e in binding['items']}
    boxes=[]
    for mapping in mappings:
        box=mapping['donor_box'];entry=entries[mapping['slice_id']];size=tuple(entry['size'])
        if not isinstance(box,list) or len(box)!=4 or any(type(v) is not int for v in box) or not 0<=box[0]<box[2]<=raw.width or not 0<=box[1]<box[3]<=raw.height:raise ValueError('donor_box 越过实际原返像素范围。')
        if any(max(box[0],b[0])<min(box[2],b[2]) and max(box[1],b[1])<min(box[3],b[3]) for b in boxes):raise ValueError('不同素材的原返范围不可重复重叠。')
        boxes.append(box);piece=raw.crop(box);mode=mapping['fit']
        if mode=='exact':
            if piece.size!=size:raise ValueError('exact 映射要求原返分件与本件原生像素相同。')
        elif mode=='contain':piece=ImageOps.pad(piece,size,method=Image.Resampling.LANCZOS,color=(0,0,0,0))
        elif mode=='cover':piece=ImageOps.fit(piece,size,method=Image.Resampling.LANCZOS)
        else:raise ValueError('fit 仅支持 exact、contain、cover；缩放仅在逐件明确选择后执行。')
        atlas.paste(piece,tuple(entry['atlas_box'][:2]))
    provenance=dict(raw_sha256=expected_sha256,raw_size=list(raw.size),mapping_digest=key,mappings=mappings,model_calls=0)
    from cutgen_batch import finish_batch
    old_lease=bridge.store.execution_lease(run['project_id']);bridge.store.acquire_execution(run['project_id'],run_id,'host_session')
    try:local=finish_batch(bridge,job,job,_mapped_atlas=atlas,_mapping=provenance)
    finally:
        if not old_lease:bridge.store.release_execution(run['project_id'],run_id,force=True)
    receipt=dict(status='completed',mapping_digest=key,mapping=provenance,piece_count=len(mappings),accepted=False,model_calls=0,at=time.time())
    with bridge.broker.connection() as db:
        db.execute('BEGIN IMMEDIATE');current=json.loads(db.execute('SELECT document FROM jobs WHERE id=?',(job_id,)).fetchone()[0])
        if current['status']!='completed' or current['result']['image']['sha256']!=expected_sha256:raise ValueError('原作业状态改变，已保存本地候选，请核对后继续。')
        current['cutgen_donor_receipt']=receipt;current['local_apply']=dict(status='completed',result=local,method='explicit_saved_donor',model_calls=0)
        db.execute('UPDATE jobs SET document=? WHERE id=?',(json.dumps(current,ensure_ascii=False),job_id))
    return receipt
