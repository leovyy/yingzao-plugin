import unittest
from unittest.mock import patch
from tests import test_api_plugin_review_v2 as fixtures
from agent_design_review import state,submit
from model_workflow import approved

class AgentDesignReviewTests(unittest.TestCase):
 def setUp(self):
  self.f=fixtures.PluginReviewV2Tests();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.f.app.store.change(self.f.pid,lambda p:(p.update(creation_workflow=dict(kind='models')),p['api_plugin'].update(design_self_review=True),p['settings'].update(delivery='model3d')))
 def judgments(self,current):
  result=[]
  for item in current['items']:
   sources=[s for s in current['review_evidence']['sources'] if s['item_id']==item['id']]
   views=[dict(source_id=s['source_id'],sha256=s['sha256'],box=s['box'],readability='readable') for s in sources]
   result.append(dict(id=item['id'],sha256=item['sha256'],assessment=dict(criteria=[dict(criterion_id=c['criterion_id'],status='satisfied',evidence='夹具具体观察 '+c['requirement']) for c in item['criteria']]),observations=[dict(criterion_id=c['criterion_id'],finding='夹具实际设计观察 '+c['requirement'],views=views) for c in item['criteria']]))
  return result
 def test_intermediate_agent_review_continues_once_without_human_confirmation(self):
  current=state(self.f.bridge,self.f.pid);judgments=self.judgments(current)
  args=dict(project_id=self.f.pid,fingerprint=current['fingerprint'],judgments=judgments,reviewer=self.f.reviewer,request_id='r'*160)
  with patch('api_plugin.continue_task',return_value=dict(status='external_steps')) as continuation:
   result=submit(self.f.bridge,**args);again=submit(self.f.bridge,**args)
  self.assertEqual(result['outcome'],'satisfied');self.assertFalse(result['human_accepted']);self.assertTrue(again['idempotent']);continuation.assert_called_once()
  project=self.f.app.store.get(self.f.pid);asset=self.f.app.store.asset(project,self.f.aid)
  self.assertTrue(approved(project,asset));self.assertEqual(asset['model_approval']['reviewer']['kind'],'agent');self.assertFalse(asset['model_approval']['human_accepted'])
  self.f.app.store.change(self.f.pid,lambda p:p.update(input_revision=p['input_revision']+1))
  with patch('api_plugin.continue_task') as continuation:
   stale=submit(self.f.bridge,**args)
  self.assertEqual(stale['status'],'stale_review');self.assertTrue(stale['historical']);continuation.assert_not_called()
 def test_unbound_observation_cannot_unlock_or_continue(self):
  current=state(self.f.bridge,self.f.pid);judgments=self.judgments(current);judgments[0]['observations'][0]['views'][0]['sha256']='f'*64
  with patch('api_plugin.continue_task') as continuation:
   with self.assertRaises(ValueError):submit(self.f.bridge,self.f.pid,current['fingerprint'],judgments,self.f.reviewer,'forged')
  continuation.assert_not_called();project=self.f.app.store.get(self.f.pid);self.assertFalse(approved(project,self.f.app.store.asset(project,self.f.aid)))
