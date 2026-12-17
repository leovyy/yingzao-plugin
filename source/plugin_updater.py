"""Signed GitHub runtime updates, separate from all personal data."""
import base64,hashlib,json,os,re,shutil,stat,subprocess,sys,threading,time,urllib.request,uuid,zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from runtime_identity import VERSION
REPO='leovyy/yingzao-plugin'
# 新旧客户端分别验证各自的签名清单。
CHANNEL='https://github.com/'+REPO+'/releases/latest/download/'
MAX_PACKAGE=512*1024*1024

def version(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d+\.\d+\.\d+',value):raise ValueError('插件版本无效。')
    return tuple(map(int,value.split('.')))
def home(root):return Path(os.environ.get('YINGZAO_PLUGIN_HOME') or Path(root).resolve().parent).resolve()
def read(path,default=None,*,max_bytes=256*1024):
    if not path.is_file():return default
    if path.is_symlink() or (max_bytes is not None and path.stat().st_size>max_bytes):
        raise ValueError('本地更新记录无效。')
    with path.open(encoding='utf-8-sig') as stream:
        return json.load(stream)
def write(path,value):
    from local_library import atomic_text
    atomic_text(path,json.dumps(value,ensure_ascii=False,indent=2))
@contextmanager
def lock(base):
    base.mkdir(parents=True,exist_ok=True)
    with (base/'update.lock').open('a+b') as file:
        file.seek(0,2)
        if not file.tell():file.write(b'0');file.flush()
        file.seek(0)
        import msvcrt
        try:msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise ValueError('另一个更新程序正在工作。') from None
        try:yield
        finally:file.seek(0);msvcrt.locking(file.fileno(),msvcrt.LK_UNLCK,1)
def fetch(url,limit):
    p=urlsplit(url)
    if p.scheme!='https' or p.hostname!='github.com' or not p.path.startswith('/'+REPO+'/releases/') or p.username or p.password:raise ValueError('更新来源无效。')
    request=urllib.request.Request(url,headers={'User-Agent':'Yingzao-Plugin-Updater','Accept':'application/octet-stream'})
    with urllib.request.urlopen(request,timeout=45) as response:
        p=urlsplit(response.url)
        if p.scheme!='https' or p.hostname not in ('github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'):raise ValueError('下载跳转地址无效。')
        data=response.read(limit+1)
    if len(data)>limit:raise ValueError('下载大小超过限制。')
    return data
def verify_manifest(raw,signature,key=None):
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.exceptions import InvalidSignature
    key=key or Path(__file__).with_name('update-public.txt').read_bytes()
    try:serialization.load_pem_public_key(key).verify(base64.b64decode(signature,validate=True),raw,padding.PKCS1v15(),hashes.SHA256())
    except (ValueError,InvalidSignature):raise ValueError('更新签名校验失败，未安装。') from None
    v=json.loads(raw);version(v.get('version'))
    if v.get('schema')!=1 or v.get('repository')!=REPO or v.get('platform')!='windows-x64':raise ValueError('更新清单不适用于此插件。')
    if type(v.get('bytes'))is not int or not 0<v['bytes']<=MAX_PACKAGE or not re.fullmatch('[a-f0-9]{64}',v.get('sha256','')):raise ValueError('更新校验资料无效。')
    expected='https://github.com/'+REPO+'/releases/download/plugin-v'+v['version']+'/yingzao-plugin-'+v['version']+'-windows-x64.zip'
    if v.get('url')!=expected:raise ValueError('更新文件不属于该版本。')
    return v
def check():
    v=verify_manifest(fetch(CHANNEL+'genesis-update.json',65536),fetch(CHANNEL+'genesis-update.sig',4096))
    return dict(v,available=version(v['version'])>version(VERSION))
def unpack(archive,target):
    with zipfile.ZipFile(archive) as zipped:
        members=zipped.infolist();seen=set();size=0
        if len(members)>15000:raise ValueError('更新文件数量异常。')
        for m in members:
            name=m.orig_filename.rstrip('/');parts=name.split('/');key=name.casefold()
            if not name or '\\' in name or ':' in name or key in seen or any(p in ('','..','.') or p.endswith((' ','.')) or re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',p) for p in parts):raise ValueError('更新包路径无效。')
            seen.add(key);size+=m.file_size
            if stat.S_ISLNK(m.external_attr>>16) or size>2*1024**3:raise ValueError('更新包包含链接或展开大小异常。')
        for m in members:
            path=target/m.filename
            if m.is_dir():path.mkdir(parents=True,exist_ok=True);continue
            path.parent.mkdir(parents=True,exist_ok=True)
            with zipped.open(m) as src,path.open('xb') as dest:shutil.copyfileobj(src,dest)
    report=read(target/'BUNDLE_RESULT.json',max_bytes=None)
    if not report or report.get('schema')!=1:raise ValueError('更新包没有文件清单。')
    manifest={r['file']:r for r in report['files']}
    actual={p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file() and p.name!='BUNDLE_RESULT.json'}
    if actual!=set(manifest):raise ValueError('更新包文件集合不符。')
    for name,row in manifest.items():
        path=target/name
        with path.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
        if digest!=row['sha256'] or path.stat().st_size!=row['bytes']:raise ValueError('更新包文件指纹不符。')
    if not (target/'runtime/Yingzao.exe').is_file():raise ValueError('缺少插件运行时。')
def install(base,asset,fetcher=fetch,self_check=True):
    base=Path(base).resolve();version(asset['version']);versions=base/'versions';versions.mkdir(parents=True,exist_ok=True)
    with lock(base):
        current=read(base/'current.json',{})
        if current.get('version')==asset['version']:return dict(state='current',message='当前版本已安装。')
        if current.get('version') and version(asset['version'])<version(current['version']):raise ValueError('普通更新不能降级，请使用回退上一版本。')
        directory=versions/asset['version'];stage=versions/('.staging-'+uuid.uuid4().hex);archive=base/('.download-'+uuid.uuid4().hex+'.zip')
        try:
            data=fetcher(asset['url'],asset['bytes'])
            if len(data)!=asset['bytes'] or hashlib.sha256(data).hexdigest()!=asset['sha256']:raise ValueError('下载大小或SHA256不符。')
            archive.write_bytes(data);stage.mkdir();unpack(archive,stage)
            if self_check:
                p=subprocess.run([str(stage/'runtime/Yingzao.exe'),'--runtime-self-check'],capture_output=True,timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                if p.returncode or json.loads(p.stdout.decode('utf-8-sig')).get('version')!=asset['version']:raise ValueError('新运行时自检失败，当前版本保留。')
            if directory.exists():
                if read(directory/'installed-release.json',{}).get('sha256')!=asset['sha256']:raise ValueError('同版本已有不同内容，未覆盖。')
                # Re-verify the retained copy before switching to it.
                old=read(directory/'BUNDLE_RESULT.json',max_bytes=None)
                for row in old['files']:
                    f=directory/row['file']
                    if hashlib.sha256(f.read_bytes()).hexdigest()!=row['sha256']:raise ValueError('保留版本指纹变化。')
            else:write(stage/'installed-release.json',asset);stage.rename(directory)
            previous={k:v for k,v in current.items() if k!='previous'} if current else None
            write(base/'current.json',dict(version=asset['version'],path='versions/'+asset['version'],previous=previous,changed_at=time.time()))
            return dict(state='installed',version=asset['version'],message='更新已校验安装，重新连接映造后生效；本地资料保留。',restart_required=True)
        finally:
            archive.unlink(missing_ok=True)
            if stage.exists() and stage.parent.resolve()==versions.resolve() and stage.name.startswith('.staging-'):shutil.rmtree(stage)
def rollback(base):
    base=Path(base).resolve()
    with lock(base):
        current=read(base/'current.json',{});previous=current.get('previous')
        if not previous or not re.fullmatch(r'versions/\d+\.\d+\.\d+',previous.get('path','')):raise ValueError('没有可回退版本。')
        directory=base/previous['path'];report=read(directory/'BUNDLE_RESULT.json',max_bytes=None)
        if not report or not read(directory/'installed-release.json'):raise ValueError('上一版本不可用。')
        for row in report['files']:
            if hashlib.sha256((directory/row['file']).read_bytes()).hexdigest()!=row['sha256']:raise ValueError('上一版本校验失败。')
        write(base/'current.json',dict(previous,previous={k:v for k,v in current.items() if k!='previous'},changed_at=time.time()))
    return dict(state='rolled_back',message='已选择上一版本，重新连接映造后生效；本地资料保留。',restart_required=True)
def status(app):return dict(getattr(app,'update_status',dict(state='idle')),current_version=VERSION,repository=REPO)

def _execution_active(store):
    from image_concurrency import occupied
    from production_store import execution_owner_alive

    now = time.time()
    with store.connect() as db:
        if occupied(db, now):
            return True
    for project in store.list():
        lease = store.execution_lease(project['id'])
        if lease and lease['status'] == 'active' and execution_owner_alive(lease) is not False:
            return True
        for step in project.get('external_steps', {}).values():
            if (step.get('input_revision') == project['input_revision']
                    and step.get('status') in ('claimed', 'running')
                    and step.get('lease_until', 0) > now):
                return True
    return False

def operate(app,action='check'):
    if action=='status':return status(app)
    if action not in ('check','install','rollback'):raise ValueError('更新操作无效。')
    if action!='check':
        if not getattr(sys,'frozen',False) and not os.environ.get('YINGZAO_PLUGIN_HOME'):raise ValueError('开发源码模式不替换运行时。')
        if _execution_active(app.store):raise ValueError('映造仍有任务正在执行，请等任务结束后再更新。')
    with app.lock:
        if status(app)['state'] in ('checking','installing'):return status(app)
        app.update_status=dict(state='checking' if action=='check' else 'installing',message='更新程序正在工作，请等待原结果。')
        def work():
            try:
                if action=='rollback':result=rollback(home(app.root))
                else:
                    asset=check()
                    result=(dict(state='available' if asset['available'] else 'current',version=asset['version'],message='发现新版本 '+asset['version'] if asset['available'] else '已是当前发行版本。') if action=='check' else install(home(app.root),asset))
            except urllib.error.HTTPError as exc:
                result=dict(state='error', message=f'GitHub 更新渠道返回 HTTP {exc.code}，请稍后重试。')
            except (urllib.error.URLError, TimeoutError):
                result=dict(state='error', message='无法连接 GitHub 更新渠道，请检查网络后重试。')
            except Exception as exc:result=dict(state='error',message=str(exc) if isinstance(exc,ValueError) else '更新未完成，当前版本和本地资料保留。')
            with app.lock:app.update_status=result;app.workers.discard(threading.current_thread())
        worker=threading.Thread(target=work,daemon=True,name='Yingzao-Plugin-Update');app.workers.add(worker);worker.start()
    return status(app)
