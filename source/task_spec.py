"""A frozen task shape, separate from image content and reference wording."""
import hashlib,json,re

TYPES={'whole_page_redesign':'整页界面改版','single_asset':'单件素材','asset_set':'成套素材',
       'state_variants':'多状态组件','region_edit':'指定区域改图','model_design':'建模设计','design_to_assets':'先设计再制作素材','page_set':'多页设计','vfx_design':'特效设计与动画'}
TYPES.update(image_creation='描述生图',poster_set='海报设计',novel_illustration='小说配图',action_sheets='动作连续帧')

def resolve(project):
    explicit=project.get('task_type')
    if explicit not in (None,'auto',*TYPES):raise ValueError('任务类型无效。')
    requirement=project['requirement']
    expected=project.get('settings',{}).get('expected_asset_count')
    from creation_workflows import resolve as creation_profile,count_from_request
    creative={'image':'image_creation','posters':'poster_set','novel':'novel_illustration','animation':'action_sheets'}.get(creation_profile(project)['kind'])
    if creative=='image_creation' and project.get('creation_workflow',{}).get('kind')=='auto' and re.search(r'整页|完整.{0,8}(?:界面|页面|工作台)|(?:UI|界面|页面).{0,8}(?:改版|优化|效果图)',_positive_scope(requirement),re.I):creative=None
    if creative and not explicit:
        expected=count_from_request(project)
        fingerprint=hashlib.sha256(json.dumps([requirement,creative,project['input_revision'],expected,project.get('story_context',{}).get('sha256')],ensure_ascii=False).encode()).hexdigest()
        return dict(schema=1,type=creative,label=TYPES[creative],source='creation_workflow',input_revision=project['input_revision'],input_fingerprint=fingerprint,expected_asset_count=expected)
    if explicit and explicit!='auto':kind,source=explicit,'user'
    elif project.get('settings',{}).get('delivery')=='vfx':kind,source='vfx_design','delivery'
    elif re.search(r'(先.{0,12}设计.{0,20}(素材|切图)|设计图.{0,12}(再|后).{0,10}(素材|切图))',requirement):
        kind,source='design_to_assets','inferred'
    elif type(expected) is int and expected>1 and _requests_pages(requirement):kind,source='page_set','explicit_page_count'
    elif type(expected) is int and expected>1:kind,source='asset_set','explicit_count'
    elif re.search(r'(整页|完整.{0,8}(界面|页面|工作台)|(?:UI|界面|页面).{0,8}(改版|优化|效果图))',
                   _positive_scope(requirement),re.I):
        kind,source='whole_page_redesign','inferred'
    elif re.search(r'(默认|普通).{0,40}(按下|悬停|禁用)|多状态|三态',requirement):
        kind,source='state_variants','inferred'
    else:kind,source='asset_set','default'
    if kind=='whole_page_redesign' and type(expected) is int and expected>1:
        kind,source='page_set','explicit_page_count'
    fingerprint=hashlib.sha256(json.dumps([requirement,explicit,project['input_revision'],expected],ensure_ascii=False).encode()).hexdigest()
    return {'schema':1,'type':kind,'label':TYPES[kind],'source':source,
            'input_revision':project['input_revision'],'input_fingerprint':fingerprint,
            'expected_asset_count':1 if kind in ('whole_page_redesign','single_asset','region_edit') else expected}


def _requests_pages(requirement):
    value=_positive_scope(requirement)
    count=r'[一二三四五六七八九十两0-9]+\s*(?:页|个(?:界面|页面))'
    return bool(re.search(r'(?:优化|改版|重绘|制作|设计|生成|绘制)[^，。；;\n]{0,18}(?:整页|完整.{0,8}(?:界面|页面)|'+count+r')',value) or re.search(r'(?:整页|完整.{0,8}(?:界面|页面))(?:的)?(?:改版|优化|效果图)',value))


def _positive_scope(requirement):
    """Do not interpret a forbidden whole-page action as the requested output."""
    clauses=re.split(r'([，。；;\n])',requirement)
    for index,clause in enumerate(clauses):
        if re.search(r'(?:不(?:要|再|重新|重|需要)?|无需|无须|禁止|跳过)[^，。；;\n]{0,24}'
                     r'(?:整页|完整.{0,8}(?:界面|页面|工作台)|(?:UI|界面|页面).{0,8}(?:改版|优化|效果图))',clause,re.I):
            clauses[index]=''
    return ''.join(clauses)

def planning_rules(spec):
    if spec['type'] in ('image_creation','poster_set','novel_illustration'):
        return '\n本次为'+spec['label']+'；每项是一张完整作品，kind=illustration、transparent默认false，不分解游戏控件，不输出拼盘。仅按明确数量规划；只有用户要求才增加变体。'
    if spec['type']=='action_sheets':return '\n每项为一个动作的连续帧图集，必须包含motion_sheet契约；帧不是独立素材项。'
    if spec['type']=='whole_page_redesign':
        return ('\n本任务是整页软件界面改版：清单必须恰好1项illustration，交付一张完整界面效果图；'
                '不要按游戏素材模板拆成面板、按钮、图标，不输出素材拼盘。目标图片是待改页面，保留明确要求不改的内容、品牌和操作语义。'
                '生成尺寸generation_size遵守服务限制，delivery_size单独保留用户真实屏幕规格。')
    if spec['type']=='page_set':
        return '\n多页设计：每项是一张独立完整页面，逐页生成与检查；不拼板，各页保留自己的画布和参考。'
    if spec['type']=='design_to_assets':
        return '\n先设计再制素材：assets只统计独立交付素材，整体设计单独保存；覆盖背景、边框、底座、阴影、装饰、共用件和控件状态，不把设计图或每个轮廓算成独立素材。'
    if spec['type']=='state_variants':
        return '\n同一组件的多状态组：列出明确状态并保持轮廓、对齐、尺寸、材质一致，禁止重新设计为不同物件。'
    if spec['type']=='region_edit':
        return ('\n本任务是指定区域改图：只列1项完整画布illustration；需要明确的原图和原图像素选区，'
                '没有选区时不能直接生产。不要拆出选区作为独立素材；模型返回完整同尺寸画布，'
                '由本机确定性合成保留选区外像素，不宣称模型自身能保证像素不变。')
    return ''

def resolve_generation(project, asset):
    """Resolve this deliverable without rewriting the project's planning scope."""
    parent=resolve(project)
    if not asset:return parent
    scope=asset.get('output_scope','auto')
    if scope not in ('auto','single_asset','whole_page_redesign','page_set','region_edit'):
        raise ValueError('本件交付范围无效。')
    if asset.get('region_edit') or parent['type']=='region_edit':kind,source='region_edit','protected_region'
    elif scope!='auto':kind,source=scope,'asset_explicit'
    else:
        local=resolve(dict(requirement=asset.get('prompt',''),input_revision=project['input_revision'],settings={}))
        positive=_positive_scope(asset.get('prompt',''))
        clauses=re.split(r'[，。；;\n]',positive)
        positive=' '.join(c for c in clauses if not re.search(r'(?:不要|不需|禁止|无需|不是|非).{0,12}(?:独立|单件|单个)',c))
        if local['type']=='whole_page_redesign':kind,source='whole_page_redesign','asset_description'
        elif re.search(r'(?:独立|单件|单个|一件).{0,12}(?:素材|角色|丫丫|按钮|图标|模型|特效)',positive):
            kind,source='single_asset','asset_description'
        else:kind,source=parent['type'],'project_fallback'
    fingerprint=hashlib.sha256(json.dumps([parent['input_fingerprint'],asset.get('name'),asset.get('prompt'),scope],ensure_ascii=False).encode()).hexdigest()
    return dict(schema=1,type=kind,label=TYPES[kind],source=source,input_revision=project['input_revision'],
                input_fingerprint=fingerprint,expected_asset_count=1)


def generation_rules(spec, name):
    if spec['type'] in ('image_creation','poster_set','novel_illustration'):
        return '\n本次只绘制完整作品：'+name+'。按明确描述与参考保留构图、内容和系列一致性，不套用游戏素材拆分。'
    if spec['type']=='action_sheets':return '\n本次绘制完整动作图集：'+name+'。严格按motion_sheet网格连续绘制真实姿态变化，各帧角色身份、比例、视角、基线一致。'
    if spec['type']=='whole_page_redesign':
        return '\n本次只交付这一张完整软件页面改版稿：'+name+'；不是从页面切出的独立游戏素材，不要输出分解拼盘。'
    if spec['type']=='page_set':
        return '\n本次交付独立完整页面：'+name+'；只画本页，不拼板，不拆成素材图集。'
    if spec['type']=='region_edit':
        return '\n本次只修改明确选区中的内容，返回同尺寸完整画布；不要改成独立素材或改变画布位置。'
    return ('\n独立素材：'+name+'。只画这一件完整素材，勿输出素材拼盘。'
            '本件对象范围由本件素材描述决定；整体设计和统一风格中提到的其他控件仅作材质、配色和工艺参考，不得一并绘制。'
            '生成画布与主体轮廓分别约束：主体按原比例置于画布内，不能把整体设计图当成单件输出，也不能拉伸主体填满画布。')

def validate_plan(spec, plan):
    if spec['type']=='action_sheets' and any(not a.get('motion_sheet') for a in plan['assets']):raise ValueError('动作规划缺少逐帧网格、帧率和循环契约，尚未生图。')
    count=spec['expected_asset_count']
    if count is not None and len(plan['assets'])!=count:
        raise ValueError('当前任务是'+spec['label']+'，规划应恰好包含'+str(count)+'件；已保留原规划，可修正后应用。')
    return plan
