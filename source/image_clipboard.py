"""Explicit, bounded Windows image clipboard I/O; no polling or network.

PNG and DIBV5 preserve alpha. A white-backed 24-bit DIB serves older receivers
which cannot represent alpha. Native memory ownership follows SetClipboardData.
"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import io
import os
from pathlib import Path
import struct
import time
import uuid
import warnings
from PIL import Image,ImageOps

MAX_PIXELS=24_000_000
MAX_TOTAL_PIXELS=48_000_000
MAX_ENCODED_BYTES=40*1024*1024
MAX_TOTAL_ENCODED_BYTES=80*1024*1024
MAX_DIB_BYTES=MAX_PIXELS*4+4096
MAX_IMAGES=16
CF_DIB=8
CF_HDROP=15
CF_DIBV5=17
EXTENSIONS=frozenset(('.png','.jpg','.jpeg','.webp','.avif','.bmp','.gif','.tif','.tiff'))

class ClipboardImageError(ValueError):pass

def _dimensions(size):
    width,height=size
    if not (0<width<=16384 and 0<height<=16384 and width*height<=MAX_PIXELS):
        raise ClipboardImageError('图片须在2400万像素以内，宽高不超过16384。')

def _normalized(image):
    if not isinstance(image,Image.Image):raise ClipboardImageError('没有可复制的图片。')
    _dimensions(image.size)
    result=image.convert('RGBA');result.info.clear()
    return result

def _decode_image(data,*,png_only=False):
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_ENCODED_BYTES:raise ClipboardImageError('剪贴板图片为空或超过40 MiB。')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as source:
                if png_only and source.format!='PNG':raise ClipboardImageError('剪贴板PNG图片格式无效。')
                _dimensions(source.size)
                result=_normalized(ImageOps.exif_transpose(source))
        return result
    except ClipboardImageError:raise
    except (OSError,ValueError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise ClipboardImageError('剪贴板图片无法读取，请重新复制图片后再试。') from None

def encode_png(image):
    image=_normalized(image);output=io.BytesIO();image.save(output,'PNG')
    result=output.getvalue()
    if len(result)>MAX_ENCODED_BYTES:raise ClipboardImageError('图片编码后超过40 MiB，请先缩小图片。')
    return result

def encode_dibv5(image):
    image=_normalized(image);width,height=image.size;pixels=image.tobytes('raw','BGRA')
    header=struct.pack('<IiiHHIIiiII',124,width,-height,1,32,3,len(pixels),0,0,0,0)
    header+=struct.pack('<IIIII',0x00ff0000,0x0000ff00,0x000000ff,0xff000000,0x73524742)
    header+=bytes(36)+struct.pack('<IIIIIII',0,0,0,4,0,0,0)
    assert len(header)==124
    return header+pixels

def encode_dib(image):
    image=_normalized(image)
    # Legacy CF_DIB has no dependable alpha contract. Keep the preferred PNG
    # and explicit-alpha DIBV5 untouched and provide an opaque compatibility copy.
    background=Image.new('RGB',image.size,'white');background.paste(image,mask=image.getchannel('A'))
    output=io.BytesIO();background.save(output,'BMP');return output.getvalue()[14:]

def decode_dib(data):
    """Validate packed DIB offsets/stride before asking Pillow to decode it."""
    if not isinstance(data,bytes) or not 12<=len(data)<=MAX_DIB_BYTES:raise ClipboardImageError('剪贴板位图数据为空或过大。')
    header_size=struct.unpack_from('<I',data)[0]
    if header_size==12:
        _,width,height,planes,bits=struct.unpack_from('<IHHHH',data)
        compression=0;colors=0;palette_bytes=3
    elif header_size in (40,52,56,108,124) and len(data)>=header_size:
        width,height,planes,bits,compression=struct.unpack_from('<iiHHI',data,4)
        colors=struct.unpack_from('<I',data,32)[0];palette_bytes=4
    else:raise ClipboardImageError('剪贴板位图头无效，请尝试复制PNG图片。')
    _dimensions((width,abs(height)))
    if not height or planes!=1 or bits not in (1,4,8,16,24,32) or compression not in (0,3):
        raise ClipboardImageError('这种剪贴板位图格式暂不支持，请尝试复制PNG图片。')
    if compression==3 and bits not in (16,24,32):raise ClipboardImageError('剪贴板位图色彩格式无效。')
    if colors>256:raise ClipboardImageError('剪贴板位图颜色表无效。')
    palette=(colors or 1<<bits) if bits<=8 else colors
    if bits<=8 and palette>1<<bits:raise ClipboardImageError('剪贴板位图颜色表无效。')
    offset=header_size+palette*palette_bytes+(12 if header_size==40 and compression==3 else 0)
    stride=((width*bits+31)//32)*4;required=stride*abs(height)
    if offset>len(data) or required>len(data)-offset:raise ClipboardImageError('剪贴板位图像素数据不完整。')
    if header_size==124:
        profile,size=struct.unpack_from('<II',data,112)
        if size and (size>1024*1024 or profile<offset+required or profile+size>len(data)):
            raise ClipboardImageError('剪贴板位图颜色配置无效。')
    bitmap=struct.pack('<2sIHHI',b'BM',len(data)+14,0,0,offset+14)+data
    try:
        with Image.open(io.BytesIO(bitmap)) as source:
            if source.size!=(width,abs(height)):raise ClipboardImageError('剪贴板位图尺寸无效。')
            result=_normalized(source)
        return result
    except ClipboardImageError:raise
    except (OSError,ValueError):raise ClipboardImageError('剪贴板位图无法读取，请尝试复制PNG图片。') from None

class _WindowsClipboard:
    def __init__(self):
        if os.name!='nt':raise ClipboardImageError('图片剪贴板目前需要 Windows。')
        self.user=ctypes.WinDLL('user32',use_last_error=True);self.kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        self.shell=ctypes.WinDLL('shell32',use_last_error=True)
        def declare(library,name,args,result):
            function=getattr(library,name);function.argtypes=args;function.restype=result;return function
        declare(self.user,'OpenClipboard',[wintypes.HWND],wintypes.BOOL)
        declare(self.user,'CloseClipboard',[],wintypes.BOOL)
        declare(self.user,'EmptyClipboard',[],wintypes.BOOL)
        declare(self.user,'IsClipboardFormatAvailable',[wintypes.UINT],wintypes.BOOL)
        declare(self.user,'RegisterClipboardFormatW',[wintypes.LPCWSTR],wintypes.UINT)
        declare(self.user,'GetClipboardData',[wintypes.UINT],wintypes.HANDLE)
        declare(self.user,'SetClipboardData',[wintypes.UINT,wintypes.HANDLE],wintypes.HANDLE)
        declare(self.user,'CreateWindowExW',[wintypes.DWORD,wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.DWORD,
            ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.HWND,wintypes.HMENU,wintypes.HINSTANCE,ctypes.c_void_p],wintypes.HWND)
        declare(self.user,'DestroyWindow',[wintypes.HWND],wintypes.BOOL)
        declare(self.user,'IsWindow',[wintypes.HWND],wintypes.BOOL)
        declare(self.kernel,'GlobalSize',[wintypes.HGLOBAL],ctypes.c_size_t)
        declare(self.kernel,'GlobalLock',[wintypes.HGLOBAL],ctypes.c_void_p)
        declare(self.kernel,'GlobalUnlock',[wintypes.HGLOBAL],wintypes.BOOL)
        declare(self.kernel,'GlobalAlloc',[wintypes.UINT,ctypes.c_size_t],wintypes.HGLOBAL)
        declare(self.kernel,'GlobalFree',[wintypes.HGLOBAL],wintypes.HGLOBAL)
        declare(self.kernel,'GetDriveTypeW',[wintypes.LPCWSTR],wintypes.UINT)
        declare(self.shell,'DragQueryFileW',[wintypes.HANDLE,wintypes.UINT,wintypes.LPWSTR,wintypes.UINT],wintypes.UINT)
        self.png_format=self.user.RegisterClipboardFormatW('PNG')
        if not self.png_format:raise ClipboardImageError('无法注册PNG剪贴板格式。')
    def has_format(self,kind):return bool(self.user.IsClipboardFormatAvailable(kind))
    def open(self,owner):return bool(self.user.OpenClipboard(owner))
    def close(self):self.user.CloseClipboard()
    def empty(self):return bool(self.user.EmptyClipboard())
    def set_data(self,kind,handle):return bool(self.user.SetClipboardData(kind,handle))
    def free(self,handle):self.kernel.GlobalFree(handle)
    def owner(self,hwnd):
        if hwnd:
            if not self.user.IsWindow(hwnd):raise ClipboardImageError('图片窗口已关闭，请重新打开后复制。')
            return hwnd,False
        owner=self.user.CreateWindowExW(0,'STATIC','Yingzao image clipboard',0,0,0,0,0,wintypes.HWND(-3),None,None,None)
        if not owner:raise ClipboardImageError('无法准备图片剪贴板窗口。')
        return owner,True
    def destroy_owner(self,owner):self.user.DestroyWindow(owner)
    def allocate(self,data):
        handle=self.kernel.GlobalAlloc(0x42,len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
        if not handle:raise ClipboardImageError('无法为复制图片分配内存。')
        pointer=self.kernel.GlobalLock(handle)
        if not pointer:self.free(handle);raise ClipboardImageError('无法准备图片剪贴板内存。')
        try:
            try:ctypes.memmove(pointer,data,len(data))
            finally:self.kernel.GlobalUnlock(handle)
        except BaseException:
            # This handle has not reached copy_image's ownership table yet.
            # Unlock first; freeing a still-locked movable handle can fail.
            self.free(handle)
            raise
        return handle
    def read_bytes(self,kind,limit):
        handle=self.user.GetClipboardData(kind)
        if not handle:raise ClipboardImageError('无法读取剪贴板图片，请重新复制。')
        size=self.kernel.GlobalSize(handle)
        if not 0<size<=limit:raise ClipboardImageError('剪贴板图片为空或过大。')
        pointer=self.kernel.GlobalLock(handle)
        if not pointer:raise ClipboardImageError('无法锁定剪贴板图片，请稍后再试。')
        try:return ctypes.string_at(pointer,size)
        finally:self.kernel.GlobalUnlock(handle)
    def read_files(self):
        handle=self.user.GetClipboardData(CF_HDROP)
        if not handle:raise ClipboardImageError('无法读取复制的图片文件。')
        count=self.shell.DragQueryFileW(handle,0xffffffff,None,0)
        if count>256:raise ClipboardImageError('复制的文件过多，请一次选择最多16张图片。')
        result=[]
        for index in range(count):
            size=self.shell.DragQueryFileW(handle,index,None,0)
            if not 0<size<=32767:raise ClipboardImageError('复制的图片文件路径无效。')
            buffer=ctypes.create_unicode_buffer(size+1)
            if self.shell.DragQueryFileW(handle,index,buffer,size+1)!=size:raise ClipboardImageError('复制的图片文件路径不完整。')
            result.append(buffer.value)
        return result
    def is_local_path(self,path):return self.kernel.GetDriveTypeW(path.anchor)!=4

_NATIVE=None
def _get_native():
    global _NATIVE
    if _NATIVE is None:_NATIVE=_WindowsClipboard()
    return _NATIVE

@contextmanager
def _opened(native,owner=None):
    for attempt in range(4):
        if native.open(owner):break
        if attempt==3:raise ClipboardImageError('剪贴板正被其他程序占用，请稍后再试。')
        time.sleep(.025)
    try:yield
    finally:native.close()

def clipboard_has_images():
    native=_get_native()
    return any(native.has_format(kind) for kind in (CF_HDROP,native.png_format,CF_DIBV5,CF_DIB))

def _file_images(paths,native,max_images):
    selected=[];seen=set()
    for value in paths:
        if not isinstance(value,str) or value.startswith(('\\\\','//')) or '://' in value:continue
        path=Path(value)
        if path.suffix.lower() not in EXTENSIONS or not path.is_absolute():continue
        if not native.is_local_path(path):raise ClipboardImageError('只支持粘贴本机图片文件，请先将网络图片复制为图像。')
        key=os.path.normcase(str(path))
        if key not in seen:seen.add(key);selected.append(path)
    if len(selected)>max_images:raise ClipboardImageError('这次最多可粘贴 '+str(max_images)+' 张图片。')
    result=[];pixels=encoded=0
    for path in selected:
        try:
            if not path.is_file():raise ClipboardImageError('复制的图片文件已不存在，请重新选择。')
            size=path.stat().st_size;encoded+=size
            if not 0<size<=MAX_ENCODED_BYTES or encoded>MAX_TOTAL_ENCODED_BYTES:raise ClipboardImageError('复制的图片文件过大：每张40 MiB，总计80 MiB以内。')
            with warnings.catch_warnings():
                warnings.simplefilter('error',Image.DecompressionBombWarning)
                with Image.open(path) as source:
                    _dimensions(source.size);pixels+=source.width*source.height
                    if pixels>MAX_TOTAL_PIXELS:raise ClipboardImageError('本次图片总计超过4800万像素，请分批粘贴。')
                    image=_normalized(ImageOps.exif_transpose(source))
            image._clipboard_source_path=path
            image._clipboard_origin='file';result.append(image)
        except ClipboardImageError:raise
        except (OSError,ValueError,Image.DecompressionBombError,Image.DecompressionBombWarning):
            raise ClipboardImageError('复制的图片文件无法读取，请重新复制有效图片。') from None
    return result

def read_clipboard_images(max_images=MAX_IMAGES):
    if type(max_images) is not int or not 1<=max_images<=MAX_IMAGES:raise ClipboardImageError('粘贴图片数量须为1～16。')
    native=_get_native();files=None;data=None;kind=None
    if not any(native.has_format(candidate) for candidate in (CF_HDROP,native.png_format,CF_DIBV5,CF_DIB)):
        # Pure text must keep Tk's native paste path, even if another program
        # has the clipboard open. This probe does not open or read its content.
        return []
    with _opened(native):
        # Explorer file copies may contain a bitmap of the file icon. A file
        # list therefore wins, including returning [] for non-image files.
        if native.has_format(CF_HDROP):files=native.read_files()
        else:
            for candidate in (native.png_format,CF_DIBV5,CF_DIB):
                if native.has_format(candidate):
                    kind=candidate;data=native.read_bytes(kind,MAX_ENCODED_BYTES if kind==native.png_format else MAX_DIB_BYTES);break
    if files is not None:return _file_images(files,native,max_images)
    if data is None:return []
    image=_decode_image(data,png_only=True) if kind==native.png_format else decode_dib(data)
    image._clipboard_origin='png' if kind==native.png_format else 'bitmap'
    return [image]

def copy_image(image,owner_hwnd=None):
    image=_normalized(image)
    payloads=(encode_png(image),encode_dibv5(image),encode_dib(image))
    native=_get_native();handles={};owner=None;created=False
    try:
        for kind,data in zip((native.png_format,CF_DIBV5,CF_DIB),payloads):handles[kind]=native.allocate(data)
        owner,created=native.owner(owner_hwnd)
        with _opened(native,owner):
            if not native.empty():raise ClipboardImageError('无法更新剪贴板，请稍后再试。')
            copied=0;copied_alpha=False
            for kind,handle in list(handles.items()):
                if native.set_data(kind,handle):
                    handles.pop(kind);copied+=1;copied_alpha=copied_alpha or kind in (native.png_format,CF_DIBV5)
            if not copied:raise ClipboardImageError('图片未能写入剪贴板，请重新复制。')
            if image.getchannel('A').getextrema()!=(255,255) and not copied_alpha:
                raise ClipboardImageError('剪贴板透明格式写入失败，只有兼容位图可用；请重新复制以保留透明背景。')
    finally:
        for handle in handles.values():native.free(handle)
        if created:native.destroy_owner(owner)

def save_pasted_images(images,cache_directory):
    """Content-addressed persistent cache. No metadata, deletion, or silent resize."""
    images=list(images)
    if not images or len(images)>MAX_IMAGES:raise ClipboardImageError('请一次粘贴1～16张图片。')
    if sum(image.width*image.height for image in images if isinstance(image,Image.Image))>MAX_TOTAL_PIXELS:
        raise ClipboardImageError('本次图片总计超过4800万像素，请分批粘贴。')
    prepared=[];encoded=0
    for image in images:
        image=_normalized(image);data=encode_png(image);encoded+=len(data)
        if encoded>MAX_TOTAL_ENCODED_BYTES:raise ClipboardImageError('本次图片编码后超过80 MiB，请分批粘贴。')
        digest=hashlib.sha256(struct.pack('<II',*image.size)+image.tobytes()).hexdigest();prepared.append((digest,data))
    directory=Path(cache_directory)
    if any(parent.is_symlink() or (getattr(parent,'is_junction',lambda:False)()) for parent in (directory,*directory.parents)):
        raise ClipboardImageError('图片缓存目录不能是链接，请使用本机正常目录。')
    try:
        directory.mkdir(parents=True,exist_ok=True);result=[]
        for digest,data in prepared:
            path=directory/('clipboard-'+digest+'.png')
            if path.is_symlink():raise ClipboardImageError('图片缓存文件无效。')
            if path.exists():
                if not path.is_file() or path.stat().st_size>MAX_ENCODED_BYTES or path.read_bytes()!=data:
                    raise ClipboardImageError('已有图片缓存内容不匹配，请更换缓存目录。')
            else:
                temporary=directory/('.clipboard-'+uuid.uuid4().hex+'.tmp')
                try:
                    with temporary.open('xb') as output:output.write(data)
                    temporary.replace(path)
                finally:
                    if temporary.exists():temporary.unlink()
            result.append(path)
        return result
    except ClipboardImageError:raise
    except OSError:raise ClipboardImageError('无法保存粘贴图片，请检查结果目录写入权限。') from None
