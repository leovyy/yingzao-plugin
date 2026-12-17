"""A project-owned immutable original-pixel edit scope shared by both backends.

Models return a full canvas. Only this module's deterministic composite makes
the promise that every outside RGBA pixel is retained from the selected base.
"""
import copy
import hashlib
import json
import time

from region_edit import composite, instruction, png_image, validate_selection


def _fingerprint(scope):
    value={key:scope[key] for key in ('source_file','source_sha256','source_id','selection')}
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _idle(store, project, asset):
    if asset['locked']:
        raise ValueError('素材已锁定，请先显式解锁，再设置局部修改。')
    if any(row['status']=='running' or row['status']=='uncertain' and not row.get('resolved') for row in project['runs']):
        raise ValueError('请先结束当前步骤并核对未知结果，再更改修改选区。')
    lease=store.execution_lease(project['id'])
    owner=getattr(store._execution_local,'owner',None)
    if lease and (lease['status']!='active' or lease['owner']!=owner):
        raise ValueError('此项目仍有执行者持有租约，请先暂停并核对执行，再设置选区。')


def get_region_edit(store, project, asset):
    scope=asset.get('region_edit')
    if not scope:
        return None
    if not isinstance(scope,dict) or scope.get('schema')!=1:
        raise ValueError('局部修改记录无效，请重新圈选。')
    data=store.file(project['id'],scope['source_file']).read_bytes()
    digest=hashlib.sha256(data).hexdigest()
    if digest!=scope['source_sha256'] or scope.get('fingerprint')!=_fingerprint(scope):
        raise ValueError('局部修改底图或选区记录已变化，请重新导入并圈选；未调用模型。')
    validate_selection(scope['selection'],png_image(data).size)
    return copy.deepcopy(scope)


def set_region_edit(store,pid,aid,selection,source_version_id=None,attachment_id=None):
    """Bind to an explicit existing version/target attachment, never a moving base."""
    project=store.get(pid);asset=store.asset(project,aid)
    _idle(store,project,asset)
    from model_workflow import wants_model
    if wants_model(project):
        raise ValueError('局部图片修改不能用于当前3D模型交付，请先明确图片任务。')
    if source_version_id and attachment_id:
        raise ValueError('局部修改只能选择一张底图。')
    if attachment_id:
        source=next((row for row in project['attachments'] if row['id']==attachment_id),None)
        if not source or source['role']!='target':
            raise ValueError('请显式选择用途为“待修改底图”的项目图片。')
        kind='attachment'
    else:
        ident=source_version_id or asset.get('current_version')
        source=next((row for row in asset['versions'] if row['id']==ident),None)
        if not source or source.get('demo') or source.get('stale'):
            raise ValueError('请先选择有效的真实PNG版本作为局部修改底图。')
        if source_version_id and asset.get('current_version')!=source_version_id:
            raise ValueError('圈选期间当前版本已变化，请重新选择底图。')
        kind='version'
    data=store.file(pid,source['file']).read_bytes()
    if len(data)>5*1024*1024:
        raise ValueError('局部修改底图超过当前编辑接口5 MiB参考限制，请先显式压缩后重新导入；不会自动缩放。')
    image=png_image(data)
    clean=validate_selection(selection,image.size)
    digest=hashlib.sha256(data).hexdigest()
    if source.get('sha256') and source['sha256']!=digest:
        raise ValueError('底图被外部修改，请重新导入后圈选。')
    scope={'schema':1,'source_kind':kind,'source_id':source['id'],'source_file':source['file'],
           'source_sha256':digest,'selection':clean,'created_at':time.time()}
    scope['fingerprint']=_fingerprint(scope)
    def apply(doc):
        current=store.asset(doc,aid);_idle(store,doc,current)
        if current['revision']!=asset['revision'] or current.get('current_version')!=asset.get('current_version'):
            raise ValueError('圈选期间素材已更新，请重新选择底图。')
        if current.get('region_edit',{}).get('fingerprint')==scope['fingerprint']:
            return
        if current.get('region_edit'):
            current.setdefault('region_edit_history',[]).append(copy.deepcopy(current['region_edit']))
        current['region_edit']=copy.deepcopy(scope)
        current['revision']+=1;current['state']='draft'
        if current.get('human_approval'):
            current.setdefault('human_approval_history',[]).append(current.pop('human_approval'))
        current.pop('delivery_deviation_acceptance',None)
        store.event(doc,current['name']+'：已固定原图像素选区；生成后只合成选区内，原图和历史审稿保留。')
    return store.change(pid,apply)


def clear_region_edit(store,pid,aid):
    def clear(doc):
        asset=store.asset(doc,aid);_idle(store,doc,asset)
        if asset.get('region_edit'):
            asset.setdefault('region_edit_history',[]).append(asset.pop('region_edit'))
            asset['revision']+=1;asset['state']='draft'
            asset.pop('delivery_deviation_acceptance',None)
            store.event(doc,asset['name']+'：已清除修改选区，后续生成不再承诺选区外像素保留。')
    return store.change(pid,clear)


def review_scope(store,project,asset):
    scope=get_region_edit(store,project,asset)
    if not scope:
        return None
    return instruction(scope['selection']),scope['fingerprint'],store.file(project['id'],scope['source_file']).read_bytes()


def outside_preserved(store,project,asset,data):
    scope=get_region_edit(store,project,asset)
    if not scope:
        return None
    before=png_image(store.file(project['id'],scope['source_file']).read_bytes())
    after=png_image(data)
    if before.size!=after.size:
        return False
    left,top,right,bottom=scope['selection']['box'];width,height=before.size
    return all(before.crop(box).tobytes()==after.crop(box).tobytes() for box in
               ((0,0,width,top),(0,bottom,width,height),(0,top,left,bottom),(right,top,width,bottom)))


def materialize_region(store,pid,scope,data,raw_relative):
    """Retain the paid full return before any fallible pixel/size checks."""
    target=store.file(pid,raw_relative);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and target.read_bytes()!=data:
        raise ValueError('局部修改原始回执已存在且不同，未覆盖原返回。')
    target.write_bytes(data)
    base=store.file(pid,scope['source_file']).read_bytes()
    if hashlib.sha256(base).hexdigest()!=scope['source_sha256']:
        raise ValueError('局部修改底图被外部修改，原始返回已保留；未合成或重试。')
    output=composite(base,data,scope['selection'])
    return output,{'region_edit':copy.deepcopy(scope),'region_raw_file':raw_relative,
                   'region_raw_sha256':hashlib.sha256(data).hexdigest(),
                   'edit_method':'local_scope_composite','outside_pixels_preserved':True}
