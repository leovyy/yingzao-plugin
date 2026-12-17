import json,tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
from title_animation import render,inspect,contract,_fire_setup,_fire_layer

class TitleAnimationTests(unittest.TestCase):
    def test_budgeted_edit_forwards_transparent_and_reserves_once(self):
        import base64,io
        from unittest.mock import MagicMock,patch
        from robot import Provider
        from production_store import ProductionStore
        from budgeted_executor import BudgetedApiExecutor
        from provider_extras import edit_image
        from production_budget import ProjectBudget
        with tempfile.TemporaryDirectory() as tmp:
            store=ProductionStore(tmp);pid=store.create('称号')['id'];source=self.fixture(tmp);data=source.read_bytes()
            provider=Provider(dict(models=dict(image='fixture',text='fixture')))
            wrapper=BudgetedApiExecutor(provider,store,pid)
            response=MagicMock();response.__enter__.return_value=response;response.read.return_value=json.dumps(dict(data=[dict(b64_json=base64.b64encode(data).decode())])).encode()
            with patch('provider_extras.build_opener') as build:
                build.return_value.open.return_value=response
                result,_=edit_image(wrapper,'称号','1024x1024',data,background='transparent')
            self.assertEqual(result,data);self.assertIn(b'name="background"\r\n\r\ntransparent',build.return_value.open.call_args.args[0].data)
            self.assertEqual(ProjectBudget(store,pid).snapshot()['images'],1)
    def fixture(self,root):
        path=Path(root)/'source.png';im=Image.new('RGBA',(160,96));ImageDraw.Draw(im).rectangle((30,30,130,64),fill=(220,130,40,255));im.save(path);return path
    def test_native_atlas_preview_loop_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=self.fixture(tmp);before=source.read_bytes();folder=Path(tmp)/'result'
            m=render(source,folder,dict(frames=16));proof=inspect(folder)
            self.assertTrue(proof['atlas_roundtrip']);self.assertTrue(proof['preview_roundtrip'])
            self.assertEqual(m['renderer'],'title-light-v7');self.assertTrue(m['compression']['lossless'])
            self.assertLessEqual(m['compression']['after_bytes'],m['compression']['before_bytes'])
            self.assertEqual(len(m['compression']['files']),20)
            self.assertTrue(all(r['after_bytes']<=r['before_bytes'] for r in m['compression']['files'].values()))
            import zipfile
            with zipfile.ZipFile(folder/'精灵图集-运行时.zip') as z:
                self.assertEqual(set(z.namelist()),{'atlas.png','atlas.json','runtime.json'})
                self.assertEqual(z.read('atlas.png'),(folder/'atlas.png').read_bytes())
                self.assertEqual(json.loads(z.read('runtime.json'))['frames'],16)
            self.assertEqual(source.read_bytes(),before);self.assertEqual(m['source_rect'],[30,30,131,65]);self.assertEqual(m['native_scale'],1)
            with Image.open(folder/'base-locked.png') as im,Image.open(source) as original:
                self.assertEqual(im.convert('RGBA').crop((24,24,125,59)).tobytes(),original.convert('RGBA').crop((30,30,131,65)).tobytes())
            (folder/'frame-0000.png').write_bytes(b'bad')
            with self.assertRaises(ValueError):inspect(folder)
    def test_reject_bad_contract_and_opaque_input(self):
        for c in [dict(frames=True),dict(fps=0),dict(trim='yes'),dict(flames='yes'),dict(code='run'),
                  dict(glow_color=[True,0,1]),dict(shine_color=[0,1]),dict(glow_color=[0,float('nan'),1]),dict(shine_color=[0,1,2])]:
            with self.assertRaises(ValueError):contract(c)
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'opaque.png';Image.new('RGBA',(64,64),'red').save(source)
            with self.assertRaises(ValueError):render(source,Path(tmp)/'result',{})

    def test_runtime_package_preserves_one_shot_stop_in_metadata(self):
        import zipfile
        with tempfile.TemporaryDirectory() as tmp:
            source=self.fixture(tmp);folder=Path(tmp)/'one-shot'
            render(source,folder,dict(frames=8,fps=10,loop=False))
            with zipfile.ZipFile(folder/'精灵图集-运行时.zip') as archive:
                metadata=json.loads(archive.read('runtime.json'))
            self.assertIs(metadata['loop'],False)
            self.assertEqual(metadata['duration_seconds'],.8)
            self.assertEqual(metadata['frames'],8)
            with Image.open(folder/'preview.webp') as preview:self.assertEqual(preview.info['loop'],1)
    def test_ice_effects_do_not_inject_warm_tint_and_keep_native_alpha(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'ice.png';base=Image.new('RGBA',(96,64))
            ImageDraw.Draw(base).rectangle((24,24,72,40),fill=(40,130,230,255));base.save(source)
            before=source.read_bytes();folder=Path(tmp)/'result'
            manifest=render(source,folder,dict(frames=20,fps=10,flames=False,
                            glow_color=[.08,.62,1],shine_color=[.75,.94,1]))
            self.assertEqual(inspect(folder)['unique_frames'],20)
            self.assertEqual(manifest['duration_seconds'],2)
            with Image.open(folder/'base-locked.png') as locked:
                locked=locked.convert('RGBA');pixels=np.array(locked);mask=pixels[:,:,3]==255
                for entry in manifest['frames']:
                    with Image.open(folder/entry['file']) as im:
                        frame=np.array(im.convert('RGBA'));visible=frame[:,:,3]>0
                        self.assertTrue((frame[:,:,2][visible]>=frame[:,:,0][visible]).all())
                        self.assertTrue((frame[:,:,3][mask]==255).all())
                self.assertEqual(locked.crop((24,24,73,41)).tobytes(),base.crop((24,24,73,41)).tobytes())
            self.assertEqual(source.read_bytes(),before)

    def test_sword_gate_has_staged_motion_and_no_resting_sweep(self):
        import numpy as np
        from title_sword_motion import layer,glyph_light
        shape=(128,128,4);rect=[0,0,128,128]
        first=np.array(layer(shape,0,rect,0,[128,128]))
        strike=np.array(layer(shape,.3,rect,0,[128,128]))
        opened=np.array(layer(shape,.6,rect,0,[128,128]))
        self.assertLess(first[:,:,3].max(),10)
        self.assertTrue(strike[:,:,3].any());self.assertTrue(opened[:,:,3].any())
        self.assertFalse(np.array_equal(strike,opened))
        self.assertTrue(np.array_equal(first,np.array(layer(shape,1,rect,0,[128,128]))))
        arr=np.ones(shape,dtype=np.float32);arr[:,:,:3]=[.1,.5,1]
        self.assertFalse(np.array(glyph_light(arr,.9))[:,:,3].any())
        with self.assertRaises(ValueError):contract(dict(effect_style='sword_gate',flames=True))
        from title_sword_motion import gate_material
        source=Image.new('RGBA',(128,128),(40,90,230,180))
        changed=gate_material(source,.6,[0,0,128,128],0,[128,128])
        self.assertEqual(changed.crop((0,55,128,128)).tobytes(),source.crop((0,55,128,128)).tobytes())
    def test_flame_moves_independently_loops_and_protects_lettering(self):
        import numpy as np
        arr=np.zeros((90,160,4),dtype=np.float32)
        arr[35:60,25:135]=[1,.2,.04,1];arr[45:55,40:120]=[1,.9,.6,1]
        setup=_fire_setup(arr,np.random.default_rng(17))
        start=np.array(_fire_layer(arr,setup,0));middle=np.array(_fire_layer(arr,setup,.25))
        self.assertFalse(np.array_equal(start,middle))
        self.assertTrue(np.array_equal(start,np.array(_fire_layer(arr,setup,1))))
        self.assertTrue((middle[setup['protect']>0,3]==0).all())
        self.assertTrue((middle[arr[:,:,3]==0,3]>0).any())
        self.assertEqual(contract({})['frames'],16);self.assertEqual(contract({})['fps'],8)
    def test_animation_compression_preserves_all_frames_alpha_and_timing(self):
        import io
        from compression_pipeline import optimize_animation
        frames=[]
        for i in range(3):
            im=Image.new('RGBA',(40,30));ImageDraw.Draw(im).rectangle((i*5,5,i*5+8,20),fill=(250,60,10,150));frames.append(im)
        for fmt in ('PNG','WEBP'):
            b=io.BytesIO();options=dict(lossless=True,exact=True) if fmt=='WEBP' else dict(disposal=0,blend=0)
            frames[0].save(b,fmt,save_all=True,append_images=frames[1:],duration=[100,120,140],loop=0,**options)
            result,proof=optimize_animation(b.getvalue())
            self.assertLessEqual(len(result),len(b.getvalue()));self.assertEqual(proof['frames'],3)
            self.assertTrue(proof['timing_preserved']);self.assertTrue(proof['alpha_preserved'])
    def test_local_revision_reuses_source_and_request_without_settling_unknown_fees(self):
        from unittest.mock import patch
        from workbench_core import Workbench
        from production_engine import import_design
        from production_budget import ProjectBudget
        from title_animation import reprocess
        with tempfile.TemporaryDirectory() as tmp:
            app=Workbench(Path(tmp)/'data');pid=app.store.create('称号火焰')['id']
            source=self.fixture(tmp);before=source.read_bytes();import_design(app.store,pid,source)
            app.store.change(pid,lambda p:p.update(creation_workflow=dict(kind='animation')))
            budget=ProjectBudget(app.store,pid);budget.reserve('old-unknown','image');budget.fail('old-unknown')
            records=budget.snapshot()['records'];revision=app.store.get(pid)['input_revision']
            with patch('configured_production.configuration',side_effect=AssertionError('No API or keys')):
                result=reprocess(app,pid,dict(frames=8),'local-fire-once')
                again=reprocess(app,pid,dict(frames=8),'local-fire-once')
            self.assertTrue(again['reused']);self.assertEqual(result['key'],again['key']);self.assertEqual(result['model_calls'],0)
            self.assertEqual(budget.snapshot()['records'],records);self.assertEqual(source.read_bytes(),before)
            p=app.store.get(pid);self.assertEqual(p['input_revision'],revision)
            self.assertEqual(len(p['title_animations']),1)
            self.assertEqual(p['runs'][-1]['stage'],'title_animation');self.assertEqual(p['runs'][-1]['status'],'completed')
            with self.assertRaisesRegex(ValueError,'其他输入'):reprocess(app,pid,dict(frames=9),'local-fire-once')
    def test_production_settings_and_workflow_route(self):
        from production_store import ProductionStore
        from creation_workflows import generation_settings,infer,rules
        from work_library import default_plan
        with tempfile.TemporaryDirectory() as tmp:
            store=ProductionStore(tmp);p=store.create('发光称号序列帧')
            s={**p['settings'],'title_animation':{}};p['settings']=store.settings(s);p['creation_workflow']=dict(kind='animation')
            self.assertTrue(generation_settings(p)['design_only']);self.assertIn('固定',rules(p));self.assertEqual(infer(p['requirement']),'animation')
            self.assertIn('title_animation',[n['unit'] for n in default_plan(p)['nodes']])
    def test_three_layer_title_keeps_three_assets_and_vertical_action(self):
        from creation_workflows import generation_settings,rules
        project=dict(settings=dict(title_animation=dict(frames=20,fps=10,flames=False,effect_style='sword_gate',runtime_size=[188,88])),
                     creation_workflow=dict(kind='animation'),requirement='剑开天门称号',assets=[dict(id=k) for k in ('l','g','s')],
                     title_layer_composition=dict(schema=2,letters='l',gate='g',sword='s'))
        settings=generation_settings(project);self.assertFalse(settings['design_only']);self.assertEqual(settings['expected_asset_count'],3)
        guidance=rules(project);self.assertIn('正上方向下加速直插',guidance);self.assertNotIn('本次模型只制作一张',guidance);self.assertNotIn('斜向剑斩',guidance)
        project['assets'].pop()
        with self.assertRaisesRegex(ValueError,'未改走单底图'):generation_settings(project)
    def test_legacy_two_layer_title_keeps_independent_sources_without_promising_real_sword(self):
        from creation_workflows import generation_settings,rules
        project=dict(settings=dict(title_animation=dict(frames=20,flames=False,effect_style='sword_gate')),
                     creation_workflow=dict(kind='animation'),requirement='称号',assets=[dict(id='l'),dict(id='g')],
                     title_layer_composition=dict(schema=1,letters='l',gate='g'))
        settings=generation_settings(project);self.assertFalse(settings['design_only']);self.assertEqual(settings['expected_asset_count'],2)
        guidance=rules(project);self.assertIn('双层称号',guidance);self.assertIn('没有独立实剑源层',guidance);self.assertNotIn('本次模型只制作一张',guidance)
    def test_browser_handoff_does_not_block_dispatch(self):
        import threading,time
        from unittest.mock import patch
        from plugin_runtime import launch_browser
        gate=threading.Event()
        with patch('webbrowser.open',side_effect=lambda _:gate.wait(3)):
            begin=time.monotonic();result=launch_browser('http://127.0.0.1:1/')
            self.assertLess(time.monotonic()-begin,1);self.assertTrue(result['pending']);self.assertFalse(result['accepted']);gate.set()

if __name__=='__main__':unittest.main()
