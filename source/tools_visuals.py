"""Shared native UI chrome and accurate transparency previews for image tools."""
from pathlib import Path
from tkinter import ttk
from PIL import Image,ImageDraw,ImageTk

ART=Path(__file__).resolve().parent/'brand'/'image-tools-v1.png'
APP_ICON=Path(__file__).resolve().parent/'brand'/'xiaoying-app-icon-v2.ico'
APP_MARK=Path(__file__).resolve().parent/'brand'/'xiaoying-app-icon-v2.png'
COLORS={'canvas':'#fbfaf7','surface':'#ffffff','text':'#342d3d','muted':'#7b7084','accent':'#775c8f','line':'#e6dfea'}

def configure_controls(style):
    """Nine-slice rounded native controls, with explicit keyboard-focus states."""
    root=style.master._root()
    style.configure('.',font=('Microsoft YaHei UI',10),background=COLORS['canvas'],foreground=COLORS['text'])
    for name in ('TFrame','TLabel'):style.configure(name,background=COLORS['canvas'])
    style.configure('Hint.TLabel',foreground=COLORS['muted'])
    style.configure('Step.TLabel',foreground='#403c73',font=('Microsoft YaHei UI',11,'bold'))
    if not hasattr(root,'_yingzao_control_art'):
        images=[]
        def tile(fill,line,width=1):
            im=Image.new('RGBA',(108,108));draw=ImageDraw.Draw(im)
            draw.rounded_rectangle((2,2,105,105),radius=26,fill=fill,outline=line,width=width*3)
            photo=ImageTk.PhotoImage(im.resize((36,36),Image.Resampling.LANCZOS),master=root);images.append(photo);return photo
        normal=tile('#ffffff','#e5dce9');hover=tile('#f5eef7','#cfbadb');press=tile('#ecdfef','#bea2ce');focus=tile('#ffffff','#a184b5',2);disabled=tile('#f0edf1','#e7e2ea')
        selected=tile('#efe5f3','#c3a8d2');selected_focus=tile('#efe5f3','#9f7db5',2)
        primary=tile('#775c8f','#775c8f');primary_hover=tile('#674c80','#674c80');primary_pressed=tile('#553a6e','#553a6e');primary_focus=tile('#775c8f','#d3bfdf',2)
        for name,base,states in (
            ('Yingzao.button',normal,[('disabled',disabled),('pressed',press),('focus',focus),('active',hover)]),
            ('Yingzao.tool',normal,[('disabled',disabled),(('selected','focus'),selected_focus),('selected',selected),('pressed',press),('focus',focus),('active',hover)]),
            ('Yingzao.primary',primary,[('disabled',disabled),('pressed',primary_pressed),('focus',primary_focus),('active',primary_hover)]),
            ('Yingzao.tab',normal,[(('selected','focus'),selected_focus),('selected',selected),('focus',focus),('active',hover)])):
            style.element_create(name,'image',base,*states,border=8,sticky='nsew')
        root._yingzao_control_art=images
        def dispose(event):
            if event.widget is root:root._yingzao_control_art=[]
        root.bind('<Destroy>',dispose,add='+')
    for name,element in (('TButton','Yingzao.button'),('Tool.TButton','Yingzao.tool'),('Primary.TButton','Yingzao.primary')):
        style.layout(name,[(element,{'sticky':'nswe','children':[('Button.padding',{'sticky':'nswe','children':[('Button.label',{'sticky':'nswe'})]})]})])
        style.configure(name,padding=(6,0),anchor='center',foreground=COLORS['text'],background=COLORS['canvas'],relief='flat')
        style.map(name,foreground=[('disabled','#8b95a7')])
        # Fix inherited clam state backgrounds; otherwise they paint a square
        # outside the rounded image's transparent corners on hover/press.
        style.map(name,background=[('disabled',COLORS['canvas']),('pressed',COLORS['canvas']),('active',COLORS['canvas']),('focus',COLORS['canvas']),('!disabled',COLORS['canvas'])],relief=[('pressed','flat'),('!pressed','flat')])
    style.configure('Tool.TButton',padding=(10,1),font=('Microsoft YaHei UI',10,'bold'))
    style.map('Tool.TButton',foreground=[('disabled','#8b95a7'),('selected','#443b7d')])
    style.configure('Primary.TButton',foreground='#ffffff',font=('Microsoft YaHei UI',10,'bold'))
    style.map('Primary.TButton',foreground=[('disabled','#8b95a7'),('!disabled','#ffffff')])
    style.layout('TNotebook.Tab',[('Yingzao.tab',{'sticky':'nswe','children':[('Notebook.padding',{'sticky':'nswe','children':[('Notebook.label',{'sticky':'nswe'})]})]})])
    style.configure('TNotebook',background=COLORS['canvas'],borderwidth=0,tabmargins=(0,0,0,6))
    style.configure('TNotebook.Tab',padding=(8,0),foreground=COLORS['muted'])
    style.map('TNotebook.Tab',foreground=[('selected','#684776')],background=[('selected',COLORS['canvas']),('active',COLORS['canvas']),('!selected',COLORS['canvas'])])
    style.configure('Treeview',background='#ffffff',fieldbackground='#ffffff',foreground=COLORS['text'],borderwidth=0,rowheight=34)
    style.configure('Treeview.Heading',background='#edf0f7',foreground='#4c5871',padding=(8,9),relief='flat')
    style.map('Treeview',background=[('selected','#e8e7f5')],foreground=[('selected','#302957')])
    style.configure('TEntry',padding=(8,6),fieldbackground='#ffffff',bordercolor=COLORS['line'],lightcolor=COLORS['line'],darkcolor=COLORS['line'])
    style.map('TEntry',bordercolor=[('focus','#8576b6')])
    style.configure('TCombobox',padding=(8,6),arrowsize=13,fieldbackground='#ffffff',background='#ffffff',bordercolor=COLORS['line'],lightcolor=COLORS['line'],darkcolor=COLORS['line'])
    style.map('TCombobox',fieldbackground=[('readonly','#ffffff')],foreground=[('readonly',COLORS['text'])],selectbackground=[('readonly','#ffffff')],selectforeground=[('readonly',COLORS['text'])])
    style.configure('TCheckbutton',background=COLORS['canvas'],padding=(0,4),foreground=COLORS['text'])
    style.map('TCheckbutton',background=[('active',COLORS['canvas']),('!active',COLORS['canvas'])])
    style.configure('TProgressbar',background='#7265b0',troughcolor='#e8ecf4',borderwidth=0,thickness=6)
    style.configure('Vertical.TScrollbar',background='#cdd4e2',troughcolor=COLORS['canvas'],borderwidth=0,arrowsize=12)
    style.configure('Horizontal.TScrollbar',background='#cdd4e2',troughcolor=COLORS['canvas'],borderwidth=0,arrowsize=12)

def mark_tool(controller,key,window):
    button=getattr(controller,'tool_buttons',{}).get(key)
    if button is None:return
    button.state(['selected'])
    def destroyed(event):
        if event.widget is window:
            try:button.state(['!selected'])
            except Exception:pass
    window.bind('<Destroy>',destroyed,add='+')

def heading(window,title,subtitle,steps):
    if APP_ICON.is_file():window.iconbitmap(str(APP_ICON))
    frame=ttk.Frame(window,padding=(20,16));frame.pack(fill='x')
    ttk.Label(frame,text=title,font=('Microsoft YaHei UI',18,'bold'),foreground=COLORS['text']).pack(anchor='w')
    ttk.Label(frame,text=subtitle,wraplength=1000,foreground=COLORS['muted']).pack(anchor='w',pady=(5,10))
    row=ttk.Frame(frame);row.pack(fill='x')
    for i,label in enumerate(steps,1):ttk.Label(row,text=f'{i:02d}  {label}',padding=(10,5),background='#ebeef6',foreground='#505d77').pack(side='left',padx=(0,8))

def artwork(master,maximum=250):
    try:
        with Image.open(ART) as image:
            image=image.convert('RGBA');image.thumbnail((maximum,maximum));return ImageTk.PhotoImage(image,master=master)
    except OSError:return None

def app_mark(master,maximum=48):
    try:
        with Image.open(APP_MARK) as image:
            image=image.convert('RGBA');image.thumbnail((maximum,maximum));return ImageTk.PhotoImage(image,master=master)
    except OSError:return None

def checker_preview(image,master,maximum=(280,180)):
    image=image.copy();image.thumbnail(maximum)
    background=Image.new('RGBA',image.size,'#f8f6fb');draw=ImageDraw.Draw(background)
    for y in range(0,image.height,12):
        for x in range(0,image.width,12):
            if (x//12+y//12)%2:draw.rectangle((x,y,x+11,y+11),fill='#dcd5e5')
    background.alpha_composite(image);return ImageTk.PhotoImage(background,master=master)
