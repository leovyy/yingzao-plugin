"""Layout-first production wiring with local fixtures; no model/network calls."""
import copy
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from PIL import Image

from creation_workflows import infer,generation_settings,rules,validate_layout_assets
from production_engine import ProjectRunner
from production_store import ProductionStore


class LayoutFirstWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=ProductionStore(self.temp.name)
        self.pid=self.store.create('网页首页，标题和一个独立角色插画')['id']
        self.aid=self.store.add_asset(self.pid,dict(name='hero',prompt='完整独立角色',kind='illustration',
            size='256x256',transparent=False))['assets'][0]['id']
        self.layout=dict(schema=1,digest='f'*64,canvas=[1024,768],background='#ffffff',nodes=[
            dict(id='title',kind='text',rect=[40,20,400,60]),
            dict(id='hero',kind='image',rect=[40,120,256,256],asset_id=self.aid)])
        self.store.change(self.pid,lambda p:(p.update(layout_design=copy.deepcopy(self.layout),creation_workflow=dict(kind='web_ui')),
            p['assets'][0].update(layout_slot=dict(contract_digest='f'*64,target_size=[256,256])),
            p['settings'].update(mode='live',make_design=False,design_only=False,pause_after_design=False,
                review=False,reworks=0,auto_tools=False,process_transparency=False,search_enabled=False,expected_asset_count=1)))
        self.robot=SimpleNamespace(config={},provider=SimpleNamespace())
        self.runner=ProjectRunner(self.store,self.robot)

    def test_web_inference_does_not_reclassify_independent_button_as_web_page(self):
        self.assertEqual(infer('设计网页首页和一个按钮'),'web_ui')
        self.assertEqual(infer('web UI for shop'),'web_ui')
        self.assertNotEqual(infer('只生成一个按钮'),'web_ui')
        self.assertEqual(infer('不要网站，绘制一只猫'),'image')

    def test_layout_settings_disable_overall_generation_and_pixel_mutation(self):
        project=self.store.get(self.pid);project['settings'].update(make_design=True,design_only=True,process_transparency=True)
        settings=generation_settings(project)
        for key in ('design_only','make_design','pause_after_design','auto_tools','process_transparency','search_enabled'):
            self.assertFalse(settings[key])
        self.assertEqual(settings['expected_asset_count'],1)
        self.assertEqual(settings['design_size'],'1024x768')
        with self.assertRaisesRegex(ValueError,'冻结布局画布'):generation_settings(project,dict(design_size='1920x1080'))
        self.assertIn('不从整页效果图反切',rules(project))

    def test_missing_layout_or_binding_and_wrong_delivery_size_block_before_models(self):
        p=self.store.get(self.pid)
        del p['layout_design']
        with self.assertRaisesRegex(ValueError,'结构化布局'):generation_settings(p)
        for edit in [lambda p:p['layout_design']['nodes'][1].pop('asset_id'),
                     lambda p:p['layout_design']['nodes'][1].update(rect=[40,120,128,128]),
                     lambda p:p['layout_design']['nodes'][1].update(rect=[900,120,256,256])]:
            p=self.store.get(self.pid);edit(p)
            with self.assertRaises(ValueError):validate_layout_assets(p)
        p=self.store.get(self.pid);p['assets'].append(dict(p['assets'][0],id='0'*32))
        with self.assertRaisesRegex(ValueError,'不完整'):validate_layout_assets(p)
        p=self.store.get(self.pid);p['assets'][0]['layout_slot']['contract_digest']='0'*64
        with self.assertRaisesRegex(ValueError,'绑定已改变'):validate_layout_assets(p)
        p=self.store.get(self.pid);p['settings']['prompt_mode']='original'
        with self.assertRaisesRegex(ValueError,'原样'):validate_layout_assets(p)

    def test_plan_preserves_frozen_layout_without_replanning_or_model_calls(self):
        with patch.object(self.runner,'_plan',side_effect=AssertionError('must not replan')):
            planned=self.runner.plan(self.pid)
        self.assertEqual(planned['assets'][0]['id'],self.aid)
        self.assertEqual(self.store.get(self.pid)['runs'],[])

    def test_full_image_and_conflicting_settings_fail_before_generation(self):
        with self.assertRaisesRegex(ValueError,'禁止生成整页'):self.runner._generate(self.pid)
        self.store.change(self.pid,lambda p:p['settings'].update(make_design=True))
        with patch.object(self.runner,'_generate') as generate:
            with self.assertRaisesRegex(ValueError,'设置不一致'):self.runner.run(self.pid)
            generate.assert_not_called()
        self.assertEqual(self.store.get(self.pid)['runs'],[])

    def test_run_generates_only_bound_asset_and_exports_after_candidate_selection(self):
        order=[]
        def generated(pid,*,asset,**kwargs):
            order.append('image:'+asset['id'])
            rid=self.store.start(pid,'generating',asset['id'])
            file='fixture.png';path=self.store.file(pid,file);path.parent.mkdir(parents=True,exist_ok=True);Image.new('RGBA',(256,256),'red').save(path)
            self.store.finish(pid,rid,version=dict(file=file,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),source='offline-fixture'))
            return True
        def exported(*args):order.append('export');return dict(manifest='fixture-manifest.json',geometry_complete=True,engine_acceptance=False)
        with (patch.object(self.runner,'_generate',side_effect=generated),patch.object(self.runner,'process_asset',side_effect=AssertionError('no pixel mutator')),
                patch.object(self.runner,'finalize_quality',side_effect=lambda pid:order.append('candidate-selection')),
                patch('layout_first.materialize',return_value=dict(status='satisfied')) as materialize,
                patch('layout_first.export',side_effect=exported)):
            self.runner.run(self.pid)
        self.assertEqual(order,['image:'+self.aid,'export','candidate-selection','export'])
        materialize.assert_called_once_with(self.store,self.pid,self.aid)
        self.assertIsNone(self.store.get(self.pid).get('design_version'))
        self.assertEqual(len(self.store.get(self.pid)['layout_deliveries']),1)

    def test_process_asset_uses_strict_layout_materialization(self):
        with patch('layout_first.materialize',return_value=dict(status='not_satisfied',issues=['missing'])) as apply:
            self.assertEqual(self.runner.process_asset(self.pid,self.aid)['status'],'not_satisfied')
            apply.assert_called_once_with(self.store,self.pid,self.aid)

    def test_real_runner_transport_fixture_saves_independent_asset_and_local_final(self):
        from execution_backend import HostJobBroker,context,host_robot
        from layout_first import bind,export
        from robot import Robot
        from tests.test_layout_execution import OfflineApi,png
        pid=self.store.create('制作网页，以布局和独立红色插图为准')['id']
        bind(self.store,pid,dict(schema=1,canvas=[800,600],background='#ffffff',nodes=[
            dict(id='hero',kind='image',rect=[80,120,256,256],asset=dict(name='独立插图',
                kind='illustration',prompt='完整红色主体，无文字无其他控件',size='256x256',transparent=False))]))
        self.store.change(pid,lambda p:p['settings'].update(generation_settings(p),review=False,reworks=0,organize_prompt=False))
        root=Path(self.temp.name);broker=HostJobBroker(root);self.addCleanup(broker.close)
        config=copy.deepcopy(host_robot(root,broker,context('host_session',session_id='offline',
            capabilities=['text','vision','imagegen']),'offline',pid).config)
        config.update(execution_backend='configured_api',base_url='https://example.invalid/v1',provider_host='example.invalid')
        config.pop('execution_run_id',None)
        provider=OfflineApi(config);provider.outputs=[png((256,256),'red')]
        robot=Robot(root,provider=provider,config=config,recover=False)
        runner=ProjectRunner(self.store,robot)
        runner.run(pid)
        saved=self.store.get(pid)
        self.assertEqual(len(provider.image_calls),1)
        self.assertEqual(provider.review_calls,[])
        self.assertEqual(saved['design_versions'],[])
        self.assertEqual(len(saved['assets']),1)
        self.assertTrue(all(r.get('asset_id') for r in saved['runs'] if r['stage']=='generating'))
        self.assertEqual(len(saved['layout_deliveries']),1)
        revision=saved['input_revision'];runner._export_layout(pid)
        self.assertEqual(self.store.get(pid)['input_revision'],revision)
        self.assertEqual(len(self.store.get(pid)['layout_deliveries']),1)
        package=export(self.store,pid)
        self.assertTrue(package['geometry_complete'])
        self.assertFalse(package['engine_acceptance'])
        self.assertTrue((Path(package['directory'])/'preview.html').is_file())
        current=next(v for v in saved['assets'][0]['versions'] if v['id']==saved['assets'][0]['current_version'])
        self.assertNotEqual(current['source'],'local_processing')
        self.assertIn('不从整页效果图反切',provider.image_calls[0]['prompt'])


if __name__=='__main__':unittest.main()
