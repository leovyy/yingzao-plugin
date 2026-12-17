"""A real sword strike drives four deforming calligraphic glyphs and gate leaves."""
import math
import numpy as np
from PIL import Image,ImageFilter,ImageDraw


def reference_palette(image):
    """Preserve every alpha/outline pixel; tune ice-white/navy toward measured cyan reference."""
    arr=np.array(image);rgb=arr[:,:,:3].astype(float)/255;r,g,b=rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
    blue=(b>r*1.10)&(b>=g*.98);white=(rgb.max(axis=2)-rgb.min(axis=2)<.22)&(rgb.mean(axis=2)>.58)
    out=rgb.copy();out[:,:,1][blue]=np.minimum(1,g[blue]*1.18+.05);out[:,:,2][blue]=np.minimum(1,b[blue]*1.06+.02)
    out[:,:,0][white]*=.84;out[:,:,1][white]=np.minimum(1,g[white]*1.015);out[:,:,2][white]=np.minimum(1,b[white]*1.03)
    arr[:,:,:3]=np.uint8(np.clip(out,0,1)*255)
    return Image.fromarray(arr)


def load_layers(paths,size):
    if set(paths)!={'letters','gate','sword'}:raise ValueError('剑字联动须有字标、双门和真实实剑三层。')
    layers={}
    for key,path in paths.items():
        with Image.open(path) as im:
            if im.size!=size:raise ValueError('三层原生尺寸不一致，不能静默缩放。')
            im=im.convert('RGBA')
        alpha=np.array(im.getchannel('A'))
        if not alpha.max() or alpha.min()!=0:raise ValueError('三层须真实透明。')
        layers[key]=reference_palette(im)
    ow,oh=size;w=ow;h=round(oh*.703125)
    # Preserve original source files and aspect ratio. Explicitly contain complete
    # alpha bounds in a named composition slot, including deformation safety.
    target=(round(w*.065),round(h*.34),round(w*.87),round(h*.61))
    letter_box=layers['letters'].getchannel('A').getbbox()
    factor=min(target[2]/(letter_box[2]-letter_box[0]),target[3]/(letter_box[3]-letter_box[1]))
    scaled=layers['letters'].crop(letter_box).resize((max(1,round((letter_box[2]-letter_box[0])*factor)),max(1,round((letter_box[3]-letter_box[1])*factor))),Image.Resampling.LANCZOS)
    px=target[0]+(target[2]-scaled.width)//2;py=target[1]+(target[3]-scaled.height)//2
    letter_canvas=Image.new('RGBA',(w,h));letter_canvas.alpha_composite(scaled,(px,py))
    profile=np.array(layers['letters'].getchannel('A')).sum(axis=0)
    cuts=[0]
    for center in (.25,.5,.75):
        lo=max(cuts[-1]+1,round(ow*(center-.06)));hi=round(ow*(center+.06))
        cuts.append(lo+int(np.argmin(profile[lo:hi])))
    cuts.append(ow)
    glyphs=[]
    for i in range(4):
        left=max(px,px+round((cuts[i]-letter_box[0])*factor))
        right=min(px+scaled.width,px+round((cuts[i+1]-letter_box[0])*factor))
        part=letter_canvas.crop((left,py,right,py+scaled.height))
        if not part.getbbox():raise ValueError('字标四字分区不完整。')
        glyphs.append(dict(image=part,x=left,y=py,index=i))
    layers['letters']=letter_canvas
    gate_box=layers['gate'].getchannel('A').getbbox();gate_target=(round(w*.48),round(h*.55))
    gf=min(gate_target[0]/(gate_box[2]-gate_box[0]),gate_target[1]/(gate_box[3]-gate_box[1]))
    gate_small=layers['gate'].crop(gate_box).resize((max(1,round((gate_box[2]-gate_box[0])*gf)),max(1,round((gate_box[3]-gate_box[1])*gf))),Image.Resampling.LANCZOS)
    gx=(w-gate_small.width)//2;gy=round(h*.02)
    gate=Image.new('RGBA',(w,h));gate.alpha_composite(gate_small,(gx,gy));layers['gate']=gate
    split=w//2;layers.update(left=gate.crop((0,0,split,h)),right=gate.crop((split,0,w,h)),
        size=(w,h),split=split,source_offset=[px,py],gate_offset=[gx,gy],
        glyphs=glyphs,glyph_cuts=cuts,sword_original=layers['sword'],sword_sha_file=str(paths['sword']),
        layout=dict(canvas=[w,h],letters=dict(source_alpha_rect=list(letter_box),uniform_scale=factor,placed_rect=[px,py,scaled.width,scaled.height],target_rect=list(target)),
                    gate=dict(source_alpha_rect=list(gate_box),uniform_scale=gf,placed_rect=[gx,gy,gate_small.width,gate_small.height]),
                    note='Explicit aspect-preserving composition; original source layers remain unchanged.'))
    return layers


def _ease(a,b,t):
    v=max(0,min(1,(t-a)/(b-a)));return v*v*(3-2*v)


def sword_pose(t,h):
    """Fixed-x vertical thrust, increasing spacing, impact hold and withdrawal."""
    anticipation=_ease(.10,.20,t)
    phase=max(0,min(1,(t-.20)/.15));drop=phase*phase
    withdraw=_ease(.52,.72,t)
    return dict(tip_y=h*.14-anticipation*h*.025+drop*h*.315-withdraw*h*.38,
                scale=.28,opacity=_ease(.02,.12,t)*(1-_ease(.58,.74,t)),x_offset=0,rotation=0)


def glyph_frame(part,t):
    original=part['image'];arr=np.array(original);hh,ww=arr.shape[:2];yy,xx=np.mgrid[:hh,:ww];i=part['index']
    # Strike travels across the actual brush strokes, then settles to the same rest shape.
    phase=t-.35-i*.018
    hit=math.exp(-((phase-.045)/.12)**2)*math.sin(max(0,phase)*math.pi*10)
    envelope=math.sin(math.pi*t)**2
    dy=(19*np.sin(xx/max(1,ww)*math.pi*1.5-i*.5)+6*np.sin(yy*.015+i))*hit
    dx=8*np.sin(yy*.012+xx*.01)*hit
    sx=np.rint(xx-dx).astype(int);sy=np.rint(yy-dy).astype(int)
    valid=(sx>=0)&(sx<ww)&(sy>=0)&(sy<hh);sx=np.clip(sx,0,ww-1);sy=np.clip(sy,0,hh-1)
    out=arr[sy,sx].copy();out[~valid]=0
    # Light follows existing ink contours; its wave bends within strokes, no flat scan bar.
    alpha=out[:,:,3]/255;lum=out[:,:,:3].mean(axis=2)/255
    ridge=np.maximum(0,lum-np.roll(lum,2,axis=0))
    travel=xx/max(1,ww)+.20*np.sin(yy*.025)-((t-.12-i*.045)/.55)
    line=np.exp(-(travel/.13)**2)*envelope
    energy=np.minimum(.60,(line*.42+ridge*.35)*alpha)
    rgb=out[:,:,:3].astype(float)
    rgb=rgb*(1-energy[:,:,None])+np.array([169,233,255])*energy[:,:,None]
    out[:,:,:3]=np.uint8(np.clip(rgb,0,255))
    return Image.fromarray(out),round(-12*hit)


def frame(layers,t):
    w,h=layers['size'];u=t%1;split=layers['split'];canvas=Image.new('RGBA',(w,h))
    opened=_ease(.35,.52,u)*(1-_ease(.76,1,u));dx=round(w*.045*opened)
    canvas.alpha_composite(layers['left'],(-dx,0));canvas.alpha_composite(layers['right'],(split+dx,0))
    for part in layers['glyphs']:
        glyph,dy=glyph_frame(part,u);canvas.alpha_composite(glyph,(part['x'],part['y']+dy))
    # Vertical thrust: real tip travels straight down from above, hits once,
    # pauses, then withdraws. The sword does not rotate or slide horizontally.
    source=layers['sword_original'];bbox=source.getchannel('A').getbbox();sprite=source.crop(bbox)
    pose=sword_pose(u,h);scale=pose['scale'];sprite=sprite.resize((max(1,round(sprite.width*scale)),max(1,round(sprite.height*scale))),Image.Resampling.LANCZOS)
    tip_y=pose['tip_y'];opacity=pose['opacity']
    sprite.putalpha(sprite.getchannel('A').point(lambda a:round(a*opacity)))
    swordcanvas=Image.new('RGBA',(w,h));swordcanvas.alpha_composite(sprite,(split-sprite.width//2,round(tip_y)-sprite.height))
    trail=Image.new('RGBA',(w,h));draw=ImageDraw.Draw(trail)
    if .25<=u<=.40:
        power=1-abs(u-.325)/.075;power=max(0,power)
        # Short vertical air-split converges on the actual physical sword tip.
        tip=round(tip_y);spread=round(w*.045*power)
        draw.polygon([(split,tip-110),(split-spread,tip-35),(split,tip+12),(split+spread,tip-35)],fill=(162,235,255,round(100*power)))
    if .35<=u<=.52:
        fade=(.52-u)/.17
        rx=round(w*.12*(1-fade*.5));ry=max(2,round(h*.025*(1-fade*.4)))
        draw.ellipse((split-rx,h*.43-ry,split+rx,h*.43+ry),outline=(224,247,255,round(200*fade)),width=3)
    gatecanvas=Image.new('RGBA',(w,h));gatecanvas.alpha_composite(layers['left'],(-dx,0));gatecanvas.alpha_composite(layers['right'],(split+dx,0))
    canvas=Image.alpha_composite(gatecanvas,trail);canvas=Image.alpha_composite(canvas,swordcanvas)
    for part in layers['glyphs']:
        glyph,dy=glyph_frame(part,u);canvas.alpha_composite(glyph,(part['x'],part['y']+dy))
    # The full golden guard and real blade remain visible during the downward hit.
    canvas=Image.alpha_composite(canvas,swordcanvas)
    return canvas
