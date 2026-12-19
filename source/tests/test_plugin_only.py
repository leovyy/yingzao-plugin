import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from production_host_bridge import ProductionBridge,tools
from configured_mcp import _app
from workbench_server import WorkbenchServer

class PluginOnlyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.bridge=ProductionBridge(Path(self.temp.name));self.addCleanup(self.bridge.close)

    def test_native_api_choice_returns_configuration_link_without_opening_a_window(self):
        with patch('configured_production.readiness',return_value={'configured_ready':False}),patch('api_plugin.workbench',return_value={'url':'local#api'}) as panel,patch('robot.Provider.image') as image:
            result=self.bridge.plugin_use_internal_api()
        self.assertEqual(result['status'],'configuration_required');self.assertFalse(result['dispatched'])
        panel.assert_called_once_with(self.bridge,settings=True,open_browser=False);image.assert_not_called()
        self.assertTrue(self.bridge.plugin_status()['use_internal_api']);self.assertFalse(self.bridge.plugin_status()['enabled']);self.assertEqual(self.bridge.store.list(),[])
        self.assertIn({'kind':'property','property':'use_internal_api'},self.bridge.plugin_settings_read()['layout'][1]['items'])
        self.assertEqual(next(t for t in tools(plugin_mode=True) if t['name']=='plugin_use_internal_api')['title'],'使用映造内部 API')

    def test_ready_button_never_opens_browser_or_sends_request(self):
        with patch('configured_production.readiness',return_value={'configured_ready':True}),patch('api_plugin.workbench') as panel,patch('robot.Provider.image') as image:
            result=self.bridge.plugin_use_internal_api()
        self.assertEqual(result['status'],'ready');panel.assert_not_called();image.assert_not_called()

    def test_local_button_returns_missing_configuration_without_model_call(self):
        server=WorkbenchServer(self.bridge.data_root,core=_app(self.bridge),background_services=False,plugin_mode=True).start();self.addCleanup(server.close)
        with patch('configured_production.readiness',return_value={'configured_ready':False}),patch('robot.Provider.image') as image:
            request=Request(server.url+'api/plugin/internal-api',data=b'{}',headers={'Origin':server.origin,'Content-Type':'application/json'})
            with urlopen(request,timeout=5) as response:result=json.load(response)
        self.assertFalse(result['configured_ready']);self.assertFalse(result['dispatched']);image.assert_not_called()

    def test_launcher_rejects_retired_desktop_and_mascot_modes(self):
        from launcher import main
        for args in ([],['--api-plugin-desktop','x'],['--detach'],['--plugin-mascot','x'],['--production-mcp']):self.assertEqual(main(args),2)
