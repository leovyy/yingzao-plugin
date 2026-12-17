"""Local, editable alpha masks. Never synthesizes pixels or hidden layers.

GrabCut follows OpenCV's rectangle + foreground/background correction workflow.
No model download, network access, or paid image request is performed here.
"""
import io,math,threading,warnings
from PIL import Image,ImageChops,ImageDraw

MAX_MASK_BYTES=32*1024*1024
METHODS=frozenset(('grabcut','efficient_sam','flat_color','birefnet','rembg_u2netp','text_bright','text_dark','text_color','manual'))
_GRABCUT_LOCK=threading.Lock()
_SAM_LOCK=threading.Lock()
_SAM_ENGINE=None

def dependencies():
    try:
        import cv2,numpy
        return cv2,numpy
    except ImportError:
        raise ValueError('本机分割组件未安装：需要 OpenCV 和 NumPy。请更新完整程序；仍可用保留/去除画笔手工制作透明蒙版。') from None

def encode_mask(mask):
    output=io.BytesIO();mask.convert('L').save(output,'PNG');return output.getvalue()

def decode_mask(data,size):
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_MASK_BYTES:raise ValueError('透明蒙版数据无效。')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as source:
                if source.format!='PNG' or source.size!=tuple(size):raise ValueError('透明蒙版尺寸与控件范围不一致，请重新抠图。')
                return source.convert('L')
    except (OSError,Image.DecompressionBombWarning,Image.DecompressionBombError):raise ValueError('透明蒙版图片无效，请重新抠图。') from None

def apply_mask(image,mask,*,background=None):
    result=image.convert('RGBA')
    if mask.size!=result.size:raise ValueError('透明蒙版尺寸与控件不一致。')
    if background is None:background=mask.info.get('matte_background') or mask.info.get('background')
    if background is not None:
        import numpy as np
        rgb=np.asarray(result.convert('RGB'),dtype=np.float32);alpha=np.asarray(mask,dtype=np.float32)/255
        rgb=(rgb-(1-alpha[:,:,None])*np.asarray(background,dtype=np.float32))/np.maximum(alpha[:,:,None],1/255)
        cleaned=Image.fromarray(np.clip(np.round(rgb),0,255).astype('uint8'));cleaned.putalpha(result.getchannel('A'));result=cleaned
    result.putalpha(ImageChops.multiply(result.getchannel('A'),mask.convert('L')))
    return result

def paint_mask(mask,points,*,radius=8,keep=True):
    """Direct correction at original pixel resolution, including a single click."""
    if type(radius) is not int or not 1<=radius<=128:raise ValueError('画笔半径须为1～128像素。')
    checked=[]
    for point in points:
        if not isinstance(point,(list,tuple)) or len(point)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in point):raise ValueError('画笔坐标无效。')
        checked.append((round(point[0]),round(point[1])))
    result=mask.convert('L').copy();draw=ImageDraw.Draw(result);value=255 if keep else 0
    if len(checked)>1:draw.line(checked,fill=value,width=2*radius+1,joint='curve')
    for x,y in checked:draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=value)
    return result

def segment_crop(image,*,strokes=(),iterations=3,foreground_points=(),background_points=(),polygon=()):
    """A real GrabCut mask, with bounded detection resolution and editable seeds.

    Only mask estimation is reduced for large crops. apply_mask always uses the
    original RGBA pixels. The rectangle must leave some visible background.
    """
    if type(iterations) is not int or not 1<=iterations<=5:raise ValueError('分割迭代须为1～5次。')
    if min(image.size)<5:raise ValueError('控件范围太小，无法分割。请扩大范围。')
    cv,np=dependencies();sample=image.convert('RGB');sample.thumbnail((1400,1400));w,h=sample.size
    pixels=np.asarray(sample).copy();mask=np.full((h,w),cv.GC_PR_BGD,dtype=np.uint8)
    margin=max(1,min(4,min(w,h)//30));rect=(margin,margin,w-2*margin,h-2*margin)
    def checked_points(values,maximum=64):
        if not isinstance(values,(list,tuple)) or len(values)>maximum:raise ValueError('分割定位点无效。')
        result=[]
        for point in values:
            if not isinstance(point,(list,tuple)) or len(point)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in point):raise ValueError('分割定位点须为有限坐标。')
            x,y=point
            if not 0<=x<image.width or not 0<=y<image.height:raise ValueError('分割定位点超出素材范围。')
            result.append([min(w-1,round(x*w/image.width)),min(h-1,round(y*h/image.height))])
        return result
    outline=checked_points(polygon)
    if outline:
        if len(outline)<3:raise ValueError('分割轮廓至少需要3个点。')
        cv.fillPoly(mask,[np.asarray(outline,dtype=np.int32)],cv.GC_PR_FGD)
    else:mask[margin:h-margin,margin:w-margin]=cv.GC_PR_FGD
    mask[:margin,:]=cv.GC_BGD;mask[h-margin:,:]=cv.GC_BGD;mask[:,:margin]=cv.GC_BGD;mask[:,w-margin:]=cv.GC_BGD
    positives=checked_points(foreground_points,32);negatives=checked_points(background_points,32)
    for x,y in positives:cv.circle(mask,(x,y),1,cv.GC_FGD,-1)
    for x,y in negatives:cv.circle(mask,(x,y),1,cv.GC_BGD,-1)
    for stroke in strokes:
        if not isinstance(stroke,dict) or stroke.get('label') not in ('foreground','background'):raise ValueError('分割修正标记无效。')
        layer=Image.new('L',image.size)
        layer=paint_mask(layer,stroke.get('points',()),radius=stroke.get('radius',8))
        marked=np.asarray(layer.resize((w,h),Image.Resampling.NEAREST))>0
        mask[marked]=cv.GC_FGD if stroke['label']=='foreground' else cv.GC_BGD
    alpha=np.asarray(image.getchannel('A').resize((w,h),Image.Resampling.NEAREST)) if image.mode=='RGBA' else None
    if alpha is not None:mask[alpha==0]=cv.GC_BGD
    if not np.any((mask==cv.GC_PR_FGD)|(mask==cv.GC_FGD)) or not np.any(mask==cv.GC_BGD):raise ValueError('请分别标记需要保留的主体和需要去除的背景。')
    try:
        with _GRABCUT_LOCK:
            cv.setRNGSeed(0)
            cv.grabCut(pixels,mask,rect,np.zeros((1,65),np.float64),np.zeros((1,65),np.float64),iterations,cv.GC_INIT_WITH_MASK)
    except cv.error:raise ValueError('本机分割未能区分前景和背景。请扩大框、标记保留与去除区域后再试。') from None
    foreground=(mask==cv.GC_FGD)|(mask==cv.GC_PR_FGD)
    if positives or any(stroke.get('label')=='foreground' for stroke in strokes):
        # Explicit positive marks identify the intended pieces. Same-colour
        # debris elsewhere in a poster must not survive merely because the
        # colour model classified it as foreground too. Multiple seeded parts
        # remain supported; unseeded effects can be restored with the brush.
        _,components=cv.connectedComponents(foreground.astype(np.uint8),connectivity=8)
        wanted=np.unique(components[mask==cv.GC_FGD]);wanted=wanted[wanted>0]
        if wanted.size:foreground=np.isin(components,wanted)
    if not np.any(foreground):raise ValueError('没有分离出前景。请用保留画笔标记主体后重新抠图。')
    return Image.fromarray((foreground.astype(np.uint8)*255),'L').resize(image.size,Image.Resampling.NEAREST)

def segment_row(image,row,*,backend='auto'):
    """Use globally located AI hints with the exact selected original-pixel crop."""
    global _SAM_ENGINE
    if backend not in ('auto','grabcut','efficient_sam','rembg','birefnet','intelligent'):raise ValueError('本机分割方式无效。')
    a,b,c,d=row['box'];crop=image.crop((a,b,c,d))
    if backend=='intelligent':
        if not row.get('strokes'):
            if not row.get('foreground_points') and not row.get('polygon'):
                from birefnet import segment
                return segment(crop)
        backend='auto'
    if backend=='birefnet':
        from birefnet import segment
        return segment(crop)
    if backend in ('auto','rembg') and not row.get('strokes'):
        from cutout_engine import remove_background
        if backend=='rembg':return remove_background(crop)
    notice=None
    if backend!='grabcut':
        try:
            if row.get('mask_method')=='efficient_sam' and row.get('mask_png'):
                mask=decode_mask(row['mask_png'],crop.size)
                for stroke in row.get('strokes',()):
                    if stroke.get('label') not in ('foreground','background'):raise ValueError('分割修正标记无效。')
                    mask=paint_mask(mask,stroke.get('points',()),radius=stroke.get('radius',8),keep=stroke.get('label')=='foreground')
                mask.info['segmentation_method']='efficient_sam';return mask
            from efficient_sam import EfficientSam
            if not EfficientSam.available():raise ValueError('本机 EfficientSAM 组件或模型文件不可用。')
            with _SAM_LOCK:
                if _SAM_ENGINE is None:_SAM_ENGINE=EfficientSam()
                mask=_SAM_ENGINE.segment(image,row)
            if mask.size!=crop.size:raise ValueError('EfficientSAM 返回的蒙版尺寸不匹配。')
            for stroke in row.get('strokes',()):
                if stroke.get('label') not in ('foreground','background'):raise ValueError('分割修正标记无效。')
                mask=paint_mask(mask,stroke.get('points',()),radius=stroke.get('radius',8),keep=stroke.get('label')=='foreground')
            mask.info['segmentation_method']='efficient_sam';return mask
        except Exception as exc:
            if backend=='efficient_sam':raise ValueError('EfficientSAM 分割未完成：'+str(exc)[:240]) from None
            notice='EfficientSAM 未完成，已使用 GrabCut；请检查边缘。'+str(exc)[:64]
    def relative(key):
        points=row.get(key,())
        if not isinstance(points,(list,tuple)):raise ValueError('素材定位提示无效。')
        result=[]
        for point in points:
            if not isinstance(point,(list,tuple)) or len(point)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in point):raise ValueError('素材定位提示坐标无效。')
            x,y=point
            if a<=x<c and b<=y<d:result.append([x-a,y-b])
        return result
    outline=relative('polygon')
    mask=segment_crop(crop,strokes=row.get('strokes',()),foreground_points=relative('foreground_points'),background_points=relative('background_points'),polygon=outline if len(outline)>=3 else ())
    mask.info['segmentation_method']='grabcut'
    if notice:mask.info['segmentation_notice']=notice
    return mask

def text_mask(image,*,mode='bright',samples=(),tolerance=50):
    """Visible lettering extraction, not OCR/redrawing or hidden-background repair."""
    cv,np=dependencies();rgb=np.asarray(image.convert('RGB'))
    if mode=='color':
        if type(tolerance) is not int or not 1<=tolerance<=150:raise ValueError('颜色容差须为1～150。')
        if not samples:raise ValueError('请先切换“取文字颜色”，在文字笔画上点击，可多次取样。')
        result=np.zeros(rgb.shape[:2],dtype=bool)
        for point in samples:
            if not isinstance(point,(list,tuple)) or len(point)!=2 or any(type(v) is not int for v in point):raise ValueError('文字取样点无效。')
            x,y=point
            if not 0<=x<image.width or not 0<=y<image.height:raise ValueError('文字取样点超出控件。')
            delta=np.max(np.abs(rgb.astype(np.int16)-rgb[y,x].astype(np.int16)),axis=2)
            result|=delta<=tolerance
        output=result.astype(np.uint8)*255
    elif mode in ('bright','dark'):
        gray=cv.cvtColor(rgb,cv.COLOR_RGB2GRAY)
        flag=cv.THRESH_BINARY if mode=='bright' else cv.THRESH_BINARY_INV
        _,output=cv.threshold(gray,0,255,flag|cv.THRESH_OTSU)
    else:raise ValueError('请选择亮色字、深色字或取样色。')
    mask=Image.fromarray(output,'L')
    if not mask.getbbox() or mask.getextrema()==(255,255):raise ValueError('未能把文字与背景分开，请调整范围或重新取样。')
    return mask

def masked_crop(image,row):
    crop=image.crop(row['box'])
    if row.get('mask_png') is not None:
        mask=decode_mask(row['mask_png'],crop.size)
        if row.get('mask_method')=='flat_color' and row.get('matte_background'):mask.info['matte_background']=row['matte_background']
        return apply_mask(crop,mask)
    return crop
