"""Task-bound saved animation/progress views. Never starts work or reads keys."""
import hashlib,json,re
from pathlib import Path
from urllib.parse import quote
from plugin_artifacts import _inside


def _folder(app,pid,row):
    folder=_inside(row['folder'],app.root/'creative-delivery'/pid)
    if not folder.is_dir():raise ValueError('动画目录不可读取。')
    return folder


def _read(folder):
    return json.loads((folder/'animation.json').read_text('utf-8'))


def _verify(app,path,expected):
    path=Path(path);s=path.stat();key=(str(path),s.st_size,s.st_mtime_ns,s.st_ctime_ns)
    cache=getattr(app,'animation_hash_cache',{})
    if key not in cache:
        if len(cache)>512:cache.clear()
        with path.open('rb') as stream:cache[key]=hashlib.file_digest(stream,'sha256').hexdigest()
        app.animation_hash_cache=cache
    if cache[key]!=expected:raise ValueError('动画文件指纹变化，未显示旧成功状态。')
    return path


def file(app,pid,key,name):
    """Only registered manifests or a real current progress frame authorize files."""
    if not re.fullmatch('[a-f0-9]{24}',key) or '/' in name or '\\' in name:raise ValueError('动画文件编号无效。')
    project=app.store.get(pid)
    row=next((r for r in project.get('title_animations',[]) if r['key']==key),None)
    if row:
        folder=_folder(app,pid,row);m=_read(folder)
        if name.startswith('compact--'):
            compact=row.get('compact_runtime')
            if not compact:raise ValueError('此动画未登记紧凑运行时产物。')
            folder=_inside(compact['folder'],folder);_verify(app,folder/'animation.json',compact['sha256']);m=_read(folder);name=name[len('compact--'):]
            expected=m.get('files',{}).get(name) or next((r['sha256'] for r in m['frames'] if r['file']==name),None)
            if name==Path(compact['archive']).name:expected=compact.get('archive_sha256')
            if not expected:raise ValueError('文件不属于此紧凑动画。')
            return _verify(app,_inside(folder/name,folder),expected)
        expected=m.get('files',{}).get(name) or next((r['sha256'] for r in m['frames'] if r['file']==name),None)
        if name==Path(row['archive']).name:expected=row['sha256']
        if row.get('runtime_archive') and name==Path(row['runtime_archive']).name:expected=row.get('runtime_sha256')
        game=row.get('unity_game',{})
        if game.get('archive') and name==Path(game['archive']).name:expected=game.get('archive_sha256')
    else:
        progress=project.get('animation_progress',{})
        if progress.get('key')!=key:raise ValueError('此动画未登记。')
        folder=_folder(app,pid,progress)
        expected=next((r['sha256'] for r in progress.get('frames',[]) if r['file']==name),None)
    if not expected:raise ValueError('文件不属于此动画版本。')
    return _verify(app,_inside(folder/name,folder),expected)


def _url(pid,key,name):return 'api/plugin/animation/'+pid+'/'+key+'/'+quote(name)


def snapshot(app,pid,project):
    result=dict(versions=[],current=None,progress=None,issues=[])
    design=next((v for v in project['design_versions'] if v['id']==project.get('design_version')),None)
    spec=project['settings'].get('title_animation')
    composition=project.get('title_layer_composition')
    current_layers={}
    if composition:
        for key in (('letters','gate','sword') if composition.get('schema')==2 else ('letters','gate')):
            asset=next((a for a in project['assets'] if a['id']==composition.get(key)),None)
            version=next((v for v in asset.get('versions',[]) if v['id']==asset.get('current_version')),None) if asset else None
            if version:current_layers[key]=version['sha256']
    for row in project.get('title_animations',[]):
        from title_animation import contract
        try:
            folder=_folder(app,pid,row);m=_read(folder);key=row['key']
            source_matches=(bool(design) and row['source_sha256']==design['sha256'])
            if composition:
                source_matches=(set(current_layers)==({'letters','gate','sword'} if composition.get('schema')==2 else {'letters','gate'}) and {k:r.get('sha256') for k,r in m.get('layer_sources',{}).items()}==current_layers)
            valid=(row.get('input_revision')==project['input_revision'] and source_matches and
                spec is not None and contract(m['contract'])==contract(spec))
            preview=_verify(app,_inside(folder/'preview.webp',folder),m['files']['preview.webp'])
            view=dict(key=key,input_current=bool(valid),current=bool(valid),frames=[dict(index=f['index'],duration_ms=f['duration_ms'],url=_url(pid,key,f['file'])) for f in m['frames']],
                fps=m['contract']['fps'],loop=contract(m['contract'])['loop'],canvas=m['canvas'],duration_seconds=m['duration_seconds'],folder=str(folder),
                preview_url=_url(pid,key,preview.name),atlas_url=_url(pid,key,'atlas.png'),steps=m.get('process_steps',[]),
                full_url=_url(pid,key,Path(row['archive']).name)+'?download=1',compression=m.get('compression',{}),source_sha256=row['source_sha256'])
            if row.get('variant_id') in ('A','B','C'):
                from production_panel import clean_text
                view.update(variant_id=row['variant_id'],variant_name=clean_text(row.get('variant_name',''),80))
            if row.get('runtime_archive'):view['runtime_url']=_url(pid,key,Path(row['runtime_archive']).name)+'?download=1'
            if row.get('compact_runtime'):
                compact=row['compact_runtime'];cf=_inside(compact['folder'],folder);cm=_read(cf)
                _verify(app,cf/'animation.json',compact['sha256'])
                view.update(master_folder=str(folder),master_canvas=m['canvas'],folder=str(cf),canvas=cm['canvas'],loop=contract(cm['contract'])['loop'],
                    frames=[dict(index=f['index'],duration_ms=f['duration_ms'],url=_url(pid,key,'compact--'+f['file'])) for f in cm['frames']],
                    preview_url=_url(pid,key,'compact--preview.webp'),atlas_url=_url(pid,key,'compact--atlas.png'),
                    runtime_url=_url(pid,key,'compact--'+Path(compact['archive']).name)+'?download=1',adaptation=cm['adaptation'])
            if row.get('unity_game'):
                game=row['unity_game'];_verify(app,_inside(Path(game['archive']),folder),game['archive_sha256'])
                view['unity_url']=_url(pid,key,Path(game['archive']).name)+'?download=1'
                view['unity_game']={k:game[k] for k in ('resource_path','frames','fps','canvas','pixels_per_unit','engine_acceptance')}
            progress=project.get('animation_progress',{})
            if progress.get('key')==key and progress.get('status')=='completed':view['steps']=progress.get('steps',view['steps'])
            result['versions'].append(view)
            if valid:result['current']=view
        except (OSError,ValueError,KeyError,TypeError) as exc:result['issues'].append(str(exc))
    candidates=[v for v in result['versions'] if v['current']]
    selected=(project.get('selected_delivery') or {}).get('candidate_id')
    result['current']=next((v for v in candidates if v['key']==selected),None) if selected else (candidates[0] if len(candidates)==1 else None)
    result['selection_required']=len(candidates)>1 and result['current'] is None
    for version in result['versions']:version['current']=version is result['current']
    if project.get('rework_request'):
        from rework_state import candidate_binding
        if candidate_binding(project)==project['rework_request'].get('rejected_binding'):
            for version in result['versions']:
                version.update(rework_status='rejected_historical',review_label='历史被拒候选 · 仅供对照')
    progress=project.get('animation_progress',{})
    source_matches=(bool(design) and progress.get('source_sha256')==design['sha256']) or (bool(composition) and set(current_layers)==({'letters','gate','sword'} if composition.get('schema')==2 else {'letters','gate'}) and progress.get('source_sha256')==current_layers.get('letters'))
    if progress and source_matches and progress.get('input_revision')==project['input_revision']:
        result['progress']={k:progress[k] for k in ('key','status','stage','completed','total','started_at','updated_at','steps','error') if k in progress}
        if progress.get('status')=='running':
            frames=[]
            for r in progress.get('frames',[]):
                try:
                    file(app,pid,progress['key'],r['file'])
                    frames.append(dict(index=r['index'],url=_url(pid,progress['key'],r['file']),duration_ms=r['duration_ms']))
                except (OSError,ValueError,KeyError):continue
            from title_animation import contract
            result['progress'].update(frames=frames,fps=progress['contract']['fps'],loop=contract(progress['contract'])['loop'],canvas=progress['canvas'],folder=progress['folder'])
    return result


def current_status(project,job,budget,*,owner_alive=None,live_model=None):
    runs=project.get('runs',[]);active=next((r for r in reversed(runs) if r['status']=='running' and not r.get('stale')),None)
    unknown=[r for r in runs if r['status']=='uncertain' and not r.get('resolved')]
    status=(job or {}).get('status') or project['phase']
    orphaned=active is not None and owner_alive is False
    if unknown or orphaned:status='needs_reconciliation'
    elif active:status='running'
    elif project.get('animation_progress',{}).get('status')=='failed':status='failed'
    request=project.get('rework_request',{});detail=None
    if status!='needs_reconciliation':
        live_model=live_model or {}
        if live_model.get('status')=='needs_reconciliation':status='needs_reconciliation'
        elif live_model.get('status')=='failed':status='failed'
        elif live_model.get('status')=='executing' or active and not (live_model.get('status') in ('idle','closed') and active.get('stage')=='modeling'):status='rework_running' if request else 'running'
        elif active and live_model.get('status')=='idle' and active.get('stage')=='modeling':status='rework_preparing' if request else 'preparing'
        elif project.get('pause_requested'):status='paused'
        elif not request and live_model.get('status')=='idle' and live_model.get('completed_commands',0)>0:
            status='stage_ready';detail='本机阶段候选已保存，视口待命；后续修改与审查尚未结束，不是最终交付完成。'
        elif request:
            from rework_state import candidate_binding
            binding=candidate_binding(project)
            recent=[r for r in runs if not r.get('stale') and max(r.get('started_at',0),r.get('ended_at',0) or 0)>=request['requested_at']]
            latest=recent[-1] if recent else {}
            progress=project.get('animation_progress',{})
            stage_review=project.get('model_stage_review',{})
            failed=(latest.get('status')=='failed' or
                    progress.get('status')=='failed' and progress.get('updated_at',0)>=request['requested_at'])
            if failed:status='failed'
            elif request.get('integration_issue'):status='integration_pending';detail=request['integration_issue']
            elif request.get('status')=='reviewed' and request.get('reviewed_binding')==binding:status='agent_completed'
            elif request.get('status')=='review_failed' and request.get('reviewed_binding')==binding:status='review_failed'
            elif (request.get('status')=='candidate_pending_review' and request.get('candidate_binding')==binding
                  and request.get('candidate_evidence',{}).get('verified',{}).get('ok')):status='candidate_pending_review'
            elif stage_review.get('evidence') and stage_review.get('at',0)>=request['requested_at']:
                status='stage_review_failed' if stage_review.get('status') in ('rejected','not_satisfied') else 'stage_pending_review' if stage_review.get('status') in ('pending','unreviewed') else 'stage_ready'
                detail=stage_review.get('reviewer_feedback') or '静态阶段候选已保存，智能体继续检查和后续制作；完整模型尚未齐备。'
            elif live_model.get('completed_commands',0)>0 and live_model.get('last_event_at',0)>=request['requested_at']:status='stage_ready';detail='已完成实际本机阶段，继续准备下一阶段；不是最终交付完成。'
            else:status='rework_required'
    labels={'rework_required':'需返工 · 尚未执行','rework_running':'返工制作中','candidate_pending_review':'返工新候选 · 待智能体审查',
            'review_failed':'审查不通过 · 需继续返工','integration_pending':'需返工 · 游戏接入待处理',
            'rework_preparing':'返工准备下一批 · 视口暂未执行','preparing':'准备下一批 · 视口暂未执行',
            'stage_pending_review':'阶段候选已保存 · 智能体内部审查中','stage_review_failed':'阶段审查不通过 · 继续返工',
            'stage_ready':'阶段已制作 · 继续后续工作',
            'paused':'已暂停','failed':'当前步骤失败','needs_reconciliation':'结果未知 · 待核对',
            'reviewed_awaiting_delivery':'审查已记录 · 交付文件待核验'}
    from task_contracts import facts
    unified=facts(project,job)
    if status not in ('needs_reconciliation','running','rework_running') and unified['status'] in ('review_failed','review_uncertain'):status=unified['status']
    return dict(facts=unified,status=status,label=labels.get(status),detail=detail or (request.get('reason') if request else None),
        rework_request=copy_request(request),live_model=live_model,
        active_run=active['id'] if active and not orphaned else None,orphaned_run=active['id'] if orphaned else None,
        blocking_unknown_runs=[r['id'] for r in unknown],historical_unknown_outcomes=budget.get('unknown_outcomes',0),
        local_stage=(active or {}).get('activity_stage') or (active or {}).get('stage'))


def copy_request(request):
    return {key:request[key] for key in ('id','reason','requested_at','input_revision','status','review_status','integration_issue') if key in request}
