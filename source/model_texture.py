"""Host-owned model texturing orchestration; no credentials or generation API.

Queued is not executed. Only original Blender queue receipts and original
external image-tool receipts can advance a stage. Unknown work is not replayed.
"""
import contextlib,copy,json,os,time
from pathlib import Path
from texture_projection import identity,owned,digest,file_sha,resolution
from task_contracts import input_binding

@contextlib.contextmanager
def _lock(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as stream:
        stream.seek(0,2)
        if not stream.tell():stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:raise ValueError('原贴图任务正在保存，请读取原状态，不要创建重复任务。') from None
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream,fcntl.LOCK_UN)

def _write(path,value):
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)

def _base(store,pid,pack_id):
    root=store.directory(pid)/'models/_live-session';folder=owned(root,'texture/'+identity(pack_id))
    return root,folder

def _binding(store,pid):return digest(input_binding(store.get(pid),None))

def _read(store,pid,pack_id):
    root,folder=_base(store,pid,pack_id);state=json.loads((folder/'host.json').read_text(encoding='utf-8'))
    if state['input_digest']!=_binding(store,pid):raise ValueError('模型需求已修订；原贴图结果保留，不能用于新输入。')
    return root,folder,state

def _completed(root,operation):
    from blender_command_queue import validate
    command=validate(json.loads((root/'commands'/(operation+'.json')).read_text(encoding='utf-8')))
    path=root/'receipts'/(operation+'.json')
    if not path.exists():return None
    receipt=json.loads(path.read_text(encoding='utf-8'))
    if receipt.get('sha256')!=command['sha256']:raise ValueError('原Blender回执输入不匹配。')
    if receipt.get('status')!='completed':return dict(status=receipt.get('status'),operation_id=operation,no_automatic_replay=True)
    result=owned(root,receipt['output_file'])
    if file_sha(result)!=receipt['output_sha256']:raise ValueError('Blender产物与原回执不匹配。')
    return dict(status='completed',operation_id=operation,command_kind=command['kind'],result=json.loads(result.read_text(encoding='utf-8')),result_sha256=receipt['output_sha256'])

def _capture(store,pid,pack_id):
    root,folder,state=_read(store,pid,pack_id);op=state.get('capture_operation')
    if not op:raise ValueError('尚未登记原视图采集。')
    completed=_completed(root,op)
    if not completed or completed['status']!='completed':raise ValueError('原视图采集尚未实际完成；先核对原Blender回执。')
    pack=completed['result']
    if completed['command_kind']!='texture_capture' or pack.get('pack_id')!=pack_id:raise ValueError('采集回执不属于此模型包。')
    for item in pack['files']:
        if file_sha(owned(folder,item['file']))!=item['sha256']:raise ValueError('冻结视图或保护遮罩已变化。')
    return root,folder,state,pack

def prompt_inputs(store,pid,profile):
    spec=profile.get('texture_view')
    if not spec:return []
    _,folder,_,pack=_capture(store,pid,spec['pack_id'])
    view=next((v for v in pack['views'] if v['id']==spec['view_id']),None)
    if not view:raise ValueError('视图不属于冻结模型。')
    base=store.directory(pid).resolve();path=folder/view['render']
    return [dict(id='texture-'+view['id'],file=path.relative_to(base).as_posix(),role='target',sha256=view['render_sha256'],size=view['size'])]

def operate(app,action,project_id,pack_id,parameters=None,operation_id=None):
    store=app.store;root,folder=_base(store,project_id,pack_id);parameters=parameters or {}
    if not isinstance(parameters,dict):raise ValueError('贴图参数须为对象。')
    with _lock(root/'texture-host.lock'):
        if action=='prepare':
            allowed={'collection','objects','views','texture_resolution','protected_masks','render_mode'}
            if set(parameters)-allowed or not isinstance(parameters.get('collection'),str) or not parameters['collection'].strip():raise ValueError('需要明确归属collection和受支持参数。')
            views=parameters.get('views')
            if not isinstance(views,list) or not 1<=len(views)<=12:raise ValueError('需要1～12个明确相机，不能猜测参考方向。')
            for v in views:
                if not isinstance(v,dict):raise ValueError('每个视图须为对象。')
                if set(v)!={'id','camera','size'} or not isinstance(v['camera'],str):raise ValueError('每个视图须有id、camera和原始size。')
                identity(v['id'])
                if not isinstance(v['size'],list) or len(v['size'])!=2:raise ValueError('视图size须为宽高。')
                for n in v['size']:resolution(n)
            resolution(parameters.get('texture_resolution'))
            if len({v['id'] for v in views})!=len(views):raise ValueError('视图ID重复。')
            if parameters.get('render_mode','base_color') not in ('base_color','beauty'):raise ValueError('无效视图采集方式。')
            objects=parameters.get('objects',[])
            if not isinstance(objects,list) or any(not isinstance(v,str) or not v.strip() for v in objects) or len(set(objects))!=len(objects):raise ValueError('目标网格须为不重复的明确名称。')
            masks=parameters.get('protected_masks',{})
            if not isinstance(masks,dict):raise ValueError('保护遮罩须按网格名称指定。')
            for spec in masks.values():
                if not isinstance(spec,dict) or set(spec)!={'file','sha256'}:raise ValueError('保护遮罩须有原文件和指纹。')
                path=owned(root,spec['file'])
                if file_sha(path)!=spec['sha256']:raise ValueError('保护遮罩指纹不符。')
            folder.mkdir(parents=True,exist_ok=True)
            request=dict(schema=1,project_id=project_id,pack_id=pack_id,input_digest=_binding(store,project_id),parameters=copy.deepcopy(parameters),accepted={},commands={})
            path=folder/'host.json'
            if path.exists():
                _,_,old=_read(store,project_id,pack_id)
                if old['parameters']!=parameters:raise ValueError('原贴图ID已绑定其他参数，不覆盖。')
                return dict(old,idempotent=True,model_calls=0)
            _write(path,request)
            store.change(project_id,lambda doc:doc.setdefault('model_texture_workflows',{}).update({pack_id:dict(directory=folder.relative_to(store.directory(project_id)).as_posix(),parameters=parameters)}))
            return dict(request,status='prepared_not_executed',next_action='queue_capture',model_calls=0)
        root,folder,state=_read(store,project_id,pack_id)
        if action=='status':
            results={k:_completed(root,v) for k,v in state['commands'].items()}
            return dict(pack_id=pack_id,parameters=state['parameters'],commands=results,accepted_views=list(state['accepted']),missing_views=[v['id'] for v in state['parameters']['views'] if v['id'] not in state['accepted']],host_executes_blender=True,no_automatic_replay=True,model_calls=0)
        if action=='inputs':
            _,_,_,pack=_capture(store,project_id,pack_id);view=next((v for v in pack['views'] if v['id']==parameters.get('view_id')),None)
            if not view:raise ValueError('请选择实际采集完成的视图。')
            return dict(view=view,image_path=str(folder/view['render']),target_profile=dict(texture_view=dict(pack_id=pack_id,view_id=view['id'])),external_step_capabilities=['image_editing','texture_view_edit'],instruction='创建并领取原external_step，以返回target_profile绑定此视图；prompt使用真实宿主工具参数；回写原工具request_id与prompt_sha256。相机、轮廓、尺寸不得改变。',model_calls=0)
        if action=='accept_view':
            from PIL import Image
            _,_,_,pack=_capture(store,project_id,pack_id);view=next((v for v in pack['views'] if v['id']==parameters.get('view_id')),None)
            step=store.get(project_id).get('external_steps',{}).get(parameters.get('step_id'))
            if not view or not step or step.get('status')!='returned' or step.get('target_profile',{}).get('texture_view')!=dict(pack_id=pack_id,view_id=view['id']):raise ValueError('需要此视图对应的原外部工具已返回回执。')
            prompt=step.get('prompt_execution') or {};receipt=step.get('tool_receipt') or {}
            if not receipt.get('request_id') or receipt.get('prompt_sha256')!=prompt.get('prompt_sha256'):raise ValueError('缺少原生图请求与实际提示词绑定。')
            candidates=[f for f in step.get('files',[]) if Path(f['file']).suffix.lower()=='.png']
            if len(candidates)!=1:raise ValueError('每个视图工序须明确返回一张PNG；不猜测多个产物的用途。')
            source=Path(candidates[0]['file'])
            if not source.resolve().is_relative_to(store.directory(project_id).resolve()) or file_sha(source)!=candidates[0]['sha256']:raise ValueError('视图产物文件已变化。')
            with Image.open(source) as im:
                if list(im.size)!=view['size']:raise ValueError('重绘尺寸与冻结视图不同；未自动缩放或裁切。')
            accepted=dict(view_id=view['id'],file=source.relative_to(root).as_posix() if source.is_relative_to(root) else None,project_file=source.relative_to(store.directory(project_id)).as_posix(),sha256=candidates[0]['sha256'],step_id=step['id'],request_id=receipt['request_id'],prompt_sha256=receipt['prompt_sha256'])
            old=state['accepted'].get(view['id'])
            if old and any(old.get(k)!=accepted.get(k) for k in ('view_id','project_file','sha256','step_id','request_id','prompt_sha256')):raise ValueError('该视图已有其他原回执；建立新贴图修订，不覆盖。')
            target=folder/(view['id']+'-accepted.png')
            if target.exists() and file_sha(target)!=accepted['sha256']:raise ValueError('已保存视图指纹不同。')
            if not target.exists():target.write_bytes(source.read_bytes())
            accepted['file']=target.relative_to(root).as_posix();state['accepted'][view['id']]=accepted;_write(folder/'host.json',state)
            return dict(accepted,status='received_not_visually_accepted',model_calls=0)
        if action not in ('queue_capture','queue_project','queue_bake'):raise ValueError('模型贴图操作无效。')
        ready=root/'runtime-ready.json'
        if ready.exists():
            from code_assets import code_asset
            expected=file_sha(code_asset('blender_scene_runtime.py'))
            consumer=json.loads(ready.read_text(encoding='utf-8'))
            if consumer.get('protocol')!=1 or consumer.get('implementation_sha256')!=expected:
                raise ValueError('原Blender执行器版本不同；先保存原检查点并在受控会话重新连接。未投递新命令，也未关闭原窗口。')
        op=identity(operation_id);kind={'queue_capture':'texture_capture','queue_project':'texture_project','queue_bake':'texture_bake'}[action]
        if action=='queue_capture':data=dict(state['parameters'],pack_id=pack_id,operation_id=op);state['capture_operation']=op
        elif action=='queue_project':
            _capture(store,project_id,pack_id)
            if not state['accepted']:raise ValueError('没有真实返回视图，不投射占位图片。')
            data=dict(pack_id=pack_id,operation_id=op,images=[{k:v[k] for k in ('view_id','file','sha256')} for v in state['accepted'].values()])
        else:
            if type(parameters.get('export_glb',False)) is not bool:raise ValueError('export_glb须为布尔值。')
            projection_id=identity(parameters.get('projection_id'));result=_completed(root,projection_id)
            if not result or result['status']!='completed' or result.get('command_kind')!='texture_project' or result['result'].get('pack_id')!=pack_id or 'results' not in result['result']:raise ValueError('此模型包的投射尚未实际完成。')
            if type(parameters.get('export_glb',False)) is not bool:raise ValueError('export_glb须为明确开关。')
            data=dict(pack_id=pack_id,operation_id=op,projection_id=projection_id,export_glb=parameters.get('export_glb',False))
        from blender_command_queue import submit
        command=submit(root,op,kind,data);state['commands'][op]=op;_write(folder/'host.json',state)
        return dict(status='queued_not_executed',command=command,command_file=str(root/'commands'/(op+'.json')),session_root=str(root),execution='existing_host_owned_blender_session',model_calls=0,no_automatic_replay=True)
