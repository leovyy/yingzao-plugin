"""Local, independently phrased art-direction adapter; no skill executors.

Uses the applicable prompt/inspection principles of imagegen and baoyu-image-gen.
No upstream code, markdown commands, first-run setup, service or retry policy is
executed. The user's configured image adapter remains the only actual backend.
"""
import hashlib,json

VERSION='yingzao-image-guidance-1'
SOURCES=[dict(name='imagegen',use='intent, exact text, composition, edit invariants and real alpha inspection'),
         dict(name='baoyu-image-gen',use='explicit reference roles and identity-preserving constraints')]
RULES=[
    '先区分新绘制与基于原图修改；用一句核心视觉意图组织主体、构图和文字层级，避免为了华丽堆叠无关装饰。',
    '先诊断整体主题、轮廓、重心、负空间和文字关系，再精修材质与边距；系列统一品质不等于共享同一造型。用户否定整体方向时重组构图，不能只换色、堆装饰或将双翼替换成对称双龙。',
    '用户指定的文字必须逐字保留；不擅加标题、水印、品牌或副标。字形表现可以设计，字义和可读性不能以氛围代替。',
    '参考图逐张只承担已声明的身份、风格、布局或编辑底图用途；未要求身份保持时不锁定其主体，也不复制无关文字和物件。',
    '编辑时明确本次要改什么和应保护什么；只改变用户要求的部分，保持未涉及的构图、主体、位置和透明边界。',
    '用户已有详细需求时仅整理，不增补新主体或新风格；最新用户纠正覆盖旧建议，建议不冒充已批准的硬要求。',
    '透明请求要求真实alpha；不靠棋盘格或颜色抠图代替透明。尺寸、alpha、文字和实际细节分别检查，解码成功不代表视觉满足。',
    '不同素材按件组织输入；多个参考不是多次调用授权。只用当前配置和已声明适配能力，不猜测模型参数，不自动换服务或重试。'
]

def metadata(task):
    mode=task.get('spec',{}).get('prompt_mode','compiled')
    value=dict(version=VERSION,sources=SOURCES,rules_applied=mode!='original',execution='local_rules_only')
    value['sha256']=hashlib.sha256(json.dumps([VERSION,SOURCES,RULES],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return value

def guidance(task):
    if task.get('spec',{}).get('prompt_mode')=='original':return ''
    return '\n'.join(RULES)
