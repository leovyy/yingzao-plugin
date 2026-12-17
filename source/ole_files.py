"""Native OLE CF_HDROP preview and COPY-only file drag-out, no external dependency.

COM callbacks only copy bounded paths/coordinates into a queue. Tk consumes them
on its own main thread. Interfaces stay alive through RevokeDragDrop.
"""
import ctypes as C
from ctypes import wintypes as W
import os,queue,struct,uuid
from pathlib import Path
from native_drop import _Win32Backend,MAX_FILES,_shell_path

HR=C.c_long;PTR=C.c_void_p;ULONG=W.ULONG;DWORD=W.DWORD
CALL=getattr(C,'WINFUNCTYPE',C.CFUNCTYPE)
class GUID(C.Structure):_fields_=[('bytes',C.c_ubyte*16)]
def guid(value):return GUID((C.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le))
class FORMATETC(C.Structure):_fields_=[('cfFormat',W.WORD),('ptd',PTR),('dwAspect',DWORD),('lindex',W.LONG),('tymed',DWORD)]
class STGMEDIUM(C.Structure):_fields_=[('tymed',DWORD),('handle',PTR),('release',PTR)]
class Interface(C.Structure):_fields_=[('vtable',C.POINTER(PTR))]
IUNKNOWN='00000000-0000-0000-c000-000000000046'
TARGET='00000122-0000-0000-c000-000000000046'
SOURCE='00000121-0000-0000-c000-000000000046'
DATA='0000010e-0000-0000-c000-000000000046'
RETIRED=[]

def method(pointer,index,result,*args):
    table=C.cast(pointer,C.POINTER(C.POINTER(PTR))).contents
    return CALL(result,PTR,*args)(table[index])

def _libraries():
    if os.name!='nt':raise OSError('文件拖动仅支持 Windows。')
    ole=C.OleDLL('ole32');shell=C.WinDLL('shell32');user=C.WinDLL('user32')
    ole.OleInitialize.argtypes=[PTR];ole.OleInitialize.restype=HR
    ole.RegisterDragDrop.argtypes=[W.HWND,PTR];ole.RegisterDragDrop.restype=HR
    ole.RevokeDragDrop.argtypes=[W.HWND];ole.RevokeDragDrop.restype=HR
    ole.ReleaseStgMedium.argtypes=[C.POINTER(STGMEDIUM)]
    ole.CoTaskMemFree.argtypes=[PTR]
    ole.DoDragDrop.argtypes=[PTR,PTR,DWORD,C.POINTER(DWORD)];ole.DoDragDrop.restype=HR
    shell.SHParseDisplayName.argtypes=[W.LPCWSTR,PTR,C.POINTER(PTR),DWORD,C.POINTER(DWORD)];shell.SHParseDisplayName.restype=HR
    shell.SHGetSpecialFolderLocation.argtypes=[W.HWND,C.c_int,C.POINTER(PTR)];shell.SHGetSpecialFolderLocation.restype=HR
    shell.SHCreateDataObject.argtypes=[PTR,W.UINT,C.POINTER(PTR),PTR,C.POINTER(GUID),C.POINTER(PTR)];shell.SHCreateDataObject.restype=HR
    user.ScreenToClient.argtypes=[W.HWND,C.POINTER(W.POINT)];user.ScreenToClient.restype=W.BOOL
    return ole,shell,user

def initialize():
    ole,shell,user=_libraries();hr=ole.OleInitialize(None)
    if hr<0:raise OSError('无法初始化 Windows 拖动接口：'+hex(hr&0xffffffff))
    return ole,shell,user

class ComObject:
    def __init__(self,iid):
        self.iid=iid;self.refs=1;self.callbacks=[]
    def build(self,entries):
        def query(this,requested,out):
            out[0]=None
            if bytes(requested.contents.bytes) not in (bytes(guid(IUNKNOWN).bytes),bytes(guid(self.iid).bytes)):return -2147467262
            out[0]=self.pointer;self.refs+=1;return 0
        def add(this):self.refs+=1;return self.refs
        def release(this):self.refs=max(0,self.refs-1);return self.refs
        definitions=[(HR,(C.POINTER(GUID),C.POINTER(PTR)),query),(ULONG,(),add),(ULONG,(),release)]+entries
        self.callbacks=[CALL(result,PTR,*args)(function) for result,args,function in definitions]
        self.table=(PTR*len(self.callbacks))(*[C.cast(c,PTR).value for c in self.callbacks]);self.object=Interface(self.table);self.pointer=C.cast(C.pointer(self.object),PTR)

class FileDropTarget(ComObject):
    def __init__(self,window,on_event,*,allow_web=False):
        super().__init__(TARGET);self.window=window;self.timer_owner=window._root();self.on_event=on_event;self.events=queue.Queue(maxsize=40);self.closed=False;self.accepted=False;self.handles=[];self.timer=None
        self.ole,self.shell,self.user=initialize();self.backend=_Win32Backend();self.client=int(window.winfo_id())
        self.formats=[(15,'files')]
        if allow_web:
            self.user.RegisterClipboardFormatW.argtypes=[W.LPCWSTR];self.user.RegisterClipboardFormatW.restype=W.UINT
            self.formats += [(self.user.RegisterClipboardFormatW(name),kind) for name,kind in [('HTML Format','html'),('UniformResourceLocatorW','url_w'),('UniformResourceLocator','url'),('text/x-moz-url','url_w')]]+[(13,'text_w')]
            self.kernel=C.WinDLL('kernel32');self.kernel.GlobalSize.argtypes=[PTR];self.kernel.GlobalSize.restype=C.c_size_t
            self.kernel.GlobalLock.argtypes=[PTR];self.kernel.GlobalLock.restype=PTR;self.kernel.GlobalUnlock.argtypes=[PTR]
        # POINTL is an 8-byte by-value struct on Windows x64.
        pt=C.c_uint64
        self.build([(HR,(PTR,DWORD,pt,C.POINTER(DWORD)),self.enter),(HR,(DWORD,pt,C.POINTER(DWORD)),self.over),(HR,(),self.leave),(HR,(PTR,DWORD,pt,C.POINTER(DWORD)),self.drop)])
        try:
            for hwnd in self.backend.handles(self.client):
                if self.ole.RegisterDragDrop(hwnd,self.pointer)<0:raise OSError('注册 Windows 图片拖入失败。')
                self.handles.append(hwnd)
            self.timer=self.timer_owner.after(25,self.poll)
        except Exception:self.close();raise
    def emit(self,event):
        try:self.events.put_nowait(event)
        except queue.Full:
            try:self.events.get_nowait();self.events.put_nowait(event)
            except queue.Empty:pass
    def point(self,value):
        x,y=struct.unpack('ii',struct.pack('Q',value));p=W.POINT(x,y);self.user.ScreenToClient(self.client,C.byref(p));return p.x,p.y
    def query(self,data):
        return any(self.has_format(data,number) for number,kind in self.formats)
    def has_format(self,data,number):
        fmt=FORMATETC(number,None,1,-1,1)
        return method(data,5,HR,C.POINTER(FORMATETC))(data,C.byref(fmt))==0
    def web_text(self,medium,wide):
        size=self.kernel.GlobalSize(medium.handle)
        if not 0<size<=256*1024:raise ValueError('网页拖入内容过大。')
        pointer=self.kernel.GlobalLock(medium.handle)
        if not pointer:raise ValueError('无法读取网页拖入内容。')
        try:raw=C.string_at(pointer,size)
        finally:self.kernel.GlobalUnlock(medium.handle)
        return raw.decode('utf-16-le' if wide else 'utf-8',errors='replace').split('\x00',1)[0]
    def enter(self,this,data,keys,point,effect):
        try:self.accepted=bool(effect[0]&1) and self.query(data);effect[0]=1 if self.accepted else 0;self.emit(('move',self.point(point))) if self.accepted else None
        except Exception:self.accepted=False;effect[0]=0
        return 0
    def over(self,this,keys,point,effect):
        effect[0]=1 if self.accepted else 0
        if self.accepted:self.emit(('move',self.point(point)))
        return 0
    def leave(self,this):self.accepted=False;self.emit(('leave',None));return 0
    def drop(self,this,data,keys,point,effect):
        medium=STGMEDIUM()
        try:
            effect[0]=0
            if not self.accepted:return 0
            payload={}
            for number,kind in self.formats:
                if not self.has_format(data,number):continue
                fmt=FORMATETC(number,None,1,-1,1)
                if method(data,3,HR,C.POINTER(FORMATETC),C.POINTER(STGMEDIUM))(data,C.byref(fmt),C.byref(medium))<0:continue
                try:
                    if kind=='files':
                        paths,truncated=self.backend.read_paths(medium.handle,MAX_FILES)
                        if paths:self.emit(('drop',(paths,self.point(point),truncated)));effect[0]=1;return 0
                    else:
                        key=kind.removesuffix('_w')
                        if key not in payload:payload[key]=self.web_text(medium,kind.endswith('_w'))
                finally:
                    self.ole.ReleaseStgMedium(C.byref(medium));medium=STGMEDIUM()
            if payload:self.emit(('web_drop',(payload,self.point(point))));effect[0]=1
        except Exception:self.emit(('error','无法读取拖入文件。'))
        finally:
            if medium.tymed:self.ole.ReleaseStgMedium(C.byref(medium))
            self.accepted=False;self.emit(('leave',None))
        return 0
    def poll(self):
        if self.timer:
            try:self.timer_owner.after_cancel(self.timer)
            except Exception:pass
        self.timer=None
        if self.closed:return
        try:
            batch=[]
            while not self.events.empty():batch.append(self.events.get_nowait())
            # Collapse consecutive motion only; preserve drop/leave ordering.
            for i,event in enumerate(batch):
                if event[0]=='move' and i+1<len(batch) and batch[i+1][0]=='move':continue
                self.on_event(*event)
        finally:
            if not self.closed:self.timer=self.timer_owner.after(25,self.poll)
    def close(self):
        if self.closed:return
        self.closed=True;self.accepted=False
        if self.timer:
            try:self.timer_owner.after_cancel(self.timer)
            except Exception:pass
        for hwnd in self.handles:
            try:self.ole.RevokeDragDrop(hwnd)
            except OSError:pass
        self.handles=[];self.ole.OleUninitialize();RETIRED.append(self)
        self.window=None;self.timer_owner=None;self.on_event=None

class FileDragSource(ComObject):
    def __init__(self):
        super().__init__(SOURCE)
        def cont(this,escape,keys):return 0x40101 if escape else 0x40100 if not keys&1 else 0
        self.build([(HR,(W.BOOL,DWORD),cont),(HR,(DWORD,),lambda this,effect:0x40102)])

def shell_data(paths):
    """Return a Shell-owned IDataObject plus libraries; caller releases interface."""
    ole,shell,user=initialize();pidls=[];folder=PTR();data=PTR()
    try:
        if not 1<=len(paths)<=200:raise ValueError('请选择1～200个结果。')
        for path in paths:
            path=str(Path(path).resolve())
            if not _shell_path(path) or not Path(path).is_file():raise ValueError('结果文件不存在。')
            pidl=PTR()
            if shell.SHParseDisplayName(path,None,C.byref(pidl),0,None)<0:raise OSError('无法准备拖出文件。')
            pidls.append(pidl)
        if shell.SHGetSpecialFolderLocation(None,0,C.byref(folder))<0:raise OSError('无法读取桌面 Shell 根目录。')
        array=(PTR*len(pidls))(*[p.value for p in pidls]);iid=guid(DATA)
        if shell.SHCreateDataObject(folder,len(pidls),array,None,C.byref(iid),C.byref(data))<0:raise OSError('无法创建文件拖动对象。')
        return data,ole
    except Exception:ole.OleUninitialize();raise
    finally:
        for pidl in pidls:ole.CoTaskMemFree(pidl)
        if folder:ole.CoTaskMemFree(folder)

def drag_files(paths):
    data,ole=shell_data(paths);source=FileDragSource();effect=DWORD()
    try:
        hr=ole.DoDragDrop(data,source.pointer,1,C.byref(effect))
        if hr<0:raise OSError('文件拖出未完成。')
        return bool(effect.value&1)
    finally:method(data,2,ULONG)(data);ole.OleUninitialize()
