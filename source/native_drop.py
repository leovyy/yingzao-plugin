"""Explorer file/folder drops for this application's own Tk top-level only.

The native subclass callback copies bounded Shell paths into a queue. It never
calls Tk, the user's callback, a filesystem scanner, or another process. Tk's
main-thread after callback delivers paths. comctl32's subclass helper preserves
other native subclasses, unlike replacing GWLP_WNDPROC directly.
"""
import ctypes
import ntpath
import os
import queue
import threading

WM_DROPFILES=0x0233
WM_NCDESTROY=0x0082
MAX_FILES=200
MAX_PATH_CHARS=32767
MAX_BATCH_CHARS=262144

# Windows keeps raw function pointers, not Python references. Active callbacks
# and retired callbacks stay alive. Native state has no reference to Tk or user
# callbacks, so this small lifetime guard cannot retain destroyed interpreters.
_ACTIVE={}
_RETIRED=[]

def _shell_path(value):
    if not isinstance(value,str) or not value or '\x00' in value or len(value)>MAX_PATH_CHARS:return False
    if value.startswith(('\\\\.\\','\\\\?\\')):return False
    drive,tail=ntpath.splitdrive(value)
    absolute_tail=tail.startswith(('\\','/')) or (drive.startswith('\\\\') and not tail)
    return bool(drive and absolute_tail and (drive.startswith('\\\\') or (len(drive)==2 and drive[0].isalpha() and drive[1]==':')))

class _Win32Backend:
    def __init__(self):
        if os.name!='nt':raise OSError('Windows file drops are unavailable on this platform')
        from ctypes import wintypes
        self.user=ctypes.WinDLL('user32',use_last_error=True)
        self.shell=ctypes.WinDLL('shell32',use_last_error=True)
        self.common=ctypes.WinDLL('comctl32',use_last_error=True)
        size=ctypes.c_size_t;signed=ctypes.c_ssize_t
        self.callback_type=ctypes.WINFUNCTYPE(signed,wintypes.HWND,wintypes.UINT,size,signed,size,size)
        self.common.SetWindowSubclass.argtypes=[wintypes.HWND,self.callback_type,size,size];self.common.SetWindowSubclass.restype=wintypes.BOOL
        self.common.RemoveWindowSubclass.argtypes=[wintypes.HWND,self.callback_type,size];self.common.RemoveWindowSubclass.restype=wintypes.BOOL
        self.common.DefSubclassProc.argtypes=[wintypes.HWND,wintypes.UINT,size,signed];self.common.DefSubclassProc.restype=signed
        self.user.GetAncestor.argtypes=[wintypes.HWND,wintypes.UINT];self.user.GetAncestor.restype=wintypes.HWND
        self.user.IsWindow.argtypes=[wintypes.HWND];self.user.IsWindow.restype=wintypes.BOOL
        self.get_style=self.user.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p)==8 else self.user.GetWindowLongW
        self.get_style.argtypes=[wintypes.HWND,ctypes.c_int];self.get_style.restype=signed
        self.shell.DragAcceptFiles.argtypes=[wintypes.HWND,wintypes.BOOL];self.shell.DragAcceptFiles.restype=None
        self.shell.DragQueryFileW.argtypes=[wintypes.HANDLE,wintypes.UINT,wintypes.LPWSTR,wintypes.UINT];self.shell.DragQueryFileW.restype=wintypes.UINT
        self.shell.DragFinish.argtypes=[wintypes.HANDLE];self.shell.DragFinish.restype=None
    def handles(self,client):
        # Tk has a client HWND and an outer window-manager wrapper. Register
        # both so drops on either the client or its window border are accepted.
        outer=self.user.GetAncestor(client,2)
        return tuple(dict.fromkeys(int(v) for v in (outer,client) if v and self.user.IsWindow(v)))
    def make_callback(self,function):return self.callback_type(function)
    def is_window(self,hwnd):return bool(self.user.IsWindow(hwnd))
    def accepts(self,hwnd):return bool(self.get_style(hwnd,-20)&0x10)
    def accept(self,hwnd,enabled):self.shell.DragAcceptFiles(hwnd,bool(enabled))
    def install(self,hwnd,callback,token):
        if not self.common.SetWindowSubclass(hwnd,callback,token,0):raise OSError('Could not register native file drop subclass')
    def remove(self,hwnd,callback,token):return bool(self.common.RemoveWindowSubclass(hwnd,callback,token))
    def forward(self,hwnd,msg,wparam,lparam):return self.common.DefSubclassProc(hwnd,msg,wparam,lparam)
    def finish(self,drop):self.shell.DragFinish(drop)
    def read_paths(self,drop,limit):
        count=int(self.shell.DragQueryFileW(drop,0xffffffff,None,0));paths=[];chars=0;truncated=count>limit
        for index in range(min(count,limit)):
            length=int(self.shell.DragQueryFileW(drop,index,None,0))
            if not 0<length<=MAX_PATH_CHARS:truncated=True;continue
            if chars+length>MAX_BATCH_CHARS:truncated=True;break
            buffer=ctypes.create_unicode_buffer(length+1)
            copied=self.shell.DragQueryFileW(drop,index,buffer,length+1)
            if copied!=length:truncated=True;continue
            value=buffer.value
            if _shell_path(value):paths.append(value);chars+=length
        return tuple(paths),truncated

class _NativeState:
    """Native-only state: deliberately contains no Tk/window/user callback."""
    def __init__(self,backend,limit):
        self.backend=backend;self.limit=limit;self.messages=queue.Queue(maxsize=4)
        self.token=id(self);self.callback=None;self.handles=[];self.closed=False
    def install(self,client):
        self.callback=self.backend.make_callback(self.handle)
        _ACTIVE[self.token]=(self.callback,self)
        try:
            handles=self.backend.handles(client)
            if not handles:raise OSError('Native top-level window is not ready')
            for hwnd in handles:
                previous=self.backend.accepts(hwnd)
                self.backend.install(hwnd,self.callback,self.token);self.handles.append((hwnd,previous))
                self.backend.accept(hwnd,True)
        except Exception:self.close();raise
    def post(self,message):
        try:self.messages.put_nowait(message)
        except queue.Full:pass # Bounded queue; never block the native message loop.
    def handle(self,hwnd,msg,wparam,lparam,token=0,data=0):
        try:
            if msg==WM_DROPFILES:
                try:
                    if not self.closed:
                        paths,truncated=self.backend.read_paths(wparam,self.limit)
                        # Validate again for mocked/alternate backends, without IO.
                        paths=tuple(p for p in paths[:self.limit] if _shell_path(p))
                        if paths:self.post(('paths',paths,bool(truncated)))
                except Exception:self.post(('error','无法读取拖入的文件，请使用“添加图片”。'))
                finally:self.backend.finish(wparam)
                return 0
            if msg==WM_NCDESTROY:self.close()
            return self.backend.forward(hwnd,msg,wparam,lparam)
        except Exception:return 0 # Never let an exception escape a C callback.
    def close(self):
        if self.closed:return
        self.closed=True
        for hwnd,previous in reversed(self.handles):
            try:
                if self.backend.is_window(hwnd):
                    self.backend.accept(hwnd,previous)
                    self.backend.remove(hwnd,self.callback,self.token)
            except Exception:pass
        self.handles=[]
        while True:
            try:self.messages.get_nowait()
            except queue.Empty:break
        reference=_ACTIVE.pop(self.token,None)
        if reference:_RETIRED.append(reference)

class NativeFileDrop:
    """Call on the Tk main thread and retain the result until window teardown.

    on_paths receives a list of absolute Shell paths (files or directories), at
    most 200 per drop. The caller performs its own extension checks, existence
    checks and bounded directory expansion. on_error is an optional UI status
    callback. Unsupported platforms/registration failures leave available=False.
    """
    def __init__(self,window,on_paths,*,on_error=None,limit=MAX_FILES,poll_ms=80,backend=None):
        if threading.current_thread() is not threading.main_thread():raise RuntimeError('Install file drops on the Tk main thread')
        if type(limit)!=int or not 1<=limit<=MAX_FILES:raise ValueError('Drop limit must be between 1 and 200')
        self.window=window;self.on_paths=on_paths;self.on_error=on_error;self.poll_ms=max(20,int(poll_ms))
        # Root-owned timers can also be cancelled by application-wide teardown
        # without leaving a deleted Tcl command in a child window's registry.
        self.timer_owner=window._root() if hasattr(window,'_root') else window
        self.native=None;self.after_id=None;self.destroy_binding=None;self.closed=False;self.error=None
        try:
            window.update_idletasks();self.native=_NativeState(backend or _Win32Backend(),limit)
            self.native.install(int(window.winfo_id()))
            self.destroy_binding=window.bind('<Destroy>',self._destroyed,add='+')
            self.after_id=self.timer_owner.after(self.poll_ms,self._poll)
        except Exception:
            self.close()
            self.error='文件拖放暂不可用，请使用“添加图片”。'
    @property
    def available(self):return bool(self.native and not self.native.closed and not self.closed and not self.error)
    def _destroyed(self,event):
        if event.widget is self.window:self.close()
    def _poll(self):
        self.after_id=None
        if self.closed:return
        try:
            if self.native:
                # A batch contains at most four pending drops; do not monopolize Tk.
                for _ in range(4):
                    try:message=self.native.messages.get_nowait()
                    except queue.Empty:break
                    if message[0]=='paths':
                        self.on_paths(list(message[1]))
                        if message[2] and self.on_error:self.on_error('项目过多或路径过长，已接收本次可处理的项目（最多'+str(self.native.limit)+'项）。')
                    elif self.on_error:self.on_error(message[1])
        except Exception as exc:
            if self.window is not None:self.window.report_callback_exception(type(exc),exc,exc.__traceback__)
        finally:
            if not self.closed and self.window is not None:self.after_id=self.timer_owner.after(self.poll_ms,self._poll)
    def close(self):
        if self.closed:return
        self.closed=True
        if self.native:self.native.close()
        window=self.window
        if window is not None:
            if self.after_id is not None:
                try:self.timer_owner.after_cancel(self.after_id)
                except Exception:pass
            if self.destroy_binding:
                try:window.unbind('<Destroy>',self.destroy_binding)
                except Exception:pass
        self.after_id=None;self.destroy_binding=None;self.window=None;self.timer_owner=None;self.on_paths=None;self.on_error=None

def install_file_drop(window,on_paths,**options):
    """Return a NativeFileDrop; keep it on the owning tool window/controller."""
    previous=getattr(window,'_yingzao_native_file_drop',None)
    if previous:previous.close()
    drop=NativeFileDrop(window,on_paths,**options)
    window._yingzao_native_file_drop=drop
    return drop
