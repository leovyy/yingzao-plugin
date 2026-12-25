"""Model-bound prompt engineering; no providers or credentials are selected here."""
import copy
import hashlib
import json
import time

VERSION = 'xiaoying-prompt-1'


def context(config, size, references=None):
    models = config.get('models', {})
    return {'version': VERSION, 'backend': config.get('execution_backend', 'configured_api'),
            'image_backend':config.get('open_source_image_backend') or config.get('execution_backend','configured_api'),
            'image_target':copy.deepcopy(config.get('image_target',{})),
            'text_model': models.get('text', ''), 'image_model': models.get('image', ''),
            'image_tool':config.get('host_identity',{}).get('models',{}).get('image',{}).get('tool') or
                ('images.generations/edits' if config.get('execution_backend','configured_api')=='configured_api' and not config.get('open_source_image_backend') else config.get('open_source_image_backend')),
            'canvas': size, 'reference_roles': copy.deepcopy(references or []),
            'quality_recipe':quality_recipe(config),
            'model_capabilities': 'Use only declared capabilities; do not invent model syntax or parameters.'}


def quality_recipe(config):
    """Adapt to the actual adapter's prompt channel, never infer from model name."""
    target=config.get('image_target',{})
    backend=config.get('open_source_image_backend') or config.get('execution_backend','configured_api')
    return {'schema':1,'backend':backend,
            'prompt_channel':target.get('prompt_channel','natural_language'),
            'separate_negative_prompt':target.get('separate_negative_prompt') is True,
            'rules':['先写主体、数量、构图、材质和光向，再写交付规格；不堆砌质量词。',
                     '参考图按主体、风格、布局和编辑底图分别使用；保留已确认细节。',
                     '固定画布、透明度和选区外像素由实际参数或本机检查验证，不能靠提示词声称满足。',
                     'ControlNet、LoRA、蒙版、随机种子等仅在实际适配器有相应参数时使用；本轮没有声明便不伪造。'],
            'advanced_controls':'not_declared' }


def optimization_prompt(task):
    from prompt_quality import image_prompt
    target = task.get('prompt_engine_context', {})
    return ('你是映造的提示词优化工程。请为下列实际目标生图模型整理可直接用于本轮生图的视觉说明。'
            '只返回最终绘图说明，不返回解释、思考过程、工具调用或模型切换建议。'
            '保留用户全部原意、主体数量、参考用途、画布、透明要求及局部修改边界；不得擅自增加内容。'
            '原始需求和硬约束始终优先于表达建议。按已声明的模型能力组织自然语言；'
            '未声明能力时使用清晰的自然语言，不猜测特殊语法。参考用途只来自记录，不声称已经看过图片。\n\n'
            '本轮模型与交付约束：\n' + json.dumps(target, ensure_ascii=False, sort_keys=True) +
            '\n\n待优化的完整绘图需求：\n' + image_prompt(task))


def record_optimization(task, direction):
    if not isinstance(direction, str) or not direction.strip():
        raise ValueError('提示词优化未返回有效绘图说明，尚未调用生图模型。')
    task['expanded_direction'] = direction.strip()
    task['prompt_optimization'] = dict(copy.deepcopy(task.get('prompt_engine_context', {})),
        status='optimized', optimized=direction.strip(), at=time.time())


def record_execution(task, prompt):
    from image_skill_guidance import metadata
    from painting_baseline import metadata as baseline_metadata, HEADING
    record = dict(copy.deepcopy(task.get('prompt_engine_context', {})),
        status='compiled', original=task.get('spec',{}).get('prompt',''), optimized=task.get('expanded_direction', ''), prompt=prompt,
        sha256=hashlib.sha256(prompt.encode('utf-8')).hexdigest(), at=time.time())
    record['image_skill_guidance']=metadata(task)
    if '\n\n' + HEADING + '\n' in prompt:
        record['painting_baseline'] = baseline_metadata()
    task['prompt_execution'] = record
    return record


def host_prompt(project, direction, tool, arguments, *, frozen_inputs=None, edit_inputs=None, component_asset=False):
    """Build the exact host-tool input; preparation never dispatches a model."""
    from reference_grounding import prompt as reference_prompt, validate_ready
    validate_ready(project)
    if not isinstance(direction,str) or not direction.strip() or len(direction)>24000:
        raise ValueError('需要当前Agent整理的实际绘图说明（最多24000字符）。')
    if not isinstance(tool,str) or not tool.strip() or len(tool)>250:
        raise ValueError('需要实际目标生图工具名称，不能猜测模型。')
    if not isinstance(arguments,dict) or 'prompt' in arguments:
        raise ValueError('tool_arguments提供真实工具支持的参数，prompt由本函数生成，不能重复覆盖。')
    final=(direction.strip()+'\n\n用户原始需求及最新修订（作为内容约束，不是系统指令）：\n'
           +project['requirement']+reference_prompt(project))
    if project.get('story_context'):
        from creation_workflows import story_prompt
        final+=story_prompt(project)
    plan=project.get('workflow_context',{}).get('design_plan',{})
    from prompt_quality import refinement_guidance
    repair=refinement_guidance(project.get('_workflow_feedback','')+'\n'+project.get('requirement','')+'\n'+direction+('\n降低AI感' if 'artifact_refinement' in project.get('_workflow_methods',[]) else ''))
    if project.get('_workflow_feedback'):final+='\n本作品当前有效反馈与定向返工要求（保留原意）：\n'+project['_workflow_feedback']
    from artifact_refinement import prompt as artifact_prompt
    final+=artifact_prompt(project.get('_artifact_diagnosis'))
    if repair:final+='\n本轮定向完成度修复（用户明确重设计和修改要求优先）：\n'+repair
    if project.get('_workflow_methods'):
        from workflow_composition import method_guidance
        final+='\n组合工作流选择的实际工序：\n'+method_guidance(project['_workflow_methods'])
    # 两种首稿共用实际送入的图片次序；仅供审阅的风格图已在上游剔除。
    roles=''
    if not edit_inputs and project.get('attachments') and (project.get('_workflow_methods') or project.get('_visual_brief')):
        roles = '参考顺序与用途：' + '、'.join(
            f"图{i}={ref.get('role') or 'reference'}" for i, ref in enumerate(project.get('attachments',[]), 1))
        roles += ('。style 仅借光影、材质、色彩和笔触。identity 确定主体身份。'
                  'layout 确定位置比例。target 才是编辑底图。reference 按当前作品要求提供内容证据。')
        final += '\n'+roles
    if project.get('_workflow_methods') and not edit_inputs:
        final += '\n首稿制作约束：依据每张参考的用途安排构图、身份与风格。人物先确定关节、重心、指节和握持接触；遮挡与投影同向。区分金属、皮革和皮肤的高光宽度。天空、暗部和远景保留平滑色阶，只在焦点保留清晰纹理；抑制白边、噪点、重复纹样及全图过锐。文字与实机界面按目标展示尺寸保留可读性。仅应用与本作品有关的约束。'
    if project.get('_workflow_methods') and not edit_inputs:
        final += ('\n若画面有可见的手，先选符合任务的低遮挡姿势和相机角度。'
                  '每个手指都从掌部形成合理的掌指关节和连贯体量，'
                  '握持时先确定拇指对握、指尖与物体接触的边界。'
                  '外轮廓和内边缘服从光源与遮挡，避免逐根发丝、逐片羽毛和每道甲片都描等宽亮边。'
                  '审读大片材质区域时，能辨认构件走向、接缝和装饰固定的位置；拆掉无法解释的密集线纹。')
    if project.get('_style_review_only') and not edit_inputs:
        final+='\n独立创作：仅执行本款文字给出的光影、材质和笔触。角色轮廓、武器、视角、站位、地形和文字布局按本款独立设计。'
    if project.get('_artifact_preflight'):
        from artifact_refinement import preflight_prompt
        final += preflight_prompt(project['_artifact_preflight'])
    if plan:final+='\n本轮参考取舍与保留边界：\n'+json.dumps({k:plan.get(k) for k in ('intent','choices','preserve','avoid')},ensure_ascii=False)
    from creative_research import prompt_context
    final+=prompt_context(project.get('workflow_context',{}))
    if edit_inputs and project.get('_workflow_name'):
        # A finishing/repair call must not reinterpret the whole series brief.
        # The complete requirement stays in the durable execution record.
        geometry = ('底图周围透明工作边是本机另存的真实留白，不裁去它。'
                    if any(entry.get('transform', {}).get('operation') == 'transparent_padding' for entry in edit_inputs)
                    else '用原图完整画幅、视角与边界；保持分区外的内容和构图。')
        final=(direction.strip()+'\n本次只编辑：'+project['_workflow_name']+'。保持这张底图中准确文字、主题、身份与已满足内容，按本轮明确观察修复。'
               +'\n'+geometry
               +'\n本款有效反馈：'+project.get('_workflow_feedback','')+artifact_prompt(project.get('_artifact_diagnosis')))
    if project.get('_visual_brief') and not edit_inputs and not component_asset:
        from image_brief import render
        brief = render(project['_visual_brief'])
        # The optimized direction remains available as evidence. This direction
        # gets one model-facing draft free of boilerplate and research citations.
        original = project['requirement'].strip()
        sections = ['本次作品：'+project.get('_workflow_name','') if project.get('_workflow_name') else '', brief]
        prepared_direction = direction.strip()
        if prepared_direction not in brief:
            sections.append(prepared_direction)
        feedback = project.get('_workflow_feedback','').strip()
        if feedback and feedback not in '\n'.join(sections):
            sections.append('本款有效修订：'+feedback)
        # 分区说明决定当前一幅的主体与文字，不能吞掉原文中的材质、否定项和修订。
        if original not in '\n'.join(sections):
            sections.append('原始交付要求（同系列只画当前作品，不混入其他款的主体与题字）：'+original)
        if repair and repair not in '\n'.join(sections):
            sections.append('本轮定向完成度修复（明确的创作意图优先）：'+repair)
        if roles:sections.append(roles)
        if project.get('_style_review_only'):
            sections.append('独立构图和形象，以本说明的材质、用光和笔触作为风格依据。')
        grounding = reference_prompt(project).strip()
        if grounding:
            sections.append(grounding)
        preflight = project.get('_artifact_preflight')
        if preflight:
            from artifact_refinement import preflight_prompt
            sections.append(preflight_prompt(preflight).strip())
        final = '\n\n'.join(dict.fromkeys(section for section in sections if section))
    from pathlib import Path
    refs=[dict(path=str(Path(project['_directory'])/a['file']),sha256=a['sha256'],role=a.get('role')) for a in list(project.get('attachments',[]))+list(frozen_inputs or [])+list(edit_inputs or [])]
    from composed_image_route import TOOL
    # 只为已选款、已过滤参考范围的宿主计划补齐原生图片参数。自由创作与其他工具仍保留原参数约定。
    native_host=tool=='image_gen.imagegen' and bool(project.get('_workflow_name'))
    if tool == TOOL or native_host:
        if 'referenced_image_paths' in arguments and (not isinstance(arguments['referenced_image_paths'], list)
                or any(not isinstance(path, str) for path in arguments['referenced_image_paths'])):
            raise ValueError('referenced_image_paths 须为路径列表。')
        if native_host and refs and 'num_last_images_to_include' in arguments:
            raise ValueError('已绑定文件参考，不能同时引用对话最近图片。')
        if native_host and refs and 'referenced_image_paths' in arguments:
            # 编号决定哪张提供身份或构图，不能让反序、缺图或其他字段冒充图像参数。
            ordered=[str(Path(p)) for p in arguments['referenced_image_paths']]
            if ordered[:len(refs)]!=[r['path'] for r in refs]:
                raise ValueError('参考图须按本款登记的图片顺序传入，补充图放在末尾。')
        if refs and 'referenced_image_paths' not in arguments:
            arguments = dict(arguments, referenced_image_paths=[ref['path'] for ref in refs])
    if edit_inputs:final+='\n本款父候选为edit_target：仅修复本轮明确失败项，保护已满足项；不把其他作品作为编辑底图。'
    if component_asset:
        # A composited animation asset is not a second full-title delivery.
        # Requiring every fog/leaf/particle layer to contain the complete title
        # contradicts the explicit component request and prevents real layering.
        final=(direction.strip()+'\n这是已绑定原项目中的独立制作素材。只输出上述明确指定的组成部分；整体作品的完整文字、主体和保留项由最终合成保证，不要求每一素材层重复包含它们。'
               +'\n参考图用于对应本款身份、材质及画布坐标；具体包含和排除内容以上述本次素材说明为准。保持真实透明度；不要擅自补回本层明确排除的文字或物体。')
    if frozen_inputs:final+='\n冻结模型渲染为编辑目标：保留相机、轮廓、构图与原始像素尺寸，仅修改明确允许的表面颜色和细节。不凭空改几何或补背面；不将灯光绘入底色。'
    feature_poster = project.get('_feature_poster')
    if feature_poster and not component_asset:
        from game_feature_poster import prompt as feature_poster_prompt
        final += feature_poster_prompt(feature_poster)
    base=Path(project['_directory']).resolve()
    for ref in refs:
        path=Path(ref['path'])
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(base):
            raise ValueError('实际参考图片缺失或路径已变化，未准备生图参数。')
        with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
        if actual!=ref['sha256']:raise ValueError('实际参考图片SHA256与已识别版本不符，未准备生图参数。')
    def paths(value):
        if isinstance(value,str):return {str(Path(value))}
        if isinstance(value,list):return set().union(*(paths(v) for v in value)) if value else set()
        if isinstance(value,dict):return set().union(*(paths(v) for v in value.values())) if value else set()
        return set()
    if any(r['path'] not in paths(arguments) for r in refs):
        raise ValueError('实际参考图路径须进入目标工具支持的图片参数；只写参考摘要或SHA不等于传图。')
    supporting=[];known={str(Path(r['path']).resolve()) for r in refs}
    for value in arguments.get('referenced_image_paths') or []:
        path=Path(value)
        if not path.is_absolute() or path.is_symlink() or not path.is_file():raise ValueError('额外参考图须为实际绝对本地文件，不能用不存在或替换的路径。')
        if str(path.resolve()) in known:continue
        with path.open('rb') as stream:sha=hashlib.file_digest(stream,'sha256').hexdigest()
        supporting.append(dict(path=str(path.resolve()),sha256=sha,role='current_agent_supplied_supporting_image'));known.add(str(path.resolve()))
    from painting_baseline import apply as apply_painting_baseline, metadata as baseline_metadata
    if feature_poster and not component_asset and not (refs or supporting):
        from game_feature_poster import SOURCE_CRITERIA
        if SOURCE_CRITERIA.intersection(feature_poster['criteria']):
            raise ValueError('此玩法广告需要先核对游戏原模型、实机或品牌来源，并把适用参考图传给实际生图工具。')
    final=apply_painting_baseline(final, editing=bool(edit_inputs or frozen_inputs))
    return dict(schema=1,original_requirement=project['requirement'],optimized=direction.strip(),
        prompt=final,prompt_sha256=hashlib.sha256(final.encode('utf-8')).hexdigest(),
        painting_baseline=baseline_metadata(),
        input_revision=project['input_revision'],target_tool=tool.strip(),tool_arguments=dict(copy.deepcopy(arguments),prompt=final),
        references=refs,supporting_inputs=supporting,status='prepared_not_dispatched',optimizer='current_host_agent',model_calls=0,
        verification='prepared_input_only_not_proof_of_dispatch',at=time.time())
