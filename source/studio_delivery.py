"""创世纪成品导出。只处理已登记的工作稿，不修改原始回执文件。"""
import hashlib
import io
import os
import tempfile
import threading
import zipfile
from pathlib import Path
from PIL import Image, features
from compression_pipeline import chunks, digest, rgba
from studio_lossless import optimize_png


# 让并发导出排队处理大图，不阻塞项目读写，也不让多个编码器同时占满内存。
_encoding=threading.Lock()


def fingerprint(path):
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for part in iter(lambda:stream.read(1024*1024),b''):result.update(part)
    return result.hexdigest()


def encode(raw,encoding):
    if encoding not in ('png','smallest'):raise ValueError('请选择 PNG 或体积优先。')
    best,report=optimize_png(raw)
    suffix='png'
    png_bytes=len(best)
    # WebP 不能无条件承载 PNG 特有的色彩、凭证和注释块。无法完整保留就用 PNG。
    if (encoding=='smallest' and features.check('webp') and
            all(tag in (b'IHDR',b'IDAT',b'IEND',b'iCCP') for tag,_ in chunks(raw)) and
            raw[24]==8 and max(report['pixel_size'])<=16383):
        before=rgba(raw)
        with Image.open(io.BytesIO(raw)) as src:
            image=src.convert('RGBA')
        # 无损模式下 quality 影响编码耗时和压缩率。重新解码验证，不信赖编码参数本身。
        for effort in (100,75):
            engine='webp-lossless-'+str(effort)
            report['encoders_tried'].append(engine)
            try:
                stream=io.BytesIO()
                image.save(stream,'WEBP',lossless=True,exact=True,quality=effort,method=6,icc_profile=before[2] or b'')
                candidate=stream.getvalue()
                if len(candidate)<len(best) and rgba(candidate)==before:
                    best=candidate
                    suffix='webp'
                    report['method']=engine
            except (ValueError,OSError):
                # 可选编码器无法保真或不支持当前图片时仍交付已通过检验的较小版本。
                continue
    report.update(format=suffix,png_bytes=png_bytes,bytes=len(best),saved_bytes=len(raw)-len(best),
                  after_sha256=digest(best))
    return best,report


def _item(store,pid,version,size,encoding):
    from genesis_studio import load_image
    path=store.file(pid,version['file'])
    im=load_image(path,version['sha256'])
    if size:
        # 只有明确填写尺寸才缩放。无损比较的基准是缩放后画面，不能声称仍与母版像素一致。
        image=im.resize(size,Image.Resampling.LANCZOS)
        buf=io.BytesIO()
        image.save(buf,'PNG',icc_profile=im.info.get('icc_profile'))
        raw=buf.getvalue()
    else:
        raw=path.read_bytes()
        if digest(raw)!=version['sha256']:raise ValueError('交付前原件指纹变化。')
    data,info=encode(raw,encoding)
    info.update(master_sha256=version['sha256'],resized=bool(size))
    return data,info


def prepare(store,pid,state,spec):
    from genesis_studio import vector
    archive='versions' in spec
    if archive and ('size' in spec or 'base' in spec):raise ValueError('整包按各自原尺寸导出，请勿指定单稿或宽高。')
    ids=spec.get('versions',[spec.get('base',state['current'])])
    versions=state['versions']
    if (not isinstance(ids,list) or not ids or not all(isinstance(k,str) and k in versions for k in ids)
            or len(set(ids))!=len(ids)):raise ValueError('请选择本项目中不重复的作品。')
    size=None
    if 'size' in spec:
        size=vector(spec['size'],2,16000)
        if not all(size) or size[0]*size[1]>16000000:raise ValueError('导出尺寸无效。')
    encoding=spec.get('encoding','png')
    records=[]
    folder=store.file(pid,'genesis/delivery')
    folder.mkdir(parents=True,exist_ok=True)
    with _encoding,tempfile.TemporaryDirectory(dir=folder) as tmp:
        file=Path(tmp)/'delivery.tmp'
        def render(i,k):
            data,info=_item(store,pid,versions[k],size,encoding)
            info.update(base=k,name=f'{i:02d}-'+k[:8]+'.'+info['format'])
            records.append(info)
            return data
        if archive:
            # 一次只解码一幅。固定顺序和日期，打包内容只包含明确所选的图片。
            with zipfile.ZipFile(file,'w') as z:
                for i,k in enumerate(ids,1):
                    data=render(i,k)
                    z.writestr(zipfile.ZipInfo(records[-1]['name']),data)
                    del data
            with zipfile.ZipFile(file) as z:
                for item in records:
                    if digest(z.read(item['name']))!=item['after_sha256']:raise ValueError('整包回读校验失败。')
        else:file.write_bytes(render(1,ids[0]))
        sha=fingerprint(file)
        if not archive and sha!=records[0]['after_sha256']:raise ValueError('图片回读校验失败。')
        ext='zip' if archive else records[0]['format']
        rel='genesis/delivery/'+sha+'.'+ext
        path=store.file(pid,rel)
        try:os.link(file,path)
        except FileExistsError:pass
        if fingerprint(path)!=sha:raise ValueError('交付文件指纹不匹配。')
    result=dict(file=rel,sha256=sha,path=str(path),status='exported_unreviewed',
                delivery=dict(format=ext,encoding=encoding,verified=True,items=records,bytes=path.stat().st_size,
                              original_bytes=sum(x['original_bytes'] for x in records)))
    if archive:result.update(versions=ids)
    else:result.update(base=ids[0],size=records[0]['pixel_size'])
    return result
