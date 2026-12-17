"""One local delivery contract for human acceptance and export.

Model advice and human acceptance are recorded independently from deterministic
file checks. A human can explicitly accept a *known* specification difference,
but never a missing, corrupt, externally modified, or demo delivery file.
"""
import hashlib
import io
import json


def selected_version(asset):
    return next((row for row in asset.get('versions', []) if row['id'] == asset.get('current_version')), None)


def contract_digest(asset):
    expected = {'size': asset.get('delivery_size', asset['size']), 'transparent': asset['transparent']}
    if asset.get('pixel_checks'):expected['pixel_checks']=asset['pixel_checks']
    return hashlib.sha256(json.dumps(expected, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def reference_dependencies(project, asset):
    """Semantic inputs excluding the moving candidate selected by a worker."""
    mapping={row['id']:row for row in project['attachments']}
    baseline=next((row for row in project.get('style_baselines',[]) if row['id']==project.get('style_baseline_id')),None)
    design=next((row for row in project.get('design_versions',[]) if row['id']==project.get('design_version')),None)
    value={'input_revision':project['input_revision'],'style_revision':project.get('style_revision',0),
           'design_input':project.get('design_input'),
           'layout_preset':project.get('layout_preset'),
           'style':project['style'] or project.get('inferred_style',''),
           'baseline':{key:baseline.get(key) for key in ('id','sha256','rules')} if baseline else None,
           'design':{key:design.get(key) for key in ('id','sha256')} if design and not baseline else None,
           'references':[{key:mapping[ident].get(key) for key in ('id','role','sha256')} for ident in asset['reference_ids']],
           'asset':{key:asset.get(key) for key in ('prompt','requirements','size','delivery_size','transparent','region_edit','layout_binding')}}
    if asset.get('output_scope') not in (None,'auto'):value['asset']['output_scope']=asset['output_scope']
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def reference_plan(store, project, asset, *, include_current=True, max_images=5):
    """One explicit generation plan. A confirmed baseline replaces implicit design.

    The selected candidate is an edit target, never re-added as a reference to
    its own review. The exact pre-generation inputs are snapshotted on output.
    """
    from acceptance import image_fingerprint
    from design_inputs import get_design_input
    get_design_input(store,project)  # Validate explicit design inputs before any paid step.
    mapping={row['id']:row for row in project['attachments']}
    images=[]
    def add(row,role,ident):
        data=store.file(project['id'],row['file']).read_bytes()
        fingerprint=image_fingerprint(data)
        if not fingerprint['decoded']:raise ValueError('参考图片不能解码，请重新导入。')
        if row.get('sha256') and row['sha256']!=fingerprint['file_sha256']:raise ValueError('参考文件被外部修改，请重新导入后再执行。')
        duplicate=next((item for item in images if item['pixel_sha256']==fingerprint['pixel_sha256']),None)
        if duplicate:
            if role not in duplicate['roles']:duplicate['roles'].append(role)
            duplicate['source_ids'].append(ident)
        else:images.append({'file':row['file'],'sha256':fingerprint['file_sha256'],'pixel_sha256':fingerprint['pixel_sha256'],
                            'roles':[role],'source_ids':[ident]})
    from project_region_edit import get_region_edit
    scope=get_region_edit(store,project,asset)
    current=selected_version(asset) if include_current and not scope else None
    if scope:
        add({'file':scope['source_file'],'sha256':scope['source_sha256']},'target',scope['source_id'])
    elif current and not current.get('demo'):add(current,'target',current['id'])
    # An explicitly supplied target must precede style references in an edit.
    for ident in asset['reference_ids']:
        row=mapping[ident]
        if row['role']=='target':add(row,'target',ident)
    if project.get('style_baseline_id'):
        from production_quality import get_style_baseline
        baseline=get_style_baseline(store,project);add(baseline,'style_baseline',baseline['id'])
    elif not current and project.get('design_version'):
        design=next(row for row in project['design_versions'] if row['id']==project['design_version'])
        if not design.get('demo'):add(design,'design',design['id'])
    for ident in asset['reference_ids']:
        row=mapping[ident]
        if row['role']!='target':add(row,row['role'],ident)
    if len(images)>max_images:
        raise ValueError('当前底图、风格基准和所选参考共'+str(len(images))+'张，超过本轮'+str(max_images)+'张预算；请明确调整参考，不会静默丢弃。')
    return {'schema':1,'images':images,'dependency_digest':reference_dependencies(project,asset),'omitted':[]}


def review_inputs(store, project, asset, version=None):
    """The same current checklist/baseline is used by execution and delivery UI."""
    from acceptance import build_criteria
    from task_spec import resolve_generation,generation_rules
    generation_scope=resolve_generation(project,asset)
    content = (asset['prompt'] + '\n统一风格：' + (project['style'] or project.get('inferred_style', '')) +
               '\n交付尺寸：' + asset.get('delivery_size', asset['size']) +
               '\n背景：' + ('透明底' if asset['transparent'] else '按原始需求'))
    content+=generation_rules(generation_scope,asset['name'])
    mapping = {row['id']: row for row in project['attachments']}
    if project.get('style_baseline_id'):
        from production_quality import get_style_baseline
        baseline=get_style_baseline(store,project)
        content+='\n人工确认的风格基准规则：'+json.dumps(baseline['rules'],ensure_ascii=False)
    version = version if version is not None else selected_version(asset)
    saved = version.get('review_reference_files') if version else None
    if saved is not None and version.get('review_dependency_digest')==reference_dependencies(project,asset):
        rows = saved
    else:
        rows = reference_plan(store,project,asset,include_current=False)['images']
    references = []
    for row in rows:
        data = store.file(project['id'], row['file']).read_bytes()
        if row.get('sha256') and hashlib.sha256(data).hexdigest() != row['sha256']:
            raise ValueError('参考文件被外部修改，请重新导入后再检查。')
        references.append(data)
    # asset.revision also changes on lock/unlock to invalidate workers; that
    # administrative change must not invalidate an unchanged content review.
    context = {'generation_scope':generation_scope,'asset_id': asset['id'], 'input_revision': project['input_revision'],
               'style_revision':project.get('style_revision',0),
               'reference_roles': [{'id': ident, 'role': mapping[ident]['role']} for ident in asset['reference_ids']]}
    from project_region_edit import review_scope
    region=review_scope(store,project,asset)
    if region:
        content+='\n'+region[0]
        context['region_edit']=region[1]
    from aesthetic_direction import guidance
    direction=guidance(project)
    if direction:content+='\n'+direction
    criteria=build_criteria(content,asset['requirements'])
    return content, criteria, references, context


def _check(ident, ok, expected, actual, message='', overridable=False):
    return {'check_id': ident, 'status': 'satisfied' if ok else 'not_satisfied',
            'expected': expected, 'actual': actual, 'message': message,
            'overridable': bool(overridable)}


def agent_approved(project,asset,version,artifact_sha256=None):
    record=asset.get('agent_approval',{})
    return bool(project.get('review_policy')=='agent' and version and record.get('outcome')=='satisfied'
        and record.get('version_id')==version['id'] and record.get('artifact_sha256')==(artifact_sha256 or version.get('sha256'))
        and record.get('input_revision')==project['input_revision'] and record.get('contract_digest')==contract_digest(asset)
        and record.get('references')==[a['sha256'] for a in project['attachments']])


def explicit_human_approved(asset,version,artifact_sha256=None):
    record=asset.get('human_approval',{})
    return bool(asset.get('locked') and version and record.get('version_id')==version['id']
        and record.get('artifact_sha256')==(artifact_sha256 or version.get('sha256')))


def inspect_asset(store, project, asset, *, allow_demo=False, require_approval=False):
    """Return fresh local evidence. Never trust a stored issues=[] as a check."""
    version = selected_version(asset)
    result = {'asset_id': asset['id'], 'name': asset['name'], 'version_id': version['id'] if version else None,
              'contract_digest': contract_digest(asset), 'artifact_sha256': None, 'checks': [],
              'visual': {'status': 'unreviewed', 'advisory_only': True},
              'human': {'accepted': False}, 'deviation_acceptance': None}
    checks = result['checks']
    checks.append(_check('file_present', bool(version), True, bool(version), '尚无选中的产出版本。'))
    if version:
        if version.get('cutgen_binding'):
            bound=version['cutgen_binding']
            checks.append(_check('cutgen_readiness',bound.get('output_state') in ('ready','needs_review'),'ready or reviewable',bound.get('output_state'),'本件仍需分层或补图，不能把原矩形候选确认为成品。'))
            from open_source_tools import digest
            checks.append(_check('cutgen_binding_integrity',digest(bound)==version.get('cutgen_binding_sha256'),version.get('cutgen_binding_sha256'),digest(bound),'切图来源关联记录已改变。'))
        if version.get('demo'):
            checks.append(_check('real_artifact', allow_demo, True, False, '演示占位图不能作为真实素材包交付。'))
        else:
            data=b''
            try:
                data = store.file(project['id'], version['file']).read_bytes()
                result['artifact_sha256'] = hashlib.sha256(data).hexdigest()
                approval = asset.get('human_approval', {})
                expected_hash = version.get('sha256') or (approval.get('artifact_sha256') if approval.get('version_id') == version['id'] else None)
                good_hash = not expected_hash or result['artifact_sha256'] == expected_hash
                checks.append(_check('file_integrity', good_hash, expected_hash, result['artifact_sha256'],
                                     '素材文件被外部修改，请重新导入并验收。'))
                from PIL import Image
                with Image.open(io.BytesIO(data)) as picture:
                    picture.load()
                    rgba = picture.convert('RGBA')
                    actual_size = list(rgba.size)
                    alpha_min, alpha_max = rgba.getchannel('A').getextrema()
                    result['actual'] = {'size': actual_size, 'format': picture.format,
                                        'alpha_min': alpha_min, 'alpha_max': alpha_max,
                                        'has_transparency': alpha_min < 255}
                checks.append(_check('image_decode', True, 'readable image', True))
                requested = asset.get('delivery_size', asset['size'])
                expected_size = list(map(int, requested.split('x'))) if requested != 'auto' else None
                checks.append(_check('pixel_size', expected_size is None or actual_size == expected_size,
                                     expected_size or 'auto', actual_size,
                                     '实际像素尺寸与交付要求不符，未自动缩放。', True))
                checks.append(_check('transparency', not asset['transparent'] or alpha_min < 255,
                                     bool(asset['transparent']), alpha_min < 255,
                                     '需要透明底，但当前文件仍为不透明图。', True))
                checks.append(_check('nonempty_alpha', alpha_max > 0, 'visible pixels', alpha_max > 0,
                                     '当前图片完全透明，不能作为可见素材交付。', True))
                from pixel_contract import delivery_checks
                checks.extend(delivery_checks(store,project,asset,data))
                if version.get('local_pixel_proof'):
                    from pixel_contract import verify
                    proof=version['local_pixel_proof']
                    source=store.file(project['id'],version['source_file']).read_bytes()
                    checks.append(_check('pixel_source_integrity',hashlib.sha256(source).hexdigest()==proof['source_sha256'],proof['source_sha256'],hashlib.sha256(source).hexdigest(),'像素处理原图指纹变化。'))
                    checks.extend(verify(source,data,proof['contract']))
            except (OSError, ValueError, KeyError, TypeError, SyntaxError):
                checks.append(_check('image_decode', False, 'readable image', False, '素材文件无法读取或解码。'))
            if asset.get('region_edit'):
                try:
                    from project_region_edit import outside_preserved
                    outside=outside_preserved(store,project,asset,data)
                    message='选区外像素或整图尺寸已变化；请恢复合成版本，或明确清除/重新设置修改范围。'
                except (OSError,ValueError,KeyError,TypeError) as exc:
                    outside=False;message='局部修改底图或范围无法核对：'+str(exc)
                checks.append(_check('region_outside_pixels', outside is True, '原图选区外RGBA像素保持一致', outside, message))
        reviews = version.get('visual_reviews', [])
        if reviews:
            try:
                from acceptance import review_applies, review_status
                _, criteria, references, context = review_inputs(store, project, asset, version)
                data = store.file(project['id'], version['file']).read_bytes()
                applicable = next((row for row in reversed(reviews) if review_applies(row, data, references, criteria=criteria, context=context)), None)
                assessment = (applicable or {}).get('assessment', {})
                if isinstance(assessment, str): assessment = json.loads(assessment)
                validation = assessment.get('validation', {})
                status = review_status(applicable) if applicable else 'stale_or_unbound'
                result['visual'] = {'status': status, 'complete': validation.get('complete', False),
                                    'advisory_only': True, 'issues': assessment.get('issues', []),
                                    'summary': assessment.get('summary', '')}
            except (ValueError, TypeError, AttributeError, KeyError, OSError, StopIteration):
                result['visual'] = {'status': 'incomplete', 'complete': False, 'advisory_only': True}
        approval = asset.get('human_approval', {})
        result['human'] = {'accepted': bool(asset.get('locked')), 'record': approval or None}
        override = asset.get('delivery_deviation_acceptance')
        valid_override = bool(override and override.get('version_id') == version['id'] and
                              override.get('artifact_sha256') == result['artifact_sha256'] and
                              override.get('contract_digest') == result['contract_digest'])
        if valid_override:
            result['deviation_acceptance'] = override
        for check in checks:
            if check['status'] != 'satisfied' and check['overridable'] and valid_override and check['check_id'] in override.get('check_ids', []):
                check['status'] = 'accepted_difference'
        if require_approval:
            if project.get('review_policy')=='agent':
                approved=agent_approved(project,asset,version,result['artifact_sha256']) or explicit_human_approved(asset,version,result['artifact_sha256'])
                checks.append(_check('agent_approval',approved,'当前版本智能体审查满足要求',approved,'请先完成当前版本智能体审查；未知或不满足不能作为通过交付。'))
            else:checks.append(_check('human_approval', bool(asset.get('locked')), True, bool(asset.get('locked')), '请先人工验收并锁定。'))
    from model_workflow import wants_model,delivery_check as check_model
    if wants_model(project):
        try:
            check_model(store,project,asset)
            checks.append(_check('model_files',True,'model/texture/preview integrity',True))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            checks.append(_check('model_files',False,'model/texture/preview integrity',False,str(exc)))
    from vfx_workflow import wants_vfx,delivery_check
    if wants_vfx(project):
        try:
            animation,output=delivery_check(store,project,asset)
            checks.append(_check('animation_files',True,'完整可播放序列帧',len(animation['frames'])))
            result['animation']={'manifest_sha256':output['manifest_sha256'],'frames':len(animation['frames']),
                                 'fps':animation['contract']['fps'],'visual_runtime':'not_certified'}
            if require_approval:
                bound=asset.get('human_animation_approval',{}).get('manifest_sha256')==output['manifest_sha256']
                checks.append(_check('animation_human_approval',bound,'人工查看并接受当前动画',bound,'请查看动画后重新人工确认。'))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            checks.append(_check('animation_files',False,'完整可播放序列帧',False,str(exc)))
    from layout_contracts import technical_checks
    checks.extend(technical_checks(store,project,asset,version))
    result['blocking'] = [check for check in checks if check['status'] == 'not_satisfied']
    result['technical_status'] = ('not_satisfied' if result['blocking'] else
                                  'accepted_difference' if result['deviation_acceptance'] else 'satisfied')
    return result


def validate_delivery(store, project, asset_ids=None, *, allow_demo=False, require_approval=False):
    wanted = set(asset_ids) if asset_ids is not None else None
    assets = [row for row in project['assets'] if wanted is None or row['id'] in wanted]
    if wanted is not None and len(assets) != len(wanted):
        raise ValueError('交付检查引用了不存在的素材。')
    results = [inspect_asset(store, project, row, allow_demo=allow_demo, require_approval=require_approval) for row in assets]
    if project.get('layout_preset',{}).get('enabled'):
        from layout_contracts import manifest as layout_manifest
        try:conflicts=(layout_manifest(store,dict(project,assets=assets)) or {}).get('shared_resource_conflicts',[])
        except (ValueError,OSError,KeyError,TypeError) as exc:
            conflicts=[{'asset_ids':[row['id'] for row in assets],'reason':str(exc)}]
        for conflict in conflicts:
            for row in results:
                if row['asset_id'] in conflict['asset_ids']:
                    check=_check('layout_shared_resource',False,'one exact version per resource',conflict,conflict['reason'])
                    row['checks'].append(check);row['blocking'].append(check);row['technical_status']='not_satisfied'
    return {'schema': 1, 'project_id': project['id'], 'assets': results,
            'ok': bool(results) and not any(row['blocking'] for row in results),
            'issues': [{'asset_id': row['asset_id'], 'name': row['name'], **check}
                       for row in results for check in row['blocking']]}


def require_delivery(report):
    if not report['ok']:
        messages = [row['name'] + '：' + row['message'] for row in report['issues']]
        raise ValueError('交付检查未通过：' + '；'.join(messages[:8]))
    return report
