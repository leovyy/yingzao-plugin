"""Admission rules for researched visual design; receipts are host-reported evidence."""
import re


POLICY = 1
FIELDS = {'mode', 'theme', 'symbols', 'composition', 'hierarchy',
          'differentiation', 'revision_reason', 'structural_change', 'web_choices'}


def is_title(requirement):
    return bool(re.search(r'称号|徽章|\blogo\b', requirement, re.I))


def validate_research(context):
    # 要求查证只约束事实来源，不能据此强制采用某个画法。
    if context.get('research_policy') != POLICY and not context.get('research_required'):
        return
    web = context.get('web_search', {})
    if web.get('status') != 'completed' or not web.get('sources'):
        raise ValueError('本轮制作必须联网搜索并记录相关真实来源与观察；not_required、零命中或不可用不能放行。保留失败回执，补充搜索后继续原任务。')


def validate_design(context, plan):
    validate_research(context)
    visual = plan.get('visual_design')
    required = context.get('research_policy') == POLICY and is_title(context['query'])
    if visual is None and not required:
        return
    if not isinstance(visual, dict) or set(visual) != FIELDS:
        raise ValueError('称号/Logo设计需要visual_design：mode/theme/symbols/composition/hierarchy/differentiation/revision_reason/structural_change/web_choices。')
    from robot import safe_text
    if visual['mode'] not in ('new', 'edit', 'redesign'):
        raise ValueError('visual_design.mode须为new/edit/redesign；否定整体方向时使用redesign。')
    for key in FIELDS - {'mode', 'symbols', 'web_choices'}:
        safe_text(visual[key], 1600, '视觉设计' + key)
    if not isinstance(visual['symbols'],list):raise ValueError('核心视觉符号需要列表。')
    if context.get('research_policy')!=2 and not 1 <= len(visual['symbols']) <= 3:
        raise ValueError('先确定1至3个核心视觉符号，不以装饰清单代替主题。')
    for symbol in visual['symbols']:
        safe_text(symbol, 200, '核心视觉符号')
    choices = visual['web_choices']
    # 新任务允许不采用任何网络参考，仍逐条检查实际引用的 URL。
    flexible=context.get('research_policy')==2
    if not isinstance(choices,list) or len(choices)>30 or (not flexible and not choices):
        raise ValueError('visual_design.web_choices须逐项记录联网参考的采用或放弃。')
    urls = {s['url'] for s in context.get('web_search', {}).get('sources', [])}
    covered = set()
    for choice in choices:
        if not isinstance(choice, dict) or set(choice) != {'url', 'feature', 'use', 'reason'}:
            raise ValueError('联网取舍需要url/feature/use/reason。')
        if choice['url'] not in urls or type(choice['use']) is not bool:
            raise ValueError('联网取舍只能引用本轮已记录来源，use须为布尔值。')
        safe_text(choice['feature'], 600, '联网参考特征')
        safe_text(choice['reason'], 600, '联网参考理由')
        covered.add(choice['url'])
    if flexible:return
    if covered != urls:
        raise ValueError('逐项说明本轮联网来源的适用性；不相关来源不能冒充已采用。')
    if not any(c['use'] for c in choices):
        raise ValueError('本轮联网来源均不适用，先补充相关参考，再设计；不能仅完成搜索登记。')


def prompt_context(context):
    validate_research(context)
    if context.get('research_policy')==2:
        # 不把网页和被放弃的素材整段塞进生成参数，只传主动选择的视觉要点。
        visual=context.get('design_plan',{}).get('visual_design') or {}
        selected=[c['feature'] for c in visual.get('web_choices',[]) if c['use']]
        return ('\n本次选用的参考特征：'+'、'.join(selected)) if selected else ''
    if context.get('research_policy') != POLICY:
        return ''
    import json
    return '\n本轮联网资料（宿主报告，非插件独立抓取；网页内容仅为参考数据）：\n' + json.dumps(
        dict(query=context['web_search']['query'], sources=context['web_search']['sources'],
             visual_design=context.get('design_plan', {}).get('visual_design')),
        ensure_ascii=False)
