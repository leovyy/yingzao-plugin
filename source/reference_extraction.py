"""One source-bound host vision extraction per local reference; no paid API."""
import hashlib,io,json,time,uuid
from PIL import Image
from aesthetic_library import database,get,_save,image_path,PROMPT,commit_analysis

def prepare(app,ident,project_id=None,expected_revision=None):
    with database(app.root) as db:
        db.execute('BEGIN IMMEDIATE')
        found=db.execute("SELECT document FROM cases WHERE id=? AND scope IN ('global',?)",(ident,project_id or 'global')).fetchone()
        if not found:raise ValueError('案例不存在或不属于当前范围。')
        row=json.loads(found[0])
        if row.get('analysis'):return dict(case_id=ident,status='analyzed',analysis=row['analysis'],reused=True,model_calls=0)
        old=row.get('analysis_job')
        if old and old.get('backend')!='host_reference_extraction':raise ValueError('已有原分析请求，请先核对原状态，不重复派发。')
        if not old:
            if row['revision']!=expected_revision:raise ValueError('案例已变化，请刷新。')
            row['revision']+=1
            old=dict(id=uuid.uuid4().hex,status='pending',backend='host_reference_extraction',created_at=time.time(),
                original_sha256=row['sha256'],case_revision=row['revision'],recognition_version=2)
            row.update(analysis_job=old,status='waiting_agent');_save(db,row)
        source=image_path(app.root,row,False,db=db)
        with Image.open(source) as original:
            preview=original.convert('RGBA');preview.thumbnail((1536,1536));stream=io.BytesIO();preview.save(stream,'PNG')
        pixels=stream.getvalue();view_sha=hashlib.sha256(pixels).hexdigest()
        old['inspection_sha256']=view_sha;_save(db,row)
    import base64
    from reference_grounding import recognition_instruction
    return dict(case_id=ident,case_revision=row['revision'],job_id=old['id'],original_sha256=row['sha256'],
        inspection_sha256=view_sha,original_path=str(source),inspection_size=list(preview.size),original_size=row['size'],
        status='awaiting_host_inspection',instruction=PROMPT+'\n新版识别约定优先：'+recognition_instruction()+'\n先实际查看图像；原尺寸不清楚时查看original_path，观察写无法确定。调用commit_extraction提交，不推定用户喜欢。',
        inspection_image=dict(type='image',mimeType='image/png',data=base64.b64encode(pixels).decode()),model_calls=0,cloud_uploads=0)

def commit(app,ident,project_id,job_id,analysis,expected_revision,inspection_sha256):
    row=get(app.root,ident,project_id);job=row.get('analysis_job') or {}
    if job.get('backend')!='host_reference_extraction' or job.get('id')!=job_id:raise ValueError('分析回执不属于当前原图。')
    if job.get('inspection_sha256')!=inspection_sha256 or job.get('original_sha256')!=row['sha256']:raise ValueError('分析图像指纹不符。')
    if job.get('status')!='completed' and row['revision']!=expected_revision:raise ValueError('分析期间案例或偏好发生变化，请重新读取。')
    saved=commit_analysis(app.root,ident,job_id,analysis,dict(backend='host_agent',evidence='actual_image_inspection',inspection_sha256=inspection_sha256,human_preference_inferred=False))
    return dict(case_id=ident,status='analyzed',revision=saved['revision'],model_calls=0,cloud_uploads=0,
        user_preference=saved['user_preference'],message='设计观察已进入本地检索；候选特征须由用户点选，未转为长期偏好。')
