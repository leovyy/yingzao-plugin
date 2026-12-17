"""Local durable queue over the existing configured vision request/receipt path."""
import json,os,threading,time
from pathlib import Path
from aesthetic_library import database,get,_save
from errors import ProviderError


def snapshot(root):
    path=Path(root)/'memory/aesthetics/automatic-analysis.json'
    value=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else dict(state='idle',message='喂图保存后自动排队分析。')
    with database(root) as db:
        rows=[json.loads(r[0]) for r in db.execute('SELECT document FROM cases')]
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='automatic_analysis_state'").fetchone():
            saved=db.execute('SELECT document FROM automatic_analysis_state WHERE id=1').fetchone()
            if saved:value=json.loads(saved[0])
    local=[r for r in rows if r.get('provenance',{}).get('kind')=='explicit_plugin_reference']
    value.update(queued=sum(not r.get('analysis') and not r.get('analysis_job') for r in local),
                 analyzing=sum(r.get('status') in ('pending','analyzing') for r in local),
                 completed=sum(bool(r.get('analysis')) for r in local),
                 problems=sum(r.get('status') in ('uncertain','needs_attention','waiting_agent') for r in local))
    from desktop_settings import read
    from plugin_desktop import enabled
    if not read(root)['auto_analyze'] or not enabled(root):value.update(state='paused',message='自动分析已暂停；已保存素材保留。')
    return value


def _state(app,state,message,**extra):
    from plugin_aesthetics import _write
    value=dict(state=state,message=message,pid=os.getpid(),at=time.time(),automatic_retries=False,**extra)
    with database(app.root) as db:
        db.execute('CREATE TABLE IF NOT EXISTS automatic_analysis_state(id INTEGER PRIMARY KEY CHECK(id=1),document TEXT NOT NULL)')
        db.execute('INSERT OR REPLACE INTO automatic_analysis_state VALUES(1,?)',(json.dumps(value,ensure_ascii=False),))
    return value


def readiness(app):
    from configured_production import configuration
    from assistant_api import active_assistant
    try:
        values,config=configuration(app);model=config.get('models',{}).get('vision','')
        if not model or model.lower().startswith(('gpt-image','dall-e','imagen-')):
            return False,'请配置可看图并返回文字的分析模型；当前型号是生图模型。'
        available=config.get('assistant_api',{}).get('available') if active_assistant(config) else config.get('live_available')
        if not available or config.get('text_mode')!='responses' or config.get('config_error'):
            return False,'请先保存可用的看图服务、密钥和服务授权；保存后自动继续。'
        return True,''
    except ValueError:return False,'看图服务配置需要检查；保存后自动继续。'


def tick(app,*,on_configuration_required=None,case_id=None):
    from api_plugin import status
    from desktop_settings import read
    from plugin_aesthetics import analyze_batch,batch_status,upgrade_reference,reconcile_interrupted
    flags=status(app);settings=read(app.root)
    if not flags['enabled'] or not settings['auto_analyze']:
        return _state(app,'paused','自动分析已暂停；已保存的参考保留。')
    old=batch_status(app.root,case_id) if case_id else batch_status(app.root)
    if old.get('status')=='interrupted':
        reconcile_interrupted(app.root,case_id) if case_id else reconcile_interrupted(app.root)
    with database(app.root) as db:rows=[json.loads(r[0]) for r in db.execute('SELECT document FROM cases')]
    from reference_reanalysis import reserved_local_ids
    reserved=reserved_local_ids(app.root)
    rows=[r for r in rows if r['id'] not in reserved]
    rows=sorted((r for r in rows if r.get('provenance',{}).get('kind')=='explicit_plugin_reference' and not r.get('analysis') and not r.get('analysis_job')),key=lambda r:r['created_at'])
    if case_id:rows=[r for r in rows if r['id']==case_id]
    if not rows:
        if snapshot(app.root)['problems']:return _state(app,'needs_attention','部分原请求待核对；没有自动重发，其他新图片仍可分析。')
        return _state(app,'idle','新参考保存后自动分析；已分析的图片不会重复调用。')
    row=rows[0];project=row['scope'] if row['scope']!='global' else None
    if not row.get('provenance',{}).get('quality_checked_at'):
        _state(app,'checking_image','正在核对可用原图清晰度…',case_id=row['id'])
        try:upgrade_reference(app.root,row['id'],project)
        except (ValueError,OSError):pass # Keep original bytes; unavailable HQ never deletes a reference.
        with database(app.root) as db:
            db.execute('BEGIN IMMEDIATE');found=db.execute('SELECT document FROM cases WHERE id=?',(row['id'],)).fetchone()
            if not found:return _state(app,'idle','参考已删除，未派发分析。')
            row=json.loads(found[0])
            if row.get('analysis') or row.get('analysis_job'):return _state(app,'queued','参考已有处理回执，继续核对。')
            row['provenance']['quality_checked_at']=time.time();row['revision']+=1;_save(db,row)
    backend=settings['analysis_backend']
    def configured_route():
        if not flags['use_internal_api']:
            return _state(app,'internal_api_disabled','内部 API 已关闭；请启用后使用内部分析，或选择 Codex Agent。')
        ready,message=readiness(app)
        if ready:return None
        from configured_production import settings_path
        path=settings_path(app);stamp=path.stat().st_mtime_ns if path.is_file() else 0
        key=str(path)+':'+str(stamp)
        with app.lock:
            should_prompt=on_configuration_required and getattr(app,'_auto_reference_prompt',None)!=key
            if should_prompt:app._auto_reference_prompt=key
        if should_prompt:on_configuration_required()
        return _state(app,'configuration_required',message,case_id=row['id'])
    if backend=='internal_api':
        blocked=configured_route()
        if blocked:return blocked
    if app.closed.is_set():return _state(app,'paused','插件正在关闭，未派发新分析。')
    _state(app,'analyzing','正在由 Codex Agent 分析原图…' if backend=='codex_agent' else '正在使用映造内部看图 API 分析原图…',case_id=row['id'],backend=backend)
    try:
        result=analyze_batch(app,'automatic-feed:'+row['id'],case_ids=[row['id']],backend='codex_agent' if backend=='codex_agent' else 'configured_api')
    except ProviderError as error:
        if backend=='codex_agent' and error.outcome=='not_sent' and error.code in ('codex_unavailable','vision_unsupported','codex_capability_unsupported'):
            if not flags['use_internal_api']:return _state(app,'host_unavailable','Codex 未提供所需看图能力；内部 API 已关闭，原图保留等待。')
            blocked=configured_route()
            if blocked:return blocked
            _state(app,'analyzing','Codex 未提供看图能力，按已启用的内部 API 接续分析…',backend='internal_api',fallback_reason=error.code)
            result=analyze_batch(app,'automatic-feed:'+row['id'],case_ids=[row['id']])
        else:return _state(app,'host_unavailable',str(error),error_code=error.code,original_request_replayed=False)
    except ValueError:
        return _state(app,'queued','原分析执行锁仍在使用，等待原结果；没有重复派发。')
    latest=get(app.root,row['id'],project)
    if latest.get('analysis'):
        return _state(app,'completed','分析完成，设计观察已进入本地检索；喜欢与否由你选择。',case_id=row['id'])
    return _state(app,'needs_attention',result.get('reason') or '分析未完成，请核对原任务回执。',case_id=row['id'])


def start(app,stop):
    def work():
        from concurrent.futures import ThreadPoolExecutor
        from desktop_settings import read
        pool=ThreadPoolExecutor(max_workers=8,thread_name_prefix='Yingzao-Reference');active={};deferred={};last_reconciled=0
        try:
            while not stop.wait(1):
                try:
                    from plugin_desktop import library
                    from api_plugin import status
                    settings=read(app.root)
                    if time.monotonic()-last_reconciled>30:
                        from plugin_aesthetics import batch_status,reconcile_interrupted
                        for file in (Path(app.root)/'memory/aesthetics/analysis-workers').glob('*.json'):
                            if batch_status(app.root,file.stem).get('status')=='interrupted':reconcile_interrupted(app.root,file.stem)
                        last_reconciled=time.monotonic()
                    for ident,future in list(active.items()):
                        if not future.done():continue
                        try:value=future.result()
                        except Exception:value=dict(state='needs_attention')
                        deferred[ident]=time.monotonic()+(30 if value['state'] in ('host_unavailable','configuration_required','internal_api_disabled') else 3)
                        del active[ident]
                    if not status(app)['enabled']:continue
                    from reference_reanalysis import queued,run as rerun,reserved_local_ids
                    for job_id in queued(app.root):
                        if len(active)>=settings['analysis_concurrency']:break
                        key='reanalysis:'+job_id
                        if key not in active:active[key]=pool.submit(rerun,app,job_id)
                    if not settings['auto_analyze']:continue
                    reserved=reserved_local_ids(app.root)
                    with database(app.root) as db:rows=[json.loads(r[0]) for r in db.execute('SELECT document FROM cases')]
                    rows=[r for r in rows if r['id'] not in reserved]
                    rows=sorted((r for r in rows if r.get('provenance',{}).get('kind')=='explicit_plugin_reference' and not r.get('analysis') and not r.get('analysis_job')),key=lambda r:r['created_at'])
                    for row in rows:
                        if len(active)>=settings['analysis_concurrency']:break
                        ident=row['id']
                        if ident in active or deferred.get(ident,0)>time.monotonic():continue
                        active[ident]=pool.submit(tick,app,case_id=ident,on_configuration_required=lambda:library(app.root,'api'))
                except Exception:
                    _state(app,'needs_attention','自动分析暂未完成；原图和原请求回执保留。')
        finally:
            pool.shutdown(wait=True,cancel_futures=True)
            with app.lock:app.workers.discard(threading.current_thread())
    worker=threading.Thread(target=work,daemon=True,name='Yingzao-Automatic-Reference-Analysis')
    with app.lock:app.workers.add(worker)
    worker.start();return worker
