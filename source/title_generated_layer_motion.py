"""Animate independently generated RGBA layers; never cut a title into parts.

The particle sheet is a purpose-generated sprite library, not pieces cropped
from the original title. Fixed foreground, flowing fog and attached foliage
have distinct motion ownership.
"""
import hashlib,math
from pathlib import Path
import cv2
import numpy as np
from PIL import Image,ImageFilter

def _load(path,size):
    with Image.open(path) as raw:
        image=raw.convert('RGBA');original=image.size
    if abs(original[0]/original[1]/(size[0]/size[1])-1)>.04:raise ValueError('Generated layer canvas differs; inspect instead of silently reframing.')
    if image.getchannel('A').getextrema()[0]!=0:raise ValueError('Generated animation layers require transparent exteriors.')
    return image.resize(size,Image.Resampling.LANCZOS),dict(file=str(Path(path).resolve()),sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),raw_size=list(original),native_size=list(size),normalization='explicit full-canvas resize, no recentering or semantic colour removal')

def _premul(image):
    arr=np.asarray(image,dtype=np.float32)/255;arr=arr.copy();arr[:,:,:3]*=arr[:,:,3,None];return arr

def _unpremul(arr):
    out=arr.copy();out[:,:,:3]=np.divide(out[:,:,:3],np.maximum(out[:,:,3,None],1e-6));return Image.fromarray(np.uint8(np.rint(np.clip(out,0,1)*255)),'RGBA')

def _remap(arr,x,y):return cv2.remap(arr,x.astype(np.float32),y.astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)

def prepare(paths,size,bones):
    if set(paths)!={'fog','foreground','leaves','petals'}:raise ValueError('Need actual generated fog, fixed foreground, attached leaves and particle sheet.')
    size=tuple(size);loaded={};proof={}
    for key in ('fog','foreground','leaves'):loaded[key],proof[key]=_load(paths[key],size)
    with Image.open(paths['petals']) as raw:sheet=raw.convert('RGBA')
    if sheet.getchannel('A').getextrema()[0]!=0:raise ValueError('Particle library must have real transparent gaps.')
    particles=[];cw,ch=sheet.width//6,sheet.height//4
    for row in range(4):
        for col in range(6):
            cell=sheet.crop((col*cw,row*ch,(col+1)*cw,(row+1)*ch));alpha=np.array(cell.getchannel('A'));ys,xs=np.where(alpha>=24)
            if len(xs)<64:raise ValueError('Generated particle sheet has an empty cell.')
            box=(max(0,int(xs.min())-5),max(0,int(ys.min())-5),min(cw,int(xs.max())+6),min(ch,int(ys.max())+6));particles.append(cell.crop(box))
    proof['petals']=dict(file=str(Path(paths['petals']).resolve()),sha256=hashlib.sha256(Path(paths['petals']).read_bytes()).hexdigest(),raw_size=list(sheet.size),grid=[6,4],sprites=24,operation='sprite-sheet export; no original-title cutouts')
    w,h=size;y,x=np.mgrid[:h,:w].astype(np.float32);bx=np.zeros((h,w),np.float32);by=bx.copy();influences=[]
    for i,bone in enumerate(bones):
        root=np.asarray(bone['root'],np.float32);tip=np.asarray(bone['tip'],np.float32);axis=tip-root;length=float(np.linalg.norm(axis));direction=axis/max(length,1)
        dx=x-root[0];dy=y-root[1];u=(dx*direction[0]+dy*direction[1])/max(length,1);distance=np.abs(dx*(-direction[1])+dy*direction[0]);width=float(bone.get('width',length*.55))
        weight=np.exp(-(distance/max(width,1))**4)*np.clip(u,0,1)**2*np.clip((1.2-u)/.2,0,1);weight*=np.clip((length*1.3-np.sqrt(dx*dx+dy*dy))/(length*.2),0,1)
        influences.append((weight,-direction[1],direction[0],bone.get('amplitude',8),bone.get('phase',i*.73),np.clip(u,0,1)))
    anchor_guard=np.ones((h,w),np.float32)
    for bone in bones:
        rx,ry=bone['root'];anchor_guard*=np.clip(((x-rx)**2+(y-ry)**2)/100,0,1)
    return dict(size=size,x=x,y=y,fog=_premul(loaded['fog']),foreground=loaded['foreground'],leaves=_premul(loaded['leaves']),particles=particles,influences=influences,anchor_guard=anchor_guard,proof=dict(renderer='independently-generated-layer-motion-1',inputs=proof,bones=bones,particles=dict(count=32,direction='upper-right',original_title_cutouts=False),loop_seconds=2,video_generation_model=False))

def _fog(s,t):
    p=2*math.pi*t;x,y=s['x'],s['y'];w,h=s['size'];out=np.zeros_like(s['fog']);strength=s.get('fluid_strength',1)
    # Overlapping source transport phases have complementary sin-squared
    # weights. A phase resets only when fully invisible; no visible loop jump.
    for offset in (0,.5):
        q=(t+offset)%1;weight=math.sin(math.pi*q)**2
        dx=((q-.5)*100+16*(np.sin(p+x/(w/6))-np.sin(x/(w/6))))*(w/1920)
        dy=(-(q-.5)*34+12*(np.sin(p+y/(h/5.2)+x/(w/4.68))-np.sin(y/(h/5.2)+x/(w/4.68))))*(h/832)
        dx*=strength;dy*=strength
        out+=_remap(s['fog'],x-dx,y-dy)*weight
    return _unpremul(out)

def _leaves(s,t):
    p=2*math.pi*t;x,y=s['x'],s['y'];dx=np.zeros_like(x);dy=dx.copy();weights=dx.copy()
    for weight,nx,ny,amplitude,phase,u in s['influences']:
        bend=amplitude*(math.sin(p+phase)+.22*np.sin(p*2+phase-u*.9))*weight
        dx+=bend*nx;dy+=bend*ny;weights+=weight
    scale=np.maximum(weights,1);dx=dx/scale*s['anchor_guard'];dy=dy/scale*s['anchor_guard']
    return _unpremul(_remap(s['leaves'],x-dx,y-dy))

def _particle(s,i,t):
    w,h=s['size'];life=(t+i*.618033988749895)%1;fade=min(1,life/.12)*min(1,(1-life)/.12);fade=fade*fade*(3-2*fade)
    group=i%4;anchor=(.07+((i*.381966)%1)*.86)*w
    lane=(.11+.10*((i*.73)%1)) if group<2 else (.83+.08*((i*.67)%1))
    x=anchor+(life-.5)*300*w/1920;y=lane*h-(life-.5)*110*h/832+14*h/832*math.sin(2*math.pi*life+i)
    front=i%5==0;target=((86 if front else 46)+(i%4)*7)*w/1920
    image=s['particles'][(i*7)%24];scale=target/max(image.size);flip=.45+.55*abs(math.cos(2*math.pi*life+i*.83))
    image=image.resize((max(2,round(image.width*scale*flip)),max(2,round(image.height*scale))),Image.Resampling.LANCZOS)
    image=image.rotate(i*47+life*170,resample=Image.Resampling.BICUBIC,expand=True)
    image.putalpha(image.getchannel('A').point(lambda a:round(a*fade*(.9 if front else .82))))
    return image,(round(x-image.width/2),round(y-image.height/2)),front

def frame(s,t):
    t=float(t)%1;canvas=_fog(s,t);front=[]
    for i in range(32):
        image,position,is_front=_particle(s,i,t)
        if is_front:front.append((image,position))
        else:canvas.alpha_composite(image,position)
    canvas.alpha_composite(_leaves(s,t));canvas.alpha_composite(s['foreground'])
    for image,position in front:canvas.alpha_composite(image,position)
    # Transparent safety edge; no material colour classifier removes content.
    arr=np.array(canvas);arr[[0,-1],:]=0;arr[:,[0,-1]]=0
    return Image.fromarray(arr,'RGBA')
