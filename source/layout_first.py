"""Fixed-canvas layout is the source; independently generated images fill its slots.

No model calls, silent resize, engine writes or claims of engine acceptance.
"""
import copy
import hashlib
import html
import json
import math
from pathlib import Path
import re
import shutil
import time
import uuid

STATES=('normal','hover','pressed','disabled')


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _color(value):
    if not isinstance(value,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?',value):
        raise ValueError('布局颜色须为 #RRGGBB 或 #RRGGBBAA。')
    return value.lower()


def _id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}',value):
        raise ValueError('布局节点标识须为字母开头的字母、数字、下划线或短横线。')
    return value


def _rect(value,canvas):
    if not isinstance(value,list) or len(value)!=4 or any(type(v) is not int for v in value):
        raise ValueError('布局坐标为整数 [x,y,w,h]。')
    x,y,w,h=value
    if min(x,y)<0 or min(w,h)<=0 or x+w>canvas[0] or y+h>canvas[1]:
        raise ValueError('布局节点越过原始画布。')
    return value[:]


def normalize(value):
    from production_store import asset_spec
    if not isinstance(value,dict) or set(value)-{'schema','canvas','background','nodes'} or value.get('schema',1)!=1:
        raise ValueError('layout_design 接受 schema=1、canvas、background、nodes。')
    canvas=value.get('canvas')
    if not isinstance(canvas,list) or len(canvas)!=2 or any(type(n) is not int or not 1<=n<=8192 for n in canvas) or math.prod(canvas)>40_000_000:
        raise ValueError('布局画布需要两个1～8192整数像素，最多4000万像素。')
    nodes=value.get('nodes')
    if not isinstance(nodes,list) or not 1<=len(nodes)<=256:raise ValueError('布局需要1～256个节点。')
    result=dict(schema=1,canvas=canvas[:],background=_color(value.get('background','#ffffff')),nodes=[])
    ids=set();slots={};asset_keys={}
    common={'id','kind','rect','z','state','slot_id','name','color','text','font_size','asset','asset_key','source_rect'}
    for index,node in enumerate(nodes):
        if not isinstance(node,dict) or set(node)-common:raise ValueError('布局节点含不支持的字段。')
        ident=_id(node.get('id'));kind=node.get('kind')
        if ident in ids or kind not in ('image','box','text'):raise ValueError('节点标识重复或类型无效。')
        ids.add(ident);rect=_rect(node.get('rect'),canvas);state=node.get('state','normal');z=node.get('z',index)
        if state not in STATES or type(z) is not int or not -1000<=z<=1000:raise ValueError('节点状态或层级无效。')
        name=node.get('name',(node.get('asset') or {}).get('name',ident))
        if not isinstance(name,str) or not 1<=len(name)<=80:raise ValueError('节点名称需要1～80字。')
        slot=_id(node.get('slot_id',ident));key=(slot,state)
        if key in slots:raise ValueError('同一槽位同一状态只能有一个节点。')
        for (other_slot,_),geometry in slots.items():
            if other_slot==slot and geometry!=(rect,z):raise ValueError('同槽位各状态必须保持相同尺寸、坐标和层级。')
        slots[key]=(rect,z)
        row=dict(id=ident,kind=kind,rect=rect,z=z,state=state,slot_id=slot,name=name)
        if kind=='image':
            source=node.get('asset')
            if not isinstance(source,dict) or set(source)-{'name','prompt','size','kind','transparent','requirements','reference_indexes'}:
                raise ValueError('图片节点须给出独立 asset 描述，不接收整页切图或任意路径。')
            reference_indexes=source.get('reference_indexes',[])
            if not isinstance(reference_indexes,list) or len(reference_indexes)>4 or any(type(n) is not int or not 0<=n<12 for n in reference_indexes) or len(set(reference_indexes))!=len(reference_indexes):
                raise ValueError('reference_indexes 是 reference_files 的最多4个不重复下标。')
            spec=asset_spec(dict({k:v for k,v in source.items() if k!='reference_indexes'},name=source.get('name',name),delivery_size=f'{rect[2]}x{rect[3]}',output_scope='single_asset',fit_policy='none'))
            spec.pop('reference_ids');spec['reference_indexes']=reference_indexes[:]
            source_rect=node.get('source_rect')
            generation=spec['size'];actual_target=f'{rect[2]}x{rect[3]}'
            if generation!=actual_target:
                if generation=='auto' or source_rect is None:raise ValueError('生成尺寸与槽位不同时必须给固定 size 与 source_rect；不静默缩放。')
                source_rect=_rect(source_rect,list(map(int,generation.split('x'))))
                if source_rect[2:]!=rect[2:]:raise ValueError('source_rect 必须保持槽位原生尺寸。')
                if not spec['transparent']:raise ValueError('仅透明素材可裁去明确的透明边；不裁掉不透明内容。')
                row['source_rect']=source_rect
            elif source_rect is not None:
                if source_rect!=[0,0,rect[2],rect[3]]:raise ValueError('同尺寸素材只允许完整原图。')
            asset_key=_id(node.get('asset_key',ident));row.update(asset_key=asset_key,asset=spec)
            shared=dict(spec=spec,source_rect=row.get('source_rect'))
            if asset_key in asset_keys and asset_keys[asset_key]!=shared:raise ValueError('共用素材的描述、尺寸、裁切与参考必须相同。')
            asset_keys[asset_key]=shared
        elif kind=='text':
            content=node.get('text');size=node.get('font_size',16)
            if not isinstance(content,str) or len(content)>2000 or type(size) is not int or not 8<=size<=256:raise ValueError('文字内容或字号无效。')
            row.update(text=content,font_size=size,color=_color(node.get('color','#20242c')))
        else:row['color']=_color(node.get('color','#e8edf3'))
        result['nodes'].append(row)
    # Every stateful slot has a well-defined normal fallback.
    if any((slot,'normal') not in slots for slot,_ in slots):raise ValueError('每个槽位必须有 normal 状态。')
    return result


def bind(store,pid,value):
    clean=normalize(value);fingerprint=_digest(clean)
    def apply(doc):
        previous=doc.get('layout_design')
        if previous:
            if previous['digest']==fingerprint:return
            raise ValueError('布局已冻结；不能把原素材静默绑定另一份布局。')
        if doc['assets'] or doc['runs'] or doc['design_versions'] or store.execution_lease(pid):raise ValueError('布局须在制作前绑定。')
        refs=doc['attachments'];assets={}
        for node in clean['nodes']:
            if node['kind']!='image':continue
            key=node['asset_key']
            if key not in assets:
                spec=copy.deepcopy(node['asset']);indexes=spec.pop('reference_indexes')
                if any(i>=len(refs) for i in indexes):raise ValueError('素材参考下标不属于本次输入。')
                spec['reference_ids']=[refs[i]['id'] for i in indexes]
                if node.get('source_rect'):
                    sx,sy,sw,sh=node['source_rect']
                    spec['prompt']+=f'\n固定生成画布 {spec["size"]}。完整素材仅在原像素区域 [{sx},{sy},{sw},{sh}] 内绘制，保留透明安全边；该区域外所有像素 alpha=0。不能缩放主体或裁断外观，不绘制其它布局内容。'
                    if len(spec['prompt'])>3200:raise ValueError('独立素材描述加上原生选区约束后超过3200字。')
                aid=uuid.uuid4().hex
                row=dict(spec,id=aid,revision=1,locked=False,state='draft',current_version=None,versions=[],
                         layout_slot=dict(contract_digest=fingerprint,node_id=node['id'],target_size=node['rect'][2:],source_rect=node.get('source_rect')))
                doc['assets'].append(row);assets[key]=aid
            node['asset_id']=assets[key]
        doc['layout_design']=dict(clean,digest=fingerprint,bound_at=time.time())
        doc['settings'].update(design_only=False,make_design=False,pause_after_design=False,
            expected_asset_count=len(assets) or None,design_size='x'.join(map(str,clean['canvas'])),search_enabled=False,auto_tools=False)
        doc['input_revision']+=1
        store.event(doc,'已冻结布局、原坐标与独立素材清单；终稿按原布局拼装，不生成整页后反切。')
    return store.change(pid,apply)


def _current(store,project,asset):
    from PIL import Image
    version=next((v for v in asset['versions'] if v['id']==asset.get('current_version')),None)
    if not version or version.get('stale') or version.get('demo'):return version,None,'waiting'
    path=store.file(project['id'],version['file'])
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=version.get('sha256'):return version,None,'fingerprint_mismatch'
    with Image.open(path) as im:
        if list(im.size)!=asset['layout_slot']['target_size']:return version,None,'size_mismatch'
        im.load();alpha=im.convert('RGBA').getchannel('A').getextrema()
        if asset['transparent'] and (alpha[0]==255 or alpha[1]==0):return version,None,'alpha_missing'
    return version,path,'ready'


def snapshot(store,project):
    layout=project.get('layout_design')
    if not layout:return None
    result=copy.deepcopy(layout);assets={a['id']:a for a in project['assets']};ready=0;needed=0
    for node in result['nodes']:
        if node['kind']!='image':node['status']='local';continue
        needed+=1;asset=assets.get(node['asset_id'])
        if asset is None:node['status']='mapping_missing';continue
        version,path,status=_current(store,project,asset)
        node['status']=status;node['asset_state']=asset['state'];node['version_id']=version['id'] if version else None
        active=next((r for r in reversed(project['runs']) if r.get('asset_id')==asset['id'] and r['status'] in ('running','uncertain') and not r.get('resolved')),None)
        if active:node['status']='uncertain' if active['status']=='uncertain' else 'reviewing' if active['stage'] in ('review','reviewing','visual_review') else 'generating'
        node['sha256']=version.get('sha256') if version else None
        node['geometry_ready']=path is not None;ready+=int(path is not None)
        node['review_status']='not_reviewed'
        if path is not None:
            try:
                from delivery_validation import inspect_asset
                inspected=inspect_asset(store,project,asset)
                node['technical_status']=inspected['technical_status'];node['review_status']=inspected['visual']['status']
            except (ValueError,OSError,KeyError,TypeError):node['review_status']='unknown'
    result.update(ready_slots=ready,image_slots=needed,geometry_complete=ready==needed,
        engine_acceptance=False,font_metrics_verified=False,render_contract='fixed_canvas',
        source_of_truth='layout_and_independent_assets')
    return result


def _materialize(store,pid,aid):
    """Explicit crop only when every discarded pixel is already transparent."""
    from PIL import Image
    project=store.get(pid);asset=store.asset(project,aid);binding=asset.get('layout_slot',{})
    rect=binding.get('source_rect');version=next((v for v in asset['versions'] if v['id']==asset.get('current_version')),None)
    if not rect or not version or version.get('source')=='layout_transparent_crop':return
    path=store.file(pid,version['file'])
    if hashlib.sha256(path.read_bytes()).hexdigest()!=version.get('sha256'):raise ValueError('布局素材原返指纹改变。')
    with Image.open(path) as image:
        image=image.convert('RGBA')
        expected=tuple(map(int,asset['generation_size'].split('x')))
        if image.size!=expected:raise ValueError('原返生成尺寸不符，未裁切或缩放。')
        x,y,w,h=rect;alpha=image.getchannel('A');outside=alpha.copy();outside.paste(0,(x,y,x+w,y+h))
        if outside.getbbox() is not None:raise ValueError('指定裁切区外存在非透明内容；可能被截断，保留原返而不裁切。')
        crop=image.crop((x,y,x+w,y+h))
    ident=uuid.uuid4().hex;relative='layout-materials/'+ident+'.png';target=store.file(pid,relative);target.parent.mkdir(exist_ok=True)
    crop.save(target)
    result=dict(copy.deepcopy(version),id=ident,file=relative,thumbnail=relative,pixel_size=[w,h],source='layout_transparent_crop',
        parent_version=version['id'],at=time.time(),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),visual_reviews=[],
        previous_visual_reviews=version.get('visual_reviews',[]),review_pending=True,
        layout_crop=dict(source_rect=rect,discarded_pixels='alpha_zero',resized=False))
    def apply(doc):
        row=store.asset(doc,aid)
        if row['current_version']!=version['id']:raise ValueError('素材版本已改变，未替换新版本。')
        row['versions'].append(result);row['current_version']=ident
        store.event(doc,'按明确原生选区移除纯透明边；保留原返，未缩放或颜色抠图。')
    store.change(pid,apply)


def materialize(store,pid,aid):
    try:
        _materialize(store,pid,aid)
        project=store.get(pid);asset=store.asset(project,aid)
        _,path,status=_current(store,project,asset)
        issues=[] if path else [status]
    except (ValueError,OSError,KeyError) as exc:
        path=None;issues=[str(exc)]
    if not path:
        def mark(doc):
            row=store.asset(doc,aid);row['state']='issue'
            row['layout_issue_revision']=row['revision'];row['layout_issue_version_id']=row.get('current_version')
        store.change(pid,mark)
    return dict(status='satisfied' if path else 'not_satisfied',issues=issues,model_calls=0)


def _document(layout,files,blueprint=False,state='normal'):
    nodes=[];by_slot={}
    for row in layout['nodes']:by_slot.setdefault(row['slot_id'],{})[row['state']]=row
    chosen=[states.get(state,states['normal']) for states in by_slot.values()]
    for row in sorted(chosen,key=lambda n:n['z']):
        x,y,w,h=row['rect'];style=f'left:{x}px;top:{y}px;width:{w}px;height:{h}px;z-index:{row["z"]}'
        title=html.escape(f'{row["name"]} · {x},{y} · {w}×{h}',quote=True)
        if blueprint:content=f'<span>{title}</span>';style+=';border:1px dashed #718196;background:#eaf0f8;color:#263448;font:12px sans-serif'
        elif row['kind']=='image':
            name=files.get(row['id'])
            content=f'<img alt="{title}" src="{html.escape(name,quote=True)}" width="{w}" height="{h}">' if name else f'<span>{title} · 未就绪</span>'
        elif row['kind']=='text':content=html.escape(row['text']);style+=f';font:{row["font_size"]}px sans-serif;color:{row["color"]};white-space:pre-wrap;overflow:hidden'
        else:content='';style+=';background:'+row['color']
        nodes.append(f'<div style="position:absolute;box-sizing:border-box;{style}" title="{title}">{content}</div>')
    w,h=layout['canvas']
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src \'self\'"><title>映造布局 · '+('线框' if blueprint else '素材拼装预览')+'</title><body style="margin:0"><main style="position:relative;width:'+str(w)+'px;height:'+str(h)+'px;background:'+layout['background']+'">'+''.join(nodes)+'</main></body></html>'


def _raster(layout,files,folder,state='normal'):
    from PIL import Image,ImageDraw,ImageFont
    font_path=next((p for p in [Path('C:/Windows/Fonts/msyh.ttc'),Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')] if p.is_file()),None)
    image=Image.new('RGBA',tuple(layout['canvas']),layout['background']);by_slot={}
    for row in layout['nodes']:by_slot.setdefault(row['slot_id'],{})[row['state']]=row
    for row in sorted([states.get(state,states['normal']) for states in by_slot.values()],key=lambda n:n['z']):
        x,y,w,h=row['rect'];layer=Image.new('RGBA',(w,h),(0,0,0,0))
        if row['kind']=='image' and row['id'] in files:
            with Image.open(folder/files[row['id']]) as source:layer=source.convert('RGBA')
        elif row['kind']=='box':layer=Image.new('RGBA',(w,h),row['color'])
        elif row['kind']=='text':
            font=ImageFont.truetype(str(font_path),row['font_size']) if font_path else ImageFont.load_default()
            ImageDraw.Draw(layer).multiline_text((0,0),row['text'],fill=row['color'],font=font,spacing=0)
        else:
            draw=ImageDraw.Draw(layer);draw.rectangle((0,0,w-1,h-1),fill='#e8eff8',outline='#7792b1')
        image.alpha_composite(layer,(x,y))
    name='composite.png' if state=='normal' else 'composite-'+state+'.png';image.save(folder/name)
    return dict(font_file=font_path.name if font_path else 'Pillow default',font_sha256=hashlib.sha256(font_path.read_bytes()).hexdigest() if font_path else None,
        font_embedded=False,text_rendering='Pillow; browser and engine metrics require separate validation')


def export(store,pid):
    project=store.get(pid);layout=snapshot(store,project)
    if not layout:raise ValueError('任务未绑定布局。')
    fingerprint=_digest(layout);folder=store.directory(pid)/'layout-exports'/fingerprint
    if folder.exists():
        manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        for row in manifest['files']:
            if hashlib.sha256((folder/row['file']).read_bytes()).hexdigest()!=row['sha256']:raise ValueError('原布局交付包已改变，不覆盖。')
        return dict(directory=str(folder),manifest=str(folder/'manifest.json'),idempotent=True,geometry_complete=layout['geometry_complete'],engine_acceptance=False,model_calls=0)
    folder.mkdir(parents=True);(folder/'materials').mkdir();files={}
    for node in layout['nodes']:
        if node['kind']!='image' or not node.get('geometry_ready'):continue
        asset=store.asset(project,node['asset_id']);_,path,_=_current(store,project,asset)
        name='materials/'+node['asset_id']+'-'+node['version_id']+'.png';dest=folder/name
        if not dest.exists():shutil.copy2(path,dest)
        files[node['id']]=name
    (folder/'layout.json').write_text(json.dumps(layout,ensure_ascii=False,indent=2),encoding='utf-8')
    (folder/'blueprint.html').write_text(_document(layout,files,True),encoding='utf-8')
    font=None
    for state in STATES:
        (folder/('preview.html' if state=='normal' else 'preview-'+state+'.html')).write_text(_document(layout,files,state=state),encoding='utf-8')
        font=_raster(layout,files,folder,state)
    manifest=dict(schema=1,project_id=pid,layout_digest=layout['digest'],snapshot_digest=fingerprint,
        canvas=layout['canvas'],geometry_complete=layout['geometry_complete'],engine_acceptance=False,font_metrics_verified=False,
        delivery='fixed_canvas_html_png_and_independent_assets',model_calls=0,font=font,files=[])
    for path in sorted(folder.rglob('*')):
        if path.is_file():manifest['files'].append(dict(file=path.relative_to(folder).as_posix(),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return dict(directory=str(folder),manifest=str(folder/'manifest.json'),idempotent=False,geometry_complete=layout['geometry_complete'],engine_acceptance=False,model_calls=0)
