"""Small Tk workbench widgets. No networking, credentials, or generation logic."""
import json
import math
from collections import OrderedDict
from pathlib import Path
import tkinter as tk
from tkinter import ttk

STAGES = {'queued':'等待执行','preparing':'准备描述','brief':'整理绘图说明','expanding':'整理绘图说明',
          'research':'查找公开资料','generating':'服务生成中','image':'服务生成中',
          'editing':'服务修改中','saving':'保存图片','reviewing':'检查图片',
          'completed':'任务完成','cancelled':'已停止后续步骤','failed':'任务失败',
          'uncertain':'结果待核查','needs_resume':'中断任务，需手动恢复'}

def thumbnail(path, maximum=96):
    """Bound image dimensions before decoding; retain original pixels on disk."""
    path=Path(path)
    if path.stat().st_size > 24*1024*1024: return None
    with path.open('rb') as stream: header=stream.read(24)
    if len(header)<24 or not header.startswith(b'\x89PNG\r\n\x1a\n'): return None
    w=int.from_bytes(header[16:20],'big');h=int.from_bytes(header[20:24],'big')
    if not 0<w<=8192 or not 0<h<=8192 or w*h>40000000: return None
    image=tk.PhotoImage(file=str(path))
    bounds=maximum if isinstance(maximum,tuple) else (maximum,maximum)
    return image.subsample(max(1,math.ceil(max(w/max(1,bounds[0]),h/max(1,bounds[1])))))

class HistoryPanel(ttk.Frame):
    def __init__(self,parent,data_root,on_view,on_reuse,task_reader=None):
        super().__init__(parent,padding=6)
        self.data_root=Path(data_root);self.on_view=on_view;self.on_reuse=on_reuse;self.task_reader=task_reader
        self.images={};self.tasks={};self.image_cache=OrderedDict();self.filter=tk.StringVar()
        top=ttk.Frame(self);top.pack(fill='x')
        ttk.Label(top,text='搜索描述').pack(side='left')
        ttk.Entry(top,textvariable=self.filter).pack(side='left',fill='x',expand=True,padx=6)
        ttk.Button(top,text='刷新',command=self.refresh).pack(side='left')
        self.tree=ttk.Treeview(self,style='History.Treeview',columns=('state',),show='tree headings',height=9,selectmode='browse')
        self.tree.heading('#0',text='作品 / 描述');self.tree.heading('state',text='状态')
        self.tree.column('#0',width=330);self.tree.column('state',width=125,stretch=False)
        self.tree.pack(fill='both',expand=True,pady=6)
        self.tree.bind('<<TreeviewSelect>>',self.view)
        self.tree.bind('<Double-Button-1>',lambda _:self.reuse())
        footer=ttk.Frame(self);footer.pack(side='bottom',before=self.tree,fill='x')
        controls=ttk.Frame(footer);controls.pack(fill='x')
        self.view_button=ttk.Button(controls,text='查看选中任务',command=self.view);self.view_button.pack(side='left')
        self.reuse_button=ttk.Button(controls,text='复用描述与参数',command=self.reuse);self.reuse_button.pack(side='left',padx=6)
        ttk.Label(footer,text='复用只填入表单；不会自动提交或扣费。',style='Hint.TLabel').pack(anchor='w',pady=4)
        self.filter.trace_add('write',lambda *_:self.refresh())
        def dispose(event):
            if event.widget is not self:return
            for modes,callback in self.filter.trace_info():self.filter.trace_remove(' '.join(modes),callback)
            self.images.clear();self.image_cache.clear()
        self.bind('<Destroy>',dispose,add='+')
        self.refresh()

    def refresh(self):
        from ui_text import STATE_LABELS
        selected=self.tree.selection();selected=selected[0] if selected else None
        self.tree.delete(*self.tree.get_children());self.images={};self.tasks={}
        query=self.filter.get().strip().casefold()
        paths=sorted(self.data_root.glob('*/task.json'),key=lambda p:p.stat().st_mtime,reverse=True)
        active_cache_keys=set()
        for position,path in enumerate(paths[:250]):
            try:
                if path.stat().st_size>2*1024*1024:continue
                task=self.task_reader(path.parent.name) if self.task_reader else json.loads(path.read_text(encoding='utf-8'))
                tid=task['id'];prompt=task['spec']['prompt']
                if query and query not in prompt.casefold():continue
                if path.parent.name!=tid:continue
                self.tasks[tid]=task
                image=None
                if task.get('artifacts'):
                    a=task['artifacts'][-1]
                    if a.get('kind')!='demo-placeholder' and position<50:
                        filename=path.parent/(a['id']+'.png');info=filename.stat()
                        cache_key=(str(filename),info.st_mtime_ns,info.st_size)
                        active_cache_keys.add(cache_key)
                        if cache_key in self.image_cache:
                            image=self.image_cache[cache_key];self.image_cache.move_to_end(cache_key)
                        else:
                            image=thumbnail(filename);self.image_cache[cache_key]=image
                            while len(self.image_cache)>128:self.image_cache.popitem(last=False)
                if image:self.images[tid]=image
                self.tree.insert('', 'end',iid=tid,text=prompt.replace('\n',' ')[:72],
                                 values=(STATE_LABELS.get(task['status'],STAGES.get(task['status'],task['status'])),),image=image or '')
            except (OSError,ValueError,KeyError,TypeError,tk.TclError):continue
        if selected and self.tree.exists(selected):self.tree.selection_set(selected)
        for cache_key in list(self.image_cache):
            if cache_key not in active_cache_keys:self.image_cache.pop(cache_key,None)

    def chosen(self):
        selected=self.tree.selection()
        return self.tasks.get(selected[0]) if selected else None

    def view(self,event=None):
        task=self.chosen()
        if task:self.on_view(task,show_result=event is None)

    def reuse(self):
        task=self.chosen()
        if task:self.on_reuse(task)
