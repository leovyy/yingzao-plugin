"""Validate requested pixels locally; actual model support is decided by the service."""
import re
import math

RATIOS=('1:1','4:3','3:4','16:9','9:16','3:2','2:3','21:9','9:21')
RESOLUTIONS={'1K':1024,'2K':2048,'4K':4096}

def canonical_ratio(value):
    match=re.fullmatch(r'(\d{1,3}):(\d{1,3})',value)
    if not match or min(map(int,match.groups()))<1:raise ValueError('请选择有效画面比例。')
    a,b=map(int,match.groups());g=math.gcd(a,b)
    return f'{a//g}:{b//g}'

def ratio_for_size(size):
    size=normalize_size(size)
    if size=='auto':return '服务默认'
    w,h=map(int,size.split('x'));factor=math.gcd(w,h)
    return f'{w//factor}:{h//factor}'

def pixels_for(ratio,resolution):
    a,b=map(int,canonical_ratio(ratio).split(':'))
    edge=RESOLUTIONS.get(resolution,resolution)
    if type(edge) is not int:raise ValueError('请选择1K、2K、4K，或填写自定义像素。')
    multiple=edge//(max(a,b)*16)*16
    return normalize_size(f'{a*multiple}x{b*multiple}')

def normalize_size(value):
    if not isinstance(value,str):raise ValueError('输出尺寸需要填写宽×高，例如 2048x2048。')
    value=value.strip().lower().replace('×','x')
    if value=='auto':return value
    match=re.fullmatch(r'(\d{3,4})\s*x\s*(\d{3,4})',value)
    if not match:raise ValueError('输出尺寸请填宽x高，例如 2048x2048，或选择预设。')
    width,height=map(int,match.groups())
    if not (256<=width<=4096 and 256<=height<=4096 and width%16==height%16==0):
        raise ValueError('宽高须为 256～4096 的 16 倍数；实际支持范围以图片服务为准。')
    if width*height>16777216:raise ValueError('输出尺寸不能超过 1600 万像素。')
    return f'{width}x{height}'
