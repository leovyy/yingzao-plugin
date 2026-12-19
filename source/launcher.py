"""映造插件入口。自检以工作台启动图为准。"""
import sys
from app_paths import data_root

def main(argv=None):
    args=list(sys.argv[1:] if argv is None else argv)
    if args and args[0]=='--blender-adapter':
        from blender_cli import main as adapter
        return adapter(args[1:])
    if args==['--runtime-self-check']:
        import json
        from runtime_identity import VERSION,PROTOCOL
        from pathlib import Path
        from production_host_bridge import tools
        assets=Path(__file__).with_name('workbench_assets')/'prima.png'
        guides=Path(__file__).with_name('workflow_guides')/'image/GUIDE.md'
        if not assets.is_file() or not guides.is_file():return 3
        from production_guidance import catalog
        from prompt_skills import bundle
        if bundle('smart')['id']!='smart':return 4
        production,sha=catalog()
        from native_runtime_check import check
        native=check()
        print(json.dumps(dict(version=VERSION,protocol=PROTOCOL,tools=len(tools(plugin_mode=True)),cloud_library=False,prompt_guidance_sources_verified=True,production_guidance=production['version'],guidance_stages=len(production['stages']),guidance_sha256=sha,native_png_optimizer=native)))
        return 0
    if not args or args[0] not in ('--api-plugin-mcp','--api-plugin-ui','--api-plugin-ui-serve','--api-plugin-hook'):
        return 2
    if len(args)> (3 if args[0]=='--api-plugin-ui' else 2):return 2
    root=data_root(args[1] if len(args)>1 else None)
    if args[0]=='--api-plugin-hook':
        from agent_request import run_hook
        return run_hook(root)
    if args[0]=='--api-plugin-mcp':
        from production_host_bridge import run
        return run(root,plugin_mode=True)
    from plugin_runtime import open_ui,serve
    if args[0]=='--api-plugin-ui-serve':
        # Windows 下后台请求线程首次载入计算库可能被控制台输入阻塞。
        # 在启动工作台的主线程先加载本机依赖，模型权重仍按需加载。
        try:
            import numpy, cv2, onnxruntime
        except (ImportError,OSError):
            # 精简环境继续允许浏览、管理图层和手工编辑。
            pass
        return serve(root)
    open_ui(root,project_id=args[2] if len(args)>2 else None)
    return 0

if __name__=='__main__':raise SystemExit(main())
