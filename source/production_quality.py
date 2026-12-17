"""Human style baselines and version-bound set review jobs for either backend.

This module prepares/persists facts and checklists; it never calls a model or
claims that a contact sheet, repeated issue, or human approval proves quality.
"""
import copy
import hashlib
import json
import re
import time
import uuid

from acceptance import build_criteria, image_fingerprint, make_review_record, review_status, validate_assessment

STYLE_FIELDS = ('palette', 'materials', 'light_direction', 'perspective', 'line_weight', 'relative_scale', 'detail_density')


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _selected(asset):
    return next((row for row in asset.get('versions', []) if row['id'] == asset.get('current_version')), None)


def _read(store, pid, version):
    data = store.file(pid, version['file']).read_bytes()
    fingerprint = image_fingerprint(data)
    if not fingerprint['decoded']:
        raise ValueError('质量检查源图片不能解码。')
    if version.get('sha256') and fingerprint['file_sha256'] != version['sha256']:
        raise ValueError('质量检查源文件被外部修改，请重新导入。')
    return data, fingerprint


def save_style_baseline(store, pid, *, source_asset_id=None, source_design_id=None,
                        source_version_id=None, confirmed=False, rules=None, notes=''):
    """Copy an explicitly human-confirmed image into immutable baseline history."""
    if confirmed is not True:
        raise ValueError('风格基准需要人工明确确认，模型建议不能代替确认。')
    if bool(source_asset_id) == bool(source_design_id):
        raise ValueError('请选择一张素材版本或一张整体设计作为基准。')
    rules = dict(rules or {})
    if set(rules) - set(STYLE_FIELDS) or any(not isinstance(v, str) or len(v) > 500 for v in rules.values()):
        raise ValueError('风格规则字段无效，每项最多500字。')
    if not isinstance(notes, str) or len(notes) > 2000:
        raise ValueError('风格基准说明最多2000字。')
    project = store.get(pid)
    if source_asset_id:
        asset = store.asset(project, source_asset_id)
        version_id = source_version_id or asset['current_version']
        version = next((row for row in asset['versions'] if row['id'] == version_id), None)
    else:
        version = next((row for row in project.get('design_versions', []) if row['id'] == source_design_id), None)
    if not version or version.get('demo'):
        raise ValueError('风格基准须为实际保存的图片，不能用演示占位图。')
    data, fingerprint = _read(store, pid, version)
    ident = uuid.uuid4().hex
    relative = 'style-baselines/' + ident + '.png'
    path = store.file(pid, relative);path.parent.mkdir(parents=True, exist_ok=True);path.write_bytes(data)
    baseline = {'schema': 1, 'id': ident, 'file': relative, 'sha256': fingerprint['file_sha256'],
                'pixel_sha256': fingerprint['pixel_sha256'], 'size': fingerprint['size'],
                'source_asset_id': source_asset_id, 'source_version_id': version['id'],
                'source_design_id': source_design_id, 'rules': rules, 'notes': notes,
                'confirmed_by': 'human', 'confirmed_at': time.time(), 'input_revision': project['input_revision']}
    def apply(doc):
        if doc['input_revision'] != project['input_revision']:
            raise ValueError('确认期间项目需求已变化，请重新选择风格基准。')
        doc.setdefault('style_baselines', []).append(copy.deepcopy(baseline))
        doc['style_baseline_id'] = ident
        doc['style_revision'] = doc.get('style_revision', 0) + 1
        store.event(doc, '已人工确认风格基准；旧基准和作品保留，整套一致性需要按新基准复核。')
    store.change(pid, apply)
    return baseline


def get_style_baseline(store, project):
    ident = project.get('style_baseline_id')
    if not ident:
        return None
    baseline = next((row for row in project.get('style_baselines', []) if row['id'] == ident), None)
    if not baseline:
        raise ValueError('当前风格基准记录缺失。')
    _read(store, project['id'], baseline)
    return copy.deepcopy(baseline)


def rework_reference_plan(store, project, asset, *, include_current=True,
                          include_baseline=True, reference_ids=None, max_images=4):
    """Explicitly choose base/style/other roles; never silently drop a reference."""
    if type(max_images) is not int or not 1 <= max_images <= 6:
        raise ValueError('参考图预算须为1～6张。')
    images = []
    def add(version, role, ident):
        _, fingerprint = _read(store, project['id'], version)
        previous = next((row for row in images if row['pixel_sha256'] == fingerprint['pixel_sha256']), None)
        if previous:
            if role not in previous['roles']:previous['roles'].append(role)
            previous['source_ids'].append(ident)
        else:
            images.append({'file': version['file'], 'roles': [role], 'source_ids': [ident],
                           'sha256': fingerprint['file_sha256'], 'pixel_sha256': fingerprint['pixel_sha256']})
    current = _selected(asset)
    if include_current and current and not current.get('demo'):
        add(current, 'target', current['id'])
    baseline = get_style_baseline(store, project) if include_baseline else None
    if baseline:
        add(baseline, 'style_baseline', baseline['id'])
    ids = asset.get('reference_ids', []) if reference_ids is None else reference_ids
    if not isinstance(ids, (list, tuple)) or len(set(ids)) != len(ids):
        raise ValueError('参考图选择不能重复。')
    mapping = {row['id']: row for row in project['attachments']}
    for ident in ids:
        if ident not in mapping:
            raise ValueError('参考图已不存在，请重新选择。')
        add(mapping[ident], mapping[ident]['role'], ident)
    if len(images) > max_images:
        raise ValueError('当前底图、风格基准和参考共需' + str(len(images)) + '张，超过本轮参考预算' + str(max_images) + '张；请明确选择保留哪些参考。')
    return {'schema': 1, 'baseline_id': baseline['id'] if baseline else None,
            'include_current': bool(include_current), 'include_baseline': bool(include_baseline),
            'images': images, 'omitted': []}


def _snapshot(store, project, asset_ids=None):
    ids = list(asset_ids) if asset_ids is not None else [row['id'] for row in project['assets']]
    if not ids or len(ids) > 256 or len(set(ids)) != len(ids):
        raise ValueError('整套检查须选择1～256件不同素材。')
    assets = []
    for ident in ids:
        asset = store.asset(project, ident);version = _selected(asset)
        if not version or version.get('demo'):
            raise ValueError('整套检查缺少真实图片：' + asset['name'])
        _, fingerprint = _read(store, project['id'], version)
        assets.append({'asset_id': ident, 'name': asset['name'], 'kind': asset['kind'],
                       'version_id': version['id'], 'file': version['file'],
                       'pixel_sha256': fingerprint['pixel_sha256'], 'sha256': fingerprint['file_sha256'],
                       'actual_size': fingerprint['size'], 'delivery_size': asset.get('delivery_size', asset['size']),
                       'transparent_required': asset['transparent'], 'matrix':copy.deepcopy(asset.get('matrix'))})
    baseline = get_style_baseline(store, project)
    facts = {'input_revision': project['input_revision'], 'style_revision': project.get('style_revision', 0),
             'style': project['style'] or project.get('inferred_style', ''),
             'baseline_id': baseline['id'] if baseline else None,
             'baseline_pixel_sha256': baseline['pixel_sha256'] if baseline else None,
             'assets': assets}
    return facts, baseline


def prepare_set_review(store, pid, asset_ids=None):
    """Persist a model-neutral review job and reuse the existing overview renderer."""
    project = store.get(pid);snapshot, baseline = _snapshot(store, project, asset_ids)
    if len(snapshot['assets']) > 24:
        raise ValueError('超过24件请使用分组整套检查，保持每张图可辨认。')
    from production_overview import overview
    sheet = overview(store, pid, include_ids=True, asset_ids=[row['asset_id'] for row in snapshot['assets']])
    relative = sheet.relative_to(store.directory(pid).resolve()).as_posix()
    labels = [{'cell': index + 1, 'asset_id': row['asset_id'], 'name': row['name'], 'kind': row['kind'],
               'actual_size': row['actual_size'], 'delivery_size': row['delivery_size']} for index, row in enumerate(snapshot['assets'])]
    prompt = ('请检查同一套素材的一致性。第一张是带asset_id标签的本机总览，不是实际游戏界面；'
              '若有第二张，它是人工确认的风格基准。只报告可见差异，缩略图无法判断时用uncertain，不虚构质量分数。'
              '\n统一风格：' + snapshot['style'] + '\n素材映射：' + json.dumps(labels, ensure_ascii=False) +
              '\n基准规则：' + json.dumps(baseline['rules'] if baseline else {}, ensure_ascii=False))
    families=[{'asset_id':row['asset_id'],'family':row['matrix']['family'],'axes':row['matrix']['axes']}
              for row in snapshot['assets'] if row.get('matrix')]
    if families:prompt+='\n矩阵家族：'+json.dumps(families,ensure_ascii=False)+'。不同主题/稀有度的明确差异应保留；同家族各状态只改变要求的状态表现。'
    from aesthetic_direction import guidance,rubric
    if guidance(project):prompt+='\n'+guidance(project)
    criteria = build_criteria(prompt, ['同套素材视角与透视一致，用户明确要求的差异除外',
        '配色与材质符合统一风格和已给定基准', '光照方向、边框或线条风格在同组中一致',
        '相同按钮不同状态的形状、尺寸与图文对齐保持一致',
        '每个可见问题在证据中列出关联asset_id；无法辨认不得猜测'])
    if guidance(project):criteria.extend(rubric(project))
    job = {'schema': 1, 'job_id': uuid.uuid4().hex, 'kind': 'set_review', 'project_id': pid,
           'created_at': time.time(), 'snapshot': snapshot, 'snapshot_digest': _digest(snapshot),
           'contact_sheet': relative, 'contact_sheet_sha256': hashlib.sha256(sheet.read_bytes()).hexdigest(),
           'reference_files': [baseline['file']] if baseline else [],
           'reference_hashes': [baseline['sha256']] if baseline else [], 'criteria': criteria,
           'prompt': prompt, 'asset_map': labels, 'advisory_only': True, 'status': 'prepared'}
    def save(doc):
        doc.setdefault('set_review_jobs', []).append(copy.deepcopy(job))
        store.event(doc, '已准备整套一致性检查输入；尚未调用模型或人工确认。')
    store.change(pid, save)
    return job


def commit_set_review(store, pid, job_id, assessment):
    """Retain late/invalid assessments while refusing to label them current/pass."""
    project = store.get(pid)
    job = next((row for row in project.get('set_review_jobs', []) if row['job_id'] == job_id), None)
    if not job:
        raise ValueError('整套审稿任务不存在。')
    if job.get('status') != 'prepared':
        return next(row for row in project.get('set_reviews', []) if row['job_id'] == job_id)
    integrity_errors = []
    try:sheet = store.file(pid, job['contact_sheet']).read_bytes()
    except OSError:sheet=b''
    if hashlib.sha256(sheet).hexdigest() != job['contact_sheet_sha256']:integrity_errors.append('contact_sheet_changed_or_missing')
    references = []
    for name, expected in zip(job['reference_files'],job['reference_hashes']):
        try:data=store.file(pid,name).read_bytes()
        except OSError:data=b''
        references.append(data)
        if hashlib.sha256(data).hexdigest()!=expected:integrity_errors.append('baseline_changed_or_missing')
    normalized = validate_assessment(assessment,job['criteria'])
    known_ids={row['asset_id'] for row in job['snapshot']['assets']}
    affected=set();assessment_errors=[]
    for criterion in normalized['criteria']:
        if criterion['status']!='not_satisfied':continue
        evidence_ids=set(re.findall(r'(?<![a-f0-9])[a-f0-9]{32}(?![a-f0-9])',criterion['evidence']))
        if not evidence_ids:assessment_errors.append('missing_affected_asset_ids')
        if evidence_ids-known_ids:assessment_errors.append('unknown_affected_asset_ids')
        affected.update(evidence_ids & known_ids)
    if integrity_errors or assessment_errors:
        normalized['validation']['complete']=False
        normalized['validation']['status']='incomplete'
        normalized['validation']['errors'].extend(integrity_errors+assessment_errors)
    record = make_review_record(normalized, sheet, references, criteria=job['criteria'], context={'job_id': job_id})
    record['affected_asset_ids']=sorted(affected)
    record['input_integrity_errors']=integrity_errors
    record.update(job_id=job_id, snapshot_digest=job['snapshot_digest'], snapshot=job['snapshot'],
                  scope='asset_set', quality_status=review_status(record), committed_at=time.time())
    def save(doc):
        current_job = next(row for row in doc['set_review_jobs'] if row['job_id'] == job_id)
        if current_job.get('status') != 'prepared':return
        try:
            current, _ = _snapshot(store, doc, [row['asset_id'] for row in job['snapshot']['assets']])
            record['stale'] = bool(integrity_errors) or _digest(current) != job['snapshot_digest']
        except (ValueError, OSError, KeyError):
            record['stale'] = True
        doc.setdefault('set_reviews', []).append(copy.deepcopy(record))
        current_job['status'] = 'committed'
        if not record['stale']:doc['current_set_review_job'] = job_id
        store.event(doc, '整套审稿已保存；' + ('输入已变化，仅保留历史结论。' if record['stale'] else '模型建议仍需人工核对。'))
    store.change(pid, save)
    return next(row for row in store.get(pid)['set_reviews'] if row['job_id'] == job_id)


def get_set_review(store, project, asset_ids=None):
    """Only a review bound to the current complete requested set is applicable."""
    try:snapshot,_=_snapshot(store,project,asset_ids)
    except (ValueError,OSError,KeyError):return None
    digest=_digest(snapshot)
    direct = next((copy.deepcopy(row) for row in reversed(project.get('set_reviews',[]))
                   if not row.get('stale') and row.get('snapshot_digest')==digest),None)
    if direct or len(snapshot['assets']) <= 24:return direct
    groups = set_review_groups(snapshot['assets'])
    records = [get_set_review(store, project, group) for group in groups]
    if any(row is None for row in records):return None
    statuses = {row['quality_status'] for row in records}
    status = next((value for value in ('incomplete','uncertain','not_satisfied') if value in statuses), 'satisfied')
    return {'schema':1, 'kind':'set_review_batch', 'snapshot_digest':digest,
            'snapshot':snapshot, 'quality_status':status, 'stale':False,
            'advisory_only':True, 'group_job_ids':[row['job_id'] for row in records],
            'affected_asset_ids':sorted({aid for row in records for aid in row.get('affected_asset_ids',[])}),
            'suggested_corrections':[{'asset_ids':row.get('affected_asset_ids',[]),
                'correction':validate_assessment(row.get('assessment'),row['expected_criteria']).get('suggested_correction','')}
                for row in records if row['quality_status']=='not_satisfied']}


def set_review_groups(assets):
    """Readable groups with common anchors and a separate cross-group pass.

    Every image appears at native-detail thumbnail scale. Stable representatives
    link groups; this never claims that a tiny 256-cell sheet proves consistency.
    """
    ids = [row['asset_id'] for row in assets]
    if len(ids) <= 24:return [ids]
    anchors = []
    for row in assets:
        if row['kind'] not in {a['kind'] for a in anchors} and len(anchors) < 4:anchors.append(row)
    anchor_ids = [row['asset_id'] for row in anchors]
    remaining = [aid for aid in ids if aid not in anchor_ids]
    width = 24-len(anchor_ids)
    chunks = [remaining[i:i+width] for i in range(0,len(remaining),width)]
    groups = [anchor_ids+chunk for chunk in chunks]
    representatives = list(dict.fromkeys(anchor_ids+[aid for chunk in chunks for aid in (chunk[0],chunk[-1])]))
    others = [aid for aid in representatives if aid not in anchor_ids]
    groups.extend(anchor_ids+others[i:i+width] for i in range(0,len(others),width))
    return list(dict.fromkeys(tuple(group) for group in groups))


def prepare_set_review_groups(store, pid):
    project = store.get(pid)
    snapshot, _ = _snapshot(store, project)
    return [list(group) for group in set_review_groups(snapshot['assets'])]


def candidate_evidence(task, artifact):
    """Use complete, content-bound evidence only; no aesthetic numeric score."""
    record = next((row for row in reversed(task.get('visual_reviews',[]))
                   if row.get('artifact_id') == artifact['id']), None)
    if (not record or record.get('candidate_sha256') != artifact.get('sha256')
            or review_status(record) not in ('satisfied','not_satisfied')):return None
    parsed = validate_assessment(record['assessment'],record['expected_criteria'])
    evidence = {'criteria':record['expected_criteria'],
            'satisfied':{row['criterion_id'] for row in parsed['criteria'] if row['status']=='satisfied'},
            'failed':{row['criterion_id'] for row in parsed['criteria'] if row['status']=='not_satisfied'}}
    if task.get('spec',{}).get('quality_criteria'):
        quality=candidate_evidence({'visual_reviews':task.get('quality_reviews',[])},artifact)
        if quality is None:return None
        evidence['criteria']=evidence['criteria']+quality['criteria']
        evidence['satisfied']|=quality['satisfied'];evidence['failed']|=quality['failed']
    return evidence


def choose_candidate(task):
    """Prefer a proven improvement with no lost requirements; ties keep earlier."""
    artifacts = task.get('artifacts',[])
    request = task.get('revision_request')
    if request:
        artifacts = [row for row in artifacts if row.get('round_id')==request['id']]
    if not artifacts:return None
    selected = artifacts[0];evidence = candidate_evidence(task,selected)
    reason = 'first_candidate'
    for candidate in artifacts[1:]:
        newer = candidate_evidence(task,candidate)
        if newer and (evidence is None or (newer['criteria']==evidence['criteria']
                and newer['satisfied'] > evidence['satisfied']
                and newer['failed'] < evidence['failed'])):
            selected,evidence,reason = candidate,newer,'verified_non_regression'
    return {'artifact_id':selected['id'], 'reason':reason, 'advisory_only':True,
            'compared_artifact_ids':[row['id'] for row in artifacts]}


def set_review_needed(store, project, asset_ids=None):
    # A current incomplete attempt is visible but not silently retried/charged.
    return get_set_review(store,project,asset_ids) is None


def rework_stop_reason(task):
    """Stop for verifiable repetition, not an invented subjective improvement score."""
    artifacts = [row for row in task.get('artifacts', []) if row.get('kind') != 'demo-placeholder']
    if len(artifacts) < 2:return None
    artifacts = artifacts[-2:]
    reviews = task.get('visual_reviews', [])
    records = [next((row for row in reversed(reviews) if row.get('artifact_id') == artifact.get('id')), None) for artifact in artifacts]
    hashes = [artifact.get('pixel_sha256') or (record or {}).get('candidate_pixel_sha256') for artifact, record in zip(artifacts, records)]
    if (all(hashes) and hashes[0] == hashes[1]) or (artifacts[0].get('sha256') and artifacts[0].get('sha256') == artifacts[1].get('sha256')):
        return '返回内容未变化，请人工选择已有版本；不会继续重复返工。'
    if any(not record or review_status(record) != 'not_satisfied' for record in records):return None
    parsed = [validate_assessment(record['assessment'],record['expected_criteria']) for record in records]
    failed = [{row['criterion_id'] for row in value['criteria'] if row['status'] == 'not_satisfied'} for value in parsed]
    corrections = [value.get('suggested_correction', '').strip() for value in parsed]
    if failed[0] and failed[0] == failed[1] and corrections[0] and corrections[0] == corrections[1]:
        return '同一问题和具体修改建议连续出现，请人工选择已有版本；不会继续重复返工。'
    return None
