"""Durable, project-bound quick jobs shared by Yaya, chat and the workbench."""
import copy,hashlib,json,os,queue,sqlite3,tempfile,threading,time,uuid
from pathlib import Path
from contextlib import contextmanager

ACTIONS={'feed':'喂图学习','compress':'压缩图片','slice':'切控件','erase':'白底抠图'}
VIDEO_ACTIONS=('feed','compress')
TERMINAL={'completed','failed','cancelled','needs_attention'}

@contextmanager
def database(root):
    db=sqlite3.connect(Path(root)/'pet-jobs.sqlite3',timeout=15)
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,created REAL,document TEXT NOT NULL)')
            yield db
    finally:db.close()

def jobs(root):
    with database(root) as db:
        stored=db.execute("SELECT document FROM jobs WHERE json_extract(document,'$.status') IN ('running','queued','needs_attention','failed') OR id IN (SELECT id FROM jobs ORDER BY created DESC LIMIT 80) ORDER BY created DESC").fetchall()
        rows=[]
        from production_store import _process_state
        for (raw,) in stored:
            row=json.loads(raw)
            if row['status'] in ('queued','running'):
                owner=row.get('owner',{});alive,stamp=_process_state(owner.get('pid',0))
                if alive is False or (stamp is not None and stamp!=owner.get('started')):
                    row.update(status='needs_attention',message='原进程已退出，已有结果保留。')
                    db.execute('UPDATE jobs SET document=? WHERE id=? AND document=?',(json.dumps(row,ensure_ascii=False),row['id'],raw))
            rows.append(row)
        return rows

def save(root,row):
    with database(root) as db:db.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?)',(row['id'],row['created_at'],json.dumps(row,ensure_ascii=False)))

def defaults(root):
    from tool_defaults import DEFAULTS,validate
    path=Path(root)/'quick-tool-settings.json'
    try:raw=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):raw={}
    return {k:validate(k,raw.get(k)) for k in DEFAULTS}

def set_defaults(root,action,values):
    from tool_defaults import validate
    from open_source_jobs import write
    if action not in ('compress','slice','erase'):raise ValueError('此功能没有处理设置。')
    result=defaults(root);result[action]=validate(action,values);write(Path(root)/'quick-tool-settings.json',result);return result

def _owner():
    from production_store import _process_state
    pid=os.getpid()
    return dict(pid=pid,started=_process_state(pid)[1])

def _launch(app,row):
    if not hasattr(app,'pet_cancels'):app.pet_cancels={}
    if not hasattr(app,'pet_resume'):app.pet_resume=threading.Event();app.pet_resume.set()
    stop=threading.Event();app.pet_cancels[row['id']]=stop
    thread=threading.Thread(target=_work,args=(app,row,stop),daemon=True,name='Yaya-'+row['action'])
    app.workers.add(thread);thread.start()

def _completed_sources(row):
    if 'completed_sources' in row:return set(row['completed_sources'])
    # Older feed jobs always recorded exactly one result per attempted image.
    if row['action']=='feed' and len(row['items'])==row['done']:
        return {i for i,item in enumerate(row['items'],1) if not item.get('error')}
    if not row['items'] and not row['done']:return set()
    return None

def _can_restart(row):
    if row['status'] not in ('failed','needs_attention','cancelled') or not row.get('sources'):return False
    completed=_completed_sources(row)
    if completed is None or len(completed)>=len(row['sources']):return False
    # A partially delivered cut needs manual review, not a second cut of
    # the same source that could overwrite the successful pieces.
    return not any(item.get('source_index') and item['source_index'] not in completed
                   and not item.get('error') for item in row['items'])

def restart(app,ident,*,expected_attempt=None):
    with app.lock:
        jobs(app.root)  # Reconcile abandoned workers before taking the write lock.
        with database(app.root) as db:
            db.execute('BEGIN IMMEDIATE')
            stored=db.execute('SELECT document FROM jobs WHERE id=?',(ident,)).fetchone()
            if not stored:raise ValueError('任务已不存在。')
            row=json.loads(stored[0])
            if expected_attempt is not None and row.get('attempt',1)!=expected_attempt:
                return dict(id=ident,status=row['status'],idempotent=True,message='任务状态已变化。')
            if row['status'] in ('queued','running'):
                return dict(id=ident,status=row['status'],idempotent=True,message='这项任务已经在队列中。')
            if not _can_restart(row):raise ValueError('这项任务没有可重新开始的图片。')
            completed=_completed_sources(row)
            if 'completed_sources' not in row:
                for index,item in enumerate(row['items'],1):item['source_index']=index
            row.update(status='queued',owner=_owner(),completed_sources=sorted(completed),
                       done=len(completed),attempt=row.get('attempt',1)+1,
                       message='已重新排队，将继续处理未完成的图片')
            for field in ('finished_at','started_at','stage'):row.pop(field,None)
            db.execute('UPDATE jobs SET document=? WHERE id=?',(json.dumps(row,ensure_ascii=False),ident))
        _launch(app,row)
    return dict(id=ident,status='queued',message='已重新排队，将继续处理未完成的图片。')

def feed_project(app,project_id=None):
    selected=project_id or app.active.get('project_id')
    if not selected:raise ValueError('请先打开或创建项目，再喂入参考素材。')
    app.store.get(selected)
    return selected


def _job_folder(root,ident,project_storage):
    if not project_storage:return Path(root)/'quick-jobs'/ident
    from aesthetic_library import _media_directory
    return _media_directory(root,'feed-jobs',project_storage)/ident


def submit(app,action,paths,project_id=None,*,ident=None,display_names=None,remote_urls=None):
    if action not in ACTIONS:raise ValueError('请选择喂图、压缩、切控件或白底抠图。')
    if action=='feed':project_id=feed_project(app,project_id)
    elif project_id:app.store.get(project_id)
    if remote_urls is not None:
        from web_image_drop import image_url
        if paths or not isinstance(remote_urls,list) or not 1<=len(remote_urls)<=8:raise ValueError('每次最多拖入8张网页图片。')
        remote_urls=[image_url(url,allow_pin=action in VIDEO_ACTIONS) for url in remote_urls]
    elif not isinstance(paths,list) or not 1<=len(paths)<=200:raise ValueError('一次最多200个文件。')
    from compression_session import EXTENSIONS
    from desktop_jobs import expand_images
    from video_feed import VIDEO_EXTENSIONS,check_size,copy_video
    extensions=EXTENSIONS|VIDEO_EXTENSIONS if action in VIDEO_ACTIONS else EXTENSIONS
    expanded,skipped=expand_images(paths,extensions=extensions) if remote_urls is None else ([],[])
    if not expanded and not remote_urls:raise ValueError('没有可处理的图片或视频。' if action in VIDEO_ACTIONS else '没有支持的图片。请拖入PNG、JPEG或WebP等图片文件。')
    if display_names is not None and (not isinstance(display_names,list) or len(display_names)!=len(expanded) or any(not isinstance(n,str) or not n or len(n)>240 for n in display_names)):raise ValueError('图片名称无效。')
    images=[path for path in expanded if path.suffix.lower() not in VIDEO_EXTENSIONS]
    for path in expanded:
        if path.suffix.lower() in VIDEO_EXTENSIONS:check_size(path.stat().st_size)
    if sum(p.stat().st_size for p in images)>256*1024*1024:raise ValueError('一批图片总大小不能超过256MiB，请分批提交。')
    if any(p.stat().st_size>40*1024*1024 for p in images):raise ValueError('单张图片不能超过40MiB。')
    ident=ident or uuid.uuid4().hex
    if not isinstance(ident,str) or len(ident)>100 or not all(c.isalnum() or c=='-' for c in ident):raise ValueError('任务编号无效。')
    with app.lock:
        existing=next((r for r in jobs(app.root) if r['id']==ident),None)
        if existing:
            if existing['action']!=action or existing['project_id']!=project_id or existing.get('input_paths')!=(remote_urls or [str(p) for p in expanded]):raise ValueError('任务编号已绑定。')
            return existing
        storage=project_id if action=='feed' else None
        folder=_job_folder(app.root,ident,storage);folder.mkdir(parents=True,exist_ok=False)
        sources=[dict(url=url,name='网页参考图') for url in remote_urls] if remote_urls else []
        if remote_urls and action in VIDEO_ACTIONS:
            from web_image_drop import is_web_video
            for source in sources:
                if is_web_video(source['url']):source.update(media='video',name='网页参考视频')
        for source_index,path in enumerate(expanded):
            name=Path(display_names[source_index]).name if display_names else path.name
            if path.suffix.lower() in VIDEO_EXTENSIONS:
                target=folder/(f'{source_index}-video'+path.suffix.lower())
                try:
                    with path.open('rb') as stream:
                        size=os.fstat(stream.fileno()).st_size
                        digest=copy_video(stream,target,size)
                        if stream.read(1):raise ValueError('视频在读取期间发生变化，请重试。')
                except (OSError,ValueError):
                    target.unlink(missing_ok=True);raise
                sources.append(dict(path=str(target),name=name,sha256=digest,media='video'))
                continue
            if path.stat().st_size>40*1024*1024:raise ValueError('单张图片不能超过40MiB。')
            data=path.read_bytes();digest=hashlib.sha256(data).hexdigest()
            prefix=f'{source_index}-' if action=='feed' else ''
            target=folder/(prefix+digest+path.suffix.lower())
            target.write_bytes(data);sources.append(dict(path=str(target),name=name,sha256=digest))
        title=ACTIONS[action]
        if any(source.get('media')=='video' for source in sources):
            all_videos=all(source.get('media')=='video' for source in sources)
            title=('喂视频学习' if all_videos else '喂图与视频学习') if action=='feed' else ('压缩视频' if all_videos else '压缩图片与视频')
        row=dict(id=ident,action=action,title=title,project_id=project_id,project_storage=storage,status='queued',created_at=time.time(),sources=sources,input_paths=remote_urls or [str(p) for p in expanded],owner=_owner(),total=len(sources),done=0,items=[],completed_sources=[],skipped=skipped,settings=defaults(app.root).get(action,{}),message='已加入丫丫的任务队列')
        save(app.root,row)
        _launch(app,row)
    return copy.deepcopy(row)


def _verify_video(path,source):
    from video_feed import check_size
    check_size(path.stat().st_size)
    with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    if digest!=source['sha256']:raise ValueError('视频副本发生变化，任务已停止。')
    return digest


def _feed_video(app,row,source,path,stop):
    from aesthetic_library import feed,find_video
    from video_feed import compress
    digest=_verify_video(path,source)
    previous=find_video(app.root,digest)
    if previous:return dict(case=previous,duplicate=True)
    row.update(stage='compress',message='正在用 FFmpeg 压缩视频 · '+source['name']);save(app.root,row)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        target=Path(folder)/'compressed.mp4'
        storyboard,info=compress(path,target,digest,stop)
        if stop.is_set():raise ValueError('视频压缩已停止。')
        return feed(app.root,storyboard,source['name'],project_id=row['project_id'],video=(target,info))

def _work(app,row,stop):
    from video_feed import VideoTooLarge
    try:
        while not app.pet_resume.wait(.2):
            if stop.is_set():break
        if stop.is_set():row.update(status='cancelled',message='已取消排队任务',finished_at=time.time());save(app.root,row);return
        row.update(status='running',started_at=time.time());save(app.root,row)
        from desktop_jobs import DesktopJobs
        helper=DesktopJobs.__new__(DesktopJobs);helper.stop=stop;helper.events=queue.Queue()
        output=_job_folder(app.root,row['id'],row.get('project_storage'))/'results';output.mkdir(exist_ok=True)
        completed=set(row['completed_sources'])
        attempted=set(completed)
        for index,source in enumerate(row['sources'],1):
            if index in completed:continue
            while not app.pet_resume.wait(.2):
                row.update(status='queued',message='本机队列已暂停');save(app.root,row)
                if stop.is_set():break
            if stop.is_set():break
            row['status']='running'
            row['message']=f"{row['title']} · {index}/{row['total']} · {source['name']}";save(app.root,row)
            try:
                cached=Path(source['path']).resolve() if source.get('path') else None
                if cached and not cached.is_relative_to(output.parent.resolve()):
                    raise ValueError('图片副本路径不属于此任务。')
                if source.get('url') and (cached is None or not cached.is_file()):
                    from web_image_drop import fetch_image,fetch_video,is_pinterest_page,resolve_pinterest_pin,is_web_video
                    media_url=source['url']
                    if row['action'] in VIDEO_ACTIONS and is_pinterest_page(media_url):
                        row.update(stage='fetch',message='正在读取 Pinterest 图钉');save(app.root,row)
                        media_url=resolve_pinterest_pin(media_url,stop)
                        if is_web_video(media_url):
                            source['media']='video'
                            if row['total']==1:row['title']='喂视频学习' if row['action']=='feed' else '压缩视频'
                    is_video=source.get('media')=='video'
                    fetch=fetch_video if is_video else fetch_image
                    row.update(stage='fetch',message=('正在读取网页视频 · ' if is_video else '正在读取网页图片 · ')+str(index)+'/'+str(row['total']));save(app.root,row)
                    cache_name=f'web-inputs-{index}' if is_video or row['action']=='feed' else 'web-inputs'
                    source.update(fetch(media_url,output.parent/cache_name,stop))
                    row.update(stage='process',message='网页文件读取完成 · '+row['title']);save(app.root,row)
                path=Path(source['path'])
                is_video=source.get('media')=='video'
                if not is_video:
                    data=path.read_bytes()
                    if hashlib.sha256(data).hexdigest()!=source['sha256']:raise ValueError('原图副本发生变化，停止本项。')
                if row['action']=='feed':
                    from aesthetic_library import DUPLICATE_MESSAGE,feed
                    from aesthetic_learning import request_analysis
                    saved=_feed_video(app,row,source,path,stop) if is_video else feed(app.root,data,source['name'],project_id=row['project_id'])
                    if saved['duplicate']:
                        analysis=dict(status='duplicate',message='这段视频已在知识库中，已跳过保存和分析。' if is_video else DUPLICATE_MESSAGE)
                        if not any(other.get('path')==str(path) for other in row['sources'][index:]):
                            path.unlink(missing_ok=True)
                    if is_video:path.unlink(missing_ok=True)
                    if not saved['duplicate']:
                        analysis=request_analysis(app,saved['case']['id'],project_id=row['project_id'])
                        if not any(other.get('path')==str(path) for other in row['sources'][index:]):path.unlink(missing_ok=True)
                    items=[dict(case_id=saved['case']['id'],name=source['name'],duplicate=saved['duplicate'],analysis=analysis)]
                    if is_video:items[0]['video']=saved['case']['video']
                elif is_video:
                    from video_feed import encode_video
                    _verify_video(path,source)
                    row.update(stage='compress',message='正在用 FFmpeg 压缩视频 · '+source['name']);save(app.root,row)
                    target=output/(f'{index}-compressed.mp4')
                    with tempfile.TemporaryDirectory(dir=output) as folder:
                        temporary=Path(folder)/'compressed.mp4'
                        stats=encode_video(path,temporary,stop)
                        if stop.is_set():raise ValueError('视频压缩已停止。')
                        os.replace(temporary,target)
                    path.unlink(missing_ok=True)
                    items=[dict(path=str(target),name=Path(source['name']).stem+'-压缩.mp4',compression_result=stats,media='video')]
                else:
                    items=helper.process_file(row['action'],path,output,index,row['settings'],source_name=source['name'])
                    from compression_pipeline import deliver
                    for item in items:
                        if item.get('path') and Path(item['path']).suffix.lower()=='.png':
                            target=output/'ready'/Path(item['path']).name
                            item['compression']=deliver(item['path'],target);item['path']=str(target)
                if items and not any(item.get('error') for item in items):completed.add(index)
            except VideoTooLarge as exc:
                if source.get('path'):Path(source['path']).unlink(missing_ok=True)
                row.update(status='cancelled',message=str(exc),finished_at=time.time());save(app.root,row);return
            except Exception as exc:items=[dict(name=source['name'],error=str(exc)[:500])]
            row['items']=[item for item in row['items'] if item.get('source_index')!=index]
            row['items'].extend(dict(item,source_index=index) for item in items)
            row['items'].sort(key=lambda item:item['source_index'])
            attempted.add(index)
            row.update(done=len(attempted),completed_sources=sorted(completed));save(app.root,row)
        failed=len(attempted-completed)
        duplicates=sum(bool(item.get('duplicate')) for item in row['items'])
        if stop.is_set():
            message='已停止，已完成结果保留'
        elif failed:
            message=f"{row['done']-failed-duplicates} 张已处理，{failed} 张未完成"
        elif row['action']=='feed':
            message=f"{row['done']-duplicates} 项已收藏，分析状态见知识库" if row['done']>duplicates else ''
        else:
            message=f"{row['done']} 张已处理 · 原图保留"
        if duplicates:
            repeated='重复媒体' if any(item.get('video') for item in row['items']) else '重复图'
            message='，'.join(filter(None,(message,f'{duplicates} 项{repeated}已跳过保存和分析。')))
        row.update(status='cancelled' if stop.is_set() else 'needs_attention' if failed else 'completed',finished_at=time.time(),message=message)
        save(app.root,row)
    except Exception as exc:row.update(status='failed',message=str(exc)[:500],finished_at=time.time());save(app.root,row)
    finally:
        with app.lock:
            if app.pet_cancels.get(row['id']) is stop:app.pet_cancels.pop(row['id'],None)
            app.workers.discard(threading.current_thread())

def cancel(app,ident):
    with app.lock:
        token=getattr(app,'pet_cancels',{}).get(ident)
        if not token:raise ValueError('任务已结束或由其他进程拥有，未修改。')
        token.set()
    return dict(cancel_requested=True)

def control(app,action,job_id=None):
    with app.lock:
        if action=='focus':app.pet_focus_id=job_id;return dict(focus_id=job_id)
        if not hasattr(app,'pet_resume'):app.pet_resume=threading.Event();app.pet_resume.set()
        if action=='pause':app.pet_resume.clear()
        elif action=='resume':app.pet_resume.set()
        elif action=='cancel_queued':
            for row in jobs(app.root):
                if row['status']=='queued' and row['id'] in getattr(app,'pet_cancels',{}):app.pet_cancels[row['id']].set()
        else:raise ValueError('队列控制无效。')
    return dict(paused=not app.pet_resume.is_set())

def presentation(app):
    rows=jobs(app.root)
    for row in rows:
        row['can_restart']=_can_restart(row)
        row.pop('sources',None);row.pop('input_paths',None)
        for item in row['items']:
            if item.get('path') and Path(item['path']).is_file():item['file_id']=app.register_file(item['path'])
    return dict(jobs=rows,defaults=defaults(app.root),max_parallel=2)
