from code_assets import code_asset
"""Plugin-owned draggable desktop entry. No chat, agent or model execution."""
import ctypes,hashlib,json,os,queue,sqlite3,subprocess,sys,threading,tempfile,time
from contextlib import closing
from pathlib import Path

def geometry(x,y,width=None,height=None):
    size=f'{width}x{height}' if width is not None else ''
    return size+f'{int(x):+d}{int(y):+d}'

def enabled(root):
    path=Path(root)/'workbench.sqlite3'
    if not path.is_file():return False
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row=db.execute('SELECT enabled FROM api_plugin_state WHERE id=1').fetchone()
            return bool(row and row[0])
    except sqlite3.Error:return False

def ensure(root):
    # 源码联调和全新样片目录不继承正式版的首次显示行为。仅显式测试桌面入口时打开。
    if not getattr(sys,'frozen',False) and os.environ.get('YINGZAO_DEV_DESKTOP')!='1':
        return dict(start_requested=False,reason='development_without_mascot')
    if os.environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou':return dict(started=False,reason='embedded_without_mascot')
    if os.name!='nt' or not Path(__file__).with_name('plugin_assets').joinpath('yaya-robot.png').is_file():return dict(started=False)
    from desktop_settings import read
    if not enabled(root) or not read(root)['visible']:return dict(start_requested=False,reason='desktop_disabled')
    if getattr(sys,'frozen',False):command=[sys.executable]
    else:
        python=Path(sys.executable);command=[str(python.with_name('pythonw.exe')),str(code_asset('launcher.py'))]
    command+=['--api-plugin-desktop',str(Path(root).resolve())]
    subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
    return dict(start_requested=True,visible_confirmed=False)

def library(root,section='aesthetics'):
    from plugin_runtime import launch_browser, open_ui
    endpoint = open_ui(root, browser=False)
    return launch_browser(endpoint['url']+'plugin.html#'+section)


def feed(root,paths,source_urls=None):
    """Original local upload endpoint; no credential or image-model request."""
    from plugin_runtime import open_ui
    from urllib.request import Request,urlopen
    from urllib.parse import quote,urlsplit
    endpoint=open_ui(root,browser=False);base=endpoint['url'];origin=urlsplit(base)._replace(path='',query='',fragment='').geturl()
    rows=[]
    for value in paths:
        path=Path(value)
        from video_feed import VIDEO_EXTENSIONS
        if path.suffix.lower() in VIDEO_EXTENSIONS:
            rows.append(feed_video(root,path));continue
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in ('.png','.jpg','.jpeg','.webp') or path.stat().st_size>24*1024*1024:raise ValueError('只接受24MiB以内PNG、JPEG、WebP原图。')
        mime={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp'}[path.suffix.lower()]
        headers={'Origin':origin,'Content-Type':mime,'X-Image-Name':quote(path.name),'X-Collection':quote('我的参考')}
        if source_urls and str(path) in source_urls:headers['X-Source-Url']=quote(source_urls[str(path)],safe='')
        request=Request(base+'api/plugin/aesthetics/upload',data=path.read_bytes(),headers=headers)
        with urlopen(request,timeout=20) as response:rows.append(json.load(response))
    return rows

def feed_video(root,path):
    """Reuse the original FFmpeg/storyboard path; save unknown taste locally."""
    from video_feed import check_size,compress
    from aesthetic_library import database,feed as save_video,_save,_media_directory
    import shutil
    path=Path(path)
    if path.is_symlink() or not path.is_file():raise ValueError('视频来源无效。')
    check_size(path.stat().st_size)
    with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    with database(root) as db:
        for raw, in db.execute("SELECT document FROM cases WHERE scope='global'"):
            row=json.loads(raw)
            if row.get('video',{}).get('source_sha256')==digest:return dict(case=row,duplicate=True)
    with tempfile.TemporaryDirectory(prefix='yingzao-video-feed-') as folder:
        target=Path(folder)/'compressed.mp4';storyboard,info=compress(path,target,digest,threading.Event())
        result=save_video(root,storyboard,path.name,video=(target,info))
    if not result['duplicate']:
        row=result['case'];source=_media_directory(Path(root).resolve(),'videos','global')/(digest+'-source'+path.suffix.lower())
        source.parent.mkdir(parents=True,exist_ok=True)
        if not source.exists():shutil.copy2(path,source)
        with source.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=digest:raise ValueError('视频源文件变化，未派发分析。')
        row.update(provenance=dict(kind='explicit_plugin_reference',media='video',source_path=str(path),source_sha256=digest,
                                  retained_original=str(source),analysis_scope='sampled_storyboard_not_full_motion'),
                   user_preference=dict(value='unknown',basis='explicit_plugin_reference'),analysis=None,analysis_job=None)
        with database(root) as db:_save(db,row)
        result['case']=row
    return result

def expand_feed_sources(paths):
    """Bounded folder intake, without following links or leaving a dropped folder."""
    from video_feed import VIDEO_EXTENSIONS
    allowed={'.png','.jpg','.jpeg','.webp'}|VIDEO_EXTENSIONS;result=[]
    for value in paths:
        path=Path(value)
        if path.is_symlink():continue
        if path.is_dir():
            base=path.resolve()
            for child in path.rglob('*'):
                if not child.is_symlink() and child.is_file() and child.suffix.lower() in allowed and child.resolve().is_relative_to(base):result.append(str(child))
                if len(result)>200:raise ValueError('一次最多200个图片或视频文件，请分批拖入。')
        else:result.append(str(path))
        if len(result)>200:raise ValueError('一次最多200个图片或视频文件，请分批拖入。')
    return result


def feed_images(root,*,paths=None,payload=None,progress=None):
    """Background-only intake. Real bytes enter the original local aesthetic store."""
    from web_image_drop import extract_urls,fetch_reference
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    receipt=dict(state='receiving',source_kind='web' if payload is not None else 'files',saved=0,duplicates=0,failed=[],cases=[],analysis_status='not_analyzed',model_calls=0,cloud_uploads=0)
    def publish():
        from local_library import atomic_text
        receipt['at']=time.time();atomic_text(root/'desktop-feed-status.json',json.dumps(receipt,ensure_ascii=False,indent=2))
        if progress:progress(dict(receipt))
    publish()
    try:
        items=extract_urls(payload) if payload is not None else expand_feed_sources(paths or [])
        if not items or len(items)>200:raise ValueError('请一次拖入1～200张图片。')
        with tempfile.TemporaryDirectory(prefix='yingzao-web-feed-') as folder:
            for index,item in enumerate(items):
                receipt['current']=index+1;receipt['total']=len(items);publish()
                try:
                    if payload is not None:
                        downloaded=fetch_reference(item,folder);path=downloaded['path'];sources={path:downloaded['source_url']}
                    else:path=item;sources=None
                    row=feed(root,[path],sources)[0];case=row['case']
                    receipt['duplicates' if row.get('duplicate') else 'saved']+=1
                    receipt['cases'].append(dict(id=case['id'],sha256=case['sha256']))
                except Exception as error:
                    receipt['failed'].append(dict(index=index+1,message=str(error) if isinstance(error,ValueError) else '图片读取或保存未完成，请稍后重试。'))
    except Exception as error:
        receipt['failed'].append(dict(message=str(error) if isinstance(error,ValueError) else '喂图未完成，请稍后重试。'))
    receipt['state']=('partial' if receipt['saved']+receipt['duplicates'] else 'failed') if receipt['failed'] else 'saved'
    publish();return receipt


def install_image_drop(window,on_event):
    """Reuse the original browser-capable OLE target, not only WM_DROPFILES."""
    from ole_files import FileDropTarget
    return FileDropTarget(window,on_event,allow_web=True)


def feed_message(receipt):
    count=receipt['saved']+receipt['duplicates']
    if receipt['state']=='receiving':return '正在读取并保存图片…'
    if receipt['state']=='failed':return receipt['failed'][0]['message']
    text=f'已保存 {receipt["saved"]} 张，已有 {receipt["duplicates"]} 张。可在审美库喜欢、不喜欢、删除；自动分析状态请查看审美库。'
    if receipt['failed']:text+=f'另有 {len(receipt["failed"])} 张未完成：'+receipt['failed'][0]['message']
    return text

def _layer(root,image,opacity=100,topmost=True):
    """Per-pixel premultiplied alpha; no color-key holes or background removal."""
    from ctypes import wintypes as W
    class POINT(ctypes.Structure):_fields_=[('x',ctypes.c_long),('y',ctypes.c_long)]
    class SIZE(ctypes.Structure):_fields_=[('cx',ctypes.c_long),('cy',ctypes.c_long)]
    class HEADER(ctypes.Structure):_fields_=[('size',W.DWORD),('width',ctypes.c_long),('height',ctypes.c_long),('planes',W.WORD),('bits',W.WORD),('compression',W.DWORD),('bytes',W.DWORD),('xppm',ctypes.c_long),('yppm',ctypes.c_long),('used',W.DWORD),('important',W.DWORD)]
    class BLEND(ctypes.Structure):_fields_=[('op',ctypes.c_ubyte),('flags',ctypes.c_ubyte),('alpha',ctypes.c_ubyte),('format',ctypes.c_ubyte)]
    user=ctypes.WinDLL('user32',use_last_error=True);gdi=ctypes.WinDLL('gdi32',use_last_error=True)
    user.GetParent.argtypes=[W.HWND];user.GetParent.restype=W.HWND
    hwnd=user.GetParent(root.winfo_id()) or root.winfo_id()
    user.GetWindowLongW.argtypes=[W.HWND,ctypes.c_int];user.GetWindowLongW.restype=ctypes.c_long
    user.SetWindowLongW.argtypes=[W.HWND,ctypes.c_int,ctypes.c_long];user.SetWindowLongW.restype=ctypes.c_long
    style=user.GetWindowLongW(hwnd,-20);user.SetWindowLongW(hwnd,-20,style|0x80000|0x80)
    user.GetDC.argtypes=[W.HWND];user.GetDC.restype=W.HDC
    user.ReleaseDC.argtypes=[W.HWND,W.HDC]
    gdi.CreateCompatibleDC.argtypes=[W.HDC];gdi.CreateCompatibleDC.restype=W.HDC
    gdi.CreateDIBSection.argtypes=[W.HDC,ctypes.c_void_p,W.UINT,ctypes.POINTER(ctypes.c_void_p),W.HANDLE,W.DWORD];gdi.CreateDIBSection.restype=W.HBITMAP
    gdi.SelectObject.argtypes=[W.HDC,W.HANDLE];gdi.SelectObject.restype=W.HANDLE
    gdi.DeleteObject.argtypes=[W.HANDLE];gdi.DeleteDC.argtypes=[W.HDC]
    user.UpdateLayeredWindow.argtypes=[W.HWND,W.HDC,ctypes.POINTER(POINT),ctypes.POINTER(SIZE),W.HDC,ctypes.POINTER(POINT),W.DWORD,ctypes.POINTER(BLEND),W.DWORD]
    user.SetWindowPos.argtypes=[W.HWND,W.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,W.UINT]
    screen=user.GetDC(None);dc=gdi.CreateCompatibleDC(screen);bits=ctypes.c_void_p()
    header=HEADER(ctypes.sizeof(HEADER),image.width,-image.height,1,32,0,0,0,0,0,0)
    bitmap=gdi.CreateDIBSection(screen,ctypes.byref(header),0,ctypes.byref(bits),None,0);old=gdi.SelectObject(dc,bitmap)
    try:
        raw=bytearray()
        for r,g,b,a in image.getdata():raw.extend((b*a//255,g*a//255,r*a//255,a))
        ctypes.memmove(bits,bytes(raw),len(raw));position=POINT(root.winfo_x(),root.winfo_y());size=SIZE(*image.size);source=POINT(0,0);blend=BLEND(0,0,round(opacity*2.55),1)
        if not user.UpdateLayeredWindow(hwnd,screen,ctypes.byref(position),ctypes.byref(size),dc,ctypes.byref(source),0,ctypes.byref(blend),2):raise ctypes.WinError(ctypes.get_last_error())
        user.SetWindowPos(hwnd,W.HWND(-1 if topmost else -2),0,0,0,0,0x0013)
    finally:gdi.SelectObject(dc,old);gdi.DeleteObject(bitmap);gdi.DeleteDC(dc);user.ReleaseDC(None,screen)

def run(data_root):
    if os.name!='nt':return 2
    root_path=Path(data_root).resolve();kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.argtypes=[ctypes.c_void_p,ctypes.c_bool,ctypes.c_wchar_p];kernel.CreateMutexW.restype=ctypes.c_void_p
    mutex=kernel.CreateMutexW(None,False,'Local\\YingzaoYaya-'+hashlib.sha256(str(root_path).encode()).hexdigest()[:24])
    if ctypes.get_last_error()==183:return 0
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Yingzao.Plugin.Yaya')
    import tkinter as tk
    from tkinter import messagebox
    from PIL import Image
    from native_drop import install_file_drop
    from desktop_settings import read as read_settings,update as update_settings
    settings=read_settings(root_path)
    root=tk.Tk();root.title('映造 · 丫鸭');root.overrideredirect(True);root.attributes('-topmost',True)
    icon=Path(__file__).with_name('plugin_assets')/'yingzao.ico'
    if icon.is_file():root.iconbitmap(str(icon))
    original=Image.open(Path(__file__).with_name('plugin_assets')/'yaya-robot.png').convert('RGBA')
    def resized():
        value=original.copy();value.thumbnail((settings['size'],round(settings['size']*1.18)),Image.Resampling.LANCZOS);return value
    image=resized()
    def draw():_layer(root,image,settings['opacity'],settings['topmost'])
    position=root_path/'desktop-position.json'
    try:value=json.loads(position.read_text(encoding='utf-8'));x,y=int(value['x']),int(value['y'])
    except (OSError,ValueError,KeyError):x,y=max(0,root.winfo_screenwidth()-image.width-32),max(0,root.winfo_screenheight()-image.height-90)
    bounds=ctypes.windll.user32
    left,top,width,height=[bounds.GetSystemMetrics(n) for n in (76,77,78,79)]
    x=max(left,min(x,left+width-image.width));y=max(top,min(y,top+height-image.height))
    root.geometry(geometry(x,y,image.width,image.height));root.update();draw()
    drag={};messages=queue.Queue()
    def start(event):drag.update(x=event.x_root,y=event.y_root,wx=root.winfo_x(),wy=root.winfo_y(),moved=False)
    def move(event):
        if settings['locked'] or not drag:return
        dx,dy=event.x_root-drag['x'],event.y_root-drag['y'];drag['moved']=drag['moved'] or abs(dx)+abs(dy)>5
        if drag['moved']:
            root.geometry(geometry(drag['wx']+dx,drag['wy']+dy));root.update_idletasks();draw()
    def release(event):
        if drag.get('moved'):
            temporary=position.with_suffix('.tmp');temporary.write_text(json.dumps(dict(x=root.winfo_x(),y=root.winfo_y())),encoding='utf-8');temporary.replace(position)
        else:library(root_path)
        drag.clear()
    busy=[False];notice=[None];notice_timer=[None]
    def show_notice(text,error=False):
        if notice_timer[0]:
            try:root.after_cancel(notice_timer[0])
            except tk.TclError:pass
        if notice[0] is not None:
            try:notice[0].destroy()
            except tk.TclError:pass
        tip=tk.Toplevel(root);tip.overrideredirect(True);tip.attributes('-topmost',True)
        tk.Label(tip,text=text,wraplength=320,padx=12,pady=9,bg='#3b2222' if error else '#20252b',fg='white',justify='left').pack()
        tip.update_idletasks();tip.geometry(geometry(max(left,min(root.winfo_x()-80,left+width-tip.winfo_width())),max(top,root.winfo_y()-tip.winfo_height()-8)))
        notice[0]=tip;notice_timer[0]=root.after(12000 if error else 6000,tip.destroy)
    def drop(paths=None,payload=None):
        if not settings['feed_enabled']:
            show_notice('拖入喂图已关闭，可在 Codex → 插件 → 映造中启用。',True);return
        if busy[0]:show_notice('上一批图片还在保存，请等待完成。');return
        busy[0]=True;show_notice('正在读取并保存图片…')
        def worker():
            try:messages.put(('feed',feed_images(root_path,paths=paths,payload=payload)))
            except Exception:messages.put(('error','喂图未完成，请稍后重试。'))
        threading.Thread(target=worker,daemon=True).start()
    def drop_event(kind,value):
        if kind=='drop':drop(paths=value[0])
        elif kind=='web_drop':drop(payload=value[0])
        elif kind=='error':show_notice(value,True)
    try:native=install_image_drop(root,drop_event);web_drop=True;drop_available=bool(native.handles)
    except Exception:
        native=install_file_drop(root,lambda paths:drop(paths=paths),on_error=lambda text:show_notice(text,True));web_drop=False;drop_available=native.available
    # An external drag gets a broad rectangular target, including transparent
    # mascot pixels. The halo is hidden during normal desktop use and pet moves.
    halo=tk.Toplevel(root);halo.overrideredirect(True);halo.attributes('-topmost',True);halo.attributes('-alpha',.24)
    halo.configure(bg='#8fcfb7');halo_label=tk.Label(halo,text='松开喂图',bg='#8fcfb7',fg='#10291e',font=('Microsoft YaHei UI',12));halo_label.pack(fill='both',expand=True)
    halo.update();halo_native=None
    try:halo_native=install_image_drop(halo,drop_event)
    except Exception:pass
    halo.withdraw()
    def drag_target_poll():
        try:
            down=bool(ctypes.windll.user32.GetAsyncKeyState(1)&0x8000)
            px,py=root.winfo_pointerxy();padding=64
            near=root.winfo_x()-padding<=px<=root.winfo_x()+image.width+padding and root.winfo_y()-padding<=py<=root.winfo_y()+image.height+padding
            if halo_native and down and near and not drag and settings['feed_enabled'] and visible[0]:
                halo.geometry(geometry(root.winfo_x()-padding,root.winfo_y()-padding,image.width+padding*2,image.height+padding*2));halo.deiconify()
            else:halo.withdraw()
            root.after(60,drag_target_poll)
        except tk.TclError:pass
    root.bind('<ButtonPress-1>',start);root.bind('<B1-Motion>',move);root.bind('<ButtonRelease-1>',release)
    menu=tk.Menu(root,tearoff=False);menu.add_command(label='打开审美库',command=lambda:library(root_path));menu.add_separator();menu.add_command(label='打开完整设置页',command=lambda:library(root_path,'settings'))
    root.bind('<Button-3>',lambda e:menu.tk_popup(e.x_root,e.y_root))
    visible=[True]
    root.after(60,drag_target_poll)
    def poll():
        nonlocal image,settings
        latest=read_settings(root_path)
        if latest!=settings:
            settings=latest;root.attributes('-topmost',settings['topmost']);image=resized();root.geometry(geometry(root.winfo_x(),root.winfo_y(),image.width,image.height));root.update_idletasks();draw()
        if not position.exists():
            root.geometry(geometry(max(0,root.winfo_screenwidth()-image.width-32),max(0,root.winfo_screenheight()-image.height-90)))
            root.update_idletasks();position.write_text(json.dumps(dict(x=root.winfo_x(),y=root.winfo_y())),encoding='utf-8');draw()
        active=enabled(root_path) and settings['visible']
        if active!=visible[0]:
            if active:root.deiconify();root.update_idletasks();draw()
            else:root.withdraw()
            visible[0]=active
        try:
            while True:
                kind,detail=messages.get_nowait()
                busy[0]=False
                if kind=='feed':
                    show_notice(feed_message(detail),detail['state'] in ('failed','partial'))
                    if detail['saved']+detail['duplicates'] and settings['open_after_feed']:library(root_path)
                else:show_notice(detail,True)
        except queue.Empty:pass
        root.after(1500,poll)
    root.after(50,poll)
    (root_path/'desktop-entry-status.json').write_text(json.dumps(dict(pid=os.getpid(),implementation_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),image_sha256=hashlib.sha256(Path(__file__).with_name('plugin_assets').joinpath('yaya-robot.png').read_bytes()).hexdigest(),state='running',drag_supported=True,drop_registered=drop_available,web_drop_registered=web_drop,drop_formats=['files','html','url','unicode_text'] if web_drop else ['files'])),encoding='utf-8')
    try:root.mainloop()
    finally:
        if halo_native:halo_native.close()
        if native:native.close()
        kernel.CloseHandle.argtypes=[ctypes.c_void_p];kernel.CloseHandle(mutex)
    return 0
