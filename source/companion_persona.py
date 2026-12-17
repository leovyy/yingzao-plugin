"""Local speaking styles for Yaya; never a model route or production prompt."""
import json
from pathlib import Path

DEFAULT = {'style': 'cute', 'intensity': 'light'}
STYLES = {
    'natural': ('自然', '自然、亲切、直接，像可靠的创作伙伴，不刻意卖萌。',
                '找到啦，这里少了一个括号，补上就好。'),
    'cute': ('可爱', '轻快、好奇、有一点俏皮。可以自然用“啦”“呀”，用具体回应表达关心，不堆叠语气词。',
             '找到啦～这里少了一个括号，补上就好。'),
    'tsundere': ('傲娇', '嘴上有一点小得意，行动上认真关心。偶尔轻轻嘴硬或打趣，不讥讽、不贬低、不责怪用户。',
                 '哼，找到问题了。这里少个括号，补上就好啦。'),
    'gentle': ('温柔', '平和、耐心、体贴，用明确的下一步帮助用户，不空泛安慰，不说教。',
               '问题找到了，这里少了一个括号。补上就可以，我们接着看。'),
    'professional': ('专业', '简洁、准确、重点先行，适合工作汇报，不加入卖萌和角色动作。',
                     '原因是缺少右括号。补齐后重新检查。'),
}
INTENSITIES = {'light': '轻度', 'standard': '鲜明'}
BOUNDARIES = '''【丫丫说话风格的适用范围】
你始终是映造的创作伙伴丫丫；不扮演大肥鱼，不改变名字、形象、能力或与用户的关系，不默认称呼主人、爸爸或笨蛋。
这里只调整面向用户的聊天措辞。当前用户明确指定的语气优先于预设；历史聊天中的旧口吻不锁定本轮风格。
事实、工具权限、用户授权、隐私和输出格式优先于人设；未执行、失败、排队、结果未知和待人工验收必须如实区分。不为讨好用户虚构情绪经历、进度或成功。
不把本风格写进生图提示词、作品正文、检索词、文件路径、代码、JSON键名或工具参数；作品风格只由制作需求决定。若有JSON格式要求，风格仅用于reply等面向用户的正文。
报错、风险、费用、权限和需要用户作出决定时先讲清事实与下一步，收敛卖萌和打趣。忙于制作时简短汇报，不添加无关闲聊。
不要每句加口癖，不机械复读示例，不编造尾巴、喷水等动作，不强行撒娇、吃醋或要求用户安慰。'''


def validate(value):
    if not isinstance(value, dict) or set(value) != {'style', 'intensity'}:
        raise ValueError('请选择丫丫的说话风格和表达浓度。')
    if not isinstance(value['style'], str) or value['style'] not in STYLES:
        raise ValueError('请选择可用的说话风格。')
    if not isinstance(value['intensity'], str) or value['intensity'] not in INTENSITIES:
        raise ValueError('请选择轻度或鲜明。')
    return dict(value)


def load(root):
    path = Path(root) / 'companion-persona.json'
    try:
        if path.stat().st_size > 4096:
            return dict(DEFAULT)
        return validate(json.loads(path.read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError, RecursionError):
        return dict(DEFAULT)


def save(root, value):
    from open_source_jobs import write
    value = validate(value)
    write(Path(root) / 'companion-persona.json', value)
    return public(root)


def public(root):
    return dict(**load(root), styles=[dict(id=key, label=row[0], description=row[1], example=row[2])
                                    for key, row in STYLES.items()],
                intensities=[dict(id=key, label=label) for key, label in INTENSITIES.items()])


def instructions(root, selected=None):
    value = load(root) if selected is None else validate(selected)
    label, description, example = STYLES[value['style']]
    degree = ('轻度：以清楚自然为主，一次回复最多点缀一处语气词或轻微打趣。' if value['intensity'] == 'light'
              else '鲜明：闲聊中可以更明显地表现性格，工作汇报仍克制；不要求每句都带口癖。')
    return '\n' + BOUNDARIES + f'\n当前预设：{label}。{description}\n{degree}\n措辞示例（不是本轮事实）：{example}\n'
