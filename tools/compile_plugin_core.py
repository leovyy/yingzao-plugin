"""Maintainer-only native core build; install Cython into a separate build environment."""
import argparse,hashlib,json,sys,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
NAMES=['genesis_references','genesis_native','genesis_studio','workflow_repository','game_feature_poster','artifact_refinement','workflow_composition','work_library','workflow_engine','prompt_engine','plugin_settings_views','model_texture','texture_projection','api_plugin','api_plugin_review','acceptance','aesthetic_direction','aesthetic_review','aesthetic_library','aesthetic_learning',
 'companion_memory','work_memory','plugin_memory','plugin_aesthetics','automatic_reference_analysis','workflow_context','creative_research','creative_quality','agent_request','reference_grounding','production_guidance','design_self_review','task_contracts','task_review',
 'production_engine','production_quality','production_host_bridge','configured_production','configured_mcp','external_steps','image_concurrency','host_image_capture',
 'plugin_surface','plugin_updater','plugin_runtime','plugin_desktop','local_library','desktop_settings','bundled_preferences','reference_extraction','reference_reanalysis','delivery_archive','agent_design_review']
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',required=True);p.add_argument('--deps');p.add_argument('--reuse',help='Previously verified native build directory; matching source and binary hashes only');a=p.parse_args()
 if a.deps:sys.path.insert(0,str(Path(a.deps).resolve()))
 from setuptools import setup,Extension
 from Cython.Build import cythonize
 out=Path(a.out).resolve();out.mkdir(parents=True,exist_ok=True)
 pending=list(NAMES);reused=[]
 if a.reuse:
  prior=Path(a.reuse).resolve();records=json.loads((prior/'COMPILED.json').read_text(encoding='utf-8'))['modules'];(out/'modules').mkdir(exist_ok=True)
  for name in NAMES:
   record=records.get(name)
   if not record or hashlib.sha256((ROOT/'source'/(name+'.py')).read_bytes()).hexdigest()!=record['source_sha256']:continue
   binary=next((prior/'modules').glob(name+'.*.pyd'))
   if hashlib.sha256(binary.read_bytes()).hexdigest()!=record['binary_sha256']:raise ValueError('Reusable binary hash mismatch: '+name)
   shutil.copy2(binary,out/'modules'/binary.name);pending.remove(name);reused.append(name)
 extensions=[Extension(name,[str(ROOT/'source'/(name+'.py'))]) for name in pending]
 if extensions:setup(name='yingzao-private-core',ext_modules=cythonize(extensions,nthreads=0,build_dir=str(out/'cython'),compiler_directives=dict(language_level=3,binding=True,annotation_typing=False,embedsignature=False)),script_args=['build_ext','--build-lib',str(out/'modules'),'--build-temp',str(out/'obj'),'-j','4'])
 (out/'COMPILED.json').write_text(json.dumps(dict(modules={name:dict(source_sha256=hashlib.sha256((ROOT/'source'/(name+'.py')).read_bytes()).hexdigest(),binary_sha256=hashlib.sha256(next((out/'modules').glob(name+'.*.pyd')).read_bytes()).hexdigest()) for name in NAMES}),indent=2),encoding='utf-8')
 print(json.dumps(dict(modules=len(NAMES),reused_verified=len(reused),compiled=pending)))
if __name__=='__main__':main()
