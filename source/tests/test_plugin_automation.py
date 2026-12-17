"""Automatic plugin production, local fixtures only: no credentials or network."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from creation_workflows import generation_settings
from configured_production import host_chat_outcome,readiness
from errors import ProviderError
from execution_backend import HostJobBroker,context,host_robot
from layout_first import bind
from production_engine import ProjectRunner
from production_store import ProductionStore
from robot import Robot
from tests.test_layout_execution import OfflineApi,png


class PluginAutomationTests(unittest.TestCase):
    def test_title_animation_uses_one_image_and_local_native_delivery(self):
        import io
        from PIL import Image,ImageDraw
        self.store.change(self.pid,lambda p:(p.update(creation_workflow=dict(kind='animation')),p['settings'].update(title_animation=dict(frames=8))))
        self.settings()
        image=Image.new('RGBA',(256,256));ImageDraw.Draw(image).rectangle((40,80,210,170),fill='orange');stream=io.BytesIO();image.save(stream,'PNG');data=stream.getvalue();calls=[]
        def generate(prompt,size,**kw):
            calls.append(kw);return data,{}
        with patch.object(self.provider,'image',side_effect=generate):self.runner.run(self.pid)
        result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'production_complete');self.assertEqual(calls,[dict(on_partial=None,background='transparent')])
        from title_animation import inspect
        self.assertTrue(inspect(result['delivery']['folder'])['atlas_roundtrip'])
        self.assertEqual(host_chat_outcome(self.app,self.pid)['delivery']['key'],result['delivery']['key'])
        self.assertFalse(result['human_approved']);self.assertEqual(len(calls),1)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=ProductionStore(self.root)
        self.app=SimpleNamespace(root=self.root,store=self.store,source=lambda p:Path(p))
        self.pid=self.store.create('绘制一只完整红色小猫')['id']
        self.store.change(self.pid,lambda p:(p.update(api_plugin=dict(review_surface='host_chat'),
            review_policy='host_chat',creation_workflow=dict(kind='image')),p['settings'].update(
            mode='live',design_size='256x256',delivery='images',organize_prompt=False,auto_tools=False,
            process_transparency=False,search_enabled=False)))
        broker=HostJobBroker(self.root);self.addCleanup(broker.close)
        config=copy.deepcopy(host_robot(self.root,broker,context('host_session',session_id='offline',
            capabilities=['text','vision','imagegen']),'offline',self.pid).config)
        config.update(execution_backend='configured_api',base_url='https://example.invalid/v1',provider_host='example.invalid')
        config.pop('execution_run_id',None)
        self.provider=OfflineApi(config);self.robot=Robot(self.root,provider=self.provider,config=config,recover=False)
        self.runner=ProjectRunner(self.store,self.robot)

    def settings(self):
        self.store.change(self.pid,lambda p:p['settings'].update(generation_settings(p)))

    def add_asset(self,*,transparent=False):
        return self.store.add_asset(self.pid,dict(name='独立素材',prompt='完整红色小猫',kind='illustration',
            size='256x256',transparent=transparent))['assets'][-1]['id']

    def test_settings_no_internal_review_rework_or_model_whole_page(self):
        for kind,delivery in [('image','images'),('models','model3d'),('vfx','vfx')]:
            p=self.store.get(self.pid);p['creation_workflow']['kind']=kind;p['settings']['delivery']=delivery
            s=generation_settings(p)
            self.assertFalse(s['review']);self.assertEqual(s['reworks'],0)
            self.assertFalse(s['pause_after_design'])
            self.assertEqual(s['design_only'],kind=='image')
        old=self.store.get(self.pid);old.pop('api_plugin');old['settings']['delivery']='model3d'
        self.assertTrue(generation_settings(old)['pause_after_design'])

    def test_single_image_saves_exports_and_finishes_without_review_or_pause(self):
        self.settings();self.provider.outputs=[png((256,256),'red')]
        with patch.object(self.runner,'finalize_quality',side_effect=AssertionError('no internal review')):
            self.runner.run(self.pid)
        saved=self.store.get(self.pid)
        self.assertFalse(saved['pause_requested']);self.assertEqual(len(self.provider.image_calls),1)
        self.assertEqual(self.provider.review_calls,[])
        result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'production_complete');self.assertFalse(result['human_approved'])
        self.assertEqual(result['review_status'],'pending')
        delivery=result['delivery'];self.assertTrue(Path(delivery['archive']).is_file())
        manifest=json.loads((Path(delivery['archive']).parent/'manifest.json').read_text(encoding='utf-8'))
        self.assertFalse(manifest['visual_quality_accepted']);self.assertEqual(manifest['files'][0]['review'],'candidate')
        self.assertEqual(host_chat_outcome(self.app,self.pid)['delivery'],delivery)
        self.assertEqual(len(self.provider.image_calls),1)

    def test_layout_generates_material_and_exports_without_paid_finalization(self):
        bind(self.store,self.pid,dict(schema=1,canvas=[600,400],background='#ffffff',nodes=[
            dict(id='hero',kind='image',rect=[20,30,256,256],asset=dict(name='独立角色',
                prompt='完整红色小猫',kind='illustration',size='256x256',transparent=False))]))
        self.settings();self.provider.outputs=[png((256,256),'red')]
        with patch.object(self.runner,'finalize_quality',side_effect=AssertionError('no internal review')):
            self.runner.run(self.pid)
        result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'production_complete');self.assertFalse(result['engine_acceptance'])
        self.assertTrue(Path(result['delivery']['manifest']).is_file())
        self.assertFalse(self.store.get(self.pid)['pause_requested'])
        self.assertEqual(self.provider.review_calls,[])

    def test_missing_layout_material_never_counts_as_complete(self):
        bind(self.store,self.pid,dict(schema=1,canvas=[600,400],nodes=[dict(id='hero',kind='image',
            rect=[20,30,256,256],asset=dict(name='独立角色',prompt='红猫',size='256x256',kind='illustration',transparent=False))]))
        self.settings();result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'needs_attention');self.assertNotIn('delivery',result)
        self.assertEqual(self.provider.image_calls,[])

    def test_opaque_layout_return_is_preserved_without_replay_or_complete(self):
        bind(self.store,self.pid,dict(schema=1,canvas=[600,400],nodes=[dict(id='hero',kind='image',
            rect=[20,30,256,256],asset=dict(name='透明角色',prompt='透明红猫',size='256x256',kind='illustration',transparent=True))]))
        self.settings();self.provider.outputs=[png((256,256),'red')]
        self.runner.run(self.pid);result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'needs_attention');self.assertNotIn('delivery',result)
        self.runner.run(self.pid)
        self.assertEqual(len(self.provider.image_calls),1)
        self.assertEqual(self.provider.review_calls,[])

    def test_wrong_size_saved_single_image_never_exports_as_complete(self):
        self.settings();self.provider.outputs=[png((512,256),'red')];self.runner.run(self.pid)
        result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'needs_attention');self.assertNotIn('delivery',result)
        saved=self.store.get(self.pid)
        task=self.robot.get(next(r['task_id'] for r in saved['runs'] if r.get('task_id')))
        self.assertTrue(task['artifacts'])
        self.assertEqual(len(self.provider.image_calls),1)

    def test_unknown_and_403_keep_honest_failure_without_replay(self):
        result=host_chat_outcome(self.app,self.pid,error=ProviderError('timeout','timeout',outcome='unknown'))
        self.assertEqual(result['status'],'needs_reconciliation')
        self.assertEqual(result['failure']['outcome'],'unknown')
        result=host_chat_outcome(self.app,self.pid,error=ProviderError('denied','permission','image',403,'rejected','req_1'))
        self.assertEqual(result['status'],'needs_attention')
        self.assertEqual(result['failure']['http_status'],403);self.assertEqual(result['failure']['request_id'],'req_1')
        self.assertEqual(self.provider.image_calls,[])

    def test_unresolved_unknown_run_blocks_completion_even_if_saved_image_exists(self):
        self.settings();self.provider.outputs=[png((256,256),'red')];self.runner.run(self.pid)
        rid=self.store.start(self.pid,'design');self.store.finish(self.pid,rid,error='unknown',uncertain=True)
        result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'needs_reconciliation');self.assertIn(rid,result['unknown_run_ids'])
        self.assertNotIn('delivery',result);self.assertEqual(len(self.provider.image_calls),1)

    def test_model_design_ready_returns_to_chat_without_fake_completed_model(self):
        self.store.change(self.pid,lambda p:p['settings'].update(delivery='model3d'))
        self.add_asset();self.settings();self.provider.outputs=[png((256,256),'red')]
        self.runner.run(self.pid);result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'design_ready_for_host')
        self.assertFalse(result['actual_production_complete']);self.assertFalse(result['human_approved'])
        self.assertFalse(self.store.get(self.pid)['pause_requested']);self.assertEqual(self.provider.review_calls,[])

    def test_vfx_design_ready_is_not_completed_animation_and_has_no_ui_pause(self):
        self.store.change(self.pid,lambda p:p['settings'].update(delivery='vfx'))
        self.add_asset();self.settings();self.provider.outputs=[png((256,256),'red')]
        self.runner.run(self.pid);result=host_chat_outcome(self.app,self.pid)
        self.assertEqual(result['status'],'design_ready_for_host')
        self.assertFalse(result['actual_production_complete'])
        self.assertFalse(self.store.get(self.pid)['pause_requested']);self.assertEqual(self.provider.review_calls,[])

    def test_plugin_readiness_does_not_require_unused_review_api(self):
        config=dict(live_available=True,text_mode='responses',review_available=False,models=dict(text='text',image='image'))
        with patch('configured_production.configuration',return_value=({},config)):
            self.assertFalse(readiness(self.app)['configured_ready'])
            self.assertTrue(readiness(self.app,require_review=False)['configured_ready'])


if __name__=='__main__':unittest.main()
