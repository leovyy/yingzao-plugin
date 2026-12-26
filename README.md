# 映造 · 创世纪 0.8.3

## 0.8.3 · 画面审阅与无损交付

- 审片时可对照多幅作品，记录重复的构图、光影和叙事，区分有意延续的视觉元素和想打破的套路。盲看后可保留选择和画面依据。
- 在工作台点「下载素材」，可单张保存，也可勾选多幅按顺序下载 ZIP。项目原稿保留。
- 默认「体积优先」，对支持的静态 PNG 比较无损 PNG 与无损 WebP。需要 PNG 时选「兼容优先」。下载前核对解码尺寸、颜色和透明度，压缩收益取决于画面内容。
- 编辑器导出默认保留原尺寸。手动修改宽高会先缩放，无损校验针对缩放后的画面。

## 0.8.2 · 生图任务统一进入创世纪

- 普通生图与海报从第一张图返回前就显示灵感场。可以查看每幅作品的工序，切换原图，进入对象编辑或展开多稿试映。编辑底稿独立保存，保留原任务回执。
- 自动任务只向宿主交接工作台地址。回图不再弹出系统浏览器。显式指定系统浏览器仍可使用。
- 分区首稿保留原始要求和返工意见。项目有参考时，每幅作品都需指定参考范围，明确不传图可填空列表。身份图、风格图按绑定顺序核对，仅供审阅的风格图不发送。
- 修复快速连续回图时状态刷新滞后的问题。局部重绘核对原件和选区外像素。

## 0.8.1 · 视觉导演与对象编辑

- 工作台在画面上显示对象之间的空间、光影和叙事关系，可点选查看依据。
- 支持局部重绘和两处联动预览。对推测相关的第二处，先选范围再提交。原作独立保存。
- 导演可以建议保留原作、局部调整或另开构图。全幅灵感可独立重开，保留局部文字草稿。存下灵感不会自动生图。
- 可按项目选择值得延续的视觉关系，原文直出保持输入内容。移除旧桌面形象及旧版工作流界面。

映造是面向 Codex 的视觉创作插件。在对话里描述场景，在工作台浏览候选构图、比较细节和记录取舍。

## 安装和升级

适用 Windows 10 / 11 x64。首次安装请在已安装 Codex CLI 的终端执行

```powershell
codex plugin marketplace add leovyy/yingzao-plugin
codex plugin add yingzao@yingzao-plugin
```

从 0.7.42 或更早版本升级时，先刷新市场并更新插件

```powershell
codex plugin marketplace upgrade yingzao-plugin
codex plugin add yingzao@yingzao-plugin
```

重新加载插件后，检查运行时版本是否为 **0.8.3**。保留原来的本地数据目录。创世纪使用独立签名清单和公钥，旧插件读取的更新清单仍指向 0.7.42。

## 灵感场

![映造创世纪](source/workbench_assets/first-flight.png)

开始创作时，插件向 Codex 交接项目地址，宿主可在内置浏览器的右侧栏打开工作台。页面是否连接以对应项目的心跳为准。若宿主无法打开内置浏览器，可稍后用 plugin_workbench 重新获取项目地址，无需重发生图请求。

- 点击主图展开同题构图，选择分支放大，点「精看」回到原始比例。选中「点选一处」再点画面，可记录想保留、避开或尝试的细节。
- 旧审美库由「项目记录与参考库」按需查询。接口可通过 `plugin_workflow` 的 `prepare` 传入 `use_library=true` 主动检索，或使用 `studio.op=taste` 查看项目取舍和相关案例。辅助模式通过 `choices` 显式选取，直接模式保持输入原文。

## 从一个项目开始

> 用映造为同一个故事探索三个构图。保留角色身份，改变镜头距离和视角。把候选放在工作台盲看，等我选定再把偏好记到这个项目里。

- 项目首选可以撤回。审片时先隐藏版本和评价，揭晓后再看取舍理由。盲看暂选不会直接替换当前稿。
- 结构问题可保留原像素局部和整图复核记录。判断依赖真正看图的人或具备视觉能力的宿主模型。
- 使用自行配置的内部服务前，请在本机插件设置中确认服务与费用。请勿把密钥写入聊天、仓库或问题报告。

## 审美库与隐私

官方运行时附带之前已公开的参考库。个人偏好、项目和连接设置保存在本地。社区源码构建默认使用空的内置参考库。使用外部服务时，任务需要的输入会按所选工作流发送给服务方。

## 开发

0.8.3 对应的[源码标签](https://github.com/leovyy/yingzao-plugin/tree/plugin-v0.8.3-source)和[源码 ZIP](https://github.com/leovyy/yingzao-plugin/releases/download/plugin-v0.8.3/yingzao-plugin-0.8.3-source.zip)已单独提供。原发行标签的 GitHub 自动归档保留发布当时的旧源码。

源码位于 [source](source)，市场入口位于 [plugins/yingzao](plugins/yingzao)。使用 Windows x64、Python 3.12 和 Node.js 22 以上。完整的宿主测试还需要 Codex CLI。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.lock.txt
```

官方 Windows 包内含已核对指纹的 EfficientSAM 和 U²-Net 模型。社区构建前，先在仓库根目录用以下命令从本版官方 ZIP 提取所需的三个模型。脚本只读取列出的模型文件，按仓库内记录逐个核对 SHA-256，不下载任何内容。

```powershell
.\.venv\Scripts\python.exe tools/import_object_models.py .\yingzao-plugin-0.8.3-windows-x64.zip
.\.venv\Scripts\python.exe -B -X utf8 tools/check.py
node --test source/production_panel_frontend/*.test.mjs
```

构建还需 MSVC C++ 工具和 Blender 5.3 自带的 Python 3.13。使用全新的输出目录。

```powershell
.\.venv\Scripts\python.exe tools/compile_plugin_core.py --out build/native
.\.venv\Scripts\python.exe tools/build_public_plugin.py --root . --out build/local --compiled build/native/modules --blender-python "C:/Program Files/Blender Foundation/Blender 5.3/5.3/python/bin/python.exe"
```

社区构建只生成本地测试包，不含官方签名，无需个人数据库。不要用本地构建替换官方更新清单。

## 许可

映造原创代码采用 [MIT](LICENSE)。第三方组件和适配代码遵循各自随附许可，详见 [第三方说明](source/THIRD_PARTY_NOTICES.txt)、[组件目录](source/third_party)及 [前端声明](source/api_plugin.THIRD_PARTY_NOTICES.txt)。GIMP 适配器按 GPL-3.0-or-later 提供。品牌图标、角色形象与参考图片不在代码许可范围内。
