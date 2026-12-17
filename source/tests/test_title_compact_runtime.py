import json,tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
from title_animation import render,inspect,contract,sha
from title_compact_runtime import export

class CompactTitleRuntimeTests(unittest.TestCase):
 def test_local_three_layer_revision_retains_each_source_and_reuses_request(self):
  from workbench_core import Workbench
  from production_engine import import_result
  from title_animation import reprocess
  from tests.test_title_resonance_motion import TitleResonanceTests
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);app=Workbench(root/'data');pid=app.store.create('剑开天门称号')['id'];paths=TitleResonanceTests().fixture(root);ids={}
   for key,path in paths.items():
    p=app.store.add_asset(pid,dict(name=key,kind='icon',prompt=key,size='320x256',delivery_size='auto',transparent=True));a=p['assets'][-1];ids[key]=a['id'];import_result(app.store,pid,a['id'],path)
   app.store.change(pid,lambda p:p.update(creation_workflow=dict(kind='animation'),title_layer_composition=dict(schema=2,**ids)))
   before=[(a['current_version'],a['versions'][-1]['sha256']) for a in app.store.get(pid)['assets']]
   spec=dict(frames=20,fps=10,flames=False,effect_style='sword_gate',runtime_size=[188,88])
   result=reprocess(app,pid,spec,'three-layer-local-once');again=reprocess(app,pid,spec,'three-layer-local-once')
   self.assertTrue(again['reused']);self.assertEqual(result['model_calls'],0);self.assertEqual(result['compact_runtime']['canvas'],[188,88])
   p=app.store.get(pid);self.assertEqual(before,[(a['current_version'],a['versions'][-1]['sha256']) for a in p['assets']]);self.assertEqual(len(p['local_animation_revisions'][0]['sources']),3)
 def test_tampered_master_frame_is_rejected_before_export(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);source=root/'source.png';image=Image.new('RGBA',(80,48));ImageDraw.Draw(image).rectangle((10,10,65,35),fill=(30,130,240,255));image.save(source)
   master=root/'master';render(source,master,dict(frames=8,flames=False));(master/'frame-0000.png').write_bytes(b'tampered')
   with self.assertRaisesRegex(ValueError,'母版帧已变化'):export(master)
   self.assertFalse(list(master.glob('runtime-*')))
 def test_revision_during_runtime_export_is_not_published(self):
  from unittest.mock import patch
  from workbench_core import Workbench
  from production_engine import import_design
  from title_animation import prepare
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);app=Workbench(root/'data');pid=app.store.create('称号动画')['id'];source=root/'source.png'
   image=Image.new('RGBA',(80,48));ImageDraw.Draw(image).rectangle((10,10,65,35),fill=(30,130,240,255));image.save(source);import_design(app.store,pid,source)
   app.store.change(pid,lambda p:p['settings'].update(title_animation=contract(dict(frames=8,flames=False,runtime_size=[188,88]))))
   def changed(*args):
    app.store.change(pid,lambda p:p.update(input_revision=p['input_revision']+1))
    return dict(folder='not-published')
   with patch('title_compact_runtime.export',side_effect=changed):
    with self.assertRaisesRegex(ValueError,'交付期间变化'):prepare(app,pid)
   p=app.store.get(pid);self.assertFalse(p.get('title_animations'));self.assertFalse(p.get('creative_deliveries'));self.assertEqual(p['runs'][-1]['status'],'failed')
 def test_hold_frames_preserve_twenty_frame_timeline_without_jitter(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);master=root/'master';master.mkdir();entries=[]
   for i in range(20):
    image=Image.new('RGBA',(64,32));x=10 if i<5 or i>=15 else 30
    ImageDraw.Draw(image).rectangle((x,8,x+15,25),fill=(20,160,230,255));name=f'frame-{i:04d}.png';image.save(master/name)
    entries.append(dict(index=i,file=name,sha256=sha(master/name),duration_ms=100))
   m=dict(canvas=[64,32],contract=contract(dict(frames=20,fps=10)),frames=entries,duration_seconds=2)
   (master/'animation.json').write_text(json.dumps(m),'utf8')
   output=export(master);proof=inspect(output['folder'])
   self.assertEqual(proof['frames'],20);self.assertEqual(proof['unique_frames'],2);self.assertTrue(proof['preview_timing'])
 def test_production_surface_uses_real_compact_frames(self):
  from workbench_core import Workbench
  from production_engine import import_design
  from title_animation import prepare
  from animation_surface import snapshot,file
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);app=Workbench(root/'data');pid=app.store.create('称号动画')['id'];source=root/'source.png'
   image=Image.new('RGBA',(240,128));ImageDraw.Draw(image).rectangle((20,30,220,95),fill=(30,150,240,255));image.save(source);import_design(app.store,pid,source)
   app.store.change(pid,lambda p:p['settings'].update(title_animation=contract(dict(frames=20,fps=10,flames=False,runtime_size=[188,88]))))
   result=prepare(app,pid);view=snapshot(app,pid,app.store.get(pid))['current']
   self.assertEqual(view['canvas'],[188,88]);self.assertEqual(view['folder'],result['compact_runtime']['folder']);self.assertIn('compact--',view['preview_url'])
   path=file(app,pid,result['key'],'compact--frame-0000.png')
   with Image.open(path) as actual:self.assertEqual(actual.size,(188,88))
 def test_explicit_size_preserved_master_and_reusable_package(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);source=root/'source.png';im=Image.new('RGBA',(240,128));ImageDraw.Draw(im).rectangle((20,30,220,95),fill=(30,150,240,255));im.save(source)
   original=source.read_bytes();master=root/'master';render(source,master,dict(frames=20,fps=10,flames=False))
   before=(master/'animation.json').read_bytes();result=export(master);proof=inspect(result['folder'])
   self.assertEqual(proof['canvas'],[188,88]);self.assertEqual(proof['frames'],20);self.assertTrue(proof['preview_roundtrip'])
   self.assertNotEqual(proof['native_scale'],1);self.assertEqual(source.read_bytes(),original);self.assertEqual((master/'animation.json').read_bytes(),before)
   again=export(master);self.assertEqual(again['archive_sha256'],result['archive_sha256']);self.assertEqual(again['canvas'],[188,88])
   self.assertFalse(json.loads(Path(result['manifest']).read_text('utf8'))['adaptation']['game_installed'])
