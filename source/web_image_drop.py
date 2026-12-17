"""Browser drag payloads and bounded public HTTPS media reads.

CF_HTML reference: https://learn.microsoft.com/windows/win32/dataxchg/html-clipboard-format
No browser cookies, account state, page scripts, or model credentials are used.
"""
import hashlib,http.client,io,ipaddress,json,re,time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit,urljoin,urldefrag,urlencode
from local_http_proxy import candidate_proxy_endpoints
from PIL import Image

MAX_PAYLOAD=256*1024
MAX_IMAGE=24*1024*1024
MAX_PIN_PAGE=6*1024*1024
PINTEREST_IMAGE_HOST='i.pinimg.com'
PINTEREST_PAGE_HOSTS={'pinterest.com','www.pinterest.com','pin.it'}
PINTEREST_MEDIA_HOSTS={PINTEREST_IMAGE_HOST,'v.pinimg.com','v1.pinimg.com'}
PIN_PATH=re.compile(r'/pin/(?:[^/]+--)?(\d{1,32})/?')
PIN_UNAVAILABLE='没有读到此图钉的公开视频或图片。请拖入本地文件，或使用公开媒体直链。'


def is_pinterest_page(url):
    return urlsplit(url).hostname in PINTEREST_PAGE_HOSTS


def _pinterest_media_host(host):
    return host in PINTEREST_MEDIA_HOSTS or bool(re.fullmatch(r'v\d{1,2}\.pinimg\.com',host or ''))


def video_suffix(url):
    from video_feed import VIDEO_EXTENSIONS
    suffix=Path(urlsplit(url).path).suffix.lower()
    return suffix if suffix in VIDEO_EXTENSIONS else ''


def is_web_video(url):
    parts=urlsplit(url)
    return bool(video_suffix(url) or (_pinterest_media_host(parts.hostname) and parts.path.lower().endswith('.m3u8')))

def image_url(value,*,allow_pin=False):
    if not isinstance(value,str) or not value or len(value)>8192 or any(ord(c)<32 for c in value):raise ValueError('图片地址无效。')
    value=urldefrag(value.strip())[0];u=urlsplit(value)
    if u.scheme!='https' or not u.hostname or u.username or u.password:raise ValueError('请拖入 HTTPS 图片，或先保存为本地图片。')
    if u.port not in (None,443):raise ValueError('图片服务需要使用标准 HTTPS 端口。')
    host=u.hostname.lower()
    if host in PINTEREST_PAGE_HOSTS:
        if allow_pin and (PIN_PATH.fullmatch(u.path) or host=='pin.it' and re.fullmatch(r'/[a-zA-Z0-9]{1,64}/?',u.path)):
            return value
        raise ValueError('请使用 Pinterest 单个图钉的链接，或直接拖入图片或视频文件。')
    if host=='localhost' or host.endswith(('.localhost','.local','.internal')):raise ValueError('不读取本机或内网图片地址，请拖入本地图片文件。')
    try:address=ipaddress.ip_address(host)
    except ValueError:address=None
    if address is not None and not address.is_global:raise ValueError('不读取本机或内网图片地址。')
    return value

class _Images(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=True);self.urls=[];self.videos=[]
    def handle_starttag(self,tag,attrs):
        if tag.lower()=='img':
            value=dict(attrs).get('src')
            if value and len(self.urls)<8:self.urls.append(value)
        if tag.lower() in ('video','source'):
            value=dict(attrs).get('src')
            if value and video_suffix(value) and len(self.videos)<8:self.videos.append(value)

def extract_urls(payload,allow_video=False):
    if not isinstance(payload,dict) or set(payload)-{'html','url','text'}:raise ValueError('网页拖入数据格式无效。')
    if any(not isinstance(v,str) for v in payload.values()) or sum(len(v.encode('utf-8')) for v in payload.values())>MAX_PAYLOAD:raise ValueError('网页拖入内容过大，请只拖一张图片。')
    html=payload.get('html','');parser=_Images()
    # Chromium supplies CF_HTML's entire document with its fragment delimiters.
    fragment=html.split('<!--StartFragment-->',1)[-1].split('<!--EndFragment-->',1)[0]
    parser.feed(fragment)
    source=re.search(r'^SourceURL:(https://[^\r\n]+)',html,re.M)
    base=source.group(1) if source else payload.get('url','').splitlines()[0] if payload.get('url') else ''
    links=[line.strip() for kind in ('url','text') for line in payload.get(kind,'').splitlines() if line.strip() and not line.startswith('#')]
    candidates=(parser.videos or [link for link in links if is_web_video(link)][:1]) if allow_video else []
    candidates=candidates or parser.urls
    if not candidates:
        if links:
            candidates=[next((link for link in links if link.lower().startswith('https://i.pinimg.com/')),links[0])]
    values=[]
    for value in candidates:
        value=image_url(urljoin(base,value) if base else value,allow_pin=allow_video)
        if value not in values:values.append(value)
    if not values:raise ValueError('没有读到图片地址。请拖动图片本身，或保存图片后再拖入。')
    return values


class _PinterestHTTPSConnection(http.client.HTTPSConnection):
    """Try discovered proxies with normal TLS verification before a pinned direct read."""
    def connect(self):
        from provider_config import PublicHTTPSConnection
        for host,port in candidate_proxy_endpoints(self.host)[:4]:
            proxy=http.client.HTTPSConnection(host,port,timeout=min(self.timeout,4),context=self._context)
            proxy.set_tunnel(self.host,self.port)
            try:
                proxy.connect()
            except (OSError,http.client.HTTPException):
                proxy.close()
                continue
            self.sock=proxy.sock
            self.sock.settimeout(self.timeout)
            return
        direct=PublicHTTPSConnection(self.host,self.port,timeout=self.timeout,context=self._context)
        direct.connect()
        self.sock=direct.sock


def _image_connection(host,timeout):
    if host in PINTEREST_PAGE_HOSTS or _pinterest_media_host(host):
        return _PinterestHTTPSConnection(host,443,timeout=timeout)
    from provider_config import PublicHTTPSConnection
    return PublicHTTPSConnection(host,443,timeout=timeout)


class _PinPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta={};self.documents=[];self.in_data=False

    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        if tag=='meta' and values.get('property') and values.get('content'):
            self.meta.setdefault(values['property'],values['content'])
        if tag=='script':
            self.in_data=values.get('id') in ('__PWS_DATA__','__PWS_INITIAL_PROPS__')

    def handle_endtag(self,tag):
        if tag=='script':self.in_data=False

    def handle_data(self,data):
        if self.in_data:
            try:self.documents.append(json.loads(data))
            except (ValueError,RecursionError):pass


def _objects(value):
    stack=[value]
    while stack:
        value=stack.pop()
        if isinstance(value,dict):
            yield value
            stack.extend(value.values())
        elif isinstance(value,list):stack.extend(value)


def _pin_asset(value):
    try:url=image_url(value)
    except (TypeError,ValueError):return None
    return url if _pinterest_media_host(urlsplit(url).hostname) else None


def _pin_media(page,pin_id):
    videos=set();streams=set();images=[]
    marked_video='video' in page.meta.get('og:type','').lower()
    for key in ('og:video:secure_url','og:video:url','og:video'):
        url=_pin_asset(page.meta.get(key))
        if url and video_suffix(url):videos.add(url)
    for document in page.documents:
        for obj in _objects(document):
            if not any(str(obj.get(key))==pin_id for key in ('id','pinId','pin_id')):continue
            marked_video=marked_video or obj.get('isVideo') is True or obj.get('is_video') is True or bool(obj.get('videos'))
            for key in ('video','videos','videoList','video_list','storyPinData','story_pin_data'):
                for stream in _objects(obj.get(key)):
                    for field in ('url','contentUrl','videoUrl'):
                        url=_pin_asset(stream.get(field))
                        if not url:continue
                        if video_suffix(url):videos.add(url)
                        elif is_web_video(url):streams.add(url)
            pictures=obj.get('images')
            if isinstance(pictures,dict):
                original=pictures.get('orig')
                if isinstance(original,dict):images.append(original.get('url'))
    if videos:
        def quality(url):
            heights=re.findall(r'(?<!\d)(\d{2,4})[pw](?!\w)',urlsplit(url).path.lower())
            return max(map(int,heights),default=0),url
        return max(videos,key=quality)
    if streams:return sorted(streams)[0]
    if marked_video:raise ValueError('此图钉是视频，但没有公开的可下载视频文件。请保存视频后再拖入。')
    for value in [*images,page.meta.get('og:image')]:
        url=_pin_asset(value)
        if url and urlsplit(url).hostname==PINTEREST_IMAGE_HOST and not video_suffix(url):return url
    raise ValueError(PIN_UNAVAILABLE)


def _pin_body(response,stop,deadline):
    content=bytearray()
    while True:
        if stop.is_set() or time.monotonic()>deadline:raise ValueError('读取 Pinterest 图钉已停止或超时。')
        block=response.read(min(65536,MAX_PIN_PAGE+1-len(content)))
        if not block:return content
        content.extend(block)
        if len(content)>MAX_PIN_PAGE:raise ValueError('Pinterest 图钉页面过大，请使用媒体直链或本地文件。')


def _pin_resource(ident,stop,deadline):
    path='/resource/PinResource/get/?'+urlencode({'source_url':f'/pin/{ident}/','data':json.dumps({
        'options':{'id':ident,'field_set_key':'unauth_react_main_pin'},'context':{}})})
    connection=_image_connection('www.pinterest.com',timeout=10)
    try:
        connection.request('GET',path,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json',
                           'Accept-Encoding':'identity','X-Pinterest-PWS-Handler':'www/pin/[id].js'})
        response=connection.getresponse()
        if response.status!=200:raise ValueError(PIN_UNAVAILABLE)
        data=json.loads(_pin_body(response,stop,deadline))['resource_response']['data']
        if not isinstance(data,dict) or str(data.get('id'))!=ident:raise ValueError(PIN_UNAVAILABLE)
    except (KeyError,TypeError,RecursionError) as exc:raise ValueError(PIN_UNAVAILABLE) from exc
    finally:connection.close()
    page=_PinPage();page.documents=[data]
    return _pin_media(page,ident)


def resolve_pinterest_pin(url,stop):
    url=image_url(url,allow_pin=True)
    deadline=time.monotonic()+35
    for redirects in range(4):
        if stop.is_set():raise ValueError('已停止读取 Pinterest 图钉。')
        parsed=urlsplit(url)
        if parsed.hostname not in PINTEREST_PAGE_HOSTS:raise ValueError(PIN_UNAVAILABLE)
        connection=_image_connection(parsed.hostname,timeout=10)
        try:
            connection.request('GET',parsed.path,headers={'User-Agent':'Mozilla/5.0','Accept':'text/html','Accept-Encoding':'identity'})
            response=connection.getresponse()
            if response.status in (301,302,303,307,308):
                location=response.getheader('Location')
                if redirects==3 or not location:raise ValueError(PIN_UNAVAILABLE)
                url=image_url(urljoin(url,location),allow_pin=True);continue
            match=PIN_PATH.fullmatch(parsed.path)
            if response.status!=200 or not match:raise ValueError(PIN_UNAVAILABLE)
            content=_pin_body(response,stop,deadline)
            page=_PinPage();page.feed(content.decode('utf-8',errors='replace'));page.close()
            canonical=page.meta.get('og:url')
            if canonical:
                linked=PIN_PATH.fullmatch(urlsplit(canonical).path)
                if not linked or linked[1]!=match[1]:
                    # Open Graph may describe a linked/reposted pin. Only the
                    # requested pin's explicitly identified records can win.
                    page.meta.clear()
            try:asset=_pin_media(page,match[1])
            except ValueError:asset=None
            if asset and is_web_video(asset):return asset
            try:return _pin_resource(match[1],stop,deadline)
            except (ValueError,OSError,http.client.HTTPException):
                if asset and not stop.is_set():return asset
                raise ValueError(PIN_UNAVAILABLE) from None
        except (OSError,http.client.HTTPException) as exc:
            raise ValueError('无法通过 HTTPS 读取 Pinterest 图钉。请稍后重试，或拖入已保存的文件。') from exc
        finally:connection.close()


def fetch_image(url,folder,stop=None):
    url=image_url(url);original=url;deadline=time.monotonic()+40;data=None
    for redirect in range(4):
        if stop and stop.is_set():raise ValueError('已停止读取网页图片。')
        u=urlsplit(url);connection=_image_connection(u.hostname,timeout=10)
        try:
            connection.request('GET',(u.path or '/')+('?' +u.query if u.query else ''),headers={'User-Agent':'Yingzao/1.0 (image import)','Accept':'image/png,image/jpeg,image/webp,image/*;q=0.8','Accept-Encoding':'identity'})
            response=connection.getresponse()
            if response.status in (301,302,303,307,308):
                if redirect==3 or not response.getheader('Location'):raise ValueError('图片地址重定向过多，请保存后拖入。')
                url=image_url(urljoin(url,response.getheader('Location')));continue
            if response.status in (401,403):raise ValueError('网站要求登录或不允许读取图片；请先保存图片，再拖给丫丫。')
            if response.status!=200:raise ValueError('网站未返回图片（HTTP '+str(response.status)+'），请先保存后拖入。')
            mime=response.getheader('Content-Type','').split(';')[0].lower()
            if mime in ('text/html','application/xhtml+xml'):raise ValueError('拖入的是网页链接，请拖动网页中的图片本身。')
            length=response.getheader('Content-Length')
            if length and (not length.isdecimal() or int(length)>MAX_IMAGE):raise ValueError('网页图片超过24MiB，请保存后使用本地导入。')
            parts=[];size=0
            while True:
                if time.monotonic()>deadline:raise ValueError('读取图片超时，请保存后拖入。')
                if stop and stop.is_set():raise ValueError('已停止读取网页图片。')
                chunk=response.read(min(65536,MAX_IMAGE+1-size))
                if not chunk:break
                size+=len(chunk)
                if size>MAX_IMAGE:raise ValueError('网页图片超过24MiB。')
                parts.append(chunk)
            data=b''.join(parts);break
        except OSError as exc:
            raise ValueError('无法通过 HTTPS 读取网页图片。请在浏览器中把图片保存到本地，再拖入喂图。') from exc
        finally:connection.close()
    if not data:raise ValueError('网站没有返回图片内容。')
    try:
        with Image.open(io.BytesIO(data)) as im:
            suffix={'PNG':'.png','JPEG':'.jpg','WEBP':'.webp','GIF':'.gif','BMP':'.bmp','AVIF':'.avif'}.get(im.format)
            if not suffix or im.width*im.height>40_000_000:raise ValueError('图片格式或尺寸不适合直接喂入，请保存后检查。')
            im.verify()
    except (OSError,Image.DecompressionBombError) as exc:raise ValueError('返回内容不是有效图片，请保存后检查。') from exc
    digest=hashlib.sha256(data).hexdigest();folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    path=folder/(digest+suffix);path.write_bytes(data)
    return dict(path=str(path),name='网页参考'+suffix,sha256=digest,source_url=original)


def fetch_reference(url,folder,stop=None):
    """Use the same Pinterest asset's original variant; never upscale pixels."""
    url=image_url(url);u=urlsplit(url)
    match=re.fullmatch(r'/(?:\d+x(?:\d+)?(?:_[a-z]+)?|originals)/([a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]+\.(?:jpg|jpeg|png|webp))',u.path,re.I)
    candidates=[]
    if u.hostname==PINTEREST_IMAGE_HOST and match:
        candidates=['https://'+PINTEREST_IMAGE_HOST+'/originals/'+match[1],
                    'https://'+PINTEREST_IMAGE_HOST+'/736x/'+match[1]]
    candidates=list(dict.fromkeys([*candidates,url]));last=None
    for candidate in candidates:
        try:
            result=fetch_image(candidate,folder,stop) if stop is not None else fetch_image(candidate,folder)
            with Image.open(result['path']) as image:dimensions=list(image.size)
            result.update(dragged_url=url,size=dimensions,quality='original_variant' if '/originals/' in candidate else 'source_image')
            return result
        except ValueError as error:
            last=error
            if stop and stop.is_set():raise
    raise last or ValueError('没有读到可用图片。')


def fetch_video(url,folder,stop):
    from video_feed import MAX_VIDEO_BYTES,VideoTooLarge,SIZE_MESSAGE
    original=image_url(url);url=original;suffix=video_suffix(url)
    if not suffix and is_web_video(url):
        from pinterest_hls import fetch_stream
        return fetch_stream(url,folder,stop)
    if not suffix:raise ValueError('请提供视频文件的 HTTPS 直链。')
    deadline=time.monotonic()+900
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    path=folder/('video'+suffix)
    for redirect in range(4):
        if stop.is_set():raise ValueError('已停止读取网页视频。')
        parsed=urlsplit(url);connection=_image_connection(parsed.hostname,timeout=12)
        try:
            connection.request('GET',(parsed.path or '/')+('?' +parsed.query if parsed.query else ''),
                               headers={'User-Agent':'Yingzao/1.0 (video import)','Accept':'video/*,application/octet-stream','Accept-Encoding':'identity'})
            response=connection.getresponse()
            if response.status in (301,302,303,307,308):
                if redirect==3 or not response.getheader('Location'):raise ValueError('视频地址重定向过多。')
                url=image_url(urljoin(url,response.getheader('Location')));continue
            if response.status!=200:raise ValueError(f'网站未返回视频（HTTP {response.status}）。')
            mime=response.getheader('Content-Type','').split(';')[0].strip().lower()
            if mime and not (mime.startswith('video/') or mime=='application/octet-stream'):
                raise ValueError('网址返回的内容不是视频文件。')
            length=response.getheader('Content-Length')
            if length and (not length.isdecimal() or int(length)<=0):raise ValueError('网页视频大小无效。')
            if length and int(length)>MAX_VIDEO_BYTES:raise VideoTooLarge(SIZE_MESSAGE)
            size=0;digest=hashlib.sha256()
            try:
                with path.open('wb') as stream:
                    while True:
                        if stop.is_set() or time.monotonic()>deadline:raise ValueError('网页视频读取已停止或超时。')
                        chunk=response.read(min(1024*1024,MAX_VIDEO_BYTES+1-size))
                        if not chunk:break
                        size+=len(chunk)
                        if size>MAX_VIDEO_BYTES:raise VideoTooLarge(SIZE_MESSAGE)
                        stream.write(chunk);digest.update(chunk)
                if not size or (length and size!=int(length)):raise ValueError('网页视频读取未完成。')
            except (OSError,ValueError,http.client.HTTPException):
                path.unlink(missing_ok=True);raise
            return dict(path=str(path),name='网页参考视频'+suffix,sha256=digest.hexdigest(),source_url=original,media='video')
        except (OSError,http.client.HTTPException) as exc:
            raise ValueError('无法通过 HTTPS 读取视频，请先保存为本地视频再喂入。') from exc
        finally:connection.close()
