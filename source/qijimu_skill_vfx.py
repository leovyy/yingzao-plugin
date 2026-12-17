"""Offline skill 41 candidate, never an installation or sprite-animation adapter.

QYSKFX01 is a proposed handoff format when its game consumer is absent.
Source inspection is read-only and never certifies runtime loading or GameScene.
"""
import hashlib,json,math,struct,time,uuid
from pathlib import Path
import numpy as np
from PIL import Image

SOURCE_FILES=(
    'PoooMu_C/Client.Data/BMD/SkillVisualBmd.cs',
    'PoooMu_C/Client.Main/Objects/Effects/Season6CombatEffect.Yingzao.cs',
    'PoooMu_C/Client.Main/Objects/Effects/Season6CombatEffect.cs',
)


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def contract(value=None):
    value=value or {}
    if not isinstance(value,dict) or set(value)-{'texture','radius','height','brightness'}:raise ValueError('技能贴图参数字段无效；不接收帧数或帧率。')
    result=dict(texture='Effect/yingzao_twisting_slash.tga',radius=125.,height=100.,brightness=.85)
    result.update(value)
    path=result['texture']
    if not isinstance(path,str) or not path.startswith('Effect/') or not path.endswith('.tga') or any(c in path for c in ('..','\\',':')) or any(ord(c)<32 for c in path) or not 1<=len(path.encode('utf-8'))<=160:
        raise ValueError('贴图逻辑路径须为Effect下安全的tga引用。')
    for key,low,high in (('radius',20,400),('height',0,200),('brightness',0,2)):
        n=result[key]
        if type(n) not in (int,float) or not math.isfinite(n) or not low<=n<=high or key=='brightness' and n==0:raise ValueError('技能参数越界：'+key)
        result[key]=float(n)
    return result


def runtime_evidence(workspace=None):
    root=Path(workspace).resolve() if workspace else None;files={};text=[];missing=[]
    for name in SOURCE_FILES:
        path=(root/name).resolve() if root else None
        if path and not path.is_relative_to(root):raise ValueError('游戏源码路径越界。')
        if not path or not path.is_file():
            missing.append(name);text.append('');continue
        files[name]=sha(path);text.append(path.read_text('utf-8-sig'))
    native=all(marker in text[2] for marker in ('void TickWheel()','lane < 5','SetLight(lane','Emit('))
    checks=dict(table='QYSKFX01' in text[0] and 'SkillVisualBmd(string Texture, float Radius, float Height, float Brightness)' in text[0],
        single_texture=all(marker in text[1] for marker in ('new Vector2(0, 0)','new Vector2(1, 1)','_skill != 41','DrawUserPrimitives')),
        load_hook='await LoadWheelVisual();' in text[2],draw_hook='DrawWheelVisual();' in text[2],native_composition=native)
    verified=not missing and all(checks.values())
    return dict(workspace=str(root) if root else None,source_sha256=files,missing_sources=missing,checks=checks,skill_id=41,
        adapter_status='adapter_source_verified' if verified else 'adapter_unavailable',
        reason='source_only_not_runtime_acceptance' if verified else 'not_inspected' if root is None else 'missing_or_incompatible_consumer',
        native_composition_source_verified=native,
        renderer='native_weapon_mesh_particles_lights' if native else 'unconfirmed',
        proposed_overlay='optional_single_additive_texture',
        sprite_animation_consumed=False,runtime_load_verified=False,engine_acceptance=False,ready_for_game=False)


def encode_bmd(value):
    c=contract(value);path=c['texture'].encode('utf-8')
    return b'QYSKFX01'+struct.pack('<HH',41,len(path))+path+struct.pack('<fff',c['radius'],c['height'],c['brightness'])


def decode_bmd(data):
    if len(data)<24 or data[:8]!=b'QYSKFX01':raise ValueError('技能表现BMD格式无效。')
    skill,length=struct.unpack_from('<HH',data,8)
    if skill!=41 or not 1<=length<=160 or len(data)!=12+length+12:raise ValueError('技能表现BMD长度或技能编号无效。')
    radius,height,brightness=struct.unpack_from('<fff',data,12+length)
    return contract(dict(texture=data[12:12+length].decode('utf-8'),radius=radius,height=height,brightness=brightness))


def check_texture(path):
    with Image.open(path) as im:
        if im.format!='PNG' or getattr(im,'n_frames',1)!=1:raise ValueError('原生技能需要一张PNG纹理，不接收动画或图集预览。')
        w,h=im.size
        if w!=h or w not in (256,512,1024):raise ValueError('技能纹理需256/512/1024正方形原生画布，不静默缩放。')
        rgba=np.array(im.convert('RGBA'))
    if np.any(rgba[:,:,3]!=255):raise ValueError('加法贴图须全不透明RGB；黑色为无光，不按颜色抠图。')
    rgb=rgba[:,:,:3]
    if not rgb.any():raise ValueError('纹理全黑，没有有效发光内容。')
    border=np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]))
    if border.max()>4:raise ValueError('纹理边缘未收敛到黑色，可能在游戏显示方形边界。')
    return rgba


def package(source,parent,workspace=None,*,parameters=None,source_sha256,source_kind='runtime_single_texture'):
    if source_kind!='runtime_single_texture':raise ValueError('此路线只交付单张运行时纹理，不能把离线序列帧当技能文件。')
    source=Path(source).resolve(strict=True)
    if sha(source)!=source_sha256:raise ValueError('原始纹理指纹变化，未继续打包。')
    parent=Path(parent).resolve()
    if workspace and parent.is_relative_to(Path(workspace).resolve()):raise ValueError('候选必须保存在游戏工程外，不写入游戏目录。')
    rgba=check_texture(source);c=contract(parameters);runtime=runtime_evidence(workspace)
    # A unique immutable candidate; no existing package or game file is replaced.
    folder=Path(parent)/('skill41-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);folder.mkdir(parents=True,exist_ok=False)
    texture=Path(c['texture']).with_suffix('.ozt');target=folder/texture;target.parent.mkdir(parents=True,exist_ok=True)
    h,w=rgba.shape[:2]
    target.write_bytes(bytes(16)+struct.pack('<hhBB',w,h,32,8)+rgba[::-1,:,[2,1,0,3]].tobytes())
    bmd=folder/'Local/skillvisual.bmd';bmd.parent.mkdir();bmd.write_bytes(encode_bmd(c))
    (folder/'source.png').write_bytes(source.read_bytes())
    manifest=dict(schema=2,kind='qijimu_skill41_offline_candidate',created_at=time.time(),
        source=dict(path=str(source),sha256=source_sha256,kind=source_kind),parameters=c,runtime=runtime,
        files={p.relative_to(folder).as_posix():sha(p) for p in folder.rglob('*') if p.is_file()},
        intended_preserve=['native weapon meshes','native particles','native lights','release timing','damage and targeting'],
        status='offline_candidate_pending_agent_review',adapter_status=runtime['adapter_status'],engine_acceptance=False,installed=False,ready_for_game=False,
        format_status='proposed_consumer_contract_not_installable',
        preview=dict(kind='optional_multiframe_visualization',runtime_consumed=False,proves_game_effect=False),
        required_acceptance=['agent_texture_review','explicit_game_integration_authorization','consumer_adapter_implementation_if_missing','native_texture_and_table_load','skill41_release_capture','other_skill_regression'],
        note='独立离线候选；OZT/BMD为拟议交接格式。游戏消费适配器可能缺失，不可直接入游戏；多帧预览不等于技能运行效果。')
    (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    inspect(folder,workspace=workspace)
    return folder


def inspect(folder,*,workspace=None):
    folder=Path(folder).resolve(strict=True);m=json.loads((folder/'manifest.json').read_text('utf-8'))
    if m.get('schema')!=2 or m.get('kind')!='qijimu_skill41_offline_candidate' or any(m.get(k) is not False for k in ('engine_acceptance','installed','ready_for_game')):raise ValueError('离线候选不能伪装可直接入游戏、已安装或游戏验收。')
    runtime=m['runtime']
    if runtime.get('adapter_status') not in ('adapter_unavailable','adapter_source_verified') or m.get('adapter_status')!=runtime['adapter_status'] or any(runtime.get(k) is not False for k in ('sprite_animation_consumed','runtime_load_verified','engine_acceptance','ready_for_game')):raise ValueError('消费适配器证据或能力声明不一致。')
    if m.get('preview')!=dict(kind='optional_multiframe_visualization',runtime_consumed=False,proves_game_effect=False) or m.get('format_status')!='proposed_consumer_contract_not_installable':raise ValueError('离线预览不可声明为游戏运行效果。')
    for name,digest in m['files'].items():
        path=(folder/name).resolve(strict=True)
        if not path.is_relative_to(folder) or sha(path)!=digest:raise ValueError('原生产物缺失、越界或指纹变化。')
    c=decode_bmd((folder/'Local/skillvisual.bmd').read_bytes())
    for key in ('radius','height','brightness'):
        if abs(c[key]-m['parameters'][key])>1e-5:raise ValueError('BMD参数与交付契约不一致。')
    if c['texture']!=m['parameters']['texture']:raise ValueError('BMD纹理路径不一致。')
    source=check_texture(folder/'source.png');data=(folder/Path(c['texture']).with_suffix('.ozt')).read_bytes()
    w,h,depth,mode=struct.unpack_from('<hhBB',data,16)
    if depth!=32 or mode!=8 or len(data)!=22+w*h*4:raise ValueError('OZT格式无效。')
    decoded=np.frombuffer(data[22:],dtype=np.uint8).reshape(h,w,4)[::-1,:,[2,1,0,3]]
    if source.shape!=decoded.shape or not np.array_equal(source,decoded):raise ValueError('OZT回解像素与原图不一致。')
    if workspace and runtime_evidence(workspace)!=runtime:raise ValueError('游戏消费源码已变化，需重新核验。')
    return dict(ok=True,pixel_roundtrip=True,bmd_roundtrip=True,adapter_status=runtime['adapter_status'],ready_for_game=False,engine_acceptance=False,status=m['status'])
