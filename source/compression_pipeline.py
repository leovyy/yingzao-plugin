"""Lossless delivery gate: optimize encoding, preserve original files and RGBA."""
import hashlib,io,json,os,struct,subprocess,tempfile,zlib
from pathlib import Path
from PIL import Image

PNG=b'\x89PNG\r\n\x1a\n'
LARGE_PNG_PIXELS=16_000_000
def digest(data):return hashlib.sha256(data).hexdigest()
def rgba(data):
    with Image.open(io.BytesIO(data)) as im:
        if getattr(im,'n_frames',1)!=1:raise ValueError('动画素材需要保留全部帧，不能按静态图交付。')
        # Large atlases must not allocate another full RGBA byte string just
        # to hash pixels. Palette/transparency conversion stays stripe-local.
        pixels=hashlib.sha256()
        for top in range(0,im.height,64):pixels.update(im.crop((0,top,im.width,min(im.height,top+64))).convert('RGBA').tobytes())
        return im.size,pixels.hexdigest(),im.info.get('icc_profile')
def chunks(data):
    pos=8;result=[]
    while pos<len(data):
        length=struct.unpack('>I',data[pos:pos+4])[0];kind=data[pos+4:pos+8];body=data[pos+8:pos+8+length]
        if len(body)!=length or pos+length+12>len(data):raise ValueError('PNG数据不完整。')
        result.append((kind,body));pos+=length+12
    return result
def chunk(kind,body):return struct.pack('>I',len(body))+kind+body+struct.pack('>I',zlib.crc32(kind+body)&0xffffffff)

def _streamed_large_png(data,before):
    parts=chunks(data);decoder=zlib.decompressobj();encoder=zlib.compressobj(6);packed=[]
    for kind,body in parts:
        if kind!=b'IDAT':continue
        pending=body
        while pending:
            decoded=decoder.decompress(pending,1024*1024);pending=decoder.unconsumed_tail
            value=encoder.compress(decoded)
            if value:packed.append(value)
    tail=encoder.compress(decoder.flush())
    if tail:packed.append(tail)
    packed.append(encoder.flush())
    if not decoder.eof or decoder.unused_data:raise ValueError('大型PNG压缩流不完整。')
    out=io.BytesIO();out.write(PNG);inserted=False
    for kind,body in parts:
        if kind==b'IDAT':
            if not inserted:
                for value in packed:
                    if value:out.write(chunk(b'IDAT',value))
                inserted=True
        else:out.write(chunk(kind,body))
    candidate=out.getvalue()
    if len(candidate)>=len(data):candidate=data
    if rgba(candidate)!=before:raise ValueError('大型PNG逐行无损校验失败，未交付。')
    return candidate,dict(status='verified',engine='png-streamed-large-deflate',encoders_tried=['png-streamed-large-deflate'],before_bytes=len(data),after_bytes=len(candidate),before_sha256=digest(data),after_sha256=digest(candidate),rgba_sha256=before[1],pixel_size=list(before[0]),saved_percent=round(100*(1-len(candidate)/len(data)),2),lossless=True,alpha_preserved=True,icc_preserved=True,full_frame_filter_search=False,decoded_filter_buffer_limit=1024*1024)

def optimize_png(data,*,engine=True):
    if not data.startswith(PNG):raise ValueError('交付优化需要PNG素材。')
    before=rgba(data);candidate=data;method='already_optimal';attempted=[]
    if before[0][0]*before[0][1]>=LARGE_PNG_PIXELS:return _streamed_large_png(data,before)
    exe=Path(__file__).with_name('third_party')/'oxipng'/'oxipng.exe'
    manifest=exe.with_name('SOURCE.json')
    if engine and os.name=='nt' and exe.is_file() and manifest.is_file():
        attempted.append('locked-oxipng')
        lock=json.loads(manifest.read_text(encoding='utf-8'))
        if digest(exe.read_bytes())!=lock['binary_sha256']:raise ValueError('OxiPNG组件指纹变化，请修复安装。')
        with tempfile.TemporaryDirectory(prefix='yingzao-png-') as directory:
            source=Path(directory)/'source.png';target=Path(directory)/'output.png';source.write_bytes(data)
            result=subprocess.run([str(exe),'-o','4','--threads','2','--out',str(target),'--',str(source)],capture_output=True,timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if result.returncode!=0 or not target.is_file():raise ValueError('OxiPNG未完成压缩，素材暂不交付。')
            encoded=target.read_bytes()
            if rgba(encoded)!=before:raise ValueError('压缩改变了像素、尺寸或ICC信息，已拦截交付。')
            if len(encoded)<len(candidate):candidate=encoded;method='oxipng-10.2.1'
            else:method='oxipng-checked-original-smaller'
    else:
        attempted.append('png-deflate')
        # Safe portable fallback: retain every PNG chunk and exact filtered bytes.
        parts=chunks(data);compressed=b''.join(body for kind,body in parts if kind==b'IDAT')
        decoded=zlib.decompress(compressed);packed=zlib.compress(decoded,9);out=bytearray(PNG);inserted=False
        for kind,body in parts:
            if kind==b'IDAT':
                if not inserted:out.extend(chunk(kind,packed));inserted=True
            else:out.extend(chunk(kind,body))
        if len(out)<len(candidate):candidate=bytes(out)
        method='png-deflate-lossless'
        if engine:
            # Reuse bundled OpenCV/libpng; change only IDAT when IHDR matches.
            # Keep all original metadata, RGBA (including hidden RGB) and ICC.
            try:import cv2,numpy as np
            except ImportError:attempted.append('opencv-unavailable')
            else:
                with Image.open(io.BytesIO(data)) as im:array=cv2.cvtColor(np.asarray(im.convert('RGBA')),cv2.COLOR_RGBA2BGRA)
                original_header=next(body for kind,body in parts if kind==b'IHDR')
                strategies=[cv2.IMWRITE_PNG_STRATEGY_DEFAULT,cv2.IMWRITE_PNG_STRATEGY_FILTERED,cv2.IMWRITE_PNG_STRATEGY_RLE]
                for strategy in strategies:
                    params=[cv2.IMWRITE_PNG_COMPRESSION,9,cv2.IMWRITE_PNG_STRATEGY,strategy]
                    if hasattr(cv2,'IMWRITE_PNG_ALL_FILTERS'):params += [cv2.IMWRITE_PNG_FILTER,cv2.IMWRITE_PNG_ALL_FILTERS]
                    ok,encoded=cv2.imencode('.png',array,params);attempted.append('opencv-libpng-strategy-'+str(strategy))
                    if not ok:raise ValueError('本机PNG滤波编码失败，未交付。')
                    encoded_parts=chunks(encoded.tobytes())
                    if next(body for kind,body in encoded_parts if kind==b'IHDR')!=original_header:continue
                    payload=b''.join(body for kind,body in encoded_parts if kind==b'IDAT');out=bytearray(PNG);inserted=False
                    for kind,body in parts:
                        if kind==b'IDAT':
                            if not inserted:out.extend(chunk(kind,payload));inserted=True
                        else:out.extend(chunk(kind,body))
                    if len(out)<len(candidate):candidate=bytes(out);method='opencv-libpng-filter-search'
    if rgba(candidate)!=before:raise ValueError('无损校验失败，未交付。')
    report=dict(status='verified',engine=method,encoders_tried=attempted,before_bytes=len(data),after_bytes=len(candidate),before_sha256=digest(data),after_sha256=digest(candidate),rgba_sha256=before[1],pixel_size=list(before[0]),saved_percent=round(100*(1-len(candidate)/len(data)),2),lossless=True,alpha_preserved=True,icc_preserved=True)
    return candidate,report

def deliver(source,target):
    source=Path(source);target=Path(target)
    if source.resolve()==target.resolve():raise ValueError('交付压缩不能覆盖原素材。')
    data,report=optimize_png(source.read_bytes());target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
    if digest(target.read_bytes())!=report['after_sha256']:raise ValueError('交付文件保存校验失败。')
    return report


def optimize_animation(data):
    """Try a smaller lossless encoding and prove every visible RGBA frame/timing."""
    from PIL import ImageSequence
    def decode(value):
        with Image.open(io.BytesIO(value)) as image:
            fmt=image.format;loop=image.info.get('loop',0);icc=image.info.get('icc_profile')
            frames=[];durations=[]
            for frame in ImageSequence.Iterator(image):
                frames.append(frame.convert('RGBA').copy());durations.append(frame.info.get('duration',0))
            return fmt,frames,durations,loop,icc
    fmt,frames,durations,loop,icc=decode(data)
    if fmt not in ('PNG','WEBP') or len(frames)<2:raise ValueError('需要真实APNG或WebP动画。')
    options=dict(save_all=True,append_images=frames[1:],duration=durations,loop=loop)
    if icc is not None:options['icc_profile']=icc
    if fmt=='PNG':options.update(compress_level=9,optimize=True,disposal=0,blend=0)
    else:options.update(lossless=True,exact=True,method=6)
    buffer=io.BytesIO();frames[0].save(buffer,fmt,**options);candidate=buffer.getvalue()
    _,actual,timing,repeat,profile=decode(candidate)
    if len(actual)!=len(frames) or timing!=durations or repeat!=loop or profile!=icc:raise ValueError('动画压缩改变了帧数、时长或色彩信息。')
    for original,encoded in zip(frames,actual):
        if encoded.size!=original.size or encoded.getchannel('A').tobytes()!=original.getchannel('A').tobytes():raise ValueError('动画压缩改变了尺寸或alpha。')
        # WebP may normalize hidden RGB; visible pixels and all alpha remain exact.
        mask=original.getchannel('A').point(lambda x:255 if x else 0)
        zero=Image.new('RGBA',original.size)
        if Image.composite(original,zero,mask).tobytes()!=Image.composite(encoded,zero,mask).tobytes():raise ValueError('动画压缩改变了可见像素。')
    if len(candidate)>=len(data):candidate=data
    return candidate,dict(status='verified',engine='pillow-lossless-animation',before_bytes=len(data),after_bytes=len(candidate),
        before_sha256=digest(data),after_sha256=digest(candidate),frames=len(frames),lossless=True,alpha_preserved=True,
        timing_preserved=True,saved_percent=round(100*(1-len(candidate)/len(data)),2))
