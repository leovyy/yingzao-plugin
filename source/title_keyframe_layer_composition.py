"""Direct generated moving keyframes plus an independently fixed foreground.

Distinct image-generator returns drive mist and attached leaf motion.
Composition stabilizes architecture/lettering and adds an authored petal stream.
Native interpolation is not represented as a generated video model.
"""
import json
from pathlib import Path
import numpy as np
from PIL import Image
from title_generated_layer_motion import _load,_particle
from title_generated_motion import prepare as prepare_keys,frame as key_frame,digest
from title_landmark_motion import frame as pose_frame

def prepare(keyframes,foreground,particle_sheet,folder,size=(1920,832),complete_keyframes=(),leaf_driver=None):
    if len(keyframes)!=4:raise ValueError('Need four actual distinct generated motion keyframes')
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);normalized=folder/'normalized-moving-keys';normalized.mkdir(exist_ok=True)
    fg,fgproof=_load(foreground,size);paths=[];sources=[]
    for i,path in enumerate(keyframes):
        image,record=_load(path,size);target=normalized/f'key-{i}.png';image.save(target);paths.append(target);sources.append(dict(record,normalized_file=str(target),normalized_sha256=digest(target)))
    if len({r['sha256'] for r in sources})!=4:raise ValueError('Repeated one-frame source is not direct keyframe collaboration')
    # Leaf gold outlines are motion cues, not colours to remove or retouch.
    # Dense fog otherwise dominates local flow and creates leaf double edges.
    scale=np.array(size)/[1920,832];boxes=[[100,350,370,570],[140,545,460,790],[465,520,650,730],[1170,65,1685,330],[1490,360,1710,565]]
    boxes=[[round(v*scale[i%2]) for i,v in enumerate(box)] for box in boxes]
    dynamic=prepare_keys(paths[0],paths,[0,.25,.5,.75],dict(flow_method='dis',leaf_flow_focus_regions=boxes),folder/'dynamic-interpolation')
    with Image.open(particle_sheet) as raw:sheet=raw.convert('RGBA')
    if sheet.getchannel('A').getextrema()[0]!=0:raise ValueError('Particle sheet needs genuine transparent gaps')
    particles=[];cw,ch=sheet.width//6,sheet.height//4
    for row in range(4):
        for col in range(6):
            cell=sheet.crop((col*cw,row*ch,(col+1)*cw,(row+1)*ch));box=cell.getchannel('A').point(lambda a:255 if a>=24 else 0).getbbox()
            if not box:raise ValueError('Generated particle library cell is empty')
            particles.append(cell.crop(box))
    proof=dict(renderer='direct-generated-motion-keyframes-and-fixed-composition-1',direct_motion_keyframes=sources,complete_design_keyframes=[dict(file=str(Path(p).resolve()),sha256=digest(p),role='retained complete generated design and phase source') for p in complete_keyframes],fixed_foreground=fgproof,particle_library=dict(file=str(Path(particle_sheet).resolve()),sha256=digest(particle_sheet),count=24),actual_moving_pixel_source='four distinct actual image_gen returns; not a single static mist layer',fixed_foreground_transforms=0,procedural_mist_displacement=False,procedural_leaf_displacement=False,particles=dict(trajectories=40,geometry='authored continuous upper-right flight using generated petal sprites'),video_generation_model=False)
    leaf=None
    if leaf_driver:
        poses=leaf_driver['pose_sources'];points=np.asarray(leaf_driver['points'],dtype=float)
        if len(poses)!=4 or points.ndim!=3 or points.shape[0]!=4 or points.shape[2]!=2 or points.shape[1]<6:
            raise ValueError('Leaf mesh needs four actual pose sources and corresponding reviewed anatomy controls')
        if len({digest(p) for p in poses})!=4:raise ValueError('Leaf pose references must be distinct actual generated keys')
        anchors=leaf_driver['fixed_indices']
        if not anchors or not np.allclose(points[:,anchors],points[0,anchors]):raise ValueError('Attached leaf roots must remain fixed across poses')
        image,record=_load(leaf_driver['texture'],size)
        leaf=dict(images=[image]*4,points=points,times=[0,.25,.5,.75])
        proof.update(renderer='direct-generated-mist-keyframes-and-attached-leaf-mesh-2',procedural_leaf_displacement=True,leaf_motion=dict(texture=record,pose_sources=[dict(file=str(Path(p).resolve()),sha256=digest(p)) for p in poses],points=points.tolist(),fixed_indices=anchors,control_authoring=leaf_driver['control_authoring'],method='Agent-authored periodic anatomy mesh guided by generated poses, using one actual generated texture; not directly generated intermediate leaf pixels, no crossfade of leaf edges'))
    (folder/'direct-keyframe-composition-source.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf-8')
    return dict(dynamic=dynamic,foreground=fg,particle_state=dict(size=tuple(size),particles=particles),leaf=leaf,proof=proof)

def frame(s,t,particles=True):
    t=float(t)%1;canvas=key_frame(s['dynamic'],t);front=[]
    if particles:
        for i in range(40):
            image,position,is_front=_particle(s['particle_state'],i,t)
            if is_front and position[1]>canvas.height*.70:front.append((image,position))
            else:canvas.alpha_composite(image,position)
    if s.get('leaf'):
        leaf=s['leaf'];canvas.alpha_composite(pose_frame(leaf['images'],leaf['points'],leaf['times'],t,texture_source=0))
    canvas.alpha_composite(s['foreground'])
    for image,position in front:canvas.alpha_composite(image,position)
    arr=np.array(canvas);arr[[0,-1],:]=0;arr[:,[0,-1]]=0
    return Image.fromarray(arr)
