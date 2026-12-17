"""Fixed layout metadata and native texture delivery, separate from style.

The preset's new-design canvas is not an imported page's canvas. Runtime
viewport behavior and actual editor import remain separate acceptance layers.
This module never writes a game layout or packages its original artwork.
"""
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import time
import uuid

from PIL import Image, ImageOps

PRESET_ID = 'mu_zhujiemian'
CATALOG_FILE = Path(__file__).with_name('presets') / 'layout_presets.json'


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(',', ':')).encode()).hexdigest()


def _size(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2 or any(type(n) is not int or not 1 <= n <= 8192 for n in value):
        raise ValueError('布局原生像素尺寸无效。')
    return list(value)


def _canvas(value):
    if not isinstance(value, dict):
        raise ValueError('布局画布缺失。')
    return _size([value.get('width'), value.get('height')])


def _relative(value):
    if not isinstance(value, str) or not value or '\\' in value or ':' in value:
        raise ValueError('布局资源必须使用公开的仓库相对路径。')
    if Path(value).is_absolute() or any(part in ('.', '..') for part in Path(value).parts):
        raise ValueError('布局资源相对路径无效。')
    return value


def get_preset(preset_id=PRESET_ID):
    try:
        value = json.loads(CATALOG_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError('布局预设尚未准备完成，请先核对实际工程画布。') from exc
    preset = next((row for row in value.get('presets', []) if row.get('id') == preset_id), None)
    if preset is None:
        raise ValueError('布局预设不存在。')
    preset = copy.deepcopy(preset)
    _canvas(preset['default_canvas'])
    preset['canvas'] = copy.deepcopy(preset['default_canvas'])
    slots = []
    ids = set()
    for page in preset['pages']:
        _canvas(page['canvas'])
        for row in page['source_files']:
            _relative(row['path'])
        for raw in page.get('slots', []):
            row = copy.deepcopy(raw)
            if row['slot_id'] in ids or not row['slot_id'].startswith(page['page_id'] + '/'):
                raise ValueError('布局槽位编号重复或与页面不符。')
            ids.add(row['slot_id'])
            _size(row['native_pixel_size'])
            _relative(row['resource_id'])
            for field in ('local_rect', 'control_rect_design', 'image_draw_rect_design'):
                rect = row[field]
                if len(rect) != 4 or any(type(n) not in (int, float) or not math.isfinite(n) for n in rect) or min(rect[2:]) <= 0:
                    raise ValueError('布局槽位几何无效。')
            row.update(page_id=page['page_id'], page_name=page['name'],
                canvas=copy.deepcopy(page['canvas']), source_files=copy.deepcopy(page['source_files']))
            slots.append(row)
    declared_groups = {group['resource_id']: group['slot_ids'] for group in preset.get('texture_groups', [])}
    groups = {}
    for row in slots:
        groups.setdefault(row['resource_id'], []).append(row)
    for row in slots:
        members = groups[row['resource_id']]
        shared_ids = [item['slot_id'] for item in members]
        if row['resource_id'] in declared_groups and set(declared_groups[row['resource_id']]) != set(shared_ids):
            raise ValueError('共享资源槽位清单与实际页面不一致。')
        source_files = {}
        for member in members:
            if member['native_pixel_size'] != row['native_pixel_size'] or member['source_sha256'] != row['source_sha256']:
                raise ValueError('同一共享资源的原生像素或来源哈希不一致。')
            for source in member['source_files']:
                prior = source_files.get(source['path'])
                if prior and prior['sha256'] != source['sha256']:
                    raise ValueError('共享页面的布局文件来源哈希冲突。')
                source_files[source['path']] = source
        row['shared_source_files'] = [copy.deepcopy(source_files[key]) for key in sorted(source_files)]
        row['shared_slot_ids'] = shared_ids
        row['shared_by_slots'] = len(row['shared_slot_ids'])
        row['kind'] = 'texture'
        row['label'] = (row['page_name'] + ' / ' + row['node_id'] + ' / ' + row['field'] +
            ' · 原图' + '×'.join(map(str, row['native_pixel_size'])) +
            (' · 共用' + str(row['shared_by_slots']) + '处' if row['shared_by_slots'] > 1 else ''))
    preset['slots'] = slots
    preset['catalog_digest'] = _digest({key: val for key, val in preset.items() if key != 'catalog_digest'})
    return preset


def _canvas_slot(preset, page=None):
    canvas = page['canvas'] if page else preset['default_canvas']
    return {'slot_id': page['page_id'] + '/__canvas__/design' if page else '__default_canvas__',
        'kind': 'canvas_reference', 'page_id': page['page_id'] if page else None,
        'page_name': page['name'] if page else '新设计默认画布', 'canvas': copy.deepcopy(canvas),
        'native_pixel_size': _canvas(canvas), 'source_files': copy.deepcopy(page['source_files']) if page else [],
        'shared_slot_ids': [], 'shared_by_slots': 0,
        'label': ('现有页参考：' + page['name'] if page else '新设计默认画布') +
            ' · ' + '×'.join(map(str, _canvas(canvas))) + '（整页仅参考，不代替功能控件）'}


def list_slots(preset_id=PRESET_ID, scope_page=None, include_canvas=True):
    preset = get_preset(preset_id)
    if scope_page is not None and not any(row['page_id'] == scope_page for row in preset['pages']):
        raise ValueError('布局页面不存在。')
    rows = [row for row in preset['slots'] if scope_page is None or row['page_id'] == scope_page]
    if include_canvas:
        rows = [_canvas_slot(preset)] + [_canvas_slot(preset, page) for page in preset['pages']
            if scope_page is None or page['page_id'] == scope_page] + rows
    return copy.deepcopy(rows)


def _active(project):
    config = project.get('layout_preset')
    if not isinstance(config, dict) or not config.get('enabled'):
        return None, None
    preset = get_preset(config['preset_id'])
    if config.get('catalog_digest') != preset['catalog_digest']:
        raise ValueError('布局预设版本已变化，请明确重新选择并绑定；不会静默迁移原位资源。')
    return preset, config


def _invalidate(store, doc, message, aid=None):
    doc['input_revision'] += 1
    doc['style_revision'] = doc.get('style_revision', 0) + 1
    if any(row['status'] == 'running' for row in doc['runs']):
        doc['pause_requested'] = True
    for asset in doc['assets']:
        if not asset['locked'] and (aid is None or asset['id'] == aid):
            asset.update(revision=asset['revision'] + 1,
                state='review' if asset.get('current_version') else 'draft')
    store.event(doc, message)


def set_preset(store, pid, enabled, preset_id=PRESET_ID, scope_page=None, design_fit_policy='none'):
    if type(enabled) is not bool or design_fit_policy not in ('none', 'contain'):
        raise ValueError('布局预设开关或适配策略无效。')
    preset = get_preset(preset_id)
    list_slots(preset_id, scope_page, False)
    clean = {'enabled': enabled, 'preset_id': preset_id, 'catalog_digest': preset['catalog_digest'],
        'scope_page': scope_page, 'canvas_page': None, 'design_fit_policy': design_fit_policy}
    def apply(doc):
        previous = doc.get('layout_preset')
        if previous and previous.get('preset_id') == preset_id:
            clean['canvas_page'] = previous.get('canvas_page')
        if previous == clean:
            return
        if previous:
            doc.setdefault('layout_preset_history', []).append(dict(copy.deepcopy(previous), replaced_at=time.time()))
        doc['layout_preset'] = copy.deepcopy(clean)
        _invalidate(store, doc, '布局预设已' + ('启用' if enabled else '停用') +
            '；新设计默认画布与现有页面原位资源分开，未绑定素材不声称原位合格。')
    return store.change(pid, apply)


def bind_canvas(store, pid, page_id=None):
    project = store.get(pid)
    preset, config = _active(project)
    if preset is None:
        raise ValueError('请先启用布局预设。')
    if page_id is not None and not any(page['page_id'] == page_id for page in preset['pages']):
        raise ValueError('保存的布局页面不存在。')
    def apply(doc):
        if doc['layout_preset'].get('canvas_page') == page_id:
            return
        doc['layout_preset']['canvas_page'] = page_id
        _invalidate(store, doc, '已明确选择' + ('现有保存页的设计参考画布，不缩放原布局。' if page_id else '新设计默认画布；未改变原页面坐标。'))
    return store.change(pid, apply)


def _make_binding(preset, slot, fit_policy):
    return {'schema': 1, 'preset_id': preset['id'], 'catalog_digest': preset['catalog_digest'],
        'slot_id': slot['slot_id'], 'fit_policy': fit_policy, 'slot': copy.deepcopy(slot),
        'target_size': copy.deepcopy(slot['native_pixel_size'])}


def bind_asset(store, pid, aid, slot_id, fit_policy='none'):
    if fit_policy not in ('none', 'contain'):
        raise ValueError('请选择不适配或明确的等比contain适配。')
    project = store.get(pid)
    preset, config = _active(project)
    if preset is None:
        raise ValueError('请先启用布局预设。')
    slot = next((row for row in list_slots(preset['id'], config.get('scope_page')) if row['slot_id'] == slot_id), None)
    if slot is None:
        raise ValueError('请选择当前页面范围内的明确槽位。')
    if slot['kind'] == 'texture' and slot['uv_normalized'] != [0, 0, 1, 1]:
        raise ValueError('此槽位使用局部图集UV，须单独定义图集补丁；不能当独立贴图替换。')
    binding = _make_binding(preset, slot, fit_policy)
    def apply(doc):
        row = store.asset(doc, aid)
        if row['locked']:
            raise ValueError('请先解锁素材，再明确绑定布局槽位。')
        target_size = 'x'.join(map(str, binding['target_size']))
        if row.get('layout_binding') == binding and row.get('delivery_size') == target_size:
            return
        if row.get('layout_binding'):
            row.setdefault('layout_binding_history', []).append(copy.deepcopy(row['layout_binding']))
        row['layout_binding'] = copy.deepcopy(binding)
        row['delivery_size'] = target_size
        _invalidate(store, doc, '已绑定' + slot['label'] + '；生成尺寸另按服务能力，交付须保留原生像素。', aid)
    return store.change(pid, apply)


def get_binding(project, asset=None):
    preset, config = _active(project)
    if preset is None:
        return None
    if asset is None:
        page = next((row for row in preset['pages'] if row['page_id'] == config.get('canvas_page')), None)
        if config.get('canvas_page') and page is None:
            raise ValueError('绑定的参考画布页面已不存在。')
        return _make_binding(preset, _canvas_slot(preset, page), config.get('design_fit_policy', 'none'))
    binding = asset.get('layout_binding')
    if not binding:
        return None
    if binding.get('fit_policy') not in ('none', 'contain'):
        raise ValueError('素材布局适配策略无效，请重新明确绑定。')
    slot = next((row for row in list_slots(preset['id'], config.get('scope_page')) if row['slot_id'] == binding.get('slot_id')), None)
    if not slot or binding != _make_binding(preset, slot, binding.get('fit_policy')):
        raise ValueError('素材布局绑定已变化或过期，请重新明确绑定；不能沿用旧位置结论。')
    return copy.deepcopy(binding)


def generation_guidance(project, asset=None):
    preset, _ = _active(project)
    if preset is None:
        return ''
    binding = get_binding(project, asset)
    if binding is None:
        raise ValueError('已启用原位布局契约，请先为此素材明确绑定槽位；未调用模型。')
    slot = binding['slot']
    target = 'x'.join(map(str, binding['target_size']))
    common = ('奇迹MU界面设计方向：以给定参考为准，材质、形状和细节服务小尺度辨识；不要烘焙动态文字或伪造交互。'
        '\n交付原生PNG像素：' + target + '。不得把控件显示宽高当成贴图像素；原图保留，尺寸不符不自动合格。')
    if slot['kind'] == 'canvas_reference':
        return common + '\n这是整体设计参考画布，不代替功能控件；新设计默认画布与明确导入的保存页画布分开，不自动缩放或重排旧布局。'
    return (common + '\n固定槽位：' + slot['slot_id'] + '\n设计坐标与绘制约束（参考数据，不得重排）：' + json.dumps(
        {key: slot.get(key) for key in ('canvas', 'local_rect', 'control_rect_design', 'image_draw_rect_design',
            'parent', 'anchor', 'image_mode', 'uv_normalized', 'nine_slice')}, ensure_ascii=False) +
        '\n资源替换会影响这些共用槽位：' + '；'.join(slot['shared_slot_ids']) +
        '\n仅保持纹理的原生画布与既定九宫格边界；不得改变源布局、锚点或坐标。运行时viewport缩放另行验收。')


def _selected(project, asset=None, version=None):
    if version is not None:
        return version
    if asset is not None:
        return next((row for row in asset['versions'] if row['id'] == asset.get('current_version')), None)
    return next((row for row in project['design_versions'] if row['id'] == project.get('design_version')), None)


def _check(key, ok, expected, actual, message=''):
    return {'check_id': key, 'status': 'satisfied' if ok else 'not_satisfied',
        'expected': expected, 'actual': actual, 'message': message, 'overridable': False}


def technical_checks(store, project, asset=None, version=None):
    if not project.get('layout_preset', {}).get('enabled'):
        return []
    try:
        binding = get_binding(project, asset)
    except ValueError as exc:
        return [_check('layout_binding_integrity', False, 'current exact catalog binding', None, str(exc))]
    if binding is None:
        return [_check('layout_slot_binding', False, 'explicit slot', None, '素材尚未绑定槽位，不能声称原位交付合格。')]
    checks = [_check('layout_binding_integrity', True, binding['catalog_digest'], binding['catalog_digest'])]
    version = _selected(project, asset, version)
    # A project may produce individual assets without an overall design image.
    # An existing design must satisfy its exact canvas, but an absent optional
    # design is not invented as a required delivery item.
    if asset is None and version is None:
        return []
    if not version or version.get('demo'):
        return checks + [_check('layout_real_png', False, 'real PNG', None, '还没有真实PNG交付版本。')]
    try:
        data = store.file(project['id'], version['file']).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if version.get('sha256') and sha != version['sha256']:
            raise ValueError('交付文件被外部修改。')
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            actual = list(image.size)
            format_name = image.format
        checks.extend([_check('layout_real_png', format_name == 'PNG', 'PNG', format_name),
            _check('layout_native_pixels', actual == binding['target_size'], binding['target_size'], actual,
                '必须符合原生贴图/明确画布像素，未把控件显示矩形当尺寸，也未静默缩放。')])
    except (OSError, ValueError, TypeError) as exc:
        checks.append(_check('layout_file_integrity', False, 'readable unchanged image', None, str(exc)))
    return checks


def enforce_binding(store, pid, aid=None):
    project = store.get(pid)
    asset = store.asset(project, aid) if aid else None
    binding = get_binding(project, asset)
    version = _selected(project, asset)
    checks = technical_checks(store, project, asset, version)
    result = {'changed': False, 'version': copy.deepcopy(version), 'checks': checks,
        'status': 'satisfied' if all(row['status'] == 'satisfied' for row in checks) else 'not_satisfied'}
    if not binding or not version or result['status'] == 'satisfied' or binding['fit_policy'] != 'contain':
        return result
    if (asset and asset['locked']) or any(row['check_id'] != 'layout_native_pixels' and row['status'] != 'satisfied' for row in checks):
        return result
    data = store.file(pid, version['file']).read_bytes()
    with Image.open(io.BytesIO(data)) as original:
        image = ImageOps.exif_transpose(original).convert('RGBA')
    source_size = list(image.size)
    fitted = ImageOps.contain(image, tuple(binding['target_size']), method=Image.Resampling.LANCZOS)
    output = Image.new('RGBA', tuple(binding['target_size']), (0, 0, 0, 0))
    offset = [(output.width - fitted.width) // 2, (output.height - fitted.height) // 2]
    output.alpha_composite(fitted, tuple(offset))
    stream = io.BytesIO()
    output.save(stream, format='PNG')
    encoded = stream.getvalue()
    relative = 'layout-processed/' + uuid.uuid4().hex + '.png'
    target = store.file(pid, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as saved:
        saved.write(encoded)
    changed = copy.deepcopy(version)
    changed.update(id=uuid.uuid4().hex, file=relative, thumbnail=relative, at=time.time(),
        source='layout_contain', parent_version=version['id'], sha256=hashlib.sha256(encoded).hexdigest(),
        pixel_size=binding['target_size'], visual_reviews=[], previous_visual_reviews=version.get('visual_reviews', []),
        review_pending=True, processed=bool(version.get('processed')), issues=[], layout_processing={'operation': 'explicit_contain',
            'source_file': version['file'], 'source_sha256': hashlib.sha256(data).hexdigest(),
            'source_pixel_size': source_size, 'target_pixel_size': binding['target_size'],
            'fitted_pixel_size': list(fitted.size), 'offset': offset, 'resampling': 'LANCZOS',
            'binding_digest': _digest(binding), 'original_preserved': True})
    def publish(doc):
        current_asset = store.asset(doc, aid) if aid else None
        selected = _selected(doc, current_asset)
        if (doc['input_revision'] != project['input_revision'] or not selected or selected['id'] != version['id'] or
                (current_asset and (current_asset['locked'] or current_asset['revision'] != asset['revision']))):
            raise ValueError('布局适配时输入或候选已变化，处理文件已保留但未覆盖选择。')
        versions = current_asset['versions'] if current_asset else doc['design_versions']
        versions.append(copy.deepcopy(changed))
        if current_asset:
            current_asset.update(current_version=changed['id'], revision=current_asset['revision'] + 1, state='review')
        else:
            doc['design_version'] = changed['id']
        store.event(doc, '已按明确contain策略另存原生尺寸版本；原图保留，最终内容需重新复核，不修改源布局。')
    current = store.change(pid, publish)
    updated_asset = store.asset(current, aid) if aid else None
    final_checks = technical_checks(store, current, updated_asset)
    return {'changed': True, 'version': copy.deepcopy(changed),
        'checks': final_checks, 'status': 'satisfied' if all(row['status'] == 'satisfied' for row in final_checks) else 'not_satisfied'}


def manifest(store, project):
    preset, config = _active(project)
    if preset is None:
        return None
    rows = []
    for asset in project['assets']:
        binding = get_binding(project, asset)
        version = _selected(project, asset)
        rows.append({'asset_id': asset['id'], 'version_id': version['id'] if version else None,
            'binding': binding, 'checks': technical_checks(store, project, asset, version),
            'artifact_sha256': version.get('sha256') if version else None})
    groups = {}
    for row in rows:
        if row['binding'] and row['binding']['slot']['kind'] == 'texture':
            groups.setdefault(row['binding']['slot']['resource_id'], []).append(row)
    conflicts = [{'resource_id': resource, 'asset_ids': [row['asset_id'] for row in members],
        'reason': '同一原资源对应多份不同或未完成交付；必须明确统一版本，不能覆盖共用槽位。'}
        for resource, members in groups.items()
        if len(members) > 1 and (any(not row['artifact_sha256'] for row in members)
            or len({row['artifact_sha256'] for row in members}) > 1)]
    return {'schema': 1, 'preset_id': preset['id'], 'catalog_digest': preset['catalog_digest'],
        'default_canvas': copy.deepcopy(preset['default_canvas']),
        'design_binding': get_binding(project), 'design_checks': technical_checks(store, project),
        'design_present': bool(project.get('design_version')),
        'assets': rows, 'shared_resource_conflicts': conflicts,
        'source_layout_files_written': False, 'source_artwork_included': False,
        'geometry_evidence': 'immutable catalog metadata; no source layout is rewritten',
        'runtime_acceptance': 'not_established_by_manifest',
        'runtime_note': '保存页设计坐标与新设计默认画布不同；桌面UniformAnchored/移动分支及真实编辑器导入须另外验收。'}
