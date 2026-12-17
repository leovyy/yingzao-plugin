"""Reference-led art direction shared by desktop and host execution.

The rules are our task-specific implementation of design-brief, critique and
targeted-refinement mechanisms. No external scoring model, weights or API is
loaded. Subjective advice never grants technical or human acceptance.
"""
import copy
import hashlib
import json
import time

PROFILE_LABELS = {'preserve': '遵循需求与参考', 'game_ui': '游戏界面与排版',
                  'game_asset': '游戏素材与套组', 'illustration': '插画与整体构图'}
PROFILES = {
    'preserve': ('参考优先', '画面或素材与用户原意及明确参考的风格一致，不自行换身份、题材或品牌。'),
    'game_ui': ('界面可用性', '建立明确的信息层级、对齐和分组；让主要操作突出，保留文字可读性及真实任务空间。'),
    'game_asset': ('素材可用性', '在目标使用尺度核对轮廓、重心、主体留边、材质和光向；同套素材保持共同的视角与细节密度。'),
    'illustration': ('整体构图', '让焦点、前中后景、负空间和色调服务题材与情绪；保持有意图的细节层级。')}
GAME_CRAFT_GUIDANCE = {
    'game_ui': (
        '先从确认图锁定三至五个视觉锚点，包括轮廓、主辅色职责、材质、光向和纹理尺度。参考图的布局、风格和主体身份分别使用。',
        '主操作或选中态保留集中高光，普通控件用克制的窄包边和哑光底板。留出文字安静区，装饰只落在转角或视觉焦点。',
        '长边、角饰和中区具备独立复用的形状。避免满页金光、均匀噪点、镜面塑料感、随机雕花与伪文字。'),
    'game_asset': (
        '沿用确认图的轮廓、色彩职责、光向和纹理尺度。按最终使用像素设计，一件一主体，清楚区分金属、石材和底板。',
        '同组状态锁定轮廓、边宽、对齐和内部留白，仅改变必要的明暗或强调色。独立透明控件保留真实半透边缘，动态标签留给界面绘制。',
        '先看实装尺寸轮廓，再看细节。透明件在深底、浅底和目标画面分别检查灰边、白边及残留底色。')}
BRIEF_FIELDS = {'purpose': '用途', 'audience': '使用人群', 'mood': '情绪与气质',
    'palette': '色彩角色', 'hierarchy': '视觉层级', 'spacing': '留白与节奏',
    'materials': '材质', 'perspective': '视角', 'lighting': '光照方向',
    'detail_density': '细节密度', 'avoid': '明确避免的倾向'}
SOURCES = (
    'https://github.com/pbakaus/impeccable',
    'https://github.com/anthropics/skills/tree/main/skills/frontend-design',
    'https://github.com/nextlevelbuilder/ui-ux-pro-max-skill',
    'https://github.com/zai-org/VisionReward',
    'https://github.com/wuyoscar/GPT-Image2-Skill/tree/135d873e1a843db5f122a15ddda02bd2845d4d25/skills/get-prompt-from-image',
    'https://github.com/Orama-Interactive/Pixelorama/blob/master/src/Palette/Palette.gd',
    'https://github.com/godotengine/godot-docs/blob/master/classes/class_ninepatchrect.rst',
    'https://github.com/abagames/agentic-gamedev-skills/blob/main/.agents/skills/generating-dot-assets/references/validation.md')


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode('utf-8')).hexdigest()


def normalize(profile='preserve', notes='', brief=None):
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ValueError('审美方向无效。')
    if not isinstance(notes, str) or len(notes) > 1600:
        raise ValueError('审美补充说明最多1600字。')
    if brief is None:brief = {}
    if not isinstance(brief, dict) or set(brief) - set(BRIEF_FIELDS):
        raise ValueError('结构化设计说明字段无效。')
    if any(not isinstance(value, str) or len(value) > 500 for value in brief.values()):
        raise ValueError('每项结构化设计说明最多500字。')
    return {'schema': 1, 'profile': profile, 'notes': notes.strip(),
            'brief': {key: value.strip() for key, value in brief.items() if value.strip()}}


def direction(project):
    value = project.get('aesthetic_direction')
    clean = normalize(value.get('profile', 'preserve'), value.get('notes', ''), value.get('brief')) if isinstance(value, dict) else normalize()
    return dict(clean, enabled=isinstance(value, dict), fingerprint=digest(clean))


def save_direction(store, pid, profile, notes='', brief=None):
    # A simple notes editor must not erase a host-created structured brief.
    retained = direction(store.get(pid))['brief'] if brief is None else brief
    clean = normalize(profile, notes, retained)
    def apply(doc):
        previous = doc.get('aesthetic_direction')
        if previous == clean:return
        if previous is not None:
            doc.setdefault('aesthetic_direction_history', []).append({'value': copy.deepcopy(previous), 'replaced_at': time.time()})
        doc['aesthetic_direction'] = copy.deepcopy(clean)
        doc['style_revision'] = doc.get('style_revision', 0) + 1
        doc['input_revision'] += 1
        if any(row['status'] == 'running' for row in doc['runs']):doc['pause_requested'] = True
        # Keep every candidate and prior human decision. Existing reviews become
        # stale via the input/style revisions; no image is regenerated here.
        for asset in doc['assets']:
            if not asset['locked']:
                asset['revision'] += 1
                asset['state'] = 'review' if asset.get('current_version') else 'draft'
        store.event(doc, '审美方向已保存；原图、候选和人工记录保留，新方向需重新复核，不自动返工或接受。')
    store.change(pid, apply)
    return direction(store.get(pid))


def guidance(project):
    value = direction(project)
    if not value['enabled']:return ''
    lines = ['审美设计说明（辅助方向，不能覆盖用户硬要求、身份、选区或明确参考）：',
        '方向：' + PROFILE_LABELS[value['profile']] + '。' + PROFILES[value['profile']][1],
        '先明确构图、主次色职责和视觉焦点，再安排细节；避免无理由的卡片堆叠、装饰和强调色过载。',
        '保留有意图的品牌色与特殊风格，不机械禁用紫色、渐变、某种字体或某种材质。',
        '参考图用于明确指定的属性；不要为了看起来精致而改变角色身份、数量、布局锁定区或产品用途。']
    lines.extend(GAME_CRAFT_GUIDANCE.get(value['profile'], ()))
    lines.extend(BRIEF_FIELDS[key] + '：' + val for key, val in value['brief'].items())
    if value['notes']:lines.append('用户补充：' + value['notes'])
    lines.append('审美建议需给可见证据和局部修改办法，不能虚构分数，不能代替技术合格或人工接受。')
    return '\n'.join(lines)


def rubric(project, asset=None):
    """Fixed caller-owned aesthetic dimensions, separate from hard acceptance."""
    value = direction(project)
    profile = value['profile']
    common = [('intent', '题材、身份与明确参考得到保留；没有为了装饰改变用户原意'),
        ('color', '色彩有主次与强调职责；明暗和饱和度服务焦点，避免无理由的强调色过载'),
        ('reference', '有给定参考或风格基准时，材质、视角、光向与细节密度协调；无参考时只评价可见内部一致性'),
        ('repair', '对每项问题给出画面位置、可见证据和可执行的局部修改建议；无法从图判断则uncertain')]
    if profile == 'game_ui' or (asset and asset.get('kind') in ('panel', 'button', 'text')):
        specific = [('hierarchy', '信息层级、分组、对齐和留白清晰，主要操作有明确优先级'),
            ('readability', '文字、图标与控件在交付尺度下清楚可辨，没有重叠或拥挤；不能仅凭图片宣称交互或无障碍测试已通过')]
    elif profile == 'illustration':
        specific = [('composition', '主体焦点、前中后景与负空间服务题材，没有意外裁切或视觉竞争'),
            ('coherence', '空间、光照和材质表现协调；有意图的风格化不当成错误')]
    else:
        specific = [('silhouette', '主体轮廓、重心与留边适合实际使用尺度；小图仍能辨识主要形状'),
            ('material', '材质、光照和细节有层次，没有无理由噪点、糊边或重复装饰；透明边缘需看实际图而非只看缩略图')]
    if profile in GAME_CRAFT_GUIDANCE:
        specific.append(('craft', '结合目标像素与明确参考，核对边宽、光向、纹理尺度与装饰密度；指出泛光、塑料感、伪文字等可见位置'))
        if asset and asset.get('transparent'):
            specific.append(('edge', '透明控件的目标尺寸轮廓清楚。分别在深底与浅底检查边缘；没有合成图时将残边结论标为uncertain'))
    return [{'criterion_id': 'a_' + digest([profile, ident, rule])[:20],
             'requirement': rule, 'source': 'aesthetic_advisory'} for ident, rule in common + specific]
