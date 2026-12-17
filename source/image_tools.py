"""Local image utilities; no network, no external EXE execution."""
import io,json,time,uuid
from pathlib import Path
from PIL import Image
from design_slicer import load_image,remove_border_white,remove_all_white

FORMATS={'PNG（无损）':'PNG','WebP（无损）':'WEBP_LOSSLESS','WebP（有损）':'WEBP','JPEG（有损，白底）':'JPEG','AVIF（有损）':'AVIF'}

def encode(image,format,quality=85):
    if format not in FORMATS.values() or type(quality)!=int or not 1<=quality<=100:raise ValueError('输出格式或质量无效。')
    buf=io.BytesIO();options={}
    if format=='PNG':options.update(optimize=True,compress_level=9)
    elif format=='WEBP_LOSSLESS':options.update(lossless=True,method=6)
    else:options['quality']=quality
    target='WEBP' if format=='WEBP_LOSSLESS' else format
    if target=='JPEG':
        background=Image.new('RGB',image.size,'white');background.paste(image,mask=image.getchannel('A'));image=background;options.update(optimize=True,subsampling=0)
    if target=='AVIF' and 'AVIF' not in Image.registered_extensions().values():raise ValueError('此运行环境未提供AVIF编码器，请选WebP或PNG。')
    image.save(buf,format=target,**options);return buf.getvalue(),{'PNG':'.png','WEBP':'.webp','JPEG':'.jpg','AVIF':'.avif'}[target]

def batch_process(paths,parent,*,format='PNG',quality=85,white=False,tolerance=20,all_white=False,progress=None):
    paths=[Path(p) for p in paths]
    if not 1<=len(paths)<=200:raise ValueError('每批请选择1～200张图片。')
    if white and format=='JPEG':raise ValueError('JPEG不支持透明，请选PNG或WebP。')
    out=Path(parent)/('图片处理-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]);out.mkdir(parents=True,exist_ok=False);rows=[]
    for index,path in enumerate(paths,1):
        row={'source_name':path.name,'status':'failed'}
        try:
            image=load_image(path)
            if white:
                if all_white:
                    if type(tolerance)!=int or not 0<=tolerance<=100:raise ValueError('容差应为0～100。')
                    image=remove_all_white(image,tolerance)
                else:image=remove_border_white(image,tolerance)
            data,extension=encode(image,format,quality)
            # Keep the existing PNG if recompression gives a larger file and its
            # pixels/orientation need no change. Otherwise report real growth.
            if not white and format=='PNG' and path.suffix.lower()=='.png':
                original=path.read_bytes()
                with Image.open(path) as im:unchanged=im.getexif().get(274,1)==1
                if unchanged and len(original)<len(data):data=original
            name=f'{index:03d}_{path.stem[:60]}{extension}';(out/name).write_bytes(data)
            before=path.stat().st_size;row.update(status='ok',file=name,original_bytes=before,result_bytes=len(data),saved_percent=round((1-len(data)/before)*100,2),size=list(image.size))
        except Exception as exc:row['error']=str(exc)
        rows.append(row)
        if progress:progress(index,len(paths))
    (out/'处理结果.json').write_text(json.dumps({'format':format,'quality':quality,'white':white,'all_white':all_white,'results':rows},ensure_ascii=False,indent=2),encoding='utf-8')
    return out,rows
