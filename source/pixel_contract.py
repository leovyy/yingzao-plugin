"""Deterministic image edits/checks. RGB transforms never change original alpha."""
import hashlib,io,math
from PIL import Image,ImageChops
from region_edit import png_image,validate_selection


def contract(value):
    if not isinstance(value,dict) or set(value)-{'operation','selection','color','factor'}:
        raise ValueError('像素处理契约字段无效。')
    op=value.get('operation')
    if op not in ('recolor','grayscale','darken'):raise ValueError('仅支持明确的换色、灰阶和压暗；内容绘制请使用图片模型。')
    if not isinstance(value.get('selection'),dict):raise ValueError('必须明确原图像素选区。')
    result={'operation':op,'selection':value['selection']}
    if op=='recolor':
        color=value.get('color')
        if not isinstance(color,list) or len(color)!=3 or any(type(x)!=int or not 0<=x<=255 for x in color):raise ValueError('换色需要三个0～255整数。')
        result['color']=color
    if op=='darken':
        factor=value.get('factor')
        if type(factor) not in (int,float) or not math.isfinite(factor) or not 0<=factor<=1:raise ValueError('压暗系数须为0～1。')
        result['factor']=factor
    return result


def transform(data,value):
    spec=contract(value);original=png_image(data);selection=validate_selection(spec['selection'],original.size)
    image=original.copy();box=tuple(selection['box']);part=image.crop(box)
    pixels=[]
    for r,g,b,a in part.getdata():
        if a:
            if spec['operation']=='recolor':r,g,b=spec['color']
            elif spec['operation']=='grayscale':r=g=b=(299*r+587*g+114*b+500)//1000
            else:r,g,b=(round(v*spec['factor']) for v in (r,g,b))
        pixels.append((r,g,b,a))
    part.putdata(pixels);image.paste(part,box[:2]);out=io.BytesIO();image.save(out,'PNG');result=out.getvalue()
    proof=verify(data,result,spec)
    if not all(r['status']=='satisfied' for r in proof):raise ValueError('本地像素处理自证失败，未发布新版本。')
    return result,dict(source_sha256=hashlib.sha256(data).hexdigest(),contract=spec,checks=proof,model_calls=0)


def verify(before_data,after_data,value):
    spec=contract(value);before=png_image(before_data);after=png_image(after_data)
    checks=[]
    def check(key,ok):checks.append(dict(check_id=key,status='satisfied' if ok else 'not_satisfied',message='' if ok else '像素约束未满足：'+key,overridable=False))
    check('pixel_canvas',before.size==after.size)
    if before.size!=after.size:return checks
    box=tuple(validate_selection(spec['selection'],before.size)['box'])
    restored=after.copy();restored.paste(before.crop(box),box[:2])
    check('pixel_outside',restored.tobytes()==before.tobytes())
    check('pixel_alpha',before.getchannel('A').tobytes()==after.getchannel('A').tobytes())
    check('pixel_transparent_rgb',all(p==q for p,q in zip(before.getdata(),after.getdata()) if p[3]==0))
    expected=[]
    for r,g,b,a in before.crop(box).getdata():
        if a:
            if spec['operation']=='recolor':r,g,b=spec['color']
            elif spec['operation']=='grayscale':r=g=b=(299*r+587*g+114*b+500)//1000
            else:r,g,b=(round(v*spec['factor']) for v in (r,g,b))
        expected.append((r,g,b,a))
    check('pixel_exact_transform',expected==list(after.crop(box).getdata()))
    return checks


def white_region(data,box):
    image=png_image(data);validate_selection({'box':box,'size':list(image.size)},image.size)
    return all(pixel==(255,255,255,255) for pixel in image.crop(tuple(box)).getdata())


def checks_contract(value,size):
    if not isinstance(value,dict) or not value or set(value)-{'white_boxes','black_boxes','grayscale_boxes','source_version_id','preserve_alpha','unchanged_boxes'}:raise ValueError('像素检查契约字段无效。')
    result={}
    for key in ('white_boxes','black_boxes','grayscale_boxes','unchanged_boxes'):
        boxes=value.get(key,[])
        if not isinstance(boxes,list) or len(boxes)>64:raise ValueError('像素检查选区无效。')
        for box in boxes:
            if (not isinstance(box,list) or len(box)!=4 or any(type(v)!=int for v in box)
                    or not (0<=box[0]<box[2]<=size[0] and 0<=box[1]<box[3]<=size[1])):raise ValueError('像素检查范围须为原图内非空整数区域。')
        result[key]=boxes
    if 'preserve_alpha' in value and type(value['preserve_alpha']) is not bool:raise ValueError('preserve_alpha须为布尔值。')
    result['preserve_alpha']=value.get('preserve_alpha',False)
    source=value.get('source_version_id')
    if result['preserve_alpha'] or result['unchanged_boxes']:
        if not isinstance(source,str) or not source:raise ValueError('保留alpha或区域像素必须绑定原版本。')
        result['source_version_id']=source
    if not any(result[k] for k in ('white_boxes','black_boxes','grayscale_boxes','unchanged_boxes','preserve_alpha')):raise ValueError('至少声明一项可检查要求。')
    return result


def delivery_checks(store,project,asset,data):
    if not asset.get('pixel_checks'):return []
    from delivery_validation import _check
    image=png_image(data);spec=checks_contract(asset['pixel_checks'],image.size);checks=[]
    for index,box in enumerate(spec['white_boxes']):
        ok=all(p==(255,255,255,255) for p in image.crop(tuple(box)).getdata())
        checks.append(_check('white_box_'+str(index),ok,'不透明纯白',ok,'指定留白区域不是逐像素纯白。'))
    for index,box in enumerate(spec['black_boxes']):
        ok=all(p==(0,0,0,255) for p in image.crop(tuple(box)).getdata())
        checks.append(_check('black_box_'+str(index),ok,'不透明纯黑',ok,'指定安全带不是逐像素纯黑或alpha不是255。'))
    for index,box in enumerate(spec['grayscale_boxes']):
        ok=all(r==g==b for r,g,b,a in image.crop(tuple(box)).getdata() if a)
        checks.append(_check('grayscale_box_'+str(index),ok,'可见像素严格灰阶',ok,'指定禁用态区域仍含彩色像素。'))
    if spec.get('source_version_id'):
        source=next((v for v in asset['versions'] if v['id']==spec['source_version_id']),None)
        if not source:raise ValueError('像素检查原版本缺失。')
        raw=store.file(project['id'],source['file']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=source['sha256']:raise ValueError('像素检查原版本指纹变化。')
        original=png_image(raw)
        checks.append(_check('pixel_check_canvas',image.size==original.size,list(original.size),list(image.size),'画布尺寸变化，无法按原坐标核对。'))
        if spec['preserve_alpha']:
            ok=image.size==original.size and image.getchannel('A').tobytes()==original.getchannel('A').tobytes()
            checks.append(_check('declared_alpha_preservation',ok,'完整alpha逐字节保持',ok,'原透明区域或轮廓alpha已变化。'))
        for index,box in enumerate(spec['unchanged_boxes']):
            ok=image.size==original.size and image.crop(tuple(box)).tobytes()==original.crop(tuple(box)).tobytes()
            checks.append(_check('protected_box_'+str(index),ok,'原区域RGBA逐字节保持',ok,'保护区域像素或位置变化。'))
    return checks


def review_crops(data,asset,slots):
    """Native-pixel inspection views, never resized or treated as new sources."""
    if slots<1:return []
    boxes=[]
    region=asset.get('region_edit',{}).get('selection',{}).get('box')
    if region:boxes.append(region)
    for key in ('grayscale_boxes','white_boxes','unchanged_boxes'):boxes.extend(asset.get('pixel_checks',{}).get(key,[]))
    image=png_image(data);views=[];seen=set()
    for box in boxes:
        if tuple(box) in seen:continue
        seen.add(tuple(box))
        checks_contract(dict(white_boxes=[box]),image.size)
        out=io.BytesIO();image.crop(tuple(box)).save(out,'PNG')
        views.append(dict(box=box,data=out.getvalue(),sha256=hashlib.sha256(out.getvalue()).hexdigest(),scale=1))
        if len(views)>=slots:break
    return views


def apply(store,pid,aid,value,operation_id):
    """Persist through the production version ledger; never overwrites a source."""
    from project_region_edit import _idle
    project=store.get(pid);asset=store.asset(project,aid);_idle(store,project,asset)
    spec=contract(value)
    key=hashlib.sha256(str(operation_id).encode()).hexdigest()
    fingerprint=hashlib.sha256(__import__('json').dumps(spec,sort_keys=True).encode()).hexdigest()
    prior=next((v for v in asset['versions'] if v.get('local_operation_id')==operation_id),None)
    if prior:
        if prior.get('local_contract_sha256')!=fingerprint:raise ValueError('操作编号已绑定另一像素处理契约。')
        if hashlib.sha256(store.file(pid,prior['file']).read_bytes()).hexdigest()!=prior['sha256']:raise ValueError('本地处理产物指纹已变化。')
        return dict(version_id=prior['id'],model_calls=0,reused=True)
    version=next((v for v in asset['versions'] if v['id']==asset.get('current_version')),None)
    if not version or version.get('demo') or version.get('stale'):raise ValueError('需要当前真实PNG版本。')
    source=store.file(pid,version['file']).read_bytes()
    if hashlib.sha256(source).hexdigest()!=version.get('sha256'):raise ValueError('原件指纹变化。')
    data,proof=transform(source,spec)
    rid=store.start(pid,'local_pixel_edit',aid,input_revision=project['input_revision'],asset_revision=asset['revision'])
    relative='local-edits/'+key+'.png';path=store.file(pid,relative)
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        if path.exists() and path.read_bytes()!=data:raise ValueError('同一操作的文件已存在且不同。')
        path.write_bytes(data)
        store.finish(pid,rid,version=dict(file=relative,sha256=hashlib.sha256(data).hexdigest(),pixel_size=list(png_image(data).size),demo=False,
            parent_version=version['id'],local_operation_id=operation_id,local_contract_sha256=fingerprint,
            local_pixel_proof=proof,source_file=version['file'],provenance={'backend':'local_pixels','model':None,'tool':'pixel_contract.v1'}))
    except Exception as exc:
        if next(r for r in store.get(pid)['runs'] if r['id']==rid)['status']=='running':store.finish(pid,rid,error=str(exc))
        raise
    return dict(version_id=store.asset(store.get(pid),aid)['current_version'],model_calls=0,reused=False)
