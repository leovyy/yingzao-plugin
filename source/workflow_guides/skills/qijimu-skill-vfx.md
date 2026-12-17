# QiJiMU · 技能特效制作与接入

用当前 Codex 核对本服事件与图形语义，用 Blender、手绘贴图、程序网格和 MonoGame 现有构件制作。记录原始出处、取舍和效果较难看清的场景。制作和验证无需其他 AI 模型。

## 1. 从技能事件跟到场景

1. 以 `Data/Local/skill.bmd`、`SkillBMDReader.cs`、实际技能 ID 和大师/变体映射为起点。分清技能 ID、模型槽、贴图槽、怪物技能空间与物品编号。
2. 追 `Networking/PacketHandling/Handlers/CharacterDataHandler.cs` 的技能和目标接收、`Scenes/GameScene/GameSceneSkillPrediction.cs` 的本机预测、`GameSceneFighterSkills.cs` 的专用分支，再追 `Objects/Effects/Skills/SkillVisualEffectRegistry.cs` 注册与 `SkillEffectContext.cs` 数据。标出权威事件、预测去重键、目标或地面坐标、确认失败与取消分支，避免预测与广播双播。
3. 看具体效果类的构件、素材和渲染。现有 `Season6CombatEffect.cs` 加载 `Skill/Magic02.bmd`、`Skill/PierPart.bmd`、`Effect/knight_plancrack_a.bmd` 等网格，并使用 `Effect/flare01.jpg`、`JointThunder01.jpg`、`Magic_Ground1.jpg`、`SwordEff_mono.jpg` 等逻辑路径调用纹理。以 `docs/visual/02-技能特效共通规则.md`、`docs/audio/14-技能人物特效播放全表.md` 做原链路参照。 `.ein` 文件仅列入素材调查，需找到实际消费者才成为格式合同。
4. 每个技能先画一条时间线，按需要记录起手、蓄力、发射或展开、命中、余效及清理，填实用的时刻或动画帧。另列 Owner、施法者、目标、发射骨、目标骨、骨骼局部偏移、格坐标或世界位置、地形高度、方向、网络序号、生命周期、音效、取消条件。不同阶段可有不同所有权。

## 2. 按表现形式搭建

|表现|制作顺序|必要对照|
|---|---|---|
|地面法阵、扇区、冲击环|粗形标半径与朝向 → 贴片或环形网格 → UV 滚动或序列 → 分层 Alpha／加色|玩法范围、格中心、斜坡高度、地面穿插、边缘透明与角色可读性|
|弹道、连锁、射线|一个可读起点和命中核 → 客户端轨迹 → 翼光、尾段与撞击 → 多目标与目标消失|发射骨、速度、目标链顺序、方向反转、同一命中一次；测试移动目标及高度差|
|武器轨迹、刀气|先按真实动作采样刃根/刃尖 → 跨帧条带 → 按长度和寿命做 UV/淡出 → 加碰撞阶段的副层|左右手、上马、施法取消、不同帧率；尾部避免飞线和断带|
|粒子、贴片、序列帧|先做发射时段、坐标空间、速率、寿命、初速度、重力 → 色/大小曲线 → alpha 或加色 → 空闲回收|锁种子比效果差异，图集记录行列、帧时长、UV 留边、发射点和 overdraw|
|模型技能、召唤、Buff|BMD 网格与动作 → 绑定角色或场景 → 颜色/亮度脉动与次级派生 → 结束或换场释放|实际动作索引、相对坐标、状态更新及取消，主体几何与纯光层分别检视|

先用平色和几何核对读形、节拍、对比与判定区，保留原屏中央主焦点和安静区域。做一个带地形和别人角色的场景，对齐实机相机，验证近中远。加色高光只强调发射点、运动方向或命中一瞬，动画内避免始终照亮整屏。

## 3. 材质和性能

- 每层登记纹理、网格、Alpha 是否预乘、混合因子、深度测试与写入、剔除、排序、Wrap/Clamp、UV 与颜色响应。比如 MonoGame `BlendState.Additive` 有具体默认混合因子，区别于本服逐层表中记载的 `ONE, ONE`，以要消费的绘制代码为准。在不透明边缘、半透明层交叉、明暗地形和遮挡后对照差异。
- 先测单技能的帧时间、活跃效果/粒子数、纹理内存、绘制调用和透明覆盖，再测群怪、多人、低端设备。读本服 `RemoteSkillEffectBudget.cs` 与注册调用点，以实测同屏上限、音效限流和主要事件保真作取舍。兼容的材质和贴片可以合批；分开深度、混合、采样不同的层。把高成本变体和远端减量留作显式配置。
- 真机复现时记录实际输入请求、客户端构建与平台、分辨率、帧率档位、技能 ID、目标数量及录像帧号。验证本人和旁观者、命中与未命中、高低地面、远近、多人重叠、低帧率、取消／断线、离开视野和切图。测实际释放时刻和残留，不只测截图。

## 4. 现有样板与交付

技能 41 的现有类 `TwistingSlashSkillEffect.cs` 带 `[SkillVisualEffect(41)]`。映造 `qijimu-wheel-v1` 和 `qijimu_skill_vfx.py` 记录候选 `QYSKFX01` 的制作、打包与源码消费核查。在移植前检测 `SkillVisualBmd.cs`、`Season6CombatEffect.Yingzao.cs` 和现有效果分支是否真实存在并读取候选文件。候选通过离线结构、预览、哈希仍需验证实际游戏装载；有现行专用分支时优先沿实际消费者制作。

复审核对当前 41 入口创建 `Season6CombatEffect(context, 41)`。其预载走 `TwistingSlashTextureIndices` 0、10、14，Hellas／卡利玛追加 26 号 `Effect/WATERFALL5.jpg`。释放帧跟随朝向，播放 release 音效并短时隐藏右手武器。候选仅含一张运行时贴图及拟议配置，其他层仍靠原效果。验收增加普通地图与卡利玛同帧对照，保留其水面分支、武器恢复和转场清理。地图常驻发射器由地图对象生命周期管理，另见地图工作流。

每个方向交付为可编辑 Blender、贴图工程或程序参数，与原生 BMD/OZ、配置/注册差异、效果时序表、混合层表、同机位录像、各场景通过情况及回退文件清单配套。以一套模板产出环形、投射、叠层等同类变体，固定测试场景和随机种子，先用低成本代理预览锁节拍，再精修和实机验收。

## 外部资料与取舍

- MonoGame 的混合和深度接口有助于把截图里的发光与遮挡拆成独立可验证的状态。[BlendState](https://docs.monogame.net/api/Microsoft.Xna.Framework.Graphics.BlendState.html) · [DepthStencilState](https://docs.monogame.net/api/Microsoft.Xna.Framework.Graphics.DepthStencilState.html)
- Godot 官方拖尾教程适合借鉴带状网格、分段和寿命的检查方法。Effekseer 可学习发射器、子节点、生命周期和曲线组织。实现仍选本服现有渲染器，保留本机捕获验证。[Godot 3D Particle Trails](https://docs.godotengine.org/en/stable/tutorials/3d/particles/trails.html) · [Effekseer](https://github.com/effekseer/Effekseer)
- 适合的图形后端可用 apitrace 检查每次 draw 的状态。该方法有先例，见本服 `tools/ModelRenderLayers/README.md`。WindowsDX 与移动端分别取实际运行证据。[apitrace 使用文档](https://github.com/apitrace/apitrace/blob/master/docs/USAGE.markdown)
