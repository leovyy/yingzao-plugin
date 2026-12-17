"""Project-local editable compositions for the workflow canvas."""
import hashlib
import io
import math
import re
import time
import uuid

from PIL import Image, ImageOps

WORK = re.compile(r'[a-z][a-z0-9_-]{0,23}')
SHA = re.compile(r'[a-f0-9]{64}')
LIMIT = 24 * 1024 * 1024


def work_item(store, project_id, work_id):
    if not WORK.fullmatch(work_id):
        raise ValueError('作品编号无效。')
    project = store.get(project_id)
    item = next((item for item in project.get('work_plan', {}).get('deliverables', []) if item['id'] == work_id), None)
    if not item:
        raise ValueError('作品不在当前工作流内。')
    return project, item


def asset_path(store, project_id, project, work_id, source, ident):
    if source == 'local' and SHA.fullmatch(ident):
        path = store.file(project_id, f'manual-canvas/{work_id}/{ident}.png')
    elif source == 'candidate':
        step = project.get('external_steps', {}).get(ident)
        if not step or step.get('status') != 'returned' or step.get('target_profile', {}).get('deliverable_id') != work_id:
            raise ValueError('候选图不属于当前作品。')
        record = next((entry for entry in step.get('files', []) if entry.get('format') in ('png', 'jpeg', 'jpg', 'webp')), None)
        if not record:
            raise ValueError('候选步骤没有图片。')
        from pathlib import Path
        candidate = Path(record['file']).resolve()
        relative = candidate.relative_to(store.directory(project_id).resolve()).as_posix()
        path = store.file(project_id, relative)
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
            raise ValueError('候选素材文件已经变化。')
    elif source == 'export' and SHA.fullmatch(ident):
        exports = project.get('manual_canvas_exports', {}).get(work_id, {})
        if not any(record['sha256'] == ident for record in exports.values()):
            raise ValueError('作品没有此导出文件。')
        path = store.file(project_id, f'manual-canvas/{work_id}/exports/{ident}.png')
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() != ident:
            raise ValueError('合成导出文件已经变化。')
    else:
        raise ValueError('图层素材编号无效。')
    if not path.is_file():
        raise ValueError('图层素材不存在。')
    return path


def import_image(store, project_id, work_id, data):
    work_item(store, project_id, work_id)
    if not 0 < len(data) <= LIMIT:
        raise ValueError('图层图片必须在 24 MiB 以内。')
    result = io.BytesIO()
    with Image.open(io.BytesIO(data)) as source:
        if source.format not in ('PNG', 'JPEG', 'WEBP') or source.width * source.height > 32_000_000:
            raise ValueError('可导入 PNG、JPEG、WebP，最多 3200 万像素。')
        image = ImageOps.exif_transpose(source).convert('RGBA')
        image.save(result, format='PNG')
    pixels = result.getvalue()
    ident = hashlib.sha256(pixels).hexdigest()
    path = store.file(project_id, f'manual-canvas/{work_id}/{ident}.png')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        temporary = path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
        try:
            temporary.write_bytes(pixels)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return dict(source='local', asset=ident, width=image.width, height=image.height)


def read(store, project_id, work_id):
    project, item = work_item(store, project_id, work_id)
    draft = project.get('manual_compositions', {}).get(work_id, dict(revision=0, canvas=item['canvas'], layers=[]))
    versions = project.get('manual_canvas_exports', {}).get(work_id, {})
    return dict(draft, canvas=item['canvas'], needs_save=draft['canvas']!=item['canvas'],
                exports=sorted((dict(v) for v in versions.values()), key=lambda v: v['revision'], reverse=True))


def save(store, project_id, work_id, value):
    project, item = work_item(store, project_id, work_id)
    if set(value) != {'revision', 'layers'} or type(value['revision']) is not int:
        raise ValueError('合成版本无效。')
    layers = value['layers']
    if not isinstance(layers, list) or len(layers) > 32:
        raise ValueError('每个作品最多 32 个图层。')
    common = {'name', 'x', 'y', 'opacity', 'visible', 'locked', 'type'}
    for layer in layers:
        if not isinstance(layer, dict) or layer.get('type') not in ('image', 'text'):
            raise ValueError('图层类型无效。')
        image = layer['type'] == 'image'
        keys = {'source', 'asset', 'width', 'height'} if image else {'text', 'size', 'color', 'align', 'font'}
        if set(layer) != common | keys or not isinstance(layer['name'], str) or len(layer['name']) > 96:
            raise ValueError('图层字段无效。')
        numeric = {'x':(-16384,16384), 'y':(-16384,16384), 'opacity':(0,1)}
        numeric.update({'width':(1,16384), 'height':(1,16384)} if image else {'size':(6,512)})
        for key,(minimum,maximum) in numeric.items():
            n = layer[key]
            if type(n) not in (float, int) or not math.isfinite(n) or not minimum <= n <= maximum:
                raise ValueError('图层数值超出范围。')
        if any(type(layer.get(key)) is not bool for key in ('visible','locked')):
            raise ValueError('图层状态无效。')
        if image:
            if layer.get('source') not in ('local','candidate') or not isinstance(layer.get('asset'), str):
                raise ValueError('图层素材无效。')
            asset_path(store, project_id, project, work_id, layer['source'], layer['asset'])
        elif (not isinstance(layer['text'], str) or len(layer['text']) > 600
                or not isinstance(layer['color'], str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', layer['color'])
                or layer['align'] not in ('left','center','right') or layer['font'] not in ('song','sans','kai')):
            raise ValueError('文字图层参数无效。')

    record = dict(revision=value['revision']+1, canvas=item['canvas'], layers=layers)

    def commit(current):
        compositions = current.setdefault('manual_compositions', {})
        if compositions.get(work_id, {}).get('revision',0) != value['revision']:
            raise ValueError('草稿已在另一窗口更新，请重新打开后继续编辑。')
        current_item = next((row for row in current.get('work_plan', {}).get('deliverables', []) if row['id'] == work_id), None)
        if not current_item or current_item['canvas'] != item['canvas']:
            raise ValueError('工作流画布尺寸已变化，请重新打开。')
        compositions[work_id] = record

    store.change(project_id, commit)
    return record


def export(store, project_id, work_id, revision, data):
    project, item = work_item(store, project_id, work_id)
    draft = project.get('manual_compositions', {}).get(work_id)
    if not draft or revision != draft['revision'] or draft['canvas'] != item['canvas']:
        raise ValueError('请保存当前合成草稿后再导出。')
    if not 0 < len(data) <= LIMIT:
        raise ValueError('PNG 必须在 24 MiB 以内。')
    with Image.open(io.BytesIO(data)) as picture:
        if picture.format != 'PNG' or list(picture.size) != draft['canvas'] or picture.n_frames != 1:
            raise ValueError('导出必须是草稿画布尺寸的单帧 PNG。')
        picture.verify()
    ident = hashlib.sha256(data).hexdigest()
    path = store.file(project_id, f'manual-canvas/{work_id}/exports/{ident}.png')

    def commit(doc):
        current = doc.get('manual_compositions', {}).get(work_id)
        planned = next((row for row in doc.get('work_plan', {}).get('deliverables', [])
                        if row['id'] == work_id), None)
        if current != draft or not planned or planned['canvas'] != draft['canvas']:
            raise ValueError('草稿或画布已更新，请重新打开后导出。')
        versions = doc.setdefault('manual_canvas_exports', {}).setdefault(work_id, {})
        previous = versions.get(str(revision))
        if previous and previous['sha256'] != ident:
            raise ValueError('同一草稿版本已有不同的 PNG，保存新草稿版本后再导出。')
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
            try:
                temporary.write_bytes(data)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        record = dict(revision=revision, sha256=ident, canvas=draft['canvas'], layers=draft['layers'],
                      created_at=time.time(), model_calls=0)
        versions.setdefault(str(revision), record)

    updated = store.change(project_id, commit)
    return updated['manual_canvas_exports'][work_id][str(revision)]



def node_states(project, work_id):
    draft = project.get('manual_compositions', {}).get(work_id, {})
    item = next((row for row in project.get('work_plan', {}).get('deliverables', []) if row['id']==work_id), None)
    revision = draft.get('revision', 0) if item and draft.get('canvas')==item['canvas'] else 0
    versions = project.get('manual_canvas_exports', {}).get(work_id, {})
    export = versions.get(str(revision))
    if export and export['canvas'] != draft['canvas']:
        export = None
    layers=draft.get('layers', [])
    candidates=sorted({layer['asset'] for layer in layers
                       if layer['type']=='image' and layer['source']=='candidate'})
    return {
        'canvas_inputs': dict(status='completed' if revision else 'awaiting_canvas',
                              revision=revision, layer_count=len(layers), candidate_steps=candidates),
        'canvas_compose': dict(status='completed' if revision else 'awaiting_canvas', revision=revision),
        'canvas_export': dict(status='completed' if export else 'awaiting_canvas', revision=revision,
                              output_sha256=export['sha256'] if export else None),
    }
