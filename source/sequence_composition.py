"""Continue an actual reviewed composition into native title frame delivery."""
import copy,hashlib,json,time
from pathlib import Path
from PIL import Image
from task_contracts import digest,input_binding
from code_assets import code_asset

def normalize(value,name=''):
    from title_theme_motion import PROFILES
    if value is None:value={}
    if not isinstance(value,dict) or set(value)-{'profile','frames','fps','strength'}:raise ValueError('序列规格字段无效。')
    import re
    profile=value.get('profile') or ('sword_royal' if re.search('剑|天门',name) else 'moon_royal' if re.search('夜|月|玫瑰',name) else 'dragon_royal' if re.search('龙|玖哥',name) else None)
    spec=dict(profile=profile,frames=value.get('frames',20),fps=value.get('fps',10),strength=value.get('strength',1))
    if profile not in PROFILES or type(spec['frames']) is not int or not 8<=spec['frames']<=64 or type(spec['fps']) is not int or not 1<=spec['fps']<=60 or isinstance(spec['strength'],bool) or not isinstance(spec['strength'],(float,int)) or not .2<=spec['strength']<=1.5:raise ValueError('须明确支持的主题、帧数、帧率与强度。')
    return spec

def append_nodes(additions,states,key,source,pid,spec,deliverable_id=None):
    for suffix,unit in (('-animate','host_animate'),('-sequence-compress','host_compress'),('-sequence-final','host_review')):
        ident=key+suffix;additions.append(dict(id=ident,unit=unit,project_id=pid,deliverable_id=deliverable_id or key,depends_on=[source],parameters=dict(attempt=1,sequence=copy.deepcopy(spec))));states[ident]=dict(status='queued');source=ident

def animate(app,pid,value):
    from workflow_composition import _load,_compile,advance,snapshot,execution_lock,_step_id,_previous,_create_external
    from workflow_engine import save
    from external_steps import operate
    from creative_quality import require_delivery_review,verify_files
    if not isinstance(value,dict) or not isinstance(value.get('request_id'),str) or not 1<=len(value['request_id'])<=160:raise ValueError('动画继续需要稳定request_id。')
    with app.lock,execution_lock(app,pid):
        run=_load(app,pid);project=app.store.get(pid)
        if not run or run['input_digest']!=digest(input_binding(project)):raise ValueError('先核对当前原任务与参考。')
        if 'node_id' in value:
            if set(value)!={'node_id','request_id'}:raise ValueError('原生动画执行字段无效。')
            node=next((n for n in run['plan']['nodes'] if n['id']==value['node_id']),None)
            if not node or node['unit']!='host_animate' or run['control']!='resume':raise ValueError('须执行当前组合计划的动画节点。')
            row=project['external_steps'][_step_id(run,node)]
            if row['status']=='returned':return advance(app,pid)
            recovered=row['status']!='queued';evidence=row.get('reconciliation',{})
            if recovered and (row['status']!='claimed' or row.get('lease_until',0)<=time.time() or evidence.get('execution_state') not in ('checkpoint','not_started')):raise ValueError('原动画请求已领取，先核对原进程与检查点，不自动重放。')
            prior=next((e for e in run['events'] if e.get('kind')=='sequence_render_request' and e.get('request_id')==value['request_id']),None)
            if prior:
                if prior['node_id']!=node['id']:raise ValueError('动画执行编号已绑定其他节点。')
                raise ValueError('原请求结果尚待核对；请使用真实检查点和新的显式恢复编号。')
            stamp=digest(evidence) if recovered else None
            if recovered and any(e.get('kind')=='sequence_render_request' and e.get('node_id')==node['id'] and e.get('reconciliation_digest')==stamp for e in run['events']):raise ValueError('原检查点证据已消费，须重新核对。')
            run['events'].append(dict(kind='sequence_render_request',at=time.time(),node_id=node['id'],request_id=value['request_id'],reconciliation_digest=stamp));save(app,run)
            claim=operate(app.store,pid,'claim',row['id'],owner='native-title-sequence',session_id=run['id'],scene_id=row['id'])
            parent=_previous(run,node,project)
            from creative_quality import require_visual_review
            require_visual_review(project,parent);verify_files(parent['files']);spec=node['parameters']['sequence']
            folder=app.root/'workflow-results'/run['id']/node['id'];folder.mkdir(parents=True,exist_ok=recovered)
            checkpoint=folder/'render-state.json';binding=digest([parent['files'][0]['sha256'],spec]);saved=[]
            if recovered and checkpoint.exists():
                state=json.loads(checkpoint.read_text('utf8'))
                if state['binding']!=binding:raise ValueError('动画检查点来源或参数不符。')
                saved=state['frames']
            def save_checkpoint():
                tmp=checkpoint.with_suffix('.tmp');tmp.write_text(json.dumps(dict(binding=binding,frames=saved)),encoding='utf-8');tmp.replace(checkpoint)
            save_checkpoint()
            from title_theme_motion import prepare,frame
            with Image.open(parent['files'][0]['file']) as im:state=prepare(im,spec['profile'],spec['strength'])
            files=[dict(path=f['file'],format=f['format'],sha256=f['sha256']) for f in parent['files'][:2]];frames=[]
            for i in range(spec['frames']):
                path=folder/f'frame-{i:04}.png'
                if i>=len(saved):
                    frame(state,i/spec['frames']).save(path,'PNG',compress_level=1);saved.append(hashlib.sha256(path.read_bytes()).hexdigest());save_checkpoint()
                sha=hashlib.sha256(path.read_bytes()).hexdigest()
                if sha!=saved[i]:raise ValueError('已保存帧的检查点指纹变化。')
                files.append(dict(path=str(path.resolve()),format='png',sha256=sha));frames.append(sha)
                app.store.change(pid,lambda doc:doc.setdefault('sequence_progress',{}).update({node['deliverable_id']:dict(stage='animation_frames',completed=i+1,total=spec['frames'],source_sha256=parent['files'][0]['sha256'])}))
            receipt=dict(application='title_theme_motion',version='source-bound-premium-2',implementation_sha256=hashlib.sha256(code_asset('title_theme_motion.py').read_bytes()).hexdigest(),operation_id=row['id'],request_id=value['request_id'],sequence=dict(spec,frame_sha256=frames,base_sha256=parent['files'][0]['sha256'],source_candidate_id=parent['candidate_id'],glyph_geometry_locked=True))
            operate(app.store,pid,'submit',row['id'],claim_token=claim['claim_token'],files=files,tool_receipt=receipt)
        else:
            if set(value)-{'request_id','profiles','finding','replace_pending'} or not {'request_id','profiles','finding'}<=set(value) or type(value.get('replace_pending',False)) is not bool or not isinstance(value['finding'],str) or not value['finding'].strip():raise ValueError('动画继续需要profiles与实际需求finding。')
            old=next((e for e in run['events'] if e.get('kind')=='sequence_continuation' and e.get('request_id')==value['request_id']),None)
            if old:
                if old['digest']!=digest(value):raise ValueError('动画继续编号已绑定不同要求。')
                return snapshot(app,pid)
            profiles=value['profiles']
            if not isinstance(profiles,list) or not profiles or len({v.get('id') for v in profiles})!=len(profiles):raise ValueError('需要独立作品动画参数。')
            selected=copy.deepcopy(project.get('selected_deliveries',{}));sources=copy.deepcopy(project.get('sequence_sources',{}));additions=[];items={d['id']:d for d in run['plan']['deliverables']}
            from title_theme_motion import PROFILES
            for entry in profiles:
                if set(entry)!={'id','profile','frames','fps','strength'} or entry['id'] not in items or entry['profile'] not in PROFILES:raise ValueError('动画规格字段或主题无效。')
                if type(entry['frames']) is not int or not 8<=entry['frames']<=64 or type(entry['fps']) is not int or not 1<=entry['fps']<=60 or not isinstance(entry['strength'],(int,float)) or not .2<=entry['strength']<=1.5:raise ValueError('动画规格越界。')
                key=entry['id'];source=sources.get(key) or selected.get(key)
                # A revised keyframe branch may clear old sequence_sources and
                # deliberately has no final selection until animation passes.
                # Reuse its latest completed, compressed static review rather
                # than requiring an obsolete animation delivery or repainting.
                keyframes=[]
                for n in run['plan']['nodes']:
                    state=run['nodes'][n['id']]
                    if n['deliverable_id']!=key or n['unit']!='host_review' or state['status']!='completed':continue
                    candidate=project['external_steps'].get(state.get('source_step'),{})
                    if (candidate.get('quality_contract') or {}).get('stage')=='keyframe' and candidate.get('tool_receipt',{}).get('compression_proofs') and candidate.get('review',{}).get('outcome')=='satisfied':keyframes.append(candidate)
                if keyframes:
                    from creative_quality import require_visual_review
                    current=max(keyframes,key=lambda r:r['returned_at']);require_visual_review(project,current)
                    f=current['files'][0];source=dict(candidate_id=current['candidate_id'],file=f['file'],sha256=f['sha256'],format='png')
                pending=[n for n in run['plan']['nodes'] if n['deliverable_id']==key and n.get('parameters',{}).get('sequence') and run['nodes'][n['id']]['status'] in ('queued','awaiting_host','needs_reconciliation','awaiting_review')]
                if pending and not (value.get('replace_pending') and all(n['unit']=='host_review' and run['nodes'][n['id']]['status']=='awaiting_review' for n in pending)):raise ValueError('本款原动画仍待执行或核对，先处理原节点。')
                if not source:raise ValueError('先完成本款完整关键画面自审。')
                row=next(r for r in project['external_steps'].values() if r.get('candidate_id')==source['candidate_id'])
                if (row.get('quality_contract') or {}).get('stage')=='keyframe':
                    from creative_quality import require_visual_review
                    require_visual_review(project,row)
                else:require_delivery_review(project,row)
                verify_files(row['files'])
                if row.get('target_profile',{}).get('media')=='title_animation':raise ValueError('不能把动画包冒充静态关键画面来源。')
                sources[key]=source;source_node=row['target_profile']['workflow_binding']['node_id']
                spec=normalize({k:entry[k] for k in ('profile','frames','fps','strength')});items[key]['sequence']=spec
                batch=1+sum(e.get('kind')=='sequence_continuation' and key in e.get('deliverable_ids',[]) for e in run['events']);base=key+'-animation'+str(batch)
                for n in run['plan']['nodes']:
                    if n['deliverable_id']==key and n['unit']=='host_review' and not any(n['id'] in q['depends_on'] for q in run['plan']['nodes']):run['nodes'][n['id']]['status']='superseded'
                previous=source_node
                for suffix,unit in (('','host_animate'),('-compress','host_compress'),('-final','host_review')):
                    ident=base+suffix;additions.append(dict(id=ident,unit=unit,project_id=pid,deliverable_id=key,depends_on=[previous],parameters=dict(attempt=batch,sequence=spec)));run['nodes'][ident]=dict(status='queued');previous=ident
            run['plan']['nodes'].extend(additions);run['plan']=_compile(run['plan'],pid);run.update(control='resume',status='awaiting_host')
            def change(doc):
                doc['sequence_sources']=sources;doc['requested_delivery']='title_animation';doc['pause_requested']=False
                doc['delivery_scope']=dict(media='title_animation',finding=value['finding'],profiles=profiles)
                for entry in profiles:doc.setdefault('sequence_progress',{})[entry['id']]=dict(stage='queued',completed=0,total=entry['frames'])
                for entry in profiles:
                    old=doc.setdefault('selected_deliveries',{}).pop(entry['id'],None)
                    if old:doc.setdefault('delivery_selection_history',[]).append(old)
                doc.pop('selected_delivery',None)
            app.store.change(pid,change)
            run['events'].append(dict(kind='sequence_continuation',at=time.time(),request_id=value['request_id'],digest=digest(value),deliverable_ids=[v['id'] for v in profiles],finding=value['finding']))
            save(app,run,preserve_control=False)
    return advance(app,pid)

def compress(app,run,node,item,project,parent):
    from workflow_composition import _create_external
    from external_steps import operate
    from title_scene_delivery import package
    from title_compact_runtime import export
    from title_animation import sha
    from creative_quality import verify_files
    verify_files(parent['files']);seq=parent['tool_receipt']['sequence'];lookup={f['sha256']:f['file'] for f in parent['files']}
    row=_create_external(app,run,node,item,project);claim=operate(app.store,project['id'],'claim',row['id'],owner='native-lossless',scene_id=row['id'],session_id=run['id'])
    folder=app.root/'workflow-results'/run['id']/node['id'];resume_from=None
    checkpoint=folder.with_name(folder.name+'.prepared.json')
    binding=digest([project['id'],run['id'],row['id'],parent['candidate_id'],seq,item['display_size']])
    prepared=row.get('prepared_sequence_return')
    if prepared:
        if claim.get('reconciliation',{}).get('execution_state')!='checkpoint':
            raise ValueError('完整序列包已生成，须核对实际检查点后恢复归档。')
        if checkpoint.is_symlink() or not checkpoint.is_file() or sha(checkpoint)!=prepared['sha256']:
            raise ValueError('完整序列回执检查点缺失或已变化。')
        saved=json.loads(checkpoint.read_text('utf8'))
        if saved['binding']!=binding:
            raise ValueError('完整序列回执与当前输入、候选或交付规格不符。')
        # submit verifies and stages every actual file against its recorded SHA.
        return operate(app.store,project['id'],'submit',row['id'],claim_token=claim['claim_token'],
                       files=saved['files'],tool_receipt=saved['receipt'])
    if folder.exists():
        evidence=claim.get('reconciliation',{})
        if evidence.get('execution_state') not in ('checkpoint','not_started'):raise ValueError('原动画压缩已有部分文件，须核对检查点后显式恢复。')
        resume_from=folder;folder=folder/('recovered-'+digest(evidence)[:16])
    spec=dict(frames=seq['frames'],fps=seq['fps'],loop=True,trim=False,padding=16,flames=False)
    source_files=[]
    for asset in seq.get('source_assets',[]):
        name=asset.get('name','') if isinstance(asset,dict) else ''
        reserved={'animation.json','atlas.json','atlas.png','preview.webp','preview.png','preview.html','base-locked.png','source-provenance.json','technical-validation.json','title-sequence-complete.zip','称号动画.zip','精灵图集-运行时.zip'}
        if not isinstance(asset,dict) or set(asset)!={'name','sha256'} or not isinstance(name,str) or not name or Path(name).name!=name or '/' in name or '\\' in name or ':' in name or name.casefold() in reserved or name.casefold().startswith('frame-') or asset['sha256'] not in lookup:raise ValueError('序列制作源资产必须是已回写、哈希绑定的独立本地文件。')
        source_files.append((asset['name'],lookup[asset['sha256']]))
    if len(source_files)>8 or len({n.casefold() for n,p in source_files})!=len(source_files):raise ValueError('序列源资产数量或名称无效。')
    result=package([lookup[h] for h in seq['frame_sha256']],folder,spec,source_sha256=seq['base_sha256'],base_source=parent['files'][0]['file'],provenance=dict(seq,scope='actual source-bound title frames; rendering method and model receipts are recorded per execution'),source_files=source_files,renderer=seq.get('renderer','source-bound-premium-2'),resume_from=resume_from,auxiliary_archive=False)
    small=export(folder,tuple(item['display_size']));compact=Path(small['folder']);native=json.loads((folder/'animation.json').read_text('utf8'));runtime=json.loads((compact/'animation.json').read_text('utf8'))
    # The one selected handoff must contain both native and real game-size PNG
    # sequences. The atlas-only runtime ZIP remains an additional engine option.
    import zipfile
    archive=folder/'title-sequence-complete.zip'
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for prefix,base in (('native',folder),('display-'+str(item['display_size'][0])+'x'+str(item['display_size'][1]),compact)):
            for path in sorted(base.iterdir()):
                if path.is_file() and (path.suffix!='.zip' or path.name in {n for n,p in source_files}):z.write(path,prefix+'/'+path.name)
        z.writestr('README.txt',f"{seq['frames']} RGBA PNG frames at {seq['fps']} FPS; seamless loop.\nNative: {native['canvas']}; game display: {item['display_size']}.\nBoth directories include every PNG frame, atlas JSON/PNG, manifests and real playback previews.\nNo human acceptance is implied.\n")
    paths=[folder/'base-locked.png',compact/runtime['frames'][0]['file'],folder/'preview.webp',folder/'preview.png',folder/'atlas.png',folder/'atlas.json',folder/'animation.json',archive,Path(small['archive']),compact/'preview.webp']
    from title_atlas import artifacts
    paths += [folder/name for name in artifacts(folder) if name not in ('atlas.png','atlas.json')]
    paths += [folder/f['file'] for f in native['frames']]+[compact/f['file'] for f in runtime['frames']]
    files=[dict(path=str(p.resolve()),sha256=sha(p),format=p.suffix[1:]) for p in paths]
    metadata=dict(seq,native_frame_sha256=[f['sha256'] for f in native['frames']],display_frame_sha256=[f['sha256'] for f in runtime['frames']],durations=[f['duration_ms'] for f in native['frames']],preview_sha256=sha(folder/'preview.webp'),display_preview_sha256=sha(compact/'preview.webp'),archive_sha256=sha(archive),runtime_archive_sha256=sha(small['archive']),native_folder=str(folder),compact_folder=str(compact),canvas=native['canvas'],display_size=item['display_size'],archive_layout='native-and-display-v1')
    receipt=dict(application='title_scene_delivery.package + title_compact_runtime.export',version='existing-native-sequence-pipeline',implementation_sha256=sha(code_asset('title_scene_delivery.py')),operation_id=row['id'],sequence=metadata,compression_proofs=list(native['compression']['files'].values()),technical=result['technical'],compact_technical=small['technical'])
    metadata['review_playback']='native-and-display-v1'
    pending=checkpoint.with_suffix('.tmp')
    try:
        pending.write_text(json.dumps(dict(binding=binding,files=files,receipt=receipt),ensure_ascii=False),encoding='utf8')
        pending.replace(checkpoint)
    finally:
        pending.unlink(missing_ok=True)
    pointer=dict(path=str(checkpoint.resolve()),sha256=sha(checkpoint))
    app.store.change(project['id'],lambda doc:doc['external_steps'][row['id']].update(prepared_sequence_return=pointer))
    return operate(app.store,project['id'],'submit',row['id'],claim_token=claim['claim_token'],files=files,tool_receipt=receipt)

def verify(parent,row):
    from creative_quality import verify_files
    from compression_pipeline import rgba
    from title_animation import inspect
    verify_files(parent['files']);verify_files(row['files']);before=parent['tool_receipt']['sequence'];after=row['tool_receipt']['sequence']
    raw={f['sha256']:f for f in parent['files']};encoded={f['sha256']:f for f in row['files']}
    if len(before['frame_sha256'])!=after['frames'] or len(after['native_frame_sha256'])!=after['frames']:raise ValueError('动画逐帧数量不符。')
    for a,b in zip(before['frame_sha256'],after['native_frame_sha256']):
        original=Path(raw[a]['file']).read_bytes();result=Path(encoded[b]['file']).read_bytes()
        if len(result)>len(original) or rgba(original)!=rgba(result):raise ValueError('动画压缩改变逐帧像素或增大。')
    for folder in (after['native_folder'],after['compact_folder']):inspect(folder)
    import zipfile
    archive=encoded[after['archive_sha256']]['file']
    with zipfile.ZipFile(archive) as z:
        if z.testzip():raise ValueError('交付包CRC不符。')
        groups=[('native/' if after.get('archive_layout')=='native-and-display-v1' else '',after['native_frame_sha256'])]
        if after.get('archive_layout')=='native-and-display-v1':groups.append(('display-'+str(after['display_size'][0])+'x'+str(after['display_size'][1])+'/',after['display_frame_sha256']))
        for prefix,hashes in groups:
            for i,h in enumerate(hashes):
                if hashlib.sha256(z.read(prefix+f'frame-{i:04}.png')).hexdigest()!=h:raise ValueError('交付包不含实际审查逐帧。')
        for asset in after.get('source_assets',[]):
            if hashlib.sha256(z.read('native/'+asset['name'])).hexdigest()!=asset['sha256']:raise ValueError('交付包缺少实际关键帧制作源资产。')
    return True
