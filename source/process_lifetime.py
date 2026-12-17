"""Installation-scoped graceful shutdown and Windows-owned child lifetime.

Only explicit application exit broadcasts shutdown. Closing a workbench window
to the tray does not. External Codex/browser processes are never enumerated or
killed. Each executable owns a kernel job for its own descendants instead.
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
import uuid

_JOB=None  # Intentionally held until OS process exit, never closed by GC.


def _read_input(fd,size,closed=None):
    """Read without holding the Windows CRT descriptor lock during a wait.

    An idle blocking read interferes with Windows native-library initialization.
    Poll anonymous/named pipes before a bounded ReadFile so neither the CRT nor
    the underlying pipe has an idle pending read while a DLL initializes.
    The stream still owns the handle; this function never closes or duplicates it.
    """
    if os.name!='nt':return os.read(fd,size)
    import msvcrt
    from ctypes import wintypes as W
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.ReadFile.argtypes=[W.HANDLE,ctypes.c_void_p,W.DWORD,ctypes.POINTER(W.DWORD),ctypes.c_void_p]
    kernel.ReadFile.restype=W.BOOL
    kernel.GetFileType.argtypes=[W.HANDLE];kernel.GetFileType.restype=W.DWORD
    kernel.PeekNamedPipe.argtypes=[W.HANDLE,ctypes.c_void_p,W.DWORD,ctypes.c_void_p,ctypes.POINTER(W.DWORD),ctypes.c_void_p]
    kernel.PeekNamedPipe.restype=W.BOOL
    handle=msvcrt.get_osfhandle(fd)
    if kernel.GetFileType(handle)==3:  # FILE_TYPE_PIPE, including MCP anonymous pipes.
        available=W.DWORD()
        while True:
            if closed is not None and closed.is_set():return b''
            if not kernel.PeekNamedPipe(handle,None,0,None,ctypes.byref(available),None):
                error=ctypes.get_last_error()
                if error in (38,109,232):return b''
                raise ctypes.WinError(error)
            if available.value:
                size=min(size,available.value);break
            if closed is not None:closed.wait(.02)
            else:time.sleep(.02)
    buffer=ctypes.create_string_buffer(size);count=W.DWORD()
    if not kernel.ReadFile(handle,buffer,size,ctypes.byref(count),None):
        error=ctypes.get_last_error()
        if error in (38,109,232):return b''  # EOF, broken pipe, closed pipe.
        raise ctypes.WinError(error)
    return buffer.raw[:count.value]


def executable_path():
    # A Windows venv redirector leaves sys.executable pointing at the redirector,
    # while the running image is the base interpreter. Frozen builds match both.
    if os.name!='nt':return str(Path(sys.executable).resolve())
    from ctypes import wintypes as W
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetCurrentProcess.restype=W.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,ctypes.POINTER(W.DWORD)]
    size=W.DWORD(32768);path=ctypes.create_unicode_buffer(size.value)
    if not kernel.QueryFullProcessImageNameW(kernel.GetCurrentProcess(),0,path,ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    return path.value


def own_process_tree():
    """Kill our inherited descendants if this executable exits or crashes."""
    global _JOB
    if os.name!='nt' or _JOB is not None:return _JOB is not None
    from ctypes import wintypes as W
    class Basic(ctypes.Structure):
        _fields_=[('PerProcessUserTimeLimit',ctypes.c_int64),('PerJobUserTimeLimit',ctypes.c_int64),
            ('LimitFlags',W.DWORD),('MinimumWorkingSetSize',ctypes.c_size_t),('MaximumWorkingSetSize',ctypes.c_size_t),
            ('ActiveProcessLimit',W.DWORD),('Affinity',ctypes.c_size_t),('PriorityClass',W.DWORD),('SchedulingClass',W.DWORD)]
    class IO(ctypes.Structure):_fields_=[(name,ctypes.c_uint64) for name in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
    class Extended(ctypes.Structure):
        _fields_=[('BasicLimitInformation',Basic),('IoInfo',IO),('ProcessMemoryLimit',ctypes.c_size_t),
            ('JobMemoryLimit',ctypes.c_size_t),('PeakProcessMemoryUsed',ctypes.c_size_t),('PeakJobMemoryUsed',ctypes.c_size_t)]
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateJobObjectW.argtypes=[ctypes.c_void_p,W.LPCWSTR];kernel.CreateJobObjectW.restype=W.HANDLE
    kernel.SetInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD]
    kernel.GetCurrentProcess.restype=W.HANDLE
    kernel.AssignProcessToJobObject.argtypes=[W.HANDLE,W.HANDLE];kernel.CloseHandle.argtypes=[W.HANDLE]
    handle=kernel.CreateJobObjectW(None,None)
    if not handle:raise ctypes.WinError(ctypes.get_last_error())
    info=Extended();info.BasicLimitInformation.LimitFlags=0x2000|0x800 # KILL_ON_JOB_CLOSE, explicit BREAKAWAY_OK.
    try:
        if not kernel.SetInformationJobObject(handle,9,ctypes.byref(info),ctypes.sizeof(info)):raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(handle,kernel.GetCurrentProcess()):raise ctypes.WinError(ctypes.get_last_error())
    except Exception:
        kernel.CloseHandle(handle);raise
    _JOB=handle
    return True


def independent_flags(base=0):
    """Only the updater or a separately launched desktop may outlive us."""
    return base | (0x01000000 if _JOB is not None else 0)


class Lifetime:
    def __init__(self,data_root,role,*,install_root=None):
        from app_paths import application_root
        self.install=str(Path(install_root or application_root()).resolve()).casefold()
        self.key=hashlib.sha256(self.install.encode()).hexdigest()[:24]
        self.directory=Path(data_root)/'runtime'/'processes';self.directory.mkdir(parents=True,exist_ok=True)
        self.signal=self.directory/('shutdown-'+self.key+'.json')
        self.closed=threading.Event();self.role=role
        from production_store import _process_state
        self.identity=_process_state(os.getpid())[1]
        self.record=self.directory/(str(os.getpid())+'-'+uuid.uuid4().hex+'.json')
        from open_source_jobs import write
        if role=='desktop':write(self.signal,{'nonce':uuid.uuid4().hex,'state':'running','at':time.time()})
        self.baseline=self._nonce();self.owner=None;self.owner_check=0
        write(self.record,{'pid':os.getpid(),'started':self.identity,'installation':self.install,'role':role,
            'executable':executable_path()})

    def _nonce(self):
        try:return json.loads(self.signal.read_text('utf-8'))['nonce']
        except (OSError,ValueError,KeyError):return None

    def requested(self):
        if self.closed.is_set():return True
        # The Agent host owns a plugin's stdio lifetime. Closing/crashing the
        # standalone desktop must not strand the host with "Transport closed".
        # EOF and self.close still terminate it through lines().
        if self.role=='api-plugin-mcp':return False
        try:state=json.loads(self.signal.read_text('utf-8'))
        except (OSError,ValueError):state={}
        if self.role!='desktop' and state.get('state')=='stopped':return True
        # Externally launched MCP peers must also leave after a desktop crash.
        # A standalone MCP without a desktop remains supported before any exit.
        if self.role!='desktop' and time.monotonic()>=self.owner_check:
            from production_store import _process_state
            self.owner_check=time.monotonic()+.25
            if self.owner and _process_state(self.owner[0])!=(True,self.owner[1]):return True
            if not self.owner:
                for path in self.directory.glob('*.json'):
                    try:
                        row=json.loads(path.read_text('utf-8'))
                        if row.get('role')=='desktop' and row.get('installation')==self.install and _process_state(row['pid'])==(True,row['started']):
                            self.owner=(row['pid'],row['started']);break
                    except (OSError,ValueError,KeyError,TypeError):continue
        return False

    def lines(self,reader,limit):
        """A host's open stdin must not keep a shutdown MCP server alive."""
        values=queue.Queue(maxsize=1)
        def read():
            try:
                try:fd=reader.fileno()
                except (AttributeError,OSError,ValueError):fd=None
                pending=b''
                while not self.closed.is_set():
                    if fd is None:value=reader.readline(limit)
                    else:
                        while b'\n' not in pending and len(pending)<limit:
                            chunk=_read_input(fd,min(65536,limit-len(pending)),self.closed)
                            if not chunk:break
                            pending+=chunk
                        if b'\n' in pending:value,pending=pending.split(b'\n',1);value+=b'\n'
                        else:value,pending=pending,b''
                    while not self.closed.is_set():
                        try:values.put(value,timeout=.1);break
                        except queue.Full:pass
                    if not value:return
            except (OSError,ValueError):
                try:values.put_nowait(b'')
                except queue.Full:pass
        threading.Thread(target=read,daemon=True,name='Yingzao-Stdin').start()
        while not self.requested():
            try:value=values.get(timeout=.1)
            except queue.Empty:continue
            if not value:return
            if self.requested():return
            yield value

    def close(self):
        self.closed.set();self.record.unlink(missing_ok=True)


def request_shutdown(data_root,*,install_root=None,timeout=8):
    """Ask only currently registered peers in this installation to drain/exit."""
    from app_paths import application_root
    from open_source_jobs import write
    from production_store import _process_state
    install=str(Path(install_root or application_root()).resolve()).casefold()
    directory=Path(data_root)/'runtime'/'processes';directory.mkdir(parents=True,exist_ok=True)
    key=hashlib.sha256(install.encode()).hexdigest()[:24];peers=[]
    for path in directory.glob('*.json'):
        if path.name.startswith('shutdown-'):continue
        try:
            row=json.loads(path.read_text('utf-8'))
            if row['installation']!=install or row['pid']==os.getpid() or row['role'] not in ('production-mcp','local-art-mcp'):continue
            alive,started=_process_state(row['pid'])
            if alive is True and started is not None and started==row['started']:peers.append(row)
        except (OSError,ValueError,KeyError,TypeError):continue
    write(directory/('shutdown-'+key+'.json'),{'nonce':uuid.uuid4().hex,'state':'stopped','at':time.time()})
    deadline=time.monotonic()+timeout
    while peers and time.monotonic()<deadline:
        peers=[row for row in peers if _process_state(row['pid'])==(True,row['started'])]
        if peers:time.sleep(.05)
    for row in peers:terminate_registered_peer(row,install)
    deadline=time.monotonic()+3
    while peers and time.monotonic()<deadline:
        peers=[row for row in peers if _process_state(row['pid'])==(True,row['started'])]
        if peers:time.sleep(.05)
    return {'requested':True,'remaining_pids':[row['pid'] for row in peers]}


def terminate_registered_peer(row,install):
    """Bounded fallback: verify executable and creation on the SAME open handle."""
    if os.name!='nt' or row.get('installation')!=install or row.get('role') not in ('production-mcp','local-art-mcp'):return False
    expected=executable_path().casefold()
    if str(row.get('executable','')).casefold()!=expected:return False
    from ctypes import wintypes as W
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];kernel.OpenProcess.restype=W.HANDLE
    kernel.GetProcessTimes.argtypes=[W.HANDLE,*([ctypes.POINTER(W.FILETIME)]*4)]
    kernel.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,ctypes.POINTER(W.DWORD)]
    kernel.TerminateProcess.argtypes=[W.HANDLE,W.UINT];kernel.CloseHandle.argtypes=[W.HANDLE]
    handle=kernel.OpenProcess(0x1000|0x1,False,row['pid'])
    if not handle:return False
    try:
        values=[W.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle,*[ctypes.byref(v) for v in values]):return False
        if ((values[0].dwHighDateTime<<32)|values[0].dwLowDateTime)!=row['started']:return False
        size=W.DWORD(32768);path=ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle,0,path,ctypes.byref(size)) or path.value.casefold()!=expected:return False
        return bool(kernel.TerminateProcess(handle,0))
    finally:kernel.CloseHandle(handle)
