"""Flat-icon alpha extraction and rembg U2NetP-compatible offline ONNX inference."""
from pathlib import Path
import hashlib,threading
import numpy as np
from PIL import Image

MODEL=Path(__file__).resolve().parent/'third_party/rembg/u2netp.onnx'
SHA256='309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8'
_lock=threading.Lock()
_session=None

def flat_icon_mask(image):
    """Keep every disconnected foreground piece and interior hole; reject photos."""
    if min(image.size)<5:return None
    sample=image.copy();sample.thumbnail((512,512))
    rgb=np.asarray(sample.convert('RGB'),dtype=np.float32)
    border=np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]))
    background=np.median(border,axis=0)
    if np.percentile(np.max(abs(border-background),axis=1),85)>32:return None
    distance=np.max(abs(rgb-background),axis=2)
    fg=rgb[distance>90]
    if len(fg)<max(4,sample.width*sample.height*.008):return None
    foreground=np.percentile(fg,80,axis=0)
    if np.percentile(np.max(abs(fg-foreground),axis=1),65)>38:return None
    direction=foreground-background;denom=float(direction@direction)
    if denom<10000:return None
    alpha=np.clip(((rgb-background)@direction)/denom,0,1)
    residual=np.max(abs(rgb-(background+alpha[:,:,None]*direction)),axis=2)
    if np.mean(residual>32)>.04 or np.mean(alpha>.5)>.88:return None
    # Estimate colours on a bounded sample, but evaluate alpha on every original
    # pixel in tiles. Fine disconnected marks are not lost to downsampling.
    output=np.empty((image.height,image.width),dtype=np.uint8)
    for y in range(0,image.height,128):
        tile=np.asarray(image.crop((0,y,image.width,min(y+128,image.height))).convert('RGB'),dtype=np.float32)
        alpha=np.clip(((tile-background)@direction)/denom,0,1)
        alpha[alpha<.08]=0;alpha[alpha>.96]=1
        output[y:y+len(tile)]=np.round(alpha*255).astype('uint8')
    mask=Image.fromarray(output)
    mask.info.update(segmentation_method='flat_color',foreground=foreground.tolist(),background=background.tolist())
    return mask

def remove_background(image):
    global _session
    if not MODEL.is_file() or hashlib.sha256(MODEL.read_bytes()).hexdigest()!=SHA256:
        raise ValueError('去背景模型缺失或校验失败，请更新完整安装包。')
    import onnxruntime as ort
    with _lock:
        if _session is None:
            options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
            _session=ort.InferenceSession(str(MODEL),sess_options=options,providers=['CPUExecutionProvider'])
        pixels=np.asarray(image.convert('RGB').resize((320,320),Image.Resampling.LANCZOS),dtype=np.float32)
        pixels/=max(float(pixels.max()),1)
        pixels=(pixels-np.array([.485,.456,.406],dtype=np.float32))/np.array([.229,.224,.225],dtype=np.float32)
        output=_session.run(None,{_session.get_inputs()[0].name:np.transpose(pixels,(2,0,1))[None]})[0][0,0]
    if not np.isfinite(output).all() or output.max()-output.min()<1e-6:raise ValueError('去背景模型未找到可分离的主体。')
    output=(output-output.min())/(output.max()-output.min())
    mask=Image.fromarray(np.round(output*255).astype('uint8')).resize(image.size,Image.Resampling.LANCZOS)
    mask.info['segmentation_method']='rembg_u2netp'
    return mask

def offset_regions(rows,box):
    import copy
    result=copy.deepcopy(rows);x,y=box[:2]
    for row in result:
        a,b,c,d=row['box'];row['box']=[a+x,b+y,c+x,d+y]
        for key in ('foreground_points','background_points','polygon'):
            if key in row:row[key]=[[p[0]+x,p[1]+y] for p in row[key]]
    return result
