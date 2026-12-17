"""Evidence admission for visual work, never an independent aesthetic judge.

Technical success cannot substitute for reference comparison or real playback.
Old receipts remain history; new prepared workflows opt into this contract.
"""
import hashlib
from pathlib import Path

POLICY = 1
VISUAL = ('composition', 'integration', 'materials', 'readability', 'reference_quality')
MOTION = ('motion_naturalness', 'motion_rhythm')
STATUSES = ('satisfied', 'not_satisfied', 'uncertain')


def enabled(project):
    return project.get('workflow_context', {}).get('quality_policy') == POLICY


def animated(project):
    context = project.get('workflow_context', {})
    return context.get('kind') in ('animation', 'vfx') or bool(project.get('settings', {}).get('title_animation'))


def guidance():
    return dict(schema=POLICY, stages=['source', 'keyframe', 'animation', 'delivery'],
                visual_criteria=list(VISUAL), motion_criteria=list(MOTION),
                priority='whole_art_quality_before_component_animation_or_export',
                instruction='先用当前实际生图后端制作或编辑完整关键画面，保留原参考品质，再拆层制作。关键画面美术通过后才能制作动画。最终必须对照全部已绑定参考和上一候选，实际看原尺寸局部、目标显示尺寸及连续播放至少两周期。任一美术项退步或证据不足不得交付；尺寸、透明度、动作存在、联网和看过联系表都不能代替美术判断。',
                backend='same_actual_backend_for_keyframe_and_edits; no_automatic_backend_switch',
                verification='agent_reported_visual_judgment; files_and_metadata_independently_checked; no_claim_of_automatic_beauty_detection',
                benchmark='Only claim superiority after an actual matched reference/canvas/backend comparison. Unknown web model versions are not a controlled benchmark.',
                review_fields=dict(visual_quality=dict(schema=1,
                    inspections='[{kind:whole/native_detail/display/baseline,file,sha256,finding}]',
                    display_size='[actual_width,actual_height]',
                    hand_review='required when the step contract declares hands. Report each visible hand with a native pixel box, RGBA pixel hash, wrist/fingers/contact observations and status. If none are visible, record the whole-image observation.',
                    feature_evidence='For feature_poster only: {criterion_id:{box:[left,top,right,bottom],pixel_sha256,finding,baseline_sha256:for source criteria}}. Inspect original gameplay, model and brand separately.',
                    criteria='[{id:required_criterion,status:satisfied/not_satisfied/uncertain,finding,repair:required_for_failure_or_uncertain}]',
                    comparisons='[{baseline_sha256,outcome:not_worse/regressed/uncertain,finding}]',
                    playback='animated only: {file,sha256,cycles_observed:at_least_2,finding}; for native-and-display-v1 use native preview_sha256',
                    display_playback='native-and-display-v1: same fields, using display_preview_sha256 at actual game size; inspect motion, overlap and loop seam')))


def step_contract(project, target, capabilities):
    if not enabled(project):
        return None
    caps = set(capabilities)
    stage = target.get('quality_stage')
    if stage is None:
        stage = 'delivery' if 'file_export' in caps else 'animation' if animated(project) and caps.intersection(('code_implementation', 'code_generation', 'local_animation')) else 'source'
    if stage not in ('source', 'keyframe', 'animation', 'delivery'):
        raise ValueError('quality_stage须为source/keyframe/animation/delivery。')
    extra=['artifact_structure','artifact_materials','artifact_lighting_edges','artifact_reference_preservation'] if target.get('mandatory_artifact_refinement') else []
    motion=(animated(project) or target.get('media')=='title_animation') and stage in ('animation','delivery')
    feature = target.get('feature_poster')
    feature_criteria = feature['criteria'] if feature else []
    return dict(schema=POLICY, stage=stage, animated=motion,
                input_revision=project['input_revision'],
                hand_review=bool(target.get('hand_review') or 'action_contact' in feature_criteria),
                criteria=list(VISUAL) + extra + (['lettering_design'] if 'lettering_design' in target.get('workflow_methods',[]) else []) + (list(MOTION) if motion else []) + feature_criteria,
                **({'feature_poster': feature} if feature else {}))


def before_claim(project, row):
    from surface_refinement import current
    current(project,row)
    contract = row.get('quality_contract')
    if not contract or contract['stage'] not in ('source', 'animation', 'delivery') or not (animated(project) or contract.get('animated')):
        return
    from task_contracts import digest, input_binding
    current = digest(input_binding(project))
    native=row.get('target_profile',{}).get('application')=='blender'
    if native and contract['stage']!='source':
        reads={r.get('stage') for r in project.get('workflow_context',{}).get('guide_reads',[])}
        if not {'animation','qa'}<=reads:
            raise ValueError('Blender动作工序须沿当前context实际读取已有animation与qa指导，再领取制作；host_session不豁免技能工作流。')
    for prior in project.get('external_steps', {}).values():
        did=row.get('target_profile',{}).get('deliverable_id')
        if did and prior.get('target_profile',{}).get('deliverable_id')!=did:continue
        if ((prior.get('quality_contract') or {}).get('stage') == 'keyframe'
                and prior.get('input_digest') == current and prior.get('status') == 'returned'
                and prior.get('review', {}).get('visual_outcome') == 'satisfied'
                and prior.get('review', {}).get('outcome') == 'satisfied'):
            if native and prior.get('target_profile',{}).get('application')!='blender':continue
            verify_files(prior['files'])
            return
    raise ValueError('先实际生成完整关键画面并以quality_stage=keyframe登记、美术对照审查通过，再制作动画或交付；源部件和技术通过不能替代关键画面。')


def validate_execution(project, row, receipt, files):
    """Bind Blender execution mode to existing guidance and real native files.

    MCP observation remains host-reported; we cannot secretly observe a host tool.
    """
    if not row.get('quality_contract'):
        return
    declared=row.get('target_profile',{}).get('application')=='blender'
    reported='blender' in str(receipt.get('application','')).lower()
    if not declared and not reported:return
    if not declared:raise ValueError('Blender工序须在target_profile.application=blender声明原生流程，不能以通用文件导出绕过。')
    mode=receipt.get('execution_mode')
    if mode not in ('mcp_live','controlled_adapter','cli_background'):
        raise ValueError('Blender回执须区分mcp_live/controlled_adapter/cli_background；后台执行不能冒称MCP或可见窗口验收。')
    observation=receipt.get('application_observation')
    if not isinstance(observation,dict) or not observation.get('tool') or not observation.get('owned_collection') or not observation.get('scene_id'):
        raise ValueError('须绑定真实应用工具、场景与归属collection观察。')
    if observation['scene_id']!=row.get('scene_id'):
        raise ValueError('Blender观察不属于已领取场景。')
    reads={r.get('stage') for r in project.get('workflow_context',{}).get('guide_reads',[])}
    if not {'animation','qa'}<=reads:
        raise ValueError('须实际读取当前工作流animation与qa指导；未读取不能用后台脚本代替。')
    scenes=[f for f in files if Path(f['file']).suffix.lower()=='.blend']
    if not scenes:raise ValueError('Blender工序须保存实际原生工程并回写SHA256，渲染图不能代替场景。')
    if mode=='cli_background':
        command=receipt.get('command')
        if not isinstance(command,list) or '--background' not in command:
            raise ValueError('后台Blender须记录实际命令参数。')
        route=receipt.get('route_reason')
        if route not in ('batch_render_after_scene_review','mcp_unavailable_controlled_fallback'):
            raise ValueError('后台执行须说明已审场景的批量渲染或已核对MCP不可用的回退。')
        _text(observation.get('finding'))
        if route=='batch_render_after_scene_review' and (row.get('quality_contract') or {}).get('stage')=='keyframe':
            raise ValueError('尚在关键画面阶段，不能声称已审场景后批量渲染。先用MCP或受控适配器检查原生场景。')
        if route=='mcp_unavailable_controlled_fallback' and observation.get('mcp_status')!='unavailable':
            raise ValueError('MCP回退须保留实际不可用观察，不能将未尝试写成不可用。')


from contextvars import ContextVar
presentation_app = ContextVar('presentation_app', default=None)


def file_digest_for_view(path):
    app = presentation_app.get()
    if app is not None:
        from task_review import _file_hash
        return _file_hash(app,path)
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def verify_files(files):
    for f in files:
        path = Path(f['file'])
        try:
            actual = file_digest_for_view(path)
        except OSError as exc:
            raise ValueError('审查文件缺失。') from exc
        if actual != f['sha256']:
            raise ValueError('审查文件SHA256已变化。')


def baselines(project, directory, row):
    """Only registered user references and earlier complete candidates qualify."""
    result = {}
    target=row.get('target_profile',{})
    for ref in project.get('attachments', []):
        if 'reference_sha256' in target and ref['sha256'] not in target['reference_sha256']:continue
        result[ref['sha256']] = dict(file=str(Path(directory) / ref['file']), sha256=ref['sha256'],
                                     role='reference', input_role=ref.get('role'))
    for prior in project.get('external_steps', {}).values():
        if target.get('deliverable_id'):
            if prior.get('target_profile',{}).get('deliverable_id')!=target['deliverable_id']:continue
            if prior.get('candidate_id')!=target.get('parent_candidate_id'):continue
        if (prior.get('candidate_id') and prior.get('candidate_id') != row.get('candidate_id')
                and prior.get('input_digest') == row['input_digest']
                and (prior.get('quality_contract') or {}).get('stage') in ('keyframe', 'animation', 'delivery')):
            for f in prior.get('files', []):
                if Path(f['file']).suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                    result.setdefault(f['sha256'], dict(f, role='previous_candidate'))
                    if target.get('deliverable_id'):break
    return result


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 2400:
        raise ValueError('美术观察须写明具体可见症状、位置或判断依据，1至2400字。')


def validate_review(project, directory, row, review):
    contract = row.get('quality_contract')
    if not contract:
        return None
    quality = review.get('visual_quality')
    # Never obstruct reporting a failure simply because evidence is incomplete.
    if quality is None and any(c['status'] != 'satisfied' for c in review['criteria']):
        return dict(visual_outcome='not_satisfied' if any(c['status'] == 'not_satisfied' for c in review['criteria']) else 'uncertain',
                    quality_verification='incomplete_evidence_cannot_pass')
    if not isinstance(quality, dict) or quality.get('schema') != POLICY:
        raise ValueError('缺少visual_quality审查；技术检查与自由文本看图声明不能作为美术通过。先get查看quality_contract。')
    verify_files(row['files'])
    target=row.get('target_profile',{})
    if target.get('require_exact_canvas'):
        from PIL import Image
        with Image.open(row['files'][0]['file']) as pic:
            if list(pic.size)!=[target['width'],target['height']] or 'A' not in pic.getbands():
                raise ValueError('交付母版尺寸或alpha与组合计划不符；保留候选，先修复导出。')
    candidates = {f['sha256']: f for f in row['files']}
    references = baselines(project, directory, row)
    inspections = quality.get('inspections', [])
    frame_hashes=row.get('tool_receipt',{}).get('sequence',{}).get('native_frame_sha256',[])
    inspection_limit=64+min(len(frame_hashes),64) if contract['animated'] else 64
    if not isinstance(inspections, list) or not 1 <= len(inspections) <= inspection_limit:
        raise ValueError('美术审查需要真实图片inspection，不能只提交ZIP或JSON检查结果。')
    seen = set()
    from PIL import Image
    for view in inspections:
        if not isinstance(view, dict) or view.get('kind') not in ('whole', 'native_detail', 'display', 'baseline'):
            raise ValueError('inspection.kind须为whole/native_detail/display/baseline。')
        collection = references if view['kind'] == 'baseline' else candidates
        f = collection.get(view.get('sha256'))
        if f is None and view['kind'] == 'display':
            from review_display import validate_preview
            f = validate_preview(directory, row, view)
        if not f or Path(view.get('file', '')).resolve() != Path(f['file']).resolve():
            raise ValueError('看图证据必须绑定本候选或已登记参考的实际文件与SHA256。')
        verify_files([f])
        with Image.open(f['file']) as pic:
            if pic.width * pic.height > 40_000_000:
                raise ValueError('看图证据超过像素上限。')
            pic.verify()
        if view['kind'] == 'display':
            size = quality.get('display_size')
            if not isinstance(size, list) or len(size) != 2 or any(type(x) is not int or x < 1 for x in size):
                raise ValueError('实际显示尺寸审查须声明display_size。')
            with Image.open(f['file']) as pic:
                if list(pic.size) != size:
                    raise ValueError('显示尺寸证据与display_size不一致；不能用高清联系表代替游戏小图。')
            expected = row.get('target_profile', {}).get('display_size')
            if expected and size != expected:
                raise ValueError('显示尺寸与工序声明的目标消费尺寸不一致。')
        _text(view.get('finding'))
        seen.add(view['kind'])
    if not {'whole', 'native_detail', 'display'} <= seen:
        raise ValueError('美术通过须同时检查全图、原尺寸细节与实际显示尺寸。')
    criteria = quality.get('criteria', [])
    if (not isinstance(criteria, list) or len(criteria) != len(contract['criteria'])
            or {c.get('id') for c in criteria} != set(contract['criteria'])):
        raise ValueError('须分别审查构图、整体融合、材质、可读性、参考品质；动画另需动作自然度和节奏。')
    statuses = []
    if contract.get('hand_review') or hand_review_required(project, target):
        statuses.extend(validate_hands(row['files'][0], quality.get('hand_review')))
    from surface_refinement import current,validate
    current(project,row)
    statuses.extend(validate(directory,row,quality))
    for c in criteria:
        if c.get('status') not in STATUSES:
            raise ValueError('美术项状态无效。')
        _text(c.get('finding'))
        if c['status'] != 'satisfied':
            _text(c.get('repair'))
        statuses.append(c['status'])
    if contract.get('feature_poster'):
        from game_feature_poster import validate_evidence
        validate_evidence(contract['feature_poster'], references, row['files'][0], quality)
    comparisons = quality.get('comparisons', [])
    if not isinstance(comparisons, list) or len(comparisons) > 64:
        raise ValueError('参考对照记录无效。')
    covered = set()
    for comparison in comparisons:
        ref = references.get(comparison.get('baseline_sha256'))
        if not ref or comparison.get('outcome') not in ('not_worse', 'regressed', 'uncertain'):
            raise ValueError('对照须引用已登记原图或上一候选，结论为not_worse/regressed/uncertain。')
        _text(comparison.get('finding'))
        if ref['sha256'] not in {v.get('sha256') for v in inspections if v['kind'] == 'baseline'}:
            raise ValueError('对照参考必须实际看图登记baseline inspection。')
        covered.add(ref['sha256'])
        statuses.append({'not_worse': 'satisfied', 'regressed': 'not_satisfied', 'uncertain': 'uncertain'}[comparison['outcome']])
    if covered != set(references):
        raise ValueError('须逐一对照已绑定原参考与上一完整候选，指出改进和退化；联网登记不能替代原图对照。')
    if contract['animated']:
        required=set(row.get('tool_receipt',{}).get('sequence',{}).get('native_frame_sha256',[]))
        inspected={v.get('sha256') for v in inspections if v.get('kind') in ('whole','native_detail')}
        if not required<=inspected:raise ValueError('须逐一检查实际序列帧，不能仅检查静态底图。')
        expected = row.get('target_profile', {})
        seq = row.get('tool_receipt', {}).get('sequence', {})
        if seq.get('review_playback') == 'native-and-display-v1':
            for field, preview, size in [('playback','preview_sha256','canvas'),
                                         ('display_playback','display_preview_sha256','display_size')]:
                evidence = quality.get(field) or {}
                if evidence.get('sha256') != seq[preview]:
                    raise ValueError('须分别绑定母版与游戏尺寸的实际播放文件：'+field)
                _validate_playback(evidence,candidates,seq,seq[size])
        else:
            _validate_playback(quality.get('playback') or {},candidates,expected)
    outcome = 'not_satisfied' if 'not_satisfied' in statuses else 'uncertain' if 'uncertain' in statuses else 'satisfied'
    return dict(visual_outcome=outcome, quality_verification='agent_reported_judgment_with_verified_files_not_independent_aesthetic_validation')


def hand_review_required(project, target):
    import re
    if target.get('hand_review'):
        return True
    return bool(target.get('workflow_binding') and re.search(
        '手指|手掌|指节|腕部|手部|握持|握书|握杖|撑地|手套', project.get('requirement', '')))


def validate_hands(candidate, evidence):
    """Validate evidence coordinates and source pixels, leaving anatomy to reviewers."""
    if not isinstance(evidence, dict) or set(evidence) != {'finding', 'hands'}:
        raise ValueError('需要逐手原尺寸检查和全图可见性记录。')
    _text(evidence['finding'])
    hands = evidence['hands']
    if not isinstance(hands, list) or len(hands) > 32:
        raise ValueError('手部检查须逐只登记，最多32处。')
    from PIL import Image
    statuses = []
    used = set()
    with Image.open(candidate['file']) as picture:
        rgba = picture.convert('RGBA')
        for hand in hands:
            if not isinstance(hand, dict) or set(hand) != {
                'box','pixel_sha256','wrist','fingers','contact','status'
            }:
                raise ValueError('每只手需记录腕部、手指、接触关系及原尺寸证据。')
            box = hand['box']
            if (not isinstance(box,list) or len(box)!=4 or
                any(type(n) is not int for n in box) or
                not 0<=box[0]<box[2]<=rgba.width or not 0<=box[1]<box[3]<=rgba.height or
                (box[2]-box[0])*(box[3]-box[1])>=rgba.width*rgba.height/4 or
                tuple(box) in used):
                raise ValueError('每只手须单独定位，不接受重复区域或整图代替。')
            used.add(tuple(box))
            if hashlib.sha256(rgba.crop(box).tobytes()).hexdigest()!=hand['pixel_sha256']:
                raise ValueError('手部局部与当前候选原尺寸像素不符。')
            for key in ('wrist','fingers','contact'):
                _text(hand[key])
            if hand['status'] not in STATUSES:
                raise ValueError('手部审查结论无效。')
            statuses.append(hand['status'])
    return statuses


def _validate_playback(evidence,candidates,expected,size=None):
    from PIL import Image
    candidate=candidates.get(evidence.get('sha256'))
    if not candidate or Path(evidence.get('file','')).resolve()!=Path(candidate['file']).resolve():
        raise ValueError('动画审查须绑定本候选实际播放文件，联系表不能代替连续播放。')
    if type(evidence.get('cycles_observed')) is not int or evidence['cycles_observed']<2:
        raise ValueError('至少连续观察两次完整播放，再判断节奏、变形、遮挡与接缝。')
    _text(evidence.get('finding'))
    with Image.open(candidate['file']) as pic:
        frames=getattr(pic,'n_frames',1)
        if not 2<=frames<=256 or frames*pic.width*pic.height>160_000_000:
            raise ValueError('播放证据须为真实多帧动画，不能把静态联系表登记为播放。')
        if size and list(pic.size)!=list(size):
            raise ValueError('播放文件画布与声明的验收尺寸不符。')
        # The checked WebP may coalesce consecutive identical source poses.
        # Its hash binds the previously verified visible-pixel timeline.
        timeline=expected.get('durations') if size else None
        if not timeline and expected.get('frames') and frames!=expected['frames']:
            raise ValueError('播放证据帧数与工序声明不符。')
        elapsed=0
        for index in range(frames):
            pic.seek(index)
            pic.load()
            delay=pic.info.get('duration',0)
            if delay<=0:
                raise ValueError('播放文件含零时长帧，先修正实际预览再审查。')
            elapsed+=delay
            if not timeline and expected.get('fps') and abs(delay-1000/expected['fps'])>2:
                raise ValueError('播放证据帧率与工序声明不符。')
        if timeline and abs(elapsed-sum(timeline))>1:
            raise ValueError('播放文件总时长与已核验的序列不符。')


def require_visual_review(project,row):
    from surface_refinement import current
    current(project,row)
    review=row.get('review',{})
    if review.get('status')!='completed' or review.get('outcome')!='satisfied' or (row.get('quality_contract') and review.get('visual_outcome')!='satisfied'):raise ValueError('候选须完成实际美术自审并通过。')
    verify_files(row['files'])


def require_delivery_review(project, row):
    from surface_refinement import current
    current(project,row)
    review = row.get('review', {})
    if review.get('status') != 'completed' or review.get('outcome') != 'satisfied':
        raise ValueError('候选尚未审查通过或已被复审否决，不能选择为交付。')
    if row.get('quality_contract'):
        if row['quality_contract']['stage'] not in ('keyframe', 'delivery') or review.get('visual_outcome') != 'satisfied':
            raise ValueError('源部件、动画中间稿或仅技术通过不能交付；需要完整候选的美术审查。')
        if (animated(project) or row['quality_contract'].get('animated')) and row['quality_contract']['stage']!='delivery':
            raise ValueError('动画任务不能把静态关键画面选择为最终成品；须审查实际动画交付候选。')
        verify_files(row['files'])
