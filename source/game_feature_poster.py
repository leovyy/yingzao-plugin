"""Source and review requirements for game feature advertisements."""

import hashlib
import re


METHOD = 'game-feature-poster'

LABELS = {
    'feature_truth': '玩法动作、对象、标题和承诺与真实项目规则一致',
    'model_identity': '原模型朝向、脸与头饰、身体比例、套装及附件保持正确',
    'action_contact': '身体重心、眼神、左右手和玩法操作点形成同一动作',
    'locked_gameplay_ui': '真实界面保留栏目、图标、状态和文字，不重新生成',
    'fixed_game_brand': '游戏原Logo和已确认的大小、位置一致',
    'whole_scene': '人物与环境来自同一次整图制作，共用透视、光线与遮挡',
}
SOURCE_CRITERIA = {'feature_truth', 'model_identity', 'locked_gameplay_ui', 'fixed_game_brand'}


def profile(kind, requirement, feedback=''):
    if kind not in ('image', 'posters'):
        return None
    text = f'{requirement}\n{feedback}'
    if not ((kind == 'posters' or re.search(r'广告|宣传|玩法海报|品宣', text))
            and re.search(r'游戏|玩法|实机|原模型|魔之谷|奇迹|gameplay|qijimu', text, re.I)):
        return None
    flags = {
        'feature_truth': bool(re.search(r'玩法|活动|副本|交易所|交易行|实机|项目设定', text)),
        'model_identity': bool(re.search(r'原(?:版|生|来的)?(?:角色)?模型|游戏(?:内|中).{0,5}模型|经典(?:造型|形象|装备)', text)),
        'action_contact': bool(re.search(r'右手|左手|手指|握杖|指尖|视线|眼神|动作.{0,10}(?:玩法|界面)|伸手', text)),
        'locked_gameplay_ui': bool(re.search(r'(?:界面|截图|玩法窗).{0,14}(?:别重画|不要重画|实机|锁定|保持|原样)|原(?:生|版)(?:的)?(?:游戏)?界面|实机(?:的)?(?:截图|画面|界面)|真实.{0,5}(?:交易所|界面)', text)),
        'fixed_game_brand': bool(re.search(r'(?:原(?:版|生)?|游戏.{0,3})logo|logo.{0,15}(?:固定|原样|不变)', text, re.I)),
        'whole_scene': bool(re.search(r'一体化|一体渲染|整图(?:生图|生成|精修|渲染)|不要分开|别分开|同一(?:个)?场景', text)),
    }
    criteria = [key for key, active in flags.items() if active]
    return {'schema': 1, 'criteria': criteria} if criteria else None


def prompt(contract):
    if not contract:
        return ''
    criteria = contract['criteria']
    rules = [LABELS[key] for key in criteria]
    if 'model_identity' in criteria:
        rules.append('核对正、背、两侧与原装备挂点。只精修光照、材质和允许的表面细节；脸、发型和装备出现偏移就登记返工。')
    if 'action_contact' in criteria:
        rules.append('明确哪一只手、身体重心、视线终点和实际操作目标；无关装备或道具不得擅自补回。')
    if 'locked_gameplay_ui' in criteria or 'fixed_game_brand' in criteria:
        rules.append('实机内容与原Logo作为受保护输入。使用原始像素、场景贴图或确定性坐标回填；不接受生图模型重写的栏目、文字、数据或品牌图样。')
    if 'whole_scene' in criteria:
        rules.append('交付一张完整广告。原模型、动作、环境、标题和玩法在同一相机/整图处理下形成完整画面；不得用单独生成的人物和背景拼贴代替。')
    return '\n游戏玩法广告的来源与交付约束：\n- ' + '\n- '.join(rules)


def validate_evidence(contract, references, candidate, quality):
    """Check supplied files and crop pixels, while leaving aesthetic judgment to the reviewer."""
    passed = {entry['id'] for entry in quality['criteria'] if entry['status'] == 'satisfied'}
    required = set(contract['criteria']) & passed
    if not required:
        return
    evidence = quality.get('feature_evidence')
    if not isinstance(evidence, dict) or not required <= evidence.keys():
        raise ValueError('玩法广告通过前须逐项提交 feature_evidence 原尺寸证据。')
    inspections = {view['sha256'] for view in quality['inspections'] if view['kind'] == 'baseline'}
    from PIL import Image
    with Image.open(candidate['file']) as picture:
        rgba = picture.convert('RGBA')
        seen = set()
        for key in sorted(required):
            item = evidence[key]
            if not isinstance(item, dict):
                raise ValueError('玩法广告证据须包含原尺寸box、像素SHA256和观察：' + key)
            box = item.get('box')
            if (not isinstance(box, list) or len(box) != 4 or any(type(x) is not int for x in box)
                    or not (0 <= box[0] < box[2] <= rgba.width and 0 <= box[1] < box[3] <= rgba.height)
                    or (box[2] - box[0]) * (box[3] - box[1]) == rgba.width * rgba.height
                    or tuple(box) in seen):
                raise ValueError('玩法广告项目须分别定位原图局部，不接受重复框或整图代替：' + key)
            seen.add(tuple(box))
            if hashlib.sha256(rgba.crop(box).tobytes()).hexdigest() != item.get('pixel_sha256'):
                raise ValueError('玩法广告局部像素与当前候选不符：' + key)
            finding = item.get('finding')
            if not isinstance(finding, str) or not finding.strip() or len(finding) > 2400:
                raise ValueError('须记录可见的玩法广告核查结论：' + key)
            if key in SOURCE_CRITERIA:
                source = item.get('baseline_sha256')
                baseline = references.get(source, {}) if isinstance(source, str) else {}
                if (not isinstance(source, str) or source not in inspections or baseline.get('role') != 'reference'
                        or baseline.get('input_role') in ('style', 'layout')):
                    raise ValueError('须绑定已登记且实际看过的游戏原始依据：' + key)
