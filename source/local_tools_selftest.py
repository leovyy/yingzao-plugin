"""Explicit, offline frozen-runtime check using only synthetic pixels."""
import json
from pathlib import Path

def run(path):
    result={'ok':False,'network_used':False,'user_images_used':False}
    try:
        import cv2,numpy
        from PIL import Image,ImageDraw
        from asset_segmentation import segment_crop,text_mask,apply_mask
        image=Image.new('RGBA',(120,100),(20,30,60,255))
        ImageDraw.Draw(image).ellipse((30,15,85,85),fill=(220,60,40,255))
        mask=segment_crop(image);out=apply_mask(image,mask)
        assert out.getpixel((2,2))[3]==0 and out.getpixel((60,50))[3]==255
        letters=Image.new('RGBA',(80,40),'#223355');ImageDraw.Draw(letters).rectangle((20,5,26,35),fill='white')
        alpha=text_mask(letters,mode='bright')
        assert alpha.getpixel((22,15))==255 and alpha.getpixel((2,2))==0
        from efficient_sam import EfficientSam
        sampler=EfficientSam();embedding=sampler.encode(image)
        proposals=sampler.predict(embedding,[[60,50]],[1])
        assert proposals and proposals[0]['mask'].ndim==2
        result.update(opencv=cv2.__version__,numpy=numpy.__version__,grabcut=True,text_mask=True)
        result['efficient_sam_cpu']=True
        from cutout_engine import remove_background
        matte=remove_background(image)
        assert matte.size==image.size and matte.getextrema()[1]>matte.getextrema()[0]
        result['rembg_u2netp_cpu']=True
        from birefnet import segment
        precise=segment(image)
        assert precise.size==image.size and precise.getextrema()[1]>precise.getextrema()[0]
        result['birefnet_cpu']=True
        from image_clipboard import encode_dibv5,decode_dib
        sample=Image.new('RGBA',(3,2),(70,80,90,64))
        decoded=decode_dib(encode_dibv5(sample))
        assert decoded.size==sample.size and decoded.getpixel((1,1))==(70,80,90,64)
        result.update(ok=True,clipboard_codec=True,user_clipboard_accessed=False)
    except Exception as exc:result['error_type']=type(exc).__name__
    Path(path).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return 0 if result['ok'] else 1
