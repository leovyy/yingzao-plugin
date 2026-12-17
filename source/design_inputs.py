"""Explicit initial/final design inputs, independent of paid execution.

Importing files creates choices only. A human must select a candidate and its
stage. Original bytes and every prior design version remain available.
"""
import copy
import hashlib
import io
import itertools
import os
from pathlib import Path
import time
import uuid
import warnings

from PIL import Image, ImageOps

IMAGE_EXTENSIONS = frozenset(('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif'))
MAX_IMPORT_FILES = 48
MAX_PROJECT_CANDIDATES = 64
MAX_FOLDER_ENTRIES = 1000
MAX_SOURCE_BYTES = 40 * 1024 * 1024
MAX_PNG_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 24_000_000


def _notice(path, reason, **extra):
    return dict(path=str(path), reason=reason, **extra)


def _reparse(path):
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def _collect(paths, report):
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    if not isinstance(paths, (list, tuple)) or not paths or len(paths) > MAX_IMPORT_FILES:
        raise ValueError('每批请选择1～48个图片或文件夹入口。')
    found = []
    seen = set()
    def add(path):
        if path.suffix.lower() not in IMAGE_EXTENSIONS:
            report['skipped'].append(_notice(path, '不是支持的位图格式。'))
            return
        key = os.path.normcase(str(path.resolve()))
        if key in seen:
            report['duplicates'].append(_notice(path, '本批已包含此文件。', candidate_id=None))
            return
        seen.add(key)
        if len(found) >= MAX_IMPORT_FILES:
            report['skipped'].append(_notice(path, '每批最多导入48张图片，请分批导入。'))
            return
        found.append(path)
    for value in paths:
        try:
            if not isinstance(value, (str, os.PathLike)):
                raise ValueError('路径须为图片或文件夹。')
            path = Path(value).expanduser()
            if _reparse(path):
                report['skipped'].append(_notice(path, '不自动展开符号链接或目录联接，请选择实际图片目录。'))
            elif path.is_dir():
                entries = list(itertools.islice(path.iterdir(), MAX_FOLDER_ENTRIES + 1))
                if len(entries) > MAX_FOLDER_ENTRIES:
                    entries.pop()
                    report['skipped'].append(_notice(path, '文件夹本层扫描达到1000项上限，请拆分目录后导入。'))
                for child in sorted(entries, key=lambda item: item.name.casefold()):
                    if _reparse(child):
                        report['skipped'].append(_notice(child, '不自动展开符号链接或目录联接。'))
                    elif child.is_file():
                        add(child)
                    elif child.is_dir():
                        report['skipped'].append(_notice(child, '仅导入文件夹本层图片，未递归子目录。'))
            elif path.is_file():
                add(path)
            else:
                report['errors'].append(_notice(path, '图片或文件夹不存在。'))
        except (OSError, TypeError, ValueError) as exc:
            report['errors'].append(_notice(value, str(exc)))
    report['scanned_files'] = len(found)
    return found


def _decode(path):
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError('设计原图超过40 MiB，请先明确裁分；未自动缩放。')
    original = path.read_bytes()
    if len(original) > MAX_SOURCE_BYTES:
        raise ValueError('设计原图超过40 MiB，请先明确裁分。')
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(original)) as source:
            if getattr(source, 'n_frames', 1) != 1:
                raise ValueError('多帧图片不能自动选择某一帧，请另存需要的单张设计图。')
            if source.width * source.height > MAX_PIXELS or max(source.size) > 8192:
                raise ValueError('设计图须不超过2400万像素且边长不超过8192；未自动缩放。')
            image = ImageOps.exif_transpose(source).convert('RGBA')
    output = io.BytesIO()
    # Keep the original file separately. Only the execution copy is normalized
    # to PNG; orientation is honored and pixel dimensions are never resized.
    image.save(output, format='PNG')
    data = output.getvalue()
    if len(data) > MAX_PNG_BYTES:
        raise ValueError('归一PNG超过5 MiB参考图限制，请先明确压缩或裁分；未自动缩放。')
    return original, data, image


def _write(store, pid, relative, data):
    target = store.file(pid, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as stream:
        stream.write(data)


def import_design_images(store, pid, paths):
    """Import bounded file/folder choices; never choose a final automatically.

    All report collections are lists. ``added`` contains candidate rows;
    duplicates/skipped/errors contain ``path`` and ``reason`` fields. Folders
    are scanned only at their immediate level and never recursively.
    """
    store.get(pid)
    report = {'added': [], 'duplicates': [], 'skipped': [], 'errors': [],
              'scanned_files': 0, 'import_limit': MAX_IMPORT_FILES,
              'project_limit': MAX_PROJECT_CANDIDATES, 'recursive': False}
    for path in _collect(paths, report):
        try:
            original, data, image = _decode(path)
            sha = hashlib.sha256(data).hexdigest()
            candidates = store.get(pid).get('design_inputs', [])
            prior = next((row for row in candidates if row['sha256'] == sha), None)
            if prior:
                report['duplicates'].append(_notice(path, '相同像素的设计候选已存在。', candidate_id=prior['id']))
                continue
            if len(candidates) >= MAX_PROJECT_CANDIDATES:
                report['skipped'].append(_notice(path, '项目最多保留64张设计候选，请另建项目；已有候选未删除。'))
                continue
            ident = uuid.uuid4().hex
            original_file = 'design-inputs/originals/' + ident + path.suffix.lower()
            relative = 'design-inputs/images/' + ident + '.png'
            thumb_file = 'design-inputs/previews/' + ident + '.png'
            thumb = image.copy()
            thumb.thumbnail((240, 160))
            preview = io.BytesIO()
            thumb.save(preview, format='PNG')
            _write(store, pid, original_file, original)
            _write(store, pid, relative, data)
            _write(store, pid, thumb_file, preview.getvalue())
            candidate = {'id': ident, 'name': path.name[:180], 'file': relative,
                'thumbnail': thumb_file, 'sha256': sha, 'bytes': len(data),
                'pixel_size': list(image.size), 'original_file': original_file,
                'original_sha256': hashlib.sha256(original).hexdigest(),
                'original_bytes': len(original), 'imported_at': time.time(),
                'source': 'human_import', 'demo': False}
            def add(doc):
                rows = doc.setdefault('design_inputs', [])
                existing = next((row for row in rows if row['sha256'] == sha), None)
                if existing:
                    report['duplicates'].append(_notice(path, '相同像素的设计候选已存在。', candidate_id=existing['id']))
                elif len(rows) >= MAX_PROJECT_CANDIDATES:
                    report['skipped'].append(_notice(path, '项目设计候选已达到64张上限。'))
                else:
                    rows.append(copy.deepcopy(candidate))
                    report['added'].append(copy.deepcopy(candidate))
                    store.event(doc, '已保存设计候选：' + candidate['name'] + '；尚未选择初稿或终稿，不调用模型。')
            store.change(pid, add)
        except (OSError, ValueError, TypeError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            report['errors'].append(_notice(path, str(exc)))
    return report


def _checked(store, project, candidate):
    for key, sha_key, bytes_key in (('file', 'sha256', 'bytes'),
                                    ('original_file', 'original_sha256', 'original_bytes')):
        path = store.file(project['id'], candidate[key])
        try:
            if path.stat().st_size != candidate[bytes_key]:
                raise ValueError('设计候选或保留原文件被外部修改，请重新导入。')
            with path.open('rb') as stream:
                checksum = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    checksum.update(chunk)
                if checksum.hexdigest() != candidate[sha_key]:
                    raise ValueError('设计候选或保留原文件被外部修改，请重新导入。')
        except OSError as exc:
            raise ValueError('设计候选或保留原文件缺失，请重新导入。') from exc
    return copy.deepcopy(candidate)


def get_design_input(store, project):
    selected = project.get('design_input')
    if not selected:
        return None
    if selected.get('stage') not in ('initial', 'final'):
        raise ValueError('设计输入阶段无效，请重新选择初稿或终稿。')
    candidate = next((row for row in project.get('design_inputs', [])
        if row['id'] == selected.get('candidate_id')), None)
    if candidate is None:
        raise ValueError('已选设计候选不存在，请重新选择。')
    result = _checked(store, project, candidate)
    result.update(candidate_id=result['id'], stage=selected['stage'],
        source_file=result['file'], source_sha256=result['sha256'], size=result['pixel_size'],
        design_version_id=selected.get('design_version_id'))
    return result


def _invalidate(store, doc, message):
    doc['input_revision'] += 1
    doc['style_revision'] = doc.get('style_revision', 0) + 1
    if any(run['status'] == 'running' for run in doc['runs']):
        doc['pause_requested'] = True
    for asset in doc['assets']:
        if not asset['locked']:
            asset.update(revision=asset['revision'] + 1, state='draft')
    store.event(doc, message)


def set_design_input(store, pid, candidate_id, stage='initial'):
    if stage not in ('initial', 'final'):
        raise ValueError('请明确选择初稿或终稿；导入多图不会自动选终稿。')
    def apply(doc):
        candidate = next((row for row in doc.get('design_inputs', []) if row['id'] == candidate_id), None)
        if candidate is None:
            raise ValueError('设计候选不存在，请先导入并选择。')
        candidate = _checked(store, doc, candidate)
        previous = doc.get('design_input')
        if previous and previous['candidate_id'] == candidate_id and previous['stage'] == stage:
            return
        if previous:
            doc.setdefault('design_input_history', []).append(dict(copy.deepcopy(previous), replaced_at=time.time()))
        selected = {'candidate_id': candidate_id, 'stage': stage, 'selected_at': time.time(),
            'source_sha256': candidate['sha256'], 'actor': 'human'}
        prior_version = doc.get('design_version')
        doc['design_version'] = None
        if stage == 'final':
            version = {'id': uuid.uuid4().hex, 'file': candidate['file'], 'thumbnail': candidate['thumbnail'],
                'sha256': candidate['sha256'], 'pixel_size': candidate['pixel_size'],
                'source': 'external_final', 'design_input_id': candidate_id,
                'demo': False, 'stale': False, 'at': time.time(), 'parent_version': prior_version,
                'selection_actor': 'human', 'advisory_only': True}
            doc['design_versions'].append(version)
            doc['design_version'] = version['id']
            selected['design_version_id'] = version['id']
        doc['design_input'] = selected
        _invalidate(store, doc, '已明确选择设计' + ('初稿，后续以此为底图优化。' if stage == 'initial' else '终稿，跳过整体设计生图；未批准任何单件素材。'))
    return store.change(pid, apply)


def clear_design_input(store, pid):
    def clear(doc):
        previous = doc.get('design_input')
        if not previous:
            return
        doc.setdefault('design_input_history', []).append(dict(copy.deepcopy(previous), replaced_at=time.time()))
        doc['design_input'] = None
        doc['design_version'] = None
        _invalidate(store, doc, '已取消设计输入，恢复原生产流程；所有候选、原文件和设计历史保留。')
    return store.change(pid, clear)
