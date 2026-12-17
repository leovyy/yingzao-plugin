"""Short, paged Chinese brief presentation independent of Tk and providers.

Full input, model responses, source URLs and call records stay in task exports.
Screen text separates the next local edit plan from old AI direction/reviews.
"""
from prompt_quality import (build_execution_brief, latest_feedback, plain_text,
                            source_label, task_variant, SOURCES)


def _section(heading, body):
    return {'heading': heading, 'body': body if isinstance(body, str) else str(body)}


def _current(task):
    spec = task.get('spec', {})
    feedback = latest_feedback(task)
    saved = task.get('current_brief')
    # The execution snapshot also carries automatic suggestions. Do not erase
    # it merely because no human feedback exists (the first automatic cycle).
    # A later human correction must still replace the old execution display.
    newer_human = False
    if isinstance(saved, dict) and saved.get('feedback', '') != feedback and feedback:
        human = next((row for row in reversed(task.get('reviews', [])) if isinstance(row, dict)
                      and row.get('reviewer') == 'human'), None)
        if human:
            previous_at, human_at = saved.get('at'), human.get('at')
            newer_human = (not isinstance(previous_at, (int, float))
                           or not isinstance(human_at, (int, float)) or human_at > previous_at)
        else:
            # A newly prepared request is authoritative even before its human
            # review entry has been appended by a legacy caller.
            newer_human = (task.get('revision_request') or {}).get('state') == 'ready'
    brief = saved if isinstance(saved, dict) and not newer_human else build_execution_brief(task, feedback)
    if isinstance(saved, dict) and not newer_human:
        feedback = brief.get('feedback', feedback)
    suggested = brief.get('automation_suggestion', '')
    sections = [_section('画面目标', plain_text(spec.get('prompt', '')) or '尚未填写画面描述。')]
    from style_presets import STYLE_NAMES,active_style
    style=brief.get('style') or active_style(task)
    if isinstance(style,dict):
        labels={'explicit':'手动选择','pending':'待联网判定','researched':'已联网判定','unresolved':'联网未确定','not_researched':'未联网'}
        status=labels.get(style.get('status'),'按当前描述')
        if style.get('status')=='researched' and style.get('search_evidence',{}).get('confirmed') is False:status='资料建议 · 联网执行未核实'
        sections.append(_section('本轮画风 · '+status,STYLE_NAMES.get(style.get('style_id'),'按原始描述')+'\n'+plain_text(style.get('rationale',''))))
    requirements = spec.get('requirements', [])
    if requirements:
        sections.append(_section('必须保留', '\n'.join('• ' + plain_text(row) for row in requirements if isinstance(row, str))))
    request = task.get('revision_request') or {}
    if feedback:
        submitted = ((request.get('state') in ('running', 'completed') and request.get('issues') == feedback)
                     or (not newer_human and bool(brief.get('at'))))
        heading = '本轮修改要求' if submitted else '待执行的修改要求'
        sections.append(_section(heading, plain_text(feedback)))
        direction = brief.get('quality_guidance')
        if direction:
            sections.append(_section('局部调整方式', plain_text(direction)))
        else:
            sections.append(_section('修改范围', '基于选中版本修改，只改变本轮提出的内容；其余主体特征和已明确要求继续保留。'))
        if not submitted and task.get('status') not in ('running', 'queued'):
            sections.append(_section('下一步', '以上为本地整理的修改说明，尚未提交模型。点击“基于选中图修改”开始本轮；不会新增独立任务。'))
        else:
            sections.append(_section('执行说明', '本轮按最新修改要求执行；这份文字由本地任务记录整理，不是模型思考过程。'))
    if suggested:
        sections.append(_section('本轮自动返工建议', plain_text(suggested)))
        sections.append(_section('建议的优先级', '这是检查模型提出的修正建议，不是人工要求；与原始描述和你的最新意见冲突时忽略。'))
    if not feedback and not suggested:
        variant = task_variant(task)
        if variant.get('count', 1) > 1:
            sections.append(_section('方案 ' + str(variant['index']) + '/' + str(variant['count']) + ' · ' + variant['label'], plain_text(variant.get('instructions', ''))))
        expanded = task.get('expanded_direction')
        if expanded:
            sections.append(_section('AI 整理的画面建议', plain_text(expanded, 2000)))
        else:
            hints = {'poster': '突出主体和主次关系，留白服从你的描述；未要求时不添加标题、品牌和水印。',
                     'illustration': '围绕主体和动作组织画面，保持用户指定的画风，以构图、配色和材质建立层次。',
                     'product': '保持产品形状和结构，使用合理光源区分材质，不虚构产品功能。'}
            sections.append(_section('画面安排', hints.get(spec.get('skill'), '按你的原始描述绘制；有参考图时按指定用途使用。')))
        draft = spec.get('draft_direction')
        if draft:
            sections.append(_section('已采用的创作草案', plain_text(draft, 1600)))
    state = task.get('status', '')
    labels = {'planned': '本地说明已准备，确认后才调用模型。', 'queued': '等待前面的方案完成，尚未开始本任务。',
              'running': '任务正在执行；可切到图片页查看实时阶段。', 'awaiting_review': '当前图片已保存，可查看或继续提出修改。',
              'needs_revision': '已记录意见，提交修改后生成下一版本。', 'accepted': '你已确认满意。',
              'failed': '本轮未完成，请查看任务记录。', 'uncertain': '执行结果未确认，请先核对供应商记录，避免重复计费。',
              'needs_resume': '上次任务中断，需你确认后恢复。', 'cancelled': '已停止后续执行。'}
    sections.append(_section('当前状态', labels.get(state, '请查看任务记录。')))
    if task.get('automatic_stop_reason'):
        sections.append(_section('自动流程停止原因', plain_text(task['automatic_stop_reason'])))
    return sections


def _research(task):
    runs = [row for row in task.get('research_runs', []) if isinstance(row, dict)]
    sections = []
    latest = next((row for row in reversed(runs) if row.get('status') == 'returned'), None)
    facts = latest.get('facts', '') if latest else task.get('research', '')
    if facts:
        sections.append(_section('已取得的资料摘要', plain_text(facts, 2600)))
        sections.append(_section('使用方式', '资料仅供核对事实，不能覆盖原始画面要求；装备版本和角色外观不明确时，以你的参考图为准。'))
    else:
        sections.append(_section('参考资料', '尚无已完成的检索结果。' if task.get('spec', {}).get('allow_search') else '本任务未开启联网查资料。'))
    references = latest.get('references', []) if latest else task.get('references', [])
    if references:
        sections.append(_section('资料来源', '\n'.join('• ' + source_label(row) for row in references[:12] if isinstance(row, dict))))
        sections.append(_section('完整链接', '完整来源链接与原始资料保存在任务导出中。'))
    if runs:
        labels = {'started': '正在查询', 'returned': '已返回', 'failed': '未完成', 'uncertain': '结果未确认'}
        sections.append(_section('最近检索记录', '\n'.join('第 ' + str(row.get('round_index', '?')) + ' 轮 · ' + labels.get(row.get('status'), '状态未记录') + ' · ' + plain_text(row.get('query', ''), 200) for row in runs[-5:])))
    return sections


def _parameters(task):
    spec = task.get('spec', {})
    models = task.get('models', {})
    size = spec.get('size', 'auto')
    batch = task.get('batch') or task_variant(task)
    details = ['输出尺寸：' + ('由服务自动决定' if size == 'auto' else str(size).replace('x', ' × ') + ' px'),
               '图片质量：' + str(task.get('quality', 'auto')) + ('（服务默认）' if task.get('quality', 'auto') == 'auto' else ''),
               '当前独立方案：' + str(batch.get('index', 1)) + '/' + str(batch.get('count', 1)),
               '工作方式：' + str(spec.get('workflow', '快速出图')),
               '出图后检查：' + ('开启' if spec.get('auto_review') or spec.get('automatic') else '关闭'),
               '自动返工：' + ('最多 ' + str(spec.get('max_auto_reworks', 1)) + ' 次' if spec.get('automatic') else '关闭'),
               '资料查询：' + (('每轮更新' if spec.get('search_policy', 'once') == 'each_round' else '仅首次') if spec.get('allow_search') else '关闭')]
    from style_presets import STYLE_NAMES,active_style
    current_style=active_style(task)
    if current_style:
        details.insert(2,'当前画风：'+STYLE_NAMES.get(current_style.get('style_id'),'按原始描述'))
        if current_style.get('query'):details.append('公开风格查询：'+current_style['query'])
    sections = [_section('本任务参数', '\n'.join(details))]
    request=task.get('revision_request') or {}
    if request.get('selection'):
        a,b,c,d=request['selection']['box']
        sections.insert(0,_section('本轮局部修改',f'原图坐标：左 {a}、上 {b}、右 {c}、下 {d}。选区 {c-a} × {d-b} px。\n服务生成整图，本机只合成选区内像素；选区外保留原图，不自动缩放返回图片。'))
    if spec.get('mode') == 'live':
        provider = task.get('provider', {})
        model_lines = ['图片模型：' + str(models.get('image', '未指定')),
                       '文字模型：' + str(models.get('text', '未指定')),
                       '看图模型：' + str(models.get('vision', models.get('text', '未指定'))),
                       '图片服务：' + ('本机 '+task['prompt_engine_context']['image_target']['backend'] if task.get('prompt_engine_context',{}).get('image_target') else source_label({'url': provider.get('base_url', '')}))]
        sections.append(_section('模型与服务', '\n'.join(model_lines)))
        limits = ['图片上限：' + str(spec.get('max_images', 1)) + ' 张（包含本任务返工）',
                  '外部调用上限：' + str(spec.get('max_calls', '按流程限制')) + ' 次']
        if task.get('estimate') is None or not any(task.get('rates', {}).values()):
            limits.append('费用：未知，以供应商账单为准。')
        else:
            limits.append('本地估算预留：$' + str(task.get('estimate')) + '；不是供应商账单。')
        if spec.get('budget') is not None:
            limits.append('本地估算停止额度：$' + str(spec['budget']))
        sections.append(_section('执行边界与费用', '\n'.join(limits)))
    else:
        sections.append(_section('免费演示', '生成的是流程占位图，不是真实 AI 图片，不联网调用模型。'))
    bundle = spec.get('prompt_skill') or {}
    if isinstance(bundle, dict) and bundle.get('id') not in (None, 'none'):
        sections.append(_section('提示词辅助', '智能辅助：整理构图、主体一致性、材质与光影表达；不额外调用模型。'))
        sections.append(_section('开源参考的实际接入方式', '\n'.join(row['name'] + '：' + row['use'] for row in SOURCES)))
    return sections


def _history(task):
    sections = []
    artifacts = {row.get('id'): i + 1 for i, row in enumerate(task.get('artifacts', [])) if isinstance(row, dict)}
    reviews = [row for row in task.get('reviews', []) if isinstance(row, dict) and row.get('reviewer') == 'human']
    for index, row in enumerate(reviews[-12:], max(1, len(reviews) - 11)):
        version = artifacts.get(row.get('artifact_id'))
        title = '第 ' + str(index) + ' 次反馈' + (' · 版本 ' + str(version) if version else '')
        sections.append(_section(title, '已确认满意。' if row.get('accepted') else plain_text(row.get('issues', ''))))
    if not sections:
        sections.append(_section('修改记录', '尚未提交人工修改意见。每轮修改会保留在原任务中。'))
    sections.append(_section('检查与原始记录', '视觉检查全文可在“查看检查结果”打开；完整提示词、调用与检索记录随任务导出。'))
    return sections


def present_brief(task):
    return _current(task)


def brief_pages(task):
    return [{'id': 'current', 'title': '本轮绘图说明', 'sections': _current(task)},
            {'id': 'research', 'title': '参考资料', 'sections': _research(task)},
            {'id': 'parameters', 'title': '执行参数', 'sections': _parameters(task)},
            {'id': 'history', 'title': '修改记录', 'sections': _history(task)}]


def brief_text(task):
    return '\n\n'.join(section['heading'] + '\n' + section['body']
                       for page in brief_pages(task) for section in page['sections'])
