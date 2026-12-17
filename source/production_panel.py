"""Read-only project projection and an optional private loopback process board.

No model operations are exposed. The sole write action is an explicit pause.
The same HTML is served locally or returned as the host's MCP App resource.
"""
import base64
import copy
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import io
import json
import re
import secrets
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs,urlsplit


def clean_text(value,limit=12000):
    """Display task text without paths or credential-shaped diagnostic values."""
    value=str(value or '')[:limit]
    value=re.sub(r'(?i)(?:file://[^\s<>"\']+|[A-Z]:[\\/][^\s<>"\'；，。]+|\\\\[^\s<>"\']+)', '[本机路径]',value)
    value=re.sub(r'/(?:Users|home|tmp|private|var|mnt|workspace)/[^\s<>"\']+', '[本机路径]',value)
    value=re.sub(r'(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]+)', '[凭据已隐藏]',value)
    value=re.sub(r'(?i)((?:recovery[_ -]?token|api[_ -]?key|access[_ -]?token)\s*[:=]\s*)[^\s,;，；]+',r'\1[已隐藏]',value)
    return value


def _simple(value,depth=0):
    if depth>5:return None
    if isinstance(value,str):return clean_text(value,1600)
    if value is None or isinstance(value,(bool,int,float)):return value
    if isinstance(value,list):return [_simple(item,depth+1) for item in value[:64]]
    if isinstance(value,dict):return {key:_simple(item,depth+1) for key,item in value.items()
        if key in ('check_id','status','expected','actual','message','overridable','size','format','alpha_min','alpha_max','has_transparency',
                   'criterion_id','requirement','evidence','complete','errors','missing_ids')}
    return None


def _advice(record,status_key='status'):
    if not record:return {'status':'unreviewed','advisory_only':True}
    assessment=record.get('assessment',{})
    if isinstance(assessment,str):
        try:assessment=json.loads(assessment)
        except (ValueError,TypeError):assessment={}
    if not isinstance(assessment,dict):assessment={}
    from acceptance import review_status
    return {'status':record.get(status_key) or review_status(record),'advisory_only':True,
        'stale':bool(record.get('stale')),'summary':clean_text(assessment.get('summary',''),1500),
        'issues':[_simple(item) for item in assessment.get('issues',[])[:20]],
        'criteria':[_simple(item) for item in assessment.get('criteria',[])[:48]]}


def _preview_key(kind,ident):return kind+':'+ident


def _version(row,current=None,kind='asset'):
    return {'id':row['id'],'current':row['id']==current,'source':clean_text(row.get('source',''),80),
        'at':row.get('at',row.get('imported_at')),'pixel_size':row.get('pixel_size',row.get('size')),
        'sha256':row.get('sha256'),'demo':bool(row.get('demo')),'stale':bool(row.get('stale')),
        'issues':[clean_text(item,500) for item in row.get('issues',[])[:20]],
        'human_review':{k:row['human_review'][k] for k in ('status','at','request_id') if k in row.get('human_review',{})},
        'delivery_adapted':bool(row.get('delivery_fit')),
        'preview_key':_preview_key(kind,row['id']) if not row.get('demo') else None,
        'checks_scope':'current' if row['id']==current else 'historical_not_rechecked'}


def workflow_activity(project,info=None):
    """One read-only activity for every board surface; records are not heartbeats.

    A host job is authoritative about request dispatch, while the project step
    supplies the current local sub-stage. Never infer remote progress from the
    top-level run's long-lived ``running`` status or from an old failed step.
    """
    info=info or {}
    phase=project.get('phase','draft')
    steps=project.get('runs',[])
    active=next((row for row in reversed(steps) if row.get('status')=='running' and not row.get('stale')),None)
    unknown=next((row for row in reversed(steps) if row.get('status')=='uncertain' and not row.get('resolved')),None)
    job=info.get('model_job') or {}
    job_status=job.get('status')
    execution_status=info.get('status')
    host=info.get('backend',project.get('execution_context',{}).get('backend'))=='host_session'
    stage=(active or {}).get('activity_stage') or (active or {}).get('stage') or phase
    source='project_step' if active else 'project'
    step_id=(active or {}).get('id')
    asset_id=(active or {}).get('asset_id')
    names={'draft':'需求草稿','research':'检索资料','planning':'整理清单','planned':'清单就绪',
        'design':'制作整体设计','generating':'制作素材','processing':'处理素材','saving':'保存返回结果',
        'reviewing':'视觉复核','review':'人工验收','ready':'本步已完成','aesthetic_review':'独立审美复核',
        'set_review':'整套风格复核','model_design_review':'确认建模设计','model_planning':'准备模型',
        'modeling':'制作模型初稿','tool_planning':'选择本机工具','tool_processing':'本机工具处理',
        'delivery_confirmation':'确认交付目标','export':'导出交付'}
    status='idle';label='等待开始';detail='保存需求后，从当前项目继续制作。'
    if unknown or job_status=='uncertain' or execution_status=='needs_reconciliation' or phase=='reconciliation_required':
        row=unknown or {}
        stage=row.get('activity_stage') or row.get('stage') or job.get('stage') or stage
        source='host_job' if job_status=='uncertain' else 'project_step' if unknown else 'project'
        step_id=row.get('id') or job.get('step_id') or step_id
        asset_id=row.get('asset_id') or job.get('asset_id') or asset_id
        status='needs_reconciliation';label='等待核对原结果'
        detail='有已发请求的结果尚未确认。先核对已有产物，不重新派发。'
    elif job_status in ('pending','claimed','dispatched'):
        # Bind to the real job's step; a project phase can still describe a
        # previous stage during the short hand-off between local transactions.
        stage=(active or {}).get('activity_stage') if active and job.get('step_id')==active.get('id') else None
        stage=stage or job.get('stage') or (active or {}).get('stage') or phase
        source='host_job';step_id=job.get('step_id') or step_id;asset_id=job.get('asset_id') or asset_id
        status=job_status
        suffix={'pending':'等待宿主领取','claimed':'宿主已领取，尚未派发','dispatched':'已派发，等待返回'}[status]
        label=names.get(stage,'当前步骤')+' · '+suffix
        detail={'pending':'作业已保存，须由当前聊天领取；本页面不会自行调用模型。',
            'claimed':'宿主正在准备这一步，尚未记录模型派发；不要重复领取或重新生成。',
            'dispatched':'请求已派发，正在等待实际返回；没有估算完成比例，不重复发送。'}[status]
    elif active:
        status='running';label=names.get(stage,'当前步骤')+(' · 本机处理中' if host else ' · 执行中')
        detail=('本机正在推进已保存的步骤；尚无正在等待返回的宿主请求。' if host else
                '等待当前步骤的实际结果；没有估算模型完成比例。')
        if job_status=='completed' and job.get('step_id')==active.get('id'):
            label=names.get(stage,'当前步骤')+' · 返回已保存，正在处理'
            detail='宿主结果已保存，本机正在写回或检查；不会重复请求模型。'
    elif execution_status=='failed' or phase=='issue':
        status='failed';label='需要处理当前问题';detail='查看最新失败记录和已有产物，处理后再继续原运行。'
    elif project.get('pause_requested') or execution_status=='paused' or phase=='paused':
        status='paused';label='已暂停';detail='已有产物保留。继续时沿用原运行和原额度。'
    elif execution_status=='waiting_host' or phase in ('waiting_host','waiting_host_capability'):
        status='waiting_host';label='等待宿主会话'
        detail='回到当前聊天核对连接与所需能力后继续；本页面不会在后台调用模型。'
    elif execution_status=='awaiting_review' or phase in ('review','model_design_review','delivery_confirmation'):
        status='waiting_human';label=names[phase] if phase in ('review','model_design_review','delivery_confirmation') else '等待人工检查与确认'
        detail='已保存的候选等待人工查看与明确确认，不会自动接受或导出。'
    elif phase=='completed':
        status='completed';label='任务已完成';detail='任务最终审核已确定，实际产出包已保存。'
    elif execution_status=='completed' or phase in ('ready','export'):
        status='completed';label=names.get(phase,'步骤已完成')
        detail='本步结果已保存；图片检查、人工接受与交付状态分别记录。'
    elif execution_status=='running':
        status='waiting_host';label='等待更新当前步骤'
        detail='运行记录尚未结束，暂未看到待执行作业。回聊天核对，不据此假定模型正在工作。'
    elif phase=='planned':
        label='清单已就绪，等待制作';detail='从当前清单继续制作，沿用已有参考和项目设置。'
    if project.get('pause_requested') and status in ('pending','claimed','dispatched','running'):
        detail+=' 已请求暂停，当前步骤保存后不再启动下一步。'
    result={'stage':clean_text(stage,80),'status':status,'label':label,'detail':detail,'source':source}
    if step_id:result['step_id']=clean_text(step_id,80)
    if asset_id:result['asset_id']=clean_text(asset_id,80)
    return result


def mascot_activity(store,pid,info):
    activity=workflow_activity(store.get(pid),info)
    if activity['status']=='running' and activity['source']=='project_step' and info.get('status')=='awaiting_review':
        return {'status':'needs_reconciliation','label':'制作记录待核对'}
    return activity


def project_state(store,pid,run_info=None,*,inline_images=False):
    """Whitelist a single current-workspace project; never return raw documents."""
    project=store.get(pid)
    base=store.directory(pid)
    if base.exists() and (base.resolve().parent!=store.root.resolve() or base.is_symlink() or
            bool(getattr(base.lstat(),'st_file_attributes',0)&0x400)):
        raise ValueError('项目目录不在当前工作区。')
    info=run_info() if callable(run_info) else run_info or {}
    execution=project.get('execution_context',{})
    expected=project['settings'].get('expected_asset_count')
    if type(expected) is not int or expected<1:expected=None
    result={'schema':1,'project_id':project['id'],'id':project['id'],
        'title':clean_text(project['title'],160),'requirement':clean_text(project['requirement']),
        'style':clean_text(project.get('style') or project.get('inferred_style',''),1600),
        'phase':clean_text(project['phase'],80),'pause_requested':bool(project['pause_requested']),
        'updated_at':project['updated_at'],'execution':{
            'backend':clean_text(info.get('backend',execution.get('backend','configured_api')),80),
            'status':clean_text(info.get('status',project['phase']),80)},
        'inputs':{'task_type':clean_text(project.get('task_type',project.get('task_spec',{}).get('type','auto')),80),
            'delivery':clean_text(project['settings'].get('delivery','auto'),80),
            'design_size':clean_text(project['settings'].get('design_size','auto'),80),
            'design_only':bool(project['settings'].get('design_only')),
            'expected_asset_count':expected,'attachments':[]},
        'assets':[],'design_versions':[],'design_inputs':[],'design_input':None,'runs':[],'events':[],
        'actions':{'pause':not project['pause_requested']},'image_contract':{
            'selectors':['kind','version_id'],'preview_max_edge':1600,'thumbnail_max_edge':220,
            'original_on_demand':True,'source_files_changed':False}}
    result['activity']=workflow_activity(project,info)
    result['sequence_progress']={}
    for key,row in project.get('sequence_progress',{}).items():
        if isinstance(key,str) and isinstance(row,dict) and type(row.get('total')) is int and 1<=row['total']<=64 and type(row.get('completed')) is int and 0<=row['completed']<=row['total']:
            result['sequence_progress'][clean_text(key,100)]=dict(stage=clean_text(row.get('stage',''),80),completed=row['completed'],total=row['total'])
    scope=project.get('delivery_scope',{})
    if isinstance(scope,dict) and scope.get('media')=='title_animation':result['delivery_scope']=dict(media='title_animation',finding=clean_text(scope.get('finding',''),6000))
    if project.get('layout_design'):
        from layout_first import snapshot as layout_snapshot
        result['layout_design']=layout_snapshot(store,project)
    from production_quality import get_set_review
    set_review=get_set_review(store,project)
    result['set_quality']=_advice(set_review,'quality_status')
    result['set_quality']['group_count']=len((set_review or {}).get('group_job_ids',[])) or (1 if set_review else 0)
    result['set_quality']['affected_asset_ids']=(set_review or {}).get('affected_asset_ids',[])
    for row in project['attachments']:
        result['inputs']['attachments'].append({'id':row['id'],'role':clean_text(row['role'],80),
            'pixel_size':row.get('size'),'preview_key':_preview_key('attachment',row['id'])})
    for asset in project['assets']:
        from delivery_validation import inspect_asset
        try:
            inspected=inspect_asset(store,project,asset)
            technical={'status':inspected['technical_status'],'checks':[_simple(row) for row in inspected['checks']],
                       'actual':_simple(inspected.get('actual'))}
            visual={'status':inspected['visual']['status'],'advisory_only':True,
                'complete':inspected['visual'].get('complete',False),'summary':clean_text(inspected['visual'].get('summary',''),1500),
                'issues':[_simple(row) for row in inspected['visual'].get('issues',[])[:20]]}
        except (ValueError,OSError,KeyError,TypeError):
            inspected={};technical={'status':'unavailable','checks':[]};visual={'status':'unavailable','advisory_only':True}
        aesthetic={'status':'unreviewed','advisory_only':True}
        if project.get('aesthetic_reviews'):
            from aesthetic_review import current_review
            aesthetic=_advice(current_review(store,project,asset))
        approval=asset.get('human_approval',{})
        accepted=bool(asset['locked'] and asset.get('current_version') and
            approval.get('version_id')==asset['current_version'] and approval.get('artifact_sha256') and
            approval['artifact_sha256']==inspected.get('artifact_sha256'))
        row={'id':asset['id'],'name':clean_text(asset['name'],160),'kind':clean_text(asset['kind'],40),
            'prompt':clean_text(asset['prompt'],3200),'requirements':[clean_text(item,500) for item in asset['requirements']],
            'state':clean_text(asset['state'],80),'locked':bool(asset['locked']),
            'generation_size':asset.get('generation_size',asset['size']),
            'delivery_size':asset.get('delivery_size',asset['size']),'transparent':bool(asset['transparent']),
            'current_version':asset['current_version'],'versions':[_version(v,asset['current_version']) for v in asset['versions']],
            'has_image':any(check.get('check_id')=='image_decode' and check.get('status')=='satisfied' for check in inspected.get('checks',[])),
            'technical':technical,'visual':visual,'aesthetic':aesthetic,'set_quality':copy.deepcopy(result['set_quality']),
            'matrix':copy.deepcopy(asset.get('matrix')),
            'human':{'accepted':accepted,'locked':bool(asset['locked']),
                'status':'accepted' if accepted else 'unbound_or_stale' if asset['locked'] else 'not_accepted',
                'version_id':approval.get('version_id'),'at':approval.get('at')},
            'region_edit':{'selection':copy.deepcopy(asset['region_edit']['selection'])} if asset.get('region_edit') else None}
        from model_workflow import wants_model,approved as model_approved,current_model
        from vfx_workflow import wants_vfx,approved as vfx_approved,current_output
        if wants_model(project):row['design_gate']=dict(required=not bool(current_model(project,asset)),accepted=model_approved(project,asset),kind='model')
        elif wants_vfx(project):row['design_gate']=dict(required=not bool(current_output(project,asset)),accepted=vfx_approved(project,asset),kind='vfx')
        for version in row['versions']:
            if version['current']:
                version.update(technical=technical,visual=visual,aesthetic=aesthetic,human=row['human'])
                row['preview_key']=version['preview_key']
        if asset.get('layout_binding'):
            binding=asset['layout_binding'];slot=binding.get('slot',{})
            row['layout_binding']={'slot_id':binding.get('slot_id'),'fit_policy':binding.get('fit_policy'),
                'target_size':binding.get('target_size'),'label':clean_text(slot.get('label',''),200),
                'native_pixel_size':slot.get('native_pixel_size'),'control_rect_design':slot.get('control_rect_design'),
                'shared_by_slots':slot.get('shared_by_slots'),'page_id':slot.get('page_id')}
        result['assets'].append(row)
    result['design_versions']=[_version(row,project.get('design_version'),'design') for row in project['design_versions']]
    result['design_version']=project.get('design_version')
    result['design_inputs']=[dict(_version(row,None,'design_input'),name=clean_text(row.get('name',''),180)) for row in project.get('design_inputs',[])]
    selected=project.get('design_input')
    if selected:result['design_input']={key:selected.get(key) for key in ('candidate_id','stage','selected_at','design_version_id')}
    result['selected_stage']=selected.get('stage') if selected else None
    for row in project['runs'][-100:]:
        result['runs'].append({'id':row['id'],'stage':clean_text(row['stage'],80),'asset_id':row.get('asset_id'),
            'activity_stage':clean_text(row.get('activity_stage') or row['stage'],80),
            'status':clean_text(row['status'],80),'started_at':row.get('started_at'),'ended_at':row.get('ended_at'),
            'error':clean_text(row.get('error',''),900),'stale':bool(row.get('stale')),
            'resolved':row.get('resolved'),'remote_outcome':row.get('remote_outcome'),
            'retry_authorization_id':row.get('retry_authorization_id'),
            'billing_route':clean_text(row.get('billing',{}).get('billing_route',''),80)})
    result['events']=[{'at':row.get('at'),'message':clean_text(row.get('message',''),1000)} for row in project['events'][-80:]]
    result['counts']={'assets':len(result['assets']),'with_image':sum(row['has_image'] for row in result['assets']),
        'expected_assets':expected,'remaining_to_plan':max(0,expected-len(result['assets'])) if expected is not None else None,
        'human_accepted':sum(row['human']['accepted'] for row in result['assets']),
        'technical_satisfied':sum(row['technical']['status']=='satisfied' for row in result['assets'])}
    try:
        from layout_contracts import get_preset,list_slots,get_binding
        preset=get_preset();config=project.get('layout_preset',{})
        binding=get_binding(project)
        result['layout']={'preset_id':preset['id'],'enabled':bool(config.get('enabled')),
            'default_canvas':preset['default_canvas'],'canvas':binding['slot']['canvas'] if binding else preset['default_canvas'],
            'canvas_page':config.get('canvas_page'),'canvas_origin':'saved_page' if config.get('canvas_page') else 'editor_new_project_default',
            'design_fit_policy':config.get('design_fit_policy','none'),
            'pages':[{'page_id':page['page_id'],'id':page['page_id'],'name':page['name'],'label':page['name'],'canvas':page['canvas']} for page in preset['pages']],
            'slots':[{key:slot.get(key) for key in ('slot_id','label','kind','page_id','native_pixel_size','control_rect_design','shared_by_slots','shared_slot_ids')}
                     for slot in list_slots(preset['id'],config.get('scope_page'))],
            'editor_import_accepted':False,'geometry_policy':'原资源路径和原生贴图像素保持；源布局、坐标和锚点不改写。'}
    except (ValueError,OSError,KeyError,TypeError) as exc:
        result['layout']={'enabled':bool(project.get('layout_preset',{}).get('enabled')),'error':clean_text(str(exc),500),'available':False}
    if inline_images:
        budget=512*1024
        current=[next((v for v in row['versions'] if v['current']),None) for row in result['assets']]
        current+= [row for row in result['design_versions'] if row['current']]
        current+= [row for row in result['design_inputs'] if selected and row['id']==selected['candidate_id']]
        for row in current:
            if not row or not row.get('preview_key'):continue
            kind,ident=row['preview_key'].split(':',1)
            try:
                data,_=resolve_image(store,pid,kind,ident,max_edge=220)
                if len(data)>48*1024:data,_=resolve_image(store,pid,kind,ident,max_edge=112)
                encoded=base64.b64encode(data).decode('ascii')
                if len(encoded)>budget:continue
                row['preview_data_url']='data:image/png;base64,'+encoded;budget-=len(encoded)
            except (ValueError,OSError,KeyError):row['preview_error']='图片缺失、无校验或已变化，请在映造核对。'
        result['inline_image_bytes']=512*1024-budget
    return result


def _image_record(project,kind,ident):
    if not isinstance(ident,str) or not re.fullmatch(r'[a-f0-9]{32}',ident):raise ValueError('图片编号无效。')
    if kind=='asset':rows=[version for asset in project['assets'] for version in asset['versions']]
    elif kind=='design':rows=project['design_versions']
    elif kind=='design_input':rows=project.get('design_inputs',[])
    elif kind=='attachment':rows=project['attachments']
    else:raise ValueError('图片类别无效。')
    selected=[row for row in rows if row['id']==ident]
    if len(selected)!=1:raise ValueError('图片不在此项目中。')
    row=selected[0]
    if row.get('demo') or not re.fullmatch(r'[a-fA-F0-9]{64}',str(row.get('sha256',''))):
        raise ValueError('图片是演示占位或缺少完整性校验，不能作为真实预览。')
    return row


def resolve_image(store,pid,kind,version_id,max_edge=1600):
    """Return a stripped PNG preview. No arbitrary file/URL selector is accepted."""
    if max_edge is not None and (type(max_edge) is not int or not 1<=max_edge<=8192):raise ValueError('预览尺寸无效。')
    project=store.get(pid);row=_image_record(project,kind,version_id)
    root=store.root.resolve();base=store.directory(pid)
    if base.resolve().parent!=root or base.is_symlink() or bool(getattr(base.lstat(),'st_file_attributes',0)&0x400):
        raise ValueError('项目目录不是当前工作区的实际目录。')
    path=store.file(pid,row['file'])
    current=path
    while current!=base:
        if current.is_symlink() or bool(getattr(current.lstat(),'st_file_attributes',0)&0x400):raise ValueError('预览不读取重解析点或符号链接。')
        current=current.parent
    if path.stat().st_size>40*1024*1024:raise ValueError('图片过大，预览未读取。')
    with path.open('rb') as stream:data=stream.read(40*1024*1024+1)
    if len(data)>40*1024*1024 or not hmac.compare_digest(hashlib.sha256(data).hexdigest(),row['sha256'].lower()):
        raise ValueError('图片缺失或被外部修改，请重新导入后查看。')
    from PIL import Image,ImageOps
    with Image.open(io.BytesIO(data)) as original:
        if original.width*original.height>40_000_000 or getattr(original,'n_frames',1)!=1:raise ValueError('不支持此图片预览。')
        image=ImageOps.exif_transpose(original).convert('RGBA')
    if max_edge is not None:image.thumbnail((max_edge,max_edge))
    output=io.BytesIO();image.save(output,format='PNG')
    return output.getvalue(),'image/png'


class ProjectPanelServer:
    """Private loopback, fixed project, bounded lifetime; no broad filesystem API."""
    def __init__(self,store,pid,run_info=None,html_path=None,on_pause=None,*,lifetime=7200,on_action=None,allowed_actions=(),desktop_mascot=None):
        store.get(pid)
        if not isinstance(lifetime,(int,float)) or not 0<lifetime<=7200:raise ValueError('看板会话时限无效。')
        self.store=store;self.pid=pid;self.run_info=run_info;self.on_pause=on_pause
        safe_actions={'panel_upload_begin','panel_upload_chunk','panel_upload_finish','set_design_input','clear_design_input',
            'panel_accept_asset','panel_export_project','panel_open_export','panel_set_layout_preset',
            'panel_bind_layout_canvas','panel_bind_layout_asset'}
        if set(allowed_actions)-safe_actions:raise ValueError('看板操作不在本机设计输入范围内。')
        self.on_action=on_action;self.allowed_actions=set(allowed_actions)
        self.desktop_mascot=desktop_mascot
        self.html_path=Path(html_path) if html_path else Path(__file__).with_name('production_panel.html')
        self.html=self.html_path.read_bytes()
        if len(self.html)>2*1024*1024:raise ValueError('看板资源过大。')
        self.token=secrets.token_urlsafe(32);self.lifetime=lifetime;self.started=None
        self._server=None;self._origin=None;self._thread=None;self._timer=None;self._close_guard=threading.Lock()
        self._closed=threading.Event()

    @property
    def origin(self):return self._origin
    @property
    def url(self):return self.origin+'/'+self.token+'/' if self._server else None
    @property
    def closed(self):return self._closed.is_set()
    def wait(self,timeout=None):return self._closed.wait(timeout)

    def state(self):
        state=project_state(self.store,self.pid,self.run_info)
        return self.desktop_mascot.decorate(state) if self.desktop_mascot else state

    def set_desktop_mascot(self,visible):
        def read():
            info=self.run_info() if callable(self.run_info) else self.run_info
            return mascot_activity(self.store,self.pid,info or {})
        return self.desktop_mascot.set_visible(self.pid,visible,read)

    def start(self):
        if self._server:return self
        if self.closed:raise ValueError('此看板已关闭，请新建看板会话。')
        panel=self
        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup();self.connection.settimeout(5)
            def log_message(self,*args):pass  # Never log private token URLs.
            def _reply(self,code,data,mime='application/json; charset=utf-8'):
                self.send_response(code);self.send_header('Content-Type',mime)
                self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store')
                self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Content-Type-Options','nosniff')
                self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
                self.end_headers();self.wfile.write(data)
            def _json(self,code,value):self._reply(code,json.dumps(value,ensure_ascii=False).encode('utf-8'))
            def send_error(self,code,message=None,explain=None):self._json(code,{'error':'请求无效。'})
            def _route(self,write=False):
                if self.client_address[0]!='127.0.0.1' or self.headers.get_all('Host')!=[panel.origin.removeprefix('http://')]:
                    self._json(403,{'error':'仅允许本机同源看板。'});return None
                origin=self.headers.get('Origin')
                if (origin and origin!=panel.origin) or (write and origin!=panel.origin):
                    self._json(403,{'error':'来源不匹配。'});return None
                if time.monotonic()-panel.started>panel.lifetime:
                    self._json(410,{'error':'本次看板已过期，请重新打开。'});return None
                parsed=urlsplit(self.path)
                if parsed.scheme or parsed.netloc or len(self.path)>4096:
                    self._json(404,{'error':'未找到。'});return None
                prefix='/'+panel.token+'/'
                if not parsed.path.startswith(prefix):self._json(404,{'error':'未找到。'});return None
                return parsed.path[len(prefix):],parse_qs(parsed.query,keep_blank_values=True)
            def do_GET(self):
                route=self._route()
                if route is None:return
                name,query=route
                try:
                    if name=='' and not query:self._reply(200,panel.html,'text/html; charset=utf-8')
                    elif name=='api/state' and not query:self._json(200,panel.state())
                    elif name=='api/image':
                        if set(query)-{'kind','version_id','thumbnail','original'} or any(len(values)!=1 for values in query.values()):raise ValueError()
                        kind=query.get('kind',['asset'])[0];ident=query.get('version_id',[''])[0]
                        original=query.get('original',['0'])[0];thumbnail=query.get('thumbnail',['1'])[0]
                        if original not in ('0','1') or thumbnail not in ('0','1'):raise ValueError()
                        edge=None if original=='1' else 220 if thumbnail=='1' else 1600
                        data,mime=resolve_image(panel.store,panel.pid,kind,ident,max_edge=edge)
                        self._reply(200,data,mime)
                    else:self._json(404,{'error':'未找到。'})
                except (ValueError,OSError,KeyError,TypeError):self._json(400,{'error':'无法提供此项目内容，请在映造检查文件和版本。'})
            def do_POST(self):
                route=self._route(write=True)
                if route is None:return
                name,query=route
                if name!='api/action' or query:self._json(404,{'error':'未找到。'});return
                if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0].strip()!='application/json':
                    self._json(415,{'error':'仅接受JSON显式操作。'});return
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=128*1024:raise ValueError()
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict) or set(body)-{'action','args'}:raise ValueError()
                    action=body.get('action');arguments=body.get('args',{})
                    if not isinstance(arguments,dict):raise ValueError()
                    if action=='pause' and not arguments:
                        if panel.on_pause:panel.on_pause(panel.pid)
                        else:panel.store.pause(panel.pid)
                        self._json(200,{'ok':True,'action':action,'state':panel.state()})
                    elif action=='close_panel' and not arguments:
                        self._json(200,{'ok':True,'action':action,'model_cancelled':False})
                        threading.Thread(target=panel.close,daemon=True).start()
                    elif action=='desktop_mascot' and panel.desktop_mascot:
                        if (arguments.get('project_id',panel.pid)!=panel.pid or
                            set(arguments)-{'project_id','visible'} or type(arguments.get('visible')) is not bool):raise ValueError()
                        self._json(200,{'ok':True,'action':action,'result':panel.set_desktop_mascot(arguments['visible'])})
                    elif isinstance(action,str) and action in panel.allowed_actions and panel.on_action:
                        if arguments.get('project_id',panel.pid)!=panel.pid or 'run_id' in arguments:raise ValueError()
                        arguments={key:value for key,value in arguments.items() if key!='project_id'}
                        value=panel.on_action(action,arguments)
                        # Callback is trusted application code; still never
                        # include its filesystem/credential-shaped fields.
                        def safe(value):
                            if isinstance(value,dict):return {str(k):safe(v) for k,v in value.items()
                                if str(k).lower() not in ('path','file','workspace','inbox')
                                and not str(k).lower().endswith(('_path','_file'))
                                and not any(word in str(k).lower() for word in ('token','credential','password','secret','api_key'))}
                            if isinstance(value,list):return [safe(v) for v in value]
                            return clean_text(value) if isinstance(value,str) else value
                        self._json(200,{'ok':True,'action':action,'result':safe(value),
                            'state':panel.state()})
                    else:raise ValueError()
                except (ValueError,OSError,KeyError,TypeError) as exc:
                    self._json(400,{'error':clean_text(str(exc),500) or '操作未完成，请刷新并核对当前状态。'})
            def do_OPTIONS(self):self._json(405,{'error':'不提供跨域访问。'})
        self._server=ThreadingHTTPServer(('127.0.0.1',0),Handler);self._server.daemon_threads=True
        self._origin='http://127.0.0.1:'+str(self._server.server_address[1])
        self.started=time.monotonic()
        self._thread=threading.Thread(target=self._server.serve_forever,kwargs={'poll_interval':.1},daemon=True)
        self._thread.start()
        self._timer=threading.Timer(self.lifetime,self.close);self._timer.daemon=True;self._timer.start()
        return self

    def close(self):
        with self._close_guard:
            if self._timer:self._timer.cancel();self._timer=None
            if self._server:
                server=self._server;self._server=None
                server.shutdown();server.server_close()
                if self._thread and self._thread is not threading.current_thread():self._thread.join(timeout=2)
                self._thread=None
            self._closed.set()
