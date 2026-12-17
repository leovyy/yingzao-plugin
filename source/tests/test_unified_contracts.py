import hashlib,io,json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_store import ProductionStore
from production_host_bridge import ProductionBridge,tools
from configured_mcp import _app
from external_steps import operate
from task_contracts import facts

class ExternalStepsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=ProductionStore(self.tmp.name);self.pid=self.store.create('模型制作')['id']
        self.create=lambda step='model':operate(self.store,self.pid,'create',step,capabilities=['model_import'])
        self.create()
    def claim(self,step='model',scene='owned-scene'):
        return operate(self.store,self.pid,'claim',step,owner='codex',scene_id=scene,session_id='session')
    def files(self):
        file=Path(self.tmp.name)/'preview.png';Image.new('RGBA',(12,12),'red').save(file)
        return [dict(path=str(file.resolve()),sha256=hashlib.sha256(file.read_bytes()).hexdigest(),format='preview')]
    def submit(self,claim,files):
        return operate(self.store,self.pid,'submit','model',claim_token=claim['claim_token'],files=files,tool_receipt=dict(application='Blender',version='fixture',implementation_sha256='a'*64,operation_id='model'))
    def test_claim_atomic_scene_single_writer_and_same_owner_resume(self):
        a=self.claim();self.assertEqual(self.claim()['claim_token'],a['claim_token'])
        self.create('other')
        with self.assertRaisesRegex(ValueError,'场景'):self.claim('other')
        with self.assertRaisesRegex(ValueError,'其他'):operate(self.store,self.pid,'claim','model',owner='other',scene_id='owned-scene',session_id='session')
    def test_progress_sequence_duplicate_gap_and_scene_binding(self):
        a=self.claim();event=dict(phase='executing',scene_id='owned-scene',session_id='session',observed_at=time.time())
        first=operate(self.store,self.pid,'progress','model',claim_token=a['claim_token'],sequence=1,event=event)
        again=operate(self.store,self.pid,'progress','model',claim_token=a['claim_token'],sequence=1,event=event)
        self.assertEqual(first['events'],again['events'])
        for sequence,e in [(1,dict(event,phase='saving')),(3,event),(2,dict(event,scene_id='unowned'))]:
            with self.assertRaises(ValueError):operate(self.store,self.pid,'progress','model',claim_token=a['claim_token'],sequence=sequence,event=e)
    def test_saved_file_can_be_resubmitted_with_same_id_but_not_changed(self):
        a=self.claim();files=self.files();row=self.submit(a,files);again=self.submit(a,files)
        self.assertEqual(row['candidate_id'],again['candidate_id']);self.assertTrue(Path(row['files'][0]['file']).is_file())
        self.assertNotIn('claim_token',row)
        Path(files[0]['path']).write_bytes(b'changed')
        with self.assertRaises(ValueError):self.submit(a,files)
    def test_stale_revision_and_expired_lease_never_dispatch_again(self):
        a=self.claim()
        with patch('external_steps.time.time',return_value=a['lease_until']+1):
            recovered=self.claim();self.assertEqual(recovered['status'],'needs_reconciliation')
            self.assertEqual(recovered['lease_until'],a['lease_until']);self.assertEqual(recovered['claim_token'],a['claim_token'])
            self.assertFalse(recovered['automatic_dispatch'])
        self.store.change(self.pid,lambda p:p.update(input_revision=p['input_revision']+1))
        with self.assertRaisesRegex(ValueError,'迟到'):self.submit(a,self.files())
    def test_review_is_candidate_bound_and_rejects_same_id_changes(self):
        a=self.claim();row=self.submit(a,self.files());review=dict(reviewer={'kind':'agent','name':'Codex'},criteria=[dict(status='not_satisfied',evidence='actual silhouette mismatch')])
        result=operate(self.store,self.pid,'review','model',candidate_id=row['candidate_id'],request_id='review',review=review)
        self.assertEqual(result['review']['outcome'],'not_satisfied')
        with self.assertRaises(ValueError):operate(self.store,self.pid,'review','model',candidate_id=row['candidate_id'],request_id='review',review=dict(review,criteria=[dict(status='satisfied',evidence='changed')]))

class UnifiedFactsTests(unittest.TestCase):
    def test_failed_agent_review_overrides_completed_job_without_relabeling_history(self):
        p=dict(id='a'*32,input_revision=4,requirement='skill',phase='completed',assets=[],task_review={'status':'agent_completed','outcome':'not_satisfied'},attachments=[],runs=[])
        result=facts(p,dict(status='completed',technical_status='satisfied',delivery={'revision':1}))
        self.assertEqual(result['status'],'review_failed');self.assertEqual(result['review']['outcome'],'not_satisfied')
        self.assertEqual(result['delivery']['status'],'unselected');self.assertEqual(result['legacy_job_delivery'],{'revision':1})
    def test_strict_black_band_rejects_rgb9_and_nonopaque_alpha(self):
        from pixel_contract import delivery_checks
        for color,expected in [((0,0,0,255),'satisfied'),((9,9,9,255),'not_satisfied'),((0,0,0,0),'not_satisfied')]:
            out=io.BytesIO();Image.new('RGBA',(8,8),color).save(out,'PNG')
            checks=delivery_checks(None,{},dict(pixel_checks={'black_boxes':[[0,0,8,8]]}),out.getvalue())
            self.assertEqual(checks[0]['status'],expected)

class WorkflowContextTests(unittest.TestCase):
    def test_search_evidence_is_bound_to_requirement_and_not_reusable_across_tasks(self):
        from workflow_context import prepare,search,consume
        with tempfile.TemporaryDirectory() as temp:
            bridge=ProductionBridge(Path(temp))
            try:
                app=_app(bridge);p=bridge.store.create('可爱机器人')
                # 仅明确要求检索时，来源必须真实绑定且不能跨任务复用。
                row=prepare(app,p['requirement'],'image',research='required');self.assertEqual(row['web_search']['status'],'required')
                row=search(app,row['id'],'robot design',[dict(url='https://example.com/reference',title='Reference',finding='round silhouette')])
                consume(app,p['id'],row['id'],p['requirement'])
                with self.assertRaises(ValueError):search(app,row['id'],'alter',[],status='no_results')
                other=bridge.store.create(p['requirement'])
                with self.assertRaises(ValueError):consume(app,other['id'],row['id'],p['requirement'])
                self.assertIn('plugin_workflow',{t['name'] for t in tools(plugin_mode=True)})
            finally:bridge.close()

class AestheticActionsTests(unittest.TestCase):
    def test_feed_like_dislike_and_revision_checked_delete_use_existing_store(self):
        from plugin_aesthetics import upload,operate as aesthetic
        with tempfile.TemporaryDirectory() as temp:
            bridge=ProductionBridge(Path(temp));app=_app(bridge)
            try:
                stream=io.BytesIO();Image.new('RGB',(24,24),'blue').save(stream,'PNG')
                item=upload(app,stream.getvalue(),'blue.png','测试')['case']
                liked=aesthetic(app,action='like',ident=item['id'],expected_revision=item['revision'],source_id='explicit-click')['case']
                disliked=aesthetic(app,action='dislike',ident=item['id'],expected_revision=liked['revision'],source_id='explicit-click-2')['case']
                self.assertEqual(disliked['user_preference']['value'],'disliked')
                with self.assertRaises(ValueError):aesthetic(app,action='delete',ident=item['id'],expected_revision=item['revision'])
                self.assertTrue(aesthetic(app,action='delete',ident=item['id'],expected_revision=disliked['revision'])['deleted'])
            finally:bridge.close()

class ApiControlSeparationTests(unittest.TestCase):
    def test_internal_api_is_independent_and_denies_new_calls_before_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge=ProductionBridge(Path(folder));app=_app(bridge)
            try:
                bridge.plugin_configure(True)
                bridge.plugin_settings_update({'use_internal_api':False})
                self.assertTrue(bridge.plugin_status()['enabled']);self.assertFalse(bridge.plugin_status()['use_internal_api'])
                from plugin_desktop import enabled,geometry
                self.assertTrue(enabled(Path(folder).resolve()));self.assertEqual(geometry(-20,30),'-20+30')
                with patch('api_settings.load_api_settings',side_effect=AssertionError('must not load credentials')),patch('configured_mcp.start') as start:
                    result=bridge.plugin_create(requirement='duck',request_id='off')
                self.assertEqual(result['status'],'host_workflow_ready');self.assertFalse(result['dispatched']);start.assert_not_called()
                bridge.plugin_configure(False);bridge.plugin_settings_update({'use_internal_api':True})
                self.assertFalse(bridge.plugin_status()['enabled']);self.assertTrue(bridge.plugin_status()['use_internal_api'])
                with app.connection() as db:
                    self.assertEqual(len(list(db.execute('PRAGMA table_info(api_plugin_state)'))),3)
                self.assertNotIn('skills',json.loads((Path(__file__).resolve().parents[1]/'plugins/yingzao/.codex-plugin/plugin.json').read_text(encoding='utf-8')))
            finally:bridge.close()
