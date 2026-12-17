"""Explicit one-step API image attempts under an existing image operation."""
import copy,hashlib,re,time,uuid
from errors import ProviderError,provider_error


def failure_record(value,outcome):
    value=value or {}
    if not isinstance(value,dict) or set(value)-{'code','http_status','request_id','image_received'}:raise ValueError('失败原因字段无效。')
    status=value.get('http_status')
    if status is not None and (type(status)!=int or not 100<=status<=599):raise ValueError('HTTP状态无效。')
    request=ProviderError('',request_id=value.get('request_id')).request_id
    code=value.get('code','request_failed')
    if not isinstance(code,str) or not re.fullmatch('[a-zA-Z0-9_:-]{1,80}',code):raise ValueError('错误类别无效。')
    return dict(outcome=outcome,code=code,http_status=status,request_id=request,image_received=value.get('image_received') is True)


def configured_retry(app,pid,jid,attempt_id,reason):
    """One explicit call; unknown requests must be reconciled first."""
    from connected_quality import _job,dispatch,complete,fail
    from configured_production import configuration
    from production_budget import ProjectBudget
    from robot import Provider
    from provider_extras import edit_image
    if not isinstance(reason,str) or not reason.strip() or len(reason)>1000:raise ValueError('必须记录本次显式选择内部图片服务的原因。')
    if not isinstance(attempt_id,str) or not re.fullmatch('[A-Za-z0-9_.:-]{1,120}',attempt_id):raise ValueError('显式重试编号无效。')
    project=app.store.get(pid)
    if not any(j['id']==jid for j in project.get('connected_image_jobs',[])):
        return configured_host_retry(app,pid,jid,attempt_id,reason)
    project,parent=_job(app,pid,jid)
    child_id=uuid.uuid5(uuid.NAMESPACE_URL,'yingzao:image-attempt:'+pid+':'+jid+':'+attempt_id).hex
    old=next((j for j in project.get('connected_image_jobs',[]) if j['id']==child_id),None)
    if old:
        if old.get('route_reason')!=reason:raise ValueError('重试编号已绑定另一选择原因。')
        return dict(old,dispatch_allowed=False,reused=True)
    if parent['status'] not in ('not_sent','rejected') or parent.get('sha256') or parent.get('failure',{}).get('image_received'):
        raise ValueError('仅对已确认未提交或明确拒绝的原图片操作显式重试；未知结果及已有原返不得再次出图。')
    if app.store.execution_lease(pid):raise ValueError('原项目仍有执行者或未知结果，未派发。')
    asset=app.store.asset(project,parent['asset_id'])
    from production_optimization import generated_count
    if generated_count(project,asset)>=1+project['settings']['reworks']:raise ValueError('本件原图片额度已用完，未增加额度或派发。')
    if asset['revision']!=parent['asset_revision'] or project['input_revision']!=parent['input_revision'] or asset['current_version']!=parent['source_version_id']:raise ValueError('原图片操作输入已经变化。')
    siblings=[j for j in project.get('connected_image_jobs',[]) if j.get('operation_id')==parent['operation_id']]
    if any(j['status'] in ('prepared','dispatched','returned','unknown','completed') for j in siblings):raise ValueError('同一图片操作已有在途、未知或成功产物，未重复调用。')
    values,config=configuration(app)
    if not config.get('live_available'):raise ValueError('内部图片API未配置或不可用；未派发。')
    route=dict(backend='configured_api',model=config['models']['image'],tool='Provider.images/edits' if parent['references'] else 'Provider.images/generations',base_url=config['base_url'])
    row=copy.deepcopy(parent)
    row.update(id=child_id,attempt_id=attempt_id,retry_of=jid,status='prepared',backend='configured_api',route=route,route_reason=reason,
               tool=route['tool'],model=route['model'],created_at=time.time())
    row.pop('failure',None)
    owner='connected:'+child_id;app.store.acquire_execution(pid,owner,'host_session',sticky=True)
    try:
        def insert(doc):
            current=app.store.asset(doc,parent['asset_id'])
            if doc['input_revision']!=parent['input_revision'] or current['revision']!=parent['asset_revision']:raise ValueError('输入在重试准备期间变化。')
            if any(j['id']==child_id for j in doc.get('connected_image_jobs',[])):raise ValueError('重试已登记，不重复派发。')
            doc.setdefault('connected_image_jobs',[]).append(row)
        app.store.change(pid,insert)
        receipt=dispatch(app,pid,child_id)
        if not receipt['dispatch_allowed']:return receipt
        provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
        refs=[app.store.file(pid,ref['file']).read_bytes() for ref in row['references']]
        if refs:data,usage=edit_image(provider,row['prompt'],row['size'],refs[0],reference_images=refs[1:])
        else:data,usage=provider.image(row['prompt'],row['size'])
        path=app.store.file(pid,'connected-output/'+child_id+'.png');path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        sha=hashlib.sha256(data).hexdigest();ProjectBudget(app.store,pid).finish(child_id,usage)
        app.store.change(pid,lambda doc:next(j for j in doc['connected_image_jobs'] if j['id']==child_id).update(status='returned',usage=usage,original_file='connected-output/'+child_id+'.png',sha256=sha))
        return dict(complete(app,pid,child_id,str(path),sha),operation_id=parent['operation_id'],attempt_id=attempt_id,route=route)
    except Exception as exc:
        job=next((j for j in app.store.get(pid).get('connected_image_jobs',[]) if j['id']==child_id),None)
        if job and job['status']=='dispatched':
            error=provider_error(exc,stage='image');fail(app,pid,child_id,error.outcome,{k:v for k,v in error.as_dict().items() if k in ('code','http_status','request_id')})
        raise
    finally:
        job=next((j for j in app.store.get(pid).get('connected_image_jobs',[]) if j['id']==child_id),{})
        if job.get('status')!='unknown':app.store.release_execution(pid,owner,force=True)


def configured_host_retry(app,pid,jid,attempt_id,reason):
    """Retry exactly the sealed host image step, including design-only images."""
    from pathlib import Path
    from execution_backend import HostJobBroker
    from configured_production import configuration
    from production_budget import ProjectBudget
    from production_engine import thumbnail
    from production_optimization import generated_count
    from robot import Provider
    from provider_extras import edit_image
    from region_edit import png_image
    broker=HostJobBroker(app.root);parent=broker.get(jid);project=app.store.get(pid)
    if parent['project_id']!=pid or parent['kind']!='image':raise ValueError('必须选择本项目原图片操作。')
    key=uuid.uuid5(uuid.NAMESPACE_URL,'yingzao:host-image-attempt:'+pid+':'+jid+':'+attempt_id).hex
    previous=next((a for a in project.get('image_api_attempts',[]) if a['id']==key),None)
    if previous:
        if previous['reason']!=reason:raise ValueError('重试编号已绑定另一原因。')
        return dict(previous,reused=True,dispatch_allowed=False)
    if parent['status']!='failed' or parent.get('failure',{}).get('outcome') not in ('not_sent','rejected') or parent.get('result') or parent.get('failure',{}).get('image_received'):
        raise ValueError('原宿主图片请求未确认拒绝或未发送；未知结果和已有原返不能重发。')
    if app.store.execution_lease(pid) or any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in project['runs']):
        raise ValueError('原执行尚未结束或结果待核对，未派发。')
    binding=parent['payload'].get('binding',{});aid=binding.get('asset_id');asset=app.store.asset(project,aid) if aid else None
    if binding.get('input_revision')!=project['input_revision'] or (asset and (binding.get('asset_revision')!=asset['revision'] or binding.get('version_id')!=asset.get('current_version'))):
        raise ValueError('原图片操作输入或版本已变化。')
    if not asset and binding.get('design_version_id')!=project.get('design_version'):raise ValueError('原整体图片版本已变化。')
    if any(a['operation_id']==jid and a['status'] in ('prepared','dispatched','returned','unknown','completed') for a in project.get('image_api_attempts',[])):
        raise ValueError('此操作已有在途、未知或已保存尝试，未重复派发。')
    if asset and generated_count(project,asset)>=1+project['settings']['reworks']:raise ValueError('原图片额度已用完。')
    values,config=configuration(app)
    if not config.get('live_available'):raise ValueError('内部图片API未配置；未派发。')
    refs=[]
    for image in parent['payload'].get('images',[]):
        path=Path(image['path']).resolve(strict=True)
        if not path.is_relative_to(broker.root/'images'):raise ValueError('原宿主参考路径无效。')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=image['sha256']:raise ValueError('原宿主参考字节变化。')
        refs.append(data)
    route=dict(backend='configured_api',model=config['models']['image'],tool='Provider.images/edits' if refs else 'Provider.images/generations',base_url=config['base_url'])
    row=dict(id=key,operation_id=jid,attempt_id=attempt_id,retry_of=jid,reason=reason,route=route,
        input_revision=project['input_revision'],asset_id=aid,status='prepared',original_failure=copy.deepcopy(parent['failure']),created_at=time.time())
    owner='image-api:'+key;budget=ProjectBudget(app.store,pid);rid=None
    app.store.acquire_execution(pid,owner,'configured_api',sticky=True)
    try:
        with app.store.execution_scope(owner):
            app.store.change(pid,lambda doc:doc.setdefault('image_api_attempts',[]).append(copy.deepcopy(row)))
            rid=app.store.start(pid,'explicit_image_retry',aid,input_revision=project['input_revision'],asset_revision=asset['revision'] if asset else None)
            reservation=budget.reserve(owner,'image',config.get('image_reserve'))
            if not reservation['dispatch_allowed']:raise ValueError('原尝试已有额度记录，不重复派发。')
            app.store.change(pid,lambda doc:next(a for a in doc['image_api_attempts'] if a['id']==key).update(status='dispatched'))
            provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY',''))
            payload=parent['payload']
            data,usage=(edit_image(provider,payload['prompt'],payload['size'],refs[0],reference_images=refs[1:]) if refs else provider.image(payload['prompt'],payload['size']))
            relative='image-attempts/'+key+'.png';path=app.store.file(pid,relative);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            sha=hashlib.sha256(data).hexdigest();budget.finish(owner,usage)
            app.store.change(pid,lambda doc:next(a for a in doc['image_api_attempts'] if a['id']==key).update(status='returned',file=relative,sha256=sha,usage=usage))
            size=list(png_image(data).size)
            app.store.finish(pid,rid,version=dict(file=relative,sha256=sha,pixel_size=size,thumbnail=thumbnail(app.store,pid,relative),demo=False,
                provenance=dict(route,operation_id=jid,attempt_id=attempt_id,retry_of=jid,reason=reason,reference_sha256=[i['sha256'] for i in payload.get('images',[])])))
            app.store.change(pid,lambda doc:next(a for a in doc['image_api_attempts'] if a['id']==key).update(status='completed'))
            return dict(row,status='completed',file=relative,sha256=sha,model_calls=1)
    except Exception as exc:
        latest=next((a for a in app.store.get(pid).get('image_api_attempts',[]) if a['id']==key),None)
        if latest:
            error=provider_error(exc,stage='image');status=error.outcome if latest['status']=='dispatched' else latest['status'] if latest['status']=='returned' else 'not_sent'
            if latest['status']=='dispatched':budget.fail(owner,error.outcome)
            app.store.change(pid,lambda doc:next(a for a in doc['image_api_attempts'] if a['id']==key).update(status=status,failure=error.as_dict()))
            if rid and next(r for r in app.store.get(pid)['runs'] if r['id']==rid)['status']=='running':
                app.store.finish(pid,rid,error='显式图片尝试未完成，请核对保存记录。',uncertain=status=='unknown')
        raise
    finally:
        last=next((a for a in app.store.get(pid).get('image_api_attempts',[]) if a['id']==key),{})
        if last.get('status')!='unknown':app.store.release_execution(pid,owner,force=True)
