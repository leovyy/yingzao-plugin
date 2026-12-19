import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from production_host_bridge import ProductionBridge,tools,panel_resources,read_panel_resource
from configured_mcp import _app

class NativeSettingsViewsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close)
    def test_native_settings_have_one_page_action_and_no_settings_app_resource(self):
        catalog=tools(plugin_mode=True);names=[r['name'] for r in catalog]
        self.assertEqual(len(names),len(set(names)))
        settings=self.bridge.plugin_settings_read()
        actions={r['tool'] for g in settings['layout'] for r in g['items'] if r['kind']=='tool'}
        self.assertEqual(actions,{'plugin_settings_open'})
        rows={r['name']:r for r in catalog}
        self.assertNotIn('resourceUri',rows['plugin_settings_open']['_meta']['ui'])
        self.assertEqual({r['uri'] for r in panel_resources()},{'ui://yingzao/production-panel.html'})
        with self.assertRaises(ValueError):read_panel_resource('ui://yingzao/settings-memory.html')

    def test_full_settings_action_opens_one_standard_browser_page(self):
        with patch('webbrowser.open',return_value=True) as browser,patch('api_settings.load_api_settings',side_effect=AssertionError('No secrets')):
            result=self.bridge.plugin_settings_open()
        self.assertTrue(result['browser_launch_accepted'])
        self.assertTrue(result['local_plugin_url'].endswith('/plugin.html#settings'))
        browser.assert_called_once_with(result['local_plugin_url'])
    def test_native_actions_never_open_browser_or_load_credentials(self):
        with patch('webbrowser.open',side_effect=AssertionError('No external windows')),patch('api_settings.load_api_settings',side_effect=AssertionError('No secrets')),patch('api_plugin.workbench',return_value={'url':'http://127.0.0.1:12345/'+'a'*32+'/workbench.html'}) as page:
            for pane in ('api','memory','aesthetics','storage','workflows'):
                result=getattr(self.bridge,'plugin_settings_'+pane)()
                self.assertEqual(result['pane'],pane);self.assertFalse(result['browser_launch_accepted']);self.assertEqual(result['model_calls'],0)
            self.assertEqual(page.call_args.kwargs,{'open_browser':False})
    def test_nonsecret_preferences_preserve_ciphertext_without_decryption(self):
        path=self.root/'api-settings.json';original=dict(version=1,settings=dict(IMAGE_ROBOT_BASE_URL='https://example.test/v1',OPENAI_IMAGE_MODEL='original'),credential='opaque-encrypted-fixture')
        path.write_text(json.dumps(original),encoding='utf-8')
        with patch('api_settings._crypt',side_effect=AssertionError('No decryption')),patch('api_settings.load_api_settings',side_effect=AssertionError('No credential load')):
            read=self.bridge.plugin_api_preferences()
            result=self.bridge.plugin_api_preferences('save',{'OPENAI_IMAGE_MODEL':'new-model'},read['revision'])
        self.assertTrue(result['saved']);self.assertFalse(result['secrets_loaded'])
        saved=json.loads(path.read_text());self.assertEqual(saved['credential'],original['credential'])
        self.assertEqual(saved['settings']['OPENAI_IMAGE_MODEL'],'new-model')
        self.assertNotIn('opaque-encrypted-fixture',json.dumps(result))
        self.assertFalse(self.bridge.plugin_status()['use_internal_api'])
    def test_secret_inputs_stale_revisions_and_rebound_credentials_rejected(self):
        path=self.root/'api-settings.json';path.write_text(json.dumps(dict(version=1,settings=dict(IMAGE_ROBOT_BASE_URL='https://example.test/v1'),credential='opaque')))
        before=path.read_bytes();revision=self.bridge.plugin_api_preferences()['revision']
        for values,rev in [({'OPENAI_API_KEY':'fixture'},revision),({'OPENAI_IMAGE_MODEL':'new'},'stale'),({'IMAGE_ROBOT_BASE_URL':'https://different.test/v1'},revision),({'IMAGE_ROBOT_ALLOW_RELAY':'invalid'},revision)]:
            with self.assertRaises(ValueError):self.bridge.plugin_api_preferences('save',values,rev)
            self.assertEqual(path.read_bytes(),before)
    def test_retired_desktop_settings_are_unavailable(self):
        before=self.bridge.plugin_settings_read()['values']
        # 即使旧客户端发送指令，也不创建角色进程。
        self.assertFalse(hasattr(self.bridge,'plugin_settings_reset_desktop'))
        with self.assertRaises(ValueError):self.bridge.plugin_settings_update({'desktop_visible':True})
        after=self.bridge.plugin_settings_read()['values'];self.assertEqual(before,after)

if __name__=='__main__':unittest.main()
