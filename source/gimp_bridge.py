"""Local GIMP 3 PDB transport. No desktop input, focus requests or model calls."""
import hashlib,json,os,re,shutil,subprocess,sys,time,uuid
from pathlib import Path
from open_source_jobs import sha,write

def folder(root):
    result=Path(root).resolve()/'gimp-bridge';result.mkdir(parents=True,exist_ok=True);return result

def read(path,default=None):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:return default

def discover(configured=''):
    candidates=[]
    if configured:
        p=Path(configured).expanduser()
        candidates=[p/'bin/gimp-3.exe',p/'bin/gimp-3.2.exe'] if p.is_dir() else [p]
    else:
        bundled=Path(__file__).with_name('gimp-runtime')/'bin/gimp-3.exe'
        if bundled.is_file():candidates.append(bundled)
        if os.name=='nt':
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
                for view in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
                    try:
                        with winreg.OpenKey(hive,r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GIMP-3_is1',0,winreg.KEY_READ|view) as key:
                            p=Path(winreg.QueryValueEx(key,'InstallLocation')[0]);candidates.extend([p/'bin/gimp-3.exe',p/'bin/gimp-3.2.exe'])
                    except OSError:pass
            for var in ('ProgramFiles','LOCALAPPDATA'):
                if os.environ.get(var):candidates.append(Path(os.environ[var])/'GIMP 3/bin/gimp-3.exe')
        p=shutil.which('gimp-3.exe')
        if p:candidates.append(Path(p))
    for p in candidates:
        if p.is_file() and p.suffix.lower()=='.exe':
            with p.open('rb') as stream:
                if stream.read(2)==b'MZ':return p.resolve()
    raise ValueError('尚未找到 GIMP 3，请在本机设置中选择安装目录或程序。')

def configure(root,executable):
    p=discover(executable);write(folder(root)/'config.json',dict(executable=str(p)));return dict(executable=str(p),configured=True,capabilities_verified=False)

def status(root,job_id=None):
    base=folder(root)
    if job_id:
        if not isinstance(job_id,str) or not re.fullmatch('[a-f0-9]{32}',job_id):raise ValueError('GIMP 操作编号无效。')
        job=read(base/'jobs'/job_id/'job.json')
        if job is None:raise ValueError('GIMP 操作不存在。')
        result=read(base/'jobs'/job_id/'result.json')
        value=dict(job,**(result or {}));trace=base/'jobs'/job_id/'events.jsonl'
        if trace.is_file():value['steps']=[json.loads(line) for line in trace.read_text(encoding='utf-8').splitlines() if line.strip()]
        return value
    config=read(base/'config.json',{});ready=read(base/'ready.json',{})
    try:p=str(discover(config.get('executable','')));available=True
    except ValueError:p=None;available=False
    from production_store import _process_state
    owner=read(base/'process.json',{});alive,started=_process_state(owner.get('pid',0))
    ready['connected']=bool(alive and started==owner.get('process_started') and time.time()-ready.get('heartbeat',0)<5)
    jobs=sorted((base/'jobs').glob('*/job.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:16]
    component=read(Path(__file__).with_name('GIMP_COMPONENT_STATUS.json'),{})
    return dict(component=component,builtin=bool(p and Path(p).is_relative_to(Path(__file__).with_name('gimp-runtime'))),available=available,executable=p,worker=ready,jobs=[status(root,p.parent.name) for p in jobs],transport='GIMP 3 Python/PDB',desktop_input=False,model_calls=0)

def ensure_worker(root):
    base=folder(root);ready=read(base/'ready.json',{})
    from production_store import _process_state
    process=read(base/'process.json',{})
    alive,started=_process_state(process.get('pid',0))
    if alive is None:return dict(status='needs_reconciliation',message='无法核对原 GIMP 进程，未重复启动。')
    if alive and started==process.get('process_started'):
        return dict(status='connected' if time.time()-ready.get('heartbeat',0)<5 else 'starting_or_busy')
    # Cross-process launch lease; never attach to or modify a user's other GIMP instance.
    lease=base/'launch.lock'
    try:
        fd=os.open(lease,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    except FileExistsError:
        if time.time()-lease.stat().st_mtime<30:return dict(status='starting')
        lease.unlink();return ensure_worker(root)
    try:
        config=read(base/'config.json',{});exe=discover(config.get('executable',''))
        # GIMP's default Windows python.exe interpreter creates a terminal even
        # when its GUI parent is hidden. Override only our isolated interpreter DB.
        pythonw=exe.parent/'pythonw.exe'
        if not pythonw.is_file():raise ValueError('本机 GIMP 缺少无控制台 Python 运行组件。')
        interpreters=base/'interpreters';interpreters.mkdir(exist_ok=True)
        (interpreters/'pygimp.interp').write_text(''.join(name+'='+pythonw.as_posix()+'\n' for name in ('python','python3','/usr/bin/python','/usr/bin/python3'))+':Python:E::py::python3:\n',encoding='utf-8')
        # Discover only the two installed vendor plug-ins required by this bridge.
        # Scanning every optional Python plug-in on first run is slow and spawns
        # unnecessary interpreters. These are local caches, never redistributed.
        plugins=base/'plug-ins';plugins.mkdir(exist_ok=True)
        vendor=exe.parent.parent/'lib/gimp/3.0/plug-ins'
        for name in ('python-eval','file-png'):
            target=plugins/name;target.mkdir(exist_ok=True)
            for source in (vendor/name).iterdir():
                if source.is_file():
                    destination=target/source.name
                    if not destination.is_file() or sha(source)!=sha(destination):shutil.copyfile(source,destination)
        gimprc=base/'bridge.gimprc';gimprc.write_text('(interpreter-path '+json.dumps(interpreters.as_posix())+')\n(plug-in-path '+json.dumps(plugins.as_posix())+')\n',encoding='utf-8')
        script=Path(__file__).with_name('third_party')/'gimp-adapter'/'gimp_pdb_worker.py'
        env={k:v for k,v in os.environ.items() if not k.startswith(('_PYI','PYTHON'))}
        env.update(GIMP3_DIRECTORY=str(base/'profile'),XIAOYING_GIMP_ROOT=str(base),PYINSTALLER_RESET_ENVIRONMENT='1')
        env['PATH']=str(exe.parent)+os.pathsep+env.get('PATH','')
        expression='exec(compile(open('+repr(str(script))+',encoding="utf-8").read(),'+repr(str(script))+',"exec"))'
        (base/'stop.request').unlink(missing_ok=True)
        args=[str(exe),'--new-instance','--no-interface','--no-splash','--no-fonts','--no-data','--gimprc',str(gimprc),'--console-messages','--batch-interpreter=python-fu-eval','--batch',expression,'--quit']
        options={}
        if os.name=='nt':
            startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow=0
            options.update(startupinfo=startup,creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        with (base/'worker.log').open('ab') as log:
            child=subprocess.Popen(args,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,**options)
        write(base/'process.json',dict(pid=child.pid,process_started=_process_state(child.pid)[1],executable=str(exe),started_at=time.time(),no_activate=True))
        return dict(status='starting',pid=child.pid)
    except Exception:
        lease.unlink(missing_ok=True);raise

def rectangles(values,size):
    if not isinstance(values,list) or not 1<=len(values)<=64:raise ValueError('请声明 1～64 个原生像素选区。')
    for box in values:
        if not isinstance(box,list) or len(box)!=4 or any(type(v) is not int for v in box):raise ValueError('选区应为整数 [x0,y0,x1,y1)。')
        x,y,x1,y1=box
        if not 0<=x<x1<=size[0] or not 0<=y<y1<=size[1]:raise ValueError('选区越过本件原生范围。')
    return values

def submit(root,session_id,action='open',asset_id=None,rects=None,keep=False,job_id=None):
    from cutgen_workflow import CutgenSession
    if action not in ('open','select','mask','export'):raise ValueError('未支持的 GIMP 原生操作。')
    if not isinstance(session_id,str) or not re.fullmatch('[a-f0-9]{64}',session_id):raise ValueError('切图会话编号无效。')
    cut=CutgenSession(Path(root)/'slicing'/session_id);doc=cut.check_source()
    selected=next((r for r in doc['regions'] if r['id']==asset_id),None)
    if action!='open' and not selected:raise ValueError('请指定本件素材。')
    if rects is not None:rectangles(rects,selected['output']['size'] if selected else doc['source_size'])
    if action in ('select','mask') and rects is None:raise ValueError('本次操作需要明确选区。')
    if type(keep) is not bool:raise ValueError('蒙版保留设置无效。')
    base=folder(root);ident=job_id or uuid.uuid4().hex
    if not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('GIMP 操作编号无效。')
    work=base/'jobs'/ident
    request=dict(id=ident,session_id=session_id,asset_id=asset_id,action=action,rects=rects,keep=keep,revision=doc['revision'])
    if work.exists():
        old=read(work/'request.json')
        if not old or {k:v for k,v in old.items() if k!='revision'}!={k:v for k,v in request.items() if k!='revision'}:raise ValueError('操作编号已绑定另一输入。')
        result=status(root,ident)
        if result['status']=='queued':result['worker']=ensure_worker(root)
        return result
    # Snapshot immutable task inputs. GIMP never receives write access to original paths.
    work.mkdir(parents=True);rows=[]
    source=work/'reference.png';shutil.copyfile(cut.folder/'source.png',source)
    for row in doc['regions']:
        out=row.get('output')
        if not out:continue
        p=cut.folder/out['file']
        if sha(p)!=out['sha256']:raise ValueError('素材基准指纹发生变化。')
        copied=work/(row['id']+'.png');shutil.copyfile(p,copied)
        rows.append(dict(id=row['id'],name=row['name'],box=row['box'],size=out['size'],path=str(copied),sha256=out['sha256']))
    write(work/'request.json',request);write(work/'inputs.json',dict(source=str(source),rows=rows))
    write(work/'job.json',dict(id=ident,status='queued',action=action,session_id=session_id,asset_id=asset_id,created_at=time.time(),model_calls=0,desktop_input=False))
    selection=Path(root)/'workbench-selection.json'
    write(selection,dict(read(selection,{}),session_id=session_id,asset_id=asset_id,view='gimp'))
    launch=ensure_worker(root)
    return dict(status(root,ident),worker=launch)

def apply(root,job_id,expected_sha256,rects):
    """Explicit import to a review candidate. All pixels outside rects stay exact."""
    from cutgen_workflow import CutgenSession
    from PIL import Image,ImageDraw
    import io
    job=status(root,job_id)
    if job['status']!='completed' or not job.get('asset_id') or not job.get('preview'):raise ValueError('该操作尚无可回写的独立素材原返。')
    work=folder(root)/'jobs'/job_id;inputs=read(work/'inputs.json');row=next(r for r in inputs['rows'] if r['id']==job['asset_id'])
    cut=CutgenSession(Path(root)/'slicing'/job['session_id'])
    receipt=read(work/'applied.json')
    if receipt:
        if receipt['raw_sha256']!=expected_sha256 or receipt['rects']!=rects:raise ValueError('原返已按另一范围回写。')
        return dict(receipt,idempotent=True)
    current=next((r for r in cut.read()['regions'] if r['id']==row['id']),None)
    if current is None:raise ValueError('该素材已从当前清单移除，未回贴原返。')
    if current['output']['sha256']!=row['sha256']:raise ValueError('打开 GIMP 后素材已更新，保留导出原返，未覆盖新版本。')
    path=work/'preview.png'
    if sha(path)!=expected_sha256:raise ValueError('GIMP 导出原返指纹不符。')
    rectangles(rects,row['size']);mask=Image.new('L',tuple(row['size']));draw=ImageDraw.Draw(mask)
    for x,y,x1,y1 in rects:draw.rectangle((x,y,x1-1,y1-1),fill=255)
    data=io.BytesIO();mask.save(data,format='PNG')
    provenance=dict(tool='GIMP',transport='native-pdb',job_id=job_id,raw_sha256=expected_sha256,repair_rects=rects,model_calls=0)
    saved=cut.apply_generated(row['id'],path,mask=data.getvalue(),provenance=provenance,expected_sha256=expected_sha256,expected_base_sha256=row['sha256'])
    out=next(r['output'] for r in saved['regions'] if r['id']==row['id']);cut.reconstruction()
    receipt=dict(status='saved',job_id=job_id,raw_sha256=expected_sha256,rects=rects,output=out,accepted=False,model_calls=0)
    write(work/'applied.json',receipt);return receipt
