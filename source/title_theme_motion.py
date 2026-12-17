"""Periodic, source-bound material animation. Never moves or redraws lettering."""
import math
import numpy as np
from PIL import Image,ImageDraw,ImageFilter

PROFILES=('sword_energy','moon_mist','dragon_glow','sword_royal','moon_royal','dragon_royal')

def prepare(image,profile,strength=1):
    if profile not in PROFILES or not isinstance(strength,(int,float)) or isinstance(strength,bool) or not .2<=strength<=1.5:raise ValueError('Unsupported title material profile or strength')
    base=np.array(image.convert('RGBA'));h,w=base.shape[:2];rgb=base[:,:,:3].astype(np.float32)/255
    y,x=np.mgrid[:h,:w].astype(np.float32);x/=w;y/=h
    # Explicit conservative lettering regions, declared for the inspected layout.
    protected=(x>.23)&(x<.78)&(y>.39)&(y<.79)
    castle=(x>.20)&(x<.37)&(y>.09)&(y<.32) if profile=='moon_royal' else np.zeros_like(protected)
    protected|=castle
    alpha=base[:,:,3]/255;visible=alpha>.1
    blue=(rgb[:,:,2]>rgb[:,:,0]*1.08)&(rgb[:,:,2]>rgb[:,:,1]*.95)
    purple=(rgb[:,:,2]>rgb[:,:,1]*1.2)&(rgb[:,:,0]>rgb[:,:,1]*1.2)
    gold=(rgb[:,:,0]>rgb[:,:,2]*1.18)&(rgb[:,:,1]>rgb[:,:,2]*1.05)
    red=(rgb[:,:,0]>rgb[:,:,1]*1.45)&(rgb[:,:,0]>rgb[:,:,2]*1.4)
    masks=dict(blue=blue,purple=purple,gold=gold,red=red)
    for k in masks:masks[k]=masks[k]*visible*(~protected)
    distance=np.maximum.reduce((.23-x,x-.78,.39-y,y-.79,np.zeros_like(x)))
    guard=np.clip(distance/.045,0,1);guard=guard*guard*(3-2*guard)
    if profile=='moon_royal':
        distance=np.maximum.reduce((.20-x,x-.37,.09-y,y-.32,np.zeros_like(x)))
        feature=np.clip(distance/.035,0,1);guard*=feature*feature*(3-2*feature)
    if profile.endswith('_royal'):
        for k in masks:masks[k]=np.array(Image.fromarray(np.uint8(masks[k]*255)).filter(ImageFilter.GaussianBlur(max(1,w*.007))),dtype=np.float32)/255*guard
    state=dict(base=base,rgb=rgb,x=x,y=y,masks=masks,protected=protected,guard=guard,strength=float(strength),profile=profile)
    if profile=='moon_royal' and w>=600:
        # Isolate the actual source petal. Do not fly a rectangular cloud/branch
        # crop through the picture or deform the attached rose leaves.
        crop=Image.fromarray(base,'RGBA').crop((round(w*.582),round(h*.778),round(w*.647),round(h*.862)))
        pixels=np.array(crop);r,g,b=[pixels[:,:,i].astype(float) for i in range(3)]
        mask=(r>g*1.35)&(r>b*.94)&(pixels[:,:,3]>16)
        import cv2
        count,labels,stats,_=cv2.connectedComponentsWithStats(mask.astype(np.uint8),8)
        if count>1:
            component=1+np.argmax(stats[1:,cv2.CC_STAT_AREA]);mask=labels==component
            matte=Image.fromarray(np.uint8(mask*255)).filter(ImageFilter.GaussianBlur(.5))
            pixels[:,:,3]=np.uint8(pixels[:,:,3].astype(float)*np.array(matte)/255)
            petal=Image.fromarray(pixels,'RGBA');bounds=petal.getchannel('A').getbbox()
            if bounds:state['petal']=petal.crop(bounds)
    return state

def frame(s,t):
    if s['profile'].endswith('_royal'):return royal_frame(s,float(t)%1)
    x,y=s['x'],s['y'];m=s['masks'];rgb=s['rgb'].copy();p=2*math.pi*(float(t)%1)
    if s['profile']=='sword_energy':
        # Central blade pulse followed by outwards wing/gate conduction.
        phase=4*y+5*abs(x-.5)
        wave=.5+.5*np.sin(p-phase)
        mask=m['blue']*((y>.09)&(y<.84))
        rgb+=mask[:,:,None]*wave[:,:,None]*np.array([.025,.13,.22],np.float32)*s['strength']
    elif s['profile']=='moon_mist':
        # Advect actual purple cloud colour inside its unchanged alpha silhouette.
        cloud=m['purple']*((y>.65)|(x<.25)|(x>.79))
        dx=5*math.sin(p);dy=2*math.sin(p*2)
        transported=_transport(s['rgb'],dx,dy)
        rgb+=(transported-rgb)*cloud[:,:,None]*.42*s['strength']
        moon=np.exp(-((x-.29)/.12)**2-((y-.24)/.18)**2)*(~s['protected'])
        rgb+=moon[:,:,None]*(.5-.5*math.cos(p))*np.array([.035,.025,.065],np.float32)*s['strength']
    else:
        # Start the legacy gold cycle away from its steep transport surge so
        # even the supported eight-frame export has a quiet loop boundary.
        p+=math.pi/4
        dragon=m['gold']*(x<.48)*(y<.55)
        wave=.5+.5*np.sin(p+np.arctan2(y-.38,x-.29)*2)
        rgb+=dragon[:,:,None]*wave[:,:,None]*np.array([.14,.075,.012],np.float32)*s['strength']
        ribbon=m['red']*((x>.68)|(y>.72))
        shifted=_transport(s['rgb'],4*math.sin(p),2*math.sin(p*2))
        rgb+=(shifted-rgb)*ribbon[:,:,None]*.35*s['strength']
    # Material breathing uses smooth periodic functions; no random frame noise.
    out=s['base'].copy();out[:,:,:3]=np.uint8(np.rint(np.clip(rgb,0,1)*255))
    out[s['protected']]=s['base'][s['protected']]
    out[:,:,3]=s['base'][:,:,3]
    return Image.fromarray(out,'RGBA')


def _transport(rgb,dx,dy):
    # Continuous transport avoids an integer-pixel jump at low frame counts.
    ix=math.floor(dx);iy=math.floor(dy);fx=dx-ix;fy=dy-iy
    return (np.roll(rgb,(iy,ix),(0,1))*(1-fx)*(1-fy)+np.roll(rgb,(iy,ix+1),(0,1))*fx*(1-fy)+np.roll(rgb,(iy+1,ix),(0,1))*(1-fx)*fy+np.roll(rgb,(iy+1,ix+1),(0,1))*fx*fy)


def _path(points,count=100):
    """Cubic Bezier in normalized canvas coordinates."""
    u=np.linspace(0,1,count)[:,None];a,b,c,d=np.array(points)
    return (1-u)**3*a+3*(1-u)**2*u*b+3*(1-u)*u*u*c+u**3*d


def _ribbon(draw,points,t,color,power,width,w,h,phase=0):
    points=_path(points);head=(t+phase)%1
    # A short bright head and a soft tapered tail; no full-screen scan bar.
    for i in range(1,len(points)):
        u=i/(len(points)-1);age=(head-u)%1
        if age>.32:continue
        opacity=(1-age/.32)**1.8*power
        a,b=points[i-1]*[w,h],points[i]*[w,h]
        draw.line((tuple(a),tuple(b)),fill=(*color,round(210*opacity)),width=max(1,round(width*(.25+.75*opacity))))


def _spark(draw,x,y,power,color,w,h,size=.007):
    if power<=.01:return
    x*=w;y*=h;r=w*size*(.5+power*.5)
    draw.polygon([(x-r,y),(x-r*.12,y-r*.15),(x,y-r*.66),(x+r*.12,y-r*.15),(x+r,y),(x+r*.12,y+r*.15),(x,y+r*.66),(x-r*.12,y+r*.15)],fill=(*color,round(220*power)))
    draw.ellipse((x-r*.14,y-r*.14,x+r*.14,y+r*.14),fill=(255,248,224,round(255*power)))


def _warp(s,p):
    """Local peripheral motion, continuous displacement with an immutable text core.

    Reuses the existing premultiplied bilinear sampler. The glyphs and source
    are never redrawn, globally moved, or scaled. No hard layer cuts.
    """
    from title_surface_motion import _sample
    x,y=s['x'],s['y'];h,w=x.shape;outside=s['guard']
    if s['profile']=='sword_royal':
        wing=np.clip((abs(x-.5)-.22)/.20,0,1)*np.exp(-((y-.48)/.27)**4)*outside
        dx=np.sign(x-.5)*wing*w*.004*math.sin(p)
        dy=wing*h*.018*np.sin(p+abs(x-.5)*6)
    elif s['profile']=='moon_royal':
        # A flattened colour classifier is not a cloud layer: it also selects
        # castle shadows, rose leaves and the crescent. Keep their geometry and
        # alpha fixed; authored light flow and isolated petals carry the motion.
        return s['base'].copy()
    else:
        # A red jewel or designed flash is not red cloth. Restrict transport to
        # actual outer ribbon slots and preserve the central gem/heart/eye.
        slot=((x>.75)&(y>.28)&(y<.78))|((abs(x-.5)>.16)&(y>.77))
        slot=np.array(Image.fromarray(np.uint8(slot*255)).filter(ImageFilter.GaussianBlur(max(1,w*.008))),dtype=np.float32)/255
        ribbon=s['masks']['red']*s['guard']*slot
        # Colour flow on cloth, with unchanged contour/alpha, avoids rubbery
        # warping and hard cuts at a material or region threshold.
        shifted=_transport(s['rgb'],w*.006*math.sin(p),h*.012*math.sin(p*2))
        rgb=s['rgb']+(shifted-s['rgb'])*ribbon[:,:,None]*.28
        out=s['base'].copy();out[:,:,:3]=np.uint8(np.rint(np.clip(rgb,0,1)*255));out[s['protected']]=s['base'][s['protected']]
        return out
    arr=s['base'].astype(np.float32)/255;arr[:,:,:3]*=arr[:,:,3,None]
    moved=_sample(arr,x*w-dx,y*h-dy);alpha=moved[:,:,3,None]
    moved[:,:,:3]=np.divide(moved[:,:,:3],np.maximum(alpha,1e-6))
    out=np.uint8(np.rint(np.clip(moved,0,1)*255));out[s['protected']]=s['base'][s['protected']]
    return out


def royal_frame(s,t):
    """Authored premium 2D VFX: charge -> surge -> jeweled afterglow.

    All time functions are periodic. Source material transport, curved ribbons,
    jewel bursts, and short-lived particles have separate rhythms. This is a
    native renderer, not a claim of skeletal dragon or wing character animation.
    """
    p=2*math.pi*t;x,y=s['x'],s['y'];h,w=x.shape;strength=s['strength']
    source=_warp(s,p);rgb=source[:,:,:3].astype(np.float32)/255
    pulse=(.5+.5*math.cos(p-2.6))**3;outside=~s['protected']
    blue=s['masks']['blue'];gold=s['masks']['gold'];purple=s['masks']['purple']
    if s['profile']=='sword_royal':
        wave=(.5+.5*np.cos(14*abs(x-.5)+y*9-p))**7
        energy=blue*(.10+.55*wave+.23*pulse)
        rgb+=(1-rgb)*energy[:,:,None]*np.array([.10,.48,.82])*strength
        color=(100,210,255);hot=(222,247,255)
        anchors=[(.5,.72),(.29,.45),(.71,.45),(.5,.28)]
        curves=[[(.5,.72),(.36,.89),(.10,.72),(.11,.37)],[(.5,.72),(.64,.89),(.90,.72),(.89,.37)],[(.5,.72),(.50,.55),(.50,.40),(.50,.20)],[(.14,.42),(.20,.16),(.43,.18),(.50,.30)],[(.86,.42),(.80,.16),(.57,.18),(.50,.30)]]
    elif s['profile']=='moon_royal':
        wave=(.5+.5*np.cos(x*15+y*9-p))**4
        energy=purple*(.1+.37*wave)
        rgb+=(1-rgb)*energy[:,:,None]*np.array([.32,.12,.46])*strength
        color=(199,112,255);hot=(255,210,246)
        anchors=[(.23,.20),(.19,.33),(.75,.23),(.50,.82)]
        curves=[[(.15,.44),(.06,.21),(.25,.02),(.35,.16)],[(.15,.60),(.17,.87),(.62,.90),(.84,.65)],[(.83,.67),(.98,.59),(.97,.37),(.86,.33)]]
    else:
        wave=(.5+.5*np.cos(np.arctan2(y-.34,x-.30)*2-p))**6
        energy=gold*outside*(.07+.33*wave+.13*pulse)
        rgb+=(1-rgb)*energy[:,:,None]*np.array([.45,.20,.025])*strength
        red_hot=(np.exp(-((x-.39)/.055)**2-((y-.23)/.07)**2)+np.exp(-((x-.5)/.06)**2-((y-.36)/.085)**2))*outside
        rgb+=(1-rgb)*red_hot[:,:,None]*pulse*np.array([.45,.06,.018])*strength
        color=(255,166,38);hot=(255,238,165)
        anchors=[(.39,.29),(.50,.22),(.50,.79),(.20,.45)]
        curves=[[(.16,.52),(.17,.15),(.33,.08),(.42,.32)],[(.19,.73),(.33,.92),(.76,.91),(.86,.65)],[(.50,.25),(.60,.07),(.77,.14),(.86,.32)]]
    source[:,:,:3]=np.uint8(np.rint(np.clip(rgb,0,1)*255))
    source[s['protected']]=s['base'][s['protected']]
    # Draw native vector effects at source resolution; blur produces soft bloom,
    # while the unblurred narrow core retains premium metal/crystal definition.
    fx=Image.new('RGBA',(w,h));draw=ImageDraw.Draw(fx)
    for i,curve in enumerate(curves):
        _ribbon(draw,curve,t,color,.65+.30*pulse,max(2,w*.003),w,h,phase=i*.13)
    for i,(ax,ay) in enumerate(anchors):
        power=(.5+.5*math.cos(p-i*1.2))**6
        _spark(draw,ax,ay,power,hot,w,h,size=.017 if i==0 else .009)
    if s['profile']=='dragon_royal':
        # Signature original red flashes are a protected design feature. These
        # bounded bursts intensify them; they are never removed as "AI noise".
        for i,(ax,ay) in enumerate([(.39,.23),(.50,.36),(.50,.82)]):
            power=(.5+.5*math.cos(p-i*.55))**5
            _spark(draw,ax,ay,power,(255,85,45),w,h,size=.026 if i==1 else .014)
    # Particles follow bounded curved orbits, with smooth born/died alpha so
    # the loop wrap cannot teleport visible particles. No per-frame randomness.
    for i in range(18):
        life=(t+i*.61803398875)%1;fade=math.sin(math.pi*life)**2
        side=-1 if i%2 else 1
        ax=.5+side*(.23+.21*life)+.012*math.sin(p+i)
        ay=.70-.47*life+.05*math.sin(life*math.pi*2+i)
        _spark(draw,ax,ay,fade*.72,hot,w,h,size=.0028+(i%3)*.001)
    if s['profile']=='dragon_royal':
        # Dragon-mouth flame plume, anchored to the real open mouth, behind text.
        for i in range(7):
            u=(t+i/7)%1;fade=math.sin(math.pi*u)**2
            ax=.411+.105*u;ay=.342+.045*u-.014*math.sin(p*2+i)
            r=w*(.004+.009*u)
            draw.ellipse((ax*w-r,ay*h-r*.65,ax*w+r,ay*h+r*.65),fill=(255,83+round(u*85),21,round(145*fade)))
    glow=fx.filter(ImageFilter.GaussianBlur(max(1,w*.007)))
    bloom=Image.alpha_composite(glow,fx)
    rgba=np.array(bloom);rgba[:,:,3]=np.uint8(rgba[:,:,3].astype(float)*s['guard']*np.minimum(1,strength))
    result=Image.alpha_composite(Image.fromarray(source,'RGBA'),Image.fromarray(rgba,'RGBA'))
    if s['profile']=='moon_royal' and s.get('petal') is not None:
        # Two depth bands, steady lower-left -> upper-right wind, staggered
        # lifetimes, rotation and perspective. Attached foliage stays static.
        petals=Image.new('RGBA',(w,h));petal=s['petal']
        for i in range(24):
            life=(t+i/24)%1;fade=math.sin(math.pi*life)**2
            depth=.45+.55*(i%5)/4
            sprite=petal.resize((max(1,round(petal.width*depth)),max(1,round(petal.height*depth))),Image.Resampling.LANCZOS)
            sprite=sprite.rotate(60*life+22*math.sin(p+i*1.5),resample=Image.Resampling.BICUBIC,expand=True)
            sprite.putalpha(sprite.getchannel('A').point(lambda a:round(a*fade*.85)))
            px=round(w*(.075+.88*life+.025*math.sin(p+i)))
            py=round(h*(.94-.86*life+(i%3-1)*.17+.025*math.sin(p+i*.7)))
            petals.alpha_composite(sprite,(px-sprite.width//2,py-sprite.height//2))
        rgba=np.array(petals);rgba[:,:,3]=np.uint8(rgba[:,:,3].astype(float)*s['guard'])
        result=Image.alpha_composite(result,Image.fromarray(rgba,'RGBA'))
    out=np.array(result);out[s['protected']]=s['base'][s['protected']]
    # Canvas edge remains fully transparent; source art has an explicit safe
    # exterior. Effects cannot bleed into the next title's atlas cell.
    out[[0,-1],:]=0;out[:,[0,-1]]=0
    return Image.fromarray(out,'RGBA')
