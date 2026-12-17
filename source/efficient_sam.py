"""CPU-only EfficientSAM ONNX inference, bounded per-image prompts and masks.

Upstream: yformer/EfficientSAM (Apache-2.0), author-provided ONNX exports.
No Torch, model download, network access, image synthesis or semantic naming.
"""
from dataclasses import dataclass
import hashlib
import io
import math
from pathlib import Path
import threading

import numpy as np
from PIL import Image

MODEL_DIRECTORY=Path(__file__).resolve().parent/'third_party'/'efficient_sam'
MODEL_REVISION='d8dbb1eee73bfb3392aa6f6e8944aeb13f3f4036'
MODEL_SHA256={
    'efficientsam_ti_encoder.onnx':'84ed466ffcc5c1f8d08409bc34a23bb364ab2c15e402cb12d4335a42be0e0951',
    'efficientsam_ti_decoder.onnx':'a62f8fa5ea080447c0689418d69e58f1e83e0b7adf9c142e2bd9bcc8045c0b11'}
MAX_PIXELS=24_000_000
MAX_ANALYSIS_SIDE=768
MAX_OUTPUT_MASK_BYTES=48*1024*1024


@dataclass(frozen=True)
class ImageEmbedding:
    values: np.ndarray
    original_size: tuple
    analysis_size: tuple


def _image(image):
    if not isinstance(image,Image.Image) or image.width<2 or image.height<2 or image.width*image.height>MAX_PIXELS:
        raise ValueError('本机神经识别需要2×2以上、2400万像素以内的图片。')
    return image


def _stop(cancel_event):
    if cancel_event is not None and cancel_event.is_set():raise ValueError('本机识别已取消。')


def _box(value,size):
    if not isinstance(value,(list,tuple)) or len(value)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in value):raise ValueError('素材范围无效。')
    a,b,c,d=map(float,value);w,h=size
    if not 0<=a<c<=w or not 0<=b<d<=h:raise ValueError('素材范围超出原图。')
    return a,b,c,d


def _png(mask):
    output=io.BytesIO();mask.save(output,'PNG');return output.getvalue()


def _exclude_invisible(mask,image,box):
    # These masks express selection, not original opacity. apply_mask owns the
    # single multiplication by source alpha, including semi-transparent pixels.
    if image.mode=='RGBA':
        from PIL import ImageChops
        visible=image.getchannel('A').crop(box).point(lambda value:255 if value else 0)
        return ImageChops.multiply(mask,visible)
    return mask


def _coarse(mask):
    return np.asarray(Image.fromarray(mask.astype(np.uint8)*255).resize((128,128),Image.Resampling.NEAREST),dtype=np.uint8)>0


def mask_iou(a,b):
    union=np.count_nonzero(a|b)
    return float(np.count_nonzero(a&b)/union) if union else 0.0


def mask_stability(logits,offset=1.0):
    broad=np.count_nonzero(logits > -offset)
    return float(np.count_nonzero(logits > offset)/broad) if broad else 0.0


class EfficientSam:
    @staticmethod
    def available(model_dir=None):
        try:
            import importlib.util
            return importlib.util.find_spec('onnxruntime') is not None and all((Path(model_dir or MODEL_DIRECTORY)/name).is_file() for name in MODEL_SHA256)
        except (ImportError,ValueError):return False

    def __init__(self,model_dir=None,*,verify_models=True,session_factory=None):
        self.model_dir=Path(model_dir or MODEL_DIRECTORY);self._lock=threading.RLock();self._cache=None;self._cache_digest=None
        if session_factory is None:
            try:import onnxruntime as ort
            except ImportError:raise ValueError('本机神经识别组件未安装，请更新包含ONNX Runtime的完整版本。') from None
            for name,expected in MODEL_SHA256.items():
                path=self.model_dir/name
                if not path.is_file():raise ValueError('本机神经识别模型缺失：'+name+'，请更新完整版本。')
                if verify_models:
                    with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
                    if actual!=expected:raise ValueError('本机神经识别模型校验失败：'+name+'，未执行。')
            options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
            options.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
            session_factory=lambda path:ort.InferenceSession(str(path),sess_options=options,providers=['CPUExecutionProvider'])
        try:
            self.encoder=session_factory(self.model_dir/'efficientsam_ti_encoder.onnx')
            self.decoder=session_factory(self.model_dir/'efficientsam_ti_decoder.onnx')
            self._validate_schema()
        except ValueError:raise
        except Exception as exc:raise ValueError('本机神经识别模型未能加载（'+type(exc).__name__+'）。') from None

    def _validate_schema(self):
        encoder={item.name:item for item in self.encoder.get_inputs()};decoder={item.name:item for item in self.decoder.get_inputs()}
        wanted={'image_embeddings','batched_point_coords','batched_point_labels','orig_im_size'}
        if set(encoder)!={'batched_images'} or set(decoder)!=wanted:raise ValueError('本机神经识别模型输入接口不匹配。')
        if encoder['batched_images'].type!='tensor(float)' or len(encoder['batched_images'].shape)!=4:raise ValueError('本机神经识别编码器类型不匹配。')
        for name,item in decoder.items():
            expected='tensor(int64)' if name=='orig_im_size' else 'tensor(float)'
            if item.type!=expected:raise ValueError('本机神经识别解码器类型不匹配。')
        if decoder['image_embeddings'].shape[1:]!=[256,64,64] or decoder['batched_point_coords'].shape[:2]!=[1,1] or decoder['batched_point_labels'].shape[:2]!=[1,1]:raise ValueError('本机神经识别解码器形状不匹配。')
        self._encoder_output=self.encoder.get_outputs()[0].name
        outputs={item.name for item in self.decoder.get_outputs()}
        if not {'output_masks','iou_predictions'}.issubset(outputs):raise ValueError('本机神经识别模型输出接口不匹配。')

    def clear_cache(self):
        with self._lock:self._cache=None;self._cache_digest=None

    def encode(self,image):
        image=_image(image)
        hasher=hashlib.sha256(str((image.size,image.mode)).encode());hasher.update(image.tobytes());digest=hasher.digest()
        with self._lock:
            if digest==self._cache_digest:return self._cache
            # The official encoder normalizes and resizes to 1024 square. Feed
            # that bounded RGB tensor directly; normalization remains in ONNX.
            sample=image.convert('RGB').resize((1024,1024),Image.Resampling.BILINEAR)
            tensor=np.asarray(sample,dtype=np.float32).transpose(2,0,1)[None]/np.float32(255)
            values=np.asarray(self.encoder.run([self._encoder_output],{'batched_images':np.ascontiguousarray(tensor)})[0])
            if values.shape!=(1,256,64,64) or values.dtype!=np.float32 or not np.isfinite(values).all():raise ValueError('本机神经识别编码结果无效。')
            scale=min(1,MAX_ANALYSIS_SIDE/max(image.size));analysis=(max(2,round(image.width*scale)),max(2,round(image.height*scale)))
            self._cache=ImageEmbedding(values,image.size,analysis);self._cache_digest=digest
            return self._cache

    def predict(self,embedding,points=(),labels=None,box=None):
        if not isinstance(embedding,ImageEmbedding):raise ValueError('本机神经识别图片缓存无效。')
        points=list(points);labels=list(labels) if labels is not None else [1]*len(points)
        if len(points)!=len(labels) or len(points)+(2 if box is not None else 0)>6:raise ValueError('单次提示允许最多6个点（范围框占2点）。')
        w,h=embedding.original_size;aw,ah=embedding.analysis_size;coordinates=[];codes=[]
        for point,label in zip(points,labels):
            if not isinstance(point,(tuple,list)) or len(point)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in point) or label not in (0,1):raise ValueError('前景/背景提示点无效。')
            x,y=point
            if not 0<=x<w or not 0<=y<h:raise ValueError('提示点超出原图。')
            coordinates.append([x*aw/w,y*ah/h]);codes.append(label)
        if box is not None:
            a,b,c,d=_box(box,embedding.original_size);coordinates.extend(([a*aw/w,b*ah/h],[c*aw/w,d*ah/h]));codes.extend((2,3))
        if not coordinates:raise ValueError('请提供前景点或素材范围。')
        while len(coordinates)<6:coordinates.append([-1.,-1.]);codes.append(-1.)
        payload={'image_embeddings':embedding.values,'batched_point_coords':np.asarray([[coordinates]],dtype=np.float32),
                 'batched_point_labels':np.asarray([[codes]],dtype=np.float32),'orig_im_size':np.asarray([ah,aw],dtype=np.int64)}
        with self._lock:
            try:raw,scores=self.decoder.run(['output_masks','iou_predictions'],payload)
            except Exception as exc:raise ValueError('本机神经识别解码失败（'+type(exc).__name__+'）。') from None
        raw=np.asarray(raw);scores=np.asarray(scores)
        if raw.ndim!=5 or raw.shape[:2]!=(1,1) or raw.shape[-2:]!=(ah,aw) or scores.shape!=raw.shape[:3] or not 1<=raw.shape[2]<=4:raise ValueError('本机神经识别蒙版形状无效。')
        if not np.isfinite(raw).all() or not np.isfinite(scores).all():raise ValueError('本机神经识别返回了非有限数字。')
        return [{'mask':raw[0,0,i]>0.,'predicted_iou':float(scores[0,0,i]),'stability':mask_stability(raw[0,0,i])} for i in np.argsort(scores[0,0])[::-1]]

    def segment(self,image,row):
        embedding=self.encode(image);box=_box(row['box'],image.size);a,b,c,d=map(round,box)
        def hints(key):
            result=[]
            for point in row.get(key,[]):
                if isinstance(point,(list,tuple)) and len(point)==2 and all(type(v) in (int,float) and math.isfinite(v) for v in point) and a<=point[0]<c and b<=point[1]<d:result.append(list(point))
            return result
        foreground=[];background=[]
        for stroke in reversed(row.get('strokes',[])):
            points=stroke.get('points',[]) if isinstance(stroke,dict) else []
            if not points:continue
            p=points[len(points)//2]
            if not isinstance(p,(list,tuple)) or len(p)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p):continue
            point=[p[0]+a,p[1]+b]
            if a<=point[0]<c and b<=point[1]<d:
                (foreground if stroke.get('label')=='foreground' else background).append(point)
        foreground+=hints('foreground_points');background+=hints('background_points')
        background=background[:min(2,4-min(len(foreground),2))]
        foreground=foreground[:4-len(background)]
        candidates=self.predict(embedding,foreground+background,[1]*len(foreground)+[0]*len(background),box=box)
        if not candidates:raise ValueError('本机神经识别没有返回素材蒙版。')
        aw,ah=embedding.analysis_size;w,h=image.size
        selected=candidates[0];sample=Image.fromarray(selected['mask'].astype(np.uint8)*255)
        crop=sample.crop((a*aw/w,b*ah/h,c*aw/w,d*ah/h)).resize((c-a,d-b),Image.Resampling.NEAREST)
        # Respect alpha already present in the original file.
        crop=_exclude_invisible(crop,image,(a,b,c,d))
        if not crop.getbbox():raise ValueError('本机神经识别未保留有效前景，请补前景点或用画笔修正。')
        crop.info.update(segmentation_method='efficient_sam',predicted_iou=selected['predicted_iou'],stability=selected['stability'])
        if selected['stability']<.85 or selected['predicted_iou']<.7:
            crop.info['segmentation_notice']='神经分割边缘仍需检查；复杂遮挡、细线和相近材质可能漏抠或串入背景，可用保留/去除画笔修正。'
        return crop

    def automatic(self,image,*,grid_size=12,max_masks=100,quality_threshold=.65,stability_threshold=.85,progress=None,cancel_event=None):
        image=_image(image)
        if type(grid_size) is not int or not 4<=grid_size<=32 or type(max_masks) is not int or not 1<=max_masks<=300:raise ValueError('本机识别网格须为4～32，候选数量为1～300。')
        if any(type(v) not in (float,int) or not math.isfinite(v) or not 0<=v<=1 for v in (quality_threshold,stability_threshold)):raise ValueError('蒙版质量阈值须为0～1。')
        _stop(cancel_event);embedding=self.encode(image);_stop(cancel_event)
        w,h=image.size;aw,ah=embedding.analysis_size;total=grid_size*grid_size;accepted=[];output_bytes=0
        if progress:progress(0,total)
        for index in range(total):
            _stop(cancel_event);x=(index%grid_size+.5)*w/grid_size;y=(index//grid_size+.5)*h/grid_size
            for candidate in self.predict(embedding,[[x,y]]):
                if candidate['predicted_iou']<quality_threshold or candidate['stability']<stability_threshold:continue
                mask=candidate['mask'];ys,xs=np.nonzero(mask)
                if len(xs)<max(12,aw*ah*.00015):continue
                bx=(int(xs.min()),int(ys.min()),int(xs.max())+1,int(ys.max())+1)
                fraction=(bx[2]-bx[0])*(bx[3]-bx[1])/(aw*ah)
                if fraction>=.94 or len(xs)/(aw*ah)>=.88:continue
                coarse=_coarse(mask)
                duplicate=next((item for item in accepted if mask_iou(coarse,item['coarse'])>.88),None)
                if duplicate is not None:continue
                a=max(0,math.floor(bx[0]*w/aw));b=max(0,math.floor(bx[1]*h/ah));c=min(w,math.ceil(bx[2]*w/aw));d=min(h,math.ceil(bx[3]*h/ah))
                alpha=Image.fromarray(mask[bx[1]:bx[3],bx[0]:bx[2]].astype(np.uint8)*255).resize((c-a,d-b),Image.Resampling.NEAREST)
                alpha=_exclude_invisible(alpha,image,(a,b,c,d))
                encoded=_png(alpha)
                if not alpha.getbbox() or output_bytes+len(encoded)>MAX_OUTPUT_MASK_BYTES:continue
                row={'name':'候选素材_%03d'%(len(accepted)+1),'box':[a,b,c,d],'enabled':True,'kind':'decoration','element_type':'decoration',
                     'mask_png':encoded,'mask_method':'efficient_sam','source':'efficient_sam','reviewed':False,
                     'mask_quality':{'predicted_iou':candidate['predicted_iou'],'stability':candidate['stability']}}
                accepted.append({'row':row,'coarse':coarse});output_bytes+=len(encoded)
                if len(accepted)>=max_masks:break
            if progress:progress(index+1,total)
            if len(accepted)>=max_masks:break
        accepted.sort(key=lambda item:(item['row']['box'][1],item['row']['box'][0]))
        return [item['row'] for item in accepted]
