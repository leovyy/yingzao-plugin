"""工作台静态 PNG 交付。只在内存中比较候选编码，保留项目母版。"""
import io
import struct
import zlib

from PIL import Image

from compression_pipeline import PNG, chunk, chunks, digest, rgba


def _inspect(raw):
    if not raw.startswith(PNG) or len(raw)>48*1024*1024:
        raise ValueError('请使用不超过 48 MiB 的静态 PNG。')
    if len(raw)<33 or raw[8:16]!=b'\0\0\0\rIHDR':
        raise ValueError('PNG 文件头不完整。')
    width,height=struct.unpack('>II',raw[16:24])
    if not width or not height or width*height>16_000_000:
        raise ValueError('静态 PNG 超出工作台尺寸范围。')
    parts=chunks(raw)
    names=[name for name,_ in parts]
    if (names.count(b'IHDR')!=1 or names.count(b'IEND')!=1 or parts[-1]!=(b'IEND',b'')
            or b'IDAT' not in names or b'acTL' in names):
        raise ValueError('需要完整的单帧 PNG。')
    # 文件头、色彩块和尾部也必须完好，不能用重编码掩盖原图损坏。
    offset=8
    for name,body in parts:
        offset+=8+len(body)
        if zlib.crc32(body,zlib.crc32(name))!=int.from_bytes(raw[offset:offset+4],'big'):
            raise ValueError('PNG 数据块校验失败。')
        offset+=4
    # 原 IDAT 已校验。只需记住像素流在元数据之间的位置，释放大图的压缩数据副本。
    return [(name,b'' if name==b'IDAT' else body) for name,body in parts]


def _scanlines(image):
    """同一批像素计算五种可逆行滤波。按条带处理，首行借用前一个条带末行。"""
    import numpy as np
    width,height=image.size
    stride=width*len(image.getbands())
    batch=max(1, min(256,262144//stride))
    for top in range(0,height,batch):
        end=min(top+batch,height)
        block=np.asarray(image.crop((0,max(0,top-1),width,end)),dtype=np.int16)
        block=block.reshape(len(block),width,-1)
        cur=block[-(end-top):]
        up=block[:-1] if top else np.pad(cur[:-1],((1,0),(0,0),(0,0)))
        left=np.zeros_like(cur);left[:,1:]=cur[:,:-1]
        corner=np.zeros_like(up);corner[:,1:]=up[:,:-1]
        # PNG Paeth 平局时优先左、上、左上。残差写入时按字节取模。
        a=np.abs(up-corner);b=np.abs(left-corner);c=np.abs(up+left-2*corner)
        pred=np.where((a<=b)&(a<=c),left,np.where(b<=c,up,corner))
        yield [v.reshape(len(cur),stride).astype('uint8')
               for v in (cur,cur-left,cur-up,cur-(left+up)//2,cur-pred)]


def _encodings(image):
    import numpy as np
    # 大图限制同时驻留的压缩流；照片与线稿对行滤波及压缩策略的偏好不同。
    size=image.width*image.height
    trials=[('residual-filtered',zlib.Z_FILTERED)]
    if size<=6_000_000:trials.append(('residual-default',zlib.Z_DEFAULT_STRATEGY))
    if size<=3_000_000 and image.height<=16384:trials.append(('entropy-filtered',zlib.Z_FILTERED))
    streams=[(name,zlib.compressobj(9,memLevel=9,strategy=strategy),io.BytesIO()) for name,strategy in trials]
    for rows in _scanlines(image):
        def pack(choice):
            out=np.empty((len(choice),rows[0].shape[1]+1),dtype=np.uint8)
            out[:,0]=choice
            for index,values in enumerate(rows):
                mask=choice==index
                out[mask,1:]=values[mask]
            return out.tobytes()
        distance=[np.abs(r.view('int8').astype('int16')).sum(axis=1) for r in rows]
        residual=pack(np.argmin(distance,axis=0))
        for name,encoder,buffer in streams:
            data=residual
            if name=='entropy-filtered':
                # 各候选行等长，最大化 Σ n log n 等价于最小化字节分布熵。
                counts=np.arange(rows[0].shape[1]+1,dtype=float)
                costs=counts*np.log2(np.maximum(counts,1))
                scores=[[costs[np.bincount(row)].sum() for row in r] for r in rows]
                data=pack(np.argmax(scores,axis=0))
            buffer.write(encoder.compress(data))
    for name,encoder,buffer in streams:
        buffer.write(encoder.flush())
        yield name,buffer.getvalue()


def optimize_png(raw: bytes) -> tuple[bytes,dict]:
    parts=_inspect(raw)
    before=rgba(raw)
    header=parts[0][1]
    names={name for name,_ in parts}
    best=raw
    method='original'
    tried=['original']
    # 内容凭证可能覆盖压缩字节。静态工作副本可以优化，凭证原件须原样交付。
    if names & {b'caBX',b'dSIG'}:
        method='original-protected'
    elif header[8]!=8 or header[9] not in (0,2,4,6) or header[10:]!=b'\0\0\0' or max(before[0])>65535:
        method='original-encoding'
    else:
        with Image.open(io.BytesIO(raw)) as image:
            # 仅对确认不依赖颜色类型的元数据移除冗余 alpha。半透明和透明下的 RGB 均不能丢。
            safe={b'IHDR',b'IDAT',b'IEND',b'iCCP',b'sRGB',b'gAMA',b'cHRM',b'pHYs',b'tEXt',b'iTXt',b'zTXt'}
            opaque=image.mode=='RGBA' and names<=safe and image.getextrema()[3]==(255,255)
            if opaque:
                image=image.convert('RGB')
                header=header[:9]+b'\x02'+header[10:]
            # 只替换图像数据；保留原元数据载荷及其相对于像素的顺序。
            prefix=bytearray(PNG+chunk(b'IHDR',header));suffix=bytearray()
            target=prefix
            for name,body in parts[1:]:
                if name==b'IDAT':target=suffix
                else:target.extend(chunk(name,body))
            for name,payload in _encodings(image):
                label=('opaque-rgb-' if opaque else '')+name
                tried.append(label)
                if len(prefix)+len(payload)+12+len(suffix)<len(best):
                    best=b''.join((prefix,chunk(b'IDAT',payload),suffix))
                    method=label
    # 按通道校验整图，包括 alpha 为零处的隐藏颜色。校验失败不得报告成功。
    if best is not raw and rgba(best)!=before:
        raise ValueError('交付图尺寸、颜色或透明度与原稿不一致。')
    return best,dict(original_bytes=len(raw),bytes=len(best),saved_bytes=len(raw)-len(best),
                     method=method,verified=True,encoders_tried=tried,pixel_size=list(before[0]),
                     rgba_sha256=before[1],before_sha256=digest(raw),after_sha256=digest(best))
