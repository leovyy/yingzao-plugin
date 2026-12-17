from code_assets import code_asset
"""Offline native UI/packaging probe. Real tool inference is tested separately."""
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace


def run(report_path):
    started=time.monotonic()
    try:
        from robot import Robot
        from production_ui import ProductionStudio
        from open_source_ui import show
        from particle_ui import configure
        from production_engine import import_result
        from open_source_tools import DEFAULT,save,load
        from tk_lifecycle import ensure_ui_gc_guard
        from PIL import Image
        class NoNetwork:
            calls=0
            def call(self,*a,**kw):self.calls+=1;raise AssertionError('Offline probe cannot submit jobs')
            image=call
            expand=call
        provider=NoNetwork()
        with tempfile.TemporaryDirectory(prefix='xy-tools-') as temp:
            root=tk.Tk();root.withdraw();guard=ensure_ui_gc_guard(root)
            try:
                controller=SimpleNamespace(root=root,panel=root,robot=Robot(temp,provider),settings=lambda:None)
                studio=ProductionStudio(controller);studio.window.attributes('-alpha',0)
                store=studio.store;p=store.create('粒子系统特效动画')
                p=store.update_input(p['id'],requirement=p['requirement'],title='开源探针',style='',settings=dict(p['settings'],delivery='vfx',vfx_backend='blender_particles',model_backend='triposr',image_backend='sdcpp',review=False))
                p=store.add_asset(p['id'],dict(name='粒子',prompt='金色火星',size='256x256',kind='illustration',animation=dict(loop=False)))
                fixture=Path(temp)/'fixture.png';Image.new('RGBA',(256,256),(255,100,10,128)).save(fixture)
                import_result(store,p['id'],p['assets'][0]['id'],fixture);studio.load(p['id']);studio.select(p['assets'][0]['id']);root.update()
                assert all(studio.open_source_choices[k][0].get()==studio.open_source_choices[k][1][p['settings'][k]] for k in studio.open_source_choices)
                configure(studio);root.update()
                dialogs=[w for w in studio.window.winfo_children() if isinstance(w,tk.Toplevel)]
                assert len(dialogs)==1 and '粒子' in dialogs[0].title()
                dialogs[0].destroy()
                save(temp,DEFAULT);show(root,temp);root.update()
                tools=[w for w in root.winfo_children() if isinstance(w,tk.Toplevel) and '开源工具' in w.title()]
                assert len(tools)==1;tools[0].destroy();assert load(temp)['schema']==1
                assert all(code_asset(name).is_file() for name in ('triposr_worker.py','blender_pipeline_script.py'))
                studio.close()
            finally:guard.close();root.destroy()
        report=dict(ok=True,provider_calls=provider.calls,native_tool_setup=True,project_backend_selectors=True,particle_controls=True,external_worker_resources=True,inference='tested_separately',wall_seconds=time.monotonic()-started)
    except Exception as exc:
        import traceback
        report=dict(ok=False,error_type=type(exc).__name__,error=str(exc),traceback=traceback.format_exc())
    Path(report_path).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return 0 if report['ok'] else 1
