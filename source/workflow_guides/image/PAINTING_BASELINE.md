# 通用生图绘画基线

适用于映造各项目的新画、整图重设计和生成式局部返工，覆盖宣传图、角色立绘、场景、道具、图标、贴图和像素资产。用户和项目现有素材规定本次视觉方向，下面的流程负责把画面组织成可执行、可检查的绘画步骤。尺寸适配、确定性改色和排版按原资产流程操作。

**每次生图 = 一次具体设计 + 适合该风格的作画工序 + 实际生成 + 看图修整。** 过程可以由人、Agent 或绘图工具完成，分别记录实际产生的草图、文字色稿、控制图、模型回执和成图。任何中间证据都取自本次作品。

## 从纸面设计到成图

| 阶段 | 每张应当做出的决定 | 查看与返工 |
| --- | --- | --- |
| 1. 确定题意与画风 | 写清用途、使用尺寸、阅读距离、题材、观众首眼要认出的对象。逐张打开有代表性的项目参考，区分身份、道具、场景布局、配色、光色、笔触及展示质量各自取自哪里。登记可沿用的特征与原图区域。陌生画风先查作者、学校、博物馆或官方教程。 | 检查目标风格是否对应正确媒介或画种。识别整组参考中的共性与例外。为不同角色保留不同动势、背景与轮廓。 |
| 2. 缩略构图和形状 | 先定主、次、静区，做缩略黑白稿或明确的三值位置图。把亮、中、暗各自连成少量可辨的大块，检查正负形、动势、尺度与疏密。复杂全景或系列至少比较两种不同构图，选择后写明依据。为标题、遮挡、安全裁切留实际空间。 | 缩小或眯眼看。还能读出焦点、方向和大轮廓才继续。背景与人物剪影粘连、亮点争抢、边缘相切，优先改块面和位置。三值用于归纳，不限制最终级数和比例。 |
| 3. 动作、透视和体块 | 画或标注视平线、消失方向、地面承重和重要椭圆。人物先定动作线、头胸骨盆朝向与重心，再放四肢。道具画清受力、连接、遮挡、厚度和握持；翅膀、披风交代根部与运动方向。插画和角色稿先有形体再加装饰。 | 翻转与灰度检查。重点看脚是否落地、手是否握住同一根柄、两层盔甲能否解释遮挡、同一平面的建筑是否服从透视。平面图案、抽象和装饰画改查轮廓节奏、重复和对齐。 |
| 4. 光色与空间底稿 | 需要立体照明时，写明主光位置、性质、方向、投影和次级反射。为前、中、后景分别定对比、色调与硬边密度。按本画选明暗主组、主色与少量点色，标出高饱和和最亮区域。柔光、平涂、水墨、剪纸按该支路线安排空间。 | 灰度看形体和空间，色稿看冷暖和焦点。颜色例外必须能从光源、材料或叙事读出来。避免环境自动变同一颜色，局部发光有照到或被挡住的位置。 |
| 5. 边缘、笔触和材质 | 标出具体的一处硬边、一处软边和一处融入邻色的边，或按所选画种改为线宽、刻线、像素簇或剪纸切口控制。分配大、中、小笔触。暗面、大面积中间调与远处设安静区。先画光泽、厚度和大磨损，再画少量细节。 | 材料可从形状和反光认出。甲面刻纹沿边界和曲面，织纹随褶皱，岩纹顺层理，湿地反射随光和地面方向，笔触大小与景别一致。没有结构依据的擦痕、假文字、散粒、重复金线和过度发光要修掉。 |
| 6. 生成与局部修整 | 将阶段 1–5 写成分区说明，随目标工具支持的参数一并绑定。可用且符合当前素材传递范围时传入同画布草图、色稿、姿态、深度或蒙版，明示用途和保护范围。对新稿保留真生成回执。 | 再核对实际请求中的提示词、尺寸和参考。改图先定位区域，判断是构图、结构、色光、材质、题字还是输出问题。构图或结构问题回到相应阶段。局部问题用受控编辑。不同后端的能力与审查结果据实记录。 |
| 7. 出样和归档 | 检查全图、原生像素局部和实用展示尺寸。成套作品需要并排对照原参考及前稿。文字、品牌和几何排版能用真实字形时独立处理。尺寸变体按本次用户约定导出，保留亲本与成品。 | 保存各张分区观察、未解决问题、任务和工序回执、图像路径或哈希。与首稿对照，原有合格项退化时回退或定向修。参数正确和文件可读各有证据，美术判断另行记录。 |

生图前须至少有一页能落到画面位置的构图依据。简单单件可用标明位置的文字分区，复杂插画、系列重设计优先画低成本构图草图或色稿。图片后端只能收文字时，保留本地设计记录，具体化后输入支持的字段。使用映造时把可执行说明写进 `plugin_external_step(action=prompt)` 的 `optimized_prompt` 及工具实际参数，再按回执派发。用 `prompt_sha256` 和实际 `tool_arguments` 关联原请求。模型一次生成终图时，实际画过的草图与提示中的作画顺序分别报告。

### 制作单示例

以圣导师的军廊厚涂海报为例，先画一张黑白缩略稿。右边桌面和立柱合成一个深色前景块，左中人物与披风组成中暗块，高窗和门洞构成受控亮块。台阶透视引向门洞，首个视觉焦点落在权杖握持处和盔甲边缘，远处兵阵只保留较轻的轮廓。右侧暗面预留题字空间。若缩略稿上披风与桌面同样抢眼，移桌面边线或减弱它的反光，再进入色稿。

色稿把室外冷灰光写在门洞一侧，室内小面积烛光只落在木桌、披风金边和石阶的邻近区域。权杖接触手套处用硬边，披风暗面转折用软边，披风靠墙处有一段轮廓融入背景。披风锦边沿布褶转向，长褶疏、短褶聚。题字由排版完成。复审时查看缩小整图、手与权杖的原像素局部、最终缩放版的题字位置。若实际画面中冷光、主焦点或边缘位置发生偏移，按成图所在区域修订和记录。

每个系列可共享造型语言、色彩范围和材质处理方法。逐幅决定焦点、受光面和动势。跨尺寸复用同一母图时沿用这些决定，对所有尺寸分别检查留字、边界和轮廓。

## 按真正绘画方法选风格

| 主画风 | 起稿与视觉控制 | 成图检查 | 教材或教程 |
| --- | --- | --- | --- |
| 写实油画、电影感厚涂 | 动作和透视草图 → 三值铺底 → 主光塑造大体积 → 大形笔触 → 局部材质工艺与高光。控环境反射、明暗交界和边缘消失。 | 光源和投影吻合，人体与地面有重量，轮廓与场景有交融。近处细、远处简，减少随机刻纹。 | [Loomis《Creative Illustration》](https://archive.org/details/andrew-loomis-creative-illustration)、[Gurney《Color and Light》出版社](https://publishing.andrewsmcmeel.com/book/color-and-light/)、[National Gallery 明暗法](https://www.nationalgallery.org.uk/paintings/glossary/chiaroscuro)、[Ctrl+Paint](https://www.ctrlpaint.com/library) |
| 概念速涂、风格化厚涂 | 剪影和构图稿 → 限色大块 → 用大中小形状分组 → 大笔触定方向 → 只在焦点精画。优先题意与大色关系。 | 缩小还能读出剪影与空间，放大可看出形体的笔触方向。避免套用锐化照片、全局颗粒。 | [Ctrl+Paint 构图、基础渲染和笔刷课程](https://www.ctrlpaint.com/library)、[National Gallery 空气透视](https://www.nationalgallery.org.uk/paintings/glossary/aerial-perspective) |
| 透明水彩 | 铅笔稿保留纸白 → 湿画大洗色 → 干后薄罩染 → 局部干笔或提色。分别标湿接软边、干接硬边、纸白高光。 | 纸白与薄色相透，水痕集中在有水分变化的位置。褶皱和体积靠色层关系读出。 | [The Met 水彩材料与技法](https://www.metmuseum.org/perspectives/materials-and-techniques-drawing-watercolor) |
| 水粉、不透明罩染与绘本 | 明度色稿 → 哑光色块盖底 → 更厚的中间调和亮面 → 少量干刷过渡。按底色和覆盖度组织用笔。 | 大色块干净、亮色覆盖关系成立，纸纹随稀薄区显露，避免所有块都像金属。 | [MoMA 水粉纸材料与工序](https://www.moma.org/interactives/exhibitions/2014/matisse/the-cut-outs.html)、[The Met 水彩与不透明水彩](https://www.metmuseum.org/perspectives/materials-and-techniques-drawing-watercolor) |
| 铅笔、炭笔、粉彩 | 炭笔侧锋铺暗面，可擦提亮。铅笔按体面和笔压组织排线。粉彩以侧锋疏铺、尖端点亮及互补色并置。 | 线有压力和方向，灰暗组清楚，纸齿只在薄层显露。保留媒介本身的颗粒频率。 | [The Met 炭笔](https://www.metmuseum.org/perspectives/materials-and-techniques-drawing-charcoal)、[The Met 粉彩](https://www.metmuseum.org/it/perspectives/materials-and-techniques-drawing-pastel)、[Ctrl+Paint 传统素描](https://www.ctrlpaint.com/library) |
| 中国水墨、工笔重彩 | 写意先定主笔、行势和留白，再安排浓淡枯润、积墨与少量设色。工笔先勾线定结构，再按体面层染，区分纸绢吸水性。 | 笔起收有变化，留白承接水、云或空间。工笔线与染互相支持，水墨保有自然的浓淡过渡。题款用真字或留空。 | [波士顿美术馆中国笔墨教程](https://www.mfa.org/programs/community-programs/art-making-at-home/chinese-brush-painting)、[The Met 中国绘画](https://www.metmuseum.org/essays/chinese-painting)、[史密森墨材](https://asia.si.edu/explore-art-culture/art-stories/materials-techniques/ink/) |
| 漫画、动画赛璐珞 | 先做动作和角色设定，清线后确定主次线宽、闭合的固有色块和固定方向的阴影。漫画按画格阅读路径布置，阴影可用合适的排线或网点。 | 脸、服装和道具跨画面一致。线能服务遮挡和力度。赛璐珞阴影有清晰形状，漫画网点服从印刷尺度。 | [Clip Studio 漫画制作步骤](https://www.clipstudio.net/en/comics-manga/comic-creation/)、[Clip Studio 线权与赛璐珞技法](https://www.clipstudio.net/en/comics-manga/tools-techniques/) |
| 木刻、铜版和浮世绘类版画 | 按实际工艺选凸版或凹版。木刻先定主线版和几块套色，独立考虑色版与套准。蚀刻用线密度和版面墨色形成灰度。 | 刻线遵循刀口和体面，印刷边痕和套色合情合理。排线成组，保有纸面。 | [亚洲艺术博物馆浮世绘套印](https://education.asianart.org/resources/the-ukiyo-e-woodblock-printing-process/)、[The Met 蚀刻](https://www.metmuseum.org/perspectives/materials-and-techniques-printmaking-etching) |
| 剪纸、拼贴和扁平色块 | 先设计正负形及纸层关系，再限定色纸和切口。拼贴控制边缘、纤维和厚度，按需要保留贴合或抬起的微小阴影。扁平图形用形状布置承担叙事。 | 可以数出主要层次，切边有明确方向和材质依据。构图由形和留白成立，投影与纸层位置吻合。 | [MoMA 剪纸材料与工序](https://www.moma.org/audio/playlist/7/324)、[Ctrl+Paint 视觉层级和负空间](https://www.ctrlpaint.com/library) |
| 像素画、低分辨率图标 | 先冻结原生网格、颜色和轮廓；用像素簇铺体面，按邻接关系处理斜边、抖动和点缀。多个状态对齐中心和边界。 | 用 1× 原尺寸和整数放大共同检查，查孤立脏像素、锯齿节奏和透明边。避免把有抗锯齿的高分辨率彩图缩小当像素稿。 | [Lospec 原生像素画入门](https://lospec.com/articles/pixel-art-where-to-start/)、[像素簇教程索引](https://lospec.com/pixel-art-tutorials/tags/clusters) |
| 风格化 3D 原画、低多边形表现 | 先体块、比例、镜头语言与物体关系，再画材质和灯光。低多边形识别度来自稳定法线、主要几何构面和有限材质。PBR 依据需要设粗糙度、金属度和透射。 | 体块在黑白图仍成立，影子方向可解释。同材质跟光源变化，而异材质的光泽不同。图像稿与真实模型交付以各自证据核验。 | [Pixar in a Box](https://www.pixar.com/pixar-in-a-box)、[Blender Principled BSDF](https://docs.blender.org/manual/en/latest/render/shader_nodes/shader/principled.html) |

混合媒介需指定主风格及各部件用到的辅助手法，写出它们如何在边缘、材质和印刷尺度上相接。新增风格时找到一份看过的原始教材／作者教程和一件可观察的实际作品，按「起稿 → 大形 → 介质 → 细节 → 验收」补定义。术语只借来描述可见手法，参考作用和可传递的素材范围仍按当次要求处理。

## 工具如何帮助降低可见的生成痕迹

- **映造**已能记录单张提示词、生成回执、局部诊断及复审。对纯文字生图，以带区域位置、动作和用笔约束的指令对应构图稿。实际能力以当前节点接受的参数为准。
- **Krita AI Diffusion**可把手画草图、线稿和软边做成控制层，深度和姿态可用于空间硬约束，适合在一个绘画画布里边改边看。[Acly 控制层文档](https://github.com/Acly/krita-ai-diffusion/blob/main/docs/src/content/docs/control-layers.mdx)
- **ComfyUI**可工作流化组合已成形的草图、深度或姿态，适合结构固定的系列。输入干净的线稿和大形，采用与所用模型匹配的控制模块。[ComfyUI 官方草图模板](https://github.com/Comfy-Org/workflow_templates/blob/main/site/knowledge/examples/tutorial-controlnet-scribble.md)
- **InvokeAI Canvas**提供控制层、区域说明、局部遮罩和编辑画布，适合保护大部分画面时只修手、兵器接点或一块材料。[InvokeAI 画布文档](https://invoke-ai.github.io/InvokeAI-7/users-guide/canvas/introduction/)
- **Adobe Firefly／Photoshop**可用构图参考引导轮廓和深度，或在选区用局部生成跟进。保留可编辑原层及裁切回执，检查边界和结构。[Firefly 构图参考](https://helpx.adobe.com/firefly/web/work-with-images/generate-images/match-image-composition-to-reference-image.html)、[Photoshop 参考图与生成式填充](https://helpx.adobe.com/photoshop/desktop/create-open-import-images/create-images/use-reference-images-for-consistent-results.html)

优化效果以实际对照为准。对比只写通用风格词、文字绘画分区、草图或控制图三个条件时，固定题材、模型、尺寸与参考，尽量记录可用种子，随机打乱展示顺序，并分别记录构图、形体、用光、边缘和材质问题。主观生成感采用匿名评阅。只生成一次或只传提示词时，报告实际做过的操作和看图观察。

## 每款映造提示的最小骨架

每次按实际内容填写下面各栏，使词语落到画面上的具体形状、坐标、材料或对象。局部修整保留对应父图，只重写有关字段。

```text
用途与交付规格
主体、动作、要辨认的具体装备或形体
主画风、介质、已看的教材要点与项目参考用途
尺寸和裁切安全区
大形、主次位置、留白、视平线和前中后景
明中暗分组、主光及投影、局部色温和颜色例外
三处具体边缘安排、笔触方向、材质工艺与安静区
要避免的可定位症状、必须保留的局部与文字分工
全图、原尺寸局部以及实际展示尺寸的验收点
```

