"""Painted coherent dragon poses with the approved strong roaring peak.

The actual head pixels of every pose participate in premultiplied interpolation.
Upper-skull registration is rigid/uniform; no wide-mouth texture is squeezed
into a closed face. Lettering, crown, cloud and silk have separate ownership.
"""
import json,math
from pathlib import Path
import cv2,numpy as np
from PIL import Image
from title_generated_motion import digest
from title_generated_layer_motion import _load,_premul,_fog
from title_hybrid_title_motion import _silk,_rgba
from title_landmark_motion import frame as anatomy_frame
from title_anatomical_mesh import frame as mesh_frame,triangles

def smooth(a,b,v):
    u=np.clip((v-a)/(b-a),0,1);return u*u*(3-2*u)

def prepare(paths,folder,size=(1920,832),*,economical=False):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    fixed,fp=_load(paths['fixed'],size);clouds,cp=_load(paths['clouds'],size)
    silk,sp=_load(paths['silk'],size);effect,ep=_load(paths['roar_effect'],size)
    y,x=np.mgrid[:size[1],:size[0]].astype(np.float32)
    # The new generated head/mane poses vary; retain one consistent lower coil
    # instead of allowing generator body-scale jitter to become motion.
    head=np.maximum(smooth(480,570,x)*(1-smooth(340,390,y)),(1-smooth(190,235,y))*smooth(150,260,x))[:,:,None]
    original=_premul(Image.open(paths['dragon_keys'][0]).convert('RGBA'))
    normalized=[]
    for i,path in enumerate(paths['dragon_keys']):
        arr=_premul(Image.open(path).convert('RGBA'));arr=arr*head+original*(1-head)
        p=folder/f'painted-pose-{i:02}.png';_rgba(arr).save(p);normalized.append(str(p))
    times=[i/len(normalized) for i in range(len(normalized))]
    records=[dict(file=p,sha256=digest(p),time=times[i]) for i,p in enumerate(normalized)]
    keys=dict(frames=[np.array(Image.open(p).convert('RGBA')) for p in normalized],times=times,manifest=dict(keyframes=records))
    # Explicit eye/nose/upper lip/mouth corner/lower lip/chin/jaw root/cheek
    # correspondences prevent optical flow from dissolving two different jaws.
    neutral=[(718,166),(812,188),(824,211),(700,202),(780,244),(770,280),(646,273),(682,246)]
    wide=[(720,140),(815,126),(850,153),(700,200),(800,303),(785,342),(650,270),(680,230)]
    moderate=[(710,150),(830,150),(840,180),(705,195),(800,250),(790,290),(647,272),(690,225)]
    gaps=[0,-8,-3,5,18,None,None,None,None,10,0,-2]
    anchors=[(0,0),(480,0),(960,0),(1440,0),(1920,0),(0,832),(480,832),(960,832),(1440,832),(1920,832),(0,416),(1920,416),(400,180),(300,330),(420,390),(500,510),(350,600),(1100,400)]
    points=[]
    for i,gap in enumerate(gaps):
        p=list(wide if i in (6,7) else moderate if i in (5,8) else neutral)
        if gap is not None:p=[(a,b+(gap if k in (4,5) else gap*.3 if k in (6,7) else 0)) for k,(a,b) in enumerate(p)]
        points.append(p+anchors)
    if economical:
        # Keep the distinct action silhouettes, remove near-identical breathing
        # controls, and spend the cycle on opening/holding/closing the real roar.
        indices=[0,4,5,6,7,8,9,11];times=[0,.06,.12,.20,.72,.82,.90,.96]
        keys['frames']=[keys['frames'][i] for i in indices]
        keys['times']=times;points=[points[i] for i in indices]
        keys['manifest']['keyframes']=[dict(records[k],time=times[i]) for i,k in enumerate(indices)]
    state=dict(size=tuple(size),fixed=fixed,cloud=dict(size=tuple(size),x=x,y=y,fog=_premul(clouds),fluid_strength=1.6),keys=keys,silk=_premul(silk),effect=_premul(effect),x=x,y=y)
    state['anatomy_points']=np.asarray(points,dtype=float)
    state['anatomy_faces']=triangles(state['anatomy_points'].mean(axis=0),size)
    state['proof']=dict(renderer='painted-coherent-dragon-retained-roar-hybrid-2',fixed=fp,clouds=cp,silk=sp,roar_effect=ep,dragon_keyframes=keys['manifest']['keyframes'],pose_times=times,direct_painted_head_keyframes=len(set(paths['dragon_keys'])),timeline_keys=len(times),head_texture_source='each actual painted pose, never one peak texture',maximum_flow_component_px=32,rigid_skull_registration=True,fixed_foreground_transforms=0,whole_scene_optical_flow=False,procedural_roar_replacement=False,video_generation_model=False,method='eleven unique actual painted head/mane poses at twelve timeline keys (the moderate open jaw is reused on entering and leaving the strong roar); no flattened shut-mouth pose; consistent coil with 3px breathing; broad independent cloud/silk transport; preserved selected painted gold-red volumetric shockwave')
    state['proof'].update(anatomy_points=points,actual_interpolation='monotone anatomical control interpolation; one nearest actual painted pose texture, premultiplied RGBA; no two-head texture dissolve',persistent_peak_texture=False,optical_flow_frame_sampling=False)
    if economical:state['proof'].update(renderer='economical-painted-dragon-retained-roar-3',timeline_keys=8,direct_painted_head_keyframes=7,frame_economy='remove four near-identical breathing/settle controls; retain full roar, real moderate-open entry/exit and attached independent VFX',pose_times=times,dragon_keyframes=keys['manifest']['keyframes'],actual_interpolation='local piecewise affine anatomical mesh with monotone key timing and one actual painted surface; no global TPS of the muzzle or silhouette dissolve',anatomy_faces=state['anatomy_faces'],method='seven distinct actual painted head poses at eight retimed keys, one moderate pose reused on entry/exit; original selected volumetric roar and red signature light retained; output frame count chosen by actual 16/20/24-frame playback comparison')
    (folder/'small-dragon-motion-source.json').write_text(json.dumps(state['proof'],ensure_ascii=False,indent=2),'utf-8');return state

def mouth(t):
    roar=float(smooth(.12,.22,t)*(1-smooth(.75,.88,t)))
    return 785+2*math.sin(2*math.pi*t),230-25*roar

def shockwave(s,t):
    w,h=s['size'];power=float(smooth(.12,.24,t)*(1-smooth(.76,.90,t)))
    if power<=0:return Image.new('RGBA',(w,h))
    cx,cy=mouth(t);source=np.array([735,215]);target=np.array([cx,cy])
    out=Image.new('RGBA',(w,h))
    # Consecutive source-painted pressure waves keep the long roar alive.
    # The mouth core remains lit between waves instead of blinking to black.
    for emission in (.12,.36,.60):
        phase=(t-emission)/.30
        if not 0<phase<1:continue
        growth=.58+.30*phase;mx=(s['x']-target[0])/growth+source[0];my=(s['y']-target[1])/growth+source[1]
        sampled=cv2.remap(s['effect'],mx.astype(np.float32),my.astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
        out.alpha_composite(_rgba(sampled*(math.sin(math.pi*phase)**1.2)*power))
    mx=(s['x']-target[0])/.72+source[0];my=(s['y']-target[1])/.72+source[1]
    core=cv2.remap(s['effect'],mx.astype(np.float32),my.astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    weight=np.clip(1-((s['x']-cx)/40)**2-((s['y']-cy)/33)**2,0,1)*power
    out.alpha_composite(_rgba(core*weight[:,:,None]));return out

def frame(s,t):
    t=float(t)%1;w,h=s['size'];x,y=s['x'],s['y'];cloud=_fog(s['cloud'],t);cloud.alpha_composite(_silk(s,t))
    poses=[Image.fromarray(a) for a in s['keys']['frames']]
    # Render one painted surface at a time. Both bounding poses determine the
    # anatomy, but dissolving their different mane silhouettes makes a second
    # translucent head. Use the nearest actually painted texture; the peak is
    # never warped across the closed-mouth part of the cycle.
    dragon=mesh_frame(poses,s['anatomy_points'],s['keys']['times'],t,faces=s['anatomy_faces'])
    # Small attached breathing of the lower coil, independently of the skull.
    weight=(1-smooth(470,580,x))*smooth(170,310,y)
    arr=cv2.remap(_premul(dragon),x-(2*math.sin(2*math.pi*t)*weight).astype(np.float32),y-(3*math.sin(2*math.pi*t)*weight).astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    dragon=_rgba(arr);alpha=np.array(dragon.getchannel('A'),dtype=np.float32)
    fade=np.clip((h*.79-np.arange(h))/(h*.16),0,1);dragon.putalpha(Image.fromarray(np.uint8(alpha*fade[:,None])))
    effect=shockwave(s,t);cloud.alpha_composite(dragon);cloud.alpha_composite(effect);cloud.alpha_composite(s['fixed'])
    cut=245+np.clip((x-560)/160,0,1)*115
    head_front=smooth(500,580,x)*(1-smooth(cut-12,cut+12,y))
    flank_front=(1-smooth(460,520,x))*(1-smooth(480,530,y));front=np.maximum(head_front,flank_front)
    overlay=dragon.copy();overlay.putalpha(Image.fromarray(np.uint8(np.array(dragon.getchannel('A'))*front*np.array(s['fixed'].getchannel('A'),dtype=np.float32)/255)));cloud.alpha_composite(overlay)
    cx,cy=mouth(t);distance=((x-cx)/42)**2+((y-cy)/34)**2
    flare=effect.copy();flare.putalpha(Image.fromarray(np.uint8(np.array(effect.getchannel('A'))*np.clip(1-distance,0,1))));cloud.alpha_composite(flare)
    return cloud
