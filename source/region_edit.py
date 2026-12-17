"""Explicit local editing scope. Never resize provider pixels or alter outside pixels."""
import io
from PIL import Image


def png_image(data):
    if not isinstance(data,bytes) or len(data)>24*1024*1024 or not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('局部修改需要不超过24 MiB的PNG原图。')
    with Image.open(io.BytesIO(data)) as image:
        if image.width*image.height>40000000:raise ValueError('图片像素过大。')
        image.load();return image.convert('RGBA')


def validate_selection(selection,size):
    if not isinstance(selection,dict) or set(selection)!={'box','size'} or selection.get('size')!=list(size):
        raise ValueError('修改选区与当前图片不一致，请重新圈选。')
    box=selection.get('box')
    if not isinstance(box,list) or len(box)!=4 or any(type(n)!=int for n in box):raise ValueError('修改选区坐标无效。')
    a,b,c,d=box
    if not 0<=a<c<=size[0] or not 0<=b<d<=size[1] or c-a<4 or d-b<4:raise ValueError('选区至少4×4像素，且必须位于原图内。')
    return {'box':list(box),'size':list(size)}


def instruction(selection):
    a,b,c,d=selection['box'];w,h=selection['size']
    return (f'LOCAL EDIT: The base image is {w}x{h}. Change only the original-pixel rectangle '
            f'left={a}, top={b}, right={c}, bottom={d}. Keep all composition, camera and object positions '
            'unchanged. Return the full canvas at exactly the base image dimensions. '
            'The application will retain only this rectangle and restore every outside pixel from the base. '
            'Keep the transition continuous at the rectangle edges; do not move or rescale the canvas.')


def composite(base_data,candidate_data,selection):
    base=png_image(base_data);selection=validate_selection(selection,base.size);candidate=png_image(candidate_data)
    if candidate.size!=base.size:
        raise ValueError('服务返回尺寸与原图不一致，局部修改未合成；已保留服务原始返回，不会自动重试或缩放。')
    box=tuple(selection['box']);base.paste(candidate.crop(box),box[:2])
    output=io.BytesIO();base.save(output,'PNG');return output.getvalue()
