"""Immutable, explicitly requested aesthetic critiques; never human approval."""
import copy
import hashlib
import json
import time
import uuid

from acceptance import image_fingerprint, make_review_record, review_status
from aesthetic_direction import digest, direction, guidance, rubric
from delivery_validation import selected_version, review_inputs, reference_dependencies


def snapshot(store, project, asset):
    version = selected_version(asset)
    if not version or version.get('demo'):raise ValueError('审美复核需要一张真实的候选图片。')
    data = store.file(project['id'], version['file']).read_bytes()
    fp = image_fingerprint(data)
    if not fp['decoded'] or (version.get('sha256') and fp['file_sha256'] != version['sha256']):
        raise ValueError('审美复核图片损坏或被外部修改，请重新导入。')
    content, hard_criteria, references, context = review_inputs(store, project, asset, version)
    facts = {'asset_id': asset['id'], 'version_id': version['id'],
        'pixel_sha256': fp['pixel_sha256'], 'context': context,
        'direction': direction(project)['fingerprint'],
        'semantic_dependencies': reference_dependencies(project,asset),
        'hard_criteria': digest(hard_criteria), 'rubric': digest(rubric(project,asset)),
        'references': [image_fingerprint(item)['pixel_sha256'] for item in references]}
    return facts, data, references, content


def current_review(store, project, asset):
    try:facts, _, _, _ = snapshot(store, project, asset)
    except (ValueError, OSError, KeyError):return None
    return next((copy.deepcopy(row) for row in reversed(project.get('aesthetic_reviews', []))
        if row.get('snapshot_digest') == digest(facts) and not row.get('stale')), None)


def prepare(store, pid, aid):
    project = store.get(pid);asset = store.asset(project, aid)
    facts, data, references, content = snapshot(store, project, asset)
    # Explicit repeated clicks reuse the current record; incomplete advice is
    # visible and is never silently re-billed.
    existing = current_review(store, project, asset)
    if existing:return {'cached': existing}
    for previous in reversed(project.get('aesthetic_review_jobs', [])):
        if previous.get('snapshot_digest') != digest(facts) or not previous.get('receipt'):continue
        if previous['status']=='committed':
            record=next((row for row in reversed(project.get('aesthetic_reviews',[])) if row['job_id']==previous['job_id']),None)
            if record:return {'cached':copy.deepcopy(record)}
        else:
            receipt=json.loads(store.file(pid,previous['receipt']).read_text(encoding='utf-8'))
            return {'cached':commit(store,pid,previous['job_id'],receipt['assessment'])}
    prompt = ('请做独立审美复核，用户硬要求与技术验收是另外的维度。只评价这张候选及实际给出的参考。'
        '不要编造绝对美感分数或宣称已人工接受。优先提出2～4项影响最大的具体局部改进；没有依据时用uncertain。'
        '\n原始任务与交付上下文：\n' + content + '\n' + guidance(project))
    if len(prompt) > 16000:raise ValueError('审美复核输入过长，请精简设计说明；未调用模型。')
    job_id = uuid.uuid4().hex
    saved_candidate = 'aesthetic-inputs/' + job_id + '.png'
    candidate_path = store.file(pid, saved_candidate)
    candidate_path.parent.mkdir(parents=True, exist_ok=True);candidate_path.write_bytes(data)
    saved_references = []
    for index, item in enumerate(references):
        name = 'aesthetic-inputs/' + job_id + '-r' + str(index) + '.png'
        store.file(pid, name).write_bytes(item)
        saved_references.append({'file': name, 'sha256': hashlib.sha256(item).hexdigest()})
    job = {'schema': 1, 'job_id': job_id, 'asset_id': aid, 'kind': 'aesthetic_review',
        'created_at': time.time(), 'snapshot': facts, 'snapshot_digest': digest(facts),
        'candidate_file': saved_candidate, 'candidate_sha256': hashlib.sha256(data).hexdigest(),
        'reference_files': saved_references,
        'reference_pixel_hashes': facts['references'], 'prompt': prompt, 'criteria': rubric(project, asset),
        'status': 'prepared', 'advisory_only': True}
    def save(doc):
        doc.setdefault('aesthetic_review_jobs', []).append(copy.deepcopy(job))
        store.event(doc, '已准备独立审美复核；不改变硬要求检查或人工接受。')
    store.change(pid, save)
    return {'job': job, 'candidate': data, 'references': references}


def commit(store, pid, job_id, assessment):
    project = store.get(pid)
    job = next((row for row in project.get('aesthetic_review_jobs', []) if row['job_id'] == job_id), None)
    if not job:raise ValueError('审美复核任务不存在。')
    if job['status'] == 'committed':
        return next(copy.deepcopy(row) for row in project.get('aesthetic_reviews', []) if row['job_id'] == job_id)
    # A paid return must survive even if a local snapshot was removed. Save it
    # before any fallible image I/O; the original run can materialise this
    # receipt without another request.
    relative='aesthetic-receipts/'+job_id+'.json'
    path=store.file(pid,relative);path.parent.mkdir(parents=True,exist_ok=True)
    receipt=json.dumps({'assessment':assessment,'job_id':job_id},ensure_ascii=False)
    if path.exists():
        if path.read_text(encoding='utf-8')!=receipt:raise ValueError('此审美作业已有不同回执，原结果保留；不会覆盖或重新请求。')
    else:
        tmp=path.with_name(uuid.uuid4().hex+'.tmp');tmp.write_text(receipt,encoding='utf-8');tmp.replace(path)
    def retain(doc):
        current=next(row for row in doc['aesthetic_review_jobs'] if row['job_id']==job_id)
        current.update(receipt=relative,status='returned')
    store.change(pid,retain)
    asset = store.asset(project, job['asset_id'])
    # Read the original immutable candidate even if the user selected another
    # version while the model was responding. Late advice stays in history.
    errors=[]
    try:data=store.file(pid,job['candidate_file']).read_bytes()
    except OSError:data=b'';errors.append('candidate_snapshot_missing')
    changed = hashlib.sha256(data).hexdigest() != job['candidate_sha256']
    if changed:errors.append('candidate_snapshot_changed')
    references=[]
    for row in job['reference_files']:
        try:item=store.file(pid,row['file']).read_bytes()
        except OSError:item=b'';errors.append('reference_snapshot_missing')
        references.append(item)
        if hashlib.sha256(item).hexdigest()!=row['sha256']:
            changed=True;errors.append('reference_snapshot_changed')
    try:facts, _, _, _ = snapshot(store, project, asset)
    except (ValueError, OSError, KeyError):facts = {}
    stale = changed or digest(facts) != job['snapshot_digest']
    # Reference content used in the actual request is retained by its version
    # records. If it changed, this late record can only be historical.
    from acceptance import validate_assessment
    normalized=validate_assessment(assessment,job['criteria'])
    if errors:
        normalized['validation'].update(complete=False,status='incomplete')
        normalized['validation']['errors'].extend(errors)
    record = make_review_record(normalized, data, references, criteria=job['criteria'],
        context={'aesthetic_job_id': job_id})
    record.update(job_id=job_id, asset_id=job['asset_id'], version_id=job['snapshot']['version_id'],
        snapshot_digest=job['snapshot_digest'], snapshot=job['snapshot'], stale=stale,
        status=review_status(record), committed_at=time.time(), scope='aesthetic_advisory',
        response_receipt=relative, input_integrity_errors=errors)
    def save(doc):
        current = next(row for row in doc['aesthetic_review_jobs'] if row['job_id'] == job_id)
        if current['status'] == 'committed':return
        # Recheck selection/revisions under the transaction, not just before it.
        try:latest, _, _, _ = snapshot(store, doc, store.asset(doc, job['asset_id']))
        except (ValueError, OSError, KeyError):latest = {}
        record['stale'] = record['stale'] or digest(latest) != job['snapshot_digest']
        doc.setdefault('aesthetic_reviews', []).append(copy.deepcopy(record))
        current['status'] = 'committed'
        store.event(doc, '审美复核建议已保存；' + ('输入已变化，仅作历史参考。' if record['stale'] else '不代替硬要求检查或人工接受。'))
    store.change(pid, save)
    return next(copy.deepcopy(row) for row in store.get(pid)['aesthetic_reviews'] if row['job_id'] == job_id)
