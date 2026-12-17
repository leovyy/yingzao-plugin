"""Pinned BiRefNet General-Lite, offline CPU adapter; no runtime downloads."""
from pathlib import Path
import hashlib,threading
import numpy as np
from PIL import Image
MODEL=Path(__file__).resolve().parent/'third_party/birefnet/general-lite.onnx'
SHA256='5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333'
_session=None
_verified=False
_lock=threading.Lock()

def segment(image):
    global _session,_verified
    if not isinstance(image,Image.Image) or min(image.size)<2 or image.width*image.height>24_000_000:raise ValueError('BiRefNet需要2×2以上、2400万像素以内的图片。')
    import onnxruntime as ort
    with _lock:
        if not _verified:
            if not MODEL.is_file():raise ValueError('BiRefNet模型缺失，请更新完整安装包。')
            sha=hashlib.sha256()
            with MODEL.open('rb') as stream:
                for chunk in iter(lambda:stream.read(1024*1024),b''):sha.update(chunk)
            if sha.hexdigest()!=SHA256:raise ValueError('BiRefNet模型校验失败。')
            _verified=True
        if _session is None:
            options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
            # Avoid a large arena reservation for the fixed-resolution CPU model.
            options.enable_cpu_mem_arena=False
            options.enable_mem_pattern=False
            _session=ort.InferenceSession(str(MODEL),sess_options=options,providers=['CPUExecutionProvider'])
        sample=np.asarray(image.resize((1024,1024),Image.Resampling.LANCZOS).convert('RGB'),dtype=np.float32)
        sample/=max(float(sample.max()),1)
        sample=(sample-np.array([.485,.456,.406],dtype=np.float32))/np.array([.229,.224,.225],dtype=np.float32)
        output=_session.run(None,{_session.get_inputs()[0].name:np.transpose(sample,(2,0,1))[None]})[0][0,0]
    if not np.isfinite(output).all():raise ValueError('BiRefNet返回了无效蒙版。')
    pred=1/(1+np.exp(-np.clip(output,-80,80)))
    extent=float(pred.max()-pred.min())
    if extent<1e-6:raise ValueError('BiRefNet没有找到可分离的主体。')
    mask=Image.fromarray(np.round((pred-pred.min())/extent*255).astype('uint8')).resize(image.size,Image.Resampling.LANCZOS)
    mask.info['segmentation_method']='birefnet';return mask
