"""Reconcile persisted child results without submitting another provider call."""
import copy
import time
import uuid


def _expected_design_canvas(task, project):
    """Prefer the dispatched task's pixels over settings edited after return."""
    contract = task.get('project_design_canvas') or {}
    expected = contract.get('expected_size') if isinstance(contract, dict) else None
    if expected is None:
        expected = project.get('settings', {}).get('design_size', 'auto')
    if expected == 'auto':
        return None
    if isinstance(expected, str):
        from production_store import _target_size
        expected = _target_size(expected, '设计图').split('x')
        return tuple(map(int, expected))
    if (not isinstance(expected, (list, tuple)) or len(expected) != 2 or
            any(type(value) is not int or not 1 <= value <= 8192 for value in expected)):
        raise ValueError('原任务的整体设计画布约束无效，请保留回执并核对；未采用或重新请求。')
    return tuple(expected)


def reconcile_project(store, robot, pid, *, abandon_unknown=False,only_asset=None,clear_execution=True):
    from vfx_workflow import recover_candidates
    recover_candidates(store,pid,only_asset)
    from generative_model_workflow import recover_candidates as recover_models
    recover_models(store,pid,only_asset)
    project = store.get(pid)
    pending = [row for row in project['runs'] if row['status'] == 'uncertain' and not row.get('resolved') and (only_asset is None or row.get('asset_id')==only_asset)]
    recovered = []
    unresolved = []
    for run in pending:
        task = robot.get(run['task_id']) if run.get('task_id') else None
        if task and task.get('open_source_image_job'):
            from open_source_provider import recover_image
            try:
                if recover_image(robot,task):task=robot.get(task['id'])
            except Exception as exc:
                if getattr(exc,'outcome',None)!='rejected':raise
                def reject(doc):
                    step=next(r for r in doc['runs'] if r['id']==run['id']);step.update(status='failed',resolved='known_backend_rejection',error=str(exc))
                    if step.get('asset_id'):store.asset(doc,step['asset_id'])['state']='issue'
                store.change(pid,reject)
                continue
        # An image exists even when a later review failed. A call still marked
        # started/uncertain is not proof that the whole operation completed.
        complete = task and task['status'] not in ('running', 'uncertain') and task.get('artifacts')
        if complete:
            artifact = task['artifacts'][-1]
            ext = '.svg' if artifact['kind'] == 'demo-placeholder' else '.png'
            source = robot.path(task['id']) / (artifact['id'] + ext)
            if not source.is_file():
                unresolved.append(run['id'])
                continue
            relative = ('assets/' + run['asset_id'] if run['asset_id'] else 'design') + '/' + artifact['id'] + ext
            target = store.file(pid, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            data=source.read_bytes();region_result={}
            if task.get('project_region_edit'):
                from project_region_edit import materialize_region
                try:
                    data,region_result=materialize_region(store,pid,task['project_region_edit'],data,
                        'region-returns/'+task['id']+'-'+artifact['id']+'.png')
                except ValueError as exc:
                    # The provider returned a known file. A locally rejected
                    # size/base is not an unknown paid request and is never
                    # re-sent just to make reconciliation appear successful.
                    def reject(doc):
                        row=next(item for item in doc['runs'] if item['id']==run['id'])
                        row.update(status='failed',resolved='region_validation_failed',error=str(exc),ended_at=time.time())
                        if row.get('asset_id'):
                            asset=store.asset(doc,row['asset_id'])
                            if asset['revision']==row['asset_revision'] and not asset['locked']:asset['state']='issue'
                        store.event(doc,'局部修改原返回已找回，但不符合像素合成规则；未导入或重新请求。')
                    store.change(pid,reject)
                    continue
            target.write_bytes(data)
            if not run.get('asset_id') and ext == '.png':
                expected = _expected_design_canvas(task, project)
                if expected is not None:
                    from PIL import Image
                    with Image.open(target) as image:
                        actual = image.size
                    if actual != expected:
                        def reject_canvas(doc):
                            row = next(item for item in doc['runs'] if item['id'] == run['id'])
                            row.update(status='failed', resolved='design_canvas_validation_failed',
                                error='整体设计返回尺寸不符：需要'+str(expected)+'，实际'+str(actual)+'；原返回保留，未采用、缩放或重新派发。',
                                ended_at=time.time())
                            row.setdefault('result', {}).update(retained_file=relative,
                                expected_size=list(expected), actual_size=list(actual), task_id=task['id'])
                            doc['phase'] = 'issue'
                            store.event(doc, '整体设计原返回已找回，但不符合指定画布；原文件保留，未采用或重新请求。')
                        store.change(pid, reject_canvas)
                        continue
            def apply(doc):
                row = next(item for item in doc['runs'] if item['id'] == run['id'])
                asset = store.asset(doc, row['asset_id']) if row['asset_id'] else None
                current = row['input_revision'] == doc['input_revision'] and (asset is None or
                          (asset['revision'] == row['asset_revision'] and not asset['locked']))
                version = {'id': uuid.uuid4().hex, 'file': relative, 'at': time.time(), 'stale': not current,
                           'run_id': row['id'], 'task_id': task['id'], 'artifact_id': artifact['id'],
                           'source': 'recovered', 'demo': ext == '.svg', 'issues': ['中断后恢复，请人工检查。'],
                           'visual_reviews': task.get('visual_reviews', []),
                           'quality_reviews':task.get('quality_reviews',[])}
                if row['asset_id']:
                    saved_design=task.get('project',{}).get('design_version_id')
                    if 'design_version_id' not in task.get('project',{}):
                        choices={ident for image in task.get('project_reference_metadata',{}).get('images',[])
                                 if 'design' in image.get('roles',[]) for ident in image.get('source_ids',[])}
                        saved_design=next(iter(choices)) if len(choices)==1 else None
                    version['design_version_id']=saved_design
                if not row['asset_id'] and task.get('project_design_input'):
                    version.update(design_input_id=task['project_design_input']['candidate_id'],
                        design_input_stage='initial_modified',design_source_sha256=task['project_design_input']['source_sha256'])
                if region_result:
                    version.update(copy.deepcopy(region_result),source='recovered_region_composite',review_pending=True)
                    version['previous_visual_reviews']=version['visual_reviews'];version['visual_reviews']=[]
                metadata=task.get('project_reference_metadata')
                if metadata:
                    version.update(review_reference_files=copy.deepcopy(metadata['images']),review_dependency_digest=metadata['dependency_digest'])
                import hashlib
                version['sha256'] = hashlib.sha256(target.read_bytes()).hexdigest()
                versions = asset['versions'] if asset else doc['design_versions']
                versions.append(version)
                if current:
                    if asset:
                        asset.update(current_version=version['id'], state='review')
                    else:
                        doc['design_version'] = version['id']
                row.update(resolved='local_result_recovered', status='completed')
                store.event(doc, '已从原任务找回结果，未重新调用服务。')
            store.change(pid, apply)
            recovered.append(run['id'])
        else:
            unresolved.append(run['id'])
    if unresolved and abandon_unknown:
        def abandon(doc):
            for run in doc['runs']:
                if run['id'] in unresolved:
                    run.update(resolved='user_abandoned_after_inspection', resolved_at=time.time())
                    if run['asset_id']:
                        asset = store.asset(doc, run['asset_id'])
                        if not asset['locked']:
                            asset['state'] = 'draft'
            store.event(doc, '用户核对后放弃未知请求，允许下次显式执行；不代表供应商未扣费。')
        store.change(pid, abandon)
    remaining=store.get(pid)
    if clear_execution and not any(row['status']=='running' or row['status']=='uncertain' and not row.get('resolved') for row in remaining['runs']):
        store.clear_resolved_execution(pid)
    return {'recovered': len(recovered), 'unresolved': len(unresolved),
            'abandoned': len(unresolved) if abandon_unknown else 0}
