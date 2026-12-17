"""Translate production operations into actual native-workspace operations."""
import json,sqlite3,time
from contextlib import closing
from pathlib import Path

def live(data_root):
    path=Path(data_root)/'live-workspace.sqlite3'
    if not path.is_file():return False
    with closing(sqlite3.connect(path,timeout=2)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_presence'").fetchone():return False
        return bool(db.execute('SELECT 1 FROM desktop_presence WHERE updated>? LIMIT 1',(time.time()-5,)).fetchone())

def before_dispatch(bridge,job):
    if getattr(bridge,'visualization','auto')=='off':return
    from live_workspace import request
    result=request(bridge.data_root,'show_project',dict(project_id=job['project_id'],asset_id=job.get('payload',{}).get('binding',{}).get('asset_id')),0)
    return result  # Observation never gates actual host dispatch.

def after_call(bridge,name,args,value):
    if getattr(bridge,'visualization','auto')=='off':return []
    from live_workspace import request
    if name=='xiaoying':
        name={'start':'start_project','begin':'mark_dispatched','complete':'complete_model_job','slice':'slice_design','apply_repair':'apply_repair','request_repair':'request_repair'}.get(args['action'],args['action']);args=args.get('inputs',{})
    operations=[]
    if name=='start_project':operations=[('show_project',dict(project_id=value['project_id']))]
    elif name in ('slice_design','apply_repair'):operations=[('open_session',dict(session_id=value['session_id'],asset_id=args.get('asset_id')))]
    elif name=='mark_dispatched':
        job=bridge.broker.get(args['job_id']);operations=[('show_step',dict(message='已派发当前宿主'+('生图工具' if job['kind']=='image' else '文字／看图模型')+'，等待实际原返。'))]
    elif name=='complete_model_job':
        if value.get('current_candidate_preserved'):return []
        job=bridge.broker.get(args['job_id']);binding=job['payload'].get('cutgen_binding') or job['payload'].get('cutgen_batch_binding');image=job.get('result',{}).get('image',{}).get('path')
        if binding and value.get('local_apply',{}).get('status')=='completed':operations=[('open_session',dict(session_id=binding['session_id'],asset_id=binding.get('asset_id') or binding.get('items',[{}])[0].get('slice_id')))]
        elif image:operations=[('show_result',dict(image_path=image,title='模型原返 · '+('回贴未通过' if value.get('local_apply',{}).get('status')=='failed' else '待检查')))]
        else:operations=[('show_step',dict(message='宿主文字结果已保存，映造正在校验并继续下一步。'))]
    elif name in ('undo','redo','remove_slice') and value.get('session_id'):operations=[('open_session',dict(session_id=value['session_id']))]
    elif name=='close_design':operations=[('show_step',dict(message='当前画布已关闭，原图与任务历史保留。'))]
    elif name=='prepare_editor_assets':operations=[('show_assets',dict(directory=value['directory']))]
    elif name=='prepare_editor_page':operations=[('show_step',dict(message='已建立可编辑页面候选，下一步实际渲染对照；业务绑定另行检查。'))]
    elif name=='check_editor_page':operations=[('show_result',dict(image_path=value['render'],title='运行时还原 · '+('像素对照通过' if value['ui_pixel_exact'] else '存在差异，需要修正')))]
    elif name=='report_model_failure':operations=[('show_step',dict(message='本次模型操作未完成，原作业与已有素材保留。'))]
    return [request(bridge.data_root,action,inputs,0) for action,inputs in operations]
