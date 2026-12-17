"""Whole-keyframe art direction plus source-bound independent animation layers.

The original complete generated keyframes remain pose/design references.
Only the independently generated dragon is interpolated; the title and crown
never enter an optical-flow mask, preventing retained mouths and frame seams.
"""
import math,json
import cv2
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw,ImageFilter
from title_generated_layer_motion import _load,_premul,_fog
from title_landmark_motion import frame as landmark_frame

# Corresponding eyes, muzzle, mouth corner, jaw, throat and coil points were
# inspected on the actual normalized generated poses, not inferred from flow.
DRAGON_POINTS=[
 [(718,166),(812,196),(824,211),(692,212),(759,277),(730,317),(646,273),(682,246),(380,200),(296,330),(420,387),(500,510),(350,600),(400,100),(220,240)],
 [(741,156),(813,182),(826,198),(713,189),(812,211),(788,235),(659,247),(704,214),(382,230),(300,360),(420,462),(490,570),(300,650),(380,78),(175,235)],
 [(702,84),(807,79),(825,105),(677,124),(771,225),(757,267),(619,214),(672,163),(387,194),(310,340),(430,405),(550,525),(385,650),(370,60),(170,230)],
 [(734,239),(792,281),(805,296),(702,270),(777,309),(757,332),(639,298),(685,291),(380,190),(320,345),(420,397),(490,525),(375,585),(370,70),(210,240)]
]

def prepare(paths,folder,size=(1920,832)):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);inputs=folder/'normalized-inputs';inputs.mkdir(exist_ok=True)
    fixed,fp=_load(paths['fixed'],size);clouds,cp=_load(paths['clouds'],size);silk,sp=_load(paths['silk'],size);effect,ep=_load(paths['roar_effect'],size);poses=[];proof=[]
    for i,path in enumerate(paths['dragon_keys']):
        image,record=_load(path,size);target=inputs/f'dragon-{i}.png';image.save(target);poses.append(image);proof.append(record)
    y,x=np.mgrid[:size[1],:size[0]].astype('float32')
    # A dense transparent perimeter constrains thin-plate extrapolation: the
    # independently generated mane must not fold body texels into the sky.
    anchors=[(x,0) for x in range(0,1921,160)]+[(x,832) for x in range(0,1921,160)]+[(0,y) for y in (160,320,480,640)]+[(1920,y) for y in (160,320,480,640)]+[(1150,450),(1000,750)]
    points=np.array([p+anchors for p in DRAGON_POINTS],dtype=float)*np.array(size)/[1920,832]
    state=dict(size=tuple(size),fixed=fixed,cloud=dict(size=tuple(size),x=x,y=y,fog=_premul(clouds),fluid_strength=1.6),dragon=poses,points=points,silk=_premul(silk),effect=_premul(effect),x=x,y=y)
    state['proof']=dict(renderer='whole-keyframe-and-generated-layer-hybrid-3',fixed=fp,clouds=cp,silk=sp,roar_effect=ep,dragon_keyframes=proof,pose_times=[0,.20,.43,.73],anatomy_points=points.tolist(),dragon_texture_source_index=2,dragon_texture_crossfade=False,fixed_foreground_transforms=0,method='actual complete keyframe art direction and four painted anatomy poses + persistent generated peak-dragon texture warped through those poses + pure cloud transport + single-surface silk warp + selected painted volumetric roar effect',whole_scene_optical_flow=False,procedural_roar_replacement=False,video_generation_model=False)
    (folder/'hybrid-motion-source.json').write_text(json.dumps(state['proof'],ensure_ascii=False,indent=2),'utf-8');return state

def _mouth(t):
    times=[0,.20,.43,.73];anchors=[(780,250),(790,210),(785,180),(780,290)];i=max(j for j,v in enumerate(times) if v<=t);j=(i+1)%4;end=times[j] if j else 1;u=(t-times[i])/(end-times[i]);return tuple(a*(1-u)+b*u for a,b in zip(anchors[i],anchors[j]))

def _rgba(premul):
    rgba=premul.copy();rgba[:,:,:3]/=np.maximum(rgba[:,:,3,None],1e-6)
    return Image.fromarray(np.uint8(np.rint(np.clip(rgba,0,1)*255)))

def _silk(s,t):
    w,h=s['size'];p=2*math.pi*t;x,y=s['x'],s['y']
    # One continuous opaque surface, not two shifted transparent copies.
    root=np.clip((x-w*.64)/(w*.30),0,1);bottom=np.clip((y-h*.50)/(h*.32),0,1)
    weight=np.maximum(root,bottom*.55)
    dx=w*.012*weight*(math.sin(p)+.4*np.sin(p*2+y/h*3))
    dy=h*.043*weight*(np.sin(p-x/w*5)+.3*np.sin(2*p+x/w*3))
    return _rgba(cv2.remap(s['silk'],x-dx.astype(np.float32),y-dy.astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT))

def _shockwave(s,t):
    w,h=s['size'];phase=(t-.25)/.43
    if not 0<phase<1:return Image.new('RGBA',(w,h))
    power=math.sin(math.pi*phase)**1.4;growth=.58+.30*phase
    # Preserve the selected painted pressure sheets, glow and embers. Match
    # their painted origin to the moving mouth, and render in front of crown.
    source=np.array([735*w/1920,215*h/832]);cx,cy=_mouth(t);target=np.array([cx*w/1920,cy*h/832])
    mx=(s['x']-target[0])/growth+source[0];my=(s['y']-target[1])/growth+source[1]
    sampled=cv2.remap(s['effect'],mx.astype(np.float32),my.astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    sampled*=power
    return _rgba(sampled)

def frame(s,t):
    t=float(t)%1;cloud=_fog(s['cloud'],t);cloud.alpha_composite(_silk(s,t))
    dragon=landmark_frame(s['dragon'],s['points'],[0,.20,.43,.73],t,texture_source=2)
    # The generated lower continuation is intentionally hidden under the fixed
    # plaque/cloud base, rather than exposed as a new long dangling tail.
    alpha=np.array(dragon.getchannel('A'),dtype='float32');height=alpha.shape[0]
    fade=np.clip((height*.79-np.arange(height))/(height*.16),0,1)
    dragon.putalpha(Image.fromarray(np.uint8(alpha*fade[:,None])))
    effect=_shockwave(s,t)
    cloud.alpha_composite(dragon);cloud.alpha_composite(effect);cloud.alpha_composite(s['fixed'])
    # The complete reference keyframes put the head in front of the crown,
    # while the coiled neck remains behind the lettering. Restore that actual
    # depth order with the current dragon pose, never a frozen old mouth.
    h,w=alpha.shape;y,x=np.mgrid[:h,:w].astype(np.float32);x*=1920/w;y*=832/h
    def smooth(a,b,v):
        u=np.clip((v-a)/(b-a),0,1);return u*u*(3-2*u)
    cut=245+np.clip((x-560)/160,0,1)*115
    head_front=smooth(500,580,x)*(1-smooth(cut-12,cut+12,y))
    # The reference also places the glowing left coil over the plaque edge.
    # Keeping it behind the new plate would wrongly erase its signature red burst.
    flank_front=(1-smooth(460,520,x))*(1-smooth(480,530,y))
    front=np.maximum(head_front,flank_front)
    foreground_alpha=np.array(s['fixed'].getchannel('A'),dtype=np.float32)/255
    overlay=dragon.copy();overlay.putalpha(Image.fromarray(np.uint8(np.array(dragon.getchannel('A'))*front*foreground_alpha)))
    cloud.alpha_composite(overlay)
    # Like the selected complete keyframe, pressure sheets travel behind the
    # crown. Only their mouth-origin flare is in front of the current dragon.
    cx,cy=_mouth(t);distance=((x-cx)/42)**2+((y-cy)/34)**2
    flare=effect.copy();flare.putalpha(Image.fromarray(np.uint8(np.array(effect.getchannel('A'))*np.clip(1-distance,0,1))))
    cloud.alpha_composite(flare)
    return cloud
