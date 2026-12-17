"""Stream chat attachments to local storage without interpreting uploaded paths."""
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from pathlib import Path, PureWindowsPath

LIMIT = 500_000_000
COUNT = 100
HEADER = 256 * 1024
MEDIA_TYPE = 'application/x-yingzao-chat'


def relative_name(value):
    if not isinstance(value, str) or not 0 < len(value) <= 1024:
        raise ValueError('附件名称无效。')
    parts = value.split('/')
    if any(not part or part in ('.', '..') or re.search(r'[\\:\x00-\x1f\x7f]', part) for part in parts):
        raise ValueError('附件相对路径无效。')
    return value


def _folder(root, message_id):
    if not re.fullmatch('[a-f0-9]{32}', message_id):
        raise ValueError('附件消息编号无效。')
    base = root / 'chat-attachments'
    base.mkdir(exist_ok=True)
    if base.resolve() != base or (base / message_id).resolve() != base / message_id:
        raise ValueError('附件保存目录无效。')
    return base / message_id


def _copy(source, target, size):
    with target.open('xb') as dest:
        while size:
            block = source.read(min(size, 1024 * 1024))
            if not block:
                raise ValueError('附件没有传输完整，请重试。')
            dest.write(block)
            size -= len(block)


def _slot(folder, index, name):
    suffix = Path(name).suffix.lower()
    return folder / (str(index) + (suffix if re.fullmatch(r'\.[a-z0-9]{1,12}', suffix) else ''))


def receive(app, stream, length, clipboard, *, project=False):
    if not 0 < length <= LIMIT + HEADER:
        raise ValueError('单条消息附件合计最多 500 MB。')
    line = stream.readline(min(HEADER, length))
    if not line.endswith(b'\n'):
        raise ValueError('附件清单无效。')
    value = json.loads(line)
    fields={'id','project','files'} if project else {'id','message','project_id','backend','files'}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError('会话附件字段无效。')
    files = value.pop('files')
    if not isinstance(files, list) or not 1 <= len(files) <= COUNT:
        raise ValueError('每条消息最多添加 100 项附件。')
    rows, sources, total, incoming = [], [], 0, 0
    for item in files:
        if not isinstance(item, dict) or set(item) - {'name','size','directory','clipboard'}:
            raise ValueError('附件清单无效。')
        name, size, directory = relative_name(item.get('name')), item.get('size'), item.get('directory', False)
        if type(size) is not int or size < 0 or type(directory) is not bool or directory and size:
            raise ValueError('附件大小无效。')
        ref = item.get('clipboard')
        source = clipboard.get(ref) if isinstance(ref, str) else None
        if ref is not None and (source is None or source[1] != name or source[2] != size or directory):
            raise ValueError('剪贴板附件已过期，请重新粘贴。')
        rows.append(dict(name=name, size=size, directory=directory))
        sources.append(source)
        total += size
        if source is None:
            incoming += size
    if total > LIMIT or length != len(line) + incoming:
        raise ValueError('附件大小无效，每条消息合计最多 500 MB。')
    target = _folder(app.root, value['id'])
    from task_conversation import find_message, send
    def commit():
        if not project:return send(app,value,value['id'])
        options=value['project']
        if not isinstance(options,dict) or set(options)-{'title','requirement','kind','workflow','backend'}:raise ValueError('新建任务字段无效。')
        receipt=app.operation('create_project',dict(options,attachments=rows),ident=value['id'])
        if receipt['status']!='completed':raise ValueError(receipt.get('error','任务未能创建。'))
        return receipt
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='incoming-') as temp:
        staged = Path(temp) / 'files'
        staged.mkdir()
        for index, (row, source) in enumerate(zip(rows, sources)):
            if row['directory']:
                continue
            path = _slot(staged, index, row['name'])
            if source is None:
                _copy(stream, path, row['size'])
            else:
                original, _, size, stamp = source
                if original.resolve() != original:
                    raise ValueError('剪贴板文件已移动，请重新粘贴。')
                with original.open('rb') as handle:
                    info = os.fstat(handle.fileno())
                    if not stat.S_ISREG(info.st_mode) or (info.st_size, info.st_mtime_ns) != (size, stamp):
                        raise ValueError('剪贴板文件已变更，请重新粘贴。')
                    _copy(handle, path, size)
            with path.open('rb') as handle:
                row['sha256'] = hashlib.file_digest(handle, 'sha256').hexdigest()
        with app.mutation_lock:
            value['attachments'] = rows
            if find_message(app, value['id']):
                return commit()
            staged.rename(target)
            try:
                return commit()
            finally:
                if not find_message(app, value['id']):
                    shutil.rmtree(target)


def download(app, message_id, index):
    from task_conversation import find_message
    rows = (find_message(app, message_id) or {}).get('attachments', [])
    if not 0 <= index < len(rows) or rows[index]['directory']:
        raise ValueError('该附件不存在。')
    path = _slot(_folder(app.root, message_id), index, rows[index]['name'])
    if path.resolve() != path or not path.is_file():
        raise ValueError('该附件在本机已不存在。')
    return path, rows[index]['name'].rsplit('/', 1)[-1]


def clipboard_files():
    """Read only Explorer's explicit CF_HDROP selection, never pasted text paths."""
    import sys
    from ctypes import wintypes as w
    if sys.platform != 'win32':
        return [], {}
    user, shell = ctypes.windll.user32, ctypes.windll.shell32
    user.GetClipboardData.argtypes = [w.UINT]
    user.GetClipboardData.restype = w.HANDLE
    shell.DragQueryFileW.argtypes = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT]
    shell.DragQueryFileW.restype = w.UINT
    if not user.OpenClipboard(None):
        raise ValueError('剪贴板正在使用，请再粘贴一次。')
    try:
        handle = user.GetClipboardData(15)
        if not handle:
            return [], {}
        count = shell.DragQueryFileW(handle, 0xffffffff, None, 0)
        if count > COUNT:
            raise ValueError('每条消息最多添加 100 项附件。')
        paths = []
        for index in range(count):
            length = shell.DragQueryFileW(handle, index, None, 0)
            buffer = ctypes.create_unicode_buffer(length + 1)
            shell.DragQueryFileW(handle, index, buffer, length + 1)
            if buffer.value:
                paths.append(Path(buffer.value))
    finally:
        user.CloseClipboard()
    return describe_paths(paths)


def describe_paths(paths):
    rows, sources, total = [], {}, 0

    def walk(path, name, depth=0):
        nonlocal total
        if depth > 40 or len(rows) >= COUNT:
            raise ValueError('附件太多或文件夹层级过深，每条消息最多 100 项。')
        info = path.lstat()
        if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('请选择原文件或文件夹；不跟随链接或重解析点。')
        name = relative_name(name)
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(path) as children:
                first = next(children, None)
                if first is None:
                    rows.append(dict(name=name, size=0, directory=True))
                else:
                    from itertools import chain
                    for child in chain((first,), children):
                        walk(Path(child.path), name + '/' + child.name, depth + 1)
        elif stat.S_ISREG(info.st_mode):
            total += info.st_size
            if total > LIMIT:
                raise ValueError('单条消息附件合计最多 500 MB。')
            ref = uuid.uuid4().hex
            sources[ref] = (path, name, info.st_size, info.st_mtime_ns)
            rows.append(dict(name=name, size=info.st_size, clipboard=ref))
        else:
            raise ValueError('请选择普通文件或文件夹。')
    for path in paths:
        if not path.name or not path.is_absolute() or PureWindowsPath(path).drive.startswith('\\\\') or path.resolve() != path:
            raise ValueError('请选择本机文件或文件夹。')
        walk(path, path.name)
    return rows, sources


def model_context(app, message, *, indices=None):
    """Return bounded excerpts and image previews. Original attachments stay intact."""
    from PIL import Image
    import io
    files, images, remaining = [], [], 8000
    for index, row in enumerate(message.get('attachments', [])):
        info = dict(index=index+1, name=row['name'][-240:], size=row['size'], available='本机原件')
        files.append(info)
        if indices is not None and index+1 not in indices:continue
        if row['directory']:
            info['available'] = '空文件夹'
            continue
        path = _slot(_folder(app.root, message['id']), index, row['name'])
        info['sha256']=row.get('sha256')
        if path.suffix in ('.mp4','.mov','.mkv','.webm','.avi') and len(images)<4:
            try:
                from video_feed import _storyboard
                data,metadata=_storyboard(path,row.get('sha256',''))
                info.update(kind='video',inspection='抽样视频帧，未转写音频',video=metadata)
                images.append((info,data))
            except (OSError,ValueError,ImportError,RuntimeError) as exc:info['inspection_error']=str(exc)[:240]
        elif path.suffix in ('.glb','.gltf','.obj','.fbx','.blend'):
            try:
                from attachment_inspection import inspect_model
                metadata,previews=inspect_model(app,message,index)
                info.update(kind='model',model=metadata)
                for data in previews[:max(0,4-len(images))]:images.append((info,data))
            except (OSError,ValueError,ImportError,RuntimeError) as exc:info['inspection_error']=str(exc)[:240]
        elif path.suffix in ('.txt','.md','.csv','.tsv','.json','.log','.yaml','.yml','.xml') and remaining:
            with path.open('rb') as handle:
                data = handle.read(remaining * 4 + 4)
            try:
                content = data.decode('utf-16' if data.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig', errors='replace')
                info['excerpt'] = content[:remaining]
                info['truncated'] = len(content) > remaining or len(data) < row['size']
                remaining -= len(info['excerpt'])
            except UnicodeError:
                pass
        elif path.suffix == '.docx' and remaining:
            import zipfile
            from xml.etree import ElementTree
            try:
                with zipfile.ZipFile(path) as archive:
                    entry = archive.getinfo('word/document.xml')
                    if entry.file_size > 2_000_000:
                        continue
                    xml = archive.read(entry)
                if b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
                    continue
                root = ElementTree.fromstring(xml)
                prefix = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
                content = '\n'.join(''.join(node.text or '' for node in p.iter(prefix+'t')) for p in root.iter(prefix+'p'))
                info['excerpt'] = content[:remaining]
                info['truncated'] = len(content) > remaining
                remaining -= len(info['excerpt'])
            except (OSError, RuntimeError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
                pass
        elif path.suffix in ('.png','.jpg','.jpeg','.webp','.gif','.bmp') and len(images) < 4:
            try:
                with Image.open(path) as image:
                    if image.width * image.height > 40_000_000:
                        continue
                    info['original_size']=list(image.size)
                    image.thumbnail((1280, 1280))
                    info['preview_size']=list(image.size)
                    info['coordinate_space']='切图坐标必须使用original_size的原图像素；预览缩放不改变原件。'
                    buffer = io.BytesIO()
                    image.convert('RGBA').save(buffer, 'PNG')
                    images.append((info, buffer.getvalue()))
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
    return files, images
