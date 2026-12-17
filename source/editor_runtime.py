"""Reuse QiJiMU's converter and GPU renderer; preserve every game/release file."""
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
from open_source_jobs import write,sha


def workspace(value):
    root=Path(value).resolve(strict=True)
    if not (root/'PoooMu_C/Client.UiImport/Client.UiImport.csproj').is_file() or not (root/'tools/MuUiStudio/MuUiStudio.exe').is_file():raise ValueError('请选择包含源码与MuUiStudio的工作区。')
    return root


def configure(data_root,value):
    root=workspace(value);result=dict(schema=1,workspace=str(root),executable=str(root/'tools/MuUiStudio/MuUiStudio.exe'))
    write(Path(data_root)/'editor-connection.json',result);return result


def connection(data_root,source=None):
    path=Path(data_root)/'editor-connection.json'
    if path.is_file():return json.loads(path.read_text(encoding='utf-8'))
    candidates=[Path.cwd(),Path(source).parent if source else Path.cwd()]
    for candidate in candidates:
        for root in (candidate,*candidate.parents):
            if (root/'PoooMu_C/Client.UiImport/Client.UiImport.csproj').is_file() and (root/'tools/MuUiStudio/MuUiStudio.exe').is_file():return configure(data_root,root)
    raise ValueError('首次请选择游戏工作区，映造将自动连接其中的编辑器和转换器。')


def _command(args,log,env,cwd,timeout=600):
    log=Path(log);log.parent.mkdir(parents=True,exist_ok=True);start=time.monotonic()
    with log.open('wb') as stream:
        process=subprocess.Popen([str(x) for x in args],cwd=str(cwd),env=env,stdout=stream,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
            **({'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}))
        try:code=process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:raise ValueError('等待工具超时，进程与日志保留，未启动重复任务：'+str(log)) from None
    write(log.with_suffix('.result.json'),dict(exit_code=code,wall_seconds=time.monotonic()-start,arguments=[str(x) for x in args]))
    if code:raise ValueError('编辑器工具失败，退出码 '+str(code)+'；原始日志：'+str(log))


def prepare_tools(root,log_root):
    root=workspace(root);log_root=Path(log_root)
    sdk=next((p for p in (root/'Environment/Development/Tools/dotnet',root/'Runtime/Toolchains/dotnet') if (p/'dotnet.exe').is_file() and (p/'sdk').is_dir()),None)
    if sdk is None:raise ValueError('工作区.NET SDK尚未准备。')
    from build_windows import clean_environment
    env=clean_environment();env.update(DOTNET_ROOT=str(sdk),DOTNET_ROOT_X64=str(sdk),PATH=str(sdk)+os.pathsep+env.get('PATH',''),DOTNET_CLI_HOME=str(root/'Runtime/Toolchains/cli-home'))
    config=root/'Environment/Development/Tools/NuGet.Config'
    options=['--configfile',str(config)] if config.is_file() else []
    for tag,project in (('converter','PoooMu_C/Client.UiImport/Client.UiImport.csproj'),('renderer','Tests/UiRenderProbe/UiRenderProbe.csproj')):
        _command([sdk/'dotnet.exe','build',root/project,'-c','Release',*options,'-p:MonoGameFramework=MonoGame.Framework.WindowsDX','--nologo'],log_root/(tag+'-build.log'),env,root)
    converter=root/'PoooMu_C/Client.UiImport/bin/Release/net10.0-windows/MU UIImport.dll'
    renderer=root/'Tests/UiRenderProbe/bin/Release/net10.0-windows/UiRenderProbe.dll'
    if not converter.is_file() or not renderer.is_file():raise ValueError('构建没有产生预期转换器或截图工具。')
    return sdk/'dotnet.exe',converter,renderer,env


def convert_and_check(data_root,handoff,*,open_editor=False):
    from editor_handoff import inspect_render
    profile=connection(data_root,handoff['design']);root=workspace(profile['workspace']);folder=Path(handoff['directory']);logs=folder/'checks'/uuid.uuid4().hex[:12]
    dotnet,converter,renderer,env=prepare_tools(root,logs)
    _command([dotnet,converter,'once',handoff['page']],logs/'convert.log',env,root)
    page=Path(handoff['page']);runtime=page.with_suffix('.ui.json')
    if not runtime.is_file():raise ValueError('转换器没有产生运行页面。')
    # The source TXT must remain editable and source-identical after conversion.
    if sha(page)!=handoff['page_sha256']:raise ValueError('转换期间布局TXT变化。')
    content=root/'PoooMu_C/Client.Main/MGContent/bin/Windows/Content'
    if not (content/'SarasaUI.xnb').is_file():raise ValueError('游戏字体内容尚未构建，不能用替代字体冒充对照。')
    render=folder/'runtime.png'
    _command([dotnet,renderer,page,content,render],logs/'render.log',env,root,180)
    stats=inspect_render(handoff,render,render.with_suffix('.layout.json'))
    handoff.update(runtime_converted=True,runtime=str(runtime),runtime_sha256=sha(runtime),render=str(render),
                   ui_pixel_exact=stats['ui_pixel_exact'],status=('whole_page_pixel_exact' if stats['whole_page_pixel_exact'] else 'component_pixel_exact') if stats['ui_pixel_exact'] else 'needs_correction',checks=str(logs))
    write(folder/'handoff.json',handoff)
    if open_editor:
        subprocess.Popen([profile['executable'],str(page)],cwd=str(root),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        handoff['editor_open_requested']=True
    return handoff
