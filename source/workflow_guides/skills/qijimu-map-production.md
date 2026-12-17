# QiJiMU · 地图绘制与场景制作

本方法覆盖两种交付：可在 QiJiMU 中行走和交互的 3D 场景，以及供 HUD、TAB 大地图和传送页使用的 2D 底图。只改底图时保留地形、通行、刷怪与出入口。制作使用当前 Codex、Blender、已有本地导出与校准脚本及手工绘制工具。允许参考公开工具的格式与做法，项目资源留在本机。

## 1. 查清地图身份与当前类型

先记 `MapId / 场景类 / WorldIndex / WorldN / ObjectN / 进入方式 / 共用入口 / 状态变体`。`GameScene.cs` 中 `MapWorldRegistry` 从带 `[WorldInfo(MapId, ...)]` 的具体 `WalkableWorldControl` 类型构造，`NetworkManager.cs` 据人物地图号选择该类型，场景类的构造链决定 WorldIndex。服务端定义、授权入口、活动和资格需要另对所属规则及配置，不能从地图目录或索引反推。

2026-11-27 读取开发根 `Data`：80 个 `WorldN`、78 个 `ObjectN`。当前源码有 103 个唯一的 `WorldInfo` 地图号，和 `minimap-atlas.bmd` 的 MapId 集合一致。103 条 MMAT v2 记录共用 78 个 WorldIndex，底图都是 1024×1024。78 张底图均可从 OZP 封装解码，图像含非均匀内容；文件存在和这一轮技术检查不代表游戏内可达或逐图美术通过。

| 类型 | 当前可复核的例子 | 制作重点 |
|---|---|---|
| 城镇、普通野外 | 勇者大陆 0→World1、冰风谷 2→World3、仙踪林 3→World4、寂静之地 40→World41 | 安全区、交易和传送落点、途经路径、区域内重点地标、草树和昼夜基准 |
| 地下城、山地和特殊环境 | 地下城 1→World2、亚特兰蒂斯 7→World8、深层地牢一 116→World117 | 地牢逐房间与通路验证。水下、雪地、熔岩保留各自的雾、遮挡、光照和材质。资源目录 World116 仅有部分资产，也无当前底图条目，与 MapId 116 的身份不同 |
| 多层共用场景 | 恶魔广场 9/32→World10；血色城堡 11～17、52→World12；混沌城堡 18～23、53→World19；卡利玛 24～29、36→World25；幻影寺院 45～50→World47 | 同一底图或地形服务多个入口。逐个入口验证门槛、出生/返回地点、波次和特效，不能把等级层复用成同一项玩法 |
| 水面和专用材质 | 卡利玛 World25 有独立水面，混沌城堡 World19 有专用旧高度读取分支，幻影寺院 World47 用专用透明地面纹理槽 4，World64 用扩展高度和额外流动槽 | 逐个读实际地形、光照与物件路由。正交导出若只抓普通地面，卡利玛的覆盖检查会失真 |
| 攻城、状态型活动 | 罗兰峡谷 30→World31 包含小岛高地，狼魂要塞 34→World35 有基础/状态 ATT 和光照变体 | 保存基准及状态变体，分别检查门、地形、灯光和回城。地图上显示可进与服务端允许进入分别验证 |
| 分层活动、外域场景 | 多重幻影 MapId 65～68 对应 World66～69 的冰、火、水下、水晶类型。深渊亚特兰蒂斯 MapId 128～130 对应 World129～131 | World66～69 有专用 `TerrainLight.OZJ`、物件 CPU 光照分支。World130/131 的底图导出有已知材质补齐历史，与原客户端像素级相同需另证 |
| 登录和仅有资源的场景 | 旧 `LoginWorld` 使用有 `CWScript74.cws` 的 World74。当前 `LoginScene` 实例化 `NewLoginWorld`，使用 World95。可行走的乌鲁克山二（MapId 94）也使用 World95，但场景类不同。MapId 74 是 World75 活动广场 | 查当前场景类、相机、灯光、物件类型和清理。共用资源目录的登录和可行走场景分开预览 |

开工前按 `GameConfig/S_Config/Database` 的 `GameMapDefinition.xlsx`、`GameServerConfigurationGameMapDefinition.xlsx`、`EnterGate.xlsx`、`ExitGate.xlsx`、`MonsterSpawnArea.xlsx` 或相应活动表核对。实际落点还需比对服务器地形覆盖与连通性，见 `PoooMu_Server/src/GameLogic/ClientTerrainOverlay.cs` 及 `ClientTerrainGateTests.cs`。沿既有母表、配表和读取器流程提交玩法变化。制作图层不承载服务端规则。

## 2. 原生资源如何被引用和绘制

| 文件或入口 | 职责与核对项 |
|---|---|
| `WorldN/EncTerrainN.map` | `Client.Data/MAP/MAPReader.cs` 中的 `MapReader` 解出版本、文件地图号、Layer1、Layer2、Alpha，各层 65,536 格。兼容旧封装与 `MAP\x01`。贴图编号从 `TerrainData.TextureMappingFiles`、`TerrainLoader` 和地图覆写取得，再查 `Tile*.OZJ/OZT`、`ExtTile*` 的实际文件。先确认槽位再涂绘 |
| `WorldN/EncTerrainN.att` | `ATTReader` 接受标准 256×256 的 8/16 位负载，头中的宽高字段为 255。源码会遮掉高位并拒绝低字节 ≥128。区分 `SafeZone`、`NoMove`、`NoGround`、`Water`、`Action`、`Height`，逐项检查消费者。旧编辑器能写 16 位字段不等于当前客户端会消费所有位 |
| `TerrainHeight.OZB`、`TerrainLight.OZB/OZJ` | 高度与地面光照分别处理。地面 256×256，地形格距 100 游戏单位。以 `TerrainData.GetHeight` 和场景为准，普通地形常用 R 值乘 1.5；World64 按 RGB 整数减 500；World19 使用独立定长读取。对照 `World31` 小岛修复，用实际地形三角面和高度旗标检查落脚，不从截图或模型高度推地面 |
| `WorldN/EncTerrainN.obj` | 由 `WorldControl.Load` 和 `OBJReader` 读取摆放记录，支持版本 0～5。含地图局部 Type、位置、角度及缩放。它是场景摆放表。保持合法的文件版本、轴、旋转单位、对象类型及原本变体字段 |
| `ObjectN/*.bmd` 与贴图 | `WorldObjectFactory.CreateMapTileObject` 以场景 `MapTileObjects[Type]` 决定对象类，拒绝非有限变换并把角度从度转弧度。通用 `MapTileObject` 读取 `ObjectN/Object{Type+1:00}.bmd`；勇者大陆等场景有专用表。活动物件、特效占位、发射器还会被专用规则接管 |
| `TerrainRenderer`、`WorldControl`、各 World 类 | 地表由高度、两层纹理、Alpha、光照和可见格生成绘制，NoGround 影响地面显示。草、风、流动水、暗部、雾、发光和阴影按图检查。场景物件按地面前后与透明排序绘制，环境粒子和触发物件另有更新、视距和销毁 |

编辑时统一用 X/Y 地面、Z 高度。记录 `y×256+x` 格索引、贴图实际行序和从 Blender 到 MU 的轴/角度变换。常见落点用格中心，具体半格偏移跟消费者。翻 Y、调高度比例、倒序贴图通道都应由一个明确的出口负责。用东北西南四个非对称标志和一个高台，分别测高度、方向、深度、朝向和命中位置。

## 3. 3D 场景制作步骤

1. **范围与骨架图。** 在 256×256 网格上画主路线、出入口、复活/回城点、岔路、桥梁、边界、可走与禁行区。每个重要位置给坐标和高差。先在灰模验证角色尺度、拐角宽度、坡度和视线，再做植被、建筑、天气。记录要保留的原有地图对象与玩法条件。
2. **高度与玩法掩码。** Blender 可用灰度或雕刻预览山坡、河谷、崖壁和桥面。以目标读取器认可的格数、实际通道和量化方式制作高度，保留高精度母图再转换成游戏候选。通行、安全区和无地面等掩码逐格验，视觉悬崖与阻挡同步审查。楼面与桥面先查地图专用分支，避免用全局加高解决局部落脚。
3. **地表绘制。** 第一层铺大地貌，第二层只在合理过渡处混合。先检查一块连续道路与交叉地表，再批刷全图。导出修改格包围盒、槽位使用清单、没有纹理的槽位和 Alpha 直方图。复用纹理图集、可平铺贴图和原生槽位，维持目标相机的辨识度和路向连续。
4. **布置与世界表现。** 对建筑、树石、机关、传送物件逐项登记 Type、BMD、贴图、位置、角度、缩放、接地、光照/碰撞与实际场景类。按「大地标 → 道路边缘 → 近景细节」填充，先小范围确认对象的原点和负缩放，再做全地图分区。地图发射器、门、流水、光圈和天空由对应 World 分支、`SceneEffectCatalog` 或现有专属性能路径处理。与技能共享的材质/粒子沿「QiJiMU · 技能特效制作与接入」确认生命周期和混合。
5. **工具与输出。** 先查工作区是否具备既有读写器。旧《地图编辑器使用与实现》提到的 `map/MuMapUnity` 和独立 `map/Build/MuMapEditor/MuMapEditor.exe` 在当前工作区均未找到。依然可用源码和公开工具做格式与预览对照，已确认可用的当前工具先跑一个最小样本。Blender、SMD/GLB、Unity 或 `.mumap` 交付都要标明用途；原生端游候选要由兼容的 MAP/ATT/OBJ 编码器生成并经本服读回。暂缺写入器时交付待接入的母版、可执行变更清单和原生读回缺口。
6. **效率。** 选一块含道路、水面、透明物件和阻挡的代表区打通全链路，再扩展到整图。按 WorldIndex 复用相同地形文件和可行走底图，用新增和变更的对象记录生成差异，按贴图槽、BMD、地表层、状态变体分别缓存。缓存键含源文件 SHA、读取器/导出器身份、参数和消费平台。场景渲染缓存还要含场景类、相机和状态，以区分共用 World95 的两路表现。局部返工只重算受影响格与衍生底图，改地形或实例状态时重新验相关入口、刷怪与导航。

## 4. 俯视美术底图制作

1. **导出真正的参考场景。** 现有入口 `qijimu_check` 的 `MinimapAtlasBuild` 和 `MinimapAtlas` 在独立候选环境按唯一 WorldIndex 导出 256×256 格正交参考。记录画布比例、覆盖、X 右 Y 上、相机、资源哈希和出图日志。角色、NPC、怪物、文字、导航和玩家箭头留在 UI 绘制层。World25 依专用水面导出并检查 4×4 视口覆盖；World130/131 历史补齐限定在底图工具，不替换原地形。
2. **固定地标手工绘制。** 优先按用户指定的《小地图底图制作与实装标准》和勇者大陆选定原稿。分层保存场景参考、地形色块、水陆边界、道路桥梁、关键建筑、光影和纹理。柔化细碎噪点和亮部，保留雪地、海底、沙漠、火地的既有地貌。道路、出入口、水陆边界和主要建筑必须能对照原位置。对现有批准稿保留原件，需要缩放时只派生游戏尺寸。
3. **量化校准。** 使用 `tools/Calibrate-PaintedMinimap.py` 测量改稿与参考，保存两个文件哈希。对稀疏图用明确地标并说明取样，整图仿射只能修正整体位置、角度和缩放。记录每个地标残差并做实景叠图。局部道路和出入口偏移时改图层，不能靠整体偏移掩盖。
4. **封装和消费者。** `tools/Install-PaintedMinimap.py` 对已授权的目标校验完整性、指纹和矩阵后生成 `Interface/Minimap/WorldNNN.OZP`，最后写 `Local/minimap-atlas.bmd`。一个 WorldIndex 只做一张底图，多个 MapId 各有索引。MMAT v2 每条 32 字节，(M11,M12,M21,M22,OffsetX,OffsetY) 应用于源 UV。常用底图坐标 `(x/256, 1-y/256)`，按调用端原有约定加半格。 `OriginalMiniMapData`／`SoftMiniMapAtlas` 管理原图入口、正反变换及共享纹理。HUD、TAB、传送页分别检查纹理与动态标记的对齐。
5. **复核显示。** 用 `Build-MinimapAtlasReview.py` 从候选实际 OZP 解出图册，用 `SoftMinimap` 查看候选屏外坐标、点击逆变换、三处消费者与快速切页释放。验收至少取四角、中心、桥中、出入口、大片通行区、贴边阻挡格和人物朝向。在桌面和触屏分别试 TAB/传送页点击。手工核对标记、路线和当前位置，验证客户端与服务端对点位的解释一致。
   本次看图抽查里，World19 的活动场地在完整画布中很小，World66 的可见地形集中在右侧，World25 则大部分是水面。检查覆盖时用源地形和场景地标对照，保留画布边界及地图原坐标。用非空像素占比或把主体裁大，会误判这几类地图。

## 5. 自审与交付规格

- **场景母版**：地形高精度源、地表层、通行层、摆放源、模型与贴图依赖、出入口表、场景状态清单。附固定相机的编辑前后，以及游戏相机的角色尺度对照。
- **候选**：标明是否已实际编码和读回。列出 `MapId→WorldIndex→资源文件`、变更范围、哈希、坐标基准、物件数及缺依赖。每个共享入口回跑，切图检漏粒子/物件，记录典型和高密度场景的帧时间、可见物件和纹理开销。
- **底图**：原稿、正交参考、叠图与坐标测量、独立校准报告、OZP 和 MMAT 候选、各平台有效尺寸和实际图册。单独注明用户是否已选稿、客户端是否已加载、服务器是否接受导航/落点。原地形、游戏 Data 和 Latest 只在相应实装已获授权时更改。
- **退回条件**：图标点击位置不准、原始地标迁移、无地面误做成可走、所有变体被同一材质覆盖、负缩放错轴、共享入口遗失或专用水面覆盖不足，均退回对应文件或消费者复核。通过格式、单场景或截图检查只写对应层级。

## 参考资料

- 当前工作区：`docs/visual/04-地图场景创建规则.md`（原版对照）、`docs/地图编辑器使用与实现.md`（历史工具规格）、`docs/UI设计/小地图底图制作与实装标准.md`、`docs/小地图真实场景底图与BMD索引.md`。最后两份约束底图选稿、校准和实装。
- 公开项目可用于对照地形、纹理图层、对象摆放和序列化。现用格式以本服读取器为准。[VDraven WorldEditor](https://github.com/VDraven/MuOnline-WorldEditor) · [VDraven MuClientTools16](https://github.com/VDraven/MuClientTools16) · [MU Online Client Editor](https://github.com/xulek/muonline-bmd-viewer/blob/main/README.md)
- 正交捕获沿现有 MonoGame 屏外渲染路线。采用外部高度图时可用 GDAL 在本机处理尺寸和数据类型，分类掩码用最近邻保留编号，连续高度采样按目标范围单独校验。[MonoGame RenderTarget2D](https://docs.monogame.net/api/Microsoft.Xna.Framework.Graphics.RenderTarget2D.html) · [GDAL gdal_translate](https://gdal.org/en/stable/programs/gdal_translate.html)
