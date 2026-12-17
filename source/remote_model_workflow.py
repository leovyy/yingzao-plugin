from code_assets import code_asset
"""Explicit dedicated-3D backend, isolated from image/chat API configuration."""
import copy,json,shutil,time
from pathlib import Path
from open_source_jobs import load,write,sha,local_process,failure
from open_source_tools import digest,executable

def preflight(runner,pid):
    from model_service_settings import private_settings
    from remote_model_jobs import prepare_views
    from model_workflow import approved
    settings=private_settings(runner.store.root.parent)
    from open_source_tools import load as load_tools
    if runner.store.get(pid)['settings'].get('application_execution')!='codex_external_v1':
        executable(load_tools(runner.store.root.parent)['blender']['executable'],'Blender')
    project=runner.store.get(pid);views={}
    for asset in project['assets']:
        if asset['locked']:continue
        if not approved(project,asset):raise ValueError('专用3D服务需要绑定当前已审设计版本。')
        views[asset['id']]=prepare_views(runner.store.directory(pid),asset.get('model_views'))
    return settings,views

def run(runner,pid,aids):
    from model_service_settings import private_settings
    from model_workflow import approved,current_model,signature
    from remote_model_jobs import prepare_views,request_spec,step,download_master
    from production_engine import selected_version
    from open_source_tools import load as load_tools
    store=runner.store
    # Fail before planning/API spend when the dedicated service is missing.
    settings=private_settings(store.root.parent)
    for aid in aids:
        if not runner.guard(pid):return
        project=store.get(pid);asset=store.asset(project,aid)
        if asset['locked'] or current_model(project,asset):continue
        if not approved(project,asset):raise ValueError('当前模型设计版本未审或已更改，不会启动3D生成。')
        approval=asset['model_approval'];version=selected_version(asset)
        if sha(store.file(pid,version['file']))!=approval['sha256']:raise ValueError('当前模型参考内容已改变。')
        views=prepare_views(store.directory(pid),asset.get('model_views'));spec=request_spec(settings,views)
        key=digest(dict(approval=approval['sha256'],signature=approval['signature'],revision=project['input_revision'],request=spec))[:24]
        base=store.directory(pid)/'models'/aid/('meshy-'+key);inference=base/'master';inference.mkdir(parents=True,exist_ok=True)
        # Blender readiness is local and checked before any remote purchase.
        tools=load_tools(store.root.parent);external=project['settings'].get('application_execution')=='codex_external_v1'
        blender=None if external else executable(tools['blender']['executable'],'Blender')
        rid=store.start(pid,'modeling_remote',aid,input_revision=project['input_revision'],asset_revision=asset['revision'])
        try:
            deadline=time.monotonic()+3600
            while True:
                if not runner.guard(pid):
                    store.finish(pid,rid,error='已暂停等待；远端原任务保留，下次只查询，不重购。',extra={'remote_job':str(inference.relative_to(store.directory(pid)))})
                    return
                state=step(inference,store.directory(pid),settings,spec)
                def progress(doc):
                    row=next(r for r in doc['runs'] if r['id']==rid);row['remote_model']=dict(provider='meshy',task_id=state.get('task_id'),state=state['state'],progress=state.get('progress'),consumed_credits=state.get('consumed_credits'),job=str(inference.relative_to(store.directory(pid))))
                store.change(pid,progress);runner.notify(pid,'专用3D服务 · '+state['state']+' · '+asset['name'])
                if state['state'] in ('succeeded','completed'):break
                if state['state'] in ('failed','canceled'):raise failure('原3D任务失败或取消；不自动重购或降低精度。',outcome='rejected',code='remote_model_failed')
                if time.monotonic()>=deadline:raise failure('等待原3D任务超时；任务编号已保存，下次只查询原任务。',code='remote_model_wait_timeout')
                time.sleep(3)
            report=download_master(inference)
            if not runner.guard(pid):
                store.finish(pid,rid,error='已暂停，高精细母版已保留；不重购。',extra={'remote_job':str(inference.relative_to(store.directory(pid)))})
                return
            if external:
                from external_steps import operate
                step_id='master-'+aid+'-'+key
                target=dict(project['settings'].get('target_profile',{}),master_glb=str((inference/'master.glb').resolve()),master_sha256=report['glb_sha256'])
                operate(store,pid,'create',step_id,asset_id=aid,target_profile=target,capabilities=['model_import','model_refine','uv','materials','rig','actions','native_export'])
                store.finish(pid,rid,extra=dict(external_step=step_id,master_sha256=report['glb_sha256'],master_preserved=True))
                runner.notify(pid,'原3D母版已保全；等待Codex在归属场景精修，不重复购买。')
                continue
            handoff=base/('blender-'+digest(tools['blender'])[:12]);handoff.mkdir(exist_ok=True)
            imported=dict(mode='import_model',workspace=str(store.directory(pid).resolve()),source=str((inference/'master.glb').resolve()),source_sha256=report['glb_sha256'],destination=str(handoff.resolve()),canvas=[768,768])
            write(handoff/'input.json',imported)
            def check(folder):
                from PIL import Image
                value=load(folder/'blender-result.json')
                if not value.get('ok') or value.get('meshes',0)<1 or not (folder/'model.blend').is_file():raise ValueError('Blender未导入真实3D网格。')
                with Image.open(folder/'preview.png') as image:image.load()
            runner.notify(pid,'本地Blender导入高精细母版；母版保留，游戏派生另验。')
            local_process(handoff,[blender,'--background','--factory-startup','--disable-autoexec','--python-exit-code','1','--python',code_asset('blender_pipeline_script.py'),'--',handoff/'input.json'],imported,timeout=int(tools['blender']['timeout']),output_check=check)
            # Refer directly to immutable master rather than overwriting a prior output.
            files=dict(blend=str((handoff/'model.blend').relative_to(store.directory(pid))).replace('\\','/'),glb=str((inference/'master.glb').relative_to(store.directory(pid))).replace('\\','/'),preview=str((handoff/'preview.png').relative_to(store.directory(pid))).replace('\\','/'))
            state=load(inference/'job.json')
            model=dict(files,backend='meshy',producer='Meshy multi-image-to-3d',source_version=version['id'],signature=signature(asset),input_revision=project['input_revision'],at=time.time(),sha256={k:sha(store.file(pid,v)) for k,v in files.items()},master_report=report,external_usage=dict(provider='meshy',task_id=state['task_id'],consumed_credits=state.get('consumed_credits'),create_dispatches=state.get('create_dispatches'),poll_requests=state.get('poll_requests'),usd=None),notes=['高精细静态母版，源GLB独立保存；不是游戏可用BMD。','本地减面/UV烘焙/骨骼动画和游戏验收尚需按任务制作；本流程不自动降级或重购。','使用声明的服务模型标识；服务底层权重版本无法确认。'])
            write(store.file(pid,'model-receipts/'+rid+'.json'),model);store.finish(pid,rid,extra={'model':model},delivery_output={'kind':'model3d','output':model})
        except Exception as exc:
            current=next(r for r in store.get(pid)['runs'] if r['id']==rid)
            if current['status']=='running':runner._failure(pid,rid,exc)
            raise
    if runner.guard(pid):store.change(pid,lambda doc:doc.update(phase='review'))
