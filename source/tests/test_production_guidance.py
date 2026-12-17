import hashlib,json,tempfile,unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from production_host_bridge import ProductionBridge,tools
from configured_mcp import _app
from workflow_context import prepare,read,guide,consume,search
import production_guidance as content

class ProductionGuidanceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.bridge=ProductionBridge(Path(self.tmp.name));self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
 def make(self,kind='models'):return prepare(self.app,'按参考制作可编辑角色并验证动作',kind)
 def test_model_prepare_progressive_and_image_unchanged(self):
  row=self.make();bound=row['production_guide']
  self.assertIn('参考',bound['initial']['instructions']);self.assertNotIn('instructions',bound['stages'][1])
  self.assertFalse(bound['quality_improvement_measured']);self.assertNotIn('production_guide',self.make('image'))
 def test_vfx_excludes_character_topology_and_guide_has_pinned_sources(self):
  row=self.make('vfx');result=guide(self.app,row['id'],'vfx')
  self.assertTrue(all('904f095d8f36a6e72adaebb08d07f884a074743d' in s for s in result['sources']))
  self.assertFalse(result['executed'])
  with self.assertRaises(ValueError):guide(self.app,row['id'],'rig')
 def test_tampered_resource_and_stale_catalog_are_rejected(self):
  row=self.make();value,sha=content.catalog()
  with patch.object(content,'catalog',return_value=(value,'changed')):
   with self.assertRaisesRegex(ValueError,'版本已变化'):guide(self.app,row['id'],'qa')
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'catalog.json').write_text(json.dumps({'schema':1,'stages':{'qa':{'file':'qa.md','sha256':'0'*64}}}));(root/'qa.md').write_text('tampered')
   with patch.object(content,'ROOT',root),self.assertRaisesRegex(ValueError,'指纹'):content.catalog()
 def test_guide_receipts_are_idempotent_and_search_preserves_them(self):
  row=self.make();guide(self.app,row['id'],'qa');guide(self.app,row['id'],'qa')
  result=search(self.app,row['id'],'query',[],status='no_results')
  self.assertEqual(len(result['guide_reads']),1);self.assertFalse(result['aesthetics']['applied'])
 def test_parallel_stage_reads_do_not_lose_receipts(self):
  row=self.make()
  with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(lambda name:guide(self.app,row['id'],name),['qa','uv','rig']))
  self.assertEqual({r['stage'] for r in read(self.app,row['id'])['guide_reads']},{'qa','uv','rig'})
 def test_bound_context_rejects_changed_requirement_and_other_consumer(self):
  row=self.make();pid=self.bridge.store.create(row['query'])['id'];consume(self.app,pid,row['id'],row['query'])
  self.assertEqual(guide(self.app,row['id'],'qa')['project_id'],pid)
  self.bridge.store.change(pid,lambda p:p.update(requirement='changed'))
  with self.assertRaisesRegex(ValueError,'需求已变化'):guide(self.app,row['id'],'qa')
  other=self.bridge.store.create(row['query'])['id']
  with self.assertRaises(ValueError):consume(self.app,other,row['id'],row['query'])
 def test_script_is_scoped_quoted_and_not_a_pass_or_fixed_weight_limit(self):
  row=self.make();value=guide(self.app,row['id'],collection='Owned "quoted" TEXTURE_RESOLUTION',texture_resolution=1024,audit=True)
  compile(value['code'],'audit','exec');self.assertIn('Owned \\"quoted\\" TEXTURE_RESOLUTION'.replace('\\\\','\\'),value['code'])
  self.assertEqual(value['sha256'],hashlib.sha256(value['code'].encode()).hexdigest());self.assertFalse(value['executed'])
  self.assertNotIn('max 4',value['code']);self.assertIn('visual_quality_accepted=False',value['code'])
  for name,res in [('',1024),('x\nimport os',1024),('Owned',True),('Owned',0)]:
   with self.assertRaises(ValueError):guide(self.app,row['id'],collection=name,texture_resolution=res,audit=True)
 def test_mcp_same_entry_actions_and_runtime_do_not_load_credentials(self):
  schema=next(r for r in tools(plugin_mode=True) if r['name']=='plugin_workflow')['inputSchema']
  self.assertTrue({'guide','audit_script'}<=set(schema['properties']['action']['enum']))
  with patch('api_settings.load_api_settings',side_effect=AssertionError('credentials must remain unread')):
   row=self.bridge.plugin_workflow(requirement='游戏模型',kind='models')
   self.assertEqual(self.bridge.plugin_workflow(action='guide',context_id=row['id'],stage='uv')['model_calls'],0)
 def test_new_reviews_have_critical_scope_criteria_old_tasks_keep_existing_criteria(self):
  from design_self_review import criteria,brief
  row=self.make();p=dict(requirement=row['query'],input_revision=1,api_plugin={'design_self_review':True},workflow_context=row,attachments=[{'id':'reference'}])
  names={n for n,_ in criteria(p)};self.assertTrue({'design_reference_match','design_evidence_scope'}<=names)
  self.assertIsNone(brief(p)['pass_policy']['fixed_iteration_limit']);self.assertFalse(brief(p)['pass_policy']['average_score_allowed'])
  p['workflow_context'].pop('production_guide');self.assertNotIn('design_reference_match',{n for n,_ in criteria(p)})
  self.assertFalse(brief(p)['rules']==[])
