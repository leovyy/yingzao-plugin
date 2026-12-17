"""Build private plugin packages from an explicit runtime, never user data."""
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

PLUGIN=Path(__file__).resolve().parents[1]
PRIVATE={'data','plugin-data','.local','.env','api-settings.json','app-settings.json',
         'desktop-settings.json','account-ledger.json','ledger.json','cloud-access.json',
         'team-cloud.json','cloud-sync-settings.json','projects','host-inbox','logs'}


def private(path):
    parts=tuple(p.lower() for p in path.parts)
    for i,p in enumerate(parts):
        if p=='data' and parts[:i]==('_internal','cv2'):continue
        if p in PRIVATE or p.startswith('.env') or p.endswith(('.sqlite','.sqlite3','.db','.key','.pem','.pfx')):
            return True
    return False


def files(root):
    for path in root.rglob('*'):
        if path.is_symlink() or (hasattr(path,'is_junction') and path.is_junction()):
            raise ValueError('不能打包链接。')
        rel=path.relative_to(root)
        if private(rel):raise ValueError('检测到用户数据，未创建插件包：'+str(rel))
        if path.is_file():yield path,rel


def _metadata(target):
    paths=[]
    for file in sorted(target.rglob('*')):
        if file.is_file():paths.append(dict(file=file.relative_to(target).as_posix(),sha256=hashlib.sha256(file.read_bytes()).hexdigest(),bytes=file.stat().st_size))
    report=dict(schema=1,files=paths,host_installation_verified=False,real_generation_verified=False)
    with (target/'BUNDLE_RESULT.json').open('w',encoding='utf-8') as stream:
        json.dump(report,stream,ensure_ascii=False,separators=(',',':'))
    archive=Path(str(target)+'.zip')
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as stream:
        for path in sorted(target.rglob('*')):
            if path.is_file():stream.write(path,path.relative_to(target).as_posix())
    return dict(directory=str(target),zip=str(archive),host_installation_verified=False,real_generation_verified=False)


def _copy_plugin(target):
    target.mkdir(parents=True)
    # The portable root manifest activates schema-aware MCP path expansion;
    # retain the compatibility overlay for older local clients.
    for name in ('.codex-plugin','plugin.json','mcp.json','README.md','Install-Plugin.ps1','安装映造插件.cmd','Open-Panel.ps1','打开映造看板.cmd'):
        source=PLUGIN/name
        if source.is_dir():shutil.copytree(source,target/name)
        else:shutil.copy2(source,target/name)


def build_bundle(runtime,out):
    runtime=Path(runtime).resolve();target=Path(out).resolve()
    if target.exists() or Path(str(target)+'.zip').exists():raise ValueError('输出已存在，不会覆盖。')
    if not (runtime/'Yingzao.exe').is_file():raise ValueError('缺少完整冻结运行时 Yingzao.exe。')
    checked=list(files(runtime)) # Validate before creating any output.
    _copy_plugin(target)
    for source,relative in checked:
        dest=target/'runtime'/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,dest)
    return _metadata(target)


def development_marketplace(source,python,out,data_root=None):
    """Local development install uses the explicit source checkout and its venv."""
    source=Path(source).resolve();python=Path(python).resolve();target=Path(out).resolve()
    if target.exists():raise ValueError('开发市场目录已存在，不会覆盖。')
    if not (source/'launcher.py').is_file() or not python.is_file():raise ValueError('源码或Python路径无效。')
    plugin=target/'plugins/yingzao';_copy_plugin(plugin)
    mcp=json.loads((plugin/'mcp.json').read_text(encoding='utf-8'))
    (plugin/'plugin.json').unlink() # This explicit absolute-Python dev adapter uses the legacy compatibility loader.
    mcp.pop('$schema',None)
    server=mcp['mcpServers']['yingzao_api'];server.pop('cwd',None);server['command']=str(python)
    server['args']=['-X','utf8',str(source/'launcher.py'),'--api-plugin-mcp']
    if data_root:
        data_root=Path(data_root)
        if not data_root.is_absolute():raise ValueError('数据目录须为绝对路径。')
        server['args'].append(str(data_root))
    (plugin/'mcp.json').write_text(json.dumps(mcp,ensure_ascii=False,indent=2),encoding='utf-8')
    (plugin/'local-runtime.json').write_text(json.dumps(dict(python=str(python.with_name('pythonw.exe') if python.with_name('pythonw.exe').is_file() else python),launcher=str(source/'launcher.py'),data_root=str(data_root) if data_root else None),ensure_ascii=False,indent=2),encoding='utf-8')
    catalog=target/'.agents/plugins/marketplace.json';catalog.parent.mkdir(parents=True)
    catalog.write_text(json.dumps(dict(name='yingzao-api-local',interface=dict(displayName='映造本机 API 插件'),
        plugins=[dict(name='yingzao',source=dict(source='local',path='./plugins/yingzao'),
                      category='Design',policy=dict(installation='AVAILABLE',authentication='ON_USE'))]),ensure_ascii=False,indent=2),encoding='utf-8')
    return dict(marketplace=str(target),plugin_source=str(plugin),source_checkout=str(source),
                credentials_copied=False,runtime_started=False,host_installation_verified=False)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--runtime',required=True);parser.add_argument('--out',required=True)
    args=parser.parse_args();print(json.dumps(build_bundle(args.runtime,args.out),ensure_ascii=False))
