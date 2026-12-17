from tests.research_fixture import sources as fixture_sources
import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from api_plugin import execution_route,configure_internal_api

class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.bridge=ProductionBridge(Path(self.tmp.name));self.addCleanup(self.bridge.close)
        self.app=_app(self.bridge);self.bridge.plugin_configure(True)
    def test_default_and_non_image_work_never_read_internal_configuration(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('No configuration read')):
            for kind in ('image','posters','web_ui','game_ui','novel','animation','models','vfx'):
                self.assertEqual(execution_route(self.app,kind,{})['backend'],'host_session')
            configure_internal_api(self.app,True)
            self.assertEqual(execution_route(self.app,'web_ui',{})['backend'],'host_session')
            self.assertEqual(execution_route(self.app,'models',{'requires_image_generation':False})['backend'],'host_session')
            self.assertEqual(execution_route(self.app,'image',{'execution_backend':'host_session'})['backend'],'host_session')
    def test_manual_selection_and_task_scoped_missing_image_capability(self):
        configure_internal_api(self.app,True)
        with patch('configured_production.readiness',return_value={'configured_ready':True}):
            self.assertEqual(execution_route(self.app,'image',{})['reason'],'manual_internal_api_selection')
        with patch('configured_production.readiness',return_value={'configured_ready':False}):
            self.assertEqual(execution_route(self.app,'image',{})['backend'],'host_session')
            forced=execution_route(self.app,'image',{'execution_backend':'configured_api'})
            self.assertEqual(forced['backend'],'configured_api')
        configure_internal_api(self.app,False)
        evidence=dict(capability='image_generation',status='unsupported',checked_tools=['actual-host-tool-inventory'],observation='Host tool inventory has no image generation or editing tool.')
        route=execution_route(self.app,'image',{'host_image_capability':evidence})
        self.assertEqual(route['backend'],'configured_api');self.assertEqual(route['authorization_scope'],'this_task_only')
        self.assertFalse(self.bridge.plugin_status()['use_internal_api'])
        self.assertEqual(execution_route(self.app,'image',{})['backend'],'host_session')
    def test_unknown_or_timeout_never_routes_to_api(self):
        for state in ('supported','unknown','unavailable'):
            route=execution_route(self.app,'image',dict(host_image_capability=dict(capability='image_generation',status=state,checked_tools=[],observation='Known timeout or account issue is not capability absence.')))
            self.assertEqual(route['backend'],'host_session')
        self.assertEqual(execution_route(self.app,'image',{'execution_backend':'configured_api'})['backend'],'host_session')
    def test_code_only_ui_step_does_not_require_image_prompt_or_api(self):
        import time
        from workflow_context import prepare,search,design
        from external_steps import operate
        requirement='实现可以点击的网页原型，不生成图片'
        c=prepare(self.app,requirement,'web_ui');search(self.app,c['id'],'本地代码工作无需联网',fixture_sources(),status='completed');design(self.app,c['id'],dict(intent='原生组件与代码实现',choices=[],preserve=[],avoid=['生图']))
        with patch('api_plugin.show_task',return_value={'fixture':True}),patch('api_settings.load_api_settings',side_effect=AssertionError('No API')):
            created=self.bridge.plugin_create(requirement=requirement,kind='web_ui',request_id='code-ui',settings=dict(workflow_context_id=c['id']))
            pid=created['project_id'];operate(self.bridge.store,pid,'create','code',capabilities=['code_implementation'])
            claim=operate(self.bridge.store,pid,'claim','code',owner='agent',scene_id='code',session_id='code')
            progress=operate(self.bridge.store,pid,'progress','code',claim_token=claim['claim_token'],sequence=1,event=dict(phase='executing',scene_id='code',session_id='code',observed_at=time.time()))
        self.assertEqual(progress['status'],'running');self.assertNotIn('prompt_execution',progress)
    def test_continue_host_project_without_design_assets_or_api(self):
        p=self.bridge.store.create('实现一个可以点击的UI原型')['id']
        self.bridge.store.change(p,lambda doc:doc.update(api_plugin=dict(route='host_session',kind='web_ui')))
        with patch('api_settings.load_api_settings',side_effect=AssertionError('No configuration read')):
            result=self.bridge.plugin_continue(project_id=p,request_id='original-host-continue')
        self.assertEqual(result['status'],'host_workflow_ready');self.assertEqual(result['internal_api_calls'],0)

if __name__=='__main__':unittest.main()
