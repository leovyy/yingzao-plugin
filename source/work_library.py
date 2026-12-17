"""Versioned native work units. References inform design, not installed capabilities."""
import copy,hashlib,json,re

def unit(label,group,inputs,output,adapter,description):
    return dict(label=label,group=group,inputs=inputs,output=output,adapter=adapter,description=description,version=1)

UNITS={
 'canvas_inputs':unit('本地素材与文字','准备',[],'canvas_layers','local_canvas','导入本地图片或复用原候选，编辑独立文字图层。'),
 'canvas_compose':unit('画布合成','制作',['canvas_layers'],'canvas_draft','local_canvas','按已保存图层与画布规格在浏览器内合成。'),
 'canvas_export':unit('预览与导出','交付',['canvas_draft'],'images','local_canvas','登记实际导出的 PNG 及其关联草稿版本。'),
 'host_research':unit('需求相关资料与参考','准备',[],'research','host_checkpoint','核对本轮真实联网、参考及来源。'),
 'host_design':unit('需求与反馈驱动设计','准备',['research'],'design','host_checkpoint','采用库内工序，绑定每件作品的设计决定。'),
 'host_artifact_preflight':unit('生图前去 AI · 专项预检','准备',['design'],'design','host_checkpoint','结合本款参考身份、结构、材质、光边与字形，锁定生成前约束。'),
 'host_artifact_diagnose':unit('生图后去 AI · 缺陷审查','检查',['images'],'images','host_checkpoint','实际查看首稿，绑定存在缺陷的原图区域和修法，再解锁编辑。'),
 'host_image':unit('图片制作与定向修复','制作',['design','images'],'images','host_external','按选定路线执行；首图前绑定参考用途、结构、光影、材质与边缘控制，返修绑定单款父候选。'),
 'host_artifact_refine':unit('固定去AI感处理','制作',['images'],'images','host_external','每件作品必经；在实际父候选上改善材质、结构和生成痕迹，保存真实产物。'),
 'host_mask':unit('选区表面与原画保护','制作',['images'],'images','host_native_mask','复用本机蒙版、明确画布适配或已生成材质供体回填；原画回填保护光效、alpha及选区外RGBA，仍须实际前后看图自审。'),
 'host_animate':unit('称号序列帧制作','制作',['images','reviewed_images'],'images','host_native_sequence','从本款已审关键画面制作固定字形的真实主题材质序列；逐帧保存，再进入固定无损压缩和播放自审。'),
 'host_compress':unit('固定无损压缩','整理',['images'],'images','host_native_compress','复用现有压缩管线，逐像素一致、不增大，保留压缩前文件。'),
 'host_review':unit('修后去 AI · 美术自审','检查',['images'],'reviewed_images','host_review','复看修后的全图、原尺寸缺陷和实际显示，检查同区域、参考与前稿。通过后才能进入规格导出与压缩。'),
 'host_export':unit('逐作品规格导出','交付',['reviewed_images'],'images','host_external','保留母版，按目标画布导出，重新检查交付。'),
 'brief':unit('需求与规格','准备',[], 'brief','brief','读取本项目需求，绑定输入版本。'),
 'story':unit('选定小说上下文','准备',[], 'brief','story','使用明确选定的世界观、人物与章节，不修改原文。'),
 'generate':unit('按需求制作','制作',['brief','images','compressed'],'images','generate','Agent 优先；可把前序作品作为参考，再串行制作或分支并行。'),
 'current_images':unit('当前作品','准备',[],'images','current_images','读取当前实际作品，校验原返指纹。'),
 'local_pixels':unit('精确颜色处理','制作',['images'],'images','local_pixels','按已绑定的像素契约换色、灰阶或压暗；保持alpha、原生尺寸及选区外像素，不调用模型。'),
 'inspect':unit('文件与像素检查','检查',['images'],'images','inspect','检查 PNG、尺寸、透明通道与来源，不代替审美验收。'),
 'compress':unit('无损压缩','整理',['images'],'compressed','compress','保留原图，压缩后逐像素校验，只采用更小结果。'),
 'motion':unit('连续帧与播放预览','整理',['images'],'compressed','motion','按绑定网格分帧、压缩，校验真实帧与 APNG 时序。'),
 'title_animation':unit('称号火焰流光与精灵图集','整理',['images'],'compressed','title_animation','固定字形与原生像素，本地合成翻卷火焰、火星、辉光、流光、闪星；默认16帧，交付前无损压缩并验证RGBA、图集回切与循环预览。'),
 'package':unit('汇总交付包','交付',['compressed'],'package','package','汇合所有依赖分支，校验文件后打包，保留候选标记。'),
 'research':unit('资料检索','准备',[],'brief',None,'由具有真实搜索工具的 Agent 完成；当前无自动节点适配器。'),
 'slice':unit('切控件','整理',['images'],'images',None,'原生切图工具已具备；需要坐标与会话，通过丫丫工具执行。'),
 'cutout':unit('透明分层','整理',['images'],'images',None,'原生分层工具已具备；需要选区和分层参数，通过丫丫工具执行。'),
 'editor':unit('游戏编辑器交接','交付',['compressed'],'package',None,'沿用实际编辑器连接和游戏验收闸门，不以普通图片包替代。'),
 'video':unit('视频编码','交付',['images'],'package',None,'扩展方向，尚未接入视频编码后端。'),
}

REQUIREMENTS={
 'title_animation':'需要一张真实透明的固定称号底图，以及已冻结的 title_animation 参数。',
 'story':'需要选定的小说章节或片段。',
 'generate':'需要具备生图能力的 Agent，或已配置的图片 API。',
 'current_images':'需要本项目已有作品。',
 'inspect':'需要实际图片文件。',
 'compress':'需要通过文件检查的图片。',
 'motion':'需要有明确网格和帧序的连续帧图集。',
 'package':'需要已整理的分支结果。',
 'research':'需要实际具备搜索工具的 Agent。',
 'slice':'需要本项目设计图、坐标及切图会话。',
 'cutout':'需要选区和透明分层参数。',
 'editor':'需要连接目标游戏编辑器。',
 'video':'需要工作流的视频编码适配器。',
}

REFERENCES=[
 dict(name='Aseprite sprite sheets',url='https://aseprite.org/docs/sprite-sheet/',use='显式网格、原生帧坐标与帧序',integration='设计参考，不复制源码'),
 dict(name='Piskel',url='https://github.com/piskelapp/piskel',use='逐帧预览与序列导出',integration='设计参考，不安装依赖'),
 dict(name='Free texture packer',url='https://github.com/odrick/free-tex-packer',use='透明图集及引擎JSON交接',integration='设计参考，不复制源码'),
 dict(name='ComfyUI',url='https://github.com/Comfy-Org/ComfyUI',use='类型化输入输出、按依赖调度、先用姿态/深度或参考图约束生成，再用蒙版定向修补',integration='设计参考'),
 dict(name='FLUX.2',url='https://github.com/black-forest-labs/flux2',use='生成与编辑共用多参考输入，分别绑定画风、内容和编辑底图',integration='设计参考'),
 dict(name='Hunyuan3D-2.1',url='https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1',use='形体与 PBR 材质分阶段生成和验收',integration='设计参考'),
 dict(name='Wan2.2',url='https://github.com/Wan-Video/Wan2.2',use='分开定义关键画面和运动。视频候选还需核对透明通道、帧序和目标引擎格式',integration='设计参考'),
 dict(name='LangGraph',url='https://github.com/langchain-ai/langgraph',use='持久状态、中断恢复、幂等副作用',integration='设计参考'),
 dict(name='InvokeAI',url='https://github.com/invoke-ai/InvokeAI',use='版本化节点与简化工作流视图',integration='设计参考'),
 dict(name='Node-RED',url='https://github.com/node-red/node-red',use='可复用工作单元与状态反馈',integration='设计参考'),
 dict(name='OxiPNG',url='https://github.com/oxipng/oxipng',use='本机无损 PNG 优化',integration='已集成'),
]

def catalog(app=None):
    route=None;image_ready=False
    if app:
        from agent_delivery import binding
        from host_connections import connections
        from configured_production import readiness
        hosts=connections(app.root)
        target=binding(app.root).get('thread_id')
        route='host_session' if target or hosts else 'configured_api'
        image_ready=any(h.get('capability_status',{}).get('image_ready') for h in hosts) if target or hosts else readiness(app)['configured_ready']
    rows=[]
    for key,value in UNITS.items():
        status='ready' if value['adapter'] else 'manual' if key in ('slice','cutout','editor','research') else 'unavailable'
        if key=='generate' and not image_ready:status='awaiting_host' if route=='host_session' and target else 'needs_connection'
        rows.append(dict(id=key,**copy.deepcopy(value),status=status,requirement=REQUIREMENTS.get(key,'')))
    from pathlib import Path
    template_root=Path(__file__).with_name('workflow_templates')
    templates=[json.loads((template_root/name).read_text(encoding='utf-8')) for name in ('title-glitter-v1.json','qijimu-wheel-v1.json')]
    return dict(version=2,units=rows,templates=templates,references=REFERENCES,route=route,concurrency_limit=None,queue_limit=None,concurrency_mode='auto',composition='declared_capabilities_only')

def compile_plan(value,project_id):
    if not isinstance(value,dict) or set(value)-{'title','nodes','concurrency','mode','deliverables','requirement_digest'}:raise ValueError('流程字段无效。')
    nodes=value.get('nodes')
    if not isinstance(nodes,list) or not nodes:raise ValueError('流程至少需要一个步骤。')
    title=value.get('title','制作流程')
    concurrency=value.get('concurrency','auto')
    if concurrency in (None,'unlimited'):concurrency='auto'
    if concurrency!='auto' and (type(concurrency)!=int or concurrency<1):raise ValueError('并发数须为正整数或auto；实际派发受全局资源控制。')
    if not isinstance(title,str) or len(title)>100:raise ValueError('流程名称过长。')
    clean=[];ids=set();generators=set()
    for row in nodes:
        if not isinstance(row,dict) or set(row)-{'id','unit','project_id','depends_on','deliverable_id','parameters'}:raise ValueError('步骤字段无效，不允许执行任意代码。')
        ident=row.get('id');kind=row.get('unit');pid=row.get('project_id',project_id);deps=row.get('depends_on',[])
        if not isinstance(ident,str) or not re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,47}',ident) or ident in ids:raise ValueError('步骤编号无效或重复。')
        if kind not in UNITS or not UNITS[kind]['adapter']:raise ValueError('此步骤尚无自动适配器：'+str(kind))
        if (kind.startswith('host_') or UNITS[kind]['adapter']=='local_canvas') and value.get('mode')!='host_composed_v1':raise ValueError('宿主节点必须绑定需求组合计划。')
        if not isinstance(pid,str) or not re.fullmatch('[a-f0-9]{32}',pid):raise ValueError('步骤需要已存在的项目编号。')
        if not isinstance(deps,list) or any(not isinstance(d,str) for d in deps) or len(deps)!=len(set(deps)):raise ValueError('依赖列表无效。')
        if kind=='generate':
            if pid in generators:raise ValueError('同一项目只能有一个制作节点；独立作品分支请先建立独立任务。')
            generators.add(pid)
        ids.add(ident);clean.append(dict(id=ident,unit=kind,project_id=pid,depends_on=deps,unit_version=1))
        if 'deliverable_id' in row:
            if not re.fullmatch('[a-z][a-z0-9_-]{0,23}',str(row['deliverable_id'])):raise ValueError('作品编号无效。')
            clean[-1].update(deliverable_id=row['deliverable_id'],parameters=copy.deepcopy(row.get('parameters',{})))
    by_id={n['id']:n for n in clean}
    for row in clean:
        spec=UNITS[row['unit']]
        if any(d not in ids or d==row['id'] for d in row['depends_on']):raise ValueError('依赖不存在或指向自身。')
        if bool(spec['inputs'])!=bool(row['depends_on']):raise ValueError('步骤输入不完整或不需要输入：'+row['id'])
        for dep in row['depends_on']:
            previous=by_id[dep]
            if UNITS[previous['unit']]['output'] not in spec['inputs']:raise ValueError('步骤输入输出类型不匹配：'+dep+' → '+row['id'])
            cross_reference=row['unit']=='generate' and UNITS[previous['unit']]['output'] in ('images','compressed')
            if row['unit']!='package' and not cross_reference and previous['project_id']!=row['project_id']:raise ValueError('跨项目只允许将图片用于后续制作参考，或汇总交付；不能混用需求与原返。')
    layers=[];done=set()
    while len(done)<len(clean):
        ready=[n['id'] for n in clean if n['id'] not in done and set(n['depends_on'])<=done]
        if not ready:raise ValueError('流程含循环依赖。')
        layers.append(ready);done.update(ready)
    plan=dict(schema=2,title=title,nodes=clean,layers=layers,concurrency=concurrency)
    if value.get('mode'):
        if value['mode']!='host_composed_v1':raise ValueError('未知组合执行模式。')
        plan.update(mode=value['mode'],deliverables=copy.deepcopy(value.get('deliverables',[])),requirement_digest=value.get('requirement_digest'))
        from workflow_composition import validate_plan
        validate_plan(plan,project_id)
    plan['sha256']=hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
    return plan

def default_plan(project):
    from creation_workflows import resolve
    kind=resolve(project)['kind'];ready=bool(project.get('design_version') or project.get('assets') and all(a.get('current_version') for a in project['assets']))
    nodes=[dict(id='source',unit='current_images')] if ready else [dict(id='brief',unit='story' if kind=='novel' else 'brief'),dict(id='source',unit='generate',depends_on=['brief'])]
    source='source'
    if ready and any(a.get('pixel_edit') for a in project.get('assets',[])):
        nodes.append(dict(id='pixels',unit='local_pixels',depends_on=['source']));source='pixels'
    nodes.append(dict(id='check',unit='inspect',depends_on=[source]))
    adapter='title_animation' if project['settings'].get('title_animation') else 'motion' if kind=='animation' else 'compress'
    nodes.append(dict(id='compress',unit=adapter,depends_on=['check']))
    nodes.append(dict(id='deliver',unit='package',depends_on=['compress']))
    return compile_plan(dict(title=resolve(project)['label'],nodes=nodes),project['id'])
