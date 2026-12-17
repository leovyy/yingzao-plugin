"""Explicit, non-destructive fit for a complete design canvas."""
import copy
import hashlib
import time
import uuid

from PIL import Image, ImageOps


def fit_canvas(store, pid, asset_id, *, automatic=False):
    from delivery_validation import selected_version
    project = store.get(pid)
    asset = store.asset(project, asset_id)
    raw = selected_version(asset)
    if not raw or raw.get('demo') or raw.get('stale') or asset['locked'] or asset.get('region_edit'):
        return
    if asset.get('fit_policy') != 'contain':
        from creation_workflows import resolve
        if not (automatic and resolve(project)['kind']=='posters' and asset['kind']=='illustration'
                and not asset['transparent'] and asset.get('delivery_size','auto')!='auto'):
            return
    if asset.get('layout_binding') or raw.get('source') in ('region_composite', 'delivery_contain'):
        return
    expected = tuple(map(int, asset['delivery_size'].split('x')))
    source = store.file(pid, raw['file'])
    if not raw.get('sha256') or hashlib.sha256(source.read_bytes()).hexdigest()!=raw['sha256']:
        raise ValueError('原图文件已改变，请重新导入后检查。')
    with Image.open(source) as original:
        if original.size == expected:
            return
        original_size = original.size
        if automatic and asset.get('fit_policy') != 'contain':
            w,h=original_size;tw,th=expected
            if abs(w*th-h*tw) > max(w*th,h*tw)*0.01 or original.convert('RGBA').getchannel('A').getextrema()[0]!=255:
                return
        image = ImageOps.contain(original.convert('RGBA'), expected, method=Image.Resampling.LANCZOS)
    offset = tuple((target - actual) // 2 for target, actual in zip(expected, image.size))
    canvas = Image.new('RGB', expected, (22, 24, 27))
    canvas.paste(image, offset, image.getchannel('A'))
    new_id = uuid.uuid4().hex
    relative = 'design-processed/' + new_id + '.png'
    target = store.file(pid, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as out:
        canvas.save(out, format='PNG')
    version = dict(copy.deepcopy(raw), id=new_id, file=relative, thumbnail=relative,
                   at=time.time(), source='delivery_contain', parent_version=raw['id'],
                   sha256=hashlib.sha256(target.read_bytes()).hexdigest(), pixel_size=list(expected),
                   visual_reviews=[], previous_visual_reviews=raw.get('visual_reviews', []), review_pending=True,
                   delivery_fit={'source_size':list(original_size), 'fitted_size':list(image.size),'automatic':automatic,
                                 'target_size':list(expected), 'offset':list(offset), 'original_preserved':True})
    version.pop('human_review',None)
    version['issues']=['已等比适配交付尺寸，原图保留。请人工复检适配后的版本。']

    def publish(doc):
        current = store.asset(doc, asset_id)
        if (doc['input_revision'] != project['input_revision'] or current['revision'] != asset['revision']
                or current['current_version'] != raw['id'] or current['locked']):
            raise ValueError('等比适配时输入已更新；保留两份文件，未覆盖当前候选。')
        current['versions'].append(version)
        current.update(current_version=new_id, state='review')
        store.event(doc, '已另存指定尺寸的等比适配图，原返完整保留；适配版待复核。')

    return store.change(pid, publish)
