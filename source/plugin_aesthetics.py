"""Plugin view and lossless recovery over the application's original aesthetic store.

Recovery establishes source provenance, never a user's taste or a model analysis.
No model, cloud or credential API is called by this module.
"""
import hashlib
import io
import json
from pathlib import Path
import re
import time
import uuid

from PIL import Image
from aesthetic_library import (analysis_completed_at, database, get, _save,
                               _normalized_pixels, _media_directory, image_path, feedback)


def sources(root):
    """Only installation-adjacent legacy folders; callers cannot supply paths."""
    root = Path(root).resolve()
    install = root.parent
    result = []
    for folder in sorted(install.glob('SharedAesthetics-legacy-media-*')):
        if folder.is_symlink() or not folder.is_dir():
            continue
        files = [p for p in folder.iterdir() if p.is_file() and not p.is_symlink()
                 and p.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp')]
        videos = [dict(name=p.name,path=str(p),bytes=p.stat().st_size) for p in folder.iterdir()
                  if p.is_file() and not p.is_symlink() and p.suffix.lower() in ('.mp4','.webm','.mov')]
        result.append(dict(id=hashlib.sha256(str(folder).encode()).hexdigest()[:24],
                           path=str(folder), files=len(files), retained_videos=videos))
    return result


def _pack_reference(data):
    """One full-resolution lossless pass; source bytes remain available for recovery."""
    result=dict(attempted=True,method='webp_lossless',before=len(data),after=len(data),pixel_exact=True,retained_source=True)
    try:
        with Image.open(io.BytesIO(data)) as image:
            pixels,digest=_normalized_pixels(image)
            out=io.BytesIO();pixels.save(out,'WEBP',lossless=True,quality=100,method=4,icc_profile=pixels.info.get('icc_profile',b''))
            candidate=out.getvalue()
            with Image.open(io.BytesIO(candidate)) as check:
                if _normalized_pixels(check)[1]!=digest:raise ValueError('Pixel verification failed')
            if len(candidate)<len(data):
                result.update(after=len(candidate),state='compressed',normalized_size=list(pixels.size));return candidate,result
        result['state']='kept_smaller_source'
    except (OSError,ValueError):result['state']='kept_source_after_compression_failure'
    return data,result

def _store_reference(root, data, name, collection, provenance, project_id=None, *, replace_id=None, expected_sha256=None):
    if not isinstance(data, bytes) or not 0 < len(data) <= 24 * 1024 * 1024:
        raise ValueError('参考图片须为不超过24MiB的PNG、JPEG或WebP。')
    with Image.open(io.BytesIO(data)) as original:
        if original.format not in ('PNG', 'JPEG', 'WEBP') or getattr(original, 'n_frames', 1) != 1:
            raise ValueError('参考图片须为单帧PNG、JPEG或WebP。')
        if original.width * original.height > 24_000_000:
            raise ValueError('参考图片像素过多。')
        original.load()
        size = list(original.size)
        ext = {'PNG': '.png', 'JPEG': '.jpg', 'WEBP': '.webp'}[original.format]
        preview, pixels = _normalized_pixels(original)
    digest = hashlib.sha256(data).hexdigest()
    scope = project_id or 'global'
    folder = _media_directory(Path(root).resolve(), 'images', scope)
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        replaced=None
        if replace_id:
            previous=db.execute('SELECT document FROM cases WHERE id=? AND scope=?',(replace_id,scope)).fetchone()
            if not previous:raise ValueError('待升级的参考不存在。')
            replaced=json.loads(previous[0])
            if replaced['sha256']!=expected_sha256 or replaced.get('analysis') or replaced.get('analysis_job'):
                raise ValueError('参考已变化或已有分析任务，未替换原图。')
            if size[0]<=replaced['size'][0] or size[1]<=replaced['size'][1]:return dict(case=replaced,duplicate=True,upgraded=False)
            if abs(size[0]/size[1]-replaced['size'][0]/replaced['size'][1])>.02:raise ValueError('高清候选比例不同，原图保留。')
        found = db.execute("SELECT document FROM cases WHERE sha=? AND scope IN ('global',?)", (digest,scope)).fetchone()
        if not found and not replace_id:
            # Backfill only visible references; never return another project's private case.
            for raw, in db.execute("SELECT document FROM cases WHERE scope IN ('global',?) AND sha NOT IN (SELECT sha FROM case_image_pixels)",(scope,)).fetchall():
                existing=json.loads(raw)
                try:
                    with Image.open(image_path(root,existing,False,db=db)) as im:known=_normalized_pixels(im)[1]
                    db.execute('INSERT OR REPLACE INTO case_image_pixels VALUES (?,?)',(existing['sha256'],known))
                except (OSError,ValueError):continue
            found=db.execute("SELECT cases.document FROM cases JOIN case_image_pixels ON cases.sha=case_image_pixels.sha WHERE pixels=? AND scope IN ('global',?)",(pixels,scope)).fetchone()
        if found:
            if replaced and json.loads(found[0])['id']!=replace_id:return dict(case=replaced,duplicate=True,upgraded=False)
            return dict(case=json.loads(found[0]), duplicate=True)
        if not replace_id:
            from bundled_preferences import rows as bundle_rows,image as bundle_image,operate as bundle_operate,public as bundle_public
            for bundled in bundle_rows(root,include_hidden=True):
                if not bundled.get('analysis') or not {digest,pixels}.intersection(bundled.get('match_hashes',[])):continue
                bundle_image(bundled['id']) # Validate actual packaged bytes before treating it as a duplicate.
                if bundled.get('hidden'):
                    from types import SimpleNamespace
                    bundle_operate(SimpleNamespace(root=root),'restore',bundled['id'],expected_revision=bundled['revision'])
                    bundled=next(r for r in bundle_rows(root) if r['id']==bundled['id'])
                return dict(case=bundle_public(bundled),duplicate=True,bundled=True)
        # Duplicate detection precedes compression and never replaces similar images.
        packed,compression=_pack_reference(data)
        preview.thumbnail((640, 640))
        preview.info.clear()
        buffer = io.BytesIO()
        preview.save(buffer, format='WEBP',quality=85)
        thumb_data = buffer.getvalue()
        folder.mkdir(parents=True, exist_ok=True)
        original_path = folder / (digest + ext)
        thumb_path = folder / (digest + '-preview-packed.webp')
        for path, content in ((original_path, data), (thumb_path, thumb_data)):
            if path.exists():
                if path.read_bytes() != content:
                    raise ValueError('已有审美素材字节不同，未覆盖。')
            else:
                path.write_bytes(content)
        row = dict(id=uuid.uuid5(uuid.NAMESPACE_URL, 'yingzao-aesthetic:' + scope + ':' + digest).hex,
                   scope=scope, storage_scope=scope, collection=collection, name=name,
                   sha256=digest, size=size,
                   original=str(original_path.relative_to(Path(root).resolve())),
                   preview=str(thumb_path.relative_to(Path(root).resolve())),
                   preview_sha256=hashlib.sha256(thumb_data).hexdigest(), preview_size=list(preview.size),
                   user_preference=dict(value='unknown', basis=provenance['kind'],
                                        meaning='参考素材已保存；没有据此推定用户喜欢或认可其中细节。'),
                   provenance=provenance, analysis=None, analysis_job=None, feedback=[],
                   revision=1, created_at=time.time(), status='saved')
        if replaced:
            row.update(id=replaced['id'],revision=replaced['revision']+1,created_at=replaced['created_at'],
                       user_preference=replaced['user_preference'],feedback=replaced.get('feedback',[]),
                       preference_choices=replaced.get('preference_choices',{}))
            row['provenance']['retained_previous_sources']=[*replaced.get('provenance',{}).get('retained_previous_sources',[]),
                {k:replaced.get(k) for k in ('sha256','size','original','preview')}]
            row['provenance']['upgraded_at']=time.time()
        db.execute('INSERT OR REPLACE INTO case_image_pixels VALUES (?,?)', (digest, pixels))
        _save(db, row)
        packed_path=original_path
        if packed!=data:
            packed_path=folder/(digest+'-original-packed.webp')
            if packed_path.exists() and packed_path.read_bytes()!=packed:raise ValueError('压缩素材已变化，未覆盖。')
            if not packed_path.exists():packed_path.write_bytes(packed)
        storage=dict(original=dict(source=row['original'],source_sha256=digest,path=str(packed_path.relative_to(Path(root).resolve())),sha256=hashlib.sha256(packed).hexdigest(),before=len(data),after=len(packed)),
                     preview=dict(source=row['preview'],source_sha256=row['preview_sha256'],path=row['preview'],sha256=row['preview_sha256'],before=len(thumb_data),after=len(thumb_data)),retain_source=True,compression=compression)
        db.execute('INSERT OR IGNORE INTO case_image_storage VALUES(?,?)',(digest,json.dumps(storage)))
        row['compression']=compression;_save(db,row)
    return dict(case=row, duplicate=False)


def upgrade_reference(root,ident,project_id=None):
    """Upgrade a pending Pinterest thumbnail without deleting its original bytes."""
    import tempfile
    from web_image_drop import fetch_reference,PINTEREST_IMAGE_HOST
    from urllib.parse import urlsplit
    row=get(root,ident,project_id);source=row.get('provenance',{}).get('source_url','')
    if row.get('analysis') or row.get('analysis_job') or urlsplit(source).hostname!=PINTEREST_IMAGE_HOST or '/originals/' in source:
        return dict(case=row,upgraded=False)
    with tempfile.TemporaryDirectory(prefix='yingzao-reference-upgrade-') as folder:
        result=fetch_reference(source,folder)
        provenance=dict(row['provenance'],source_url=result['source_url'],dragged_url=source)
        saved=_store_reference(root,Path(result['path']).read_bytes(),row['name'],row['collection'],provenance,project_id,
                               replace_id=ident,expected_sha256=row['sha256'])
        saved['upgraded']=saved['case']['sha256']!=row['sha256'];return saved


def recover(root, source_id=None):
    candidates = sources(root)
    if source_id is not None:
        candidates = [row for row in candidates if row['id'] == source_id]
        if not candidates:
            raise ValueError('恢复来源无效，请刷新原应用资料列表。')
    result = dict(imported=0, duplicates=0, failed=[], sources=candidates, model_calls=0,
                  cloud_uploads=0, metadata_reconstructed=False)
    for source in candidates:
        for path in sorted(Path(source['path']).iterdir()):
            if path.is_symlink() or not path.is_file() or path.suffix.lower() not in ('.png', '.jpg', '.jpeg', '.webp'):
                continue
            try:
                data = path.read_bytes()
                provenance = dict(kind='legacy_application_media', original_path=str(path),
                                  source_sha256=hashlib.sha256(data).hexdigest(),
                                  recovered_at=time.time(), metadata_status='missing',
                                  note='从应用遗留媒体恢复；原分析、用户反馈及原案例编号未找到。')
                saved = _store_reference(root, data, path.name, '应用原审美素材 · 待整理', provenance)
                result['duplicates' if saved['duplicate'] else 'imported'] += 1
            except (OSError, ValueError) as error:
                result['failed'].append(dict(file=path.name, error=str(error)[:300]))
    ledger = Path(root) / 'memory' / 'aesthetics' / 'plugin-recovery.json'
    ledger.parent.mkdir(parents=True, exist_ok=True)
    result['at'] = time.time()
    temporary = ledger.with_suffix('.tmp-' + uuid.uuid4().hex)
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(ledger)
    return result


def upload(app, data, name, collection='我的参考', project_id=None, source_url=None):
    from robot import safe_text
    if project_id:
        app.store.get(project_id)
    provenance=dict(kind='explicit_plugin_reference', metadata_status='not_analyzed',imported_at=time.time())
    if source_url:
        from web_image_drop import image_url
        provenance['source_url']=image_url(source_url)
    return _store_reference(app.root, data, safe_text(Path(name).name, 120, '图片名称'),
                            safe_text(collection, 80, '案例集'),
                            provenance, project_id)


def _public(row):
    # Never expose pending provider raw responses or incidental transport data.
    value = {key: row.get(key) for key in ('id', 'scope', 'collection', 'name', 'sha256', 'size',
             'preview_sha256', 'revision', 'status', 'analysis', 'feedback', 'user_preference',
             'provenance', 'created_at', 'updated_at','compression')}
    value['library_source']='local'
    value['analyzed_at']=analysis_completed_at(row)
    value['analysis_status'] = 'analyzed' if row.get('analysis') else 'not_analyzed'
    value['can_guide_generation'] = bool(row.get('analysis') and row.get('status') == 'analyzed')
    value['image_url'] = 'api/plugin/aesthetic-image/' + row['scope'] + '/' + row['id'] + '/preview'
    value['original_url'] = 'api/plugin/aesthetic-image/' + row['scope'] + '/' + row['id'] + '/original'
    from aesthetic_library import preference_options
    value['preference_options'] = preference_options(row)
    job = row.get('analysis_job') or {}
    value['analysis_job'] = {k: job.get(k) for k in ('id','status','backend','model','error_code','outcome','error','request_directory')}
    return value


def _feed_status(root):
    try:
        receipt=json.loads((root/'desktop-feed-status.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(receipt,dict) or receipt.get('state') not in ('receiving','saved','partial','failed'):
        return None
    failures=receipt.get('failed') or []
    return dict(state=receipt['state'], at=receipt.get('at'), source_kind=receipt.get('source_kind'),
                saved=receipt.get('saved',0), duplicates=receipt.get('duplicates',0),
                current=receipt.get('current'), total=receipt.get('total'), failed=len(failures),
                message=failures[0].get('message') if failures else None)


def _local_case_hashes(db, rows):
    pixels=dict(db.execute('SELECT sha,pixels FROM case_image_pixels'))
    return {value for row in rows for value in (row['sha256'],pixels.get(row['sha256'])) if value}


def operate(app, action='list', project_id=None, query='', collection='', status='all',
            offset=0, limit=24, ident=None, text=None, expected_revision=None,
            source_id=None, include_images=False, option_id=None, choice=None, expected_choice=None,job_id=None,analysis=None,inspection_sha256=None):
    if action in ('reanalyze','reanalysis_status','reanalysis_resume','reanalysis_reconcile','reanalysis_inspect','reanalysis_commit_host'):
        from reference_reanalysis import plan,status as reanalysis_status,resume_unsent,reconcile_saved,prepare_host_inspection,commit_host_inspection
        if action=='reanalysis_inspect':return prepare_host_inspection(app,job_id,source_id)
        if action=='reanalysis_commit_host':return commit_host_inspection(app,job_id,analysis,inspection_sha256,source_id)
        if action=='reanalysis_reconcile':return reconcile_saved(app,job_id)
        if action=='reanalysis_resume':return resume_unsent(app,job_id,source_id)
        return plan(app,source_id) if action=='reanalyze' else reanalysis_status(app.root,job_id)
    if action=='all_library':
        if choice not in ('liked','disliked') or not isinstance(source_id,str) or not source_id.strip():
            raise ValueError('全图库偏好需要明确选择和用户操作来源。')
        from bundled_preferences import detail_options, rows as bundle_rows
        from aesthetic_library import _save,preference_options
        bundled=bundle_rows(app.root) # Initializes only the local overlay; package stays immutable.
        with database(app.root) as db:
            db.execute('ATTACH DATABASE ? AS bundle_choices',(str(Path(app.root)/'memory/aesthetics/bundle-overrides.sqlite3'),))
            db.execute('BEGIN IMMEDIATE')
            local=[json.loads(r[0]) for r in db.execute("SELECT document FROM cases WHERE scope IN ('global',?)",(project_id or 'global',))]
            local_hashes=_local_case_hashes(db,local)
            affected_cases=affected_details=0
            for row in local:
                options=preference_options(row)
                if not options:continue
                row['preference_choices']={o['id']:choice for o in options}
                row['revision']+=1;_save(db,row)
                affected_cases+=1
                affected_details+=len(options)
            count=0
            for row in bundled:
                key=row['id'][7:]
                old=db.execute('SELECT revision,hidden FROM bundle_choices.choices WHERE id=?',(key,)).fetchone() or (0,0)
                if old[1]:continue
                options=detail_options(row)
                if not options:continue
                db.execute('INSERT OR REPLACE INTO bundle_choices.feature_choices VALUES(?,?)',(key,json.dumps({o['id']:choice for o in options})))
                db.execute('INSERT OR REPLACE INTO bundle_choices.choices VALUES(?,?,?,?,?)',(key,old[0]+1,0,'unknown',source_id));count+=1
                if local_hashes.isdisjoint(row.get('match_hashes',[])):
                    affected_cases+=1
                    affected_details+=len(options)
        return dict(scope='entire_visible_library',local_cases=len(local),bundled_cases=count,
                    affected_cases=affected_cases,affected_details=affected_details,choice=choice,model_calls=0)
    if action in ('prepare_extraction','commit_extraction'):
        from reference_extraction import prepare,commit
        if action=='prepare_extraction':return prepare(app,ident,project_id,expected_revision)
        return commit(app,ident,project_id,job_id,analysis,expected_revision,inspection_sha256)
    if isinstance(ident,str) and ident.startswith('bundle:'):
        from bundled_preferences import operate as bundle_operate
        return bundle_operate(app,action,ident,expected_revision=expected_revision,source_id=source_id,include_images=include_images,option_id=option_id,choice=choice,expected_choice=expected_choice)
    if type(include_images) is not bool:
        raise ValueError('图片预览参数须为布尔值。')
    if project_id:
        app.store.get(project_id)
    if action in ('feature_choice','all_features'):
        from aesthetic_library import select_preference,select_all_preferences
        if action=='feature_choice':select_preference(app.root,ident,option_id,choice,expected_choice,project_id)
        else:select_all_preferences(app.root,ident,choice,expected_revision,project_id)
        return dict(case=_public(get(app.root,ident,project_id)),model_calls=0)
    if action in ('like','dislike'):
        if not source_id:raise ValueError('需要明确用户操作来源。')
        from aesthetic_library import _save
        with database(app.root) as db:
            db.execute('BEGIN IMMEDIATE')
            found=db.execute("SELECT document FROM cases WHERE id=? AND scope IN ('global',?)",(ident,project_id or 'global')).fetchone()
            if not found:raise ValueError('案例不属于当前范围。')
            row=json.loads(found[0])
            if row['revision']!=expected_revision:raise ValueError('案例版本变化，请刷新。')
            row['user_preference']=dict(value='liked' if action=='like' else 'disliked',basis='explicit_user_click',source_message_id=source_id,confirmed_at=time.time())
            row['revision']+=1;_save(db,row)
        return dict(case=_public(row),model_calls=0)
    if action=='delete':
        from aesthetic_library import delete
        if type(expected_revision)!=int:raise ValueError('删除需要案例版本。')
        row=get(app.root,ident,project_id)
        with database(app.root) as db:
            pixel=db.execute('SELECT pixels FROM case_image_pixels WHERE sha=?',(row['sha256'],)).fetchone()
        hashes={row['sha256'],pixel[0] if pixel else ''}
        result=delete(app.root,ident,project_id,expected_revision=expected_revision)
        from bundled_preferences import rows as bundle_rows,operate as bundle_operate
        for bundled in bundle_rows(app.root):
            if hashes.intersection(bundled.get('match_hashes',[])):
                bundle_operate(app,'delete',bundled['id'],expected_revision=bundled['revision'])
        return dict(result,model_calls=0)
    if action == 'recover':
        return recover(app.root, source_id)
    if action == 'feedback':
        return dict(case=_public(feedback(app.root, ident, text, project_id=project_id,
                                         expected_revision=expected_revision)), model_calls=0)
    if action == 'detail':
        row=get(app.root, ident, project_id)
        value=_public(row)
        if include_images:value['embedded_preview']=_embedded_preview(app.root,row,960)
        return dict(case=value, model_calls=0)
    if action == 'recall':
        from work_memory import context
        # 用户主动回查资料时仍可使用本地库和随包案例。
        recalled = context(app.root, query, project_id, use_library=True)
        return dict(aesthetic_examples=recalled['aesthetic_examples'],
                    retrieval_audit=recalled['retrieval_audit'], model_calls=0)
    if action != 'list':
        raise ValueError('审美库操作无效。')
    if (not isinstance(query, str) or len(query) > 1000 or not isinstance(collection, str)
            or len(collection) > 80 or status not in ('all', 'analyzed', 'not_analyzed')
            or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError('审美库筛选参数无效。')
    with database(app.root) as db:
        rows = [json.loads(raw) for raw, in db.execute(
            "SELECT document FROM cases WHERE scope IN ('global',?)",
            (project_id or 'global',))]
        local_hashes = _local_case_hashes(db, rows)
    for row in rows:row['library_source']='local'
    from bundled_preferences import rows as bundled_rows
    rows+=[r for r in bundled_rows(app.root) if not local_hashes.intersection(r.get('match_hashes',[]))]
    collections = sorted({row['collection'] for row in rows})
    total = len(rows)
    analyzed = sum(bool(row.get('analysis')) and row.get('status') == 'analyzed' for row in rows)
    terms = query.casefold().split()
    rows = [row for row in rows if (not collection or row['collection'] == collection)
            and (status == 'all' or (status == 'analyzed') == bool(row.get('analysis')))
            and all(term in json.dumps({k: row.get(k) for k in ('name', 'collection', 'analysis', 'feedback')},
                                      ensure_ascii=False).casefold() for term in terms)]
    rows.sort(key=lambda row: (bool(row.get('analysis')), analysis_completed_at(row) or 0,
                               row.get('created_at') or 0, row['id']), reverse=True)
    root = Path(app.root).resolve()
    cases=[]
    for row in rows[offset:offset+limit]:
        if row.get('library_source')=='bundled':
            from bundled_preferences import public as bundle_public
            value=bundle_public(row,include_images)
        else:
            value=_public(row)
            if include_images:value['embedded_preview']=_embedded_preview(app.root,row,320)
        cases.append(value)
    return dict(cases=cases, total=total,
                matched=len(rows), analyzed=analyzed, pending=total-analyzed, offset=offset,
                limit=limit, collections=collections, projects=app.store.list(), desktop_feed=_feed_status(root),
                sources=sources(root), storage=dict(database=str(root/'memory/aesthetics/cases.sqlite3'),
                    media=str(root/'memory/aesthetics/images'), bundled_read_only=True,
                    cloud_uploads=False, note='包体只读库与个人本地库一起读取；个人喂图不上传，明确不喜欢的案例不会进入设计指导。'),
                reanalysis=__import__('reference_reanalysis').status(root), batch=batch_status(root), automatic_analysis=__import__('automatic_reference_analysis').snapshot(root), model_calls=0)


def _embedded_preview(root,row,bound):
    import base64
    with Image.open(image_path(root,row,True)) as image:
        preview=image.convert('RGBA');preview.thumbnail((bound,bound))
        buffer=io.BytesIO();preview.save(buffer,format='WEBP',quality=85)
    return 'data:image/webp;base64,'+base64.b64encode(buffer.getvalue()).decode('ascii')


def media(app, scope, ident, kind):
    if ident.startswith('bundle:'):
        from bundled_preferences import image
        return image(ident)
    if not re.fullmatch('global|[a-f0-9]{32}', scope) or not re.fullmatch('[a-f0-9]{32}', ident):
        raise ValueError('审美图片编号无效。')
    if kind not in ('preview', 'original'):
        raise ValueError('审美图片类型无效。')
    pid = None if scope == 'global' else scope
    if pid:
        app.store.get(pid)
    row = get(app.root, ident, pid)
    if row['scope'] != scope:
        raise ValueError('审美图片不属于该范围。')
    if kind=='original':
        from aesthetic_library import _verified_image
        return _verified_image(Path(app.root).resolve(),row['original'],row['sha256'])[0]
    return image_path(app.root, row, preview=True)


def confirm_recovered_likes(root, source_message_id):
    """Apply this explicit instruction, not an invented historical preference."""
    if not isinstance(source_message_id,str) or not source_message_id.strip():
        raise ValueError('需要本轮用户明确授权来源。')
    changed=0
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        for raw, in db.execute('SELECT document FROM cases').fetchall():
            row=json.loads(raw)
            if (row.get('provenance') or {}).get('kind')!='legacy_application_media':continue
            preference=row.get('user_preference') or {}
            if preference.get('source_message_id')==source_message_id:continue
            row['user_preference']=dict(value='liked',basis='explicit_user_batch_confirmation',
                source_message_id=source_message_id,confirmed_at=time.time(),
                meaning='用户本轮明确全部喜欢整张图；分析维度和候选特征仍未逐项确认。')
            row['revision']+=1
            _save(db,row);changed+=1
    return dict(changed=changed,model_calls=0)


def _journal_path(root,case_id=None):
    if case_id and not re.fullmatch('[a-f0-9]{32}',case_id):raise ValueError('案例编号无效。')
    return Path(root)/'memory/aesthetics'/('analysis-workers/'+case_id+'.json' if case_id else 'plugin-analysis-batch.json')

def batch_status(root,case_id=None):
    path=_journal_path(root,case_id)
    value=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else dict(status='not_started',completed=0)
    if value.get('status')=='running':
        from production_store import _process_state
        alive,started=_process_state(value.get('pid'))
        if alive is False or (alive is True and value.get('started') is not None and started is not None and value['started']!=started):
            value.update(status='interrupted',reason='分析进程已退出；最后在途请求须核对，未自动重发。',owner_alive=False)
        elif alive is None:
            value.update(owner_alive=None,reason='无法确认原分析进程，未自动重新启动。')
    return value


def reconcile_interrupted(root,case_id=None):
    """Quarantine calls from a proven-dead owner, never reinterpret as not-sent."""
    path=_journal_path(root,case_id)
    if not path.is_file():return dict(quarantined=[])
    original=json.loads(path.read_text(encoding='utf-8'))
    if original.get('status')!='running':return dict(quarantined=[])
    from production_store import _process_state
    alive,started=_process_state(original.get('pid'))
    dead=alive is False or (alive is True and original.get('started') is not None and started is not None and original['started']!=started)
    if not dead:raise ValueError('原分析进程仍活动或无法确认，不改写在途状态。')
    quarantined=[]
    with database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        for raw, in db.execute('SELECT document FROM cases').fetchall():
            row=json.loads(raw);job=row.get('analysis_job') or {}
            if case_id and row['id']!=case_id:continue
            if not case_id and job.get('worker_case_id'):continue
            if job.get('status') not in ('pending','running'):continue
            folder=Path(job.get('request_directory',''))
            if (folder/'provider-response.json').is_file():continue
            old_state=folder/'state.json'
            if old_state.is_file():
                original_state=json.loads(old_state.read_text(encoding='utf-8'))
                _write(folder/'interrupted-state.json',original_state)
            failure=dict(status='uncertain',outcome='unknown',error_code='worker_interrupted',
                error='原分析进程已退出，远端结果及费用未知；原请求隔离，未自动重发。',
                request_id=job['id'],interrupted_owner=dict(pid=original.get('pid'),started=original.get('started')),
                reconciled_at=time.time())
            job.update(failure);row['status']='uncertain';_save(db,row)
            _write(old_state,failure);quarantined.append(dict(case_id=row['id'],request_id=job['id']))
    from ledger import LedgerStore
    ledger=LedgerStore(root)
    with ledger.lock:
        records=ledger._load();changed=False
        for item in quarantined:
            record=records.get(item['request_id']+':1')
            if record:
                record.update(status='uncertain');changed=True
        if changed:ledger._write(records)
    original.update(status='interrupted',unknown=max(original.get('unknown',0),len(quarantined)),
        quarantined_requests=quarantined,reason='已隔离中断请求；继续只能派发尚未发送的其他案例。')
    _write(path,original)
    return dict(quarantined=quarantined)


def _write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    for attempt in range(6):
        try:temporary.replace(path);break
        except PermissionError:
            if attempt==5:raise
            time.sleep(.01*(attempt+1)) # Retry persistence only, never a provider request.


def _analysis_json(raw):
    """Extract a JSON object locally; never fabricate missing visual dimensions."""
    raw=raw.strip()
    if raw.startswith('```'):raw='\n'.join(raw.splitlines()[1:-1])
    try:return json.loads(raw)
    except json.JSONDecodeError:
        start=raw.find('{')
        if start<0:raise
        value,_=json.JSONDecoder().raw_decode(raw[start:])
        return value


def analyze_batch(app, source_message_id, *, continue_unsubmitted=False, case_ids=None, backend='configured_api'):
    """Hold an OS lock for the entire worker; OS releases it on process exit."""
    isolated=case_ids[0] if isinstance(case_ids,list) and len(case_ids)==1 else None
    journal=_journal_path(app.root,isolated)
    lock_path=journal.with_suffix('.lock') if isolated else Path(app.root)/'memory/aesthetics/plugin-analysis.lock'
    lock_path.parent.mkdir(parents=True,exist_ok=True)
    with lock_path.open('a+b') as handle:
        handle.seek(0,2)
        if handle.tell()==0:handle.write(b'0');handle.flush()
        handle.seek(0)
        import os
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            raise ValueError('审美批分析原进程仍持有执行锁，未重复派发。') from None
        client=None
        try:
            reconcile_interrupted(app.root,isolated)
            host=None
            if backend=='codex_agent':
                from connected_text_model import Client
                from errors import ProviderError
                client=Client(app.root,reference_analysis=True);available=client.models();model=available.get('default_model')
                if not available.get('vision_capabilities_known',{}).get(model,True):raise ProviderError('当前 Codex 未返回看图能力信息，未自动切换服务。',code='codex_capability_unknown',outcome='not_sent')
                if model not in available.get('vision_models',[]):raise ProviderError('当前 Codex 模型没有声明图片输入能力。',code='vision_unsupported',outcome='not_sent')
                host=(client,model,available)
            return _analyze_batch(app,source_message_id,continue_unsubmitted=continue_unsubmitted,case_ids=case_ids,_host=host,_worker_case_id=isolated)
        finally:
            if client:client.close()
            handle.seek(0)
            if os.name=='nt':msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(handle.fileno(),fcntl.LOCK_UN)


def _analyze_batch(app, source_message_id, *, continue_unsubmitted=False, case_ids=None,_host=None,_worker_case_id=None):
    """Sequential paid analysis, with per-case durable dispatch and no retries.

    Uses only the configured vision API. The batch journal is execution state,
    not another content library. Unknown calls stop further dispatch.
    """
    import base64
    import os
    from configured_production import configuration
    from robot import Provider
    from production_engine import response_text
    from aesthetic_library import PROMPT, commit_analysis
    from production_store import _process_state
    root=Path(app.root)
    journal=_journal_path(root,_worker_case_id)
    old=batch_status(root,_worker_case_id)
    if old.get('status')=='running':
        alive,started=_process_state(old.get('pid'))
        if alive is not False and (old.get('started') is None or started==old.get('started')):
            raise ValueError('原审美分析批次仍在执行或无法确认，不启动第二个批次。')
    values,config=configuration(app) if _host is None else ({},dict(models={'vision':_host[1]},text_mode='responses',assistant_api={'enabled':False}))
    model=config.get('models',{}).get('vision')
    if not model or config.get('text_mode')!='responses' or config.get('config_error'):
        raise ValueError('内部API未配置可用看图模型，未发出请求。')
    provider=Provider(config,credential=values.get('OPENAI_API_KEY',''),
                      assistant_credential=values.get('OPENAI_ASSISTANT_API_KEY','')) if _host is None else None
    from assistant_api import active_assistant, require_assistant
    require_assistant(config)
    base=('codex_app_server' if _host else config['assistant_api']['base_url'] if active_assistant(config) else config.get('base_url',''))
    backend='codex_agent' if _host else 'configured_api'
    from ledger import LedgerStore
    def account(ident,state,usage=None,stamp=None):
        LedgerStore(root).sync_tasks([dict(id=ident,spec={'mode':'live'},provider={'base_url':base},
            calls=[dict(operation='aesthetic_analysis',kind='text',stage='aesthetic_analysis',
                status=state,billing_route='host_plan' if _host else 'api',provider_base_url=base,model=model,
                started_at=stamp or time.time(),reservation_usd=None,usage=usage or {})])])
    with database(root) as db:
        rows=[json.loads(raw) for raw, in db.execute('SELECT document FROM cases ORDER BY id')]
    if case_ids is not None:
        if not isinstance(case_ids,list) or not 1<=len(case_ids)<=200 or any(not isinstance(v,str) or not re.fullmatch('[a-f0-9]{32}',v) for v in case_ids):raise ValueError('自动分析案例编号无效。')
        rows=[r for r in rows if r['id'] in case_ids and (r.get('provenance') or {}).get('kind')=='explicit_plugin_reference']
    else:rows=[r for r in rows if (r.get('provenance') or {}).get('kind')=='legacy_application_media']
    batch=dict(schema=1,id='recovered-aesthetics-analysis-v1',status='running',total=len(rows),
               completed=0,skipped=0,failed=0,unknown=0,pid=os.getpid(),started=_process_state(os.getpid())[1],
               source_message_id=source_message_id,model=model,backend=backend,
               concurrency=1,automatic_retries=False,started_at=time.time())
    _write(journal,batch)
    for original in rows:
        row=get(root,original['id'],original['scope'] if original['scope']!='global' else None)
        if row.get('analysis') and row.get('status')=='analyzed':
            batch['completed']+=1;batch['skipped']+=1;_write(journal,batch);continue
        previous=row.get('analysis_job') or {}
        if previous and previous.get('outcome')!='not_sent':
            saved=Path(previous.get('request_directory',''))/'provider-response.json'
            if saved.is_file():
                try:
                    response=json.loads(saved.read_text(encoding='utf-8'))
                    # A received but malformed result can be re-parsed locally,
                    # without another paid request or changing original bytes.
                    with database(root) as db:
                        current=json.loads(db.execute('SELECT document FROM cases WHERE id=?',(row['id'],)).fetchone()[0])
                        current['analysis_job']['status']='running';_save(db,current);db.commit()
                    commit_analysis(root,row['id'],previous['id'],_analysis_json(response_text(response)),
                        dict(backend='configured_api',model=previous.get('model'),tool='responses',
                             usage=response.get('usage',{}),locally_reparsed=True,
                             source_sha256=row['sha256'],request_directory=previous['request_directory']))
                    batch['completed']+=1;batch['skipped']+=1;_write(journal,batch);continue
                except (ValueError,KeyError,TypeError):
                    batch['failed']+=1;_write(journal,batch);continue
            if continue_unsubmitted:
                batch['unknown']+=int(previous.get('outcome')=='unknown' or previous.get('status') in ('pending','running','uncertain'))
                batch.setdefault('quarantined_requests',[]).append(dict(case_id=row['id'],request_id=previous['id']))
                _write(journal,batch);continue
            batch.update(status='needs_attention',blocked_case=row['id'],reason='原请求须核对，不自动重发。')
            batch['unknown']+=int(previous.get('outcome')=='unknown' or previous.get('status') in ('pending','running'))
            _write(journal,batch);return batch
        identity=('automatic-reference-v1:'+row['id']+':') if case_ids is not None else 'aesthetic-analysis-v1:'
        ident=hashlib.sha256((identity+row['sha256']).encode()).hexdigest()[:32]
        folder=root/'memory/aesthetics/analysis-requests'/ident
        source=image_path(root,row,False)
        from PIL import ImageOps
        with Image.open(source) as image:
            inspected=ImageOps.exif_transpose(image).convert('RGBA');inspected.thumbnail((3072,3072),Image.Resampling.LANCZOS)
            stream=io.BytesIO();inspected.save(stream,'PNG');data=stream.getvalue()
        preview=folder/'inspection.png';folder.mkdir(parents=True,exist_ok=True);preview.write_bytes(data)
        # Large originals get separately labelled detail views in this same
        # request. Do not pretend a scaled full-frame thumbnail exposes text.
        detail_views=[]
        with Image.open(source) as image:
            full=ImageOps.exif_transpose(image).convert('RGBA');width,height=full.size
            if max(full.size)>2048:
                for index,box in enumerate(([0,0,.5,.5],[.5,0,.5,.5],[0,.5,.5,.5],[.5,.5,.5,.5])):
                    x,y,w,h=box;bounds=(int(x*width),int(y*height),int((x+w)*width),int((y+h)*height))
                    crop=full.crop(bounds);native=list(crop.size);crop.thumbnail((1536,1536),Image.Resampling.LANCZOS)
                    detail=folder/('detail-'+str(index+1)+'.png');crop.save(detail,'PNG')
                    detail_views.append(dict(path=str(detail),box=box,native_size=native,inspection_size=list(crop.size),sha256=hashlib.sha256(detail.read_bytes()).hexdigest()))
        from reference_grounding import recognition_instruction
        instructions=PROMPT+'\n新版识别约定优先：'+recognition_instruction()
        if detail_views:instructions+='\n附图顺序：第一张完整原图；后续依次是左上、右上、左下、右下区域。每张局部在完整原图中的box：'+json.dumps([{k:v[k] for k in ('box','native_size','inspection_size')} for v in detail_views])+'。坐标仍基于第一张完整图；局部中仍不清楚的文字写uncertain。'
        job=dict(id=ident,status='pending',backend=backend,model=model,
                 created_at=time.time(),source_sha256=row['sha256'],source_message_id=source_message_id,
                 request_directory=str(folder),request_id=ident,recognition_version=2)
        if _worker_case_id:job['worker_case_id']=_worker_case_id
        with database(root) as db:
            db.execute('BEGIN IMMEDIATE')
            current=json.loads(db.execute('SELECT document FROM cases WHERE id=?',(row['id'],)).fetchone()[0])
            if current.get('analysis_job') and current['analysis_job'].get('outcome')!='not_sent':
                raise ValueError('案例请求已由其他窗口登记，未重复发送。')
            current.update(analysis_job=job,status='pending');_save(db,current)
        request=dict(schema=1,case_id=row['id'],request_id=ident,model=model,backend=backend,
                     source_path=str(source),source_sha256=row['sha256'],upload_path=str(preview),
                     upload_sha256=hashlib.sha256(data).hexdigest(),inspection_size=list(inspected.size),instructions=instructions,
                     source_message_id=source_message_id,recognition_version=2,detail_views=detail_views)
        _write(folder/'request.json',request)
        account(ident,'started',stamp=job['created_at'])
        batch['current_case']=row['id'];_write(journal,batch)
        received=False
        try:
            with database(root) as db:
                current=json.loads(db.execute('SELECT document FROM cases WHERE id=?',(row['id'],)).fetchone()[0])
                current['analysis_job'].update(status='running',dispatched_at=time.time())
                current['status']='analyzing';_save(db,current);db.commit()
            _write(folder/'state.json',dict(status='running',request_id=ident,dispatched_at=time.time()))
            mime='image/png'
            payload=dict(model=model,store=False,max_output_tokens=4200,
                instructions=instructions,input=[{'role':'user','content':[
                    {'type':'input_text','text':'请分析参考图，输出约定JSON；只写可见观察，不输出评分或把推测当用户偏好。'},
                    {'type':'input_image','image_url':f'data:{mime};base64,'+base64.b64encode(data).decode('ascii')}]}])
            payload['input'][0]['content'].extend(dict(type='input_image',image_url='data:image/png;base64,'+base64.b64encode(Path(v['path']).read_bytes()).decode('ascii')) for v in detail_views)
            if _host:
                supported=_host[2].get('reasoning_efforts',{}).get(model,[])
                if 'medium' in supported:payload['reasoning']={'effort':'medium'}
                payload['input'][0]['content']=payload['input'][0]['content'][:1]
                response=_host[0].generate(model,payload,image=[preview]+[Path(v['path']) for v in detail_views] if detail_views else preview)
            else:response=provider.call('responses',payload)
            received=True
            _write(folder/'provider-response.json',response)
            account(ident,'returned',response.get('usage',{}),job['created_at'])
            result=commit_analysis(root,row['id'],ident,_analysis_json(response_text(response)),dict(backend=backend,
                model=model,tool='responses',usage=response.get('usage',{}),request_id=ident,
                request_directory=str(folder),source_sha256=row['sha256'],codex_receipt=response.get('codex_receipt')))
            _write(folder/'state.json',dict(status='completed',request_id=ident,case_id=row['id'],
                usage=response.get('usage',{}),completed_at=time.time(),result_digest=result['analysis_job']['result_digest']))
            batch['completed']+=1
        except Exception as error:
            outcome='received' if received else getattr(error,'outcome','unknown')
            state='needs_attention' if received or outcome!='unknown' else 'uncertain'
            # Provider errors are sanitized by the transport; do not store raw
            # arbitrary exceptions that might contain connection configuration.
            safe_error='返回内容未符合分析JSON约定。' if received else '分析请求未完成，核对原请求后再处理。'
            failure=dict(status=state,request_id=ident,outcome=outcome,error=safe_error,
                error_code=getattr(error,'code',type(error).__name__),at=time.time())
            if not received:account(ident,'uncertain' if outcome=='unknown' else 'failed',stamp=job['created_at'])
            _write(folder/'state.json',failure)
            with database(root) as db:
                current=json.loads(db.execute('SELECT document FROM cases WHERE id=?',(row['id'],)).fetchone()[0])
                current['analysis_job'].update(failure);current['status']=state;_save(db,current);db.commit()
            batch['unknown' if state=='uncertain' else 'failed']+=1
            if received:
                _write(journal,batch);continue
            batch.update(status='needs_attention',blocked_case=row['id'],reason=safe_error)
            _write(journal,batch);return batch
        _write(journal,batch)
    batch.update(status='needs_attention' if batch['failed'] or batch['unknown'] else 'completed',finished_at=time.time())
    _write(journal,batch)
    return batch
