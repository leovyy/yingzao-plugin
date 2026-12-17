"""Lossless APNG assembly from already encoded RGBA PNG frames.

Streams one PNG chunk at a time; no second full animation image list or
re-encoding is needed. The PNG filter/zlib bytes remain unchanged.
"""
import binascii,struct
from pathlib import Path

SIGNATURE=b'\x89PNG\r\n\x1a\n'

def _chunks(path):
    with Path(path).open('rb') as stream:
        if stream.read(8)!=SIGNATURE:raise ValueError('Actual APNG source is not PNG.')
        while True:
            head=stream.read(8)
            if len(head)!=8:raise ValueError('Truncated PNG source.')
            size,kind=struct.unpack('>I4s',head)
            if size>256*1024*1024:raise ValueError('PNG chunk exceeds bounded reader size.')
            data=stream.read(size);crc=stream.read(4)
            if len(data)!=size or len(crc)!=4 or struct.unpack('>I',crc)[0]!=binascii.crc32(kind+data)&0xffffffff:raise ValueError('PNG chunk checksum differs.')
            yield kind,data
            if kind==b'IEND':break

def _write(stream,kind,data):
    stream.write(struct.pack('>I',len(data))+kind+data+struct.pack('>I',binascii.crc32(kind+data)&0xffffffff))

def assemble(paths,output,durations,loop=True):
    paths=[Path(p) for p in paths];output=Path(output)
    if not paths or len(paths)!=len(durations) or any(type(x)is not int or not 1<=x<=65535 for x in durations):raise ValueError('APNG needs actual frames and integer millisecond durations.')
    header=None;sequence=0
    with output.open('xb') as stream:
        stream.write(SIGNATURE)
        for i,path in enumerate(paths):
            control_written=False;image_chunks=0
            for kind,data in _chunks(path):
                if kind==b'IHDR':
                    if i==0:
                        header=data;width,height,depth,colour,_,_,interlace=struct.unpack('>IIBBBBB',data)
                        if depth!=8 or colour!=6 or interlace!=0:raise ValueError('APNG needs canonical noninterlaced RGBA8 frames.')
                        _write(stream,kind,data);_write(stream,b'acTL',struct.pack('>II',len(paths),0 if loop else 1))
                    elif data!=header:raise ValueError('APNG frame canvas or pixel format changed.')
                elif kind==b'IDAT':
                    if not control_written:
                        _write(stream,b'fcTL',struct.pack('>IIIIIHHBB',sequence,width,height,0,0,durations[i],1000,0,0));sequence+=1;control_written=True
                    if i==0:_write(stream,b'IDAT',data)
                    else:_write(stream,b'fdAT',struct.pack('>I',sequence)+data);sequence+=1
                    image_chunks+=1
                elif i==0 and kind in {b'iCCP',b'sRGB',b'gAMA',b'cHRM',b'pHYs'}:_write(stream,kind,data)
                elif kind in {b'acTL',b'fcTL',b'fdAT'}:raise ValueError('APNG input must be a still PNG frame.')
            if not image_chunks:raise ValueError('PNG frame has no encoded pixels.')
        _write(stream,b'IEND',b'')
    return dict(engine='streamed-existing-png-chunks',before_bytes=output.stat().st_size,after_bytes=output.stat().st_size,lossless=True,frames=len(paths),reencoded_frames=0)
