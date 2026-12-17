from code_assets import code_asset
"""A reusable local UI endpoint; no model calls, dependency install or chat binding."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import threading
from urllib.parse import urlsplit
from urllib.request import urlopen, build_opener, ProxyHandler

def launch_browser(url):
    """Shell/browser handoff must not block task dispatch or cancel its owner."""
    result={}
    def open_window():
        import webbrowser
        try:result['accepted']=bool(webbrowser.open(url))
        except OSError:result['accepted']=False
    worker=threading.Thread(target=open_window,daemon=True,name='Yingzao-Browser-Handoff')
    worker.start();worker.join(.25)
    return dict(accepted=bool(result.get('accepted')),pending=worker.is_alive())


def marker(root):
    return Path(root)/'plugin-ui-endpoint.json'


def discover(root):
    root = Path(root).resolve()
    try:
        path=marker(root)
        if path.is_symlink() or path.stat().st_size>4096:return None
        value=json.loads(path.read_text(encoding='utf-8'))
        from runtime_identity import VERSION,PROTOCOL
        if value.get('runtime_version')!=VERSION or value.get('runtime_protocol')!=PROTOCOL:return None
        parsed=urlsplit(value['url'])
        import re
        if (parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or not parsed.port
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not re.fullmatch(r'/[A-Za-z0-9_-]{24,80}/',parsed.path)):
            return None
        if value.get('root_fingerprint')!=hashlib.sha256(str(root).encode()).hexdigest():return None
        opener=build_opener(ProxyHandler({}))
        with opener.open(value['url']+'api/plugin/identity',timeout=.6) as response:
            actual=json.loads(response.read(4096))
        return dict(value,frontend_seen=bool(actual.get('frontend_seen')),visible_projects=actual.get('visible_projects',[])) if actual.get('instance_id')==value['instance_id'] and actual.get('runtime_version')==VERSION and actual.get('runtime_protocol')==PROTOCOL else None
    except (OSError,ValueError,KeyError,TypeError):
        return None


def publish(server, root):
    from open_source_jobs import write
    from runtime_identity import VERSION,PROTOCOL
    value=dict(runtime_version=VERSION,runtime_protocol=PROTOCOL,url=server.url,instance_id=server.id,pid=os.getpid(),
               root_fingerprint=hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest())
    write(marker(root),value)
    return value


def retained_endpoint(root):
    """Recover only this data root's loopback address; never trust a remote URL."""
    import re
    root=Path(root).resolve()
    try:
        path=marker(root)
        if path.is_symlink() or path.stat().st_size>4096:return None
        value=json.loads(path.read_text(encoding='utf-8'));parsed=urlsplit(value['url'])
        from runtime_identity import PROTOCOL
        if value.get('root_fingerprint')!=hashlib.sha256(str(root).encode()).hexdigest() or value.get('runtime_protocol')!=PROTOCOL:return None
        if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or parsed.username or parsed.password or parsed.query or parsed.fragment:return None
        if not parsed.port or not 1024<=parsed.port<=65535 or not re.fullmatch(r'/[A-Za-z0-9_-]{24,80}/',parsed.path):return None
        return dict(port=parsed.port,token=parsed.path.strip('/'))
    except (OSError,ValueError,KeyError,TypeError):return None


def start_reusable_server(root,factory,**options):
    """Caller holds StartupLock. A different port owner is never stopped."""
    hint=retained_endpoint(root)
    if hint:
        try:return factory(root,**hint,**options).start()
        except OSError as error:
            import errno
            # Windows exclusive sockets report 10013 instead of address-in-use.
            if error.errno not in (errno.EADDRINUSE,10048,10013) and getattr(error,'winerror',None) not in (10048,10013):raise
    return factory(root,**options).start()


class StartupLock:
    """OS-released file lock, so two open commands cannot create two UI servers."""
    def __init__(self,root):self.path=Path(root)/'plugin-ui-start.lock'
    def __enter__(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.stream=self.path.open('a+b');self.stream.seek(0)
        if self.stream.read(1)==b'':self.stream.write(b'0');self.stream.flush()
        deadline=time.monotonic()+15
        while True:
            try:
                self.stream.seek(0)
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(self.stream.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(self.stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic()>deadline:self.stream.close();raise TimeoutError('插件启动正忙，请稍后重开。')
                time.sleep(.08)
    def __exit__(self,*_):
        self.stream.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(self.stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(self.stream.fileno(),fcntl.LOCK_UN)
        self.stream.close()


def open_ui(root, *, browser=True, project_id=None):
    root=Path(root).resolve()
    if project_id is not None:
        import re
        if not isinstance(project_id,str) or not re.fullmatch('[a-f0-9]{32}',project_id):
            raise ValueError('任务编号无效。')
    value=discover(root)
    if not value:
        if getattr(sys,'frozen',False):command=[sys.executable]
        else:
            python=Path(sys.executable)
            command=[str(python.with_name('pythonw.exe') if os.name=='nt' else python),
                     str(code_asset('launcher.py'))]
        command+=['--api-plugin-ui-serve',str(root)]
        subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,creationflags=0x08000000 if os.name=='nt' else 0)
        deadline=time.monotonic()+18
        while time.monotonic()<deadline:
            value=discover(root)
            if value:break
            time.sleep(.1)
        if not value:raise RuntimeError('插件页面未就绪；未调用模型。请查看启动错误记录。')
    if browser:
        import webbrowser
        webbrowser.open(value['url']+('workbench.html?project='+project_id if project_id else 'plugin.html'))
    return value


def serve(root):
    from production_host_bridge import ProductionBridge
    from configured_mcp import _app
    from api_plugin import initialize, workbench
    bridge=ProductionBridge(root)
    try:
        app=_app(bridge);app._plugin_live=True;initialize(app)
        from plugin_desktop import ensure
        ensure(root)
        workbench(bridge,open_browser=False)
        server=getattr(bridge,'_api_workbench',None)
        if server:
            while not server.closed.wait(1):pass
        return 0
    finally:bridge.close()
