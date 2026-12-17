"""Conservative, local delivery intent; model production still needs approval.

The decision describes a requested deliverable, never tool authorization. Explicit
settings take precedence. Auto mode ignores UI labels, negative requests and
future/reference-only mentions; contradictory delivery requests remain ambiguous.
No model, network, project write or tool dispatch occurs here.
"""
from dataclasses import asdict, dataclass
import copy
import hashlib
import json
import re


SCHEMA = 2
CHOICES = frozenset(('auto', 'images', 'model3d', 'vfx'))
TYPES = frozenset(('images', 'model3d', 'vfx', 'ambiguous'))
_SPLIT = re.compile(r'[^，,。；;！？!?\n]+')
_UI_CAPTION_PREFIX = re.compile(r'(?:按钮|标签|文案|菜单|标题|文字|显示|写上|写着|名称|入口|名为|标为).{0,8}$')
_QUOTED = re.compile(r'“[^”\n]*”|‘[^’\n]*’|"[^"\n]*"|\x27[^\x27\n]*\x27|「[^」\n]*」|『[^』\n]*』|`[^`\n]*`')
_MODEL_WORD = re.compile(r'建模型?|(?:3[dD]|三维)[\w\s\u4e00-\u9fff]{0,12}模型|(?:3[dD]|三维|低模|高模|游戏|可编辑|角色|装备|物件|几何)模型|(?<![a-z0-9_])(?:blend|glb|gltf|fbx|obj)(?![a-z0-9_])', re.I)
_NEGATIVE = re.compile(r'(?:不要|不需要|无需|不需|不用|不必|禁止|避免|无需再|不允许|不打算|不能|不可以|不想|并非要|不是要|并非|不是|不|not\s+to|do\s+not|no\s+)\s*(?:(?:再|进行|任何|实际|去|做|制作|生成|输出|交付|导出|一个|这次|本轮)\s*)*$', re.I)
_NEGATIVE_AFTER = re.compile(r'^\s*(?:不需要|无需|不用|不必|禁止|取消|暂不(?:需要|进行|制作|输出)?)(?:[\s，,。；;]|$)')
_REFERENCE_CONTEXT = re.compile(r'(?:建模(?:(?:用的?|所需的?|的)?参考|设置|按钮|入口|功能|工具|软件|说明|文档|服务|选项|状态|进度|菜单|页签|标签|配置|面板|区域|开关|控件)|(?:模型|3[dD]模型|三维模型)(?:参考|设置|按钮|入口|工具|软件|说明|选择|服务)|(?:供|用于|用作).{0,8}建模|(?:参考|导入|打开|查看|渲染|预览).{0,12}(?:模型|\.?glb|\.?gltf|\.?blend|\.?obj|\.?fbx))', re.I)
_FUTURE = re.compile(r'(?:后续|以后|将来|未来|日后|后面|下次|下一轮|稍后).{0,18}$')
_IMAGE = r'(?:PNG|JPE?G|WEBP|图片|截图|效果图|设计图|参考图|海报|插画|图标|透明图|页面图|界面图)'
_IMAGE_ONLY = re.compile(r'(?:只|仅|仅仅)(?:要|需|需要|交|交付|输出|导出|提供|做|制作|生成|画|绘制|保留|优化|重绘)\s*.{0,40}?' + _IMAGE, re.I)
_IMAGE_DELIVERY = re.compile(r'(?:交付|输出|导出|提供|做|制作|生成|画|绘制|优化|重绘).{0,40}?' + _IMAGE, re.I)
_MODEL_ACTION = re.compile(r'(?:制作|生成|做|产出|创建|构建|交付|输出|提供|需要|要).{0,24}?(?:(?:3[dD]|三维)[\w\s\u4e00-\u9fff]{0,12}模型|低模|高模|游戏模型|可编辑模型|角色模型|装备模型|物件模型|几何模型)', re.I)
_FORMAT_ACTION = re.compile(r'(?:交付|输出|导出|保存|提供|给我|需要|要).{0,40}?(?:\.?(?<![a-z0-9_])(?:blend|glb|gltf|obj|fbx)(?![a-z0-9_]))', re.I)
_MODELING = re.compile(r'建模(?:型)?')
_BARE_MODEL_TASK = re.compile(r'^(?:请|帮我|需要|要|现在|当前|本轮|这次|进行|开始|立即|实际|给|为|把|将|对|这个|这件|一下|做|制作|生成|产出|提供|交付|\s)*$')
_UI_SUFFIX = re.compile(r'^\s*(?:的\s*)?(?:[一二三四五六七八九十两0-9]+个)?(?:按钮|菜单|选项|入口|标签|文案|文字|设置|功能|说明)')


@dataclass(frozen=True)
class DeliveryDecision:
    type: str
    source: str
    evidence: tuple
    ambiguity: bool
    requirement_revision: int
    input_fingerprint: str
    reason: str
    negated_evidence: tuple = ()
    schema: int = SCHEMA

    def as_dict(self):
        value = asdict(self)
        value['evidence'] = list(value['evidence'])
        value['negated_evidence'] = list(value['negated_evidence'])
        return value


def input_fingerprint(project):
    """Invalidate a frozen decision when its requirement, setting or revision changes."""
    value = {'requirement': project.get('requirement', ''),
             'delivery': project.get('settings', {}).get('delivery', 'auto'),
             'requirement_revision': project.get('input_revision', 0)}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def _evidence(text, start, end, kind):
    return {'text': text[start:end], 'start': start, 'end': end, 'kind': kind}


def _mask_ui_quotes(text):
    result = list(text)
    for match in _QUOTED.finditer(text):
        prefix, suffix = text[max(0, match.start()-20):match.start()], text[match.end():match.end()+20]
        if _MODEL_WORD.search(match.group()) and (_UI_CAPTION_PREFIX.search(prefix) or _UI_SUFFIX.search(suffix)):
            result[match.start():match.end()] = ' ' * (match.end()-match.start())
    return ''.join(result)


def _excluded(clause, start, end):
    before = clause[:start]
    following = clause[end:]
    inside_negative = before.endswith('不') and clause[start:end].startswith(('要', '需要', '需', '用', '必'))
    if inside_negative or _NEGATIVE.search(before) or _NEGATIVE_AFTER.search(following):
        return 'negated'
    if _UI_SUFFIX.search(following):
        return 'reference_or_ui'
    if _FUTURE.search(before):
        return 'future_use'
    # The source is an input/reference, or the mention names a UI/tool feature.
    for match in _REFERENCE_CONTEXT.finditer(clause):
        if match.start() < end and start < match.end():
            return 'reference_or_ui'
    return None


def decide_delivery(project, *, use_snapshot=True):
    """Return a JSON-safe decision. Ambiguous auto requests require user resolution.

    A caller may persist this result as ``project['delivery_decision']``. A stored
    decision is reused only for the exact input fingerprint and schema. This
    prevents later stages from independently reclassifying an unchanged task.
    """
    text = project.get('requirement', '')
    if not isinstance(text, str):
        raise ValueError('交付类型判断需要文字需求。')
    choice = project.get('settings', {}).get('delivery', 'auto')
    if choice not in CHOICES:
        raise ValueError('交付类型设置无效。')
    revision = project.get('input_revision', 0)
    fingerprint = input_fingerprint(project)
    if use_snapshot:
        old = project.get('delivery_decision')
        if (isinstance(old, dict) and old.get('schema') == SCHEMA and
                old.get('input_fingerprint') == fingerprint and
                old.get('type') in TYPES and old.get('ambiguity') is (old.get('type') == 'ambiguous') and
                (choice == 'auto' or old.get('type') == choice)):
            return copy.deepcopy(old)

    def result(kind, source, evidence=(), negated=(), reason=''):
        return DeliveryDecision(kind, source, tuple(evidence), kind == 'ambiguous',
                                revision, fingerprint, reason, tuple(negated)).as_dict()

    if choice != 'auto':
        return result(choice, 'explicit_setting', reason='使用用户明确选择的交付类型。')

    animation=[]
    for piece in _SPLIT.finditer(text):
        clause=piece.group()
        for match in re.finditer(r'(?:制作|生成|交付|导出|做|需要|要).{0,30}?(?:特效动画|特效序列帧|序列帧特效|动态特效|循环特效|特效.{0,6}动画)',clause):
            if (_NEGATIVE.search(clause[:match.start()]) or _FUTURE.search(clause[:match.start()]) or _NEGATIVE_AFTER.search(clause[match.end():]) or _UI_SUFFIX.search(clause[match.end():])
                    or re.search(r'(?:不要|不需要|无需|不用).{0,12}(?:特效|动画)',match.group())):
                continue
            if re.search(r'(?:按钮|标签|标题|文案).{0,12}$',clause[:match.start()]):
                continue
            animation.append(_evidence(text,piece.start()+match.start(),piece.start()+match.end(),'vfx_delivery'))
    masked = _mask_ui_quotes(text)
    model, image_only, images, excluded, vague = [], [], [], [], []
    for piece in _SPLIT.finditer(masked):
        clause, offset = piece.group(), piece.start()
        for regex, bucket, kind in ((_IMAGE_ONLY, image_only, 'image_only'),
                                     (_IMAGE_DELIVERY, images, 'image_delivery')):
            for match in regex.finditer(clause):
                # "只要3D模型，不要PNG" must not become an image-only request.
                # Scope words between the action and image noun are not an
                # image-only deliverable; their own explicit evidence wins.
                image_tail = match.group()
                negated_tail = re.search(r'(?:不要|不需要|无需|不用|禁止).{0,12}' + _IMAGE, image_tail, re.I)
                if not _NEGATIVE.search(clause[:match.start()]) and not negated_tail and not (
                        kind == 'image_only' and _MODEL_WORD.search(image_tail)):
                    bucket.append(_evidence(text, offset+match.start(), offset+match.end(), kind))
        spans = set()
        for regex, kind in ((_MODEL_ACTION, 'model_delivery'), (_FORMAT_ACTION, 'model_format'),
                            (_MODELING, 'modeling_action')):
            for match in regex.finditer(clause):
                start, end = match.span()
                if (start, end) in spans:
                    continue
                spans.add((start, end))
                why = _excluded(clause, start, end)
                evidence = _evidence(text, offset+start, offset+end, why or kind)
                if why:
                    excluded.append(evidence)
                    continue
                if kind == 'modeling_action':
                    prefix = clause[:start].strip()
                    suffix = clause[end:].strip()
                    # A bare noun/feature mention is not a request to produce geometry.
                    if (not prefix and not suffix) or (prefix and _BARE_MODEL_TASK.fullmatch(prefix)):
                        vague.append(evidence)
                        continue
                    if not re.search(r'(?:给|为|把|将|对|做|制作|生成|请|需要|要)', prefix) and not suffix:
                        vague.append(evidence)
                        continue
                model.append(evidence)

    # An explicitly image-only deliverable and a positive model output are a
    # contradictory scope, not permission to change tools or discard one side.
    if animation:
        if image_only and not model and re.search(r'(?:不要|不需要|无需|不用).{0,5}动画',text[animation[-1]['end']:]):
            return result('images','animation_cancelled',image_only,animation,reason='后续明确取消动画并仅交付图片。')
        if model or image_only:
            return result('ambiguous','conflicting_animation_deliverables',animation+model+image_only,excluded,
                          '同时出现动画与模型或仅图片要求，请分别建立任务或明确本轮交付类型。')
        return result('vfx','inferred_animation_deliverable',animation,excluded,
                      reason='明确要求特效动画；先确认透明设计与时序，再制作真实序列帧。')
    if model and image_only:
        return result('ambiguous', 'conflicting_deliverables', model+image_only, excluded,
                      '同时出现仅图片交付和模型交付要求，请明确本轮交付类型。')
    if model:
        return result('model3d', 'inferred_model_deliverable', model, excluded,
                      '需求明确要求制作模型或交付可编辑模型文件；仍须先确认设计图。')
    if image_only or images:
        return result('images', 'inferred_image_deliverable', image_only or images, excluded,
                      '本轮交付为图片；建模参考、否定和界面文案不改变交付类型。')
    if vague:
        return result('ambiguous', 'unclear_model_intent', vague, excluded,
                      '提到了建模，但未明确模型对象或交付内容，请选择图片或3D模型。')
    return result('images', 'default_image_workflow', (), excluded,
                  '没有明确的模型交付要求，沿用图片素材工作流。')
