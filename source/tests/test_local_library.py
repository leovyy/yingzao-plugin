import base64,hashlib,io,json,tempfile,unittest,zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from plugin_aesthetics import upload,operate
from companion_memory import remember,recall
from local_library import distill,memory_view
from aesthetic_library import FIELDS,database,_save,guidance

class LocalLibraryTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
  self.app=SimpleNamespace(root=self.root,store=SimpleNamespace(get=lambda pid:dict(id=pid),list=lambda:[]))
 def bundle(self):
  import aesthetic_catalog
  directory=self.root/'package/SharedAesthetics';directory.mkdir(parents=True);(directory/'media').mkdir()
  stream=io.BytesIO();Image.new('RGB',(32,32),'blue').save(stream,'PNG');data=stream.getvalue();sha=hashlib.sha256(data).hexdigest()
  (directory/'media'/(sha+'.png')).write_bytes(data)
  value=dict(id='a'*32,name='蓝色金属',collection='包体',revision=1,feedback=[],analysis=dict(observations={k:'蓝色金属' for k in FIELDS},tags=['蓝色'],applications=['按钮']),media=[dict(name='blue.png',sha256=sha,bytes=len(data),kind='image')])
  key=aesthetic_catalog.record_key('aesthetic',value['id']);catalog=dict(schema=1,entries=[dict(kind='aesthetic',record_id=key,value=value)])
  (directory/'catalog.json').write_text(json.dumps(catalog),encoding='utf-8');self.addCleanup(aesthetic_catalog._records.cache_clear)
  return directory,key,data
 def test_package_and_local_union_personal_hide_and_dislike_never_change_package(self):
  directory,key,data=self.bundle();original=(directory/'catalog.json').read_bytes()
  with patch('aesthetic_catalog.folder',return_value=directory),patch('urllib.request.urlopen',side_effect=AssertionError('No cloud')):
   local=upload(self.app,data,'我的图.png')['case'];self.assertEqual(local['user_preference']['value'],'unknown')
   both=operate(self.app);self.assertEqual({r['library_source'] for r in both['cases']},{'local','bundled'})
   self.assertIn('蓝色金属',guidance(self.root,'蓝色'))
   disliked=operate(self.app,'dislike',ident='bundle:'+key,expected_revision=0,source_id='user-click')['case']
   self.assertEqual(disliked['revision'],1);self.assertEqual(guidance(self.root,'蓝色'),'')
   operate(self.app,'delete',ident='bundle:'+key,expected_revision=1)
   self.assertEqual(operate(self.app)['total'],1)
  self.assertEqual((directory/'catalog.json').read_bytes(),original)
 def test_local_memory_ignores_old_cloud_cache_and_readable_view_tracks_forget(self):
  remember(self.root,'不能裁切透明边缘',source_message_id='explicit-1',ident='first')
  import sqlite3
  from contextlib import closing
  with closing(sqlite3.connect(self.root/'memory/team-cache.sqlite3')) as db,db:db.execute('CREATE TABLE entries(document TEXT)');db.execute('INSERT INTO entries VALUES(?)',(json.dumps({'text':'别人的秘密'}),))
  with patch('urllib.request.urlopen',side_effect=AssertionError('No cloud')):
   view=memory_view(self.root);self.assertIn('不能裁切',Path(view['file']).read_text(encoding='utf-8'))
   self.assertEqual(len(recall(self.root,'透明')),1);self.assertEqual(recall(self.root,'别人的秘密'),[])
   from companion_memory import forget
   forget(self.root,'first',expected_revision=1);memory_view(self.root)
   self.assertNotIn('不能裁切',Path(view['file']).read_text(encoding='utf-8'))
 def test_distillation_preserves_negation_dedup_source_and_does_not_autosave(self):
  result=distill('不得裁切透明边缘；保留原尺寸。不得裁切透明边缘','user-source')
  self.assertEqual([r['text'] for r in result['candidates']],['不得裁切透明边缘','保留原尺寸'])
  self.assertEqual(result['stored'],0);self.assertFalse((self.root/'memory/memory.sqlite3').exists())
 def test_retrieval_and_planned_choice_do_not_claim_actual_application(self):
  from production_host_bridge import ProductionBridge
  from configured_mcp import _app
  from workflow_context import prepare,design,search
  from tests.research_fixture import sources as fixture_sources
  directory,key,data=self.bundle();bridge=ProductionBridge(self.root);self.addCleanup(bridge.close)
  with patch('aesthetic_catalog.folder',return_value=directory):
   fresh=prepare(_app(bridge),'蓝色金属','image')
   self.assertFalse(fresh['aesthetics']['records'])
   self.assertFalse(fresh['aesthetics']['audit']['aesthetics_checked'])
   prepared=prepare(_app(bridge),'蓝色金属','image',use_library=True);reference=prepared['aesthetics']['records'][0]
   from reference_grounding import read_reference,bind
   proof=read_reference(_app(bridge),prepared['id'],dict(case_id=reference['case_id'],role='style',purpose='只参考蓝色金属'))['reference']
   bind(_app(bridge),prepared['id'],dict(reference_id=proof['id'],inspection_sha256=proof['inspection_sha256'],anchors=[dict(id='blue',description='局部蓝色金属',box=[0,0,1,1],priority='soft',acceptance='实际产物局部用蓝色金属，保留原主体')]))
   search(_app(bridge),prepared['id'],'Synthetic blue metal reference',fixture_sources())
   selected=design(_app(bridge),prepared['id'],dict(intent='采用局部蓝色材质',choices=[dict(source=reference['source'],case_id=reference['case_id'],feature='蓝色金属',use=True,reason='适合当前按钮')],preserve=['原尺寸'],avoid=['照搬原主体']))
   self.assertTrue(selected['aesthetics']['planned']);self.assertFalse(selected['aesthetics']['applied'])
 def test_removed_cloud_runtime_has_no_modules_routes_or_timers(self):
  source=Path(__file__).resolve().parents[1]
  for name in ('cloud_sync.py','plugin_memory_sync.py','team_library.py','team-cloud.json'):self.assertFalse((source/name).exists())
  for name in ('workbench_server.py','workbench_core.py','production_panel_frontend/plugin-entry.js'):
   text=(source/name).read_text(encoding='utf-8');self.assertNotIn('from team_library',text);self.assertNotIn('plugin_memory_sync',text);self.assertNotIn('api/cloud-sync',text)

class UpdateIntegrityTests(unittest.TestCase):
 def test_atomic_install_failure_and_rollback_preserve_personal_files(self):
  from plugin_updater import install,rollback,read
  def asset(ver,content):
   buffer=io.BytesIO()
   row=dict(file='runtime/Yingzao.exe',bytes=len(content),sha256=hashlib.sha256(content).hexdigest())
   # Signed bundle lists can grow past the limit reserved for small local state files.
   manifest=json.dumps(dict(schema=1,files=[row]),indent=2)+' '*(256*1024)
   with zipfile.ZipFile(buffer,'w') as z:z.writestr(row['file'],content);z.writestr('BUNDLE_RESULT.json',manifest)
   data=buffer.getvalue();return dict(version=ver,bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),url='fixture'),data
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/'data').mkdir();sentinel=root/'data/personal-library';sentinel.write_bytes(b'private original')
   first,data=asset('0.6.0',b'FAKE EXE 1');install(root,first,fetcher=lambda *_:data,self_check=False)
   second,data2=asset('0.6.1',b'FAKE EXE 2')
   with self.assertRaises(ValueError):install(root,second,fetcher=lambda *_:data,self_check=False)
   self.assertEqual(read(root/'current.json')['version'],'0.6.0')
   install(root,second,fetcher=lambda *_:data2,self_check=False);self.assertEqual(read(root/'current.json')['version'],'0.6.1')
   with self.assertRaises(ValueError):install(root,first,fetcher=lambda *_:data,self_check=False)
   rollback(root);self.assertEqual(read(root/'current.json')['version'],'0.6.0');self.assertEqual(sentinel.read_bytes(),b'private original')
   install(root,second,fetcher=lambda *_:data2,self_check=False)
   self.assertEqual(read(root/'current.json')['version'],'0.6.1')
   self.assertFalse(list((root/'versions').glob('.staging-*')))
 def test_signature_tampering_and_source_binding(self):
  from cryptography.hazmat.primitives.asymmetric import rsa,padding
  from cryptography.hazmat.primitives import hashes,serialization
  from plugin_updater import verify_manifest,REPO
  key=rsa.generate_private_key(public_exponent=65537,key_size=2048);public=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
  value=dict(schema=1,repository=REPO,platform='windows-x64',version='0.6.0',bytes=10,sha256='a'*64,url='https://github.com/'+REPO+'/releases/download/plugin-v0.6.0/yingzao-plugin-0.6.0-windows-x64.zip')
  raw=json.dumps(value).encode();signature=base64.b64encode(key.sign(raw,padding.PKCS1v15(),hashes.SHA256()))
  self.assertEqual(verify_manifest(raw,signature,public)['version'],'0.6.0')
  with self.assertRaises(ValueError):verify_manifest(raw+b' ',signature,public)
 def test_traversal_and_case_collisions_rejected_before_extraction(self):
  from plugin_updater import unpack
  for names in (['../outside.txt'],['/outside.txt'],['A.txt','a.txt'],['CON.txt'],['x\\evil.txt']):
   with tempfile.TemporaryDirectory() as temp:
    root=Path(temp);archive=root/'bad.zip';out=root/'out';out.mkdir()
    with zipfile.ZipFile(archive,'w') as z:
     for name in names:
      info=zipfile.ZipInfo(name);info.filename=name;z.writestr(info,'bad')
    with self.assertRaises(ValueError):unpack(archive,out)
    self.assertEqual(list(out.iterdir()),[])
