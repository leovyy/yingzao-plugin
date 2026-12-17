"""Local sword/gate animation; native glyph geometry stays fixed, no sweep band."""
import math
import numpy as np
from PIL import Image

def envelope(t,start,end):
    phase=(t-start)/(end-start)
    return math.sin(math.pi*phase)**2 if 0<phase<1 else 0.

def layer(shape,t,source_rect,padding,source_size):
    h,w=shape[:2];yy,xx=np.mgrid[:h,:w]
    # Semantic anchors use original canvas coordinates, adjusted only for trim/pad.
    x=(xx-padding+source_rect[0])/source_size[0]
    y=(yy-padding+source_rect[1])/source_size[1]
    charge=envelope(t,0,.32);strike=envelope(t,.20,.46);opening=envelope(t,.34,.86)
    # A subtle cyclic energy trace keeps every actual frame distinct, including
    # the resting phase, without a horizontal scan or a frozen duplicate frame.
    energy=np.exp(-((y-(.72-.12*(x-.1)/.8))/.004)**2)*((x>.10)&(x<.91))*(.018+.012*math.sin(2*math.pi*t))
    line=.72-.12*(x-.1)/.8
    blade=np.exp(-((y-line)/.0035)**2)*((x>.10)&(x<.91))
    energy+=blade*(charge*.12+strike*.85)
    # The already painted split arch behind the last two glyphs opens in light.
    cx=.80;cy=.46
    radius=np.sqrt(((x-cx)/.13)**2+((y-cy)/.19)**2)
    arch=np.exp(-((radius-1)/.035)**2)*(y<cy)*((abs(x-cx)>.025))
    energy+=arch*opening*.65
    crack=np.exp(-((x-cx)/(.002+.009*opening))**2)*((y>.28)&(y<.52))
    energy+=crack*opening*.65
    # Independent outward ice motes follow the gate opening, not a horizontal scan.
    if .34<t<.88:
        life=(t-.34)/.54
        for i in range(12):
            angle=2*math.pi*i/12+.2
            px=cx+(.03+.15*life)*math.cos(angle)
            py=cy+(.03+.15*life)*math.sin(angle)
            mote=np.exp(-((x-px)/.0025)**2-((y-py)/.004)**2)
            energy+=mote*math.sin(math.pi*life)**2*.6
    energy=np.clip(energy,0,.85)
    result=np.zeros((h,w,4),dtype=np.float32)
    result[:,:,:3]=[.42,.86,1];result[:,:,3]=energy
    return Image.fromarray(np.uint8(result*255))

def glyph_light(arr,t):
    """Brief local energy on cool material, with no displacement of strokes."""
    energy=envelope(t,.12,.48)
    yy,xx=np.mgrid[:arr.shape[0],:arr.shape[1]]
    cool=(arr[:,:,2]>arr[:,:,0]*1.12)&(arr[:,:,3]>.15)
    veins=(.5+.5*np.sin(xx*.11+yy*.16))**8
    effect=np.zeros_like(arr);effect[:,:,:3]=[.68,.92,1]
    effect[:,:,3]=veins*cool*arr[:,:,3]*energy*.30
    return Image.fromarray(np.uint8(effect*255))

def gate_material(base,t,source_rect,padding,source_size):
    """Move only the upper split-gate painting, leaving the title glyphs fixed."""
    arr=np.array(base.convert('RGBA'),dtype=np.float32)/255;h,w=arr.shape[:2];yy,xx=np.mgrid[:h,:w]
    x=(xx-padding+source_rect[0])/source_size[0]
    y=(yy-padding+source_rect[1])/source_size[1]
    opening=envelope(t,.34,.86)
    if not opening:return base
    # A feathered displacement field avoids a rectangular cut edge. Below the
    # upper arch (y=.405) displacement is exactly zero, protecting every glyph.
    def smooth(value):
        value=np.clip(value,0,1);return value*value*(3-2*value)
    mask=smooth((x-.64)/.035)*smooth((.94-x)/.035)*smooth((y-.26)/.035)*smooth((.405-y)/.045)
    sx=np.clip(xx-np.sign(x-.80)*opening*source_size[0]*.024*mask,0,w-1)
    sy=np.clip(yy+opening*source_size[1]*.008*mask,0,h-1)
    x0=sx.astype(int);y0=sy.astype(int);x1=np.minimum(x0+1,w-1);y1=np.minimum(y0+1,h-1)
    fx=(sx-x0)[:,:,None];fy=(sy-y0)[:,:,None]
    premul=arr.copy();premul[:,:,:3]*=premul[:,:,3:4]
    moved=(premul[y0,x0]*(1-fx)*(1-fy)+premul[y0,x1]*fx*(1-fy)+premul[y1,x0]*(1-fx)*fy+premul[y1,x1]*fx*fy)
    moved[:,:,:3]=np.divide(moved[:,:,:3],moved[:,:,3:4],out=np.zeros_like(moved[:,:,:3]),where=moved[:,:,3:4]>0)
    return Image.fromarray(np.uint8(np.clip(np.rint(moved*255),0,255)))
