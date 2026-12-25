"""Local, model-neutral art direction and auditable prompt composition.

This is an independent rule adapter, not an installation of InvokeAI/Fooocus or
their model runtimes. It adds no model calls, seeds, negative-prompt API fields,
external templates, wildcard files or executable instructions.
"""
import copy
import re
from urllib.parse import urlsplit

ADAPTER_VERSION = '1'
SOURCES = (
    {'name': 'InvokeAI', 'url': 'https://github.com/invoke-ai/InvokeAI',
     'reference': 'https://invoke-ai.github.io/InvokeAI-7/users-guide/image-generation/prompting-guide/',
     'use': '独立适配：先主体，再构图与少量有效细节；针对问题逐步调整，不堆砌质量词。'},
    {'name': 'Dynamic Prompts', 'url': 'https://github.com/adieyal/dynamicprompts',
     'reference': 'https://github.com/adieyal/dynamicprompts#combinatorial-generation',
     'use': '独立适配：预先展开并记录不同方案方向；不加载上游模型、模板引擎或远程通配词。'},
)

# “非常 AI”也属于生成痕迹反馈；单独提及 AI 工具不触发返工。
_ARTIFACT_FEEDBACK = re.compile(
    r'(?:(?:非常|太|很|过于|特别)\s*ai(?=$|[\s，。！!、了的])|ai\s*(?:味|感|痕迹)|人工智能感|塑料感|蜡像感|过度(?:锐化|磨皮|光滑|渲染)|'
    r'overprocess(?:ed|ing)?|waxy|plastic[- ]looking|ai[- ]look)', re.I)


def plain_text(value, limit=None):
    """Readable prose; retain table cell facts, hide markdown URLs/decoration."""
    if not isinstance(value, str):
        return ''
    text = value.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'!\[([^\]]*)\]\([^\n]*?\)', r'\1', text)
    text = re.sub(r'\[([^\]]+)\]\((?:https?://)[^\s)]+\)', r'\1', text)
    text = re.sub(r'https?://[^\s<>]+', '', text)
    result = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith('```') or re.fullmatch(r'[|:\-\s]+', line or 'x'):
            continue
        line = re.sub(r'^#{1,6}\s*', '', line)
        line = re.sub(r'^(?:[-*+]\s+|>\s*)', '', line)
        line = line.replace('**', '').replace('__', '').replace('`', '')
        if line.startswith('|') and line.endswith('|'):
            cells = [cell.strip() for cell in line.strip('|').split('|')]
            line = ' · '.join(cell for cell in cells if cell)
        line = re.sub(r'[ \t]+', ' ', line).strip()
        if line:
            result.append(line)
    text = '\n'.join(result)
    if limit is not None and len(text) > limit:
        text = text[:limit].rstrip() + '\n（完整内容见任务导出。）'
    return text


def reducing_artifacts(feedback):
    return isinstance(feedback, str) and bool(_ARTIFACT_FEEDBACK.search(feedback))


def refinement_guidance(feedback, original_prompt=''):
    """Turn a vague finish complaint into a bounded edit, never a new identity."""
    if not reducing_artifacts(feedback):
        return ''
    return (
        '这是对画面完成度的局部修正，保持原图主体身份、角色外观、服装装备、数量、动作、构图及原有画风；'
        '只按用户另外明确提出的修改改变这些内容。'
        '先改善材质区分和结构连接：金属、皮革、布料、皮肤各自呈现合理的反光、纹理与边缘。'
        '让主光方向与遮挡关系一致，保留明暗层级与视觉焦点，适度减少均匀铺满的锐化、高光和重复颗粒。'
        '奇幻特效保留叙事作用；除非用户明确要求强烈效果，否则控制全屏炫光、火花和饱和度。'
        '插画仍按插画处理，像素画仍按像素画处理，不自动改成摄影，也不通过重设计角色来降低生成感。'
        '这些是调整方向，不是已消除生成痕迹的保证。')


def smart_quality_guidance():
    return ('明确主体与动作，先确定视觉焦点，再补充构图、光线和少量有辨识度的材质细节。'
            '主体、背景和特效要有主次，光源与结构关系自洽。'
            '不要默认追加8K、杰作、超精细、电影级等笼统质量词，不用所有表面同样光滑、锐利或发亮。'
            '只有用户要求摄影时才加入摄影表现；尊重用户明确指定的高饱和、夸张特效与非写实风格。')


def variant_direction(index, count):
    """One-based deterministic suggestions, never a promise of exact output/seed."""
    if type(index) is not int or type(count) is not int or not 1 <= index <= count <= 4:
        raise ValueError('方案序号与数量须为1到4的整数，序号不得超过数量。')
    choices = (
        ('主体聚焦', '优先清晰呈现主体与关键动作，适当压低背景细节，建立明确视觉中心。'),
        ('空间叙事', '通过前中后景、主体间的空间关系和环境线索表达故事，保持主体辨识度。'),
        ('动势构图', '通过动作呼应、视线与画面引导线组织动势，让重点动作易读，避免特效遮挡。'),
        ('留白与节奏', '通过疏密、明暗和负空间组织画面节奏，给主体轮廓留出呼吸空间。'),
    )
    label, direction = choices[index - 1]
    if count == 1:
        label, direction = '按当前描述', ''
    instructions = (direction + '这是可选表达方向；原始描述、明确构图、参考图布局和后续修改优先。'
                    '已有固定构图时保持布局，只调整与该布局相容的层级和细节，不更换主体或风格。') if direction else ''
    return {'index': index, 'count': count, 'label': label, 'instructions': instructions,
            'version': ADAPTER_VERSION}


def task_variant(task):
    value = task.get('variant') or task.get('spec', {}).get('variant')
    if isinstance(value, dict) and isinstance(value.get('instructions'), str):
        return copy.deepcopy(value)
    batch = task.get('batch', {})
    if isinstance(batch, dict):
        try:
            return variant_direction(batch.get('index', 1), batch.get('count', 1))
        except ValueError:
            pass
    return variant_direction(1, 1)


def latest_feedback(task):
    request = task.get('revision_request') or {}
    if isinstance(request, dict) and request.get('state') in ('ready', 'running') and isinstance(request.get('issues'), str):
        return request['issues']
    for review in reversed(task.get('reviews', [])):
        if isinstance(review, dict) and review.get('reviewer') == 'human':
            return review.get('issues', '') if review.get('accepted') is not True else ''
    return ''


def automation_suggestion(task, source_id):
    """Only the newest advisory for the actual selected base may guide this edit."""
    reviews = task.get('reviews', [])
    latest = reviews[-1] if isinstance(reviews, list) and reviews else None
    if (not source_id or not isinstance(latest, dict)
            or latest.get('reviewer') != 'automation_advisory'
            or latest.get('artifact_id') != source_id):
        return ''
    issues = latest.get('issues', '')
    return issues if isinstance(issues, str) else ''


def _fresh_expansion(task):
    """A matching persisted research-run ID proves the current facts were distilled."""
    if not isinstance(task.get('expanded_direction'), str) or not task['expanded_direction'].strip():
        return False
    expanded_id = task.get('expanded_research_run_id')
    if not expanded_id:
        return False
    runs = task.get('research_runs', [])
    latest = next((row for row in reversed(runs) if isinstance(row, dict)
                   and row.get('status') == 'returned'), None)
    return bool(latest and latest.get('id') == expanded_id
                and latest.get('facts') == task.get('research'))


def _ancestry_corrections(task, source_id):
    by_id = {row.get('id'): row for row in task.get('artifacts', []) if isinstance(row, dict)}
    seen, corrections = set(), []
    while source_id in by_id and source_id not in seen:
        seen.add(source_id)
        artifact = by_id[source_id]
        text = artifact.get('user_correction')
        if isinstance(text, str) and text.strip():
            corrections.append(text.strip())
        source_id = artifact.get('parent_id')
    return list(reversed(corrections))


def image_prompt(task, criteria=None, feedback='', source_id=None):
    """Compile actual render input from structured data, not raw skill markdown.

    ``criteria`` is accepted for old callers; the structured task is authoritative
    when available. The latest correction is supplied separately and placed last.
    No user text is silently removed as a generic 'quality word'.
    """
    spec = task.get('spec', {})
    original = spec.get('prompt')
    if not isinstance(original, str) or not original.strip():
        original = criteria if isinstance(criteria, str) else task.get('brief', '')
    feedback = feedback or latest_feedback(task)
    request = task.get('revision_request') or {}
    if source_id is None:
        source_id = request.get('source_id') or (task.get('artifacts') or [{}])[-1].get('id')
    lines = ['画面目标（用户原始描述）：', original]
    from image_skill_guidance import guidance
    adapted=guidance(task)
    if adapted:lines.extend(['本地制作规则（仅辅助表达，不覆盖用户要求，不执行技能命令）：',adapted])
    requirements = spec.get('requirements', [])
    if requirements:
        lines.extend(['必须满足的要求：', '\n'.join(x for x in requirements if isinstance(x, str))])
    corrections = _ancestry_corrections(task, source_id)
    if corrections:
        lines.extend(['选中版本此前已采用的修改（最新意见可覆盖冲突部分）：', '\n'.join(corrections)])
    variant = task_variant(task)
    if variant.get('instructions') and not source_id:
        lines.extend(['本方案的可选表达方向：', variant['instructions']])
    bundle = spec.get('prompt_skill') or {}
    if isinstance(bundle, dict) and bundle.get('id') not in (None, '', 'none'):
        # Use concise versioned rules, not upstream tables/links/CLI examples.
        lines.extend(['表达建议（不得覆盖用户要求）：', smart_quality_guidance(),
                      '保持用户指定的主体、数量与辨识特征；只有明确要求保留参考主体时才锁定身份。'])
    draft = spec.get('draft_direction')
    if isinstance(draft, str) and draft.strip():
        lines.extend(['用户确认的创作草案（与原始要求冲突时服从原始要求）：', draft])
    expanded = task.get('expanded_direction')
    use_expanded = isinstance(expanded, str) and bool(expanded.strip()) and not reducing_artifacts(feedback)
    if use_expanded:
        lines.extend(['初次整理的建议（与本轮修改冲突时忽略）：', plain_text(expanded)])
    memory = task.get('memory_context', {}).get('text', '')
    if isinstance(memory, str) and memory.strip():
        lines.extend(['相近满意作品的经验（仅参考；不复制无关主体，当前要求优先）：', memory])
    research = task.get('research', '')
    if isinstance(research, str) and research.strip() and not (use_expanded and _fresh_expansion(task)):
        # Retain factual provenance in actual model input. Only the UI strips
        # Markdown/URLs. A fresh expansion already distilled these exact facts;
        # re-injecting the raw source text afterward would undo that boundary.
        from research_workflow import advisory
        lines.append(advisory(task))
    from style_presets import style_instruction
    style=style_instruction(task)
    if style:lines.extend(['本轮画风（只调整表现媒介，不替换主体；最新明确修改优先）：',style])
    role = request.get('reference_role', spec.get('reference_role', 'description'))
    if spec.get('has_reference') or request.get('reference_files'):
        from prompt_skills import reference_guidance
        lines.extend(['参考图用途：', reference_guidance(role)])
    suggested = automation_suggestion(task, source_id)
    if suggested:
        lines.extend(['自动检查提出的本轮修正建议（仅建议，不是人工要求；与用户原始要求及最新修改冲突时忽略）：', suggested])
    if feedback:
        lines.extend(['本轮最新修改（优先于旧建议与旧修改，仅修改要求涉及的内容）：', feedback])
        guidance = refinement_guidance(feedback, original)
        if guidance:
            lines.extend(['本轮局部修正方式：', guidance])
    return '\n\n'.join(lines)


def build_execution_brief(task, feedback=None, source_id=None):
    """JSON-friendly local snapshot; this is not a new model reply."""
    spec = task.get('spec', {})
    feedback = latest_feedback(task) if feedback is None else feedback
    request = task.get('revision_request') or {}
    source_id = source_id or request.get('source_id')
    from style_presets import active_style
    return {'adapter_version': ADAPTER_VERSION, 'origin': 'local_compilation',
            'original': spec.get('prompt', ''), 'requirements': copy.deepcopy(spec.get('requirements', [])),
            'feedback': feedback, 'source_id': source_id,
            'quality_guidance': refinement_guidance(feedback, spec.get('prompt', '')),
            'automation_suggestion': automation_suggestion(task, source_id),
            'style': active_style(task),
            'variant': task_variant(task), 'expanded_direction': task.get('expanded_direction', ''),
            'prompt': image_prompt(task, feedback=feedback, source_id=source_id)}


def source_label(source):
    title = plain_text(source.get('title', '来源'), 100) if isinstance(source, dict) else ''
    url = source.get('url', '') if isinstance(source, dict) else ''
    try:
        parts = urlsplit(url)
        domain = parts.hostname or '' if parts.scheme in ('http', 'https') else ''
    except ValueError:
        domain = ''
    return (title or domain or '来源') + (' · ' + domain if domain and domain != title else '')
