# 材质与烘焙

先按参考划分金属/涂层/布料/皮肤/透明/发光等可见材料，再确定目标实际支持的通道、色彩空间、法线方向与混合方式。参考配色是观察，不是自动确认偏好。
高低模烘焙需绑定明确母版与派生、UV、目标图片、射线/cage和像素留边；检查接缝、凹部、薄片、错投射和硬边。保存参数和源文件SHA，不能只交一张氛围预览。
通道打包依实际shader槽位，不默认ORM通用于所有引擎。不支持PBR的游戏按真实材质消费形式处理，不能为了套模板新增不可消费的通道。
结构与发光材质独立；修改共享材质前核对使用者，避免动画扫光使整个主体变白。中性光先验材质分区和表面工艺，再加最终灯光；贴图路径、丢失依赖及原生读回单独核对。

## 宿主视图重绘与 UV 回投（0.7.8）

默认走当前宿主的生图/编辑能力，内部 API 关闭不会阻断采集、回投、烘焙或导出。不自动安装 ComfyUI、CUDA、Tripo 或另启 Agent；这些可作为明确选定的外部工序，但未知请求不得重发。

实际入口为 `plugin_model_texture`，全部操作沿原 project_id、pack_id、原 Blender 单写入会话执行：

1. `prepare` 的 parameters 指定 collection、objects（可选）、views=[{id,camera,size:[宽,高]}]、texture_resolution。宽高与贴图为32～4096，默认建议先512或1024验证。保护区域用 protected_masks={网格名:{file:会话内相对PNG路径,sha256:原文件指纹}}，白色 UV 像素禁止改写。所有对象须已有唯一0～1 UV、单个 Principled 材质；多材质、UDIM、重叠UV、程序材质先按目标整理，不默默展UV或改几何。
2. `queue_capture` 使用稳定 operation_id，等待原队列完成回执。默认 base_color 使用中性无光照颜色，恢复原场景设置与共享材质；beauty 只作氛围参考，包含灯光，不能当成可重打光的纯底色。此包冻结实际求值网格、UV、姿态、相机和图像指纹；任意变化需新包，旧产物保留。
3. `inputs` 指定 view_id，返回真实渲染路径与 target_profile.texture_view。用这些字段创建原 external_step，capabilities 包含 image_editing、texture_view_edit；claim 后 prompt 记录当前Agent整理的实际工具参数。必须把原渲染真正传给编辑工具，保留轮廓、相机、构图、尺寸，不凭空补背面。用户参考仅决定明确的材料、纹样与工艺边界。submit 回写原 request_id、prompt_sha256、tool_arguments 与一张同尺寸PNG，accept_view 核对原工序回执。文件已返回不等于视觉验收通过。
4. 当前Agent对照冻结渲染审查轮廓、结构、光影污染和跨视图一致性。`queue_project` 只使用已回写的真实视图，按相机可见性、正面角度、边缘权重混合；遮挡、背面和保护区域不画，无覆盖处保留底色。缓存视图可以换新 operation_id 再回投，不再花费生图调用。
5. 检查 projection 结果的 coverage、disagreement 和 uncovered_editable_pixels。coverage 只说明覆盖，不是审美分数；disagreement 是跨视图颜色差异，不是假称完整接缝检测。盲区需补明确视角，接缝还需多角度实际渲染检查，不能靠提高混合掩盖结构错误。
6. `queue_bake` 指定 parameters.projection_id 与可选 export_glb:true。这里将回投颜色绑定现有UV材质、保留其他shader输入，先存 before-texture.blend，再存 packed textured.blend 与可选GLB。它不自动生成真实法线、粗糙度或金属度，不等同于高低模PBR烘焙。原生重开、GLB导入和目标引擎读回分别验收，最终人工验收单列。

方法参考（独立实现，不打包其源代码）：StableGen 的遮罩/视图投射方法、ComfyUI-TextureProjection 的相机可见性思路以及 Blender 官方 External Editing。参考库的 GPL/MIT 许可证不变；本工序不引入它们的运行依赖。
