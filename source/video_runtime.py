"""Verified offline FFmpeg component bundled with the desktop installer."""
import hashlib,json,os,tempfile,threading,time,zipfile
from functools import lru_cache
from pathlib import Path

@lru_cache(maxsize=1)
def component_lock():
    return json.loads((Path(__file__).with_name('third_party')/'ffmpeg/COMPONENT_LOCK.json').read_text('utf-8'))


def bundled_directory():
    from app_paths import application_root
    return application_root()/'OpenSource/ffmpeg'


def directory(root):
    path=(Path(root)/'tools/ffmpeg').resolve()
    if not path.is_relative_to(Path(root).resolve()):raise ValueError('视频组件目录无效。')
    return path


@lru_cache(maxsize=16)
def _checked(path,size,modified,changed,expected,bucket):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()==expected


def verified_executable(path,*,cached=False):
    path=Path(path)
    if path.is_symlink() or not path.is_file():return None
    try:
        expected=component_lock()['files']['ffmpeg.exe']
        stat=path.stat()
        if stat.st_size!=expected['bytes']:return None
        if cached:
            valid=_checked(path,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,expected['sha256'],int(time.monotonic()/3))
        else:
            # Windows timestamps can be unchanged after a rapid same-size write.
            # Never authorize an actual execution using the display-only cache.
            with path.open('rb') as stream:valid=hashlib.file_digest(stream,'sha256').hexdigest()==expected['sha256']
        return str(path) if valid else None
    except (OSError,ValueError,KeyError):return None


def bundled_executable(*,cached=False):return verified_executable(bundled_directory()/'ffmpeg.exe',cached=cached)


def managed_executable(root,*,cached=False):return verified_executable(directory(root)/'ffmpeg.exe',cached=cached)


def repair_available():
    path=bundled_directory()/'runtime.zip'
    return path.is_file() and not path.is_symlink()


def install(root):
    """Repair into user data without network or changing the installation folder."""
    if not repair_available():raise ValueError('内置视频组件缺失，请通过软件更新重新安装。')
    folder=directory(root);folder.mkdir(parents=True,exist_ok=True)
    expected=component_lock()['files']['ffmpeg.exe']
    with zipfile.ZipFile(bundled_directory()/'runtime.zip') as archive:
        item=archive.getinfo('ffmpeg.exe')
        if item.file_size!=expected['bytes']:raise ValueError('内置视频组件未通过完整性校验。')
        binary=archive.read(item)
    if hashlib.sha256(binary).hexdigest()!=expected['sha256']:raise ValueError('内置视频组件未通过完整性校验。')
    with tempfile.TemporaryDirectory(dir=folder) as stage:
        source=Path(stage)/'ffmpeg.exe';source.write_bytes(binary)
        os.replace(source,folder/'ffmpeg.exe')
    if not managed_executable(root):raise ValueError('视频组件修复后未通过校验。')


def status(app):
    from video_feed import resolve_executable
    try:_,origin=resolve_executable(app.root,cached=True);ready=True
    except ValueError:origin=None;ready=False
    return dict(getattr(app,'video_runtime_state',{}),ready=ready,origin=origin,repair_available=repair_available())


def start(app):
    with app.lock:
        current=status(app)
        if current.get('ready') or current.get('running'):return current
        if not current['repair_available']:raise ValueError('内置视频组件缺失，请通过软件更新重新安装。')
        app.video_runtime_state=dict(running=True)
        def work():
            result={}
            try:install(app.root)
            except (OSError,ValueError,KeyError,zipfile.BadZipFile):result['error']='无法修复内置视频组件，请通过软件更新重新安装。'
            finally:
                with app.lock:app.video_runtime_state=result;app.workers.discard(threading.current_thread())
        thread=threading.Thread(target=work,daemon=True,name='Yingzao-Video-Runtime')
        app.workers.add(thread);thread.start()
        return status(app)
