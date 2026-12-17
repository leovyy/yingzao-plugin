"""Credential-free inventory of real work units, guides and retained sources."""
import hashlib,json,re
from pathlib import Path


_SKILL_ROOT = Path(__file__).with_name('workflow_guides') / 'skills'
_SKILLS = {
    'dark-western-fantasy': ('暗黑西幻风格库', '明确选用此风格时，按概念、插画、游戏 UI 或独立素材选择档位。'),
    'get-prompt-from-image': ('参考图反推提示词', '从真实原图提取视觉锚点，交付可直接使用的绘图提示词。'),
    'baoyu-image-gen': ('宝玉生图与参考一致性', '按参考用途组织提示词，保持身份和系列一致，使用当前已选后端。'),
    'game-model-delivery': ('游戏模型与材质交付', '验证原生模型、材质、动作、BMD 导出和目标引擎读回。'),
    'game-feature-poster': ('游戏玩法广告与实机证据', '核对原模型、玩法、交互、品牌和整图观感，从实际原图与局部证据决定是否交付。'),
    'qijimu-asset-pipeline': ('QiJiMU · BMD 资源核查与交付', '从实际消费者反查文件、骨骼和材质，记录 Blender 母版、BMD 读回和隔离验收。'),
    'qijimu-monster-models': ('QiJiMU · 怪物、Boss 与 NPC 模型', '覆盖模型槽、怪物动作、挂接件、多部件 Boss 和 NPC 的制作与预览。'),
    'qijimu-equipment-models': ('QiJiMU · 装备、武器与翅膀模型', '覆盖穿戴、背包、掉落、双持、骨骼挂接、布料和逐网格材质。'),
    'qijimu-pet-mount-models': ('QiJiMU · 宠物与坐骑模型', '覆盖守护宠、Muun、攻击宠、跟随动作、骑乘动作、座点与生命周期。'),
    'qijimu-skill-vfx': ('QiJiMU · 技能特效制作与接入', '从技能事件到模型、贴片、粒子、拖尾、命中反馈与并发性能。'),
    'qijimu-map-production': ('QiJiMU · 地图绘制与场景制作', '核对地图入口与资源编号，制作原生地形、摆放、场景效果及可校准的美术底图。'),
}
_PERSONAL_ARCHIVES = ('dark-western-fantasy', 'get-prompt-from-image', 'baoyu-image-gen')
_QIJIMU_TERMS = {
    'qijimu-monster-models': ('怪物', 'boss', '首领', 'npc', '机关', '召唤物'),
    'qijimu-equipment-models': ('装备', '武器', '翅膀', '套装', '盔甲', '披风', '双持'),
    'qijimu-pet-mount-models': ('宠物', '坐骑', '骑乘', '守护宠', 'muun', '黑鹰'),
    'qijimu-skill-vfx': ('技能', '特效', '拖尾', '粒子', 'vfx', '法阵'),
}
_PERSONAL_ARCHIVES += ('qijimu-asset-pipeline', 'qijimu-map-production', *_QIJIMU_TERMS)


def qijimu_map_workflow(requirement):
    if not re.search(r'qijimu|魔之谷|奇迹\s*mu|pooomu', requirement, re.I):
        return False
    return bool(re.search(
        r'地图(?:绘制|制作|重做|编辑|底图)|场景地形|地形(?:绘制|制作|编辑)|'
        r'EncTerrain|\bMMAT\b|minimap-atlas|正交俯视|'
        r'(?:制作|绘制|重做|新建|编辑|导出)\s*(?:本服|一张|新版)?\s*(?:小地图|地图)'
        r'(?!图标|标记|按钮|窗口|界面|上的|里的|传送)',
        requirement, re.I))


def skill_guidance(app, skill_id):
    if skill_id not in _SKILLS:
        raise ValueError('未知工作流方法：' + skill_id)
    title, description = _SKILLS[skill_id]
    content = (_SKILL_ROOT / (skill_id + '.md')).read_bytes()
    row = dict(id=skill_id, title=title, description=description, kind='制作技能',
               execution='宿主按指导执行', sha256=hashlib.sha256(content).hexdigest(),
               instructions=content.decode('utf-8'))
    if app is not None and skill_id in _PERSONAL_ARCHIVES:
        local = Path(app.root) / 'workflow-skills' / skill_id / 'SKILL.md'
        if local.is_file():
            row['local_reference'] = dict(path=str(local), role='本机原方法和附属参考',
                                          sha256=hashlib.sha256(local.read_bytes()).hexdigest())
    return row


def skill_catalog():
    rows = [skill_guidance(None, skill_id) for skill_id in _SKILLS]
    for row in rows:
        row.pop('instructions')
    return rows


def skills_for(app, kind, requirement):
    from game_feature_poster import METHOD, profile
    text = requirement.casefold()
    selected = []
    if profile(kind, requirement):
        selected.append(METHOD)
    map_work = qijimu_map_workflow(requirement)
    if map_work:
        selected.append('qijimu-map-production')
    style_mentions = re.finditer(r'(?:使用|采用|套用|沿用|延续|选用|按|用)\s*[「“`]?暗黑西幻', text)
    if any(not re.search(r'(?:不|不要|不能|别|避免|禁止)\s*$', text[:match.start()]) for match in style_mentions):
        selected.append('dark-western-fantasy')
    if any(term in text for term in ('反推提示词', '反推绘图提示词', '提取生图提示词', 'get-prompt-from-image')):
        selected.append('get-prompt-from-image')
    if not map_work and kind in ('image', 'posters', 'novel', 'game_ui', 'web_ui'):
        selected.append('baoyu-image-gen')
    if kind == 'models':
        selected.append('game-model-delivery')
    if kind in ('models', 'vfx', 'animation') and re.search(r'qijimu|魔之谷|奇迹\s*mu|pooomu', text):
        selected.append('qijimu-asset-pipeline')
        selected.extend(method for method, terms in _QIJIMU_TERMS.items() if any(term in text for term in terms))
        if kind == 'vfx' and 'qijimu-skill-vfx' not in selected:
            selected.append('qijimu-skill-vfx')
    return [skill_guidance(app, skill_id) for skill_id in selected]


def catalog(app=None):
    from work_library import catalog as work_catalog
    from creation_workflows import CATALOG
    from production_guidance import catalog as production_catalog
    from prompt_skills import sources as prompt_sources
    from workflow_composition import METHODS
    from artifact_refinement import DOMAINS
    library=work_catalog(None);production,production_sha=production_catalog();prompts=prompt_sources()
    root=Path(__file__).resolve().parent
    units=[]
    for row in library['units']:
        entry=dict(row)
        entry['execution']='宿主执行' if row['adapter'] in ('host_external','host_checkpoint','host_review') else '本机执行' if row['adapter'] else '需人工参数适配' if row['status']=='manual' else '尚未接入'
        if row['id'] in ('host_image','host_artifact_refine'):
            entry['execution']='内部图片服务或宿主生图，沿项目选定路线'
        entry['mandatory']=row['id'] in ('host_artifact_preflight','host_artifact_diagnose','host_artifact_refine','host_review','host_compress')
        units.append(entry)
    guides=[]
    for kind in ('image','ui','models','vfx','production'):
        path=root/'workflow_guides'/kind/'GUIDE.md'
        guides.append(dict(id=kind,title={'image':'图片与参考编辑','ui':'UI布局与独立素材','models':'模型制作','vfx':'动画与特效','production':'原生生产协作'}[kind],
                           kind='领域指导',execution='宿主按指导执行',sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           description=next((line.lstrip('# ') for line in path.read_text(encoding='utf-8').splitlines() if line.startswith('# ')),kind+'领域指导')[:120]))
    guides.extend(skill_catalog())
    stages=[dict(id=k,title=v['title'],condition=v['condition'],kinds=v['kinds'],sha256=v['sha256'],sources=v['sources'],execution='原生工具执行，非自动模型调用') for k,v in production['stages'].items()]
    families=[dict(id=k,title=v['label'],description=v['hint'],execution='创作步骤模板，按实际能力执行',steps=[dict(id=i,title=t) for i,t in v['steps']]) for k,v in CATALOG.items()]
    features=[
        dict(id='reference_grounding',title='原图识别与用途绑定',execution='已接执行',description='按作品绑定身份、风格、构图、品质与反例；未知观察不当作事实。'),
        dict(id='layout_first',title='布局先行与独立素材',execution='已接专用流程',description='结构化布局、素材槽位和导出；不能用整页图片冒充可编辑UI。'),
        dict(id='model_texture',title='多视角贴图与烘焙',execution='已接专用流程',description='真实相机采集、重绘输入、遮罩回投和原生工程；依赖适配器与已审几何。'),
        dict(id='native_model',title='原生模型与动作',execution='已接专用流程',description='模型、拓扑、UV、骨骼、动作及引擎读回须逐项验收。'),
        dict(id='animation',title='序列帧与动画播放',execution='已接本机流程',description='真实帧序、时长、循环、图集与播放；静态预览不能代替动画。'),
        dict(id='slice_cutout',title='切图、抠图与分层',execution='原生工具，需坐标/选区',description='现有工具能力；库中通用节点仍需具体会话和参数。'),
        dict(id='recovery',title='原请求恢复与幂等',execution='已接执行',description='未知结果先核对原编号，不自动重发；保留历史与晚到结果。'),
    ]
    refinement=dict(id='artifact_refinement',title='去AI感完成度处理',mandatory=True,
        execution='首稿前约束结构、材质、光边、噪点与文字 → 首稿后分区诊断与编辑 → 同坐标对照 → 原尺寸与消费尺寸复审',
        description='不是自动判断图片是否由AI生成；固定执行结构、材质、光边与题字观察，并验证修改未退步。',
        phases=[dict(id=k,title=v) for k,v in DOMAINS.items()],
        methods=[dict(id=k,title=v,execution='宿主定向修法，实际编辑工具执行') for k,v in METHODS.items()],
        acceptance='每个分区绑定修改前后实际局部PNG及SHA；区域未改、缺失、仍有问题或判断不明不得通过；新关键画面返工使旧动画与交付失效。技术指标不自动判断审美。',
        region_workflow=dict(action='plugin_workflow refine',defects=['pseudo_texture','fused_structure','edge_noise','lighting','typography'],evidence='plugin_external_step get.region_evidence',review='visual_quality.region_reviews',automatic_beauty_detection=False))
    data=dict(schema=1,version='yingzao-workflow-repository-1',families=families,units=units,guides=guides,
              production_stages=stages,features=features,templates=library['templates'],refinement=refinement,
              # 老组合计划的固定阶段只约束选择该计划的任务。
              mandatory_scope='managed_composition_only',native_direct=True,
              mandatory_stages=['host_artifact_preflight','host_artifact_diagnose','host_artifact_refine','host_review','host_compress'],
              sources=library['references']+[
                  dict(name='Baoyu规则适配',url=prompts['repository'],use='已校验的规则片段；不执行上游脚本'),
                  dict(name='Blender glTF 导出文档',url='https://github.com/KhronosGroup/glTF-Blender-IO/blob/main/docs/blender_docs/scene_gltf2.rst',use='检查网格、PBR 材质、骨骼和动画中间件。'),
                  dict(name='Khronos glTF Validator',url='https://github.com/KhronosGroup/glTF-Validator',use='在本地验证 GLB 的结构和索引。'),
                  dict(name='MU Online BMD Viewer',url='https://github.com/xulek/muonline-bmd-viewer',use='对照 BMD、骨骼、动作及 OZ 贴图；正式判据仍是本服读取器。'),
                  dict(name='MonoGame BlendState',url='https://docs.monogame.net/api/Microsoft.Xna.Framework.Graphics.BlendState.html',use='明确加色、Alpha 类型和各通道混合因子。'),
                  dict(name='apitrace',url='https://github.com/apitrace/apitrace/blob/master/docs/USAGE.markdown',use='对适用图形后端检查 draw call、贴图与渲染状态。'),
                  dict(name='MU Online Client Editor 地图查看器',url='https://github.com/xulek/muonline-bmd-viewer/blob/main/README.md',use='核对地形、摆放、资源格式与公开工具能力。'),
                  dict(name='MonoGame RenderTarget2D',url='https://docs.monogame.net/api/Microsoft.Xna.Framework.Graphics.RenderTarget2D.html',use='核对正交场景离屏捕获所用的渲染目标。'),
              ],
              production_catalog_sha256=production_sha,model_calls=0,network_calls=0,credentials_loaded=False)
    data['counts']={k:len(data[k]) for k in ('families','units','guides','production_stages','features','templates','sources')}
    data['sha256']=hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return data
