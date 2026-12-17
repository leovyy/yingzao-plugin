"""Application operations shared by Web and MCP; all assets stay source-bound."""
import copy,hashlib,json,os,re,sqlite3,threading,time,uuid
from contextlib import closing,contextmanager
from pathlib import Path
from PIL import Image
from production_store import ProductionStore
from cutgen_workflow import CutgenSession
from open_source_jobs import sha,write
from live_workspace import database as visual_database

def _id(value,length=64):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{'+str(length)+'}',value):raise ValueError('编号无效。')
    return value

def rowspec(session,row):
    spec={k:copy.deepcopy(row[k]) for k in ('id','name','box','kind','opaque_rect','z_order','control_id','state','nine_slice','target_rect','ui_metadata')}
    spec.update(row.get('requirements',{}))
    if row.get('imported_source'):spec['imported_source']=copy.deepcopy(row['imported_source'])
    if row.get('mask_file'):
        file=session.folder/row['mask_file']
        if sha(file)!=row['mask_sha256']:raise ValueError('蒙版指纹变化。')
        spec.update(mask_png=file.read_bytes(),mask_method=row.get('mask_method','manual'))
    return spec

class Workbench:
    def __init__(self,data_root):
        self.root=Path(data_root).resolve();self.root.mkdir(parents=True,exist_ok=True);self.store=ProductionStore(self.root);self.visual_db=visual_database(self.root)
        self.db=self.root/'workbench.sqlite3';self.lock=threading.RLock();self.mutation_lock=threading.RLock();self.active_file=self.root/'workbench-selection.json';self.files={};self.workers=set();self.closed=threading.Event()
        self.files_lock=threading.RLock()
        self.active={}
        if self.active_file.is_file():self.active=json.loads(self.active_file.read_text(encoding='utf-8'))
        with self.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY,updated REAL NOT NULL,document TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS host_requests (id TEXT PRIMARY KEY,updated REAL NOT NULL,status TEXT NOT NULL,document TEXT NOT NULL)')
    @contextmanager
    def connection(self):
        db=sqlite3.connect(self.db,timeout=15)
        try:
            with db:yield db
        finally:db.close()
    def select(self,**values):
        with self.lock:
            previous=self.active.get('project_id');target=values.get('project_id',previous)
            views=self.root/'project-views.json'
            if previous and target!=previous:
                try:saved=json.loads(views.read_text(encoding='utf-8'))
                except (OSError,ValueError):saved={}
                saved[previous]=copy.deepcopy(self.active);write(views,saved)
            self.active.update(values);write(self.active_file,self.active)
    def session(self,ident=None):
        ident=_id(ident or self.active.get('session_id'));folder=self.root/'slicing'/ident
        if not (folder/'session.sqlite3').is_file():raise ValueError('切图会话不存在，请先导入设计图。')
        return CutgenSession(folder)
    def source(self,path):
        path=Path(path).resolve(strict=True)
        if not path.is_file() or not path.is_relative_to(self.root):raise ValueError('文件不在映造已保存的素材中。')
        return path
    def register_file(self,path,expected_sha256=None):
        path=self.source(path);stat=path.stat()
        if expected_sha256 is not None and (not isinstance(expected_sha256,str) or not re.fullmatch('[a-f0-9]{64}',expected_sha256)):raise ValueError('素材绑定需要有效SHA256。')
        # Trusted recorded artifacts can register a link without rereading a
        # multi-hundred-MB archive on each UI poll. file() verifies its complete
        # bytes before any GET/download; this is not an acceptance shortcut.
        fingerprint=expected_sha256 if expected_sha256 is not None else sha(path);ident=hashlib.sha256((str(path)+'|'+fingerprint).encode()).hexdigest()[:32]
        with self.files_lock:self.files[ident]=(path,stat.st_mtime_ns,stat.st_size,fingerprint)
        return ident
    def file(self,ident):
        _id(ident,32)
        with self.files_lock:entry=self.files.get(ident)
        if not entry:raise ValueError('此素材链接已失效，请刷新。')
        path,stamp,size,fingerprint=entry;path=self.source(path);stat=path.stat()
        if (stat.st_mtime_ns,stat.st_size)!=(stamp,size) or sha(path)!=fingerprint:raise ValueError('素材已经更新，请刷新后读取当前版本。')
        return path
    def import_image(self,path,expected_sha=None):
        from design_slicer import load_image
        source=Path(path).resolve(strict=True)
        if source.stat().st_size>40*1024*1024:raise ValueError('设计图超过40MiB。')
        key=sha(source)
        if expected_sha and key!=expected_sha:raise ValueError('所选原图指纹变化。')
        load_image(source)
        session=CutgenSession(self.root/'slicing'/key,source);self.select(session_id=key,asset_id=None,view='source')
        candidate_id=None;pid=self.active.get('project_id')
        if pid:
            project=self.store.get(pid)
            if not project.get('execution_context') and not self.store.execution_lease(pid):
                from design_inputs import import_design_images
                report=import_design_images(self.store,pid,[source])
                if report['added']:candidate_id=report['added'][0]['id']
                elif report['duplicates']:candidate_id=report['duplicates'][0].get('candidate_id')
                if not candidate_id and report['errors']:raise ValueError('原图已保存，关联设计候选未完成：'+str(report['errors'][0].get('message','请核对输入')))
                self.select(project_design_candidate_id=candidate_id)
            else:self.select(project_id=None,project_design_candidate_id=None)
        return dict(session_id=key,source_size=session.read()['source_size'],source_sha256=key,design_candidate_id=candidate_id,model_calls=0)
    def upload_image(self,data,name='设计图.png'):
        if not isinstance(data,bytes) or not 0<len(data)<=40*1024*1024:raise ValueError('设计图大小无效。')
        key=hashlib.sha256(data).hexdigest();folder=self.root/'host-inbox';folder.mkdir(exist_ok=True);path=folder/('design-'+key+Path(name).suffix.lower())
        if path.exists() and sha(path)!=key:raise ValueError('保存的原图发生变化。')
        if not path.exists():temp=path.with_suffix('.upload');temp.write_bytes(data);temp.replace(path)
        return self.import_image(path,key)
    def upload_reference(self,pid,data,name='参考图.png'):
        import io
        from creation_workflows import editable
        if not isinstance(data,bytes) or not 0<len(data)<=24*1024*1024:raise ValueError('参考图最多24MiB。')
        with self.mutation_lock:
            editable(self.store,self.store.get(pid))
            key=hashlib.sha256(data).hexdigest();folder=self.root/'host-inbox';folder.mkdir(exist_ok=True)
            path=folder/('reference-'+key+Path(name).suffix.lower())
            with Image.open(io.BytesIO(data)) as im:
                if im.width*im.height>40_000_000 or getattr(im,'n_frames',1)!=1:raise ValueError('请选择单张静态参考图。')
                im.load()
                if not path.exists():path.write_bytes(data)
                elif sha(path)!=key:raise ValueError('参考图原件发生变化。')
                project=self.store.add_images(pid,[im],role='reference')
            return dict(project_id=pid,input_revision=project['input_revision'],original_sha256=key)
    def insert_asset(self,data,name,session_id,revision,source_sha256):
        with self.mutation_lock:
            session=self.session(session_id)
            result=session.insert_asset(data,name,revision,source_sha256)
            self.select(session_id=session_id,asset_id=result['asset_id'],view='candidate')
            return result

    def operation(self,action,inputs,*,ident=None,actor=None):
        ident=ident or uuid.uuid4().hex
        with self.lock:
            with self.connection() as db:
                old=db.execute('SELECT document FROM operations WHERE id=?',(ident,)).fetchone()
                if old:
                    value=json.loads(old[0])
                    if value['action']!=action or value['inputs']!=inputs:raise ValueError('操作编号已绑定另一输入。')
                    if value['status'] in ('completed','failed','running'):return value
                from production_store import _process_state
                value=dict(id=ident,action=action,inputs=inputs,actor=actor or {'kind':'user','name':'你'},status='running',started_at=time.time(),owner=dict(pid=os.getpid(),started=_process_state(os.getpid())[1]))
                db.execute('INSERT OR REPLACE INTO operations VALUES (?,?,?)',(ident,time.time(),json.dumps(value,ensure_ascii=False)))
        try:
            if action in ('task_review','human_review','model_permission','reroute_pending') and value['actor'].get('kind')!='user':raise ValueError('人工审核和额外权限只能由用户操作。')
            if action=='set_companion_persona' and value['actor'].get('kind')!='user':raise ValueError('说话风格只能由用户操作。')
            with self.mutation_lock:result=self._perform(action,copy.deepcopy(inputs),ident,value['actor'])
            value.update(status='completed',result=result)
        except Exception as exc:value.update(status='failed',error=str(exc)[:1500])
        value['finished_at']=time.time();value['wall_seconds']=value['finished_at']-value['started_at']
        with self.connection() as db:db.execute('UPDATE operations SET updated=?,document=? WHERE id=?',(time.time(),json.dumps(value,ensure_ascii=False),ident))
        return value
    def async_operation(self,action,inputs):
        ident=uuid.uuid4().hex
        def execute():
            try:self.operation(action,inputs,ident=ident)
            finally:
                with self.lock:self.workers.discard(threading.current_thread())
        worker=threading.Thread(target=execute,daemon=True,name='Xiaoying-'+action)
        with self.lock:self.workers.add(worker)
        worker.start()
        return dict(operation_id=ident,status='queued')
    def _perform(self,action,args,operation_id,actor=None):
        from workflow_visual import record
        if action=='set_companion_persona':
            from companion_persona import save as save_persona
            result=save_persona(self.root,args)
        elif action=='work_library':
            from work_library import catalog
            result=catalog(self)
        elif action=='set_task_concurrency':
            from workflow_admission import configure
            result=configure(self,args.get('max_active','auto'))
        elif action=='start_work_plans':
            from workflow_engine import start_many
            result=start_many(self,args['project_ids'])
        elif action=='set_execution_mode':
            from execution_policy import set_mode
            result=set_mode(self,args['project_id'],args['mode'],args['expected_revision'])
        elif action=='reconcile_configured_job':
            from configured_production import reconcile_job
            result=reconcile_job(self,args['project_id'],args['reason'])
        elif action=='set_pixel_edit':
            from pixel_contract import contract
            from project_region_edit import _idle
            spec=contract(args['contract']);pid=args['project_id'];aid=args['asset_id']
            def update(doc):
                asset=self.store.asset(doc,aid);_idle(self.store,doc,asset)
                if asset['revision']!=args['expected_revision']:raise ValueError('素材已变化，请刷新。')
                asset['pixel_edit']=spec;asset['revision']+=1
                doc['input_revision']+=1
            self.store.change(pid,update);result=dict(model_calls=0)
        elif action=='set_pixel_checks':
            from pixel_contract import checks_contract
            from delivery_validation import selected_version
            from region_edit import png_image
            from project_region_edit import _idle
            pid=args['project_id'];aid=args['asset_id'];project=self.store.get(pid);asset=self.store.asset(project,aid)
            version=selected_version(asset)
            if not version:raise ValueError('请先绑定原尺寸实际图片，再声明像素检查范围。')
            size=png_image(self.store.file(pid,version['file']).read_bytes()).size
            spec=checks_contract(args['contract'],size)
            def update(doc):
                row=self.store.asset(doc,aid);_idle(self.store,doc,row)
                if row['revision']!=args['expected_revision']:raise ValueError('素材已变化，请刷新。')
                if spec.get('source_version_id') and not any(v['id']==spec['source_version_id'] for v in row['versions']):raise ValueError('原版本不属于本素材。')
                row.update(pixel_checks=spec,revision=row['revision']+1);doc['input_revision']+=1
            self.store.change(pid,update);result=dict(model_calls=0)
        elif action=='local_pixel_edit':
            from pixel_contract import apply
            result=apply(self.store,args['project_id'],args['asset_id'],args['contract'],operation_id)
        elif action=='agent_task_review':
            from task_review import complete_agent
            result=complete_agent(self,args,operation_id,review_request=(actor or {}).get('source_message_id'))
        elif action=='run_agent_task_review':
            from task_review import run_agent_review
            result=run_agent_review(self,args['project_id'],review_request=(actor or {}).get('source_message_id'))
        elif action=='retry_image_configured':
            from image_attempts import configured_retry
            result=configured_retry(self,args['project_id'],args['job_id'],args['attempt_id'],args['reason'])
        elif action=='set_work_plan':
            from workflow_engine import set_plan
            result=set_plan(self,args['project_id'],args['plan'],args.get('expected_revision'))
        elif action=='start_work_plan':
            from workflow_engine import start
            result=start(self,args['project_id'],backend=args.get('backend'))
        elif action=='control_work_plan':
            from workflow_engine import control
            result=control(self,args['project_id'],args['command'])
        elif action=='work_plan_shortcut':
            from workflow_engine import shortcut
            result=shortcut(self,args['project_id'],args['command'])
        elif action=='set_creation_workflow':
            from creation_workflows import set_recipe
            project=set_recipe(self.store,args['project_id'],args['kind'],args.get('expected_revision'));result=dict(project_id=project['id'],input_revision=project['input_revision'])
        elif action=='append_asset_matrix':
            from asset_matrix import append
            result=append(self.store,args['project_id'],args['matrix'],args.get('expected_revision'))
        elif action=='set_quality_policy':
            from production_optimization import set_policy
            result=set_policy(self.store,args['project_id'],args['candidate_count'])
        elif action=='attach_story_context':
            from creation_workflows import attach_story
            project=attach_story(self.store,args['project_id'],args['context'],args.get('expected_revision'));result=dict(project_id=project['id'],sha256=project['story_context']['sha256'],source=project['story_context']['source'])
        elif action=='reroute_pending':
            from configured_production import reroute_pending
            result=reroute_pending(self,args,operation_id)
        elif action=='continue_production':
            from configured_production import continue_production
            result=continue_production(self,args,operation_id)
        elif action in ('prepare_motion','export_creation'):
            from creative_delivery import prepare_motion,export_creation
            result=(prepare_motion if action=='prepare_motion' else export_creation)(self,args['project_id'])
        elif action=='quick_process':
            from pet_workflow import submit
            paths=args.get('paths') or [str(self.session(args.get('session_id')).folder/'source.png')]
            result=submit(self,args['tool'],paths,args.get('project_id',self.active.get('project_id')),ident=operation_id,display_names=args.get('display_names'))
        elif action=='quick_cancel':
            from pet_workflow import cancel
            result=cancel(self,args['job_id'])
        elif action=='quick_restart':
            from pet_workflow import restart
            result=restart(self,args['job_id'])
        elif action=='task_repair':
            if args:raise ValueError('一键修复无需额外参数。')
            from progress_hub import repair
            result=repair(self)
        elif action=='quick_control':
            from pet_workflow import control
            result=control(self,args['command'],args.get('job_id'))
        elif action=='quick_defaults':
            from pet_workflow import set_defaults
            result=set_defaults(self.root,args['tool'],args.get('values',{}))
        elif action=='task_overview':
            from pet_workflow import presentation
            result=dict(projects=[{k:p[k] for k in ('id','title','phase','updated_at')} for p in self.store.list()],quick_work= presentation(self))
        elif action in ('open_design','import_image'):result=self.import_image(args['image_path'],args.get('sha256'))
        elif action=='open_session':
            session=self.session(args['session_id']);pid=args.get('project_id') or self.active.get('project_id');candidate=None
            if pid:
                project=self.store.get(pid);source_sha=session.read()['source_sha256'];candidate=next((r for r in project.get('design_inputs',[]) if r.get('original_sha256')==source_sha or r.get('sha256')==source_sha),None)
                if not candidate and not args.get('project_id'):pid=None
            self.select(project_id=pid,project_design_candidate_id=candidate['id'] if candidate else None,session_id=args['session_id'],asset_id=args.get('asset_id'),view='candidate' if args.get('asset_id') else 'source');result=dict(session_id=args['session_id'])
        elif action in ('add_slice','edit_slice','delete_slice'):
            session=self.session(args.get('session_id'));doc=session.read();rows=[rowspec(session,r) for r in doc['regions']]
            if args.get('source_sha256') and args['source_sha256']!=doc['source_sha256']:raise ValueError('当前设计图与操作目标不同。')
            if args.get('expected_revision') is not None and args['expected_revision']!=doc['revision']:raise ValueError('会话已更新，请刷新后继续本次编辑。')
            if action=='add_slice':
                name=args.get('name') or '素材 '+str(len(rows)+1);same=next((r for r in rows if r['name']==name),None)
                if same:
                    if same.get('ui_metadata',{}).get('operation_id')==operation_id:return dict(asset_id=same['id'],session_id=session.folder.name,idempotent=True)
                    raise ValueError('同名素材已存在，请选中原件继续编辑。')
                row=dict(name=name,box=args['box'],opaque_rect=args.get('opaque_rect',False),ui_metadata=dict(enabled=True,operation_id=operation_id))
                for key in ('kind','occluded','baked_text','missing_state','hidden_layer','unknown_alpha','shape_mismatch','nine_slice','control_id','state','target_rect'):
                    if key in args:row[key]=args[key]
                rows.append(row)
            else:
                row=next((r for r in rows if r['id']==args['asset_id']),None)
                if not row:raise ValueError('素材已不存在。')
                if action=='delete_slice':rows.remove(row)
                else:
                    for key,value in args.get('changes',{}).items():
                        if key not in ('name','box','z_order','opaque_rect','occluded','baked_text','missing_state','hidden_layer','unknown_alpha','shape_mismatch','nine_slice','control_id','state','target_rect'):raise ValueError('不可修改的素材字段。')
                        row[key]=value
                    if row.get('imported_source') and 'box' in args.get('changes',{}):
                        x,y,x1,y1=row['box'];row['target_rect']=[x,y,x1-x,y1-y]
            with session.edit_scope({'add_slice':'拖框添加素材','edit_slice':'修改素材范围与属性','delete_slice':'移除素材'}[action],doc['revision']):
                saved=session.set_regions(rows);saved=session.make_candidates()
            asset=next((r for r in saved['regions'] if r['name']==row.get('name')),saved['regions'][0] if saved['regions'] else None)
            self.select(session_id=session.folder.name,asset_id=asset['id'] if asset else None,view='source' if action=='add_slice' or not asset else 'candidate');result=dict(session_id=session.folder.name,asset_id=asset['id'] if asset else None,revision=saved['revision'],model_calls=0)
        elif action=='reset_slice_mask':
            session=self.session(args.get('session_id'));doc=session.read()
            if args['source_sha256']!=doc['source_sha256']:raise ValueError('原图已切换，未恢复。')
            rows=[rowspec(session,r) for r in doc['regions']];row=next((r for r in rows if r['id']==args['asset_id']),None)
            if not row:raise ValueError('素材已不存在。')
            row.pop('mask_png',None);row.pop('mask_method',None)
            with session.edit_scope('恢复原像素裁切',args['expected_revision']):
                session.set_regions(rows);saved=session.make_candidates([row['id']])
            result=dict(asset_id=row['id'],revision=saved['revision'],model_calls=0)
        elif action in ('undo_slice','redo_slice'):
            session=self.session(args.get('session_id'));result=session.restore_history(args['expected_revision'],redo=action=='redo_slice');doc=session.read()
            asset=next((r for r in doc['regions'] if r['id']==self.active.get('asset_id')),doc['regions'][0] if doc['regions'] else None)
            self.select(asset_id=asset['id'] if asset else None,view='source')
        elif action=='close_design':
            if 'expected_session_id' in args and args['expected_session_id']!=self.active.get('session_id'):raise ValueError('当前画布已切换，未关闭另一张图。')
            if 'expected_project_id' in args and args['expected_project_id']!=self.active.get('project_id'):raise ValueError('当前任务已切换，未关闭另一项任务。')
            self.select(project_id=None,session_id=None,asset_id=None,result_file=None,project_preview=None,asset_package=None,view='source');result=dict(closed=True,files_deleted=False,model_calls=0)
        elif action=='select_slice':
            session=self.session(args.get('session_id'));row=next((r for r in session.read()['regions'] if r['id']==args.get('asset_id') or r['name']==args.get('name')),None)
            if not row:raise ValueError('素材不存在。')
            self.select(asset_id=row['id'],view='candidate');result=dict(asset_id=row['id'])
        elif action in ('reconstruct','export_slices'):
            session=self.session(args.get('session_id'));session.make_candidates();stats=session.reconstruction();self.select(view='reconstructed')
            result=dict(session_id=session.folder.name,comparison=stats,model_calls=0)
            if action=='export_slices':
                parent=Path(args.get('directory') or self.root/'exports').resolve();parent.mkdir(parents=True,exist_ok=True);out=session.export(parent,require_alpha=args.get('require_alpha',False));result.update(directory=str(out),candidate_only=bool(stats['unresolved']))
        elif action in ('prepare_slice_completion','fail_slice_completion','apply_slice_completion','review_slice_completion','generate_slice_completion','adapt_slice_completion'):
            import slice_completion
            session=self.session(args.get('session_id'));params={k:v for k,v in args.items() if k!='session_id'}
            if action=='generate_slice_completion':
                if params.pop('backend',None)!='configured_api':raise ValueError('须明确选择软件生图服务；不会自动切换模型来源。')
                result=slice_completion.generate_configured(self,session,operation_id=operation_id,**params)
            else:
                method={'prepare_slice_completion':'prepare','fail_slice_completion':'failed','apply_slice_completion':'apply','review_slice_completion':'review','adapt_slice_completion':'adapt_return'}[action]
                result=getattr(slice_completion,method)(session,**params)
            self.select(asset_id=args['asset_id'],view='candidate')
        elif action in ('segment_slice','paint_mask'):
            from asset_segmentation import segment_row,encode_mask,decode_mask,paint_mask
            session=self.session(args.get('session_id'));doc=session.read();row=next((r for r in doc['regions'] if r['id']==args['asset_id']),None)
            if not row:raise ValueError('素材不存在。')
            if args.get('expected_revision') is not None and args['expected_revision']!=doc['revision']:raise ValueError('蒙版基准已在另一窗口更新，未覆盖。')
            if args.get('source_sha256') and args['source_sha256']!=doc['source_sha256']:raise ValueError('原图已切换，未修改蒙版。')
            if action=='segment_slice' and row.get('imported_source'):raise ValueError('插入素材已保留自身透明通道，请用画笔精修其蒙版。')
            spec=rowspec(session,row)
            with Image.open(session.folder/'source.png') as image:image=image.convert('RGBA')
            if action=='segment_slice':
                for key in ('foreground_points','background_points','polygon'):
                    if key in args:spec[key]=args[key]
                mask=segment_row(image,spec,backend=args.get('backend','intelligent'));method=mask.info.get('segmentation_method','manual')
            else:
                size=(row['box'][2]-row['box'][0],row['box'][3]-row['box'][1]);mask=decode_mask(spec['mask_png'],size) if spec.get('mask_png') else Image.new('L',size,255)
                mask=paint_mask(mask,args['points'],radius=args.get('radius',8),keep=args.get('keep',True));method='manual'
            spec.update(mask_png=encode_mask(mask),mask_method=method);rows=[spec if r['id']==row['id'] else rowspec(session,r) for r in doc['regions']]
            with session.edit_scope('修改透明蒙版',doc['revision']):session.set_regions(rows);session.make_candidates()
            self.select(asset_id=row['id'],view='candidate');result=dict(asset_id=row['id'],model_calls=0)
        elif action=='create_project':
            backend=args.get('backend','auto')
            if backend not in ('auto','configured_api','host_session','connected_model'):raise ValueError('制作来源无效。')
            if backend=='connected_model':
                from execution_policy import require_connected_model
                require_connected_model()
            delivery={'images':'images','models':'model3d','vfx':'vfx'}.get(args.get('kind','images'))
            if not delivery:raise ValueError('交付类型无效。')
            from creation_workflows import CATALOG,resolve,set_recipe
            workflow=args.get('workflow','auto')
            if workflow not in ('auto',*CATALOG):raise ValueError('创作类型无效。')
            matrix=args.get('matrix')
            candidate_count=args.get('candidate_count',1)
            if type(candidate_count) is not int or not 1<=candidate_count<=2:raise ValueError('新任务每件初选候选为1～2张，共用默认两张图片预算。')
            if matrix:
                from asset_matrix import expand
                if delivery!='images':raise ValueError('素材矩阵目前用于图片素材任务。')
                expand(matrix)
            project=self.store.create(args.get('requirement',''),args.get('title'))
            book_context=getattr(self,'mozhou_book',None)
            if actor and actor.get('source_message_id'):
                from task_conversation import find_message
                original_message=find_message(self,actor['source_message_id']) or {}
                book_context=original_message.get('mozhou_book') or book_context
            if book_context:
                from mozhou_integration import link_book_project
                link_book_project(self,project['id'],book_context)
            self.store.change(project['id'],lambda doc:doc.update(initial_requirement=project['requirement'],production_backend=backend))
            project=self.store.update_input(project['id'],requirement=project['requirement'],title=project['title'],style=project['style'],settings=dict(project['settings'],delivery=delivery))
            project=set_recipe(self.store,project['id'],workflow)
            from production_optimization import set_policy
            set_policy(self.store,project['id'],candidate_count)
            if matrix:
                from asset_matrix import append
                append(self.store,project['id'],matrix)
                project=self.store.get(project['id'])
            if delivery=='images' and resolve(project)['kind'] in ('image','posters','novel'):
                self.store.update_input(project['id'],requirement=project['requirement'],title=project['title'],
                                        style=project['style'],settings=dict(project['settings'],design_size='1536x864'))
            from task_conversation import ensure_project_brief
            brief=ensure_project_brief(self,project['id'],message_id=operation_id,attachments=args.get('attachments'))
            self.select(project_id=project['id'],session_id=None,asset_id=None,view='project');result=dict(project_id=project['id'],message_id=brief['id'])
        elif action in ('show_project','select_project'):
            project=self.store.get(args['project_id']);restored={}
            if action=='select_project':
                try:restored=json.loads((self.root/'project-views.json').read_text(encoding='utf-8')).get(project['id'],{})
                except (OSError,ValueError):pass
            selection=dict(project_id=project['id'],project_design_candidate_id=project.get('design_input',{}).get('candidate_id') if project.get('design_input') else None,project_asset_id=args.get('asset_id'),session_id=None,asset_id=None,view='project')
            selection.update({k:v for k,v in restored.items() if k in ('session_id','asset_id','view','project_preview','project_design_candidate_id')})
            self.select(**selection);result=dict(project_id=project['id'])
        elif action=='select_project_image':
            from production_panel import _image_record
            project=self.store.get(self.active['project_id']);_image_record(project,args['kind'],args['version_id'])
            self.select(project_design_candidate_id=args['version_id'] if args['kind']=='design_input' else self.active.get('project_design_candidate_id'),project_preview='p/'+project['id']+'/'+args['kind']+'/'+args['version_id'],view='project');result=dict(preview=self.active['project_preview'])
        elif action=='show_result':
            path=self.source(args['image_path']);self.select(result_file=str(path),result_title=args.get('title','实际原返'),view='result');result=dict(file_id=self.register_file(path))
        elif action=='show_step':self.select(step_message=str(args.get('message',''))[:1000]);result=dict(displayed_message=self.active['step_message'])
        elif action=='show_assets':
            folder=self.source(Path(args['directory'])/'manifest.json').parent;self.select(asset_package=str(folder),view='package');result=dict(directory=str(folder))
        elif action=='connect_editor':
            from editor_runtime import configure
            result=configure(self.root,args['workspace'])
        elif action.startswith('gimp_'):
            import gimp_bridge
            method={'gimp_configure':gimp_bridge.configure,'gimp_status':gimp_bridge.status,'gimp_submit':gimp_bridge.submit,'gimp_apply':gimp_bridge.apply}.get(action)
            if method is None:raise ValueError('未支持的 GIMP 操作。')
            result=method(self.root,**args)
        elif action=='restore_design':
            import image_restoration
            session=self.session(args.get('session_id'));doc=session.read();source=session.folder/'source.png'
            if args.get('source_sha256')!=doc['source_sha256']:raise ValueError('清晰化目标原图已切换。')
            self.select(view='source',asset_id=None)
            result=image_restoration.submit(self.root,source,sha(source),args.get('protected_boxes'))
            result.update(session_id=session.folder.name,original_sha256=doc['source_sha256'])
            self.select(restoration_directory=result['directory'],restoration_session_id=session.folder.name,view='restoration')
        elif action in ('preview_restoration','adopt_restoration'):
            import image_restoration
            session=self.session(args.get('session_id'));doc=session.read()
            if session.folder.name!=self.active.get('restoration_session_id'):raise ValueError('当前设计尚无清晰化候选。')
            folder=self.source(Path(self.active['restoration_directory'])/'receipt.json').parent
            receipt=image_restoration.validate_output(folder)
            if receipt['request']['source_sha256']!=sha(session.folder/'source.png'):raise ValueError('候选不属于当前原图。')
            result=dict(directory=str(folder),receipt=receipt,model_calls=0)
            if action=='preview_restoration':self.select(view='restoration')
            else:
                if args.get('source_sha256')!=doc['source_sha256'] or args.get('candidate_sha256')!=receipt['candidate_sha256']:raise ValueError('采用目标指纹不符。')
                key=receipt['candidate_sha256'];target=CutgenSession(self.root/'slicing'/key,folder/'candidate.png')
                if key==session.folder.name:raise ValueError('候选与原图相同，无需建立新版本。')
                if not target.read()['regions'] and doc['regions']:
                    target.set_regions([rowspec(session,r) for r in doc['regions']]);target.make_candidates()
                write(target.folder/'restoration-origin.json',dict(original_session=session.folder.name,original_sha256=doc['source_sha256'],receipt=receipt))
                self.select(project_id=None,project_design_candidate_id=None,session_id=key,asset_id=None,view='source')
                result.update(session_id=key,original_preserved=True)
        elif action=='configure_codex_delivery':
            from agent_delivery import configure
            result=configure(self.root,args['target'])
        elif action=='register_host':
            import sys
            if not getattr(sys,'frozen',False):raise ValueError('当前为源码验证窗口，请在安装版使用一键登记；可复制连接配置单独测试。')
            from host_connections import register
            result=dict(message=register(self.root,args['kind']))
        elif action=='editor_from_slices':
            result=self.editor_from_slices(args)
        elif action=='prepare_editor_assets':
            from editor_handoff import prepare_assets
            result=prepare_assets(self.root,**args);self.select(asset_package=result['directory'],view='package')
        elif action=='prepare_editor_page':
            from editor_handoff import create_page
            result=create_page(self.root,**args)
        elif action=='check_editor_page':
            from editor_runtime import convert_and_check
            folder=self.source(Path(args['handoff_directory'])/'handoff.json').parent;handoff=json.loads((folder/'handoff.json').read_text(encoding='utf-8'));result=convert_and_check(self.root,handoff,open_editor=args.get('open_editor',False));self.select(result_file=result['render'],result_title='运行时对照',view='result')
        elif action=='select_design_stage':
            from design_inputs import set_design_input
            project=self.store.get(args['project_id'])
            if project.get('execution_context') or self.store.execution_lease(project['id']):raise ValueError('此任务已有宿主执行，请在任务会话明确修改设计用途，由原宿主沿用原run处理。')
            updated=set_design_input(self.store,project['id'],args['candidate_id'],args['stage']);self.select(project_id=project['id'],project_design_candidate_id=args['candidate_id']);result=dict(stage=updated['design_input']['stage'],model_calls=0)
        elif action=='generate_design':
            from configured_production import request_design
            result=request_design(self,args,operation_id)
        elif action=='human_review':
            from human_review import decide
            result=decide(self,args,operation_id)
        elif action=='task_review':
            from task_review import decide
            result=decide(self,args,operation_id)
        elif action=='model_permission':
            if type(args.get('accept')) is not bool:raise ValueError('请选择允许或拒绝。')
            with self.lock:
                pending=getattr(self,'model_permissions',{}).get(args['id'])
                if not pending:raise ValueError('权限请求已结束。')
                pending['decision']=args['accept'];pending['event'].set()
            result=dict(message='本次权限选择已返回模型。')
        elif action=='host_request':
            project=self.store.get(args['project_id']);request=dict(id=uuid.uuid4().hex,project_id=project['id'],kind=args.get('kind','start'),inputs=args.get('inputs',{}),created_at=time.time(),status='pending')
            with self.connection() as db:db.execute('INSERT INTO host_requests VALUES (?,?,?,?)',(request['id'],time.time(),'pending',json.dumps(request,ensure_ascii=False)))
            self.select(project_id=project['id']);result=dict(request_id=request['id'],status='waiting_host',message='等待真实宿主领取；尚未调用模型。')
        else:raise ValueError('不支持的工作台操作。')
        record(self.root,action,'needs_review' if action in ('add_slice','segment_slice','paint_mask') else 'completed',{'add_slice':'原像素素材候选已切出','reconstruct':'实际回贴差分已保存'}.get(action,'工作台操作已保存'))
        return result
    def pending_commands(self):
        with closing(sqlite3.connect(self.visual_db,timeout=2)) as db:
            rows=db.execute("SELECT id,status,document,result FROM commands WHERE status IN ('queued','executed') ORDER BY created LIMIT 30").fetchall()
        return [dict(id=r[0],status=r[1],**json.loads(r[2]),result=json.loads(r[3]) if r[3] else None) for r in rows]
    def execute_command(self,ident):
        _id(ident,32)
        with closing(sqlite3.connect(self.visual_db,timeout=2)) as db:row=db.execute('SELECT status,document FROM commands WHERE id=?',(ident,)).fetchone()
        if not row:raise ValueError('界面操作不存在。')
        command=json.loads(row[1]);op=self.operation(command['action'],command['inputs'],ident=ident,actor=command.get('actor') or {'kind':'ai','name':'AI 原生接口'})
        if op['status']=='running':return op
        status='executed' if op['status']=='completed' else 'failed';result=dict(op.get('result',dict(error=op.get('error','操作未完成'))))
        result['display_target']=copy.deepcopy(self.active)
        with closing(sqlite3.connect(self.visual_db,timeout=2)) as db,db:
            if status=='executed':db.execute("UPDATE commands SET status='superseded' WHERE status='executed' AND id<>?",(ident,))
            db.execute('UPDATE commands SET status=?,result=? WHERE id=?',(status,json.dumps(result,ensure_ascii=False),ident))
        return op
    def acknowledge(self,ident,client_id,display=None):
        _id(ident,32);_id(client_id,32)
        if not isinstance(display,dict) or display.get('visible') is not True or any(type(display.get(k)) is not int or display[k]<=0 for k in ('width','height')):raise ValueError('工作台需要实际画布展示回执；版本更新后请刷新页面。')
        if display.get('session_id')!=self.active.get('session_id') or display.get('view')!=self.active.get('view'):raise ValueError('当前工作现场已切换，不能确认原操作已展示。')
        snapshot=self.snapshot();session=snapshot.get('session');expected=None;view=self.active.get('view')
        if session:
            if view=='source':expected=session.get('source_file')
            elif view=='candidate':expected=next((r.get('output',{}).get('file_id') for r in session['regions'] if r['id']==self.active.get('asset_id')),None)
            elif view=='reconstructed':expected=session.get('reconstructed_file')
            elif view=='difference':expected=session.get('difference_file')
        if view=='restoration':expected=(snapshot.get('restoration') or {}).get('file_id')
        if view=='result':expected=snapshot.get('result_file')
        if expected and display.get('image_file')!=expected:raise ValueError('当前图片尚未完成展示，请等待素材载入。')
        with closing(sqlite3.connect(self.visual_db,timeout=2)) as db,db:
            row=db.execute('SELECT status,result FROM commands WHERE id=?',(ident,)).fetchone()
            if not row or row[0] not in ('executed','shown'):raise ValueError('操作尚未执行，不能声称已展示。')
            result=json.loads(row[1] or '{}')
            if result.get('display_target',self.active)!=self.active:raise ValueError('该步骤已被后续操作替代，未虚报为已展示。')
            result.update(visible=True,view='web-workbench',client_id=client_id,shown_at=time.time(),display=display);db.execute("UPDATE commands SET status='shown',result=? WHERE id=?",(json.dumps(result,ensure_ascii=False),ident))
        return dict(command_id=ident,status='shown',result=result)
    def presence(self,client_id):
        _id(client_id,32)
        with closing(sqlite3.connect(self.visual_db,timeout=2)) as db,db:db.execute('INSERT OR REPLACE INTO desktop_presence VALUES (?,?)',(client_id,time.time()))
    def snapshot(self):
        with self.lock:
            if self.active_file.is_file():self.active=json.loads(self.active_file.read_text(encoding='utf-8'))
            projects=[{k:p[k] for k in ('id','title','requirement','phase','updated_at')} for p in self.store.list()];sessions=[];current=None
            slicing=self.root/'slicing'
            folders=sorted(slicing.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True) if slicing.is_dir() else []
            recent=folders[:24];active_folder=slicing/str(self.active.get('session_id',''))
            if active_folder not in recent and (active_folder/'session.sqlite3').is_file():recent.append(active_folder)
            for folder in recent:
                path=folder/'session.sqlite3'
                if not path.is_file():continue
                with closing(sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True,timeout=2)) as db:row=db.execute('SELECT document FROM session WHERE id=1').fetchone()
                if not row:continue
                doc=json.loads(row[0]);ident=folder.name;sessions.append(dict(id=ident,size=doc['source_size'],count=len(doc['regions'])))
                if ident!=self.active.get('session_id'):continue
                current=copy.deepcopy(doc);current.update(session_id=ident,source_file=self.register_file(folder/'source.png'),edit_history=__import__('cutgen_history').status_file(folder/'session.sqlite3'))
                for key,file in (('reconstructed_file','reconstructed.png'),('difference_file','difference.png')):
                    if (folder/file).is_file():current[key]=self.register_file(folder/file)
                if (folder/'reconstruction.json').is_file():current['comparison']=json.loads((folder/'reconstruction.json').read_text(encoding='utf-8'))
                for r in current['regions']:
                    if r.get('output'):r['output']['file_id']=self.register_file(folder/r['output']['file'])
            folder=self.active.get('restoration_directory')
            restoration=None
            if current and current['session_id']==self.active.get('restoration_session_id') and folder:
                import image_restoration
                receipt=image_restoration.validate_output(folder)
                restoration=dict(receipt=receipt,file_id=self.register_file(Path(folder)/'candidate.png'))
            from host_connections import connections
            hosts=connections(self.root)
            with self.connection() as db:
                operations=[json.loads(r[0]) for r in db.execute('SELECT document FROM operations ORDER BY updated DESC LIMIT 30')]
                from workbench_requests import public
                requests=[public(json.loads(r[0])) for r in db.execute("SELECT document FROM host_requests WHERE status IN ('preparing','pending','claimed') OR id IN (SELECT id FROM host_requests ORDER BY updated DESC LIMIT 20) ORDER BY updated DESC")]
            jobs=[];job_db=self.root/'host-jobs/jobs.sqlite3'
            if job_db.is_file():
                with closing(sqlite3.connect(job_db,timeout=2)) as db:
                    for (raw,) in db.execute("SELECT document FROM jobs WHERE status NOT IN ('completed','cancelled') OR id IN (SELECT id FROM jobs ORDER BY rowid DESC LIMIT 40) ORDER BY rowid DESC"):
                        job=json.loads(raw);image=job.get('result',{}).get('image',{}).get('path');jobs.append(dict(id=job['id'],project_id=job['project_id'],run_id=job['run_id'],kind=job['kind'],status=job['status'],claim_expires_at=job.get('lease_expires') if job['status']=='claimed' else None,started_at=job.get('dispatched_at'),created_at=job.get('created_at'),completed_at=job.get('completed_at'),cutgen_binding=job.get('payload',{}).get('cutgen_binding'),purpose=job.get('payload',{}).get('purpose'),model_role=job.get('model_role'),host=job.get('host'),provenance=job.get('result',{}).get('provenance'),image_file=self.register_file(image) if image and Path(image).is_file() else None))
            import gimp_bridge
            gimp=gimp_bridge.status(self.root)
            for job in gimp['jobs']:
                if job.get('preview') and Path(job['preview']).is_file():job['preview_file']=self.register_file(job['preview'])
            result=dict(restoration=restoration,gimp=gimp,schema=1,selection=copy.deepcopy(self.active),projects=projects,sessions=sessions,session=current,operations=operations,host_requests=requests,hosts=hosts,jobs=jobs,commands=self.pending_commands(),scheduler=__import__('workflow_admission').snapshot(self),all_work_runs=__import__('workflow_engine').presentation(self))
            from agent_delivery import binding
            result['codex_delivery']=binding(self.root)
            from api_plugin import status as plugin_status
            result['api_plugin']=plugin_status(self)
            from connected_text_model import settings as chat_model_settings,reasoning_effort
            result['chat_model']=dict(chat_model_settings(self.root),reasoning_effort=reasoning_effort(self.root))
            from companion_persona import public as public_persona
            result['companion_persona']=public_persona(self.root)
            from pet_workflow import presentation as pet_presentation
            result['quick_work']=pet_presentation(self)
            from progress_hub import snapshot as progress_snapshot
            result['progress_hub']=progress_snapshot(self,result['quick_work']['jobs'],jobs,gimp=gimp)
            from ai_activity import snapshot as activity_snapshot,history as command_history
            result['ai_activity']=activity_snapshot(command_history(self.visual_db),operations,jobs,self.active,current,requests)
            from open_source_tools import doctor,CATALOG
            health=doctor(self.root);result['local_tools']=[dict(name=t['name'],available=health[t['id']]['ready'],note=t['scope'],message=health[t['id']]['message']) for t in CATALOG]
            if self.active.get('result_file') and Path(self.active['result_file']).is_file():result['result_file']=self.register_file(self.active['result_file'])
            from task_conversation import conversation_index,messages
            result['chat_scopes']=conversation_index(self)
            result['general_chat_messages']=messages(self,None,limit=80)
            result['chat_messages']=result['general_chat_messages']
            if self.active.get('project_id'):
                from production_panel import project_state
                result['project']=project_state(self.store,self.active['project_id'])
                result['chat_messages']=messages(self,self.active['project_id'],limit=80)
                from workbench_media import media
                result['project_images'],result['model_assets']=media(self,self.store.get(self.active['project_id']))
                chosen=self.active.get('project_preview');known={row['id'] for row in result['project_images']}
                result['project_preview']=chosen if chosen in known else next((row['id'] for row in reversed(result['project_images']) if row['current']),None)
            from configured_production import presentation
            result.update(presentation(self,result.get('project')))
            from configured_production import all_jobs
            result['all_configured_jobs']=all_jobs(self)
            from aesthetic_library import presentation as aesthetic_presentation
            result['aesthetic_cases']=aesthetic_presentation(self)
            from aesthetic_catalog import entries as bundled_entries
            result['bundled_aesthetics']=dict(count=len(bundled_entries()),entries=bundled_entries())
            from app_updates import status as update_status
            result['software_update']=update_status(self)
            from video_runtime import status as video_runtime_status
            result['video_runtime']=video_runtime_status(self)
            if self.active.get('asset_package'):
                folder=Path(self.active['asset_package']);manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'));result['package']=dict(assets=[dict(row,file_id=self.register_file(folder/row['file'])) for row in manifest['assets']])
            from creation_workflows import presentation as creation_presentation
            result['creation']=creation_presentation(self,result)
            from task_review import state as task_review_state
            result['task_review']=task_review_state(self,self.active.get('project_id'))
            result['model_permissions']=[p['row'] for p in getattr(self,'model_permissions',{}).values() if p['row']['project_id'] in (None,self.active.get('project_id'))]
            result['model_interactions']=[p['row'] for p in getattr(self,'model_interactions',{}).values() if p['row']['project_id'] in (None,self.active.get('project_id'))]
            from work_library import catalog,default_plan
            from workflow_engine import presentation as workflow_presentation
            result['work_library']=catalog(self)
            pid=self.active.get('project_id')
            result['work_runs']=workflow_presentation(self,pid) if pid else []
            result['work_plan']=(self.store.get(pid).get('work_plan') or (result['work_runs'][0]['plan'] if result['work_runs'] else default_plan(self.store.get(pid)))) if pid else None
            for group in ('deliveries','motion_packages'):
                for row in result['creation'].get(group,[]):
                    if row.get('archive') and Path(row['archive']).is_file():row['file_id']=self.register_file(row['archive'])
                    for preview in row.get('previews',[]):
                        if Path(preview['path']).is_file():preview['file_id']=self.register_file(preview['path'])
            return result

    def editor_from_slices(self,args):
        from editor_handoff import prepare_assets,create_page
        from editor_runtime import convert_and_check
        session=self.session(args.get('session_id'));doc=session.read();source=session.folder/'source.png';fingerprint=sha(source);assets=[];atlases=[];nodes=[]
        for i,row in enumerate(doc['regions'],1):
            if not row.get('ui_metadata',{}).get('enabled',True):continue
            if row['kind']=='text':raise ValueError('动态文字需要语言资源绑定，请由宿主建立Text控件后交接。')
            output=row.get('output')
            if not output:raise ValueError('先切出当前素材候选。')
            if output.get('state')!='ready':raise ValueError(row['name']+' 仍待透明分层、文字处理或补图检查；先完成素材，再建立编辑器页面。')
            ident='Asset'+str(i);x,y,x1,y1=row['box'];w,h=output['size'];path=session.folder/output['file']
            atlases.append(dict(id=ident,path=str(path),sha256=output['sha256'],origin=dict(method=output['method'],provenance=output.get('provenance'))))
            assets.append(dict(name=ident,design_id='Design',control_id=ident,state='normal',target_rect=[x,y,x1-x,y1-y],nine_slice=row['nine_slice'],atlas_id=ident,source_rect=[0,0,w,h],pixel_size=[w,h]))
            nodes.append(dict(id=ident,kind='Image',x=x,y=y,w=x1-x,h=y1-y,imageMode='Original'))
        package=prepare_assets(self.root,[dict(id='Design',path=str(source),sha256=fingerprint,canvas=doc['source_size'])],atlases,assets)
        width,height=doc['source_size'];document=dict(format='MuUi',version=3,name='Xiaoying_'+doc['id'][:12],width=max(320,width),height=max(200,height),nodes=nodes)
        handoff=create_page(self.root,package['directory'],document,reference_region=[0,0,width,height]);result=convert_and_check(self.root,handoff,open_editor=False)
        self.select(result_file=result['render'],result_title='运行时还原对照',view='result');return result

    def connection_config(self):
        from host_connections import server_command
        command,args=server_command(self.root)
        return dict(config={'mcpServers':{'yingzao':{'command':command,'args':args}}})
