"""Host-chat final review bridge with local pixels, no API or credentials."""
import copy
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
from api_plugin_review import state,submit,schemas
from layout_first import bind
from production_engine import import_result
from task_review import complete_agent
from workbench_core import Workbench


class PluginReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Workbench(self.temp.name);self.pid=self.app.store.create('设计带一个完整红色插画的网页')['id']
        self.bridge=SimpleNamespace(store=self.app.store,_configured_app=self.app,guard=threading.RLock())
        self.app.store.change(self.pid,lambda p:(p.update(review_policy='host_chat',
            api_plugin=dict(review_surface='host_chat'),creation_workflow=dict(kind='web_ui')),
            p['settings'].update(mode='live',delivery='images',expected_asset_count=1)))
        bind(self.app.store,self.pid,dict(schema=1,canvas=[600,400],background='#ffffff',nodes=[
            dict(id='title',kind='text',rect=[20,10,300,40],text='Title',font_size=24),
            dict(id='hero',kind='image',rect=[20,80,256,256],asset=dict(name='红色插画',prompt='完整红色插画',
                kind='illustration',size='256x256',transparent=False))]))
        self.aid=self.app.store.get(self.pid)['assets'][0]['id']
        path=self.app.root/'fixture.png';Image.new('RGBA',(256,256),'red').save(path)
        import_result(self.app.store,self.pid,self.aid,path)
        self.reviewer=dict(kind='agent',name='Offline reviewer',tool='local pixels',model=None)

    def args(self,status='satisfied'):
        current=state(self.bridge,self.pid)
        return dict(project_id=self.pid,fingerprint=current['fingerprint'],reviewer=self.reviewer,
            judgments=[dict(id=i['id'],sha256=i['sha256'],assessment=dict(criteria=[dict(c,status=status,
                evidence='合成夹具检查记录；不是实际生产视觉验收。') for c in i['criteria']])) for i in current['items']])

    def test_layout_final_and_independent_materials_are_bound_and_natively_archived(self):
        current=state(self.bridge,self.pid)
        self.assertTrue(current['ready'],current['blockers']);self.assertEqual(len(current['items']),5)
        self.assertEqual(sum(i['kind']=='layout_composite' for i in current['items']),4)
        args=self.args()
        with (patch('production_engine.export_pack',side_effect=AssertionError('never legacy export')),
              patch('configured_production.configuration',side_effect=AssertionError('no credentials/API')),
              patch('task_review.run_agent_review',side_effect=AssertionError('host provides judgments'))):
            result=submit(self.bridge,**args,request_id='review-1')
        self.assertEqual(result['status'],'completed');self.assertEqual(result['outcome'],'satisfied')
        self.assertFalse(result['human_accepted']);self.assertFalse(result['engine_acceptance'])
        project=self.app.store.get(self.pid)
        self.assertFalse(project['assets'][0]['locked']);self.assertNotIn('human_approval',project['assets'][0])
        self.assertEqual(project['task_review']['reviewer'],self.reviewer)
        with zipfile.ZipFile(self.app.file(result['archive_id'])) as archive:
            self.assertIn('布局交付/composite.png',archive.namelist())
            self.assertIn('布局交付/preview.html',archive.namelist())
            manifest=json.loads(archive.read('布局交付/manifest.json'))
            self.assertEqual(manifest['canvas'],[600,400]);self.assertFalse(manifest['engine_acceptance'])
        self.assertEqual(state(self.bridge,self.pid)['status'],'completed')

    def test_idempotent_replay_has_no_second_history_or_archive(self):
        args=self.args();first=submit(self.bridge,**args,request_id='same')
        history=len(self.app.store.get(self.pid)['task_review_history'])
        with patch('task_review.complete_agent',side_effect=AssertionError('no replay')):
            second=submit(self.bridge,**args,request_id='same')
        self.assertTrue(second['idempotent']);self.assertEqual(first['archive_id'],second['archive_id'])
        self.assertEqual(len(self.app.store.get(self.pid)['task_review_history']),history)
        changed=copy.deepcopy(args);changed['reviewer']['name']='different reviewer'
        with self.assertRaisesRegex(ValueError,'不同判断'):submit(self.bridge,**changed,request_id='same')

    def test_changed_geometry_or_image_rejects_stale_judgment(self):
        args=self.args()
        self.app.store.change(self.pid,lambda p:p['layout_design']['nodes'][0].update(text='Updated'))
        with self.assertRaisesRegex(ValueError,'变化'):submit(self.bridge,**args,request_id='stale-geometry')
        args=self.args();p=self.app.store.get(self.pid);v=p['assets'][0]['versions'][-1]
        self.app.store.file(self.pid,v['file']).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'变化'):submit(self.bridge,**args,request_id='stale-image')

    def test_unknown_review_can_end_without_human_or_satisfied_claim(self):
        result=submit(self.bridge,**self.args('uncertain'),request_id='unknown-review')
        self.assertEqual(result['outcome'],'uncertain');self.assertFalse(result['human_accepted'])
        self.assertEqual(state(self.bridge,self.pid)['status'],'completed')

    def test_corrupt_final_archive_cannot_replay_success_receipt(self):
        args=self.args();result=submit(self.bridge,**args,request_id='archive-bound')
        self.app.file(result['archive_id']).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'失效'):submit(self.bridge,**args,request_id='archive-bound')

    def test_missing_criteria_and_forged_reviewer_cannot_complete(self):
        args=self.args();args['judgments'][0]['assessment']['criteria']=[]
        with self.assertRaises(ValueError):submit(self.bridge,**args,request_id='incomplete')
        args=self.args();args['reviewer']=dict(kind='human',name='fake',tool='fake')
        with self.assertRaises(ValueError):submit(self.bridge,**args,request_id='fake-human')
        self.assertNotEqual(self.app.store.get(self.pid)['phase'],'completed')

    def test_unknown_production_blocks_review_and_does_not_call_model(self):
        args=self.args();rid=self.app.store.start(self.pid,'generating',self.aid)
        self.app.store.finish(self.pid,rid,error='unknown transport',uncertain=True)
        with self.assertRaises(ValueError):submit(self.bridge,**args,request_id='inflight')
        self.assertNotEqual(self.app.store.get(self.pid)['phase'],'completed')

    def test_host_chat_policy_requires_real_plugin_marker_and_preserves_old_human_policy(self):
        args=self.args();self.app.store.change(self.pid,lambda p:p.pop('api_plugin'))
        with self.assertRaises(ValueError):complete_agent(self.app,args,'no-marker')
        with self.assertRaises(ValueError):state(self.bridge,self.pid)
        self.app.store.change(self.pid,lambda p:p.update(review_policy='human',api_plugin=dict(review_surface='host_chat')))
        with self.assertRaises(ValueError):submit(self.bridge,**args,request_id='old-human')

    def test_wholly_local_layout_has_real_composite_review_items(self):
        pid=self.app.store.create('用纯色框和文字制作网页')['id']
        self.app.store.change(pid,lambda p:(p.update(review_policy='host_chat',api_plugin=dict(review_surface='host_chat'),
            creation_workflow=dict(kind='web_ui')),p['settings'].update(delivery='images')))
        bind(self.app.store,pid,dict(schema=1,canvas=[600,400],nodes=[
            dict(id='background',kind='box',rect=[0,0,600,400],color='#ffffff'),
            dict(id='title',kind='text',rect=[20,20,200,40],text='Local')]))
        current=state(self.bridge,pid)
        self.assertTrue(current['ready'],current['blockers']);self.assertEqual(len(current['items']),4)

    def test_schemas_expose_complete_review_submission(self):
        schema=schemas()['plugin_review']
        self.assertEqual(set(schema['required']),{'project_id','fingerprint','judgments','reviewer','request_id'})
        self.assertEqual(schema['properties']['judgments']['items']['required'],['id','sha256','assessment'])

    def test_legacy_internal_review_action_cannot_spend_for_host_chat_task(self):
        from task_review import run_agent_review
        with patch('configured_production.configuration',side_effect=AssertionError('no API config')):
            with self.assertRaisesRegex(ValueError,'宿主聊天'):run_agent_review(self.app,self.pid)


if __name__=='__main__':unittest.main()
