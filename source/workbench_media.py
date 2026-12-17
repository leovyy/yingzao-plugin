"""Project-bound previews, with original artifact fingerprints checked on read."""
import json
import re
import tempfile
from pathlib import Path
from open_source_jobs import sha


def image_preview(store, pid, path, fingerprint):
    """Build a local, content-addressed preview while retaining the original."""
    from PIL import Image
    preview = store.file(pid, 'image-previews/' + fingerprint + '.png')
    if preview.is_file():
        return preview
    with Image.open(path) as image:
        if getattr(image, 'n_frames', 1) != 1 or max(image.size) <= 960:
            return path
        image.thumbnail((960, 960), Image.Resampling.LANCZOS)
        preview.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=preview.parent, suffix='.png', delete=False) as stream:
            temporary = Path(stream.name)
        try:
            image.save(temporary, format='PNG', compress_level=1)
            temporary.replace(preview)
        finally:
            temporary.unlink(missing_ok=True)
    return preview


def comparison(core, project, version, versions):
    """Resolve the recorded edit input, including for already saved results."""
    pid = project['id']
    lineage = {row['id']: row for row in versions}
    seen = set()
    while version and version['id'] not in seen:
        seen.add(version['id'])
        previous = lineage.get(version.get('parent_version'))
        if version.get('source') == 'human_rework' and previous and not previous.get('demo'):
            return core.store.file(pid, previous['file']), previous.get('sha256'), '返工后'
        region = version.get('region_edit')
        if region:
            return core.store.file(pid, region['source_file']), region.get('source_sha256'), '局部修改后'
        task_id = version.get('task_id') or ''
        if re.fullmatch('[a-f0-9]{32}', task_id):
            folder = core.root / task_id
            try:
                task = json.loads(core.source(folder / 'task.json').read_text(encoding='utf-8'))
            except (ValueError, OSError):
                task = {}
            artifacts = {row['id']: row for row in task.get('artifacts', [])}
            artifact = artifacts.get(version.get('artifact_id'), {})
            parent = artifacts.get(artifact.get('parent_id'))
            if parent and re.fullmatch('[a-f0-9]{32}', parent['id']) and parent.get('kind') != 'demo-placeholder':
                return folder / (parent['id'] + '.png'), parent.get('sha256'), '返工后'
        else:
            task = {}
        targets = [row for row in version.get('review_reference_files', []) if 'target' in row.get('roles', [])]
        if targets:
            target = targets[0]
            label = '返工后' if any(ident in lineage for ident in target.get('source_ids', [])) else '优化后'
            return core.store.file(pid, target['file']), target.get('sha256'), label
        initial = next((row for row in project.get('design_inputs', []) if row['id'] == version.get('design_input_id')), None)
        if initial and version.get('design_input_stage') == 'initial_modified':
            return core.store.file(pid, initial['file']), version.get('design_source_sha256'), '优化后'
        handoff_targets = {ref['sha256'] for ref in version.get('handoff_context', {}).get('references', [])
                           if ref.get('role') == 'target' and ref.get('sha256')}
        for row in [*project.get('design_inputs', []), *project['attachments']]:
            if row.get('sha256') in handoff_targets:
                return core.store.file(pid, row['file']), row['sha256'], '优化后'
        if task and version.get('artifact_id') in artifacts:
            names = ['reference.png', *task.get('initial_reference_files', [])]
            for name, roles in zip(names, task.get('project_image_roles', [])):
                if 'target' in roles and (folder / name).parent == folder:
                    return folder / name, None, '优化后'
        if version.get('source') in ('human', 'agent_handoff'):
            break
        version = previous
    return None


def media(core,project):
    images=[];models=[]
    def image(kind,row,name,versions=()):
        if row.get('demo') or row.get('stale'):return
        item = dict(id='p/'+project['id']+'/'+kind+'/'+row['id'],name=name,size=row.get('size',row.get('pixel_size')),current=row['id']==project.get('design_version') if kind=='design' else True)
        if kind in ('asset', 'design'):
            try:
                pair = comparison(core, project, row, versions)
                if pair:
                    path, expected, label = pair
                    path = core.source(path)
                    if not expected or sha(path) == expected:
                        item['comparison'] = dict(original_file=core.register_file(path), result_label=label)
            except (OSError, ValueError, KeyError):
                pass
        images.append(item)
    for row in project.get('design_inputs',[]):image('design_input',row,'导入设计候选')
    for row in project['attachments']:image('attachment',row,'参考图 · '+row['role'])
    for row in project['design_versions']:
        if row['id']==project.get('design_version'):image('design',row,'当前设计图',project['design_versions'])
    for asset in project['assets']:
        version=next((v for v in asset['versions'] if v['id']==asset.get('current_version')),None)
        if version:image('asset',version,asset['name'],asset['versions'])
        from model_workflow import current_model
        from vfx_workflow import current_output
        for kind,output in (('model3d',current_model(project,asset)),('vfx',current_output(project,asset))):
            if not output:continue
            item=dict(id=asset['id']+':'+kind,name=asset['name'],kind=kind,accepted=False,notes=output.get('notes',[]))
            if kind=='vfx':
                item.update(delivery_kind='offline_vfx_assets',engine_acceptance=False,
                            delivery_note='离线素材与动画预览；目标游戏技能接入未验证。')
            keys={'glb':'glb','preview':'preview'} if kind=='model3d' else {'preview':'preview'}
            try:
                for label,key in keys.items():
                    path=core.store.file(project['id'],output[key]);expected=output.get('sha256',{}).get(key)
                    if expected and sha(path)!=expected:raise ValueError('模型产物指纹变化。')
                    if kind=='vfx':
                        from sprite_animation import inspect
                        manifest=core.store.file(project['id'],output['manifest'])
                        if sha(manifest)!=output['manifest_sha256']:raise ValueError('特效清单指纹变化。')
                        animation=inspect(manifest.parent)
                        item['playback']=dict(frames=len(animation['frames']),fps=animation['contract']['fps'],
                            loop=animation['contract']['loop'],blend_mode=animation['contract']['blend_mode'],
                            source='actual saved animation',frame_files=[dict(index=e['index'],duration_ms=e['duration_ms'],
                                file=core.register_file(manifest.parent/e['file'])) for e in animation['frames']])
                    item[label+'_file']=core.register_file(path)
            except (ValueError,OSError,KeyError) as exc:item.update(error=str(exc));item.pop('glb_file',None);item.pop('preview_file',None)
            models.append(item)
    for run in reversed(project.get('runs',[])):
        progress=run.get('frame_progress',{})
        if run.get('stage')!='animating' or run.get('status')!='running' or run.get('stale') or not progress.get('frames'):continue
        try:
            entry=progress['frames'][-1];folder=Path(progress['folder']).resolve(strict=True)
            if not folder.is_relative_to(core.store.directory(project['id']).resolve()/'animations'):raise ValueError('实际帧目录越界。')
            path=(folder/entry['file']).resolve(strict=True)
            if path.parent!=folder or sha(path)!=entry['sha256']:raise ValueError('实际进度帧指纹变化。')
            models.append(dict(id=run['id']+':progress',name='特效实际保存帧',kind='vfx_progress',
                preview_file=core.register_file(path),completed=progress['completed'],total=progress['total'],accepted=False))
        except (OSError,ValueError,KeyError):pass
    # Host-produced files must appear in the same workbench as internal API work.
    selected=(project.get('selected_delivery') or {}).get('candidate_id')
    selections={r['candidate_id'] for r in project.get('selected_deliveries',{}).values()}|{selected}
    external=list(project.get('external_steps',{}).values())
    external.sort(key=lambda r:(r.get('candidate_id')!=selected,-r.get('returned_at',0)))
    for row in external:
        if row.get('status')!='returned':continue
        files=[];previews=[]
        from task_review import _file_hash
        for entry in row.get('files',[]):
            try:
                path=core.source(entry['file'])
                is_preview=path.suffix.lower() in ('.png','.jpg','.jpeg','.webp','.gif')
                if is_preview and not previews:
                    if _file_hash(core,path)!=entry['sha256']:continue
                    file_id=core.register_file(path,expected_sha256=entry['sha256']);previews.append((path.suffix.lower()!='.gif',file_id))
                else:file_id=core.register_file(path,expected_sha256=entry['sha256'])
                files.append(dict(file_id=file_id,format=entry['format'],sha256=entry['sha256']))
            except (OSError,ValueError):continue
        if not files:continue
        stage=(row.get('quality_contract') or {}).get('stage')
        scope={'source':'部件素材','keyframe':'完整关键画面','animation':'动画中间稿','delivery':'交付候选'}.get(stage,'外部工序产物')
        review=row.get('review',{})
        item=dict(id=row['id']+':external',name=scope+' · '+row['id'],kind='external_preview',accepted=False,
                  source_step_id=row['id'],deliverable_id=row.get('target_profile',{}).get('deliverable_id'),returned_at=row.get('returned_at',0),
                  candidate_id=row.get('candidate_id'),selected=row.get('candidate_id') in selections,
                  input_current=row.get('input_revision')==project['input_revision'],files=files,
                  visual_outcome=review.get('visual_outcome'),review_outcome=review.get('outcome'),human_accepted=False)
        item['image_timing'] = bool(row.get('prompt_execution'))
        if previews:item['preview_file']=sorted(previews)[0][1];item['master_file']=next((f['file_id'] for f in files if f['format'].lower() in ('png','jpg','jpeg','webp')),item['preview_file'])
        sequence=row.get('tool_receipt',{}).get('sequence',{})
        if previews and row.get('prompt_execution') and not sequence:
            original = row['files'][0]
            try:
                path = core.source(original['file'])
                preview = core.store.file(project['id'], 'image-previews/' + original['sha256'] + '.png')
                if preview.is_file() and path.suffix.lower() in ('.png','.jpg','.jpeg','.webp'):
                    item['preview_file'] = core.register_file(preview)
                    from PIL import Image
                    with Image.open(path) as image:
                        item['master_size'] = list(image.size)
            except (ValueError, OSError):
                pass
        if sequence.get('native_frame_sha256'):
            by_sha={f['sha256']:f['file_id'] for f in files}
            try:
                item['sequence']=dict(frames=[dict(index=i,file_id=by_sha[h],duration_ms=sequence['durations'][i]) for i,h in enumerate(sequence['native_frame_sha256'])],display_frames=[dict(index=i,file_id=by_sha[h],duration_ms=sequence['durations'][i]) for i,h in enumerate(sequence['display_frame_sha256'])],fps=sequence['fps'],canvas=sequence['canvas'],display_size=sequence['display_size'],preview_file=by_sha[sequence['preview_sha256']],display_preview_file=by_sha[sequence['display_preview_sha256']],archive_file=by_sha[sequence['archive_sha256']])
                item['preview_file']=item['sequence']['preview_file']
            except KeyError:item['error']='动画文件绑定缺失，未显示静态图代替。'
        models.append(item)
    from model_live_snapshot import media as live_models
    models=live_models(core,project)+models
    return images,models
