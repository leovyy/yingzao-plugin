"""Native transparent title parts with explicit sword-opening choreography. v2 full motion bounds."""
import math
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw,ImageFilter


def load_layers(paths,size):
    if set(paths)!={'letters','gate'}:raise ValueError('称号分层必须有字标与天门。')
    layers={}
    for key,path in paths.items():
        with Image.open(path) as image:
            if image.size!=size:raise ValueError('分层原生尺寸不一致，不能静默缩放。')
            value=image.convert('RGBA')
        alpha=value.getchannel('A')
        if not alpha.getbbox() or alpha.getextrema()[0]!=0:raise ValueError('分层需要真实透明alpha。')
        layers[key]=value
    ow,h=size;gutter=round(ow*.12);w=ow+2*gutter;size=(w,h)
    for key in ('letters','gate'):
        enlarged=Image.new('RGBA',size);enlarged.alpha_composite(layers[key],(gutter,0));layers[key]=enlarged
    split=w//2
    # Explicit native-pixel montage: elevate gate crown behind the letter baseline.
    gate=Image.new('RGBA',size);gate.alpha_composite(layers['gate'],(0,-round(h*.16)));layers['gate']=gate
    left=gate.crop((0,0,split,h));right=gate.crop((split,0,w,h))
    if not left.getbbox() or not right.getbbox():raise ValueError('双门扇未完整返回。')
    layers.update(left=left,right=right,size=size,split=split,source_offset=[gutter,0],gate_offset=[gutter,-round(h*.16)])
    return layers


def frame(layers,t):
    w,h=layers['size'];split=layers['split'];u=t%1
    # Continuous full-loop timeline: draw sword, strike, open, hold, reclose.
    def ease(a,b,x):
        v=max(0,min(1,(x-a)/(b-a)));return v*v*(3-2*v)
    opened=ease(.16,.46,u)*(1-ease(.70,1,u))
    dx=round(w*.105*opened)
    canvas=Image.new('RGBA',(w,h))
    # Inward-facing independent leaves move toward outer sides, within the canvas.
    canvas.alpha_composite(layers['left'],(-dx,0))
    canvas.alpha_composite(layers['right'],(split+dx,0))
    effect=Image.new('RGBA',(w,h));d=ImageDraw.Draw(effect)
    # A physical blade descends from the top to cleave the gate, then retracts.
    strength=math.sin(math.pi*u)**2
    progress=ease(.04,.27,u);tip=round(h*(.12+.44*progress))
    blade_w=max(2,round(w*.006));cx=split
    if strength>.002:
        top=round(h*.08)
        d.polygon([(cx,tip+16),(cx-blade_w,tip-20),(cx-blade_w,top),(cx,top-12),(cx+blade_w,top),(cx+blade_w,tip-20)],fill=(204,246,255,round(245*strength)))
        d.line((cx,top,cx,tip),fill=(249,255,255,round(255*strength)),width=2)
        d.line((cx-20,top+12,cx+20,top+12),fill=(195,159,91,round(220*strength)),width=3)
    # The newly revealed seam lights the opening itself; no horizontal sweep.
    if opened>.001:
        arr=np.zeros((h,w,4),np.uint8);yy,xx=np.mgrid[:h,:w]
        energy=np.exp(-((xx-cx)/(8+dx*.4))**2)*np.exp(-((yy-h*.36)/(h*.23))**4)*opened*.26
        arr[:,:,:3]=[71,175,230];arr[:,:,3]=np.uint8(energy*255)
        canvas=Image.alpha_composite(canvas,Image.fromarray(arr))
    canvas=Image.alpha_composite(canvas,effect)
    # Letter pixels stay fixed and sharp. The outline is never warped or scaled.
    canvas=Image.alpha_composite(canvas,layers['letters'])
    return canvas
