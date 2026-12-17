# QiJiMU · 宠物与坐骑模型

先读「QiJiMU · BMD 资源核查与交付」。制作路径按守护宠／跟随宠、Muun、攻击宠、玩家骑乘分别选择。工具使用 Blender、当前 Codex 与本机读取器。

## 1. 按消费者取参考

|用途|本服消费入口|需要确认的差异|
|---|---|---|
|旧守护宠及挂肩宠|`Objects/Pets/GuardianPetCatalog.cs`、`GuardianPetObject.cs`| `Local/pet.bmd` 与专用路径，编号 0/1 对应 `Player/Helper01/02.bmd`；小恶魔、熊猫等在 Item；挂肩分支使用绑定骨，跟随分支使用世界方向 |
|Muun|`GuardianPetCatalog.ModelPath(group,number)`、`MuunPresentationTable.cs`、`MuunMeshLayer.cs`、`MuunPetEffects.cs`|group 16 走物品定义路径，另核对 `muuntooltipinfo.bmd`、`muunmeshinfo.bmd`、`muunrenderinfo.bmd` 的网格附加层和表现参数 |
|控制型攻击宠|`DarkRavenObject.cs`、`DarkRavenFlight.cs`、`DarkRavenEffects.cs`、`DarkRavenJoint.cs`|飞行路径、目标引用、攻击效果、回归位姿和摘除清理 |
|骑乘|`Objects/Vehicle/VehicleObject.cs` 及 Guardian／Fenrir 绘制分支|模型由实际骑乘定义映射至 Skill； 骨骼 `sit_pos_0` 与座高、坐姿、根锁和特效另核对 |

读回 `Player/Helper01.bmd` 的 8 骨与单动作、`Item/demon.bmd` 的 69 骨与单动作、`Item/pandapet.bmd` 的 33 骨与 3 动作、`Skill/DarkHorse.bmd` 的 60 骨与 11 动作。数量反映样本复杂度，实际状态先从运行时反查索引。 `VehicleObject.cs` 明确记录黑马待机索引 0、跑索引 2 的现有速率。

## 2. 宠物制作

1. 在角色和地面参照旁建立体型、主人距离、活动高度和轮廓。小宠优先识别头尾与主色，在背光、背包和并列出现时判断大小。处理地面跟随、浮空、肩挂三种原点，用轴向标记记录本地前方和朝向偏移。
2. 按实际状态建动作表，包括闲置、移动、转向、快追、停住，带攻击的再加跃起／发射／返回。地面跑有足锁和落脚，空中有呼吸与回正，挂肩检查与头发、盔甲、翅膀的交叉。
3. 优先通过一个实体加一个事件，将粒子挂在宠物骨骼或宿主骨骼的明确路径，区分自循环、状态变化和攻击目标短效果。Muun 用对应网格、层次和纹理规则明确叠层；守护宠的羽毛等独立 BMD 按对应分支查依赖。
4. 检查遮挡、透明、地图切换、切换宠物、宠物隐藏、主人离开视野、断开重连。攻击宠分别测目标丢失和飞回，避免残留弹道、跟随引用或循环粒子。

## 3. 骑乘制作

1. 把角色和坐骑作为同一场景中的两套骨架。先摆正确座姿和座点，明确定义座高、脚蹬、握缰、碰撞地面与朝向。高速转弯、跑动、上下坡、台阶先检查动态座点。
2. 骑乘动作和角色动作逐项配对。先待机、走、跑，再按实际映射做攻击、施法、中断、上下马、掉落或地面与飞行切换。固定座高不能替代正确的骨骼空间变换，根位移和事件时钟要与当前 Vehicle 路由一致。
3. 若需要插入座点，先检查骨骼编号消费者。芬里尔的 `ResolveFenrirBone` 只在索引 33 确为 `sit_pos_0` 时，为后续原版骨骼索引加 1。其他坐骑或骨架不得套用这一位移。以 `TryGetSaddlePosition` 的骨骼变换、座高、坐骑朝向和缩放验实际座位，附加层及技能起点另测。换坐骑、换职业武器、在奔跑中施放技能都测一次。
4. 复用 `tools/MountImport` 的 `fbx_to_bmd.py`、`image_to_oz.py` 与 `BmdInspect` 作为已知路由，先在隔离目录验证一个样本的父子骨、帧率、根锁和贴图读回。每次导出对照已有座点、车型 ID、网格材质和特殊层配置。

## 4. 批制与交付

同路由复用动作场景、调试相机、主人角色和原生读取回执模板。每个变体单独记录缩放、姿态差异、座点、模型/材质层与实际消费路径。交付母版、候选原生资源、挂点图、角色同场视频、换装与切图矩阵。[Blender glTF 导出说明](https://github.com/KhronosGroup/glTF-Blender-IO/blob/main/docs/blender_docs/scene_gltf2.rst) · [Khronos glTF Validator](https://github.com/KhronosGroup/glTF-Validator)
