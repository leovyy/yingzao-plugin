"""Explicit image handoff; no clipboard, dialogs, uploads or model calls."""
import re


def selected_image_path(controller):
    artifact=controller.selected_artifact()
    if not artifact or artifact.get('kind')=='demo-placeholder':raise ValueError('先生成真实图片或从作品历史选中一张图。')
    ident=artifact.get('id')
    if not isinstance(ident,str) or not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('图片记录无效。')
    path=controller.robot.path(controller.task['id'])/(ident+'.png')
    if not path.is_file():raise ValueError('原图文件不存在，请检查作品文件夹。')
    return path


def send_selected(controller,kind):
    path=selected_image_path(controller)
    if kind=='slicer':
        from slicer_ui import open_slicer
        window=open_slicer(controller)
        if not window.idle():raise ValueError('切图正在处理，请等当前步骤完成再传入图片。')
        window.load_design_image(path)
    elif kind=='cutout':
        from image_tools_ui import open_image_tools
        window=open_image_tools(controller,'cutout')
        if window.busy:raise ValueError('抠图正在处理，请等当前步骤完成再添加图片。')
        window.add_paths([path])
    elif kind=='compression':
        from compression_ui import open_compression
        window=open_compression(controller);window.add_paths([path])
    else:raise ValueError('未知图片工具。')
    return window


def use_revision_reference(controller,image):
    if not controller.selected_artifact():raise ValueError('先在工作台选中要修改的作品，再将素材用作参考图。')
    from clipboard_ui import cache_images
    paths=cache_images(controller,[image],prefer_source_paths=False)
    controller.add_revision_reference_paths(paths)
    controller.status.set('素材已加入本轮修改参考图，填写修改要求后再提交。')

