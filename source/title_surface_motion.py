"""Animate a title's own flame material under a fixed glyph matte.

Material masks only control motion; they never remove a background by colour.
The source is immutable, full native canvas retained, with no letter movement.
"""
import math
import numpy as np
from PIL import Image, ImageFilter


def _blur(value, radius):
    return np.asarray(Image.fromarray(np.uint8(np.clip(value,0,1)*255)).filter(
        ImageFilter.GaussianBlur(radius)),dtype=np.float32)/255


def _ramp(value, low, high):
    x=np.clip((value-low)/(high-low),0,1)
    return x*x*(3-2*x)


def _sample(arr, x, y):
    """Bilinear premultiplied colour, transparent outside the canvas."""
    h,w=arr.shape[:2];inside=(x>=0)&(x<=w-1)&(y>=0)&(y<=h-1)
    x=np.clip(x,0,w-1);y=np.clip(y,0,h-1)
    ix=x.astype(np.int32);iy=y.astype(np.int32)
    jx=np.minimum(ix+1,w-1);jy=np.minimum(iy+1,h-1)
    fx=(x-ix)[...,None];fy=(y-iy)[...,None]
    return ((arr[iy,ix]*(1-fx)+arr[iy,jx]*fx)*(1-fy)+
            (arr[jy,ix]*(1-fx)+arr[jy,jx]*fx)*fy)*inside[...,None]


def setup(arr):
    h,w=arr.shape[:2];yy,xx=np.mgrid[:h,:w].astype(np.float32)
    rgb=arr[:,:,:3];a=arr[:,:,3];r,g,b=rgb.transpose(2,0,1)
    face=_ramp(g/(r+.001),.40,.75)*_ramp(b/(r+.001),.12,.38)*_ramp(r,.30,.70)
    guard=np.asarray(Image.fromarray(np.uint8(face*255)).filter(
        ImageFilter.MaxFilter(5)),dtype=np.float32)/255
    warm=_ramp((r-g)/(r+.001),.12,.48)*_ramp(r-b,.12,.45)
    motion=_blur(warm,1.2)*(1-guard)*.96
    premul=arr.copy();premul[:,:,:3]*=a[:,:,None]
    return dict(xx=xx,yy=yy,face=face,guard=guard,motion=motion,
                moving=premul*motion[:,:,None],retained=premul*(1-motion[:,:,None]),premul=premul,
                vx=w*.075*(.55+.45*np.sin(yy/max(12,h*.075)+xx/max(20,w*.3))),
                vy=h*.085*(.8+.2*np.sin(xx/max(10,w*.06))))


def frame(arr, state, t):
    """Overlap two transport phases to avoid a reset at the loop boundary."""
    t=float(t)%1;phase=2*math.pi*t
    xx,yy=state['xx'],state['yy'];h,w=xx.shape
    advected=np.zeros_like(arr)
    for offset in (0,.5):
        p=(t+offset)%1;weight=math.sin(math.pi*p)**2;travel=p-.5
        curl=np.sin(xx/max(12,w*.06)+yy/max(10,h*.04)-phase*2)
        x=xx-state['vx']*travel+curl*w*.007*math.sin(phase)
        y=yy+state['vy']*travel+np.cos(xx/max(12,w*.09)-phase)*h*.004
        advected+=np.asarray(_sample(state['moving'],x,y)*weight,dtype=np.float32)
    heat=.92+.18*np.sin(xx/max(12,w*.07)+yy/max(10,h*.045)-phase*2)
    advected[:,:,:3]*=heat[:,:,None]
    retained=state['retained'].copy()
    # Fine face texture moves under original glyph coverage, not its outline.
    sx=xx+w*.009*np.sin(yy/max(14,h*.09)-phase)
    sy=yy+h*.008*np.cos(xx/max(18,w*.12)-phase*2)
    material=np.asarray(_sample(state['premul'],sx,sy),dtype=np.float32)
    ma=material[:,:,3,None]
    rgb=np.divide(material[:,:,:3],np.maximum(ma,1e-6))
    original=arr[:,:,:3];rgb=np.where(ma>0.01,rgb,original)
    veins=.5+.5*np.sin(xx/max(13,w*.052)+yy/max(11,h*.041)-phase*2+
                         .8*np.sin(yy/max(10,h*.08)+phase))
    face=state['face'][:,:,None]
    face_colour=(original*.58+rgb*.42)*(.90+.19*veins[:,:,None])
    face_colour+=np.array([.10,.035,.004],dtype=np.float32)*veins[:,:,None]
    retained[:,:,:3]=(original*(1-face)+face_colour*face)*retained[:,:,3,None]
    out=retained+advected*(1-retained[:,:,3,None])
    alpha=np.clip(out[:,:,3],0,1)
    visible=np.divide(out[:,:,:3],np.maximum(alpha[:,:,None],1e-6))
    rgba=np.dstack((np.clip(visible,0,1),alpha))
    return Image.fromarray(np.uint8(np.round(rgba*255)),'RGBA')
