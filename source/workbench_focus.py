"""Ask the app to show its owned window. No synthetic input or arbitrary launch."""
import json,os,subprocess,sys,time,uuid
from pathlib import Path
from open_source_jobs import write

def wake(data_root):
    root=Path(data_root).resolve();folder=root/'runtime/workbench';info=folder/'desktop-info.json'
    if info.is_file():
        try:
            value=json.loads(info.read_text(encoding='utf-8-sig'))
            from production_store import _process_state
            if value.get('identity')=='xiaoying-web-workbench' and _process_state(value.get('pid'))[0] is True:
                write(folder/'focus.request',dict(nonce=uuid.uuid4().hex));return dict(status='wake_requested')
        except (OSError,ValueError,TypeError):pass
    if getattr(sys,'frozen',False) and os.name=='nt':
        # The installed MCP server can launch only its own GUI executable.
        folder.mkdir(parents=True,exist_ok=True);launch=folder/'launch.request'
        try:fd=os.open(launch,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
        except FileExistsError:
            if time.time()-launch.stat().st_mtime<15:return dict(status='starting')
            launch.unlink();fd=os.open(launch,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
        os.close(fd)
        env=dict(os.environ,YINGZAO_DATA_ROOT=str(root),PYINSTALLER_RESET_ENVIRONMENT='1')
        from process_lifetime import independent_flags
        process=subprocess.Popen([sys.executable],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,creationflags=independent_flags(subprocess.CREATE_NO_WINDOW))
        return dict(status='starting',pid=process.pid)
    return dict(status='not_running',message='打开映造工作台后，原可视化命令会继续执行。')
