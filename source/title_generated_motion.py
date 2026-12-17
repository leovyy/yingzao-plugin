"""Interpolate actual generated full-scene keyframes with explicit static anchors.

This is source-bound optical-flow interpolation, not a video generation model.
No cutout image fragment is translated to impersonate generated motion.
"""
import hashlib,json,math
from pathlib import Path
import cv2
import numpy as np
from PIL import Image,ImageDraw,ImageFilter

def digest(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def _flow_gray(arr,size=None,focus=None):
    # Invisible model-return RGB can contain a complete coloured backdrop.
    # Motion estimation must follow visible pixels, not that hidden texture.
    rgb=np.uint8(np.rint(arr[:,:,:3].astype(np.float32)*(arr[:,:,3,None].astype(np.float32)/255)))
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    if focus:
        r,g,b=[rgb[:,:,i].astype(np.float32) for i in range(3)]
        gold=(r>g*1.12)&(g>b*1.16)&(g>65)
        for x0,y0,x1,y1 in focus:
            region=gray[y0:y1,x0:x1]
            gray[y0:y1,x0:x1]=np.uint8(np.clip(region*.12+gold[y0:y1,x0:x1]*220,0,255))
    return cv2.resize(gray,size,interpolation=cv2.INTER_AREA) if size else gray

def matte(size,config):
    w,h=size;out=Image.new('L',size)
    for points in config.get('locked_polygons',[]):ImageDraw.Draw(out).polygon([tuple(p) for p in points],fill=255)
    mask=np.array(out,dtype=float)/255
    if config.get('letter_material_regions'):
        region=Image.new('L',size)
        for box in config['letter_material_regions']:ImageDraw.Draw(region).rectangle(tuple(box),fill=255)
        source=np.array(Image.open(config['source']).convert('RGBA'));r,g,b=[source[:,:,i].astype(float) for i in range(3)]
        metal=(r>b*1.15)&(g>b*1.03)
        # Bright enamel, not the much darker violet mist or purple foliage.
        lavender=(r>170)&(g>125)&(b>150)&(b<r*1.25)&(g>r*.67)
        letter=Image.fromarray(np.uint8((metal|lavender)*np.array(region)))
        letter=letter.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(1))
        # A dilated glyph mask must never punch source-transparent notches into
        # a newly generated mist silhouette around the descender.
        letter=Image.fromarray(np.uint8(np.array(letter)*(source[:,:,3].astype(float)/255)))
        mask=np.maximum(mask,np.array(letter,dtype=float)/255)
    if config.get('fixed_red_flower_regions'):
        source=np.array(Image.open(config['source']).convert('RGBA'));r,g,b=[source[:,:,i].astype(float) for i in range(3)]
        red=(r>70)&(r>g*1.65)&(r>b*1.12)&(source[:,:,3]>220)
        for x0,y0,x1,y1 in config['fixed_red_flower_regions']:mask[y0:y1,x0:x1]=np.maximum(mask[y0:y1,x0:x1],red[y0:y1,x0:x1])
    for box in config.get('unlocked_regions',[]):
        x0,y0,x1,y1=box;mask[y0:y1,x0:x1]=0
    source_alpha=np.array(Image.open(config['source']).convert('RGBA'))[:,:,3].astype(float)/255
    return np.clip(mask*source_alpha,0,1).astype(np.float32)

def prepare(source,keyframes,times,config,folder):
    if not 3<=len(keyframes)<=12 or len(keyframes)!=len(times) or times[0]!=0 or sorted(set(times))!=times or not times[-1]<1:raise ValueError('Need ordered actual complete keyframes and normalized times')
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);original=np.array(Image.open(source).convert('RGBA'));h,w=original.shape[:2]
    config=dict(config,source=str(Path(source).resolve()));lock=matte((w,h),config)
    # Feather only the boundary of genuinely fixed shapes; do not freeze a whole
    # purple colour class, a broad fog band, or all foliage to fix one castle.
    guard=1-np.array(Image.fromarray(np.uint8(lock*255)).filter(ImageFilter.GaussianBlur(4)),dtype=float)/255
    frames=[];records=[]
    for i,path in enumerate(keyframes):
        path=Path(path);im=Image.open(path).convert('RGBA');raw_size=im.size
        ratio=raw_size[0]/raw_size[1]/(w/h)
        if not .97<ratio<1.03:raise ValueError('Generated frame aspect differs materially; inspect and repair instead of silently stretching')
        im=im.resize((w,h),Image.Resampling.LANCZOS);arr=np.array(im)
        # Keyframes are required to keep fixed framing. A bounded translation
        # registration corrects generation jitter without deforming lettering.
        warp=np.eye(2,3,dtype=np.float32);correlation=None;status='not_enough_anchor_pixels'
        if np.count_nonzero(lock>.8)>=64:
            a=_flow_gray(original).astype(np.float32)/255;b=_flow_gray(arr).astype(np.float32)/255
            try:
                correlation,warp=cv2.findTransformECC(a,b,warp,cv2.MOTION_TRANSLATION,(cv2.TERM_CRITERIA_COUNT|cv2.TERM_CRITERIA_EPS,100,1e-5),np.uint8(lock>.8)*255,5)
                if abs(warp[0,2])>w*.025 or abs(warp[1,2])>h*.04:raise ValueError('Generated frame shifted beyond safe registration; rework this keyframe')
                arr=cv2.warpAffine(arr,warp,(w,h),flags=cv2.INTER_CUBIC|cv2.WARP_INVERSE_MAP,borderMode=cv2.BORDER_CONSTANT);status='bounded_translation'
            except cv2.error:status='alignment_unresolved_requires_visual_inspection';warp=np.eye(2,3,dtype=np.float32)
        path_out=folder/f'keyframe-{i:02}.png';Image.fromarray(arr,'RGBA').save(path_out)
        frames.append(arr);records.append(dict(raw_file=str(path.resolve()),raw_sha256=digest(path),raw_size=list(raw_size),file=str(path_out.resolve()),sha256=digest(path_out),time=times[i],registration=dict(status=status,correlation=correlation,translation=warp[:,2].tolist())))
    flows=[];scale=min(1,960/w);sw,sh=round(w*scale),round(h*scale)
    for a,b in zip(frames,frames[1:]+frames[:1]):
        a=_flow_gray(a,(sw,sh),config.get('leaf_flow_focus_regions'));b=_flow_gray(b,(sw,sh),config.get('leaf_flow_focus_regions'))
        pair=[]
        for left,right in ((a,b),(b,a)):
            if config.get('flow_method','farneback')=='dis':
                estimator=cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
                field=estimator.calc(left,right,None)
            else:field=cv2.calcOpticalFlowFarneback(left,right,None,.5,5,41,5,7,1.5,0)
            field=cv2.resize(field,(w,h))/scale;field=cv2.GaussianBlur(field,(0,0),1);field=np.clip(field,-w*.15,w*.15)
            for box,limit in config.get('local_flow_limits',[]):
                x0,y0,x1,y1=box;region=np.zeros((h,w),np.float32);region[y0:y1,x0:x1]=1
                region=cv2.GaussianBlur(region,(0,0),12)[:,:,None]
                field=field*(1-region)+np.clip(field,-limit,limit)*region
            field*=guard[:,:,None];pair.append(field.astype(np.float32))
        flows.append(pair)
    Image.fromarray(np.uint8(lock*255)).save(folder/'fixed-mask.png')
    manifest=dict(schema=1,renderer='generated-full-keyframes-optical-flow-1',source=dict(file=str(Path(source).resolve()),sha256=digest(source)),canvas=[w,h],keyframes=records,config=config,interpolation=dict(method='bidirectional '+('DIS medium' if config.get('flow_method')=='dis' else 'Farneback')+', premultiplied RGBA, fixed-shape anchors',flow_scale=scale,flow_smoothing_sigma=1,max_displacement_width_fraction=.15,farneback=dict(levels=5,window=41,iterations=5,poly_n=7,poly_sigma=1.5),guard_feather=4,video_generation_model=False),fixed_mask_sha256=digest(folder/'fixed-mask.png'))
    (folder/'generated-motion.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),'utf-8');y,x=np.mgrid[:h,:w].astype(np.float32)
    return dict(original=original,frames=frames,times=times,flows=flows,lock=lock,x=x,y=y,manifest=manifest)

def _warp(arr,flow,amount,x,y):
    rgba=arr.astype(np.float32)/255;rgba[:,:,:3]*=rgba[:,:,3,None]
    return cv2.remap(rgba,x-flow[:,:,0]*amount,y-flow[:,:,1]*amount,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)

def frame(s,t):
    t=float(t)%1;times=s['times'];i=max(j for j,v in enumerate(times) if v<=t);j=(i+1)%len(times)
    end=times[j] if j else 1;u=(t-times[i])/(end-times[i]);a,b=s['flows'][i]
    left=_warp(s['frames'][i],a,u,s['x'],s['y']);right=_warp(s['frames'][j],b,1-u,s['x'],s['y']);rgba=left*(1-u)+right*u
    alpha=rgba[:,:,3,None];rgba[:,:,:3]=np.divide(rgba[:,:,:3],np.maximum(alpha,1e-6));result=np.uint8(np.rint(np.clip(rgba,0,1)*255))
    lock=s['lock'][:,:,None];result=np.uint8(np.rint(result*(1-lock)+s['original']*lock));result[[0,-1],:]=0;result[:,[0,-1]]=0
    return Image.fromarray(result,'RGBA')
