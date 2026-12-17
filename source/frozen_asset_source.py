"""Explicit immutable source selections; freezing never means review approval."""
import hashlib
import re
import time


def verify(store, project, asset):
    binding=asset.get('frozen_source')
    if binding is None:return None
    if (not isinstance(binding,dict) or binding.get('schema')!=1 or
            not re.fullmatch('[a-f0-9]{64}',str(binding.get('sha256','')))):
        raise ValueError('冻结素材来源约束无效，未重新生图。')
    version=next((v for v in asset['versions'] if v['id']==binding.get('source_version')),None)
    if (not version or version.get('demo') or version.get('stale') or
            version.get('sha256')!=binding['sha256'] or asset.get('current_version')!=version['id']):
        raise ValueError('冻结素材版本或指纹不匹配，须核对原来源；未重新生图。')
    path=store.file(project['id'],version['file'])
    try:actual=hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:raise ValueError('冻结素材原文件缺失；未用新图替代。') from exc
    if actual!=binding['sha256']:raise ValueError('冻结素材原文件已变化；未用新图替代。')
    return version


def bind(store,pid,aid,source_version,sha256,*,reason):
    """Select only a saved version, recording an explicit retention instruction."""
    if not isinstance(reason,str) or not reason.strip():raise ValueError('冻结素材需要明确保留原因。')
    def change(doc):
        asset=store.asset(doc,aid)
        if any(r['status'] in ('running','uncertain') and not r.get('resolved') for r in doc['runs']):
            raise ValueError('先核对进行中或未知请求，不能改变其来源绑定。')
        asset['current_version']=source_version
        asset['frozen_source']=dict(schema=1,source_version=source_version,sha256=sha256,reason=reason,at=time.time())
        verify(store,doc,asset)
        asset['state']='review'
        store.event(doc,'保留已选素材原版本：'+asset['name']+'；不代表审查通过。')
    return store.change(pid,change)


def release(store,pid,aid,*,source_version,sha256,reason):
    if not isinstance(reason,str) or not reason.strip():raise ValueError('解除冻结需要明确修改原因。')
    def change(doc):
        asset=store.asset(doc,aid);binding=asset.get('frozen_source')
        if not binding or binding.get('source_version')!=source_version or binding.get('sha256')!=sha256:raise ValueError('冻结来源已变化，请先核对。')
        if any(r['status'] in ('running','uncertain') and not r.get('resolved') for r in doc['runs']):raise ValueError('请先核对在途或未知请求。')
        asset.setdefault('frozen_source_history',[]).append(dict(binding,released_at=time.time(),release_reason=reason))
        asset.pop('frozen_source');store.event(doc,'已明确解除素材来源冻结：'+asset['name']+'；未调用模型。')
    return store.change(pid,change)
