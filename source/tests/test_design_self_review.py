import unittest
from tests import test_api_plugin_review_v2 as fixtures
from api_plugin_review import state,submit
from design_self_review import brief

class DesignSelfReviewTests(unittest.TestCase):
 def setUp(self):
  self.fixture=fixtures.PluginReviewV2Tests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
  self.f=self.fixture
  self.f.app.store.change(self.f.pid,lambda p:p['api_plugin'].update(design_self_review=True))
 def test_task_design_criteria_and_stale_retrieval_are_explicit(self):
  current=state(self.f.bridge,self.f.pid)
  origins={c['source'] for item in current['items'] for c in item['criteria']}
  self.assertTrue({'design_hierarchy','design_craft','design_intent'}.issubset(origins))
  self.assertFalse(current['review_evidence']['design_brief']['retrieval_valid'])
  self.assertFalse(current['human_accepted'])
 def test_craft_failure_has_targeted_plan_and_preserves_satisfied_criteria(self):
  args=self.f.args();j=args['judgments'][0]
  criterion=next(c for c in state(self.f.bridge,self.f.pid)['items'][0]['criteria'] if c['source']=='design_craft')
  next(c for c in j['assessment']['criteria'] if c['criterion_id']==criterion['criterion_id'])['status']='not_satisfied'
  row=next(r for r in j['observations'] if r['criterion_id']==criterion['criterion_id'])
  row['finding']='右上边缘存在一像素不透明脏边，需局部修整。';row['repair']=dict(defect='pixels',method='local_pixels',change='只修右上边缘alpha，保留主体和已确认文字。')
  result=submit(self.f.bridge,**args,request_id='design-self-review')
  self.assertEqual(result['outcome'],'not_satisfied');plan=result['repair_plan']
  self.assertEqual(plan['actions'][0]['method'],'local_pixels');self.assertTrue(plan['protected_criteria'])
  self.assertFalse(plan['actions'][0]['automatic_dispatch']);self.assertFalse(result['human_accepted'])
  import zipfile,json
  archive=self.f.app.file(result['archive_id'])
  with zipfile.ZipFile(archive) as z:
   self.assertFalse(any(name.endswith('.zip') or name.startswith('inspection/') for name in z.namelist()))
   manifest=json.loads(z.read('manifest.json'));self.assertEqual(manifest['outcome'],'not_satisfied')
  self.assertTrue((archive.parent/'审查证据/审查记录.json').is_file())
