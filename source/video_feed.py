"""Local FFmpeg compression and a sampled, timestamped video reference."""
import hashlib,io,math,os,shutil,subprocess,time
from pathlib import Path

from PIL import Image,ImageDraw,ImageOps,PngImagePlugin

VIDEO_EXTENSIONS=frozenset({'.mp4','.m4v','.mov','.mkv','.webm','.avi'})
MAX_VIDEO_BYTES=500_000_000
SIZE_MESSAGE='视频超过 500 MB，任务已取消。'


class VideoTooLarge(ValueError):pass


def check_size(size):
    if size>MAX_VIDEO_BYTES:raise VideoTooLarge(SIZE_MESSAGE)
    if size<=0:raise ValueError('视频文件为空。')


def copy_video(source,destination,size):
    check_size(size)
    digest=hashlib.sha256()
    remaining=size
    with destination.open('xb') as output:
        while remaining:
            block=source.read(min(remaining,1024*1024))
            if not block:raise ValueError('视频上传未完成。')
            output.write(block);digest.update(block);remaining-=len(block)
    return digest.hexdigest()


def resolve_executable(root=None,*,cached=False):
    from app_paths import data_root
    from video_runtime import bundled_executable,managed_executable
    configured=os.environ.get('YINGZAO_FFMPEG')
    if configured:
        path=Path(configured).expanduser()
        if not path.is_absolute() or not path.is_file():raise ValueError('指定的视频组件路径无效，请检查 YINGZAO_FFMPEG 设置。')
        return str(path),'configured'
    bundled=bundled_executable(cached=cached)
    if bundled:return bundled,'bundled'
    managed=managed_executable(root or data_root(),cached=cached)
    if managed:return managed,'repaired'
    installed=shutil.which('ffmpeg')
    if installed:return installed,'system'
    raise ValueError('内置视频组件缺失或损坏，请在「连接与设置 → 视频组件」修复，或通过软件更新重新安装。')


def executable(root=None):return resolve_executable(root)[0]


def encode_video(source,target,stop):
    size=source.stat().st_size;check_size(size)
    if stop.is_set():raise ValueError('视频压缩已停止。')
    args=[executable(),'-nostdin','-hide_banner','-v','error','-xerror','-y',
          '-protocol_whitelist','file','-format_whitelist','mov,matroska,webm,avi',
          '-threads','2','-i',str(source),'-map','0:V:0','-map','0:a:0?',
          '-map_metadata','-1','-map_chapters','-1','-filter_threads','1',
          '-vf',"scale=w='min(1280,iw)':h='min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
          '-c:v','libx264','-preset','fast','-crf','29','-pix_fmt','yuv420p','-threads','2',
          '-c:a','aac','-b:a','96k','-movflags','+faststart',str(target)]
    deadline=time.monotonic()+3600
    with subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as process:
        while process.poll() is None:
            if target.exists() and target.stat().st_size>MAX_VIDEO_BYTES:
                process.kill();process.wait();raise VideoTooLarge('压缩结果超过 500 MB，任务已取消。')
            if stop.wait(.2) or time.monotonic()>=deadline:
                process.kill();process.wait()
                raise ValueError('视频压缩已停止。' if stop.is_set() else '视频压缩超时。')
        if process.returncode or not target.is_file():raise ValueError('FFmpeg 无法压缩这段视频，请检查视频格式和文件是否完整。')
    after=target.stat().st_size;check_size(after)
    return dict(before_bytes=size,after_bytes=after,saved_percent=round(100*(1-after/size),2))


def _storyboard(target,digest):
    import cv2
    cap=cv2.VideoCapture(str(target),cv2.CAP_FFMPEG)
    try:
        fps=cap.get(cv2.CAP_PROP_FPS);frames=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or frames<1 or not math.isfinite(fps) or fps<=0:
            raise ValueError('压缩后无法读取视频画面。')
        count=min(6,frames);width,height=384,216
        cols=min(3,count)
        sheet=Image.new('RGB',(width*cols,(height+22)*math.ceil(count/cols)),(25,22,30))
        pen=ImageDraw.Draw(sheet);timestamps=[]
        for index in range(count):
            frame=min(frames-1,(2*index+1)*frames//(2*count))
            cap.set(cv2.CAP_PROP_POS_FRAMES,frame)
            ok,image=cap.read()
            if not ok:raise ValueError('压缩后无法提取视频画面。')
            rgb=Image.fromarray(cv2.cvtColor(image,cv2.COLOR_BGR2RGB))
            thumb=ImageOps.contain(rgb,(width,height));x=index%cols*width;y=index//cols*(height+22)
            sheet.paste(thumb,(x+(width-thumb.width)//2,y+(height-thumb.height)//2))
            seconds=frame/fps;timestamps.append(round(seconds,3))
            pen.text((x+10,y+height+4),f'{seconds:.2f} s',fill='white')
    finally:cap.release()
    info=PngImagePlugin.PngInfo();info.add_text('reference_video_sha256',digest)
    out=io.BytesIO();sheet.save(out,'PNG',pnginfo=info)
    return out.getvalue(),dict(duration_seconds=round(frames/fps,3),sample_times=timestamps)


def compress(source,target,digest,stop):
    result=encode_video(source,target,stop)
    if stop.is_set():raise ValueError('视频压缩已停止。')
    sheet,info=_storyboard(target,digest)
    info.update(source_sha256=digest,bytes_before=result['before_bytes'],bytes_after=result['after_bytes'])
    return sheet,info
