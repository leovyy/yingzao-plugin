"""Public activity derived from real commands/jobs. Connection alone is never activity."""
import copy
import time
import json,sqlite3
from contextlib import closing


def history(path):
    with closing(sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True,timeout=2)) as db:
        return [dict(json.loads(doc),id=ident,created=created,status=status,result=json.loads(result) if result else {})
                for ident,created,status,doc,result in db.execute("SELECT id,created,status,document,result FROM commands ORDER BY (status IN ('queued','executed')) DESC,created DESC LIMIT 40")]

LABELS={'open_design':'载入设计图','open_session':'打开设计图','add_slice':'切出素材','edit_slice':'修改素材范围',
 'quick_process':'安排丫丫处理图片','quick_cancel':'停止后续处理','quick_restart':'重新处理未完成图片','task_repair':'一键修复任务','quick_defaults':'保存工具设置','task_overview':'查看项目任务',
 'select_slice':'选中素材','reconstruct':'回贴并检查像素','export_slices':'导出素材','restore_design':'原尺寸清晰化',
 'preview_restoration':'对照清晰候选','adopt_restoration':'采用清晰副本','segment_slice':'分离透明层','paint_mask':'修正蒙版',
 'show_project':'打开制作任务','show_result':'展示实际结果','show_step':'同步制作状态','show_assets':'展示素材',
 'delete_slice':'移除素材','undo_slice':'撤销编辑','redo_slice':'重做编辑','gimp_submit':'GIMP图层精修',
 'prepare_editor_assets':'准备编辑器素材','prepare_editor_page':'创建编辑器页面','check_editor_page':'运行渲染对照'}
STATES={'queued':'等待界面执行','running':'正在执行','executed':'已保存，等待展示','shown':'已完成并展示',
 'completed':'已保存','failed':'执行未通过','uncertain':'结果待核对','superseded':'已执行，视图已切换',
 'pending':'等待宿主领取','claimed':'已领取，尚未派发','dispatched':'模型正在处理'}


def actor(value, fallback='外部接口'):
    value=value if isinstance(value,dict) else {}
    return dict(kind=value.get('kind','external'),name=str(value.get('name') or fallback)[:80])


def target(inputs,session,selection,result=None,action=None):
    inputs=inputs or {};result=result or {};wanted=inputs.get('session_id') or result.get('session_id')
    row=next((r for r in (session or {}).get('regions',[]) if r['id']==(inputs.get('asset_id') or result.get('asset_id') or selection.get('asset_id'))),None)
    same=bool(session and (not wanted or wanted==session.get('session_id')))
    if same and action in ('restore_design','preview_restoration','adopt_restoration','reconstruct','export_slices','open_design','open_session'):
        size=session['source_size']
        return dict(name='整张设计图',box=[0,0,size[0],size[1]],session_id=session.get('session_id'))
    box=inputs.get('box') or (row.get('box') if row and same else None)
    if not (isinstance(box,list) and len(box)==4 and all(type(n) is int for n in box)):box=None
    return dict(name=str(inputs.get('name') or (row or {}).get('name') or ('当前设计图' if same else '制作任务'))[:100],
                box=copy.deepcopy(box),session_id=wanted or (session or {}).get('session_id'))


def snapshot(commands,operations,jobs,selection,session,requests=(),now=None):
    now=time.time() if now is None else now
    operations=copy.deepcopy(operations)
    for op in operations:
        if op.get('status')!='running':continue
        from production_store import _process_state
        owner=op.get('owner') or {};pid=owner.get('pid');alive,identity=_process_state(pid) if type(pid) is int and pid>0 else (None,None)
        if alive is not True or (identity is not None and owner.get('started') is not None and identity!=owner['started']):
            op['status']='uncertain';op['error']='原执行进程已退出或暂无法核对，未自动重做。'
    by_op={r['id']:r for r in operations};entries=[]
    for row in commands:
        op=by_op.get(row['id'],{});status=op.get('status') if op.get('status') in ('running','failed') else row['status']
        who=actor(row.get('actor'), 'AI 原生接口')
        item=dict(id=row['id'],action=row['action'],title=LABELS.get(row['action'],'处理工作台任务'),
                  status=status,status_label=STATES.get(status,status),actor=who,at=row['created'],
                  target=target(row.get('inputs'),session,selection,row.get('result'),row['action']),
                  started_at=op.get('started_at'),finished_at=op.get('finished_at'),
                  message=str((row.get('result') or {}).get('displayed_message') or op.get('error') or '')[:600],
                  source='command')
        entries.append(item)
    command_ids={r['id'] for r in commands}
    for op in operations:
        if op['id'] in command_ids:continue
        entries.append(dict(id=op['id'],action=op['action'],title=LABELS.get(op['action'],'处理工作台任务'),
            status=op['status'],status_label=STATES.get(op['status'],op['status']),actor=actor(op.get('actor'),'来源未记录'),
            at=op['started_at'],target=target(op.get('inputs'),session,selection,op.get('result'),op['action']),
            started_at=op.get('started_at'),finished_at=op.get('finished_at'),message=str(op.get('error',''))[:600],source='operation'))
    entries.sort(key=lambda r:r['at'],reverse=True)
    current=next((r for r in reversed(entries) if r['status'] in ('queued','running','executed')),None)
    pid=selection.get('project_id')
    relevant=[r for r in jobs if pid and r.get('project_id')==pid and r['status'] in ('dispatched','claimed','pending','uncertain')]
    active_job=min(relevant,key=lambda r:{'dispatched':0,'uncertain':1,'claimed':2,'pending':3}[r['status']],default=None)
    if current:
        current=copy.deepcopy(current);status=current['status']
        current['mode']='running' if status=='running' else 'awaiting_display' if status=='executed' else 'waiting'
        current['headline']=('AI 正在操作' if current['actor']['kind']=='ai' else current['actor']['name']+'正在操作') if status=='running' else STATES[status]
        current['busy']=status=='running'
    elif active_job:
        status=active_job['status'];host=active_job.get('host') or {}
        current=dict(id=active_job['id'],title='生图 / 局部补图' if active_job['kind']=='image' else '优化提示词 / 分析需求',
            action='model_job',status=status,status_label=STATES[status],actor=dict(kind='ai',name=host.get('name','AI 宿主')),
            target=dict(name='当前制作任务',box=None,session_id=None),at=active_job.get('created_at') or active_job.get('started_at') or 0,started_at=active_job.get('started_at'),finished_at=None,
            headline='AI 模型正在处理' if status=='dispatched' else STATES[status],busy=status=='dispatched',
            mode='running' if status=='dispatched' else 'attention' if status=='uncertain' else 'waiting',source='model_job',message='')
        binding=active_job.get('cutgen_binding') or {}
        if binding and session and binding.get('session_id')==session.get('session_id'):
            current['target']=target(binding,session,selection,action='select_slice')
    else:
        pending=next((r for r in requests if pid and r.get('project_id')==pid and r.get('status') in ('pending','claimed')),None)
        if pending:
            from agent_delivery import status as delivery_status
            headline,message=delivery_status(pending)
            if pending['status']=='claimed':headline,message='Agent 已领取需求','等待原任务的实际执行回执。'
            current=dict(id=pending['id'],title='处理你提交的需求',status=pending['status'],status_label=STATES[pending['status']],
                actor=dict(kind='ai',name='AI 宿主'),target=dict(name='当前制作任务',box=None,session_id=None),
                at=pending.get('created_at',0),source='request',message=message,mode='waiting',busy=False,
                headline=headline,started_at=None,finished_at=None)
            return dict(current=current,recent=entries[:6],synthetic_progress=False)
        last=next((r for r in entries if r['actor']['kind']=='ai'),entries[0] if entries else None)
        current=copy.deepcopy(last) if last else dict(id=None,title='等待开始制作',status='idle',status_label='空闲',actor=dict(kind='none',name='AI'),target=dict(name='尚未选择',box=None,session_id=None),at=0,source='none',message='')
        current.update(mode='waiting' if pending else 'attention' if current['status'] in ('failed','uncertain') else 'idle',busy=False,
                       headline='等待 AI 领取需求' if pending else '操作需要处理' if current['status'] in ('failed','uncertain') else '当前没有正在执行的操作')
    return dict(current=current,recent=entries[:6],synthetic_progress=False)
