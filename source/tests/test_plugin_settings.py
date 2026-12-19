"""Plugin HTTP settings contracts; providers are isolated, never real calls."""
import io,json,tempfile,unittest
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from PIL import Image
from configured_mcp import _app
from production_host_bridge import ProductionBridge
from workbench_server import WorkbenchServer
from robot import configured_config
from errors import ProviderError

class PluginSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.bridge=ProductionBridge(Path(self.temp.name));self.addCleanup(self.bridge.close)
        self.server=WorkbenchServer(self.bridge.data_root,core=_app(self.bridge),background_services=False,plugin_mode=True).start();self.addCleanup(self.server.close)
        self.values=dict(OPENAI_API_KEY='fixture-main-secret',IMAGE_ROBOT_BASE_URL='https://image.example/v1',IMAGE_ROBOT_ALLOW_RELAY='1',OPENAI_IMAGE_MODEL='fixture-image',OPENAI_TEXT_MODEL='fixture-text',OPENAI_VISION_MODEL='fixture-vision')
    def post(self,path,body,origin=None):
        return urlopen(Request(self.server.url+path,data=json.dumps(body).encode(),headers={'Origin':origin or self.server.origin,'Content-Type':'application/json'}),timeout=5)
    def config(self):return patch('configured_production.configuration',return_value=(self.values,configured_config(self.values)))
    def test_local_plugin_settings_share_native_image_limit(self):
        with urlopen(self.server.url+'api/plugin/settings',timeout=5) as response:
            self.assertEqual(json.load(response)['image_concurrency']['selection'],0)
        with self.post('api/plugin/settings',{'set':{'image_concurrency':2}}) as response:
            self.assertEqual(json.load(response)['values']['image_concurrency'],2)
        self.assertEqual(self.bridge.plugin_status()['image_concurrency']['effective'],2)

    def test_workflow_repository_and_canvas_scripts_are_reachable_without_credentials(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('No secrets')):
            with urlopen(self.server.url+'api/plugin/workflows',timeout=5) as response:catalog=json.load(response)
            self.assertEqual(catalog['counts']['units'],29);self.assertFalse(catalog['credentials_loaded'])
            with urlopen(self.server.url+'workbench.html',timeout=5) as response:html=response.read().decode()
            # 主工作区与两个工具面板常驻，旧节点图与双层候选栏不再下发。
            self.assertIn('<section id="gy"',html)
            self.assertIn('id="studio-log"',html)
            self.assertIn('id="studio-editor"',html)
            self.assertNotIn('id="gs-shelf"',html)
            self.assertNotIn('workflow-graph.js',html)
            self.assertNotIn('<section id="workflow-panel"',html)
            self.assertNotIn('id="workflow-graph-viewport"',html)
            self.assertIn('id="manual-canvas-dialog"',html)
            for asset in ('genesis-gallery.js','composition-canvas.js','manual-canvas.js'):
                with urlopen(self.server.url+asset,timeout=5) as response:self.assertIn(b"'use strict'",response.read())
            with urlopen(self.server.url+'workbench-shell.css',timeout=5) as response:
                self.assertIn(b'.workflow-primary',response.read())
    def test_readonly_catalog_accessible_from_plugin_uses_saved_key_and_never_generates(self):
        with self.config(),patch('provider_features.list_models',return_value=['fixture-image','fixture-text']) as read,patch('robot.Provider.call') as call,patch('robot.Provider.image') as image:
            with self.post('api/model-settings/catalog',dict(target='image')) as response:row=json.load(response)
        self.assertTrue(row['ok']);self.assertEqual(row['model_calls'],0);self.assertEqual(row['base_url'],'https://image.example/v1')
        self.assertEqual({r['role']:r['listed'] for r in row['selected']},{'image':True,'text':True,'vision':False})
        self.assertTrue(all(r['capability']=='unverified' for r in row['selected']))
        read.assert_called_once();self.assertEqual(read.call_args.kwargs['api_key'],'fixture-main-secret');call.assert_not_called();image.assert_not_called()
        self.assertNotIn('fixture-main-secret',json.dumps(row));self.assertEqual(self.bridge.store.list(),[])
    def test_independent_catalog_never_reuses_image_service_or_key(self):
        self.values.update(IMAGE_ROBOT_ASSISTANT_ENABLED='1',IMAGE_ROBOT_ASSISTANT_BASE_URL='https://text.example/v1',IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY='1',OPENAI_ASSISTANT_API_KEY='fixture-other-secret')
        with self.config(),patch('provider_features.list_models',return_value=['fixture-text']) as read:
            with self.post('api/model-settings/catalog',dict(target='assistant')) as response:row=json.load(response)
        self.assertEqual(row['base_url'],'https://text.example/v1');self.assertEqual(read.call_args.kwargs['api_key'],'fixture-other-secret')
        self.assertEqual({r['role'] for r in row['selected']},{'text','vision'})
        self.values.pop('OPENAI_ASSISTANT_API_KEY')
        with self.config(),patch('provider_features.list_models') as read:
            with self.post('api/model-settings/catalog',dict(target='assistant')) as response:row=json.load(response)
        self.assertFalse(row['ok']);read.assert_not_called()
    def test_catalog_reports_structured_failure_and_empty_catalog_without_claiming_capability(self):
        for status in (401,403,404,429):
            with self.subTest(status=status),self.config(),patch('provider_features.list_models',side_effect=ProviderError('安全错误','permission','models',status,'rejected','request-fixture')) as read:
                with self.post('api/model-settings/catalog',dict(target='image')) as response:row=json.load(response)
                self.assertFalse(row['ok']);self.assertEqual(row['error']['http_status'],status);self.assertEqual(row['error']['request_id'],'request-fixture');read.assert_called_once()
        with self.config(),patch('provider_features.list_models',return_value=[]):
            with self.post('api/model-settings/catalog',dict(target='image')) as response:row=json.load(response)
        self.assertTrue(row['ok']);self.assertEqual(row['models'],[])
    def test_origin_unknown_payload_and_parallel_checks_rejected_without_sending(self):
        with patch('provider_features.list_models') as read,patch('configured_production.check_settings') as check:
            for body,origin,status in [(dict(target='image'),'https://invalid.example',403),(dict(target='image',OPENAI_API_KEY='fixture'),None,400),(dict(target='other'),None,400)]:
                with self.assertRaises(HTTPError) as caught:self.post('api/model-settings/catalog',body,origin)
                self.assertEqual(caught.exception.code,status)
            self.server.model_check_lock.acquire()
            try:
                with self.assertRaises(HTTPError) as caught:self.post('api/model-settings/catalog',dict(target='image'))
                self.assertEqual(caught.exception.code,409)
            finally:self.server.model_check_lock.release()
            read.assert_not_called();check.assert_not_called()
    def test_paid_check_requires_confirmation_and_only_executes_selected_role(self):
        with patch('configured_production.check_settings') as check:
            for body in ({},dict(confirm_paid=False,roles=['image']),dict(confirm_paid=True,roles=['other'],request_id='a'*32),dict(confirm_paid=True,roles='image',request_id='a'*32),dict(confirm_paid=True,roles=['image','image'],request_id='a'*32)):
                with self.assertRaises(HTTPError) as error:self.post('api/model-settings/check',body)
                self.assertEqual(error.exception.code,400)
            check.assert_not_called()
        png=io.BytesIO();Image.new('RGB',(32,32),'blue').save(png,'PNG')
        with self.config(),patch('robot.Provider.call') as call,patch('robot.Provider.image',return_value=(png.getvalue(),{})) as image:
            with self.post('api/model-settings/check',dict(confirm_paid=True,roles=['image'],request_id='a'*32)) as response:row=json.load(response)
            with self.post('api/model-settings/check',dict(confirm_paid=True,roles=['image'],request_id='a'*32)) as response:again=json.load(response)
        self.assertEqual([(r['role'],r['status']) for r in row['results']],[('image','passed')]);call.assert_not_called();image.assert_called_once()
        self.assertFalse(row['automatic_retry']);self.assertTrue(again['reused']);self.assertEqual(self.bridge.store.list(),[])
        self.assertNotIn('fixture-main-secret',json.dumps(row))
    def test_unknown_paid_test_is_durable_and_never_replayed(self):
        with self.config(),patch('robot.Provider.image',side_effect=TimeoutError('fixture-main-secret')) as image:
            for _ in range(2):
                with self.post('api/model-settings/check',dict(confirm_paid=True,roles=['image'],request_id='b'*32)) as response:row=json.load(response)
        image.assert_called_once();self.assertEqual(row['status'],'unknown');self.assertTrue(row['reused'])
        self.assertEqual(row['results'][0]['error']['code'],'timeout');self.assertNotIn('fixture-main-secret',json.dumps(row))
    def test_memory_list_is_local_and_removed_sync_operation_is_rejected(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no API settings')),patch('robot.Provider.call',side_effect=AssertionError('no models')):
            with self.post('api/plugin/memory',dict(action='list')) as response:row=json.load(response)
            with self.assertRaises(HTTPError) as error:self.post('api/plugin/memory',dict(action='sync_status'))
        self.assertEqual(row['storage'],'existing_local_databases');self.assertEqual(error.exception.code,400)
