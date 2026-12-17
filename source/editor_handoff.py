"""Source-bound assets -> editable MuUi v3 page; no game files are replaced."""
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import uuid
from PIL import Image
from open_source_tools import digest
from open_source_jobs import sha,write
from cutgen_workflow import pixels,difference


def _png(path,expected_sha=None):
    path=Path(path).resolve(strict=True)
    if path.stat().st_size>40*1024*1024:raise ValueError('图片超过40MiB。')
    if expected_sha and sha(path)!=expected_sha.lower():raise ValueError('原图指纹已变化。')
    with Image.open(path) as im:
        im.load()
        if im.format!='PNG' or getattr(im,'n_frames',1)!=1 or im.width*im.height>40_000_000:raise ValueError('交接需要有效的单帧PNG。')
        return im.convert('RGBA')


def _rect(rect,size=None):
    if not isinstance(rect,list) or len(rect)!=4 or any(type(x) is not int for x in rect):raise ValueError('裁切框须为整数像素 x,y,w,h。')
    x,y,w,h=rect
    if min(x,y)<0 or min(w,h)<=0 or size and (x+w>size[0] or y+h>size[1]):raise ValueError('裁切框越过原图。')
    return rect


def _name(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_\-]{0,63}',value):raise ValueError('交接标识须为英文字母开头的字母、数字、下划线，最多64位。')
    return value


def prepare_assets(data_root,designs,atlases,assets):
    if not all(isinstance(x,list) for x in (designs,atlases,assets)) or not 1<=len(designs)<=64 or not 1<=len(atlases)<=64 or not 1<=len(assets)<=300:raise ValueError('设计、原返与素材清单数量无效。')
    by_design={};by_atlas={};checked=[];names=set()
    for row in designs:
        ident=_name(row['id']);image=_png(row['path'],row['sha256'])
        if ident in by_design or list(image.size)!=row['canvas']:raise ValueError('设计编号重复或原生画布不符。')
        by_design[ident]=(row,image)
    for row in atlases:
        ident=_name(row['id']);image=_png(row['path'],row['sha256'])
        if ident in by_atlas:raise ValueError('原返编号重复。')
        by_atlas[ident]=(row,image)
    for row in assets:
        name=_name(row['name'])
        if name in names or row['design_id'] not in by_design or row['atlas_id'] not in by_atlas:raise ValueError('素材名重复或设计/原返关联缺失。')
        names.add(name);atlas,image=by_atlas[row['atlas_id']];design,reference=by_design[row['design_id']]
        _rect(row['source_rect'],image.size);_rect(row['target_rect'],reference.size)
        if row.get('state','normal') not in ('normal','hover','pressed','disabled'):raise ValueError('控件状态无效。')
        size=row['pixel_size']
        if not isinstance(size,list) or len(size)!=2 or any(type(x) is not int or not 1<=x<=8192 for x in size):raise ValueError('素材原生像素无效。')
        x,y,w,h=row['source_rect'];crop=image.crop((x,y,x+w,y+h))
        if size!=[w,h]:raise ValueError('素材不得缩放：切图及补图都须保持设计中的原生像素尺寸。')
        if row['target_rect'][2:]!=size:raise ValueError('素材与设计中的目标尺寸不同，不自动缩放。')
        if row.get('require_alpha') and crop.getchannel('A').getextrema()[0]==255:raise ValueError(name+' 没有实际透明像素；矩形裁剪不当作透明素材。')
        nine=row.get('nine_slice',[0,0,0,0])
        if not isinstance(nine,list) or len(nine)!=4 or any(type(n) is not int or n<0 for n in nine) or nine[0]+nine[2]>size[0] or nine[1]+nine[3]>size[1]:raise ValueError('九宫格超出原生素材。')
        checked.append((row,crop))
    key=digest(dict(designs=designs,atlases=atlases,assets=assets))[:32];parent=Path(data_root)/'editor-assets';parent.mkdir(parents=True,exist_ok=True);folder=parent/key
    if folder.exists():
        manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        for row in manifest['assets']:
            if sha(folder/row['file'])!=row['compression']['after_sha256']:raise ValueError('已导出素材改变，未覆盖证据。')
        return dict(directory=str(folder),model_calls=0,idempotent=True)
    folder.mkdir();(folder/'materials').mkdir();(folder/'designs').mkdir();records=[]
    for ident,(row,image) in by_design.items():
        shutil.copy2(row['path'],folder/'designs'/(ident+'.png'))
    for row,image in checked:
        target=folder/'materials'/(row['name']+'.png')
        import io
        from compression_pipeline import optimize_png
        buffer=io.BytesIO();image.save(buffer,'PNG');encoded,optimized=optimize_png(buffer.getvalue());target.write_bytes(encoded)
        with Image.open(target) as reloaded:
            if pixels(reloaded)!=pixels(image):raise ValueError('保存PNG改变了RGBA像素。')
        atlas=by_atlas[row['atlas_id']][0]
        records.append(dict(copy.deepcopy(row),file=target.relative_to(folder).as_posix(),state=row.get('state','normal'),
            nine_slice=row.get('nine_slice',[0,0,0,0]),resized=row['pixel_size']!=row['source_rect'][2:],
            origin=atlas.get('origin'),compression=dict(optimized,before_sha256=sha(Path(atlas['path'])),before_bytes=Path(atlas['path']).stat().st_size,
                after_sha256=sha(target),after_bytes=target.stat().st_size,rgba_sha256=pixels(image))))
    manifest=dict(schema=1,assets=records,designs=[dict(id=k,file='designs/'+k+'.png',sha256=v[0]['sha256'],canvas=v[0]['canvas']) for k,v in by_design.items()],
        model_calls=0,layout_written=False,engine_acceptance=False)
    write(folder/'manifest.json',manifest)
    return dict(directory=str(folder),model_calls=0,idempotent=False)


def create_page(data_root,asset_directory,document,*,design_id=None,reference_region=None):
    package=Path(asset_directory).resolve(strict=True);allowed=Path(data_root).resolve()
    if not package.is_relative_to(allowed):raise ValueError('仅从映造已保存的交接包创建页面。')
    manifest=json.loads((package/'manifest.json').read_text(encoding='utf-8'))
    design=next((d for d in manifest.get('designs',[]) if design_id is None or d['id']==design_id),None)
    if design is None:raise ValueError('交接包缺少明确设计图。')
    design_path=(package/design['file']).resolve(strict=True)
    if not design_path.is_relative_to(package):raise ValueError('设计路径越界。')
    _png(design_path,design['sha256']);doc=copy.deepcopy(document)
    name=_name(doc['name'])
    if '-' in name:raise ValueError('UI程序名不能有连字符。')
    page_size=[doc.get('width'),doc.get('height')]
    if doc.get('format')!='MuUi' or doc.get('version')!=3 or any(type(n) is not int for n in page_size):raise ValueError('页面须为MuUi v3并明确整数画布。')
    if not 320<=page_size[0]<=7680 or not 200<=page_size[1]<=4320:raise ValueError('运行时页面画布为320～7680 × 200～4320；小图作为组件明确放置，不缩放原图。')
    region=reference_region or [0,0,*design['canvas']]
    _rect(region,page_size)
    if region[2:]!=design['canvas'] or reference_region is None and page_size!=design['canvas']:raise ValueError('局部设计须明确reference_region，宽高保持原像素。')
    nodes=doc.get('nodes')
    if not isinstance(nodes,list) or not 1<=len(nodes)<=2000:raise ValueError('页面控件清单无效。')
    ids={n.get('id') for n in nodes}
    if None in ids or len(ids)!=len(nodes):raise ValueError('控件编号缺失或重复。')
    for n in nodes:
        if n.get('parent') and n['parent'] not in ids:raise ValueError('控件父级缺失。')
        for key in ('x','y','w','h'):
            if type(n.get(key)) not in (int,float) or not math.isfinite(n[key]):raise ValueError('控件几何须显式填写且有限。')
        if min(n['w'],n['h'])<=0:raise ValueError('控件大小须为正数。')
        if n.get('image') or any(s.get('image') for s in n.get('states',{}).values()):raise ValueError('图片由交接包按控件/状态绑定，不能引用未登记路径。')
    by_id={n['id']:n for n in nodes};mapped=set();key=digest(dict(manifest=manifest,document=doc,design_id=design['id'],reference_region=region))[:32]
    parent=Path(data_root)/'editor-pages';parent.mkdir(exist_ok=True);folder=parent/key
    if (folder/'handoff.json').is_file():
        cached=json.loads((folder/'handoff.json').read_text(encoding='utf-8'))
        if sha(Path(cached['page']))!=cached['page_sha256'] or sha(Path(cached['design']))!=cached['design_sha256']:raise ValueError('已有页面或设计改变，未覆盖编辑结果。')
        for binding in cached['bindings']:
            if sha(folder/binding['file'])!=binding['sha256']:raise ValueError('已有页面素材改变，未覆盖。')
        return cached
    if folder.exists():raise ValueError('旧页面交接尚未完成，请先核对，未覆盖。')
    folder.mkdir();project=folder/'UI'/'Xiaoying'/name;project.mkdir(parents=True)
    shared=folder/'Data'/'Interface_PY'/'Xiaoying'/key;shared.mkdir(parents=True);bindings=[]
    for row in manifest['assets']:
        if row['design_id']!=design['id']:continue
        node=by_id.get(row['control_id'])
        if node is None:raise ValueError('素材没有对应可编辑控件：'+row['control_id'])
        state=row.get('state','normal');slot=(row['control_id'],state)
        if slot in mapped:raise ValueError('同一控件状态不能由多张图静默覆盖。')
        mapped.add(slot);source=(package/row['file']).resolve(strict=True)
        if not source.is_relative_to(package) or sha(source)!=row['compression']['after_sha256']:raise ValueError('素材文件或指纹变化。')
        from compression_pipeline import deliver
        target=shared/(row['name']+'.png');compression=deliver(source,target);reference=target.relative_to(folder).as_posix()
        if state=='normal':node['image']=reference
        else:node.setdefault('states',{})[state]={'image':reference}
        nine=row.get('nine_slice',[0,0,0,0])
        if any(nine):
            node.update(imageMode='NineSlice',**dict(zip(('sliceLeft','sliceTop','sliceRight','sliceBottom'),nine)))
        expected=[row['target_rect'][0]+region[0],row['target_rect'][1]+region[1],*row['target_rect'][2:]]
        bindings.append(dict(control_id=row['control_id'],state=state,target_rect=expected,file=reference,sha256=sha(target),compression=compression))
    # Generated metadata stays outside the strict editor/game schema.
    if region==[0,0,*page_size] and len(nodes)==1 and nodes[0].get('kind')=='Image' and bindings and bindings[0]['target_rect']==[0,0,*page_size]:raise ValueError('完整界面不能用一张整页贴图代替可编辑控件。')
    doc['id']=key;doc.setdefault('description','映造设计交接候选')
    path=project/(name+'.txt');write(path,doc)
    code='using Client.Main.UI;\n\nnamespace Client.Main.UI;\n\npublic static class '+name+'Page\n{\n    // Candidate layout only. Bind real actions through the existing page controller.\n    public static bool Dispatch(string action) => false;\n}\n'
    (project/(name+'Page.cs')).write_text(code,encoding='utf-8-sig')
    shutil.copy2(design_path,folder/'design.png')
    pending=[n['id'] for n in nodes if n.get('text') and not n.get('textKey')]
    actions=[n['id'] for n in nodes if n.get('action') and not n['action'].startswith(('open:','close:'))]
    result=dict(schema=1,directory=str(folder),page=str(path),page_sha256=sha(path),design=str(folder/'design.png'),design_sha256=sha(folder/'design.png'),
        canvas=page_size,reference_region=region,reference_scope='whole_page' if region==[0,0,*page_size] else 'component',bindings=bindings,text_bindings_pending=pending,business_bindings_pending=actions,
        editor_ready=True,runtime_converted=False,ui_pixel_exact=False,game_acceptance=False,model_calls=0)
    write(folder/'handoff.json',result);return result


def inspect_render(handoff,render_path,layout_path):
    if sha(Path(handoff['page']))!=handoff['page_sha256'] or sha(Path(handoff['design']))!=handoff['design_sha256']:raise ValueError('页面或设计在渲染前后改变。')
    layout=json.loads(Path(layout_path).read_text(encoding='utf-8'))
    if layout.get('renderer')!='Client.UiRuntime.UiPageRenderer' or layout['pageSha256'].lower()!=handoff['page_sha256'].lower():raise ValueError('缺少当前页面的真实运行时几何回执。')
    controls={r['id']:r for r in layout['controls']};geometry=[]
    for binding in handoff['bindings']:
        actual=controls.get(binding['control_id']);match=actual is not None and all(math.isclose(a,b,abs_tol=1e-5) for a,b in zip(actual['rect'],binding['target_rect'],strict=True))
        geometry.append(dict(control_id=binding['control_id'],state=binding['state'],exact=match,expected=binding['target_rect'],actual=actual['rect'] if actual else None))
        if sha(Path(handoff['directory'])/binding['file'])!=binding['sha256']:raise ValueError('渲染素材指纹变化。')
    design=_png(handoff['design'],handoff['design_sha256']);render=_png(render_path)
    x,y,w,h=handoff.get('reference_region',[0,0,*handoff['canvas']]);visible=render.crop((x,y,x+w,y+h))
    stats=difference(design,visible);stats.update(geometry=geometry,geometry_exact=all(r['exact'] for r in geometry),reference_scope=handoff.get('reference_scope','whole_page'),
        ui_pixel_exact=stats['pixel_exact'] and all(r['exact'] for r in geometry) and not handoff['text_bindings_pending'],
        game_acceptance=False,renderer=layout['renderer'],renderer_sha256=layout['rendererSha256'],render_sha256=sha(Path(render_path)),
        business_bindings_pending=handoff['business_bindings_pending'])
    stats['whole_page_pixel_exact']=stats['ui_pixel_exact'] and stats['reference_scope']=='whole_page'
    stats['verified_states']=['normal'];stats['state_bindings_pending']=[dict(control_id=b['control_id'],state=b['state']) for b in handoff['bindings'] if b['state']!='normal']
    stats['all_states_verified']=not stats['state_bindings_pending']
    write(Path(handoff['directory'])/'fidelity.json',stats);return stats
