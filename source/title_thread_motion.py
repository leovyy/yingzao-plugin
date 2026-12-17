"""Full physical left-to-right sword threading immutable glyph sources, then stopping."""
import math
import numpy as np
from PIL import Image

def load_layers(paths,size):
 layers={}
 for key in ('letters','sword'):
  with Image.open(paths[key]) as im:
   if im.size!=size:raise ValueError('横贯源层原画布不同，未静默缩放。')
   im=im.convert('RGBA')
  if im.getchannel('A').getextrema()[0]!=0 or not im.getchannel('A').getbbox():raise ValueError('横贯需要真实透明非空来源。')
  layers[key]=im
 ow,oh=size;w=round(ow*1.25);h=round(oh*.87890625)
 box=layers['letters'].getchannel('A').getbbox();scale=min(w*.72/(box[2]-box[0]),h*.86/(box[3]-box[1]))
 sprite=layers['letters'].crop(box).resize((round((box[2]-box[0])*scale),round((box[3]-box[1])*scale)),Image.Resampling.LANCZOS)
 px=round(w*.23)+(round(w*.72)-sprite.width)//2;py=(h-sprite.height)//2
 base=Image.new('RGBA',(w,h));base.alpha_composite(sprite,(px,py))
 profile=np.array(layers['letters'].getchannel('A')).sum(axis=0);cuts=[0]
 for center in (.25,.5,.75):
  lo=max(cuts[-1]+1,round(ow*(center-.055)));hi=round(ow*(center+.055));cuts.append(lo+int(np.argmin(profile[lo:hi])))
 cuts.append(ow);glyphs=[]
 for i in range(4):
  left=max(px,px+round((cuts[i]-box[0])*scale));right=min(px+sprite.width,px+round((cuts[i+1]-box[0])*scale))
  part=base.crop((left,py,right,py+sprite.height))
  if not part.getchannel('A').getbbox():raise ValueError('四字分区缺失。')
  glyphs.append(dict(image=part,x=left,y=py,index=i,contact_x=(left+right)/2))
 swordbox=layers['sword'].getchannel('A').getbbox();ss=layers['sword'].crop(swordbox);sword_scale=w*.91/ss.width
 ss=ss.resize((round(ss.width*sword_scale),max(1,round(ss.height*sword_scale))),Image.Resampling.LANCZOS)
 return dict(size=(w,h),letters=base,gate=Image.new('RGBA',(w,h)),glyphs=glyphs,glyph_cuts=cuts,sword=ss,sword_original=layers['sword'],source_offset=[px,py],gate_offset=[0,0],
  layout=dict(canvas=[w,h],letters=dict(source_alpha_rect=list(box),uniform_scale=scale,placed_rect=[px,py,sprite.width,sprite.height]),sword=dict(source_alpha_rect=list(swordbox),uniform_scale=sword_scale,final_tip_x=w*.96,axis_y=h*.51),excluded_layers=['gate'],source_colour_and_alpha_unchanged=True))

def pose(t,w):
 if t<.15:
  return dict(tip_x=w*(.10-.025*math.sin(math.pi*t/.15)),stage='anticipation')
 if t<.60:
  v=(t-.15)/.45;return dict(tip_x=w*(.10+.86*v*v),stage='thrust')
 q=t-.60;recoil=-w*.012*math.exp(-q*18)*math.sin(q*math.pi*18) if t<.82 else 0
 return dict(tip_x=w*.96+recoil,stage='stop_recoil' if t<.82 else 'settled_hold')

def frame(layers,t):
 w,h=layers['size'];p=pose(t,w);canvas=Image.new('RGBA',(w,h));sword=layers['sword']
 canvas.alpha_composite(sword,(round(p['tip_x'])-sword.width,round(h*.51)-sword.height//2))
 for g in layers['glyphs']:
  target=(g['contact_x']/w-.10)/.86;contact=.15+.45*math.sqrt(max(0,min(1,target)));phase=t-contact
  response=math.exp(-phase*22)*math.sin(phase*math.pi*26) if 0<phase<.30 else 0
  im=g['image'];dx=round(4*response);dy=round(-12*response)
  # Colour/alpha source is immutable. Only a transient fine cold line is blended
  # inside existing visible stroke pixels, never an external scan beam.
  if 0<phase<.18:
   ar=np.array(im);yy,xx=np.mgrid[:ar.shape[0],:ar.shape[1]];weight=np.exp(-((yy-ar.shape[0]*.50-xx*.10)/2.2)**2)*math.exp(-phase*22)*.30
   rgb=ar[:,:,:3].astype(float);rgb=rgb*(1-weight[:,:,None])+np.array([205,247,255])*weight[:,:,None];ar[:,:,:3]=np.uint8(np.clip(rgb,0,255));im=Image.fromarray(ar)
  canvas.alpha_composite(im,(g['x']+dx,g['y']+dy))
 return canvas
