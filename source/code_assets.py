"""Locate packaged code dependencies without shipping private Python sources."""
import json,sys
from pathlib import Path
BLENDER={'blender_model_script','blender_pipeline_script','blender_scene_runtime','blender_local_bridge','model_reference_script','qijimu_blender_script','qijimu_blender_ui'}
def code_asset(name,consumer=None):
    root=Path(__file__).resolve().parent;stem=Path(name).stem
    if not getattr(sys,'frozen',False) and (root/name).is_file():return root/name
    consumer=consumer or ('blender' if stem in BLENDER else 'host')
    if consumer=='host':
        native=next(iter(root.glob(stem+'.*.pyd')),None)
        if native:return native
    path=root/'code'/('cp313' if consumer=='blender' else 'cp312')/(stem+'.pyc')
    if not path.is_file():raise ValueError('安装包缺少代码依赖：'+stem)
    return path
def blender_argv(argv):
    argv=[str(v) for v in argv]
    if '--python' not in argv:return argv
    index=argv.index('--python');path=Path(argv[index+1])
    if path.suffix!='.pyc':return argv
    expression='import sys,runpy;sys.path.insert(0,'+repr(str(path.parent))+');runpy.run_path('+repr(str(path))+',run_name="__main__")'
    return argv[:index]+['--python-expr',expression]+argv[index+2:]
