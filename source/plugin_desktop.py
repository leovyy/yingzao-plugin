"""保留历史参考导入与分析接口，不创建任何桌面窗口。"""
import hashlib,json,os,sqlite3,time,tempfile,sys,threading,queue
from contextlib import closing
from pathlib import Path

def enabled(root):
    path=Path(root)/'workbench.sqlite3'
    if not path.is_file():return False
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row=db.execute('SELECT enabled FROM api_plugin_state WHERE id=1').fetchone()
            return bool(row and row[0])
    except sqlite3.Error:return False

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
