"""Local open source package build: native core, signed-update-ready runtime."""
import argparse,ast,hashlib,importlib.util,json,py_compile,queue,shutil,subprocess,sys,threading,time
from importlib.metadata import distribution
from pathlib import Path

RETAINED_RUNTIME_DEPENDENCIES=('scipy','scikit-image','lazy-loader','charset-normalizer')

def runtime_dependency_notices(directory):
 for name in RETAINED_RUNTIME_DEPENDENCIES:
  dist=distribution(name)
  notices=[entry for entry in (dist.files or ())
           if entry.parts and entry.parts[0].endswith('.dist-info')
           and ('licenses' in entry.parts or entry.name.upper().startswith(('LICENSE','COPYING','NOTICE')))]
  if not notices:raise ValueError('Missing bundled dependency license: '+name)
  for entry in notices:
   path=directory/name/Path(*entry.parts[1:])
   path.parent.mkdir(parents=True,exist_ok=True)
   shutil.copy2(dist.locate_file(entry),path)

def runtime_probe(executable,timeout=30):
 """Keep stdin open until real native initialization returns, as an MCP host does."""
 process=subprocess.Popen([str(executable),'--runtime-self-check'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
 lines=queue.Queue()
 def reader():
  for line in process.stdout:lines.put(line)
 threading.Thread(target=reader,daemon=True).start()
 try:
  report=json.loads(lines.get(timeout=timeout).decode('utf-8-sig'))
  if not report.get('native_png_optimizer',{}).get('verified'):raise ValueError('Frozen native PNG self-check missing')
  if not report['native_png_optimizer'].get('native_sequence_verified'):raise ValueError('Frozen native sequence self-check missing')
  if process.wait(timeout=5):raise ValueError('Frozen native self-check failed')
  return report
 except queue.Empty:raise RuntimeError('Frozen native initialization blocked while host stdin remained open') from None
 finally:
  process.stdin.close()
  if process.poll() is None:process.terminate();process.wait(timeout=5)
  process.stdout.close();process.stderr.close()

def build(root,data,out,compiled,blender_python):
 root=Path(root).resolve();source=root/'source';out=Path(out).resolve();compiled=Path(compiled).resolve();data=None
 if out.exists():raise ValueError('Build output already exists')
 for name in RETAINED_RUNTIME_DEPENDENCIES:distribution(name)
 version=json.loads((source/'plugins/yingzao/.codex-plugin/plugin.json').read_text(encoding='utf-8'))['version']
 from ensure_png_optimizer import verify as verify_png_optimizer
 png_binary=None;png_lock=None
 if (source/'third_party/oxipng/oxipng.exe').exists():png_binary,png_lock=verify_png_optimizer()
 import cv2
 if png_binary is None and not hasattr(cv2,'IMWRITE_PNG_ALL_FILTERS'):raise ValueError('Native PNG filter optimizer unavailable; do not ship a deflate-only package.')
 # 社区构建不读取个人资料，空目录与官方签名包使用同一清单结构。
 out.mkdir(parents=True)
 snapshot=out/'aesthetic-snapshot';(snapshot/'media').mkdir(parents=True)
 (snapshot/'catalog.json').write_text(json.dumps(dict(schema=1,entries=[])),encoding='utf-8')
 counts=dict(cases=0,media=0)
 records=[dict(file=p.relative_to(snapshot).as_posix(),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size) for p in snapshot.rglob('*') if p.is_file()]
 (snapshot/'SNAPSHOT.json').write_text(json.dumps(dict(schema=1,counts=counts,exported_at=time.time(),files=records),indent=2),encoding='utf-8')
 modules=list(compiled.glob('*.pyd'))
 from compile_plugin_core import NAMES
 if {p.name.split('.')[0] for p in modules}!=set(NAMES):raise ValueError('Native core build is incomplete or includes unexpected modules')
 compiled_report=json.loads((compiled.parent/'COMPILED.json').read_text(encoding='utf-8'))
 for name,row in compiled_report['modules'].items():
  if hashlib.sha256((source/(name+'.py')).read_bytes()).hexdigest()!=row['source_sha256']:raise ValueError('Native module is stale: '+name)
 native={p.name.split('.')[0] for p in modules};analysis=out/'analysis';analysis.mkdir()
 for path in source.glob('*.py'):
  if path.stem not in native:shutil.copy2(path,analysis/path.name)
 for path in modules:shutil.copy2(path,analysis/path.name)
 code=out/'code';host=code/'cp312';host.mkdir(parents=True)
 resources={'triposr_worker.py'}
 for file in source.glob('*.py'):
  for node in ast.walk(ast.parse(file.read_text(encoding='utf-8-sig'))):
   if isinstance(node,ast.Constant) and isinstance(node.value,str) and node.value.endswith('.py') and Path(node.value).name==node.value and (source/node.value).is_file():resources.add(node.value)
 for name in sorted(resources):
  path=source/name
  if path.stem not in native and path.name!='gimp_pdb_worker.py':py_compile.compile(str(path),cfile=str(host/(path.stem+'.pyc')),dfile=path.name,doraise=True)
 workers=json.loads((root/'worker-code.json').read_text(encoding='utf-8'))['blender']
 workers=sorted(set(workers+['qijimu_bmd']))
 blender_code=code/'cp313';blender_code.mkdir()
 script=out/'compile-blender.py'
 script.write_text('import json,py_compile,sys\nfrom pathlib import Path\nassert sys.version_info[:2]==(3,13)\nsource=Path(sys.argv[1]);target=Path(sys.argv[2])\nfor name in json.loads(sys.argv[3]):py_compile.compile(str(source/(name+".py")),cfile=str(target/(name+".pyc")),dfile=name+".py",doraise=True)\n',encoding='utf-8')
 subprocess.run([str(blender_python),str(script),str(source),str(blender_code),json.dumps(workers)],check=True)
 command=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--console','--noupx','--name','Yingzao','--distpath',str(out/'dist'),'--workpath',str(out/'build'),'--specpath',str(out/'spec'),'--paths',str(analysis)]
 # Optional dependencies from the maintainer environment must not pull in
 # unrelated sample datasets or build tools through PyInstaller hooks.
 for name in ('sklearn','Cython','setuptools'):
  command+=['--exclude-module',name]
 for path in source.glob('*.py'):
  if path.stem!='launcher':command+=['--hidden-import',path.stem]
 for name in ('tkinter','tkinter.messagebox','PIL.ImageTk','cryptography.hazmat.primitives.asymmetric.rsa','cryptography.hazmat.primitives.asymmetric.padding','cryptography.hazmat.primitives.serialization','cryptography.hazmat.primitives.hashes','cryptography.hazmat.primitives.ciphers.aead'):
  command+=['--hidden-import',name]
 command+=['--add-data',str(code)+':code']
 for name in ('api_plugin.html','api_plugin.BUILD.json','api_plugin.LEGAL.txt','api_plugin.THIRD_PARTY_NOTICES.txt','update-public.txt','workbench_assets','plugin_assets','workflow_guides','workflow_templates'):
  command+=['--add-data',str(source/name)+':'+(name if (source/name).is_dir() else '.')]
 command+=[str(analysis/'launcher.py')]
 command+=['--icon',str(source/'plugin_assets/yingzao.ico')]
 with (out/'build.log').open('wb') as log:process=subprocess.run(command,cwd=root,stdout=log,stderr=subprocess.STDOUT)
 if process.returncode:raise RuntimeError('Frozen build failed; see build.log')
 runtime=out/'dist/Yingzao';shutil.copytree(snapshot,runtime/'SharedAesthetics')
 guide_script=runtime/'_internal/workflow_guides/models/scripts/codex_blender.py'
 guide_script.unlink(missing_ok=True)
 legal=runtime/'_internal/third_party';legal.mkdir(exist_ok=True)
 for p in (source/'third_party').rglob('*'):
  if p.is_file() and (p.suffix.lower() in ('.txt','.md','.json') or p.name.upper() in ('LICENSE','COPYING','NOTICE')):
   dest=legal/p.relative_to(source/'third_party');dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
 # 本地画布仅随包携带已审核的前景与点选模型，缺失或不符时停止构建。
 sys.path.insert(0,str(source))
 from efficient_sam import MODEL_SHA256
 from cutout_engine import SHA256 as fg_hash
 checks={'efficient_sam/'+name:sha for name,sha in MODEL_SHA256.items()}
 checks['rembg/u2netp.onnx']=fg_hash
 for rel,sha in checks.items():
  weight=source/'third_party'/rel
  if hashlib.sha256(weight.read_bytes()).hexdigest()!=sha:raise ValueError('Object model mismatch: '+rel)
  shutil.copy2(weight,legal/rel)
 # This adapter is explicitly GPL source-available; other application code is native/PYZ.
 if png_binary:shutil.copy2(png_binary,legal/'oxipng'/'oxipng.exe')
 (runtime/'_internal/PNG_OPTIMIZER.json').write_text(json.dumps(dict(mode='locked-oxipng' if png_binary else 'opencv-libpng-filter-search',opencv_version=cv2.__version__,binary_sha256=png_lock['binary_sha256'] if png_lock else None),indent=2),encoding='utf-8')
 adapter=legal/'gimp-adapter';adapter.mkdir();shutil.copy2(source/'gimp_pdb_worker.py',adapter/'gimp_pdb_worker.py')
 (adapter/'README.txt').write_text('GIMP Python PDB adapter, GPL-3.0-or-later. Source is included here. Yingzao original code is licensed under MIT.\nhttps://www.gnu.org/licenses/gpl-3.0.html\n',encoding='utf-8')
 import cv2
 # 在实际运行时内随包保留映造源码许可，第三方条款分别随组件提供。
 shutil.copy2(root/'LICENSE',legal/'Yingzao-MIT.txt')
 runtime_dependency_notices(legal)
 for name in ('LICENSE.txt','LICENSE-3RD-PARTY.txt'):
  license=Path(cv2.__file__).parent/name
  if not license.is_file():raise ValueError('Missing OpenCV license: '+name)
  dest=legal/'opencv'/name;dest.parent.mkdir(exist_ok=True);shutil.copy2(license,dest)
 report=runtime_probe(runtime/'Yingzao.exe')
 if report['version']!=version:raise ValueError('Wrong frozen runtime identity')
 spec=importlib.util.spec_from_file_location('bundle',source/'plugins/yingzao/scripts/build_bundle.py');bundle=importlib.util.module_from_spec(spec);spec.loader.exec_module(bundle)
 target=out/('yingzao-plugin-'+version+'-windows-x64');target.mkdir()
 for file,relative in bundle.files(runtime):
  dest=target/'runtime'/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(file,dest)
 result=bundle._metadata(target)
 archive=Path(result['zip']);raw_sources=[p.relative_to(Path(result['directory'])).as_posix() for p in Path(result['directory']).rglob('*.py')]
 unexpected=[p for p in raw_sources if not p.startswith('runtime/_internal/cv2/') and p!='runtime/_internal/third_party/gimp-adapter/gimp_pdb_worker.py']
 if unexpected:raise ValueError('Unexpected application Python source disclosure: '+str(unexpected))
 summary=dict(version=version,zip=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),aesthetic_snapshot=counts,native_modules=len(native),source_available_adapters=raw_sources,cloud_library=False,self_check=report)
 (out/'RELEASE_RESULT.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(summary,ensure_ascii=False))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--out',required=True);p.add_argument('--compiled',required=True);p.add_argument('--blender-python',required=True);a=p.parse_args();build(a.root,None,a.out,a.compiled,a.blender_python)
