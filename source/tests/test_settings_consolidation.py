# 开源仓库的插件市场位于仓库根目录。
import tempfile,unittest
from pathlib import Path
from production_host_bridge import ProductionBridge,tools
from desktop_settings import read

class ConsolidatedSettingsTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.bridge=ProductionBridge(Path(self.temp.name));self.addCleanup(self.bridge.close)
 def test_native_controls_round_trip_without_internal_api(self):
  values={'use_internal_api':False,'desktop_auto_analyze':True,'desktop_analysis_backend':'codex_agent','desktop_size':210,'desktop_opacity':75,'desktop_locked':True}
  result=self.bridge.plugin_settings_update(values)['values']
  for key,value in values.items():self.assertEqual(result[key],value)
  self.assertEqual(read(self.bridge.data_root)['size'],210)
  self.assertFalse(self.bridge.plugin_status()['use_internal_api'])
 def test_shared_image_slots_and_auto_recommendation(self):
  from image_concurrency import reserve,update_slot
  from concurrent.futures import ThreadPoolExecutor
  store=self.bridge.store
  auto=self.bridge.plugin_status()['image_concurrency']
  self.assertEqual(0,auto['selection'])
  self.assertTrue(1<=auto['effective']==auto['recommended']<=8)
  self.bridge.plugin_settings_update({'image_concurrency':2})
  def acquire(i):
   with store.connect() as db:
    db.execute('BEGIN IMMEDIATE')
    return reserve(db,'project-'+str(i%2),str(i),100,1)
  with ThreadPoolExecutor(max_workers=5) as pool:
   winners=[i for i,v in enumerate(pool.map(acquire,range(5))) if v]
  self.assertEqual(len(winners),2)
  self.bridge.plugin_settings_update({'image_concurrency':1})
  self.assertFalse(acquire(5))
  for i in winners:
   with store.connect() as db:update_slot(db,'project-'+str(i%2),str(i))
  self.assertTrue(acquire(5))
  with self.assertRaises(ValueError):self.bridge.plugin_settings_update({'image_concurrency':True})
  self.bridge.plugin_settings_update({'image_concurrency':0})
  self.assertEqual(auto,self.bridge.plugin_settings_read()['image_concurrency'])
 def test_internal_and_host_images_share_slots_but_not_task_permits(self):
  import time
  from image_concurrency import internal_slot,reserve
  from workflow_admission import acquire,release
  from configured_mcp import _app
  from plugin_surface import _sidebar_snapshot
  app=_app(self.bridge)
  pid=app.store.create('internal fixture')['id']
  self.bridge.plugin_settings_update({'image_concurrency':1})
  with internal_slot(app.root,pid,lambda:None):
   for i in range(6):self.assertTrue(acquire(app,'task-'+str(i)))
   with app.store.connect() as db:
    db.execute('BEGIN IMMEDIATE')
    self.assertFalse(reserve(db,'host','image',time.time()+60,time.time()))
   self.assertEqual(_sidebar_snapshot(app,{})[1],dict(tasks=1,images=1))
  with app.store.connect() as db:
   db.execute('BEGIN IMMEDIATE')
   self.assertTrue(reserve(db,'host','image',time.time()+60,time.time()))
  for i in range(6):release(app,'task-'+str(i))
 def test_invalid_mixed_request_changes_neither_flag_nor_desktop(self):
  before=self.bridge.plugin_settings_read()['values']
  for values in ({'use_internal_api':False,'desktop_size':20},{'use_internal_api':False,'desktop_locked':1},{'desktop_opacity':50,'desktop_analysis_backend':'unknown'},{'api_key':'not-accepted'}):
   with self.assertRaises(ValueError):self.bridge.plugin_settings_update(values)
   self.assertEqual(self.bridge.plugin_settings_read()['values'],before)
 def test_native_form_and_write_schema_expose_identical_safe_fields(self):
  actual=self.bridge.plugin_settings_read();schema=next(t for t in tools(plugin_mode=True) if t['name']=='plugin_settings_update')['inputSchema']['properties']['set']['properties']
  self.assertEqual(actual['schema']['properties'],schema)
  self.assertEqual(set(actual['values']),set(schema));self.assertIn('api_image_stream',schema)
  self.assertFalse(any('key' in k or 'secret' in k for k in schema))
  layout={item['property'] for group in actual['layout'] for item in group['items'] if item['kind']=='property'}
  self.assertEqual(layout,set(schema))

 def test_bootstrap_advertises_production_schemas_before_runtime_download(self):
  import json
  source=Path(__file__).resolve().parents[1];root=source.parent
  public=root
  catalog=json.loads((public/'plugins/yingzao/tool-catalog.json').read_text(encoding='utf-8'))
  self.assertEqual(catalog['schema'],1);self.assertEqual(catalog['tools'],tools(plugin_mode=True))

 def test_fresh_install_defaults_api_off_and_enable_does_not_grant_api(self):
  from unittest.mock import patch
  with patch('api_settings.load_api_settings',side_effect=AssertionError('must not read credentials')),patch('configured_mcp.start') as dispatch:
   self.assertFalse(self.bridge.plugin_status()['use_internal_api'])
   self.bridge.plugin_configure(True)
   state=self.bridge.plugin_settings_read()['values'];self.assertTrue(state['enabled']);self.assertFalse(state['use_internal_api'])
   with patch('api_plugin.show_task',return_value={'display_status':'fixture_not_displayed'}):
    result=self.bridge.plugin_create(requirement='new image',request_id='no-opt-in')
   self.assertEqual(result['status'],'host_workflow_ready');self.assertFalse(result['credentials_loaded'])
   dispatch.assert_not_called()
 def test_explicit_api_choice_survives_new_connections_and_initialization(self):
  from api_plugin import initialize
  from configured_mcp import _app
  self.bridge.plugin_settings_update({'use_internal_api':True});initialize(_app(self.bridge))
  self.assertTrue(self.bridge.plugin_status()['use_internal_api'])
  self.bridge.plugin_settings_update({'use_internal_api':False});initialize(_app(self.bridge))
  self.assertFalse(self.bridge.plugin_status()['use_internal_api'])
