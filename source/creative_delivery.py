"""Verified image and genuine frame-sheet delivery; no synthetic motion fallback."""
import hashlib,io,json,re,time,zipfile
from pathlib import Path
from PIL import Image,ImageSequence
from compression_pipeline import optimize_png

def sha(data):return hashlib.sha256(data).hexdigest()

def check_delivery_size(actual, expected):
    if expected != 'auto' and 'x'.join(map(str,actual)) != expected:
        raise ValueError(f'作品实际尺寸为 {actual[0]}×{actual[1]}，要求 {expected}。原图已保留，请在人工检查中处理尺寸后再打包。')

def delivery_pixels(project, asset, version):
    expected = asset.get('delivery_size',project['settings'].get('design_size','auto'))
    if asset['id']=='design':
        review=version.get('human_review',{})
        difference=review.get('accepted_size_difference',{})
        accepted=review.get('status')=='accepted' and review.get('sha256')==version['sha256'] and difference.get('expected')==expected
    else:
        from delivery_validation import selected_version
        approval=asset.get('human_approval',{})
        waiver=asset.get('delivery_deviation_acceptance',{})
        from delivery_validation import contract_digest
        accepted=(selected_version(asset)['id']==version['id'] and waiver.get('actor')=='human'
                  and waiver.get('artifact_sha256')==version['sha256']
                  and waiver.get('version_id')==version['id'] and waiver.get('contract_digest')==contract_digest(asset)
                  and 'pixel_size' in waiver.get('check_ids',[]))
    return expected, bool(accepted)

def contract(value):
    if not isinstance(value,dict) or set(value)-{'columns','rows','frames','fps','loop'}:raise ValueError('动作图集契约字段无效。')
    result=dict(columns=4,rows=2,frames=8,fps=8,loop=True);result.update(value)
    for key,maximum in (('columns',16),('rows',16),('frames',64),('fps',60)):
        if type(result[key]) is not int or not 1<=result[key]<=maximum:raise ValueError('动作参数无效：'+key)
    if result['frames']<2 or result['frames']>result['columns']*result['rows'] or type(result['loop']) is not bool:raise ValueError('动作帧数或循环设置无效。')
    return result

def sources(app,pid):
    project=app.store.get(pid)
    if any(r['status'] in ('running','uncertain') and not r.get('resolved') for r in project['runs']):raise ValueError('请先等待并核对实际返回，再制作交付包。')
    rows=[]
    for asset in project['assets']:
        version=next((v for v in asset['versions'] if v['id']==asset.get('current_version')),None)
        if not version:raise ValueError('尚缺少作品：'+asset['name'])
        rows.append((asset,version))
    if not rows:
        version=next((v for v in project['design_versions'] if v['id']==project.get('design_version')),None)
        if version:
            review=version.get('human_review',{})
            locked=review.get('status')=='accepted' and review.get('sha256')==version.get('sha256')
            rows=[(dict(id='design',name=project['title'],locked=locked),version)]
    if not rows:raise ValueError('还没有真实作品，不能把需求或占位图导出为结果。')
    result=[]
    for asset,version in rows:
        from frozen_asset_source import verify
        verify(app.store,project,asset)
        path=app.store.file(pid,version['file']);data=path.read_bytes()
        if version.get('demo') or not version.get('sha256') or sha(data)!=version['sha256']:raise ValueError('作品不是有效真实原返或文件已变化。')
        with Image.open(io.BytesIO(data)) as image:
            if image.format!='PNG' or getattr(image,'n_frames',1)!=1 or image.width*image.height>40_000_000:raise ValueError('作品需要单帧PNG，不能静默转换或放大。')
        result.append(dict(asset=asset,version=version,path=path,data=data))
    return project,result

def _key(project,rows,extra):
    return sha(json.dumps([project['id'],project['input_revision'],[(r['asset']['id'],r['version']['id'],sha(r['data']),r['asset'].get('motion_sheet')) for r in rows],extra],sort_keys=True).encode())[:24]

def _unchanged(app,pid,rows):
    latest=app.store.get(pid)
    for row in rows:
        asset=row['asset'];current=latest['design_version'] if asset['id']=='design' else app.store.asset(latest,asset['id'])['current_version']
        if current!=row['version']['id'] or sha(row['path'].read_bytes())!=row['version']['sha256']:raise ValueError('作品在处理期间更新，未发布混合版本。')

def prepare_motion(app,pid):
    if app.store.get(pid)['settings'].get('title_animation'):
        from title_animation import prepare
        return prepare(app,pid)
    from creation_workflows import resolve
    project,rows=sources(app,pid)
    if resolve(project)['kind']!='animation':raise ValueError('当前不是角色动作流程。')
    key=_key(project,rows,'motion-v1')
    existing=next((p for p in project.get('motion_packages',[]) if p['key']==key),None)
    if existing:
        folder=app.source(existing['manifest']).parent
        cached=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        for entry in cached['files']:
            path=app.source(folder/entry['file'])
            if not path.is_relative_to(folder) or sha(path.read_bytes())!=entry['sha256']:raise ValueError('已保存动作文件发生变化，请核对原产物。')
        return dict(existing)
    folder=app.root/'creative-delivery'/pid/key;folder.mkdir(parents=True,exist_ok=True)
    entries=[];previews=[]
    for index,row in enumerate(rows,1):
        asset=row['asset'];spec=contract(asset.get('motion_sheet',{}))
        if not asset.get('motion_sheet'):raise ValueError('动作缺少已绑定的网格契约，不能猜测分帧。')
        with Image.open(io.BytesIO(row['data'])) as raw:image=raw.convert('RGBA')
        if image.width%spec['columns'] or image.height%spec['rows']:raise ValueError('图集尺寸不能按声明网格等分，请修正图集或网格；未缩放或猜测裁切。')
        if asset.get('transparent') and image.getchannel('A').getextrema()[0]==255:raise ValueError('动作图集没有真实透明通道，请返回透明图集；未按颜色抠背景。')
        width,height=image.width//spec['columns'],image.height//spec['rows'];frames=[];hashes=[]
        for frame in range(spec['frames']):
            x,y=frame%spec['columns']*width,frame//spec['columns']*height
            im=image.crop((x,y,x+width,y+height));frames.append(im);hashes.append(sha(im.tobytes()))
            buffer=io.BytesIO();im.save(buffer,'PNG');data,proof=optimize_png(buffer.getvalue())
            name=f'action-{index:02d}/frame-{frame:03d}.png';target=folder/name;target.parent.mkdir(exist_ok=True);target.write_bytes(data)
            entries.append(dict(file=name,sha256=sha(data),compression=proof,action=asset['name'],frame=frame))
        if len(set(hashes))<2:raise ValueError('所有帧完全相同，不能把静态图当作动作完成。')
        duration=round(1000/spec['fps']);preview=folder/f'action-{index:02d}.png'
        frames[0].save(preview,'PNG',save_all=True,append_images=frames[1:],duration=duration,loop=0 if spec['loop'] else 1,disposal=0,blend=0,compress_level=9)
        decoded=[]
        with Image.open(preview) as animation:
            for frame in ImageSequence.Iterator(animation):decoded.extend([sha(frame.convert('RGBA').tobytes())]*round(frame.info.get('duration',duration)/duration))
        if decoded!=hashes:raise ValueError('动画预览的像素或时序校验失败。')
        entries.append(dict(file=preview.name,sha256=sha(preview.read_bytes()),kind='apng_preview',compression=dict(engine='png-deflate-9',rgba_verified=True)))
        previews.append(dict(name=asset['name'],path=str(preview),frames=spec['frames'],fps=spec['fps'],pixel_size=[width,height],loop=spec['loop'],visual_review='pending'))
    _unchanged(app,pid,rows)
    manifest=dict(schema=1,project_id=pid,kind='action_frames',input_revision=project['input_revision'],files=entries,previews=previews,visual_quality_accepted=False,source_images_preserved=True)
    (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    result=dict(key=key,folder=str(folder),manifest=str(folder/'manifest.json'),input_revision=project['input_revision'],previews=previews,created_at=time.time())
    app.store.change(pid,lambda doc:doc.setdefault('motion_packages',[]).append(result));return result

def export_creation(app,pid):
    if app.store.get(pid)['settings'].get('title_animation'):
        from title_animation import prepare
        return prepare(app,pid)
    from creation_workflows import resolve
    project,rows=sources(app,pid);kind=resolve(project)['kind']
    if kind not in ('image','posters','novel','animation'):raise ValueError('游戏素材、模型和特效请使用对应的验收交付流程。')
    key=_key(project,rows,'export-v1');existing=next((p for p in project.get('creative_deliveries',[]) if p['key']==key),None)
    if existing:
        if not Path(existing['archive']).is_file() or sha(Path(existing['archive']).read_bytes())!=existing['sha256']:raise ValueError('原交付包已变化，请核对文件。')
        return existing
    folder=app.root/'creative-delivery'/pid/key;folder.mkdir(parents=True,exist_ok=True);entries=[]
    if kind=='animation':
        motion=prepare_motion(app,pid);manifest=json.loads(Path(motion['manifest']).read_text(encoding='utf-8'))
        for entry in manifest['files']:
            source=Path(motion['folder'])/entry['file'];data=source.read_bytes()
            if sha(data)!=entry['sha256']:raise ValueError('分帧文件已被修改。')
            target=folder/entry['file'];target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data);entries.append(entry)
    else:
        for index,row in enumerate(rows,1):
            expected,accepted=delivery_pixels(project,row['asset'],row['version'])
            with Image.open(io.BytesIO(row['data'])) as source:
                if not accepted:check_delivery_size(source.size,expected)
                pixels=list(source.size)
            data,proof=optimize_png(row['data']);name=f'{index:02d}-'+re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',row['asset']['name']).strip(' .')[:60]+'.png'
            (folder/name).write_bytes(data);entries.append(dict(file=name,sha256=sha(data),compression=proof,version_id=row['version']['id'],review='accepted' if row['asset'].get('locked') else 'candidate',expected_size=expected,pixel_size=pixels,accepted_size_difference=accepted))
    _unchanged(app,pid,rows)
    manifest=dict(schema=1,project_id=pid,kind=kind,input_revision=project['input_revision'],files=entries,source_images_preserved=True,story_source_sha256=project.get('story_context',{}).get('sha256'),visual_quality_accepted=all(r['asset'].get('locked') for r in rows))
    (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=folder/'作品.zip';temporary=folder/'作品.zip.tmp'
    with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as zip:
        for entry in entries:zip.write(folder/entry['file'],entry['file'])
        zip.write(folder/'manifest.json','manifest.json')
    temporary.replace(archive)
    result=dict(key=key,archive=str(archive),sha256=sha(archive.read_bytes()),input_revision=project['input_revision'],created_at=time.time(),count=len(rows),kind=kind)
    app.store.change(pid,lambda doc:doc.setdefault('creative_deliveries',[]).append(result));return result
