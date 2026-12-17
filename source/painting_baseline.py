"""Versioned drawing guidance shared by image planning and execution."""
from functools import lru_cache
import hashlib
from pathlib import Path


VERSION = 'yingzao-painting-baseline-1'
HEADING = '通用生图绘画基线（适用项）'


@lru_cache(maxsize=1)
def _guide():
    return Path(__file__).with_name('workflow_guides').joinpath('image', 'PAINTING_BASELINE.md').read_bytes()


def metadata():
    return dict(version=VERSION, sha256=hashlib.sha256(_guide()).hexdigest())


def planning_guide():
    return dict(metadata(), instructions=_guide().decode('utf-8'))


def apply(prompt, *, editing=False):
    """Append a compact model-facing brief before recording execution input."""
    if '\n\n' + HEADING + '\n' in prompt:
        return prompt
    priority = '以用户指定画风、内容和参考用途为准，仅应用与本图有关的步骤。'
    if editing:
        direction = ('沿目标图的介质、明暗和主光处理指定区域。按形体、受光、边缘与笔触修整，'
                     '使材质和颗粒与相邻像素衔接。保护未修改区域、准确文字及透明边界。')
    else:
        direction = ('先定缩略构图、大形与留白，再定动作、透视或平面关系。将明中暗、主光和投影落实到具体位置；'
                     '按指定介质组织边缘、色层、材质笔触和细节密度。'
                     '水彩保留纸白与湿干边，水墨区分浓淡枯润，像素画守住原生网格和像素簇；'
                     '厚涂先塑造体块，赛璐珞先定线权、闭合色块与阴影形，其他媒介沿其实际工艺。'
                     '把清晰细节集中在焦点，检查整图、原尺寸局部与使用尺寸的辨识度。')
    return f'{prompt}\n\n{HEADING}\n{priority}{direction}'
