"""Non-destructive light conducts along an annotated real blade and brush veins.

The source supplies every shape. No sword or glyph is pasted, warped or moved.
"""
import math
from collections import deque
import numpy as np
from PIL import Image


def prepare(source,*,sword_polygon,glyph_rects,contacts):
    from PIL import ImageDraw
    image=Image.open(source).convert('RGBA');base=np.array(image);h,w=base.shape[:2]
    if len(glyph_rects)!=4 or len(contacts)!=4:raise ValueError('Four explicit glyph regions and real contacts required.')
    mask=Image.new('L',(w,h));ImageDraw.Draw(mask).polygon([tuple(p) for p in sword_polygon],fill=255)
    alpha=base[:,:,3]/255;rgb=base[:,:,:3].astype(float)/255
    sword=(np.array(mask)>0)*(alpha>.05)
    # Light is gated by real visible crystalline/gold texture, not a wide band.
    lum=rgb.mean(axis=2);edge=np.maximum.reduce([abs(lum-np.roll(lum,2,a)) for a in (0,1)])
    gold=(rgb[:,:,0]>rgb[:,:,2]*1.08)&(rgb[:,:,1]>.30)
    veins=np.minimum(1,.42+edge*3.0+gold*.30)
    maps=[];metadata=[]
    for rect,point in zip(glyph_rects,contacts):
        x,y,rw,rh=rect
        if min(x,y)<0 or rw<=0 or rh<=0 or x+rw>w or y+rh>h:raise ValueError('Glyph annotation outside actual source.')
        # Reduced grid traces the connected physical brush body, then the full
        # native texture gates the final highlight. Disconnected stroke islands
        # receive their own nearest true contact-side seed, never a fake fill.
        scale=max(1,round(max(rw,rh)/150));small=np.array(Image.fromarray(np.uint8(alpha[y:y+rh,x:x+rw]*255)).resize((max(1,rw//scale),max(1,rh//scale)),Image.Resampling.BOX))>96
        sh,sw=small.shape;dist=np.full((sh,sw),np.inf);unseen=small.copy();components=0
        cy=(point[1]-y)/scale;cx=(point[0]-x)/scale
        for sy,sx in zip(*np.where(small)):
            if not unseen[sy,sx]:continue
            components+=1;component=[];q=deque([(int(sy),int(sx))]);unseen[sy,sx]=False
            while q:
                py,px=q.popleft();component.append((py,px))
                for dy,dx in ((-1,0),(1,0),(0,-1),(0,1)):
                    ny,nx=py+dy,px+dx
                    if 0<=ny<sh and 0<=nx<sw and unseen[ny,nx]:unseen[ny,nx]=False;q.append((ny,nx))
            seed=min(component,key=lambda p:(p[0]-cy)**2+(p[1]-cx)**2)
            dist[seed]=math.hypot(seed[0]-cy,seed[1]-cx);q=deque([seed])
            while q:
                py,px=q.popleft()
                for dy,dx in ((-1,0),(1,0),(0,-1),(0,1)):
                    ny,nx=py+dy,px+dx
                    if 0<=ny<sh and 0<=nx<sw and small[ny,nx] and dist[ny,nx]>dist[py,px]+1:dist[ny,nx]=dist[py,px]+1;q.append((ny,nx))
        finite=dist[np.isfinite(dist)];maximum=float(np.quantile(finite,.97)) if len(finite) else 1
        norm=np.nan_to_num(dist/max(maximum,1),posinf=3)
        enlarged=np.array(Image.fromarray(norm.astype('float32')).resize((rw,rh),Image.Resampling.BILINEAR))
        field=np.full((h,w),3,dtype=float);field[y:y+rh,x:x+rw]=enlarged
        valid=np.zeros((h,w),float)
        py,px=np.mgrid[:rh,:rw]
        feather=np.clip(np.minimum.reduce([px+.5,rw-px-.5,py+.5,rh-py-.5])/12,0,1)
        valid[y:y+rh,x:x+rw]=(alpha[y:y+rh,x:x+rw]>.05)*feather
        maps.append((field,valid));metadata.append(dict(rect=rect,contact=point,physical_components=components,grid_scale=scale))
    return dict(base=base,rgb=rgb,alpha=alpha,sword=sword,gold=gold,veins=veins,glyphs=maps,metadata=metadata)


def frame(state,t):
    base=state['base'];rgb=state['rgb'];h,w=base.shape[:2];yy,xx=np.mgrid[:h,:w]
    # A finite blade charge reaches the four contacts; it never becomes a
    # screen-wide shine stripe. The last three frames hold the unwarped artwork.
    envelope=math.sin(math.pi*min(1,t/.84))**2 if t<.84 else 0
    bladefront=t/.60*w
    blade=np.exp(-((xx-bladefront)/(w*.055))**2)*state['sword']*.60*envelope
    light=blade.copy()
    for i,(distance,mask) in enumerate(state['glyphs']):
        contact=.15+i*.115;age=t-contact
        if 0<age<.36:
            travel=age/.25;wave=np.exp(-((distance-travel)/.17)**2)*math.sin(math.pi*min(1,age/.36))**.5
            light+=wave*mask*state['veins']*.96
    light=np.clip(light,0,.86)*(state['alpha']>.05)
    ice=np.array([.66,.94,1.0]);gold=np.array([1.0,.83,.48])
    target=np.where(state['gold'][:,:,None],gold,ice)
    # Illumination adds to the original pigment instead of replacing the art.
    result=rgb+(target-rgb)*light[:,:,None]
    out=base.copy();active=light>1e-8;out[:,:,:3][active]=np.uint8(np.clip(result[active],0,1)*255)
    out[:,:,3]=base[:,:,3]
    if t>=.84 or t==0:return Image.fromarray(base)
    return Image.fromarray(out)
