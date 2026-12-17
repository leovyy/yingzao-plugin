"""Build the actual display-size review view from the registered native image."""
import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps


def _pixels(row):
    source = row['files'][0]
    width, height = row.get('target_profile', {}).get('display_size', [])
    if not (1 <= width <= 4096 and 1 <= height <= 4096):
        raise ValueError('显示审查尺寸超出范围。')
    with Image.open(source['file']) as picture:
        fitted = ImageOps.contain(picture.convert('RGBA'), (width, height), Image.Resampling.LANCZOS)
    view = Image.new('RGBA', (width, height))
    view.paste(fitted, ((width-fitted.width)//2, (height-fitted.height)//2))
    return view


def preview(directory, row):
    native = row['files'][0]['sha256']
    width, height = row['target_profile']['display_size']
    path = Path(directory) / 'external' / 'display-evidence' / f'{native}-{width}x{height}.png'
    buffer = io.BytesIO()
    _pixels(row).save(buffer, 'PNG')
    data = buffer.getvalue()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        try:
            with path.open('xb') as image:
                image.write(data)
        except FileExistsError:
            pass
    result = dict(file=str(path.resolve()), sha256=hashlib.sha256(data).hexdigest())
    if hashlib.sha256(path.read_bytes()).hexdigest() != result['sha256']:
        raise ValueError('显示尺寸证据与当前候选像素不符。')
    return result


def validate_preview(directory, row, view):
    if not row.get('target_profile', {}).get('workflow_binding') or not row['target_profile'].get('display_size'):
        return None
    native = row['files'][0]['sha256']
    width, height = row['target_profile']['display_size']
    path = Path(directory) / 'external' / 'display-evidence' / f'{native}-{width}x{height}.png'
    if not path.is_file() or path.is_symlink() or Path(view.get('file', '')).resolve() != path.resolve():
        return None
    return expected if (expected := preview(directory, row))['sha256'] == view.get('sha256') else None

