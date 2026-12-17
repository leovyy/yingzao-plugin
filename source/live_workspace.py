"""Native work surface and acknowledged commands, without synthetic desktop input."""
import copy,hashlib,json,sqlite3,time,uuid,re,math
from contextlib import closing
from pathlib import Path
import tkinter as tk
from tkinter import ttk,filedialog
from PIL import Image,ImageTk

ALLOWED={'restore_design','preview_restoration','adopt_restoration','open_design','open_session','add_slice','select_slice','reconstruct','export_slices','show_project','show_result','show_step','show_assets'}

def database(data_root):
    path=Path(data_root)/'live-workspace.sqlite3';path.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path,timeout=15)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY,created REAL NOT NULL,status TEXT NOT NULL,document TEXT NOT NULL,result TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS desktop_presence (id TEXT PRIMARY KEY,updated REAL NOT NULL)')
    return path

def request(data_root,action,inputs=None,wait_seconds=0,activate=False,*,actor=None):
    if action not in ALLOWED or not isinstance(inputs or {},dict):raise ValueError('不支持的可视化操作。')
    if type(wait_seconds) not in (int,float) or not math.isfinite(wait_seconds) or not 0<=wait_seconds<=10:raise ValueError('等待展示时间应为0～10秒。')
    payload=dict(action=action,inputs=inputs or {},actor={k:str(v)[:80] for k,v in (actor or {'kind':'external','name':'外部接口'}).items() if k in ('kind','name')})
    if len(json.dumps(payload).encode())>131072:raise ValueError('可视化操作过大。')
    ident=uuid.uuid4().hex;path=database(data_root)
    with closing(sqlite3.connect(path,timeout=15)) as db,db:db.execute('INSERT INTO commands VALUES (?,?,?,?,NULL)',(ident,time.time(),'queued',json.dumps(payload,ensure_ascii=False)))
    warning=None
    try:
        if activate:activate_if_hidden(data_root)
    except (OSError,ValueError) as exc:warning=str(exc)[:500]
    result=status(data_root,ident,wait_seconds)
    if warning:result['activation_warning']=warning
    return result

def activate_if_hidden(data_root):
    path=database(data_root)
    with closing(sqlite3.connect(path,timeout=2)) as db:visible=db.execute('SELECT 1 FROM desktop_presence WHERE updated>? LIMIT 1',(time.time()-5,)).fetchone()
    if not visible:
        from workbench_focus import wake
        return wake(data_root)
    return dict(status='already_visible')

def status(data_root,command_id,wait_seconds=0,activate=False):
    if not isinstance(command_id,str) or not re.fullmatch('[a-f0-9]{32}',command_id):raise ValueError('可视化命令编号无效。')
    if type(wait_seconds) not in (int,float) or not math.isfinite(wait_seconds) or not 0<=wait_seconds<=10:raise ValueError('等待展示时间应为0～10秒。')
    path=Path(data_root)/'live-workspace.sqlite3'
    if not path.is_file():raise ValueError('可视化命令不存在。')
    end=time.monotonic()+wait_seconds
    while True:
        with closing(sqlite3.connect(path,timeout=2)) as db:row=db.execute('SELECT status,result FROM commands WHERE id=?',(command_id,)).fetchone()
        if not row:raise ValueError('可视化命令不存在。')
        if activate and row[0] not in ('shown','failed'):activate_if_hidden(data_root)
        activate=False
        if row[0] in ('shown','failed') or time.monotonic()>=end:break
        time.sleep(.05)
    value=dict(command_id=command_id,status=row[0],result=json.loads(row[1]) if row[1] else None)
    if row[0] not in ('shown','failed'):value['message']='原命令仍待界面执行或图片展示确认；请查询同一command_id，不重复提交。'
    return value

class Workspace:
    def __init__(self,parent,controller):
        self.scheduler=parent._root();self.frame=parent;self.controller=controller;self.data=Path(controller.robot.root);self.db=database(self.data);self.session=None;self.selected=None;self.photos=[];self.closed=False;self.timer=None;self.last_signature=None
        self.pin=tk.BooleanVar(master=parent,value=True)
        self.title=tk.StringVar(master=parent,value='工作现场');self.operation=tk.StringVar(master=parent,value='等待设计图或宿主任务');self.summary=tk.StringVar(master=parent,value='导入设计图后，切图范围、素材和对照会直接显示在这里。')
        header=ttk.Frame(parent,padding=(16,12));header.pack(fill='x');ttk.Label(header,textvariable=self.title,font=('Microsoft YaHei UI',17,'bold')).pack(side='left');ttk.Button(header,text='导入设计图',command=self.choose).pack(side='right');ttk.Checkbutton(header,text='保持工作现场可见',variable=self.pin,command=lambda:controller.panel.attributes('-topmost',self.pin.get())).pack(side='right',padx=12)
        stages=ttk.Frame(parent,padding=(16,0,16,10));stages.pack(fill='x')
        self.stage_labels={}
        for label,action in [('设计图','source'),('原像素切图','slice'),('局部补图','repair'),('回贴检查','check'),('送入编辑器','editor')]:
            badge=ttk.Label(stages,text=label,style='Workbench.Neutral.TLabel');badge.pack(side='left',padx=(0,8));self.stage_labels[action]=badge
        panes=ttk.Panedwindow(parent,orient='horizontal');panes.pack(fill='both',expand=True,padx=16)
        center=ttk.Frame(panes);side=ttk.Frame(panes,width=285);panes.add(center,weight=4);panes.add(side,weight=1)
        tools=ttk.Frame(center);tools.pack(fill='x',pady=(0,6));self.view=tk.StringVar(master=parent,value='原设计')
        for label in ('原设计','当前素材','回贴结果','像素差分'):ttk.Radiobutton(tools,text=label,value=label,variable=self.view,command=self.render).pack(side='left',padx=(0,10))
        self.canvas=tk.Canvas(center,bg='#f0edf5',highlightthickness=0,height=300);self.canvas.pack(fill='both',expand=True);self.canvas.bind('<Configure>',lambda event:self.render());self.canvas.bind('<ButtonPress-1>',self.press);self.canvas.bind('<B1-Motion>',self.drag);self.canvas.bind('<ButtonRelease-1>',self.release)
        ttk.Label(center,text='拖框切出一件素材；所有裁切使用原生像素。',style='Hint.TLabel').pack(anchor='w',pady=5)
        self.tiles=ttk.Treeview(center,columns=('method','state'),show='tree headings',height=4);self.tiles.heading('#0',text='独立素材');self.tiles.heading('method',text='处理方式');self.tiles.heading('state',text='实际状态');self.tiles.column('#0',width=230);self.tiles.column('method',width=150);self.tiles.column('state',width=150);self.tiles.pack(fill='x');self.tiles.bind('<<TreeviewSelect>>',self.pick)
        ttk.Label(side,text='正在执行',font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w');ttk.Label(side,textvariable=self.operation,wraplength=255).pack(fill='x',pady=(8,12))
        self.progress=ttk.Progressbar(side,mode='determinate');self.progress.pack(fill='x');ttk.Label(side,textvariable=self.summary,wraplength=255).pack(fill='x',pady=10)
        ttk.Separator(side).pack(fill='x',pady=8)
        for label,callback in [('精修选中素材',self.refine),('回贴并逐像素检查',lambda:self.local('reconstruct')),('保存当前素材',lambda:self.local('export_slices')),('送入编辑器',self.editor),('查看完整操作记录',lambda:controller.tabs.select(controller.workflow_frame))]:ttk.Button(side,text=label,command=callback).pack(fill='x',pady=4)
        self.detail=tk.Text(side,width=28,height=9,wrap='word',font=('Microsoft YaHei UI',10),relief='flat',background='#fffdf9');self.detail.pack(fill='both',expand=True,pady=12)
        parent.bind('<Destroy>',lambda event:self.close() if event.widget is parent else None,add='+');self.timer=self.scheduler.after(100,self.poll)
    def close(self):
        if self.closed:return
        self.closed=True
        if self.timer:
            try:self.scheduler.after_cancel(self.timer)
            except tk.TclError:pass
    def focus(self):
        self.controller.show_panel();self.controller.tabs.select(self.frame);self.controller.panel.deiconify();self.controller.panel.lift();self.controller.panel.attributes('-topmost',self.pin.get())
    def _source(self,path,expected=None):
        p=Path(path).resolve(strict=True)
        if not p.is_relative_to(self.data.resolve()) or not p.is_file():raise ValueError('只展示映造已保存的原返或候选。')
        if expected and hashlib.sha256(p.read_bytes()).hexdigest()!=expected:raise ValueError('设计原图指纹改变。')
        return p
    def choose(self):
        path=filedialog.askopenfilename(parent=self.controller.panel,title='导入原设计图',filetypes=[('设计图','*.png *.jpg *.jpeg *.webp')])
        if not path:return
        import shutil
        source=Path(path);key=hashlib.sha256(source.read_bytes()).hexdigest();target=self.data/'host-inbox'/('design-'+key+source.suffix.lower());target.parent.mkdir(exist_ok=True);shutil.copy2(source,target)
        self.local('open_design',dict(image_path=str(target),sha256=key))
    def local(self,action,inputs=None):
        try:self.execute(action,inputs or {})
        except Exception as exc:self.operation.set('未完成：'+str(exc))
    def execute(self,action,args):
        from cutgen_workflow import CutgenSession
        self.focus();self.operation.set({'open_design':'载入设计原图','open_session':'恢复切图现场','add_slice':'按原坐标切出素材','select_slice':'选中并预览素材','reconstruct':'回贴与逐像素对照','export_slices':'保存当前切图与补图','show_project':'打开正在制作的项目','show_result':'展示实际返回结果','show_step':'同步当前操作','show_assets':'展示已切出的编辑器素材'}[action]);self.controller.status.set(self.operation.get())
        if action=='open_design':
            source=self._source(args['image_path'],args['sha256']);self.session=CutgenSession(self.data/'slicing'/args['sha256'],source);self.selected=None;self.view.set('原设计');self.title.set('设计图 · '+str(self.session.read()['source_size'][0])+' × '+str(self.session.read()['source_size'][1]))
        elif action=='open_session':
            ident=args['session_id']
            if len(ident)!=64 or any(c not in '0123456789abcdef' for c in ident):raise ValueError('切图会话编号无效。')
            self.session=CutgenSession(self.data/'slicing'/ident);self.selected=args.get('asset_id');self.view.set('当前素材' if self.selected else '原设计')
        elif action=='add_slice':
            if self.session is None:raise ValueError('先导入设计图。')
            doc=self.session.read()
            if args.get('source_sha256') and args['source_sha256']!=doc['source_sha256']:raise ValueError('当前设计图与操作目标不同。')
            rows=[]
            for r in doc['regions']:
                spec={k:copy.deepcopy(r[k]) for k in ('id','name','box','kind','opaque_rect','z_order','control_id','state','nine_slice','target_rect','ui_metadata')}
                spec.update(r.get('requirements',{}))
                if r.get('mask_file'):spec.update(mask_png=(self.session.folder/r['mask_file']).read_bytes(),mask_method=r.get('mask_method','manual'))
                rows.append(spec)
            if any(r['name']==args['name'] for r in rows):raise ValueError('已存在同名素材，请选中原件继续编辑。')
            rows.append(dict(args));self.session.set_regions(rows);state=self.session.make_candidates();self.selected=state['regions'][-1]['id'];self.view.set('原设计')
        elif action=='select_slice':
            if self.session is None:raise ValueError('先打开切图会话。')
            rows=self.session.read()['regions'];row=next((r for r in rows if r['id']==args.get('asset_id') or r['name']==args.get('name')),None)
            if not row:raise ValueError('素材不存在。')
            self.selected=row['id'];self.view.set('当前素材')
        elif action=='reconstruct':
            if not self.session:raise ValueError('先导入设计图。')
            self.session.make_candidates();stats=self.session.reconstruction();self.view.set('回贴结果');self.detail.delete('1.0','end');self.detail.insert('1.0',f"覆盖 {stats['coverage_pixels']}/{stats['total_pixels']} 像素\n已覆盖部分差异 {stats['different_pixels']} 像素\n待检查 {len(stats['unresolved'])} 件\n游戏业务验收尚未进行。")
        elif action=='export_slices':
            if not self.session:raise ValueError('先导入设计图。')
            self.session.make_candidates();parent=self.data/'exports';parent.mkdir(exist_ok=True);out=self.session.export(parent);self.detail.delete('1.0','end');self.detail.insert('1.0','当前候选已保存：\n'+str(out))
        elif action=='show_project':
            from production_ui import open_production
            studio=open_production(self.controller);studio.load(args['project_id'])
            if args.get('asset_id'):studio.select(args['asset_id'])
            studio.window.deiconify();studio.window.lift()
        elif action=='show_result':
            self.result_path=self._source(args['image_path']);self.view.set('实际结果');self.title.set(args.get('title','实际返回结果'))
        elif action=='show_step':self.operation.set(str(args.get('message','等待当前操作'))[:1000])
        elif action=='show_assets':
            folder=self._source(Path(args['directory'])/'manifest.json').parent;manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'));self.session=None;self.package_rows={};self.tiles.delete(*self.tiles.get_children())
            for index,row in enumerate(manifest['assets']):
                ident='package-'+str(index);self.package_rows[ident]=self._source(folder/row['file']);self.tiles.insert('','end',iid=ident,text=row['name'],values=(str(row.get('state','normal')),'已保存，待还原检查'))
            if self.package_rows:self.result_path=next(iter(self.package_rows.values()));self.view.set('实际结果')
            self.title.set('编辑器素材 · '+str(len(manifest['assets']))+' 件');self.summary.set('素材已按控件与状态保存，下一步建立可编辑页面并实际渲染。')
        stage={'open_design':'source','open_session':'slice','add_slice':'slice','select_slice':'slice','reconstruct':'check','export_slices':'check','show_project':'source','show_result':'repair','show_step':'repair','show_assets':'editor'}[action]
        for key,badge in self.stage_labels.items():badge.configure(style='Workbench.Active.TLabel' if key==stage else 'Workbench.Neutral.TLabel')
        self.refresh();self.render();self.frame.update_idletasks()
        return dict(action=action,visible=True,source_sha256=self.session.read()['source_sha256'] if self.session else None,selected_asset=self.selected,at=time.time())
    def refresh(self):
        if self.session is None:return
        doc=self.session.read();self.tiles.delete(*self.tiles.get_children());ready=0
        for row in doc['regions']:
            out=row.get('output',{});state=out.get('state','pending');ready+=bool(out);method={'direct_crop':'原像素裁切','native_alpha':'保留原生透明','crop_candidate':'裁切候选','needs_mask':'待透明分层','needs_generation':'保留原像素，待补图','cut_and_generate':'切图＋局部补图'}.get(out.get('method'),out.get('method','待切出'))
            self.tiles.insert('','end',iid=row['id'],text=row['name'],values=(method,{'ready':'可用','needs_review':'待检查','needs_mask':'待透明分层','needs_generation':'待补图'}.get(state,state)))
        if self.selected:
            row=next((r for r in doc['regions'] if r['id']==self.selected),None)
            if row and self.view.get() not in ('回贴结果','像素差分'):
                self.detail.delete('1.0','end');self.detail.insert('1.0',row['name']+'\n原生范围 '+str(row['box'])+'\n像素 '+str(row.get('output',{}).get('size'))+'\n当前为候选；透明、遮挡和文字须分别检查。')
        self.progress.configure(maximum=max(1,len(doc['regions'])),value=ready);self.summary.set(f"实际切出 {ready}/{len(doc['regions'])} 件候选\n原图 {doc['source_size'][0]} × {doc['source_size'][1]} 像素\n切出不等于透明或验收通过。")
        if self.selected and self.tiles.exists(self.selected):self.tiles.selection_set(self.selected);self.tiles.see(self.selected)
    def pick(self,event=None):
        ids=self.tiles.selection()
        if ids and getattr(self,'package_rows',{}).get(ids[0]):self.result_path=self.package_rows[ids[0]];self.view.set('实际结果');self.render();return
        if ids and ids[0]!=self.selected:self.selected=ids[0];self.view.set('当前素材');self.render()
    def render(self):
        if self.closed:return
        self.canvas.delete('all');path=None;doc=self.session.read() if self.session else None
        if self.view.get()=='实际结果':path=getattr(self,'result_path',None)
        elif doc:
            mode=self.view.get();path=self.session.folder/({'原设计':'source.png','回贴结果':'reconstructed.png','像素差分':'difference.png'}.get(mode,'source.png'))
            if mode=='当前素材':
                row=next((r for r in doc['regions'] if r['id']==self.selected),None)
                if row and row.get('output'):path=self.session.folder/row['output']['file']
        if not path or not Path(path).is_file():self.canvas.create_text(max(1,self.canvas.winfo_width())/2,max(1,self.canvas.winfo_height())/2,text='设计图、切图过程与真实结果将在这里显示',fill='#746981');return
        with Image.open(path) as source:image=source.convert('RGBA')
        maximum=(max(1,self.canvas.winfo_width()-32),max(1,self.canvas.winfo_height()-32));scale=min(1,maximum[0]/image.width,maximum[1]/image.height);size=(max(1,round(image.width*scale)),max(1,round(image.height*scale)));image=image.resize(size,Image.Resampling.LANCZOS)
        bg=Image.new('RGBA',size,'#eae5ef');bg.alpha_composite(image);photo=ImageTk.PhotoImage(bg,master=self.frame);self.photos=[photo];x=(self.canvas.winfo_width()-size[0])/2;y=(self.canvas.winfo_height()-size[1])/2;self.canvas.create_image(x,y,image=photo,anchor='nw');self.geometry=(scale,x,y)
        if doc and self.view.get()=='原设计':
            for row in doc['regions']:
                box=[v*scale+(x if i%2==0 else y) for i,v in enumerate(row['box'])];self.canvas.create_rectangle(*box,outline='#b363cb' if row['id']==self.selected else '#7c8496',width=3 if row['id']==self.selected else 1);self.canvas.create_text(box[0]+4,box[1]+3,text=row['name'],anchor='nw',fill='#73458b',font=('Microsoft YaHei UI',10,'bold'))
    def press(self,event):
        if self.session and self.view.get()=='原设计':self.drag_start=(event.x,event.y)
    def drag(self,event):
        if not getattr(self,'drag_start',None):return
        self.canvas.delete('drag');self.canvas.create_rectangle(*self.drag_start,event.x,event.y,outline='#944dad',width=2,tags='drag')
    def release(self,event):
        start=getattr(self,'drag_start',None);self.drag_start=None
        if not start or not getattr(self,'geometry',None):return
        scale,x,y=self.geometry;w,h=self.session.read()['source_size'];a,b=sorted((max(0,min(w,round((start[0]-x)/scale))),max(0,min(w,round((event.x-x)/scale)))));c,d=sorted((max(0,min(h,round((start[1]-y)/scale))),max(0,min(h,round((event.y-y)/scale)))))
        if a<b and c<d:self.local('add_slice',dict(name='素材'+str(len(self.session.read()['regions'])+1),box=[a,c,b,d]))
    def refine(self):
        if not self.session:return
        from slicer_ui import open_slicer
        ui=open_slicer(self.controller);ui.load_design_image(self.session.folder/'source.original');ui.window.lift()
    def editor(self):
        self.refine()
        from slice_editor_ui import show
        ui=getattr(self.controller,'design_slicer',None)
        if ui:show(ui)
    def poll(self):
        if self.closed:return
        try:
            with closing(sqlite3.connect(self.db,timeout=1)) as db,db:
                db.execute('INSERT OR REPLACE INTO desktop_presence VALUES (?,?)',('native-desktop',time.time()))
                row=db.execute("SELECT id,document FROM commands WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
                if row:db.execute("UPDATE commands SET status='running' WHERE id=?",(row[0],))
            if row:
                command=json.loads(row[1])
                try:result=self.execute(command['action'],command['inputs']);status='shown'
                except Exception as exc:result=dict(error=str(exc));status='failed';self.operation.set('操作未完成：'+str(exc))
                with closing(sqlite3.connect(self.db,timeout=1)) as db,db:db.execute('UPDATE commands SET status=?,result=? WHERE id=?',(status,json.dumps(result,ensure_ascii=False),row[0]))
        except (OSError,ValueError,sqlite3.Error) as exc:self.operation.set('界面同步待恢复：'+str(exc))
        self.timer=self.scheduler.after(100,self.poll)
