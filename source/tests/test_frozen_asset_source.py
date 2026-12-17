import hashlib,tempfile,unittest
from unittest.mock import Mock
from production_store import ProductionStore
from production_engine import ProjectRunner
from frozen_asset_source import bind,verify,release
from robot import Robot


class FrozenAssetSourceTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.store=ProductionStore(self.temp.name);self.pid=self.store.create('字层不变，修改门剑')['id']
  p=self.store.add_asset(self.pid,dict(name='字层',prompt='剑开天门',kind='icon',size='256x256',transparent=True))
  self.aid=p['assets'][0]['id'];self.data=b'original-source';self.sha=hashlib.sha256(self.data).hexdigest()
  path=self.store.directory(self.pid)/'original.png';path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(self.data)
  def seed(p):
   a=p['assets'][0];a.update(current_version='saved',state='review');a['versions']=[dict(id='saved',file='original.png',sha256=self.sha,demo=False,stale=False)]
  self.store.change(self.pid,seed);bind(self.store,self.pid,self.aid,'saved',self.sha,reason='用户满意字形，后续只改门剑')
 def revise(self):
  p=self.store.get(self.pid)
  return self.store.update_input(self.pid,requirement='门剑金色实体材质，保留满意字源',title=p['title'],style=p['style'],settings=p['settings'])
 def test_revision_keeps_source_without_approval_or_new_version(self):
  p=self.revise();a=p['assets'][0]
  self.assertEqual(a['current_version'],'saved');self.assertEqual(a['state'],'review');self.assertEqual(len(a['versions']),1)
  self.assertFalse(a['locked']);self.assertNotIn('human_approval',a);self.assertEqual(verify(self.store,p,a)['sha256'],self.sha)
 def test_missing_or_tampered_source_never_revised_or_regenerated(self):
  (self.store.directory(self.pid)/'original.png').unlink()
  with self.assertRaisesRegex(ValueError,'缺失'):self.revise()
  self.assertEqual(self.store.get(self.pid)['input_revision'],1)
 def test_generator_cannot_rewrite_frozen_source(self):
  robot=Robot(self.store.root/'tasks',Mock());runner=ProjectRunner(self.store,robot)
  runner.guard=Mock(return_value=True)
  with self.assertRaisesRegex(ValueError,'解除冻结'):runner._generate(self.pid,asset=self.store.get(self.pid)['assets'][0])
  self.assertEqual(len(self.store.get(self.pid)['runs']),0)
 def test_edit_requires_explicit_release_and_retains_binding_history(self):
  a=self.store.get(self.pid)['assets'][0];spec={k:a[k] for k in ('name','kind','prompt','size','transparent')};spec['prompt']='新字形'
  with self.assertRaisesRegex(ValueError,'解除冻结'):self.store.edit_asset(self.pid,self.aid,spec,a['revision'])
  with self.assertRaisesRegex(ValueError,'已变化'):release(self.store,self.pid,self.aid,source_version='other',sha256=self.sha,reason='重新制作')
  release(self.store,self.pid,self.aid,source_version='saved',sha256=self.sha,reason='用户明确修改字形')
  a=self.store.get(self.pid)['assets'][0];self.assertNotIn('frozen_source',a);self.assertEqual(a['frozen_source_history'][0]['source_version'],'saved')
