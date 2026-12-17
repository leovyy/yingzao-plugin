"""Fetch a finite public Pinterest playlist into bounded local media files."""
import hashlib,http.client,re,subprocess,tempfile,time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin,urlsplit

from video_feed import MAX_VIDEO_BYTES,SIZE_MESSAGE,VideoTooLarge,executable
from web_image_drop import _image_connection,_pinterest_media_host,image_url

MAX_PLAYLIST=512*1024
MAX_FILES=512
URI=re.compile(r'(?<=[:,])URI="([^"]+)"')


def _url(base,reference):
    value=image_url(urljoin(base,reference))
    if not _pinterest_media_host(urlsplit(value).hostname):raise ValueError('Pinterest 视频引用了未获支持的媒体地址。')
    return value


@contextmanager
def _response(url,stop,deadline):
    for redirects in range(4):
        if stop.is_set() or time.monotonic()>deadline:raise ValueError('Pinterest 视频下载已停止或超时。')
        parsed=urlsplit(url);connection=_image_connection(parsed.hostname,timeout=12)
        try:
            connection.request('GET',parsed.path+('?' +parsed.query if parsed.query else ''),
                headers={'User-Agent':'Yingzao/1.0','Accept-Encoding':'identity'})
            response=connection.getresponse()
            if response.status in (301,302,303,307,308):
                location=response.getheader('Location')
                if redirects==3 or not location:raise ValueError('Pinterest 视频地址重定向过多。')
                url=_url(url,location);continue
            if response.status!=200:raise ValueError(f'Pinterest 未返回视频内容（HTTP {response.status}）。')
            yield url,response
            return
        finally:connection.close()


def _playlist(url,stop,deadline):
    with _response(url,stop,deadline) as (resolved,response):
        data=response.read(MAX_PLAYLIST+1)
    if len(data)>MAX_PLAYLIST:raise ValueError('Pinterest 视频播放列表过大。')
    lines=[line.strip() for line in data.decode('utf-8-sig').splitlines() if line.strip()]
    if not lines or lines[0]!='#EXTM3U':raise ValueError('Pinterest 未返回有效的视频播放列表。')
    return resolved,lines


def _variant(lines):
    variants=[]
    for header,reference in zip(lines,lines[1:]):
        if header.startswith('#EXT-X-STREAM-INF:') and not reference.startswith('#'):
            resolution=re.search(r'\bRESOLUTION=(\d+)x(\d+)',header)
            dimensions=[int(n) for n in resolution.groups()] if resolution else [0,0]
            variants.append((max(dimensions),header,reference))
    return max(variants,key=lambda row:row[0],default=None)


def fetch_stream(url,folder,stop):
    import os
    deadline=time.monotonic()+900
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        staging=Path(temp);downloaded={};size=0

        def media(base,reference):
            nonlocal size
            asset=_url(base,reference)
            if asset in downloaded:return downloaded[asset]
            if len(downloaded)>=MAX_FILES:raise ValueError('Pinterest 视频分段过多。')
            suffix=Path(urlsplit(asset).path).suffix.lower()
            local=f'media-{len(downloaded)}'+(suffix if suffix in ('.ts','.aac') else '.mp4')
            with _response(asset,stop,deadline) as (_,response), (staging/local).open('xb') as output:
                length=response.getheader('Content-Length')
                if length and length.isdecimal() and size+int(length)>MAX_VIDEO_BYTES:raise VideoTooLarge(SIZE_MESSAGE)
                while True:
                    if stop.is_set() or time.monotonic()>deadline:raise ValueError('Pinterest 视频下载已停止或超时。')
                    chunk=response.read(min(1024*1024,MAX_VIDEO_BYTES+1-size))
                    if not chunk:break
                    size+=len(chunk)
                    if size>MAX_VIDEO_BYTES:raise VideoTooLarge(SIZE_MESSAGE)
                    output.write(chunk)
            downloaded[asset]=local
            return local

        def save_playlist(base,lines,name):
            if '#EXT-X-ENDLIST' not in lines or not any(line.startswith('#EXTINF:') for line in lines):
                raise ValueError('Pinterest 未提供可完整下载的视频。')
            local=[]
            for line in lines:
                if line.startswith('#EXT-X-KEY:') and line!='#EXT-X-KEY:METHOD=NONE':
                    raise ValueError('此 Pinterest 视频使用了受保护的分段。')
                if line.startswith('#EXT-X-MAP:'):
                    match=URI.search(line)
                    if not match:raise ValueError('Pinterest 视频初始化分段无效。')
                    bounds=re.search(r'[:,]BYTERANGE="(\d+(?:@\d+)?)"',line)
                    line='#EXT-X-MAP:URI="'+media(base,match[1])+'"'
                    if bounds:line+=',BYTERANGE="'+bounds[1]+'"'
                elif not line.startswith('#'):line=media(base,line)
                elif not line.startswith(('#EXTM3U','#EXTINF:','#EXT-X-VERSION:','#EXT-X-TARGETDURATION:',
                        '#EXT-X-MEDIA-SEQUENCE:','#EXT-X-PLAYLIST-TYPE:','#EXT-X-BYTERANGE:',
                        '#EXT-X-DISCONTINUITY','#EXT-X-INDEPENDENT-SEGMENTS','#EXT-X-ENDLIST')):continue
                local.append(line)
            (staging/name).write_text('\n'.join(local)+'\n',encoding='utf-8')

        try:
            base,lines=_playlist(_url(url,url),stop,deadline)
            variant=_variant(lines)
            entry='video.m3u8'
            if variant:
                _,header,reference=variant
                resolved,video=_playlist(_url(base,reference),stop,deadline)
                save_playlist(resolved,video,entry)
                group=re.search(r'\bAUDIO="([^"]+)"',header)
                if group:
                    marker='GROUP-ID="'+group[1]+'"'
                    audio=next((URI.search(line) for line in lines if line.startswith('#EXT-X-MEDIA:TYPE=AUDIO,')
                                and marker in line and URI.search(line)),None)
                    if not audio:raise ValueError('Pinterest 视频的音轨播放列表不可用。')
                    audio_base,audio_lines=_playlist(_url(base,audio[1]),stop,deadline)
                    save_playlist(audio_base,audio_lines,'audio.m3u8')
                    (staging/'master.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="audio",DEFAULT=YES,URI="audio.m3u8"\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,AUDIO="audio"\nvideo.m3u8\n',encoding='utf-8')
                    entry='master.m3u8'
            else:save_playlist(base,lines,entry)
        except (OSError,http.client.HTTPException) as exc:
            raise ValueError('无法通过 HTTPS 下载 Pinterest 视频。') from exc

        target=staging/'joined.mp4'
        args=[executable(),'-nostdin','-hide_banner','-v','error','-xerror','-protocol_whitelist','file',
              '-format_whitelist','hls,mov,mpegts,aac','-i',str(staging/entry),
              '-map','0:V:0','-map','0:a:0?','-c','copy',str(target)]
        with subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as process:
            while process.poll() is None:
                if target.exists() and target.stat().st_size>MAX_VIDEO_BYTES:
                    process.kill();process.wait();raise VideoTooLarge(SIZE_MESSAGE)
                if stop.wait(.2) or time.monotonic()>deadline:
                    process.kill();process.wait();raise ValueError('Pinterest 视频合并已停止或超时。')
            if process.returncode or not target.is_file():raise ValueError('无法合并 Pinterest 视频分段。')
        if target.stat().st_size>MAX_VIDEO_BYTES:raise VideoTooLarge(SIZE_MESSAGE)
        with target.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        output=folder/'pinterest.mp4';os.replace(target,output)
    return dict(path=str(output),name='Pinterest 参考视频.mp4',sha256=digest,source_url=url,media='video')
