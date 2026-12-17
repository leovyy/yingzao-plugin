"""Explicit, version-bound human decisions on production images."""
import json
import time

from open_source_jobs import sha
from workbench_requests import database


def review_target(store, project, target):
    asset = store.asset(project, target['asset_id']) if target.get('asset_id') else None
    versions = asset['versions'] if asset else project['design_versions']
    current = asset['current_version'] if asset else project['design_version']
    version = next((row for row in versions if row['id'] == current == target['version_id']), None)
    if not version or version.get('demo') or version.get('stale'):
        raise ValueError('当前可检查的版本已变化，请刷新并查看原图。')
    path = store.file(project['id'], version['file'])
    if version.get('sha256') != target['sha256'] or sha(path) != target['sha256']:
        raise ValueError('原图指纹已变化，请刷新并重新检查。')
    return asset, version, path


def decide(app,args,ident):
    result=_decide(app,args,ident)
    if args['decision']=='accept' or result.get('continue_rework'):
        project=app.store.get(args['project_id'])
        if project.get('production_backend') in ('configured_api','host_session','connected_model'):
            from task_conversation import send
            import uuid
            try:
                message=('设计终稿返工：'+args.get('reason','')+'。请保留原图，在本任务沿用所选服务继续，完成后再交设计终稿审核。') if result.get('continue_rework') else '设计终稿已由我确认。请沿用当前设计继续本任务剩余制作，先核对已保存结果，其他人工审核统一留到任务结束；模型或特效使用continue_production继续。'
                continuation=send(app,dict(project_id=project['id'],backend=project['production_backend'],message=message),uuid.uuid5(uuid.NAMESPACE_URL,'design-continue:'+ident).hex)
                result['continuation']=continuation
            except (ValueError,RuntimeError) as exc:
                result['continuation_error']=str(exc)
                result['message']+=' 继续制作未启动：'+str(exc)+'；原审核和需求已保留，可在任务聊天继续。'
    return result


def _decide(app, args, ident):
    from production_store import identifier
    from robot import safe_text
    pid = identifier(args['project_id'])
    decision = args['decision']
    if decision not in ('accept', 'rework'):
        raise ValueError('请选择人工通过或提交返工。')
    target = {key: args[key] for key in ('version_id', 'sha256')}
    if args.get('asset_id'):
        from model_workflow import wants_model,current_model
        from vfx_workflow import wants_vfx,current_output
        project=app.store.get(pid);asset=app.store.asset(project,args['asset_id'])
        if not ((wants_model(project) and not current_model(project,asset)) or (wants_vfx(project) and not current_output(project,asset))):
            raise ValueError('素材人工审核已合并到任务最终审核；请在全部制作结束后统一确定或返工。')
        target['asset_id']=args['asset_id']
    reason = safe_text(args.get('reason', ''), 1600, '返工说明') if decision == 'rework' else ''
    from workflow_engine import runs
    if any(r['status'] in ('running','paused') and pid in r['bindings'] for r in runs(app)):
        raise ValueError('请等当前制作流程结束后再提交人工检查。')
    owner = 'human-review-' + ident
    with database(app.root) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute(
            "SELECT 1 FROM host_requests WHERE json_extract(document,'$.project_id')=? "
            "AND json_extract(document,'$.kind') IN ('design','image_handoff') AND "
            "(status IN ('preparing','pending','claimed') OR "
            "(status='needs_attention' AND json_extract(document,'$.dispatched_at') IS NOT NULL "
            "AND json_extract(document,'$.receipt.size_mismatch') IS NULL))", (pid,)
        ).fetchone():
            raise ValueError('此项目已有待处理的制作或返工，请先核对原任务。')
        app.store.acquire_execution(pid, owner, 'host_session')
        try:
            with app.store.execution_scope(owner):
                project = app.store.get(pid)
                if any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in project['runs']):
                    raise ValueError('请先等待当前制作结束并核对未知结果。')
                asset, version, path = review_target(app.store, project, target)
                if decision == 'accept' and asset:
                    from model_workflow import wants_model,approve as approve_model
                    from vfx_workflow import approve as approve_animation
                    (approve_model if wants_model(project) else approve_animation)(app.store,pid,[asset['id']])
                    return dict(accepted=True,version_id=version['id'],message='设计终稿已确认，继续制作实际产物；任务完成后统一审核。')
                review = dict(status='accepted' if decision=='accept' else 'rework_requested',
                              sha256=target['sha256'], reason=reason, at=time.time())
                if decision=='accept' and not asset:
                    from PIL import Image
                    with Image.open(path) as picture:
                        actual = 'x'.join(map(str,picture.size))
                        picture.verify()
                    expected = project['settings'].get('design_size','auto')
                    if expected not in ('auto',actual):
                        if args.get('accept_visible_differences') is not True:
                            raise ValueError('实际尺寸与交付要求不同，请明确确认接受尺寸差异。')
                        review['accepted_size_difference'] = {'actual':actual,'expected':expected}
                row = None
                if decision == 'rework':
                    from image_handoff import rework_request
                    review['request_id'] = ident
                    if project.get('production_backend') not in ('configured_api','host_session','connected_model'):
                        row = rework_request(project, asset, version, path, reason, ident, target)

                def record(doc):
                    current_asset, current_version, _ = review_target(app.store, doc, target)
                    current_version['human_review'] = review
                    if current_asset:
                        current_asset['locked'] = False
                        current_asset['state'] = 'issue'
                    label = current_asset['name'] if current_asset else '设计图'
                    app.store.event(doc, label + ('已人工通过。' if decision=='accept' else '人工检查不符合，已记录返工要求。'))

                app.store.change(pid, record)
                if decision=='rework' and row is None:return dict(continue_rework=True,status='rework',message='返工意见已保存，继续原任务。')
                if row is not None:
                    db.execute('INSERT INTO host_requests VALUES (?,?,?,?)',
                               (ident, time.time(), 'pending', json.dumps(row, ensure_ascii=False)))
                    return dict(request_id=ident, status='pending', message='返工需求已保存，等待 Agent 处理。')
                return dict(accepted=True, version_id=version['id'], message='已人工通过这一版设计图。')
        finally:
            app.store.release_execution(pid, owner, force=True)


def save_rework(bridge, row, raw, *, pixels=None, adaptation=None):
    from PIL import Image
    from shutil import copyfile
    from image_handoff import validate_binding
    from production_engine import thumbnail

    store, pid = bridge.store, row['project_id']
    target = row['inputs']['review_target']
    asset_id = target.get('asset_id')
    project = store.get(pid)
    versions = store.asset(project, asset_id)['versions'] if asset_id else project['design_versions']
    fingerprint = sha(raw)
    existing = next((v for v in versions if v['id'] == row['id']), None)
    if existing:
        if existing.get('canvas_adaptation',{}).get('source_sha256',existing['sha256']) != fingerprint:
            raise ValueError('已回传的返工版本不能替换。')
        return existing
    validate_binding(store, row)
    if fingerprint == target['sha256']:
        raise ValueError('返工原返与被驳回的图片完全相同，不能作为新版本。')
    relative = ('assets/'+asset_id+'/' if asset_id else 'design/') + row['id'] + '.png'
    path = store.file(pid, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    if pixels is not None:
        import hashlib
        output_sha = hashlib.sha256(pixels).hexdigest()
    else:
        output_sha = fingerprint
    if not path.exists():
        staging = path.with_suffix('.part')
        if pixels is None:copyfile(raw, staging)
        else:staging.write_bytes(pixels)
        staging.replace(path)
    if sha(path) != output_sha:
        raise ValueError('返工原图保存校验失败。')
    with Image.open(path) as image:
        size = list(image.size)
        issues = []
        if 'x'.join(map(str, size)) != row['inputs']['size']:
            issues.append(f'返工返回尺寸 {size[0]}×{size[1]} 与要求 {row["inputs"]["size"]} 不符，未自动缩放。')
    if asset_id and store.asset(project, asset_id)['transparent']:
        with Image.open(raw) as original:
            if original.convert('RGBA').getchannel('A').getextrema()[0] == 255:
                issues.append('素材需要透明背景，模型原返为不透明。')
    source = bridge.host_profile
    version = dict(id=row['id'], file=relative, thumbnail=thumbnail(store,pid,relative),
                   at=time.time(), source='human_rework', sha256=output_sha, pixel_size=size, issues=issues,
                   demo=False, stale=False, processed=False, parent_version=target['version_id'],
                   design_version_id=project.get('design_version'), prompt_engine=row['inputs']['prompt_engine'],
                   provenance=dict(host=source['id'], **{k:source['models']['image'].get(k) for k in ('model','tool')}))
    if adaptation:
        version['canvas_adaptation']=adaptation
    actual = 'x'.join(map(str, size))
    if actual != row['inputs']['size']:
        version.update(stale=True,size_mismatch={'expected':row['inputs']['size'],'actual':actual})

    def publish(doc):
        asset, previous, _ = review_target(store, doc, target)
        if (doc['input_revision'] != row['input_revision'] or doc.get('style_revision',0) != row['style_revision']
                or (asset and (asset['locked'] or asset['revision'] != target['asset_revision']))
                or previous.get('human_review',{}).get('request_id') != row['id']):
            raise ValueError('返工过程中原需求或版本已更新，请核对原任务。')
        versions = asset['versions'] if asset else doc['design_versions']
        versions.append(version)
        if version.get('size_mismatch'):
            store.event(doc,issues[0]+'已保留原返。')
            return
        if asset:
            asset.update(current_version=version['id'], revision=asset['revision']+1, state='review')
        else:
            doc['design_version'] = version['id']
            doc['input_revision'] += 1
            selected = doc.get('design_input')
            if selected and selected.get('design_version_id') == target['version_id']:
                doc.setdefault('design_input_history', []).append(selected)
                doc['design_input'] = None
            for item in doc['assets']:
                if not item['locked']:
                    item.update(revision=item['revision']+1, state='draft')
        doc['phase'] = 'review'
        store.event(doc, '返工原图已保存为新候选，等待人工复检。')

    with store.execution_scope(row['id']):
        store.change(pid, publish)
    return version
