from code_assets import code_asset
"""Native-size, non-generative restoration. Never replaces a design or its slices."""
import json
import os
from pathlib import Path
import shutil
import sys
import time
from contextlib import contextmanager
from PIL import Image
from open_source_jobs import sha, write, local_process
from open_source_tools import digest

BACKEND = 'opencv-native-conservative-v1'


@contextmanager
def job_guard(folder):
    """Cross-process lock releases on exit; a second caller never starts another worker."""
    stream = (folder/'dispatch.lock').open('a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            if stream.tell() == 0:stream.write(b'0');stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        raise ValueError('同一原图清晰化正在处理，未重复派发。') from None
    try:
        yield
    finally:
        stream.close()


def parameters(protected_boxes=None):
    boxes = protected_boxes or []
    if not isinstance(boxes, list) or len(boxes) > 300:
        raise ValueError('保护范围数量无效。')
    return dict(backend=BACKEND, sigma=.7, amount=.32, maximum_delta=8,
                protected_boxes=boxes)


def restore_pixels(image, config):
    import cv2
    import numpy as np
    if config != parameters(config.get('protected_boxes')):
        raise ValueError('清晰化参数与当前固定版本不符。')
    original = np.array(image.convert('RGBA'))
    h, w = original.shape[:2]
    rgb = original[:, :, :3].astype(np.float32)
    # Only local contrast changes; no neural synthesis, geometry, resizing, or OCR redraw.
    blurred = cv2.GaussianBlur(rgb, (0, 0), config['sigma'])
    delta = np.clip(np.rint((rgb-blurred)*config['amount']),
                    -config['maximum_delta'], config['maximum_delta'])
    output = original.copy()
    changed = np.clip(rgb+delta, 0, 255).astype(np.uint8)
    # Keep semitransparent/transparent RGB as well as all original alpha values.
    valid = original[:, :, 3] == 255
    # Avoid changing opaque pixels whose filter neighborhood contains transparency.
    valid = cv2.erode(valid.astype(np.uint8), np.ones((7, 7), np.uint8)) != 0
    output[:, :, :3][valid] = changed[valid]
    for box in config['protected_boxes']:
        if (not isinstance(box, list) or len(box) != 4 or
            any(type(v) is not int for v in box)):
            raise ValueError('保护范围须为整数 x,y,w,h。')
        x, y, bw, bh = box
        if min(x, y) < 0 or min(bw, bh) < 1 or x+bw > w or y+bh > h:
            raise ValueError('保护范围超出原设计图。')
        output[y:y+bh, x:x+bw] = original[y:y+bh, x:x+bw]
    changed_pixels = int(np.any(output != original, axis=2).sum())
    return Image.fromarray(output), dict(changed_pixels=changed_pixels,
        maximum_channel_delta=int(np.abs(output.astype(np.int16)-original.astype(np.int16)).max()),
        alpha_exact=bool(np.array_equal(output[:, :, 3], original[:, :, 3])),
        canvas_exact=True, geometry_operations=0, semantic_review_required=True,
        opencv_version=cv2.__version__)


def worker(folder):
    folder = Path(folder).resolve(strict=True)
    request = json.loads((folder/'request.json').read_text(encoding='utf-8'))
    source = folder/'input.png'
    if source.is_symlink() or sha(source) != request['source_sha256']:
        raise ValueError('清晰化输入指纹不符。')
    started = time.perf_counter()
    with Image.open(source) as image:
        image.load()
        if list(image.size) != request['canvas'] or image.width*image.height > 40_000_000:
            raise ValueError('原生画布不符或过大。')
        output, metrics = restore_pixels(image, request['parameters'])
    temp = folder/'candidate.tmp.png'
    output.save(temp, optimize=True)
    temp.replace(folder/'candidate.png')
    write(folder/'receipt.json', dict(schema=1, request=request,
        candidate_sha256=sha(folder/'candidate.png'), metrics=metrics,
        processing_seconds=time.perf_counter()-started, model_calls=0,
        source_preserved=True, adopted=False,
        source_url='https://github.com/opencv/opencv', license='Apache-2.0'))
    return 0


def validate_output(folder):
    folder = Path(folder)
    receipt = json.loads((folder/'receipt.json').read_text(encoding='utf-8'))
    request = json.loads((folder/'request.json').read_text(encoding='utf-8'))
    if receipt['request'] != request or sha(folder/'input.png') != request['source_sha256']:
        raise ValueError('清晰化原图或凭据变化。')
    if sha(folder/'candidate.png') != receipt['candidate_sha256']:
        raise ValueError('清晰化候选指纹变化。')
    import numpy as np
    with Image.open(folder/'input.png') as source, Image.open(folder/'candidate.png') as output:
        a, b = np.array(source.convert('RGBA')), np.array(output.convert('RGBA'))
        if list(output.size) != request['canvas'] or a.shape != b.shape or not np.array_equal(a[:, :, 3], b[:, :, 3]):
            raise ValueError('清晰化改变了原生尺寸或透明通道。')
        if int(np.abs(a.astype(np.int16)-b.astype(np.int16)).max()) > request['parameters']['maximum_delta']:
            raise ValueError('清晰化超过保守变化上限。')
        for x, y, w, h in request['parameters']['protected_boxes']:
            if not np.array_equal(a[y:y+h, x:x+w], b[y:y+h, x:x+w]):
                raise ValueError('清晰化改变了保护范围。')
    return receipt


def submit(data_root, source_path, source_sha256, protected_boxes=None):
    source = Path(source_path).resolve(strict=True)
    if sha(source) != source_sha256:
        raise ValueError('设计原图指纹变化。')
    with Image.open(source) as image:
        image.load()
        if image.format != 'PNG' or image.width*image.height > 40_000_000:
            raise ValueError('需要40百万像素以内的单帧PNG。')
        canvas = list(image.size)
    request = dict(source_sha256=source_sha256, canvas=canvas,
                   parameters=parameters(protected_boxes))
    folder = Path(data_root)/'restoration'/digest(request)
    folder.mkdir(parents=True, exist_ok=True)
    with job_guard(folder):
        return _dispatch(folder, source, request)


def _dispatch(folder, source, request):
    if not (folder/'request.json').exists():
        shutil.copy2(source, folder/'input.png')
        write(folder/'request.json', request)
    elif json.loads((folder/'request.json').read_text(encoding='utf-8')) != request:
        raise ValueError('已保存的清晰化输入变化，未重复执行。')
    if getattr(sys, 'frozen', False):
        argv = [sys.executable, '--image-restoration-job', str(folder)]
    else:
        argv = [sys.executable, str(code_asset('launcher.py')),
                '--image-restoration-job', str(folder)]
    env = dict(os.environ)
    for name in ('PYTHONHOME', 'PYTHONPATH', '_MEIPASS2'):
        env.pop(name, None)
    state = local_process(folder, argv, request, timeout=120, env=env,
                          output_check=validate_output)
    receipt = validate_output(folder)
    return dict(directory=str(folder), candidate=str(folder/'candidate.png'),
                receipt=receipt, state=state['state'], model_calls=0)
