import io,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from plugin_aesthetics import operate,upload
from aesthetic_library import get,database,_save,preference_options
from bundled_preferences import operate as bundle_operate,rows as bundle_rows

class LibraryPreferenceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
 def image(self,n):
  out=io.BytesIO();Image.new('RGB',(16,16),(n,23,47)).save(out,'PNG');return out.getvalue()
 def test_entire_library_ignores_search_page_but_preserves_analysis_and_private_scope(self):
  cases=[upload(self.app,self.image(n),str(n)+'.png')['case'] for n in range(26)]
  for case in cases:
   case['analysis']=dict(preference_hypotheses=[dict(text='visible feature',status='unconfirmed')])
   with database(self.root) as db:_save(db,case)
  private=self.bridge.store.create('private')['id'];secret=upload(self.app,self.image(80),'private.png',project_id=private)['case']
  with patch('aesthetic_catalog.entries',return_value=[]):
   for choice in ('liked','disliked'):
    result=operate(self.app,action='all_library',choice=choice,source_id='explicit-'+choice,query='no match',offset=24,limit=1)
    self.assertEqual(result['local_cases'],26);self.assertEqual(result['model_calls'],0)
    self.assertEqual((result['affected_cases'],result['affected_details']),(26,26))
    for case in cases:
     row=get(self.root,case['id']);self.assertEqual(row['user_preference']['value'],'unknown');self.assertTrue(all(o['choice']==choice for o in preference_options(row)));self.assertEqual(row['analysis'],case['analysis']);self.assertEqual(row['sha256'],case['sha256'])
  self.assertEqual(get(self.root,secret['id'],private)['user_preference']['value'],'unknown')
 def test_package_choices_only_local_and_hidden_cases_stay_hidden(self):
  entries=[dict(kind='aesthetic',record_id=c*64,value=dict(name=c,collection='bundle',analysis=dict(preference_hypotheses=[dict(text='visible package detail')]),media=[dict(kind='image',sha256=c*64)])) for c in ('a','b')]
  with patch('aesthetic_catalog.entries',return_value=entries):
   bundle_operate(self.app,'delete','bundle:'+'b'*64,expected_revision=0)
   result=operate(self.app,action='all_library',choice='liked',source_id='explicit-all')
   self.assertEqual(result['bundled_cases'],1)
   self.assertEqual((result['affected_cases'],result['affected_details']),(1,1))
   rows=bundle_rows(self.root,include_hidden=True)
   self.assertEqual(preference_options(rows[0])[0]['choice'],'liked');self.assertTrue(rows[1]['hidden']);self.assertEqual(rows[1]['user_preference']['value'],'unknown')
   self.assertNotIn('preference_choices',entries[0]['value'])
   detail=operate(self.app,action='detail',ident=rows[0]['id'])['case']
   option=detail['preference_options'][0]
   updated=operate(self.app,action='feature_choice',ident=rows[0]['id'],option_id=option['id'],choice='disliked',expected_choice='liked')['case']
   self.assertEqual(updated['preference_options'][0]['choice'],'disliked')
 def test_bulk_receipt_counts_only_visible_cases_with_details(self):
  local=upload(self.app,self.image(7),'local.png')['case']
  pending=upload(self.app,self.image(8),'pending.png')['case']
  analysis=dict(preference_hypotheses=[dict(text='visible detail')])
  local['analysis']=analysis
  with database(self.root) as db:_save(db,local)
  entries=[dict(kind='aesthetic',record_id=c*64,value=dict(name=c,collection='bundle',
      analysis=analysis,match_hashes=[digest],media=[dict(kind='image',sha256=digest)]))
      for c,digest in (('a',local['sha256']),('b','b'*64))]
  with patch('aesthetic_catalog.entries',return_value=entries):
   result=operate(self.app,action='all_library',choice='liked',source_id='explicit-all')
   self.assertEqual((result['local_cases'],result['bundled_cases']),(2,2))
   self.assertEqual((result['affected_cases'],result['affected_details']),(2,2))
   self.assertFalse(get(self.root,pending['id']).get('preference_choices'))
 def test_batch_needs_explicit_source_and_valid_choice(self):
  for args in (dict(choice='liked'),dict(choice='unknown',source_id='click')):
   with self.assertRaises(ValueError):operate(self.app,action='all_library',**args)
