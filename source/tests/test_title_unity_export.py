import json,tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
from title_animation import render,sha
from title_unity_export import export,validate,install_new


class TitleUnityExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.resources=self.root/'resources'
        self.art=self.resources/'Art/Model/Prop/chenghao/01';self.art.mkdir(parents=True)
        self.res=self.resources/'Res/Model/Chenghao';self.res.mkdir(parents=True)
        self.guids=[str(i)*32 for i in range(1,7)]
        Image.new('RGBA',(188,88)).save(self.art/'image1.png')
        (self.art/'image1.png.meta').write_text('fileFormatVersion: 2\nguid: '+self.guids[0]+'''\nTextureImporter:
  spriteMode: 1
  textureType: 8
  spritePixelsToUnits: 100
  alphaIsTransparency: 1
  spriteID: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  platformSettings:
  - textureCompression: 1
    textureFormat: -1
    overridden: 0
''')
        (self.art/'NewAnimation.anim').write_text('''%YAML 1.1
AnimationClip:
  m_Name: New Animation
  m_PPtrCurves:
  - serializedVersion: 2
    curve:
    - time: 0
      value: {fileID: 21300000, guid: '''+self.guids[0]+''', type: 3}
    attribute: m_Sprite
    path: 
    classID: 212
  m_SampleRate: 12
  m_ClipBindingConstant:
    pptrCurveMapping:
    - {fileID: 21300000, guid: '''+self.guids[0]+''', type: 3}
  m_AnimationClipSettings:
    m_StopTime: 1
    m_LoopTime: 1
''')
        (self.art/'image1.controller').write_text('AnimatorController:\n  m_Name: image1\n  m_Motion: {fileID: 7400000, guid: '+self.guids[1]+', type: 2}\n')
        for path,guid in [(self.art/'NewAnimation.anim.meta',self.guids[1]),(self.art/'image1.controller.meta',self.guids[2]),(self.art.with_suffix('.meta'),self.guids[3]),(self.res/'Py_ChengHao27.prefab.meta',self.guids[4])]:
            path.write_text('fileFormatVersion: 2\nguid: '+guid+'\n')
        (self.res/'Py_ChengHao27.prefab').write_text('GameObject:\n  m_Name: Py_ChengHao27\n  m_Size: {x: 1.88, y: 0.88}\n  m_Sprite: {fileID: 21300000, guid: '+self.guids[0]+', type: 3}\n  m_Controller: {fileID: 9100000, guid: '+self.guids[2]+', type: 2}\n  m_Material: {fileID: 2100000, guid: '+self.guids[5]+', type: 2}\n')
        im=Image.new('RGBA',(160,96));ImageDraw.Draw(im).rectangle((20,20,140,65),fill=(240,110,30,255))
        self.source=self.root/'source.png';im.save(self.source)
        self.animation=self.root/'animation';render(self.source,self.animation,dict(frames=8,fps=10))
    def export(self):return export(self.animation,self.resources,name='Py_Title_Test',folder_name='Title_Test',game_width=80)
    def test_full_reference_chain_timing_explicit_scale_and_additive_install(self):
        before={str(p):sha(p) for p in self.resources.rglob('*') if p.is_file()};original=sha(self.source)
        result=self.export();proof=validate(result['folder'])
        self.assertEqual(proof['frames'],8);self.assertEqual(proof['loop_seconds'],.8)
        self.assertEqual(result['external_inherited_guids'],[self.guids[5]])
        self.assertAlmostEqual(result['world_width'],1.88);self.assertEqual(sha(self.source),original)
        self.assertTrue(result['adaptation']['source_preserved']);self.assertFalse(result['engine_acceptance'])
        self.assertTrue(self.export()['reused'])
        installed=install_new(result['folder'],self.resources)
        self.assertEqual(len(installed['installed']),4)
        for name,value in before.items():self.assertEqual(sha(name),value)
        with self.assertRaisesRegex(ValueError,'不覆盖'):install_new(result['folder'],self.resources)
    def test_nonloop_export_keeps_settled_hold_without_forcing_restart(self):
        other=self.root/'nonloop';render(self.source,other,dict(frames=8,fps=10,loop=False))
        result=export(other,self.resources,name='Py_OneShot',folder_name='OneShot',game_width=80)
        self.assertFalse(result['loop']);self.assertTrue(validate(result['folder'])['ok'])
        clip=(Path(result['folder'])/result['art_folder']/'NewAnimation.anim').read_text('utf8')
        self.assertIn('m_LoopTime: 0',clip)
    def test_corrupt_frame_missing_reference_or_rebound_export_is_rejected(self):
        result=self.export();folder=Path(result['folder'])
        with self.assertRaisesRegex(ValueError,'其他输入'):export(self.animation,self.resources,name='Py_Title_Test',folder_name='Title_Test',game_width=81)
        (folder/result['art_folder']/'image3.png').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'指纹'):validate(folder)
        with self.assertRaisesRegex(ValueError,'指纹'):install_new(folder,self.resources)
        self.assertFalse((self.resources/'Art/Model/Prop/chenghao/Title_Test').exists())
    def test_untrusted_names_are_rejected_before_writes(self):
        with self.assertRaises(ValueError):export(self.animation,self.resources,name='../bad',folder_name='Title_Test')
    def test_project_export_is_version_bound_and_duplicate_does_not_reinstall(self):
        from unittest.mock import patch
        from workbench_core import Workbench
        from production_engine import import_design
        from title_animation import prepare
        from title_unity_export import export_task
        from animation_surface import snapshot,file
        app=Workbench(self.root/'data');pid=app.store.create('称号动画')['id']
        import_design(app.store,pid,self.source)
        app.store.change(pid,lambda p:(p.update(creation_workflow={'kind':'animation'}),p['settings'].update(title_animation={'frames':8})))
        native=prepare(app,pid)
        with patch('configured_production.configuration',side_effect=AssertionError('No API or credentials')):
            result=export_task(app,pid,self.resources,name='Py_Task_Test',folder_name='Task_Test',request_id='once',game_width=80,install=True)
            again=export_task(app,pid,self.resources,name='Py_Task_Test',folder_name='Task_Test',request_id='once',game_width=80,install=True)
        self.assertTrue(again['reused']);self.assertEqual(result['model_calls'],0)
        p=app.store.get(pid);self.assertEqual(len(p['title_game_exports']),1)
        self.assertEqual(p['runs'][-1]['stage'],'title_unity_export');self.assertEqual(p['runs'][-1]['status'],'completed')
        s=snapshot(app,pid,p);self.assertIn('unity_url',s['current'])
        self.assertEqual(file(app,pid,native['key'],Path(result['archive']).name),Path(result['archive']))
        with self.assertRaisesRegex(ValueError,'其他输入'):export_task(app,pid,self.resources,name='Py_Task_Test',folder_name='Task_Test',request_id='once',game_width=81,install=True)

    def test_verified_compact_source_exports_exact_canvas_pixels_without_game_write(self):
        from workbench_core import Workbench
        from production_engine import import_design
        from title_animation import prepare
        from title_unity_export import export_task
        app=Workbench(self.root/'compact-data');pid=app.store.create('称号动画')['id']
        import_design(app.store,pid,self.source)
        app.store.change(pid,lambda p:(p.update(creation_workflow={'kind':'animation'}),p['settings'].update(title_animation=dict(frames=8,loop=False,runtime_size=[188,88]))))
        native=prepare(app,pid);compact=Path(native['compact_runtime']['folder'])
        result=export_task(app,pid,self.resources,name='Py_Compact',folder_name='Compact',request_id='compact-once',game_width=188,install=False,use_compact=True)
        self.assertEqual(result['canvas'],[188,88]);self.assertFalse(result['loop'])
        self.assertEqual(result['adaptation']['method'],'identity_copy_no_resize')
        self.assertFalse((self.resources/'Art/Model/Prop/chenghao/Compact').exists())
        with Image.open(compact/'frame-0000.png') as a,Image.open(Path(result['folder'])/result['art_folder']/'image1.png') as b:
            self.assertEqual(a.convert('RGBA').tobytes(),b.convert('RGBA').tobytes())
        self.assertIn('Py_Compact：8帧', (Path(result['folder'])/'接入说明.txt').read_text('utf8'))

if __name__=='__main__':unittest.main()
