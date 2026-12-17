"""A composed finishing workflow: bound diagnosis, real edit, independent criteria.

Visual findings remain host-Agent judgments, never an automatic AI-image detector.
"""
import copy,json,time,sqlite3
from contextlib import closing
from pathlib import Path
from task_contracts import digest

DOMAINS={
    'structure':'结构连接、体量与前后遮挡',
    'materials':'不同材质的反光、纹理和工艺',
    'lighting_edges':'光源、边缘、高光与锐化痕迹',
    'typography':'题字骨架、节奏与可读性；无文字时明确不适用',
    'reference_preservation':'主体、风格和已满足内容的保留',
}


def preflight(store,pid,project,item):
    """Bind preventive decisions to actual inputs before any image request."""
    from creative_quality import verify_files
    selected = [dict(file=str(store.file(pid,r['file'])),sha256=r['sha256'],role=r.get('role'))
                for r in project.get('attachments',[]) if r['sha256'] in item['reference_sha256']]
    verify_files(selected)
    design = project['workflow_context']['design_plan']
    methods = set(item['methods'])
    checks = [
        '确定主次和边缘软硬，暗部、远景和透明过渡少画高频碎线与噪点。',
        '先划分大色面与构件，再定纹理密度。纹理依附木板接缝、布料褶皱、金属嵌件等真实结构，顺透视和受光方向。大轮廓用低对比色面概括，细纹集中在少数焦点，避免无规则网状碎纹和满幅机械锐化。'
    ]
    if 'structural_design' in methods or any(r['role']=='identity' for r in selected):
        checks.append('先对照身份参考锁定比例、连接、轮廓和遮挡。人物确认承重及可见手指的握持和关节。')
    if 'material_refinement' in methods:
        checks.append('材质靠体块、粗糙度和有方向的反光区分，减少全图一致的描边与伪纹理。')
    if project.get('api_plugin',{}).get('kind') == 'posters':
        checks.append('漫反射、反光和细节跟随实际材质。湿石保留块面和接缝，水光沿光源与透视成带。钢甲和剑身保留大面、刃线及机械接缝。皮革看折痕和缝线，布看受力褶皱，木纹跟随木板方向。远景用轮廓、雾和大色阶分层。仅应用画面已有材质，原尺寸复查结构、局部边缘与高光。')
    if 'lettering_design' in methods or project['workflow_context'].get('kind')=='posters':
        checks.append('先规划准确题字和实际尺寸的可读空间，图中真实界面保留可独立合成的区域。')
    if any(word in project['requirement'] + item['name'] for word in ('船','航海','帆舰')):
        checks.append('船体首先画出连贯船壳和沿曲面的宽木板。舷窗和栏杆依透视排列，金饰限一两件且有明确安装边界。船头木板、栏杆、金饰及浪花各自成形。')
    if item.get('sequence'):
        checks.append('先锁定动作主姿态、接触位置、遮挡和可用透明安全边，供后续逐帧核查。')
    return dict(schema=1,checks=checks,design_sha256=digest(design),reference_roles=selected,
                canvas=item['canvas'],display_size=item['display_size'],feedback=item['feedback'])


def preflight_prompt(record):
    checks='\n'.join('- '+entry for entry in record['checks'])
    return ('\n本款生图前去 AI 预检：\n'+checks
            +f"\n目标画布 {record['canvas']}，展示 {record['display_size']}。"
            +' 有定向反馈时按本款反馈落实。')


def prepare_edit_input(store,pid,row,parent):
    """Add transparent working space; preserve every source RGBA pixel exactly."""
    import hashlib,io
    from PIL import Image
    from creative_quality import verify_files
    verify_files(parent['files']);source=parent['files'][0]
    with Image.open(source['file']) as original:
        original=original.convert('RGBA');w,h=original.size
        if row.get('target_profile', {}).get('full_bleed') and original.getchannel('A').getextrema() == (255, 255):
            return dict(file=source['file'],sha256=source['sha256'],role='edit_target',id=parent['candidate_id'],
                        transform=dict(operation='identity',source_sha256=source['sha256'],source_size=[w,h],
                                       offset=[0,0],size=[w,h],source_pixels_unchanged=True))
        if w*h>30_000_000:raise ValueError('编辑底图过大。')
        px=max(8,round(w*.08));py=max(8,round(h*.12))
        canvas=Image.new('RGBA',(w+px*2,h+py*2));canvas.paste(original,(px,py))
        out=io.BytesIO();canvas.save(out,'PNG');data=out.getvalue()
    sha=hashlib.sha256(data).hexdigest();path=store.directory(pid)/'external'/'inputs'/(sha+'.png');path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest()!=sha:raise ValueError('编辑工作副本已变化。')
    return dict(file=str(path),sha256=sha,role='edit_target',id=parent['candidate_id'],
                transform=dict(operation='transparent_padding',source_sha256=source['sha256'],source_size=[w,h],offset=[px,py],size=list(canvas.size),source_pixels_unchanged=True))


def diagnose(app,pid,value):
    from workflow_composition import _load, advance
    from workflow_engine import save
    from creative_quality import verify_files
    if not isinstance(value,dict) or set(value)-{'step_id','parent_candidate_id','observations','regions','verdict'} or not {'step_id','parent_candidate_id','observations'}<=set(value):
        raise ValueError('去AI诊断须提供step_id、parent_candidate_id及逐项observations。')
    from workflow_composition import execution_lock
    from task_contracts import input_binding
    with app.lock,execution_lock(app,pid):
        run=_load(app,pid);p=app.store.get(pid)
        if run and (run['input_digest']!=digest(input_binding(p)) or run.get('control')!='resume'):raise ValueError('诊断须绑定当前可执行需求。')
        step=p.get('external_steps',{}).get(value['step_id'],{})
        target=step.get('target_profile',{})
        if not run or not target.get('mandatory_artifact_refinement') or target.get('workflow_binding',{}).get('run_id')!=run['id']:
            raise ValueError('诊断不属于当前必经去AI工序。')
        if step.get('status') not in ('queued','claimed'):raise ValueError('已执行工序不能改写诊断，沿新候选返工。')
        parent=next((r for r in p['external_steps'].values() if r.get('candidate_id')==value['parent_candidate_id']),None)
        if not parent or target.get('parent_candidate_id')!=value['parent_candidate_id']:raise ValueError('诊断须绑定本工序的原父候选。')
        verify_files(parent['files'])
        verdict=value.get('verdict','needs_edit')
        if verdict not in ('needs_edit','no_defects'):
            raise ValueError('缺陷检查结论须为 needs_edit 或 no_defects。')
        contract=target.get('surface_contract')
        if verdict=='no_defects' and (step['status']!='queued' or contract or value.get('regions') is not None):
            raise ValueError('已有缺陷或已领取编辑时，须沿原工序处理。')
        if value.get('regions') is not None:
            if contract:raise ValueError('已有分区返工契约不能在诊断时覆盖；沿原缺陷逐区修复。')
            from surface_refinement import regions
            from PIL import Image
            with Image.open(parent['files'][0]['file']) as im:size=list(im.size)
            contract=dict(schema=1,id=digest([run['id'],value['step_id'],value['regions']]),source_candidate_id=parent['candidate_id'],source_file=parent['files'][0]['file'],source_sha256=parent['files'][0]['sha256'],source_size=size,regions=regions(value['regions']),finding='当前实际父候选的分区诊断')
        if verdict=='needs_edit' and target.get('require_region_diagnosis') and not contract:raise ValueError('新组合流程必须实际看图并以regions定位缺陷；不能用整体印象代替区域证据。')
        observations=value['observations']
        if not isinstance(observations,list) or {r.get('domain') for r in observations}!=set(DOMAINS) or len(observations)!=len(DOMAINS):
            raise ValueError('须分别观察结构、材质、光边、题字和参考保留。')
        for row in observations:
            if set(row)!={'domain','finding','change','preserve'} or any(not isinstance(row[k],str) or not row[k].strip() or len(row[k])>1800 for k in ('finding','change','preserve')):
                raise ValueError('诊断须写具体观察、定向修改和保留项，不能用已去AI感代替。')
        receipt=dict(parent_candidate_id=parent['candidate_id'],parent_file_sha256=parent['files'][0]['sha256'],verdict=verdict,
                     observations=copy.deepcopy(observations),at=time.time(),verification='agent_reported_visual_diagnosis_with_verified_parent')
        if contract:
            from surface_refinement import evidence
            receipt['region_contract']=contract
            receipt['region_evidence']=evidence(app.store.directory(pid),dict(step,surface_contract=contract))
            if not target.get('surface_contract'):
                app.store.change(pid,lambda doc:doc['external_steps'][value['step_id']].update(surface_contract=contract))
        receipt['sha256']=digest({k:receipt[k] for k in ('parent_candidate_id','parent_file_sha256','observations','region_contract','verdict') if k in receipt})
        node=target['workflow_binding']['node_id'];run['nodes'][node]['artifact_diagnosis']=receipt;save(app,run)
    advance(app,pid)
    return receipt


def bound_diagnosis(store,row):
    target=row.get('target_profile',{})
    if not target.get('mandatory_artifact_refinement'):return None
    binding=target['workflow_binding']
    with closing(sqlite3.connect('file:'+(store.root.parent/'workbench.sqlite3').as_posix()+'?mode=ro',uri=True)) as db:
        raw=db.execute('SELECT document FROM workflow_runs WHERE id=?',(binding['run_id'],)).fetchone()
    run=json.loads(raw[0]) if raw else {}
    receipt=run.get('nodes',{}).get(binding['node_id'],{}).get('artifact_diagnosis')
    if not receipt or receipt['parent_candidate_id']!=target.get('parent_candidate_id'):
        raise ValueError('必经去AI节点须先实际看父候选并以workflow diagnose保存逐项诊断，再准备编辑。')
    if receipt.get('verdict')=='no_defects':
        raise ValueError('首稿诊断无缺陷，已转入独立复审。')
    return copy.deepcopy(receipt)


def prompt(receipt):
    if not receipt:return ''
    text='\n当前去生成痕迹子流程的实际观察与边界：\n'+'\n'.join(
        DOMAINS[r['domain']]+'：观察='+r['finding']+'；本轮修改='+r['change']+'；必须保留='+r['preserve']
        for r in receipt['observations'])
    for r in receipt.get('region_evidence',{}).get('regions',[]):
        text+='\n缺陷区域 '+r['id']+'；原图归一化矩形='+str(r['box'])+'；问题='+r['finding']+'；实际修改='+r['change']+'；必须保留='+r['preserve']
    return text
