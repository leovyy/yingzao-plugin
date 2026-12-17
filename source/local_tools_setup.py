"""New-machine setup for the bundled MCP adapter; drawing apps stay optional."""
import json,uuid,webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from builtin_mcp import find_software,validate_config,profile_for

URLS={'gimp':'https://www.gimp.org/downloads/','krita':'https://krita.org/en/download/','blender':'https://www.blender.org/download/'}

def open_setup(connections):
    if connections.busy:return
    window=tk.Toplevel(connections.window);window.title('映造 · 新机工具设置');window.geometry('760x420');window.transient(connections.window)
    frame=ttk.Frame(window,padding=20);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='安装绘图软件后，选路径即可连接',font=('Microsoft YaHei UI',15,'bold')).pack(anchor='w')
    ttk.Label(frame,text='映造已内置 MCP 接口，不需要另装 Python、Node 或复制旧电脑的工具目录。\nGIMP/Krita 用于可编辑工程，Blender 用于 3D 工作区和场景查看；图片压缩、白底抠图、本机切控件不依赖它们。',wraplength=700).pack(anchor='w',pady=10)
    detected=find_software();config_path=connections.studio.store.root/'builtin-tools.json'
    try:
        saved=json.loads(config_path.read_text(encoding='utf-8'))['software']
        detected.update({k:v for k,v in saved.items() if k in detected and isinstance(v,str) and Path(v).is_file()})
    except (OSError,ValueError,KeyError,TypeError):pass
    variables={}
    for key,title in (('gimp','GIMP · console EXE'),('krita','Krita · krita.exe'),('blender','Blender · blender.exe')):
        row=ttk.Frame(frame);row.pack(fill='x',pady=8);ttk.Label(row,text=title,width=21).pack(side='left')
        var=tk.StringVar(value=detected[key]);variables[key]=var;ttk.Entry(row,textvariable=var).pack(side='left',fill='x',expand=True)
        def browse(k=key,v=var):
            path=filedialog.askopenfilename(parent=window,title='选择 '+k+' 程序',filetypes=[('Windows 程序','*.exe')])
            if path:v.set(path)
        ttk.Button(row,text='选择…',command=browse,width=7).pack(side='left',padx=5)
        ttk.Button(row,text='官网下载',command=lambda k=key:webbrowser.open(URLS[k]),width=8).pack(side='left')
    hint=tk.StringVar(value='没安装的软件可以留空；保存后只检测连接，不会启动绘图软件。')
    ttk.Label(frame,textvariable=hint,wraplength=700).pack(anchor='w',pady=12)
    def save():
        try:
            config=validate_config({'software':{k:v.get().strip() for k,v in variables.items()},'roots':[str(connections.studio.store.root.resolve())]})
            temporary=config_path.with_suffix('.tmp');temporary.write_text(json.dumps(config,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(config_path)
            profile=profile_for(config_path)
            if connections.path.exists():
                backup=connections.path.with_name('tool-connection.previous-'+uuid.uuid4().hex[:8]+'.json');backup.write_bytes(connections.path.read_bytes())
            old=connections.client
            connections.profile.delete('1.0','end');connections.profile.insert('1.0',json.dumps(profile,ensure_ascii=False,indent=2))
            connections.path.write_text(json.dumps(profile,ensure_ascii=False,indent=2),encoding='utf-8')
            from production_tools import StdioMCP
            connections.client=StdioMCP(profile,timeout=240)
            new=connections.client
            def connect():
                if old:old.close()
                return new.connect()
            window.destroy();connections.status.set('正在连接内置本机工具…');connections.work(connect,'connected')
        except Exception as exc:hint.set('未保存：'+str(exc))
    ttk.Button(frame,text='保存并连接本机工具',style='Primary.TButton',command=save).pack(anchor='e',pady=6)
    return window
