"""A read-only native monitor of real workflow events, jobs and cut candidates."""
import json
from pathlib import Path
import sqlite3
from contextlib import closing
import time
import tkinter as tk
from tkinter import ttk

LABELS={'native_validation':'工作台验证','xiaoying':'映造协作操作','connect':'连接宿主','start_project':'开始制作','mark_dispatched':'调用宿主模型','complete_model_job':'保存模型原返',
        'report_model_failure':'记录未完成结果','prepare_editor_assets':'切出编辑器素材','prepare_editor_page':'创建可编辑页面',
        'check_editor_page':'游戏渲染与原图对照','slice_design':'切图与补图协作','apply_cutgen_repair':'局部补图回贴'}


def record(data_root,action,state,summary,*,evidence=None,operation_id=None):
    import uuid
    root=Path(data_root);root.mkdir(parents=True,exist_ok=True);path=root/'workflow-visual.sqlite3'
    with closing(sqlite3.connect(path,timeout=15)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY,updated REAL NOT NULL,document TEXT NOT NULL)')
        ident=operation_id or uuid.uuid4().hex
        value=dict(id=ident,action=action,state=state,summary=summary,at=time.time(),evidence=evidence or {})
        db.execute('INSERT OR REPLACE INTO events VALUES (?,?,?)',(ident,value['at'],json.dumps(value,ensure_ascii=False)))
    return ident


def events(data_root):
    path=Path(data_root)/'workflow-visual.sqlite3'
    if not path.is_file():return []
    with closing(sqlite3.connect(path,timeout=2)) as db, db:
        return [json.loads(r[0]) for r in db.execute('SELECT document FROM events ORDER BY updated DESC LIMIT 120')]


class Monitor:
    def __init__(self,data_root,parent=None):
        self.data_root=Path(data_root);self.embedded=parent is not None;self.root=parent if parent is not None else tk.Tk()
        if not self.embedded:self.root.title('映造 · 协作工作过程（开发预览）');self.root.geometry('1220x800');self.root.minsize(980,650)
        self.scheduler=self.root._root();self.photos=[];self.rows={};self.closed=False
        frame=ttk.Frame(self.root,padding=14);frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='映造工作过程',font=('Microsoft YaHei UI',16,'bold')).pack(anchor='w')
        ttk.Label(frame,text='宿主调用、原返、切图、补图、回贴和编辑器对照来自实际记录；候选与通过分别显示。').pack(anchor='w',pady=(4,10))
        panes=ttk.Panedwindow(frame,orient='horizontal');panes.pack(fill='both',expand=True)
        left=ttk.Frame(panes);right=ttk.Frame(panes);panes.add(left,weight=5);panes.add(right,weight=5)
        self.tree=ttk.Treeview(left,columns=('state',),show='tree headings',height=18);self.tree.heading('#0',text='任务 / 素材 / 操作');self.tree.heading('state',text='实际状态');self.tree.column('#0',width=230,minwidth=120,stretch=True);self.tree.column('state',width=100,minwidth=85,stretch=False);self.tree.pack(fill='both',expand=True);self.tree.bind('<<TreeviewSelect>>',self.select);self.tree.bind('<Configure>',lambda event:self.tree.column('#0',width=max(120,event.width-108)))
        ttk.Label(right,text='当前步骤与证据',font=('Microsoft YaHei UI',12,'bold')).pack(anchor='w',pady=(0,8))
        self.detail=tk.Text(right,height=9,wrap='word',font=('Microsoft YaHei UI',10));self.detail.pack(fill='x')
        self.preview=ttk.Label(right,anchor='center');self.preview.pack(fill='both',expand=True,pady=8)
        bar=ttk.Frame(right);bar.pack(fill='x');self.source_button=ttk.Button(bar,text='原图',command=lambda:self.show_image('source'));self.source_button.pack(side='left');ttk.Button(bar,text='当前结果',command=lambda:self.show_image('result')).pack(side='left',padx=6);ttk.Button(bar,text='回贴差分',command=lambda:self.show_image('difference')).pack(side='left')
        self.status=tk.StringVar(value='正在读取实际任务…');ttk.Label(frame,textvariable=self.status,wraplength=1150).pack(fill='x',pady=(10,0))
        if not self.embedded:self.root.protocol('WM_DELETE_WINDOW',self.close)
        self.root.bind('<Destroy>',lambda event:self.close() if event.widget is self.root else None,add='+')
        self.poll_id=self.scheduler.after(100,self.poll)
    def close(self):
        if self.closed:return
        self.closed=True
        try:self.scheduler.after_cancel(self.poll_id)
        except tk.TclError:pass
        if not self.embedded:self.root.destroy()
    def poll(self):
        if self.closed:return
        selected=self.tree.selection();selected=selected[0] if selected else None;items=[]
        try:
            for e in events(self.data_root):items.append(('event-'+e['id'],LABELS.get(e['action'],e['action'])+' · '+e['summary'],e['state'],e))
            jobs=self.data_root/'host-jobs/jobs.sqlite3'
            if jobs.is_file():
                with closing(sqlite3.connect(jobs,timeout=1)) as db, db:
                    for (raw,) in db.execute('SELECT document FROM jobs ORDER BY rowid DESC LIMIT 60'):
                        job=json.loads(raw);payload=job.get('payload',{});paths=payload.get('images',[])
                        image=job.get('result',{}).get('image',{}).get('path')
                        source=paths[0].get('path') if paths else None
                        label={'image':'生成 / 补图','review':'看图检查','plan':'分析 / 拆分','research':'检索资料','text':'文字整理'}.get(job['kind'],job['kind'])
                        items.append(('job-'+job['id'],label+' · '+job['project_id'][:8],job['status'],dict(summary=payload.get('prompt') or str(payload.get('request',{}).get('instructions',''))[:900],evidence={'source':source,'result':image},host=job.get('host'),model=job.get('result',{}).get('provenance'))))
            slicing=self.data_root/'slicing'
            for folder in sorted(slicing.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True)[:12] if slicing.is_dir() else []:
                if not (folder/'session.sqlite3').is_file():continue
                with closing(sqlite3.connect('file:'+str((folder/'session.sqlite3').as_posix())+'?mode=ro',uri=True,timeout=1)) as db, db:state=json.loads(db.execute('SELECT document FROM session WHERE id=1').fetchone()[0])
                for row in state['regions']:
                    output=row.get('output',{});items.append(('slice-'+state['id']+'-'+row['id'],row['name']+' · '+output.get('method','待切图'),output.get('state','pending'),
                        dict(summary='原图范围 '+str(row['box'])+'；本件原生像素 '+str(output.get('size'))+'；源图与候选指纹已绑定。',pixel_check=output.get('pixel_check'),protected=output.get('protected_pixel_check'),
                             evidence={'source':str(folder/'source.png'),'result':str(folder/output['file']) if output.get('file') else None,'difference':str(folder/'difference.png')})))
            signature=json.dumps([(i,t,s,d) for i,t,s,d in items],sort_keys=True,ensure_ascii=False)
            if signature!=getattr(self,'signature',None):
                self.signature=signature;self.tree.delete(*self.tree.get_children());self.rows={}
                states={'pending':'等待','claimed':'已领取','dispatched':'模型执行中','completed':'已返回','failed':'未通过','uncertain':'待核对','ready':'切图可用','needs_review':'待检查','needs_mask':'待透明分层','needs_generation':'待补图','running':'执行中','passed':'检查通过','needs_correction':'需要修正'}
                for ident,title,state,detail in items:self.tree.insert('','end',iid=ident,text=title[:75],values=(states.get(state,state),));self.rows[ident]=detail
                if selected in self.rows:self.tree.selection_set(selected)
                elif items:self.tree.selection_set(items[0][0])
                self.select()
            self.status.set('实时记录 '+str(len(items))+' 项；自动刷新。模型返回、素材检查、页面还原和游戏业务验收独立显示。')
        except (OSError,ValueError,sqlite3.Error) as exc:self.status.set('记录暂不可读，原任务继续保留：'+str(exc))
        self.poll_id=self.scheduler.after(900,self.poll)
    def select(self,event=None):
        selected=self.tree.selection()
        if not selected:return
        self.current=self.rows[selected[0]];self.detail.delete('1.0','end')
        text=self.current.get('summary','')
        host=self.current.get('host') or {};model=self.current.get('model') or {}
        if host:text+='\n宿主：'+host.get('name','未公开')
        if model:text+='\n实际模型记录：'+str(model.get('model') or '型号未公开')+' / '+str(model.get('tool') or '工具未公开')
        for key,title in (('pixel_check','回贴检查'),('protected','保护区域')):
            value=self.current.get(key)
            if value:text+='\n'+title+'：'+('像素一致' if value.get('pixel_exact') else '存在差异')+'；对照 '+str(value.get('compared_pixels',0))+' 像素。'
        self.detail.insert('1.0',text);self.show_image('result')
    def show_image(self,kind):
        path=getattr(self,'current',{}).get('evidence',{}).get(kind)
        if not path or not Path(path).is_file():self.preview.configure(image='',text='此步骤尚无'+{'source':'原图','result':'图片结果','difference':'回贴差分'}[kind]);return
        try:
            from PIL import Image,ImageTk
            with Image.open(path) as im:image=im.convert('RGBA');image.thumbnail((560,410))
            background=Image.new('RGBA',image.size,'#333333');background.alpha_composite(image);photo=ImageTk.PhotoImage(background,master=self.root);self.photos=[photo];self.preview.configure(image=photo,text='')
        except (OSError,ValueError) as exc:self.preview.configure(image='',text=str(exc))


def run(data_root):Monitor(data_root).root.mainloop();return 0
