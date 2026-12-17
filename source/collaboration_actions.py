"""Convenience actions over the existing production harness, slicing and editor."""
import hashlib
import json
from pathlib import Path
import re
from open_source_jobs import sha,write,validate_png
from cutgen_workflow import CutgenSession
from workflow_visual import record


def session(bridge,ident):
    if not isinstance(ident,str) or not re.fullmatch('[a-f0-9]{64}',ident):raise ValueError('切图会话编号无效。')
    folder=bridge.data_root/'slicing'/ident
    if not (folder/'session.sqlite3').is_file():raise ValueError('切图会话不存在。')
    return CutgenSession(folder)


def import_selected_image(bridge,path,sha256):
    """Explicit, hashed user-selected PNG; no directory scan or model call."""
    source=Path(path).resolve(strict=True)
    if not source.is_file() or source.stat().st_size>24*1024*1024 or sha(source)!=sha256.lower():raise ValueError('所选原图不存在、过大或指纹改变。')
    data=validate_png(source.read_bytes());target=bridge.inbox/('selected-'+sha256.lower()+'.png')
    if target.exists() and sha(target)!=sha256.lower():raise ValueError('已导入原图变化。')
    if not target.exists():temporary=target.with_suffix('.tmp');temporary.write_bytes(data);temporary.replace(target)
    return dict(path=str(target),sha256=sha(target),model_calls=0,original_bytes_preserved=True)


def slice_design(bridge,source_path,regions):
    source=bridge._source(source_path);ident=sha(source);cut=CutgenSession(bridge.data_root/'slicing'/ident,source)
    with cut.edit_scope('保存整套切图清单'):
        cut.set_regions(regions);doc=cut.make_candidates()
    comparison=cut.reconstruction()
    result=dict(session_id=ident,source_size=doc['source_size'],regions=doc['regions'],comparison=comparison,
        generation_requests=cut.generation_requests(),model_calls=0,accepted=False)
    record(bridge.data_root,'slice_design','needs_review','切出 '+str(len(doc['regions']))+' 件候选；透明与缺失内容按件检查',evidence={'source':str(cut.folder/'source.png'),'result':str(cut.folder/'reconstructed.png'),'difference':str(cut.folder/'difference.png')})
    return result


def apply_repair(bridge,session_id,asset_id,image_path,mask_path=None,provenance=None):
    cut=session(bridge,session_id);source=bridge._source(image_path);mask=None
    if mask_path:
        path=bridge._source(mask_path);mask=path.read_bytes()
    state=cut.apply_generated(asset_id,source,mask=mask,provenance=provenance,expected_sha256=sha(source));result=cut.reconstruction()
    record(bridge.data_root,'apply_cutgen_repair','needs_review','补图已合入候选，框外保护像素保留；待回贴检查',evidence={'source':str(cut.folder/'source.png'),'result':str(cut.folder/next(r for r in state['regions'] if r['id']==asset_id)['output']['file']),'difference':str(cut.folder/'difference.png')})
    return dict(session_id=session_id,region=next(r for r in state['regions'] if r['id']==asset_id),comparison=result,model_calls=0)


def request_repair(bridge,run_id,session_id,asset_id,repair_box,prompt,retry_of=None):
    """One durable host-owned image job. Existing budgets/idempotency remain active."""
    from PIL import Image,ImageDraw
    from open_source_tools import digest
    if not isinstance(prompt,str) or not 1<=len(prompt)<=20000:raise ValueError('补图须有明确说明。')
    if retry_of:
        old=bridge.broker.get(retry_of);bound=old.get('payload',{}).get('cutgen_binding',{})
        from prompt_image_jobs import retryable_unsubmitted
        eligible=old['status']=='completed' and old.get('local_apply',{}).get('status')=='failed' or retryable_unsubmitted(old)
        if old['run_id']!=run_id or old['session_id']!=bridge.session_id or bound.get('session_id')!=session_id or bound.get('asset_id')!=asset_id or not eligible:raise ValueError('只能明确重试当前执行中本地回贴失败的同件原作业；未知派发不能重发。')
    cut=session(bridge,session_id);doc=cut.read();row=next((r for r in doc['regions'] if r['id']==asset_id),None)
    if not row or not row.get('output'):raise ValueError('先切出本件基准。')
    width,height=row['output']['size']
    if not isinstance(repair_box,list) or len(repair_box)!=4 or any(type(v) is not int for v in repair_box):raise ValueError('修补框须为本件的整数像素。')
    x0,y0,x1,y1=repair_box
    if not 0<=x0<x1<=width or not 0<=y0<y1<=height:raise ValueError('修补框越过本件。')
    mask=Image.new('L',(width,height));ImageDraw.Draw(mask).rectangle((x0,y0,x1-1,y1-1),fill=255)
    mask_dir=cut.folder/'repair-masks';mask_dir.mkdir(exist_ok=True);mask_file=mask_dir/(digest(dict(asset_id=asset_id,size=[width,height],box=repair_box))+'.png')
    if not mask_file.exists():mask.save(mask_file)
    run=bridge._get_run(run_id);source=cut.folder/row['output']['file'];image=bridge.broker.store_image(source.read_bytes())
    payload=dict(prompt=prompt+'\n本件原生画布 '+str([width,height])+'；待修补矩形 [x0,y0,x1,y1)='+str(repair_box)+'。\n只修补当前独立素材的指定缺失区域，保留主体比例和其余可见像素，不输出整条界面。补图原返必须保存，尺寸不符时先核对，禁止自动拉伸整件。',size=f'{width}x{height}',
        images=[dict(image,role='target',roles=['target'])],expected_result={'image':'调用当前宿主生图工具，保存PNG后回写原返；本机随后保护选区外像素合成。'},
        retry_of=retry_of,repair_box=repair_box,repair_mask=dict(path=str(mask_file),sha256=sha(mask_file),role='repair_mask'),
        cutgen_binding=dict(session_id=session_id,asset_id=asset_id,mask_file=mask_file.relative_to(cut.folder).as_posix(),mask_sha256=sha(mask_file),base_sha256=row['output']['sha256']))
    key=run_id+':cutgen:'+digest(payload)
    from prompt_image_jobs import submit
    job=submit(bridge,run,payload,key)
    return dict(job_id=job['id'],run_id=run_id,status=job['status'],model_calls_submitted=0,next_action='next_model_job → 先完成提示词优化文字作业 → 领取并执行生图作业 → complete_model_job')


def finish_repair(bridge,job,saved):
    binding=job['payload'].get('cutgen_binding')
    if not binding:return
    cut=session(bridge,binding['session_id']);row=next(r for r in cut.read()['regions'] if r['id']==binding['asset_id'])
    if row['output']['sha256']!=binding['base_sha256'] and row['output'].get('generated_source_sha256')!=saved['result']['image']['sha256']:
        raise ValueError('补图等待期间本件已改变，原返保留，未覆盖新候选。')
    mask=cut.folder/binding['mask_file']
    if sha(mask)!=binding['mask_sha256']:raise ValueError('修补蒙版改变，原返保留。')
    cut.apply_generated(binding['asset_id'],saved['result']['image']['path'],mask=mask.read_bytes(),provenance=saved['result'].get('provenance'),expected_sha256=saved['result']['image']['sha256'])
    cut.reconstruction()


def operate(bridge,action,inputs=None):
    inputs=dict(inputs or {});run_id=inputs.pop('run_id',None) or bridge.active_run_id
    if action=='settle_not_sent':return bridge.settle_not_sent(run_id=run_id,**inputs)
    if action=='start':return bridge.start_project(**inputs)
    if action in ('undo','redo','remove_slice','close_design'):
        if action!='close_design' and not {'session_id','expected_revision'}<=set(inputs):raise ValueError('素材编辑需要明确会话和当前revision。')
        from workbench_core import Workbench
        mapped={'undo':'undo_slice','redo':'redo_slice','remove_slice':'delete_slice','close_design':'close_design'}[action]
        result=Workbench(bridge.data_root).operation(mapped,inputs)
        if result['status']=='failed':raise ValueError(result['error'])
        return dict(result['result'],session_id=inputs.get('session_id'),status='saved')
    if action=='next':
        if not run_id:raise ValueError('先开始或选择一个项目。')
        return bridge.next_model_job(run_id,**inputs)
    if action=='begin':return bridge.mark_dispatched(**inputs)
    if action=='complete':return bridge.complete_model_job(**dict(inputs,claim_next=True,wait_seconds=1))
    if action=='status':return bridge.get_project(run_id) if run_id else bridge.list_projects()
    if action=='import_image':return import_selected_image(bridge,**inputs)
    if action=='slice':return slice_design(bridge,**inputs)
    if action=='bind_slices':
        with bridge.guard:
            run=bridge._idle_action(run_id)
            from cutgen_project import bind
            result=bind(bridge,run_id,**inputs)
            record(bridge.data_root,'bind_slices','needs_review','已关联'+str(len(result['bindings']))+'件原像素候选；未自动接受，原版本保留。')
            if bridge.visualization!='off':
                result['visual']=bridge.visual_action('show_project',dict(project_id=run['project_id']),0)
                result['status']='saved' if result['visual']['status']=='shown' else 'saved_waiting_visualization'
            return result
    if action=='apply_repair':return apply_repair(bridge,**inputs)
    if action=='request_repair':return request_repair(bridge,run_id=run_id,**inputs)
    if action=='request_repair_batch':
        from cutgen_batch import request_batch
        with bridge.guard:return request_batch(bridge,run_id=run_id,**inputs)
    if action=='apply_batch_donor':
        from cutgen_donor import apply
        with bridge.guard:return apply(bridge,run_id=run_id,**inputs)
    if action.startswith('gimp_'):
        import gimp_bridge
        method={'gimp_configure':gimp_bridge.configure,'gimp_status':gimp_bridge.status,'gimp_submit':gimp_bridge.submit,'gimp_apply':gimp_bridge.apply}.get(action)
        if method is None:raise ValueError('未支持的 GIMP 操作。')
        return method(bridge.data_root,**inputs)
    if action=='export_slices':
        parent=bridge.data_root/'exports';parent.mkdir(parents=True,exist_ok=True)
        return dict(directory=str(session(bridge,inputs['session_id']).export(parent)),model_calls=0)
    if action=='connect_editor':
        from editor_runtime import configure
        return configure(bridge.data_root,inputs['workspace'])
    raise ValueError('未支持的协作操作。')
