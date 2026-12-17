"""Bounded local GIMP/Krita operations. No supplied code, no source overwrites."""
import io
import json
import os
from pathlib import Path
import subprocess
import uuid
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image

GIMP = Path('D:/GIMP/bin/gimp-console-3.2.exe')
KRITA = Path('D:/Krita/bin/krita.exe')
MAX_PIXELS = 32_000_000


class ArtToolUncertain(RuntimeError):
    pass


def validate_workspace(workspace, allowed_roots):
    path = Path(workspace).resolve(strict=True)
    if not path.is_dir() or not any(path.is_relative_to(Path(root).resolve()) for root in allowed_roots):
        raise ValueError('工具工作目录须位于已授权的项目目录。')
    return path


def input_image(value, workspace):
    path = Path(value).resolve(strict=True)
    if not path.is_relative_to(workspace) or path.suffix.lower() != '.png':
        raise ValueError('请先将 PNG 导入当前项目，再调用绘图工具。')
    with Image.open(path) as picture:
        if picture.format != 'PNG' or picture.width * picture.height > MAX_PIXELS:
            raise ValueError('只接受不超过 3200 万像素的 PNG。')
        picture.load()
        return path, picture.convert('RGBA')


def run_process(command, job, timeout=180, env=None):
    """A timeout leaves an inspectable job; never retry or touch a user's GUI."""
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    with (job/'process.log').open('wb') as log:
        process = subprocess.Popen(command, cwd=job, env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=log, shell=False, creationflags=flags)
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
            raise ArtToolUncertain('绘图软件处理超时；任务文件保留，未自动重试：' + str(job))
    if code:
        raise RuntimeError('绘图软件返回错误 ' + str(code) + '，请查看 ' + str(job/'process.log'))


def validate_output(path):
    with Image.open(path) as picture:
        picture.load()
        return [picture.width, picture.height]


def execute(software, workspace, source, *, operation='editable', width=0, height=0,
            layers=None, allowed_roots=()):
    workspace = validate_workspace(workspace, allowed_roots)
    source, picture = input_image(source, workspace)
    if software not in ('gimp', 'krita'):
        raise ValueError('不支持的绘图软件。')
    if operation not in ('editable', 'resize', 'layers') or (software == 'krita' and operation == 'resize'):
        raise ValueError('操作须为 editable、layers，或 GIMP 的 resize。')
    if operation == 'resize' and (type(width) is not int or type(height) is not int or
            not 16 <= width <= 8192 or not 16 <= height <= 8192 or width*height > MAX_PIXELS):
        raise ValueError('目标宽高须为 16～8192 整数且总像素不超过 3200 万。')
    if layers is not None and (not isinstance(layers, list) or not 1 <= len(layers) <= 16):
        raise ValueError('图层须为 1～16 件本项目 PNG 素材。')
    entries = layers if operation == 'layers' and layers else [{'file': str(source), 'name': source.stem}]
    checked = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry)-{'file', 'name', 'x', 'y'}:
            raise ValueError('图层只接受 file、name、x、y。')
        path, image = input_image(entry.get('file', ''), workspace)
        name = entry.get('name', path.stem)
        if not isinstance(name, str) or not 1 <= len(name) <= 80:
            raise ValueError('图层名称须为 1～80 字。')
        x, y = entry.get('x', 0), entry.get('y', 0)
        if any(type(v) is not int or not -8192 <= v <= 8192 for v in (x, y)):
            raise ValueError('图层位置须为 -8192～8192 像素整数。')
        checked.append((path, image, name, x, y))
        if sum(im.width*im.height for _,im,_,_,_ in checked)>64_000_000:
            raise ValueError('所有图层合计像素超过 6400 万。')
    executable = GIMP if software == 'gimp' else KRITA
    if not executable.is_file():
        raise ValueError('没有找到已安装的 ' + software)
    jobs=workspace/'art-tools'
    if not jobs.resolve().is_relative_to(workspace):raise ValueError('工具输出目录越出了当前项目。')
    job = jobs/uuid.uuid4().hex
    job.mkdir(parents=True, exist_ok=False)
    output = job/'result.png'
    editable = job/('result.xcf' if software == 'gimp' else 'result.kra')
    payload = dict(source=str(source), width=width, height=height, operation=operation,
        output=str(output), editable=str(editable), layers=[dict(file=str(p), name=n, x=x, y=y)
        for p, im, n, x, y in checked])
    (job/'request.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf8')
    if software == 'gimp':
        script = '''from gi.repository import Gimp, Gio
import json
from pathlib import Path
p=json.loads(Path(__file__).with_name('request.json').read_text(encoding='utf8'))
image=Gimp.file_load(Gimp.RunMode.NONINTERACTIVE,Gio.File.new_for_path(p['source']))
if p['operation']=='layers':
 for old in image.get_layers(): image.remove_layer(old)
 for index,row in enumerate(p['layers']):
  layer=Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE,image,Gio.File.new_for_path(row['file']))
  layer.set_name(row['name']);image.insert_layer(layer,None,index);layer.set_offsets(row['x'],row['y'])
if p['operation']=='resize':
 Gimp.context_set_interpolation(Gimp.InterpolationType.CUBIC)
 assert image.scale(p['width'],p['height'])
assert Gimp.file_save(Gimp.RunMode.NONINTERACTIVE,image,Gio.File.new_for_path(p['editable']))
proc=Gimp.get_pdb().lookup_procedure('file-png-export');config=proc.create_config()
config.set_property('run-mode',Gimp.RunMode.NONINTERACTIVE);config.set_property('image',image)
config.set_property('file',Gio.File.new_for_path(p['output']))
assert proc.run(config).index(0)==Gimp.PDBStatusType.SUCCESS
image.delete()
print('YINGZAO_ART_TOOL_OK',flush=True)
'''
        script_path = job/'gimp_job.py'
        script_path.write_text(script, encoding='utf8')
        literal = repr(str(script_path))
        batch = "exec(compile(open("+literal+",encoding='utf8').read(),"+literal+",'exec'),{'__file__':"+literal+"})"
        run_process([str(executable), '--new-instance', '--no-data', '--no-fonts',
            '--console-messages', '--batch-interpreter=python-fu-eval', '--batch', batch, '--quit'], job)
    else:
        # OpenRaster transports actual existing image layers, never invented hidden layers.
        document = ET.Element('image', {'w':str(picture.width), 'h':str(picture.height),
                                      'name':'映造素材工程', 'version':'0.0.3'})
        stack = ET.SubElement(document, 'stack')
        merged = Image.new('RGBA', picture.size)
        for path, image, name, x, y in reversed(checked):
            merged.alpha_composite(image, (x,y))
        ora = job/'source.ora'
        with zipfile.ZipFile(ora, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('mimetype', 'image/openraster', compress_type=zipfile.ZIP_STORED)
            for index,(path,image,name,x,y) in enumerate(checked):
                buffer=io.BytesIO();image.save(buffer,format='PNG')
                src=f'data/layer{index}.png';archive.writestr(src,buffer.getvalue())
                ET.SubElement(stack,'layer',{'name':name,'src':src,'x':str(x),'y':str(y),
                    'opacity':'1.0','visibility':'visible','composite-op':'svg:src-over'})
            archive.writestr('stack.xml',ET.tostring(document,encoding='utf8'))
            buffer=io.BytesIO();merged.save(buffer,format='PNG');archive.writestr('mergedimage.png',buffer.getvalue())
        profile = job/'profile';profile.mkdir()
        env=dict(os.environ,APPDATA=str(profile),LOCALAPPDATA=str(profile))
        run_process([str(executable), '--nosplash', '--export', '--export-filename', str(editable), str(ora)],job,env=env)
        with zipfile.ZipFile(editable) as archive:
            if 'maindoc.xml' not in archive.namelist():raise ValueError('Krita 没有返回有效工程。')
            output.write_bytes(archive.read('mergedimage.png'))
    if not editable.is_file() or not output.is_file():
        raise RuntimeError('绘图软件没有产出完整结果，请查看任务日志：'+str(job))
    if software == 'gimp':
        with editable.open('rb') as handle:
            if handle.read(9)!=b'gimp xcf ':raise ValueError('GIMP 没有返回有效 XCF 工程。')
    result=dict(ok=True,software=software,operation=operation,png=str(output),project=str(editable),
        pixel_size=validate_output(output),layers=[r[2] for r in checked],log=str(job/'process.log'))
    (job/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    return result
