"""Bounded reference-image input, independent of any desktop UI."""
from pathlib import Path
import io
def read_png(path, maximum=5 * 1024 * 1024):
    p = Path(path)
    if p.stat().st_size > maximum:
        raise ValueError('PNG 文件不得超过 5 MiB。')
    data = p.read_bytes()
    if len(data) < 24 or not data.startswith(b'\x89PNG\r\n\x1a\n') or data[12:16] != b'IHDR':
        raise ValueError('请选择有效 PNG 图像。')
    w, h = int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')
    if not 0 < w <= 8192 or not 0 < h <= 8192 or w*h > 40000000:
        raise ValueError('PNG 尺寸过大。')
    return data
