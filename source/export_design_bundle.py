"""Exact design images and design-bound material folders; no implicit approval."""
import copy
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import quote
import uuid


def _design(store,project,ident=None):
    ident=ident or project.get('design_version')
    row=next((row for row in project['design_versions'] if row['id']==ident),None)
    if not row or row.get('demo'):raise ValueError('请先选择真实设计图版本；演示图不能作为设计导出。')
    source=store.file(project['id'],row['file'])
    if source.stat().st_size>40*1024*1024:raise ValueError('设计图文件过大，未导出。')
    data=source.read_bytes()
    if not row.get('sha256') or hashlib.sha256(data).hexdigest()!=row['sha256']:
        raise ValueError('设计图缺少校验或已被外部修改，请重新导入。')
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        if image.format!='PNG' or getattr(image,'n_frames',1)!=1 or image.width*image.height>40_000_000:
            raise ValueError('设计导出需要可读取的单帧PNG，未自动转换或缩放。')
        image.load();size=list(image.size)
    if project.get('layout_preset',{}).get('enabled'):
        from layout_contracts import technical_checks
        checks=technical_checks(store,project,asset=None,version=row)
        if not checks or any(check['status']!='satisfied' for check in checks):
            raise ValueError('设计图不符合当前绑定的画布/原生像素契约；未缩放或导出为合格设计，请核对画布与设计版本。')
    return row,data,size


def design_associations(project,design_version_id):
    """Only current versions with an explicit/provable design relationship qualify."""
    from production_engine import selected_version
    known={row['id']:row for row in project['design_versions']};matched=[];excluded=[]
    for asset in project['assets']:
        version=selected_version(asset)
        ident=None;method=None
        if version:
            if 'design_version_id' in version:
                ident=version['design_version_id'];method='explicit_version_binding'
            else:
                identifiers={ident for row in version.get('review_reference_files',[]) if 'design' in row.get('roles',[])
                    for ident in row.get('source_ids',[]) if ident in known and
                    row.get('sha256') and row['sha256']==known[ident].get('sha256')}
                if len(identifiers)==1:ident=next(iter(identifiers));method='legacy_recorded_design_reference'
        item={'asset_id':asset['id'],'name':asset['name'],'version_id':version['id'] if version else None,
              'design_version_id':ident,'association_evidence':method}
        if ident==design_version_id:matched.append(item)
        else:
            item['reason']='no_current_version' if not version else 'other_design' if ident else 'unproven_design_association'
            excluded.append(item)
    return matched,excluded


def _parent(value):
    path=Path(value).expanduser().resolve(strict=True)
    if not path.is_dir():raise ValueError('请选择已存在的导出父文件夹。')
    return path


def _child(parent,name):
    target=parent/name
    if target.resolve().parent!=parent.resolve() or target.exists():raise ValueError('新导出目标越界或已存在，未覆盖。')
    return target


def _move_directory(source,target,parent):
    """Check both absolute endpoints before moving only our new export subtree."""
    if source.is_symlink() or bool(getattr(source.lstat(),'st_file_attributes',0)&0x400):
        raise ValueError('导出暂存目录不是本次创建的实际目录，未移动。')
    parent=parent.resolve(strict=True);source=source.resolve(strict=True)
    if source.parent!=parent or target.resolve().parent!=parent or target.exists():
        raise ValueError('导出暂存/目标目录不在指定父目录内或已存在，未移动。')
    source.rename(target)


def _name(title):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',title).strip(' .')[:40] or '设计'


def _json(path,value):
    with path.open('x',encoding='utf-8') as stream:json.dump(value,stream,ensure_ascii=False,indent=2)


def _cover(folder,data):
    """A letterboxed derivative icon; never changes the exported design image."""
    result={'icon_created':False,'desktop_ini_created':False,'windows_attributes_applied':False,
            'explorer_visual_verified':False,'warnings':[]}
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as source:
            image=source.convert('RGBA');image.thumbnail((256,256),Image.Resampling.LANCZOS)
        icon=Image.new('RGBA',(256,256),(0,0,0,0))
        icon.paste(image,((256-image.width)//2,(256-image.height)//2))
        icon.save(folder/'.folder-cover.ico',format='ICO',sizes=[(16,16),(32,32),(48,48),(128,128),(256,256)])
        result['icon_created']=True
        (folder/'desktop.ini').write_text('[.ShellClassInfo]\r\nIconResource=.folder-cover.ico,0\r\n[ViewState]\r\nFolderType=Pictures\r\n',encoding='utf-16')
        result['desktop_ini_created']=True
        if os.name=='nt':
            import ctypes
            from ctypes import wintypes
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.GetFileAttributesW.argtypes=[wintypes.LPCWSTR];kernel.GetFileAttributesW.restype=wintypes.DWORD
            kernel.SetFileAttributesW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD];kernel.SetFileAttributesW.restype=wintypes.BOOL
            for path,flags in ((folder,0x1),(folder/'desktop.ini',0x2|0x4),(folder/'.folder-cover.ico',0x2)):
                actual=kernel.GetFileAttributesW(str(path))
                if actual==0xffffffff or not kernel.SetFileAttributesW(str(path),actual|flags):
                    raise OSError(ctypes.get_last_error(),'Windows folder customization attributes failed')
            result['windows_attributes_applied']=True
        else:result['warnings'].append('当前平台未设置Windows文件夹自定义属性。')
    except (OSError,ValueError,KeyError) as exc:
        result['warnings'].append('封面或文件夹属性未完整设置：'+type(exc).__name__)
    return result


def attach_layout_import_helper(folder,material_manifest):
    """Generate an optional PNG-only in-place import plan, never execute it."""
    layout=material_manifest.get('layout_contract')
    if not layout:return {'available':False,'reason':'no_layout_contract'}
    if layout.get('shared_resource_conflicts'):raise ValueError('同一原纹理有不同候选冲突，不能生成原位导入包。')
    exported={row['asset_id']:row for row in material_manifest['assets']}
    grouped={};layouts={}
    for entry in layout['assets']:
        image=exported.get(entry['asset_id']);binding=entry.get('binding')
        if not image or not binding or binding['slot']['kind']!='texture':continue
        slot=binding['slot'];resource=slot['resource_id'];native=slot['native_pixel_size']
        if not resource.lower().startswith('data/interface_py/') or not resource.lower().endswith('.png'):
            raise ValueError('本次原位助手只支持已核实的Interface_PY原PNG路径，不把PNG直接覆盖成封装格式。')
        proof=image.get('compression',{})
        source_hash=proof.get('before_sha256') if proof.get('status')=='verified' and proof.get('lossless') and proof.get('after_sha256')==image['sha256'] else image['sha256']
        if image['version_id']!=entry['version_id'] or source_hash!=entry['artifact_sha256'] or image['size']!=native:
            raise ValueError('交付版本、哈希或原生像素与原位布局映射不一致。')
        source_files=slot.get('shared_source_files') or slot['source_files']
        if slot.get('shared_by_slots',1)>1 and not slot.get('shared_source_files'):
            raise ValueError('共享纹理缺少所有受影响页面的布局哈希，不能承诺原位导入。')
        for source in source_files:
            name=source['path'];digest=source['sha256']
            if name in layouts and layouts[name]!=digest:raise ValueError('原位布局文件校验存在冲突。')
            layouts[name]=digest
        if resource in grouped:
            existing=grouped[resource]
            if existing['sha256']!=image['sha256'] or existing['original_sha256']!=slot['source_sha256']:
                raise ValueError('同一原纹理有不同候选，不能顺序覆盖共享槽位。')
            existing['asset_ids'].append(image['asset_id'])
            existing['slot_ids']=sorted(set(existing['slot_ids']+slot.get('shared_slot_ids',[slot['slot_id']])))
        else:
            grouped[resource]={'resource_id':resource,'file':'materials/'+image['file'],'sha256':image['sha256'],
                'original_sha256':slot['source_sha256'],'native_pixel_size':copy.deepcopy(native),
                'asset_ids':[image['asset_id']],'slot_ids':copy.deepcopy(slot.get('shared_slot_ids',[slot['slot_id']])),
                'geometry':{key:copy.deepcopy(slot.get(key)) for key in
                    ('slot_id','canvas','local_rect','control_rect_design','parent','anchor','image_mode','uv_normalized','nine_slice')}}
    if not grouped:return {'available':False,'reason':'no_texture_binding'}
    if not layouts:raise ValueError('原位导入缺少源布局哈希。')
    mapping={'schema':1,'preset_id':layout['preset_id'],'catalog_digest':layout['catalog_digest'],
        'default_canvas':copy.deepcopy(layout.get('default_canvas')),
        'layout_files':[{'path':name,'sha256':digest} for name,digest in sorted(layouts.items())],
        'resources':list(grouped.values()),'source_layout_files_written':False,'runtime_visual_verified':False,
        'instructions':'默认仅验证，显式-Apply才备份并替换原PNG；不写布局，不缩放资源；共享槽位都会使用同一纹理。'}
    _json(folder/'导入映射.json',mapping)
    script=Path(__file__).with_name('scripts')/'Import-InPlaceMaterials.ps1'
    (folder/'验证并导入原位素材.ps1').write_bytes(script.read_bytes())
    return {'available':True,'mapping':'导入映射.json','script':'验证并导入原位素材.ps1',
        'resources':len(grouped),'layout_files':len(layouts),'default_verify_only':True,'real_workspace_modified':False}


def export_design_image(store,pid,parent,design_version_id=None):
    """Export original PNG bytes, labeled as a design reference rather than accepted assets."""
    project=store.get(pid);design,data,size=_design(store,project,design_version_id)
    parent=_parent(parent);stem='设计参考-'+_name(project['title'])+'-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
    final=_child(parent,stem+'.png');stage=_child(parent,'.yingzao-design-'+uuid.uuid4().hex+'.tmp')
    with stage.open('xb') as stream:stream.write(data)
    manifest={'schema':1,'export_kind':'design_reference_only','project_id':pid,'design_version_id':design['id'],
        'file':final.name,'sha256':hashlib.sha256(data).hexdigest(),'pixel_size':size,
        'source_bytes_preserved':True,'resized':False,'asset_approval_granted':False,
        'note':'仅导出设计参考原图，不代表对应素材已生成、技术合格或获人工验收。'}
    _json(_child(parent,stem+'.manifest.json'),manifest)
    if stage.resolve().parent!=parent or final.exists():raise ValueError('设计导出目标已变化，原图暂存保留。')
    stage.rename(final)
    return final


def export_design_bundle(store,pid,parent,design_version_id=None):
    """Publish a new folder only after corresponding accepted materials are verified."""
    project=store.get(pid);design,data,size=_design(store,project,design_version_id)
    matched,excluded=design_associations(project,design['id'])
    if not matched:raise ValueError('没有可确证对应此设计图的当前素材；未混入其他设计或未知关联。')
    ids=[row['asset_id'] for row in matched]
    from delivery_validation import require_delivery,validate_delivery
    delivery=require_delivery(validate_delivery(store,project,ids,require_approval=True))
    for inspected in delivery['assets']:
        asset=store.asset(project,inspected['asset_id']);approval=asset.get('human_approval',{})
        if (not asset['locked'] or approval.get('version_id')!=asset['current_version'] or
            approval.get('artifact_sha256')!=inspected.get('artifact_sha256')):
            raise ValueError('对应素材尚未绑定当前版本的有效人工接受：'+asset['name'])
    parent=_parent(parent)
    final=_child(parent,'设计与素材-'+_name(project['title'])+'-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
    stage=_child(parent,'.yingzao-design-'+uuid.uuid4().hex);stage.mkdir()
    (stage/'design.png').write_bytes(data)
    from production_engine import export_pack
    child=Path(export_pack(store,pid,stage,asset_ids=ids))
    if child.resolve().parent!=stage.resolve():raise ValueError('素材导出未返回本次暂存目录内的子目录，未发布。')
    material_manifest=json.loads((child/'素材清单.json').read_text(encoding='utf-8'))
    expected={row['asset_id']:row['version_id'] for row in matched}
    actual={row['asset_id']:row['version_id'] for row in material_manifest['assets']}
    if actual!=expected:raise ValueError('导出期间素材版本发生变化，暂存已保留；未发布混合设计包。')
    for row in material_manifest['assets']:
        image=child/row['file']
        if image.resolve().parent!=child.resolve() or hashlib.sha256(image.read_bytes()).hexdigest()!=row['sha256']:
            raise ValueError('导出素材内容与清单不一致，未发布。')
    _move_directory(child,stage/'materials',stage)
    layout_import=attach_layout_import_helper(stage,material_manifest)
    # Preserve export_pack's technical/layout manifest exactly in materials.
    cover=_cover(stage,data)
    manifest={'schema':1,'export_kind':'design_with_corresponding_materials','project_id':pid,'project':project['title'],
        'design':{'version_id':design['id'],'file':'design.png','sha256':hashlib.sha256(data).hexdigest(),
                  'pixel_size':size,'source_bytes_preserved':True,'resized':False,'reference_only':True},
        'materials_manifest':'materials/素材清单.json','included_assets':matched,'excluded_assets':excluded,
        'included_count':len(matched),'excluded_count':len(excluded),'cover':cover,
        'layout_import':layout_import,
        'asset_approval_granted':False,'technical_delivery':material_manifest.get('technical_delivery'),
        'note':'仅包含已确证对应本设计、当前已人工接受且通过共享交付校验的素材。未证明关联的素材未混入。'}
    _json(stage/'manifest.json',manifest)
    (stage/'读我.txt').write_text('设计图与对应素材导出\n\n设计图design.png保留原始PNG字节和原像素，未缩放。\n'
        +'materials内含此设计对应的'+str(len(matched))+'件当前已接受素材、原交付清单及总览。\n'
        +'另有'+str(len(excluded))+'件未关联、属于其他设计或无当前结果，未混入，详见manifest.json。\n'
        +'index.html为本地审阅预览，不是游戏实际渲染。ICO是等比例留边封面副本；Explorer实际显示效果尚未人工验收。\n'
        +'导出没有替用户批准任何作品，也没有修改原图、素材、画布尺寸或布局位置。\n',encoding='utf-8-sig')
    if layout_import['available']:
        with (stage/'读我.txt').open('a',encoding='utf-8') as instructions:
            instructions.write('\n原位导入（可选，仅Windows PowerShell 5.1）\n'
                +'先运行：powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\\验证并导入原位素材.ps1" -Root "你的QiJiMU绝对根目录"\n'
                +'默认只核验完整布局哈希、原纹理、交付PNG与原生尺寸，不写文件。\n'
                +'核对通过且确认替换共享纹理后，显式加 -Apply；原资源在工程 .yingzao-imports 下备份，失败回滚。\n'
                +'助手从不改写TXT/JSON控件布局，不统一缩放1280/1920画布，也不代表游戏实机视觉验收。\n')
    items=''.join('<figure><img loading="lazy" src="materials/'+quote(row['file'])+'" alt="'+html.escape(row['name'],quote=True)+'"><figcaption>'+html.escape(row['name'])+'</figcaption></figure>' for row in material_manifest['assets'])
    page='<!doctype html><meta charset="utf-8"><title>'+html.escape(project['title'])+' · 设计与素材</title><style>body{font-family:Segoe UI,Microsoft YaHei,sans-serif;margin:32px;background:#f7f7fa;color:#242436}img{max-width:100%;height:auto}.design{max-height:75vh;object-fit:contain}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:18px}figure{margin:0;padding:16px;background:white}figure img{max-height:200px;object-fit:contain}figcaption{padding-top:8px}</style><h1>'+html.escape(project['title'])+'</h1><p>本地审阅预览 · 原图未缩放 · 不代表游戏运行验收</p><a href="design.png"><img class="design" src="design.png" alt="完整设计参考图"></a><h2>确证对应的素材</h2><p>包含 '+str(len(matched))+' 件；其余 '+str(len(excluded))+' 件未混入，详见 manifest.json。</p><section>'+items+'</section>'
    (stage/'index.html').write_text(page,encoding='utf-8')
    if hashlib.sha256(store.file(pid,design['file']).read_bytes()).hexdigest()!=design['sha256']:
        raise ValueError('设计图在导出期间发生变化，暂存保留；未发布。')
    _move_directory(stage,final,parent)
    return final
