from code_assets import code_asset
"""Model references stay local; only their explicit preview images enter AI input."""
import json,os,shutil,subprocess,uuid
from pathlib import Path
EXTENSIONS={'.blend','.glb','.gltf','.obj','.fbx'}

def render(blender,workspace,source,allowed_roots):
    workspace=Path(workspace).resolve(strict=True);source=Path(source).resolve(strict=True)
    if not any(workspace.is_relative_to(Path(r).resolve()) for r in allowed_roots) or not source.is_relative_to(workspace/'model-references'):raise ValueError('模型参考不在已授权项目目录中。')
    if source.suffix.lower() not in EXTENSIONS or source.stat().st_size>256*1024*1024:raise ValueError('模型格式不支持或超过256MB。')
    output=source.parent/'views';output.mkdir(exist_ok=True)
    job=source.parent/'preview-job.json';job.write_text(json.dumps(dict(source=str(source),output=str(output))),encoding='utf-8')
    script=code_asset('model_reference_script.py')
    with (source.parent/'preview.log').open('wb') as log:
        from code_assets import blender_argv
        result=subprocess.run(blender_argv([str(blender),'--background','--factory-startup','--disable-autoexec','--python',str(script),'--',str(job)]),cwd=source.parent,stdout=log,stderr=subprocess.STDOUT,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    views=[output/(name+'.png') for name in ('正面','侧面','背面')]
    if result.returncode or not all(p.is_file() for p in views):raise ValueError('模型参考预览未完成；源文件保留，请检查模型引用的贴图/部件或查看preview.log。')
    return dict(ok=True,views=[str(p) for p in views],source=str(source))

def add_models(store,pid,paths):
    from PIL import Image
    from builtin_mcp import find_software,profile_for
    from production_tools import StdioMCP
    from production_art import decode_result
    project=store.get(pid)
    if len(project['attachments'])+3*len(paths)>12:raise ValueError('每个模型生成3张参考视图；需求参考图总数最多12张。')
    config=store.root/'builtin-tools.json'
    local=json.loads(config.read_text(encoding='utf-8')) if config.is_file() else {'roots':[str(store.root.resolve())],'software':find_software()}
    if not local['software'].get('blender'):raise ValueError('模型参考需Blender生成预览；请先在工具连接的新机设置中选择Blender。')
    for original in paths:
        original=Path(original).resolve(strict=True)
        if original.suffix.lower() not in EXTENSIONS or original.stat().st_size>256*1024*1024:raise ValueError('模型格式不支持或超过256MB。')
        folder=store.directory(pid)/'model-references'/uuid.uuid4().hex;folder.mkdir(parents=True)
        source=folder/original.name;shutil.copyfile(original,source)
        # GLTF/OBJ may depend on sibling buffers/materials. Copy only declared
        # local direct dependencies; never URLs, absolute paths, or ../ paths.
        dependencies=[]
        if original.suffix.lower()=='.gltf':
            value=json.loads(original.read_text(encoding='utf-8'))
            dependencies=[row['uri'] for key in ('buffers','images') for row in value.get(key,[]) if isinstance(row,dict) and isinstance(row.get('uri'),str) and not row['uri'].startswith('data:')]
        for dependency in dependencies:
            relative=Path(dependency)
            if relative.is_absolute() or '..' in relative.parts or ':' in dependency or '\\' in dependency:raise ValueError('模型引用外部路径，请先导出为自包含GLB。')
            file=(original.parent/relative).resolve(strict=True)
            if not file.is_relative_to(original.parent) or file.stat().st_size>128*1024*1024:raise ValueError('模型依赖文件越界或过大，请提供GLB。')
            target=folder/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(file,target)
        connection=folder/'local-tools.json';connection.write_text(json.dumps(local,ensure_ascii=False),encoding='utf-8')
        client=StdioMCP(profile_for(connection),timeout=180)
        try:
            client.connect();data=decode_result(client.call('yingzao_preview_model',{'workspace':str(store.directory(pid).resolve()),'source':str(source)}))
        finally:client.close()
        pictures=[]
        for path in data['views']:
            path=Path(path).resolve(strict=True)
            if not path.is_relative_to(folder/'views') or path.suffix!='.png':raise ValueError('模型预览不在当前项目目录中。')
            with Image.open(path) as image:pictures.append(image.convert('RGBA').copy())
        before={r['id'] for r in store.get(pid)['attachments']}
        store.add_images(pid,pictures,'identity')
        def mark(doc):
            for row in doc['attachments']:
                if row['id'] not in before:row.update(model_file=str(source.relative_to(store.directory(pid))).replace('\\','/'),model_name=original.name,reference_type='model')
        store.change(pid,mark)
    return store.get(pid)
