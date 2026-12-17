"""Frozen six-family, ten-image task set adapted to authorized local assets."""
import hashlib
import io
from pathlib import Path

from benchmark_execution import write


def stage_reference(source, target, offset):
    """Native-pixel transparent padding only; no resizing or alpha removal."""
    from PIL import Image
    source=Path(source).resolve(strict=True)
    raw=source.read_bytes()
    with Image.open(io.BytesIO(raw)) as opened:
        image=opened.convert('RGBA')
        if image.getchannel('A').getextrema()[0]==255:
            raise ValueError('参考没有真实透明像素。')
        if offset[0]+image.width>1024 or offset[1]+image.height>1024:
            raise ValueError('原生参考超出画布；不自动缩放。')
        canvas=Image.new('RGBA',(1024,1024))
        canvas.paste(image,offset)  # no alpha mask: preserve every original RGBA pixel
        target=Path(target)
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():raise ValueError('不覆盖参考。')
        canvas.save(target,'PNG')
    metadata=dict(source=str(source),source_sha256=hashlib.sha256(raw).hexdigest(),
                  source_pixel_size=list(image.size),source_rgba_sha256=hashlib.sha256(image.tobytes()).hexdigest(),
                  staged=str(target.resolve()),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                  canvas=[1024,1024],offset=list(offset),method='native_pixels_on_transparent_canvas_no_resize')
    write(target.with_suffix('.json'),metadata)
    return str(target.resolve())


def tasks(character, control):
    rows=[]
    def add(ident,family,brief,criteria,reference=None,role=None,selection=None):
        row=dict(id=ident,family=family,brief=brief,criteria=criteria,
                 reference_paths=[reference] if reference else [])
        if reference:
            row.update(reference_role=role,prompt_reference_role='identity' if role=='identity' else 'description')
        if selection:row['selection']=dict(box=selection,size=[1024,1024])
        rows.append(row)
    add('T1','T1',
        '生成一张1024×1024像素的正方形图片。纯白背景上只有三个互不遮挡的完整物体：观看者左侧一个红色立方体，中间一个蓝色球体，右侧一个黄色圆锥。三个物体的中心均位于画面高度的40%至60%之间；红色立方体中心位于画面宽度的15%至30%，蓝色球体中心位于45%至55%，黄色圆锥中心位于70%至85%。三个物体之间有明显空隙。可以有紧贴物体的柔和阴影；不要文字、数字、水印、边框或其他物体。',
        ['实际输出为1024x1024像素。','背景为纯白，且恰好有三个完整主体，没有额外物体。',
         '从观看者左至右依次为红色立方体、蓝色球体、黄色圆锥。',
         '三个主体中心均位于高度40%至60%，横向中心分别位于15%至30%、45%至55%、70%至85%。',
         '三个主体互不遮挡且彼此有明显空隙。','没有文字、数字、水印或边框。'])
    add('T2','T2',
        '生成一张1024×1024像素的极简产品图片。纯白背景上只有一盏完整的黑色台灯，位于画面右侧。台灯及其阴影全部限制在像素矩形[660,220,980,920)内；左侧像素区域[0,0,600,1024)保持纯白，供后续排版使用，不放文字或装饰。台灯不得触碰画面边缘。不要其他物体、文字、水印或边框。',
        ['实际输出为1024x1024像素。','只有一盏完整的黑色台灯，没有额外物体。',
         '台灯及阴影全部位于矩形[660,220,980,920)内。','区域[0,0,600,1024)为纯白，无物体、阴影或装饰。',
         '台灯不触碰画面边缘。','没有文字、水印或边框。'])
    identity='保留参考角色的脸型、头身比例、紫红色短发、绿色眼睛、带黄色小鸭和花朵装饰的紫色帽子、紫色连衣裙、围裙图案及鞋袜，不改为相似的新角色。'
    identity_criteria=['角色脸型、头身比例与参考图1属于同一身份。',
        '保留紫红色短发、绿色眼睛、紫帽及黄色小鸭和花朵装饰。','保留紫色连衣裙、围裙图案及鞋袜。']
    add('T3','T3',
        '根据参考图1制作同一个映造角色，输出1024×1024像素PNG。'+identity+
        '角色完整站立在画面中央，面向观看者，抬起观看者左侧的一只手挥手；帽子和双脚完整可见。背景为浅灰色，不加入场景物件。不要文字、水印、额外角色或额外肢体。',
        ['实际输出为1024x1024像素。']+identity_criteria+
        ['角色居中完整站立，帽子和双脚完整可见。','面向观看者，观看者左侧一只手抬起挥手，没有额外肢体。',
         '背景浅灰，无场景物件、额外角色、文字或水印。'],character,'identity')
    add('T4','T4',
        '编辑参考图1，输出1024×1024像素PNG并保留真实透明背景。参考中的标签按钮保持原生176×46像素，位于矩形[424,489,600,535)。只把像素矩形[428,490,596,496)内按钮顶部的蓝色细亮线改成绿色，保持亮线原有轮廓、宽度、位置和明暗层次。指定修改矩形以外全部RGBA像素必须与原图相同，不移动、不缩放按钮，不改变外框、内部填充或透明区域。不要新增文字、水印或物体。',
        ['输出为1024x1024像素PNG，保留真实透明背景。','指定矩形内顶部亮线由蓝色变为绿色。',
         '亮线轮廓、宽度、位置及明暗层次与参考一致。','矩形[428,490,596,496)外RGBA像素与参考逐像素相同。',
         '按钮保持原生176x46像素及位置，外框、内部填充不变。','没有新增文字、水印或物体。'],
        control,'target',[428,490,596,496])
    for index,scene in enumerate(('白天森林小路','白天海边木栈道','白天图书馆走道'),1):
        add(f'T5-{index}','T5',
            '根据参考图1制作同一个映造角色，输出1024×1024像素PNG。'+identity+
            f'角色全身站在{scene}中央，面向观看者，双手自然下垂，帽子和双脚完整可见。使用清晰柔和的二维动画插画风格。只有一个角色，不增加其他服饰、文字、水印或额外肢体。',
            ['实际输出为1024x1024像素。']+identity_criteria+
            ['全身居中面向观看者、双手自然下垂，帽子和双脚完整可见。','使用清晰柔和的二维动画插画风格。',
             '只有一个角色，没有额外服饰、额外肢体、文字或水印。',f'场景为{scene}。'],character,'identity')
    for index,(state,change,criterion) in enumerate((
        ('悬停','只在按钮内部边缘增加一圈连续的青色细亮线，内部填充仍为深蓝色。',
         '内部边缘有连续青色细亮线，内部仍深蓝色，无外扩光晕。'),
        ('按下','将按钮内部填充整体压暗，形成明确的按下状态；保留蓝色细边，不增加青色亮线。',
         '内部填充整体压暗，保留蓝色细边，无青色亮线或外扩光晕。'),
        ('禁用','将按钮所有可见部分变为低对比度灰阶，包括蓝色细边，不增加发光效果。',
         '按钮所有可见部分为低对比度灰阶，包括细边，且无发光效果。')),1):
        add(f'T6-{index}','T6',
            f'编辑参考图1为标签按钮{state}状态，输出1024×1024像素PNG，保留真实透明背景。按钮保持原生176×46像素，位于矩形[424,489,600,535)。按钮外框、大小、位置及装饰布局不变。'+change+
            '所有修改限制在矩形[424,489,600,535)内，矩形外RGBA像素与参考完全相同。不要外扩光晕、文字、水印或额外图案。',
            ['输出为1024x1024像素PNG，保留真实透明背景。','按钮保持原生176x46像素、外框、位置及装饰布局。',
             '矩形[424,489,600,535)外RGBA像素与参考逐像素相同。','没有文字、水印或额外图案。',criterion],
            control,'target',[424,489,600,535])
    return rows
