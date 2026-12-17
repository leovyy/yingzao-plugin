"""Local automatic compression sessions. One worker; no UI, network or source writes.

Balanced/small PNG candidates can reduce colour precision, but keep the alpha
channel exact. Same-format results never grow: original bytes win when smaller.
Lossless retains existing JPEG/AVIF/WebP bytes rather than silently re-encoding
them with a lossy codec. Every save is explicit and protects all source paths.
"""
import copy,io,json,os,queue,re,shutil,threading,time,uuid,zipfile
from pathlib import Path
from PIL import Image,ImageChops
from design_slicer import load_image
from image_tools import encode

PRESETS=('balanced','lossless','small')
OUTPUT_FORMATS=('smart','PNG','JPEG','WEBP','AVIF','WEBP_LOSSLESS')
EXTENSIONS={'.png','.jpg','.jpeg','.webp','.avif','.bmp'}
MAX_FILES=200
MAX_BYTES=40*1024*1024

def _format(value):
    if not isinstance(value,str):raise ValueError('输出格式无效。')
    value='smart' if value.lower()=='smart' else value.upper()
    if value=='JPG':value='JPEG'
    if value not in OUTPUT_FORMATS:raise ValueError('输出格式无效。')
    return value

def _options(preset,output_format):
    if preset not in PRESETS:raise ValueError('压缩预设应为balanced、lossless或small。')
    return preset,_format(output_format)

def _identity(path):return os.path.normcase(str(Path(path).expanduser().resolve()))

def _png_palette(image,colors):
    quantized=image.quantize(colors=colors,method=Image.Quantize.FASTOCTREE,dither=Image.Dither.NONE)
    # A palette can otherwise quantize semi-transparent edge alpha as well.
    # Preserve exact source alpha, falling back to RGBA with quantized RGB.
    if ImageChops.difference(quantized.convert('RGBA').getchannel('A'),image.getchannel('A')).getbbox():
        quantized=image.convert('RGB').quantize(colors=colors,method=Image.Quantize.FASTOCTREE,dither=Image.Dither.NONE).convert('RGBA')
        quantized.putalpha(image.getchannel('A'))
    buffer=io.BytesIO();quantized.save(buffer,'PNG',optimize=True,compress_level=9)
    return buffer.getvalue()

def compress_file(path,preset='balanced',output_format='smart'):
    """Return (bytes, extension, metadata), never write the input path.

    Original ICC-bearing files are retained for same-format processing because
    the generic encode helper does not preserve colour profiles. Conversions
    are explicit and report that non-pixel metadata was not copied.
    """
    preset,output_format=_options(preset,output_format);path=Path(path)
    before_stat=path.stat()
    if before_stat.st_size>MAX_BYTES:raise ValueError('图片超过40 MiB，请先裁分。')
    with path.open('rb') as stream:original=stream.read(MAX_BYTES+1)
    if len(original)>MAX_BYTES:raise ValueError('图片超过40 MiB，请先裁分。')
    with Image.open(io.BytesIO(original)) as source:
        source_format=(source.format or '').upper();raw_size=source.size;animated=getattr(source,'n_frames',1)>1
        has_icc=bool(source.info.get('icc_profile'))
    if animated:raise ValueError('暂不压缩动画图片，以免丢失动画帧。')
    if source_format=='PNG' and output_format in ('smart','PNG') and preset=='lossless':
        from compression_pipeline import optimize_png
        chosen,proof=optimize_png(original)
        return chosen,'.png',dict(proof,format='PNG',source_format='PNG',size=list(raw_size),source_raw_size=list(raw_size),lossy=False,used_original=chosen==original,method=proof['engine'],metadata='retained')
    image=load_image(path)
    after_stat=path.stat()
    if (before_stat.st_size,before_stat.st_mtime_ns)!=(after_stat.st_size,after_stat.st_mtime_ns):raise ValueError('源文件在读取期间发生变化，请重新添加。')
    target=source_format if output_format=='smart' and source_format in ('PNG','JPEG','WEBP','AVIF') else ('PNG' if output_format=='smart' else output_format)
    if target=='WEBP_LOSSLESS':target='WEBP'
    same=target==source_format
    extension={'PNG':'.png','JPEG':'.jpg','WEBP':'.webp','AVIF':'.avif'}[target]
    chosen=original if same else None;method='original' if same else None;lossy=False
    # Never call a lossy encoder for a lossless same-format request.
    retain=same and ((preset=='lossless' and target in ('JPEG','WEBP','AVIF')) or has_icc)
    if not retain:
        if preset=='lossless' and target in ('JPEG','AVIF'):
            raise ValueError('无损模式不能转为JPEG或AVIF，请选PNG或无损WebP。')
        codec='WEBP_LOSSLESS' if target=='WEBP' and (preset=='lossless' or output_format=='WEBP_LOSSLESS') else target
        quality=({'JPEG':72,'WEBP':70,'AVIF':45} if preset=='small' else {'JPEG':85,'WEBP':85,'AVIF':65}).get(target,85)
        encoded,_=encode(image,codec,quality)
        if chosen is None or len(encoded)<len(chosen):chosen=encoded;method='lossless' if codec in ('PNG','WEBP_LOSSLESS') else 'reencoded';lossy=method=='reencoded'
        if target=='PNG' and preset!='lossless':
            palette=_png_palette(image,96 if preset=='small' else 256)
            if len(palette)<len(chosen):chosen=palette;method='palette';lossy=True
        if target=='PNG':
            from compression_pipeline import optimize_png
            chosen,proof=optimize_png(chosen);method+=' + '+proof['engine']
    if chosen is None:raise ValueError('未得到有效压缩结果。')
    meta={'format':target,'source_format':source_format,'size':list(image.size),'source_raw_size':list(raw_size),
          'before_bytes':len(original),'after_bytes':len(chosen),'saved_percent':round((1-len(chosen)/len(original))*100,2),
          'lossy':lossy,'used_original':method=='original','method':method,
          'metadata':'retained' if method=='original' else 'not_copied'}
    return chosen,extension,meta

class CompressionSession:
    """Autosubmit files to a bounded serial worker.

    `events` yields plain dictionaries: {'type':'item','item':snapshot}, skipped,
    limit and closed. `add` returns accepted item snapshots. Options are captured
    per item; set_options changes future additions, retry explicitly reprocesses.
    A running file finishes when closing; queued items can be cancelled safely.
    """
    def __init__(self,root,preset='balanced',output_format='smart'):
        self.preset,self.output_format=_options(preset,output_format)
        parent=Path(root).expanduser();parent.mkdir(parents=True,exist_ok=True)
        self.root=parent/('compression-'+uuid.uuid4().hex);self.root.mkdir(exist_ok=False)
        self.events=queue.Queue();self._pending=queue.Queue();self._lock=threading.RLock();self._condition=threading.Condition(self._lock)
        self._items={};self._paths={};self._protected_sources={};self._closing=False
        self.worker=threading.Thread(target=self._run,name='Yingzao-compression-session',daemon=True);self.worker.start()

    def _emit(self,item):self.events.put({'type':'item','item':copy.deepcopy(item)})
    def set_options(self,preset=None,output_format=None):
        with self._lock:
            if self._closing:raise RuntimeError('压缩会话已关闭。')
            self.preset,self.output_format=_options(self.preset if preset is None else preset,self.output_format if output_format is None else output_format)

    def _expand(self,paths):
        if isinstance(paths,(str,Path)):paths=[paths]
        for source in paths:
            path=Path(source).expanduser()
            if path.is_dir():
                # Current folder only. Stop scanning once the session reaches
                # its bound instead of materializing an unbounded directory.
                for child in path.iterdir():
                    if child.is_file() and child.suffix.lower() in EXTENSIONS:yield child
                    with self._lock:
                        if len(self._items)>=MAX_FILES:self.events.put({'type':'limit','limit':MAX_FILES});return
            else:yield path

    def add(self,paths,*,preset=None,output_format=None):
        accepted=[]
        for path in self._expand(paths):
            with self._lock:
                if self._closing:raise RuntimeError('压缩会话已关闭。')
                if len(self._items)>=MAX_FILES:self.events.put({'type':'limit','limit':MAX_FILES});break
                selected_preset,selected_format=_options(self.preset if preset is None else preset,self.output_format if output_format is None else output_format)
                if path.suffix.lower() not in EXTENSIONS:
                    self.events.put({'type':'skipped','source':str(path),'reason':'不支持的图片格式'});continue
                key=_identity(path)
                if key in self._paths:continue
                iid=uuid.uuid4().hex
                try:before_bytes=path.stat().st_size
                except OSError:before_bytes=0
                item={'id':iid,'source':str(path.resolve()),'name':path.name,'status':'queued','preset':selected_preset,'requested_format':selected_format,
                      'before_bytes':before_bytes,'after_bytes':None,'saved_percent':None,'output':None,'error':None,'attempt':1,
                      'created_at':time.time(),'lossy':None,'used_original':False}
                self._items[iid]=item;self._paths[key]=iid;self._protected_sources[key]=item['source'];self._emit(item);accepted.append(copy.deepcopy(item));self._pending.put((iid,1));self._condition.notify_all()
        return accepted

    def snapshot(self):
        with self._lock:return copy.deepcopy(list(self._items.values()))
    def items(self):return self.snapshot()
    def get(self,item_id):
        with self._lock:
            if item_id not in self._items:raise KeyError('找不到该图片。')
            return copy.deepcopy(self._items[item_id])
    @property
    def is_alive(self):return self.worker.is_alive()
    @property
    def busy(self):
        with self._lock:return any(item['status'] in ('queued','running') for item in self._items.values())

    def _run(self):
        try:
            while True:
                entry=self._pending.get()
                if entry is None:return
                iid,attempt=entry
                with self._lock:
                    item=self._items.get(iid)
                    if item is None or item['status']!='queued' or item['attempt']!=attempt:continue
                    item['status']='running';item['started_at']=time.time();self._emit(item)
                    source=item['source'];preset=item['preset'];output_format=item['requested_format']
                try:
                    data,extension,metadata=compress_file(source,preset,output_format)
                    output=self.root/(iid+'-'+str(attempt)+extension);temporary=output.with_suffix(output.suffix+'.partial')
                    temporary.write_bytes(data);temporary.replace(output)
                    with self._lock:
                        item.update(metadata,status='done',output=str(output),error=None,finished_at=time.time());self._emit(item);self._condition.notify_all()
                except Exception as exc:
                    with self._lock:
                        item.update(status='failed',error=str(exc),output=None,finished_at=time.time());self._emit(item);self._condition.notify_all()
        finally:
            self.events.put({'type':'closed'})
            with self._condition:self._condition.notify_all()

    def retry(self,item_id,*,preset=None,output_format=None):
        with self._lock:
            if self._closing:raise RuntimeError('压缩会话已关闭。')
            item=self._items[item_id]
            if item['status'] in ('queued','running'):raise RuntimeError('图片仍在处理，请等待。')
            selected_preset,selected_format=_options(self.preset if preset is None else preset,self.output_format if output_format is None else output_format)
            item.update(status='queued',preset=selected_preset,requested_format=selected_format,after_bytes=None,saved_percent=None,error=None,output=None,lossy=None,used_original=False,attempt=item['attempt']+1)
            self._emit(item);self._pending.put((item_id,item['attempt']));self._condition.notify_all();return copy.deepcopy(item)

    def remove(self,item_id):
        with self._lock:
            item=self._items.get(item_id)
            if item is None:return False
            if item['status']=='running':return False
            self._items.pop(item_id);self._paths.pop(_identity(item['source']),None);self.events.put({'type':'removed','id':item_id});self._condition.notify_all();return True

    def cancel_pending(self):
        count=0
        with self._lock:
            for item in self._items.values():
                if item['status']=='queued':item.update(status='cancelled',finished_at=time.time());self._emit(item);count+=1
            self._condition.notify_all()
        return count

    def wait(self,timeout=10):
        deadline=time.monotonic()+timeout
        with self._condition:
            while any(item['status'] in ('queued','running') for item in self._items.values()):
                remaining=deadline-time.monotonic()
                if remaining<=0:return False
                self._condition.wait(remaining)
            return True

    def close(self,wait=False,cancel_pending=True,timeout=5):
        with self._lock:
            if not self._closing:
                self._closing=True
                if cancel_pending:self.cancel_pending()
                self._pending.put(None)
        if wait:self.worker.join(timeout)
        return not self.worker.is_alive()

    def _done(self,item_id):
        item=self.get(item_id)
        if item['status']!='done' or not item['output']:raise ValueError('图片尚未处理成功，不能保存。')
        if not Path(item['output']).is_file():raise ValueError('临时结果已丢失，请重新压缩。')
        return item

    def _protect_source(self,destination):
        key=_identity(destination)
        with self._lock:
            if key in self._protected_sources:raise ValueError('不能覆盖本会话的原图，请选择其他文件名或目录。')
            if destination.exists():
                for source in self._protected_sources.values():
                    try:
                        if destination.samefile(source):raise ValueError('不能覆盖本会话的原图。')
                    except OSError:pass

    def save_one(self,item_id,destination,*,overwrite=False):
        item=self._done(item_id);destination=Path(destination).expanduser();self._protect_source(destination)
        if destination.exists() and not overwrite:raise FileExistsError('目标文件已存在，请选择其他名称。')
        if not destination.parent.is_dir():raise ValueError('保存目录不存在。')
        temporary=destination.with_name('.'+destination.name+'.'+uuid.uuid4().hex+'.partial')
        try:
            shutil.copyfile(item['output'],temporary)
            if overwrite:temporary.replace(destination)
            else:
                # Exclusive target creation prevents a file appearing between
                # the existence check and final save from being overwritten.
                with temporary.open('rb') as source,destination.open('xb') as target:shutil.copyfileobj(source,target)
        finally:
            if temporary.exists():temporary.unlink()
        return destination

    def save_all(self,parent,*,archive=False,item_ids=None):
        selected=self.snapshot() if item_ids is None else [self.get(iid) for iid in item_ids]
        selected=[self._done(item['id']) for item in selected if item['status']=='done']
        if not selected:raise ValueError('还没有可保存的成功结果。')
        parent=Path(parent).expanduser()
        if not parent.is_dir():raise ValueError('保存目录不存在。')
        basename='映造压缩-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]
        entries=[];manifest=[]
        for index,item in enumerate(selected,1):
            safe=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',Path(item['name']).stem).strip('. ')[:70] or 'image'
            name=f'{index:03d}_{safe}'+Path(item['output']).suffix;entries.append((item['output'],name))
            manifest.append({key:item.get(key) for key in ('name','format','size','preset','before_bytes','after_bytes','saved_percent','lossy','used_original','method','metadata')})
            manifest[-1]['file']=name
        doc=json.dumps({'version':1,'files':manifest},ensure_ascii=False,indent=2).encode('utf-8')
        if archive:
            destination=parent/(basename+'.zip');self._protect_source(destination)
            with zipfile.ZipFile(destination,'x',zipfile.ZIP_DEFLATED) as zipped:
                for source,name in entries:zipped.write(source,name)
                zipped.writestr('压缩清单.json',doc)
        else:
            destination=parent/basename;destination.mkdir(exist_ok=False)
            for source,name in entries:shutil.copyfile(source,destination/name)
            (destination/'压缩清单.json').write_bytes(doc)
        return destination
