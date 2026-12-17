"""Real GIMP/Krita MCP service, scoped to registered project roots."""
import json
import os
from pathlib import Path
import sys
from mcp.server.fastmcp import FastMCP

sys.path.insert(0, str(Path(__file__).resolve().parent))
from local_art_tools import execute, GIMP, KRITA, ArtToolUncertain

roots=json.loads(os.environ.get('YINGZAO_ART_ROOTS','[]'))
server=FastMCP('Yingzao GIMP and Krita')

def run(*args,**kwargs):
    try:return execute(*args,**kwargs)
    except ArtToolUncertain as exc:return {'ok':False,'outcome':'unknown','error':str(exc)}


@server.tool()
def art_status() -> dict:
    """查看 GIMP/Krita 安装与授权工作目录；不启动绘图软件。"""
    return {'gimp':str(GIMP) if GIMP.is_file() else None,'krita':str(KRITA) if KRITA.is_file() else None,
            'allowed_roots':roots,'operations':['editable','resize (GIMP only)','layers']}


@server.tool()
def gimp_process(workspace:str, source:str, operation:str='editable', width:int=0,height:int=0,layers:list[dict]|None=None) -> dict:
    """使用真实 GIMP 新建 XCF 工程并返回 PNG。editable 保留像素；resize 按明确宽高缩放；layers 以传入项目 PNG 组装可编辑图层。不会还原隐藏图层，不覆盖原图。workspace/source 均须在已授权项目中。"""
    return run('gimp',workspace,source,operation=operation,width=width,height=height,layers=layers,allowed_roots=roots)


@server.tool()
def krita_process(workspace:str,source:str,operation:str='editable',layers:list[dict]|None=None) -> dict:
    """使用真实 Krita 导入现有 PNG 图层，保存 KRA 工程和透明 PNG。editable 为单素材工程；layers 组装所提供的真实图层，不能自动恢复压平图片的隐藏图层。保留原图。"""
    return run('krita',workspace,source,operation=operation,layers=layers,allowed_roots=roots)


if __name__=='__main__':server.run()
