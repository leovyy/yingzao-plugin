"""Explicit offline frozen-app probe, using temporary synthetic project data."""
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace


def run(report_path):
    from PIL import Image
    from robot import Robot
    from production_ui import ProductionStudio
    from production_tools import StdioMCP
    from tk_lifecycle import ensure_ui_gc_guard
    started=time.monotonic()
    class NoNetwork:
        calls=0
        def call(self,*args,**kwargs):
            self.calls+=1;raise RuntimeError('Self-test must not call a provider')
        image=call
        expand=call
    provider=NoNetwork()
    with tempfile.TemporaryDirectory(prefix='yingzao-project-probe-') as folder:
        root=tk.Tk();root.withdraw();guard=ensure_ui_gc_guard(root)
        controller=SimpleNamespace(root=root,panel=root,robot=Robot(folder,provider),settings=lambda:None)
        controller.execution_robot=lambda *args,**kwargs:controller.robot.clone_for_task()
        studio=ProductionStudio(controller);studio.window.attributes('-alpha',0.0)
        def drain():
            deadline=time.monotonic()+20
            while studio.busy and time.monotonic()<deadline:
                root.update();time.sleep(.01)
            root.update()
            if studio.busy:raise RuntimeError('Project probe timed out')
        try:
            studio.requirement.insert('1.0','离线测试：装备强化系统素材。')
            studio.paste([Image.new('RGBA',(16,16),(120,80,180,100))]);drain()
            studio.plan();drain()
            if len(studio.project['assets'])!=3:raise RuntimeError('Project manifest unavailable')
            # This probe explicitly exercises the optional design checkpoint;
            # new projects now continue automatically by default.
            studio.pause_design.set(True)
            studio.start();drain()
            if not studio.project['pause_requested'] or not studio.project['design_version']:raise RuntimeError('Design checkpoint unavailable')
            studio.start();drain()
            if not all(asset['current_version'] for asset in studio.project['assets']):raise RuntimeError('Asset pipeline incomplete')
            pid=studio.project['id'];studio.close()
            reopened=ProductionStudio(controller);reopened.window.attributes('-alpha',0.0)
            if reopened.project['id']!=pid or len(reopened.project['attachments'])!=1:raise RuntimeError('Project persistence unavailable')
            reopened.close()
            if provider.calls:raise RuntimeError('Unexpected provider call')
        finally:
            guard.close()
            root.destroy()
    report={'ok':True,'sqlite_persistence':True,'tk_project_board':True,'image_attachment_pixels':True,
            'design_pause_resume':True,'three_independent_demo_assets':True,'mcp_module_imported':bool(StdioMCP),
            'provider_calls':provider.calls,'user_clipboard_accessed':False,'real_provider_generation_tested':False,
            'dcc_applications_tested':False,'elapsed_seconds':round(time.monotonic()-started,3)}
    Path(report_path).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return 0
