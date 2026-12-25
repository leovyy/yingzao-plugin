from tests.research_fixture import sources as fixture_sources
"""Plugin routing tests use isolated stores and provider stubs, never real calls."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request,urlopen

from api_plugin import initialize,workbench
from configured_mcp import _app
from production_host_bridge import ProductionBridge,tools


class APIPluginTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close)
        import workflow_context
        from tests.research_fixture import researched_prepare
        self.original_prepare=workflow_context.prepare
        self.research_prepare=researched_prepare(self.original_prepare)
        prepared=patch('workflow_context.prepare',side_effect=self.research_prepare)
        prepared.start();self.addCleanup(prepared.stop)

    def enable(self):
        self.bridge.plugin_configure(True)
        self.bridge.plugin_settings_update({"use_internal_api":True})

    def test_off_and_controls_never_load_credentials(self):
        with patch('api_plugin.workbench') as panel,patch('api_settings.load_api_settings',side_effect=AssertionError('no keys')):
            self.assertFalse(self.bridge.plugin_status()['enabled'])
            self.assertEqual(self.bridge.plugin_create(requirement='猫',request_id='x')['status'],'disabled')
            self.enable()
            self.assertTrue(self.bridge.plugin_status()['enabled'])
            self.bridge.plugin_configure(False)
            panel.assert_not_called()
        self.assertEqual(self.bridge.store.list(),[])

    def test_status_reports_actual_store_without_reading_credentials(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no keys')):
            state=self.bridge.plugin_status()
        self.assertEqual(state['storage']['data_root'],str(self.root.resolve()))
        self.assertEqual(state['storage']['projects'],str(self.root.resolve()/'projects'))
        self.assertFalse(state['credentials_loaded'])

    def test_plugin_initialization_preserves_explicit_disable_across_connections(self):
        app=_app(self.bridge)
        initialize(app)
        self.assertTrue(self.bridge.plugin_status()['enabled'])
        self.bridge.plugin_configure(False)
        initialize(app)
        self.assertFalse(self.bridge.plugin_status()['enabled'])
        with self.assertRaises(ValueError):self.bridge.plugin_configure(1)

    def test_update_keeps_history_but_waits_for_a_live_execution_lease(self):
        import time
        from plugin_updater import _execution_active

        project = self.bridge.store.create('更新测试')
        pid = project['id']
        self.bridge.store.change(pid, lambda doc: doc.setdefault('external_steps', {}).update(
            old=dict(status='running', input_revision=doc['input_revision'], lease_until=time.time()-60)))
        self.bridge.store.acquire_execution(pid, 'update-fixture', 'configured_api')
        self.assertTrue(_execution_active(self.bridge.store))
        self.bridge.store.release_execution(pid, 'update-fixture', uncertain=True)
        self.assertFalse(_execution_active(self.bridge.store))
        self.assertEqual(self.bridge.store.execution_lease(pid)['status'], 'needs_reconciliation')
        self.assertEqual(self.bridge.store.get(pid)['external_steps']['old']['status'], 'running')

    @patch('api_plugin.workbench',return_value={'url':'http://127.0.0.1/fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    @patch('configured_production.request_design',return_value={'status':'started','job_id':'original'})
    def test_no_host_capabilities_needed_and_workbench_precedes_dispatch(self,dispatch,ready,panel):
        self.enable();events=[]
        panel.side_effect=lambda *a,**k:events.append('panel') or {'url':'fixture'}
        def start(app,args,job):
            self.assertEqual(events[0],'panel')
            project=app.store.get(args['project_id'])
            self.assertEqual(project['api_plugin']['reason'],'enabled_api_plugin')
            self.assertEqual(project['api_plugin']['review_surface'],'host_chat')
            self.assertEqual(project['review_policy'],'host_chat')
            self.assertFalse(project['settings']['review'])
            self.assertEqual(project['settings']['reworks'],0)
            events.append('dispatch')
            return dict(status='started',job_id=job)
        dispatch.side_effect=start
        a=self.bridge.plugin_create(requirement='一张猫图',request_id='one',kind='game_ui')
        self.assertIsNone(self.bridge.session_id)
        other=ProductionBridge(self.root);self.addCleanup(other.close)
        b=other.plugin_create(requirement='一张猫图',request_id='one',kind='game_ui')
        self.assertEqual(a['project_id'],b['project_id']);self.assertTrue(b['idempotent'])
        dispatch.assert_called_once()
        self.assertFalse(self.bridge.plugin_task(a['project_id'])['automatic_replay'])

    def test_plugin_registry_exposes_version_bound_chat_review(self):
        rows={r['name']:r for r in tools(plugin_mode=True)}
        for name in ('plugin_review_state','plugin_review'):
            self.assertIn(name,rows)
            self.assertTrue(callable(getattr(self.bridge,name)))
        self.assertEqual(set(rows['plugin_review']['inputSchema']['required']),
            {'project_id','fingerprint','judgments','reviewer','request_id'})

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':False,'message':'未配置'})
    def test_missing_api_does_not_open_empty_board_or_dispatch(self,ready,panel):
        self.enable()
        with patch('configured_production.request_design') as dispatch:
            result=self.bridge.plugin_create(requirement='一张猫',request_id='unconfigured',settings={'execution_backend':'configured_api'})
            self.assertEqual(result['status'],'configuration_required')
            self.assertIsNone(result['workbench']['url'])
            self.assertEqual(result['workbench']['display_status'],'no_task')
            # 配置缺失也只返回设置地址，自动任务不得唤起系统浏览器。
            panel.assert_called_once_with(self.bridge,settings=True,open_browser=False)
            self.assertEqual(self.bridge.store.list(),[]);dispatch.assert_not_called()

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    def test_unknown_dispatch_never_replays_or_switches(self,ready,panel):
        from configured_production import save_job
        self.enable()
        def fail(app,args,job):
            save_job(app,dict(id=job,project_id=args['project_id'],status='needs_reconciliation'))
            raise TimeoutError('unknown result')
        with patch('configured_production.request_design',side_effect=fail) as dispatch:
            a=self.bridge.plugin_create(requirement='一张猫',request_id='timeout',kind='game_ui')
            b=self.bridge.plugin_create(requirement='一张猫',request_id='timeout',kind='game_ui')
            self.assertEqual(a['status'],'needs_reconciliation')
            self.assertEqual(a['project_id'],b['project_id']);dispatch.assert_called_once()
        self.assertEqual(self.bridge.store.get(a['project_id'])['api_plugin']['route'],'configured_api')

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    @patch('configured_production.request_design',return_value={'status':'started'})
    def test_auto_routes_real_deliverables_and_does_not_bypass_approvals(self,dispatch,ready,panel):
        self.enable()
        for text,kind,delivery in [('制作一把3D剑模型','models','model3d'),('制作火球特效动画','vfx','vfx'),('一张森林插画','image','images')]:
            with self.subTest(kind=kind):
                result=self.bridge.plugin_create(requirement=text,request_id=kind)
                project=self.bridge.store.get(result['project_id'])
                self.assertEqual(project['settings']['delivery'],delivery)
                self.assertEqual(project['creation_workflow']['kind'],kind)
                if kind=='models':
                    with self.assertRaisesRegex(ValueError,'逐项设计图'):
                        self.bridge.plugin_continue(result['project_id'],'continue')

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    def test_unadapted_vfx_does_not_spend_on_substitute(self,panel):
        self.enable()
        with patch('configured_production.readiness') as ready:
            with self.assertRaisesRegex(ValueError,'适配器'):
                self.bridge.plugin_create(requirement='制作流体仿真',request_id='fluid',kind='vfx')
            ready.assert_not_called()

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    @patch('configured_production.request_design',return_value={'status':'started'})
    def test_reference_hash_and_alpha_are_bound_before_call(self,dispatch,ready,panel):
        from PIL import Image
        self.enable();path=self.root/'original.png'
        Image.new('RGBA',(16,16),(200,100,50,0)).save(path)
        ref=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),role='identity')
        result=self.bridge.plugin_create(requirement='保持角色',request_id='ref',kind='game_ui',reference_files=[ref])
        project=self.bridge.store.get(result['project_id'])
        self.assertEqual(project['plugin_reference_sources'],[ref])
        self.assertEqual(project['attachments'][0]['role'],'identity')
        with Image.open(self.bridge.store.file(project['id'],project['attachments'][0]['file'])) as image:
            self.assertEqual(image.getpixel((0,0)),(200,100,50,0))
        path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'指纹'):
            self.bridge.plugin_create(requirement='保持角色',request_id='ref',kind='game_ui',reference_files=[ref])
        dispatch.assert_called_once()

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    @patch('configured_production.request_design',return_value={'status':'started'})
    def test_independent_tasks_and_disable_does_not_destroy_existing(self,dispatch,ready,panel):
        self.enable()
        a=self.bridge.plugin_create(requirement='猫',request_id='a',kind='game_ui')
        b=self.bridge.plugin_create(requirement='狗',request_id='b',kind='game_ui')
        self.assertNotEqual(a['project_id'],b['project_id'])
        self.bridge.plugin_configure(False)
        c=self.bridge.plugin_create(requirement='鸟',request_id='c')
        self.assertEqual(c['status'],'disabled');self.assertEqual(dispatch.call_count,2)
        self.assertEqual(self.bridge.plugin_task(a['project_id'])['project']['requirement'],'猫')
        self.assertEqual(self.bridge.plugin_pause(b['project_id'])['status'],'pause_requested')

    def test_real_workbench_secure_toggle_heartbeat_and_no_background_sync(self):
        self.enable()
        with patch('webbrowser.open',return_value=False),patch('api_settings.load_api_settings',side_effect=AssertionError('no keys')):
            result=workbench(self.bridge,open_browser=False)
            self.assertFalse(result['browser_launch_accepted']);self.assertFalse(result['frontend_seen'])
            server=self.bridge._api_workbench;origin=server.origin;url=server.url
            self.assertFalse(hasattr(server,'shared_memory_thread'));self.assertFalse(hasattr(server,'plugin_memory_thread'))
            self.assertIn('内部 API',urlopen(url).read().decode())
            board=urlopen(url+'workbench.html').read().decode()
            self.assertIn('制作任务',board)
            self.assertNotIn('chat-composer',board)
            self.assertNotIn('id="concurrency"',board)
            def post(route,value,valid=True):
                return urlopen(Request(url+route,data=json.dumps(value).encode(),
                     headers={'Content-Type':'application/json','Origin':origin if valid else 'http://evil.invalid'}))
            post('api/plugin',{'enabled':False}).close()
            self.assertFalse(self.bridge.plugin_status()['enabled'])
            from urllib.error import HTTPError
            with self.assertRaises(HTTPError) as rejected:post('api/plugin',{'enabled':True},False)
            self.assertEqual(rejected.exception.headers.get('Connection'),'close')
            # Keep-alive clients must reconnect after an unread rejected body.
            import http.client
            connection=http.client.HTTPConnection('127.0.0.1',server.server.server_port)
            connection.request('POST','/'+server.token+'/api/plugin',body='{"enabled":true}',headers={'Origin':'http://evil.invalid','Content-Type':'application/json'})
            denied=connection.getresponse();self.assertEqual(denied.status,403);denied.read()
            connection.request('GET','/'+server.token+'/workbench.html')
            again=connection.getresponse();self.assertEqual(again.status,200);again.read();connection.close()
            post('api/plugin/presence',{'client_id':'a'*32}).close()
            self.assertTrue(workbench(self.bridge,open_browser=False)['frontend_seen'])
            self.assertEqual(url+'workbench.html',workbench(self.bridge,open_browser=False)['url'])
            pid=self.bridge.store.create('可切换的独立任务')['id']
            _app(self.bridge).select(project_id=pid)
            self.assertEqual(_app(self.bridge).active['project_id'],pid)
            self.assertEqual(json.loads((_app(self.bridge).root/'workbench-selection.json').read_text())['project_id'],pid)

    def test_opening_settings_or_an_unbound_board_never_opens_workbench(self):
        from api_plugin import open_plugin
        self.enable()
        with patch('webbrowser.open',return_value=True) as browser:
            missing=self.bridge.plugin_workbench()
            self.assertEqual(missing['display_status'],'no_task')
            browser.assert_not_called()
            settings=open_plugin(self.bridge)
            browser.assert_called_once_with(settings['local_plugin_url'])
            self.assertTrue(settings['local_plugin_url'].endswith('/plugin.html#settings'))
            layout=self.bridge.plugin_settings_read()['layout'][0]['items']
            self.assertNotIn('plugin_workbench',[r.get('tool') for r in layout])

    def test_embedded_api_button_can_open_fixed_local_settings_without_host_link(self):
        self.enable();self.bridge.supports_ui=True
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no keys')),patch('robot.Provider.call',side_effect=AssertionError('no model')),patch('webbrowser.open',return_value=True) as browser:
            result=self.bridge.plugin_workbench(settings=True)
            self.assertTrue(result['url'].endswith('/plugin.html#api'))
            self.assertTrue(result['browser_launch_accepted'])
            browser.assert_called_once_with(result['url'])
        with patch('webbrowser.open',return_value=False):
            result=self.bridge.plugin_workbench(settings=True)
            self.assertFalse(result['browser_launch_accepted'])
            self.assertTrue(result['url'].endswith('/plugin.html#api'))

    def test_new_task_opens_before_dispatch_and_reuses_a_visible_board(self):
        self.enable()
        observations=[]
        def dispatch(app,args,operation):
            pid=args['project_id']
            self.assertEqual(_app(self.bridge).active['project_id'],pid)
            observations.append(pid)
            return dict(status='started',job_id=operation)
        with patch('configured_production.readiness',return_value={'configured_ready':True}),patch('configured_production.request_design',side_effect=dispatch),patch('webbrowser.open',return_value=True) as browser:
            first=self.bridge.plugin_create(requirement='猫',request_id='first-real-task',kind='game_ui')
            browser.assert_not_called()
            self.assertTrue(first['workbench']['host_browser_handoff']['url'].endswith('workbench.html?project='+first['project_id']+'&follow=1'))
            server=self.bridge._api_workbench
            urlopen(Request(server.url+'api/plugin/presence',data=json.dumps({'client_id':'b'*32}).encode(),headers={'Content-Type':'application/json','Origin':server.origin})).close()
            second=self.bridge.plugin_create(requirement='狗',request_id='second-real-task',kind='game_ui')
            replay=self.bridge.plugin_create(requirement='狗',request_id='second-real-task',kind='game_ui')
            self.assertEqual(len(observations),2)
            self.assertEqual(_app(self.bridge).active['project_id'],second['project_id'])
            self.assertTrue(replay['idempotent'])
            self.assertEqual(browser.call_count,0)

    def test_plugin_surface_rejects_chat_and_host_actions_and_uses_shared_endpoint(self):
        self.enable()
        result=workbench(self.bridge,open_browser=False)
        server=self.bridge._api_workbench
        from urllib.error import HTTPError
        from plugin_runtime import discover
        self.assertEqual(discover(self.root)['url'],server.url)
        for path in ('api/state','api/host-setup','assistant-ui.js'):
            with self.assertRaises(HTTPError) as error:urlopen(server.url+path)
            self.assertEqual(error.exception.code,404)
        for path in ('api/chat/send','api/action'):
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(server.url+path,data=b'{}',headers={'Content-Type':'application/json','Origin':server.origin}))
            self.assertEqual(error.exception.code,404)
        other=ProductionBridge(self.root);self.addCleanup(other.close)
        self.assertEqual(workbench(other,open_browser=False)['url'],result['url'])
        self.assertFalse(hasattr(other,'_api_workbench'))
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no credentials in task polling')):
            state=json.loads(urlopen(server.url+'api/plugin/state').read())
        self.assertNotIn('chat_messages',state)
        self.assertNotIn('memories',state)
        self.assertIsNone(server.delivery_thread.ident)

    def test_native_settings_toggle_and_entrypoint_do_not_accept_secrets(self):
        self.enable()
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no decrypt')):
            state=self.bridge.plugin_settings_read()
            self.assertTrue(state['values']['enabled'])
            self.assertFalse(self.bridge.plugin_settings_update({'enabled':False})['values']['enabled'])
        with self.assertRaises(ValueError):self.bridge.plugin_settings_update({'OPENAI_API_KEY':'never-send'})
        catalog={r['name']:r for r in tools(plugin_mode=True)}
        self.assertNotIn('connect',catalog)
        self.assertNotIn('next_workbench_request',catalog)
        self.assertNotIn('openai/ui',catalog['plugin_open'].get('_meta',{}))
        self.assertIn('outputSchema',catalog['plugin_settings_read'])

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    @patch('configured_production.request_design',return_value={'status':'started'})
    def test_agent_revision_keeps_project_budget_and_render_receipt(self,dispatch,ready,panel):
        from configured_production import save_job
        self.enable()
        original=self.bridge.plugin_create(requirement='原需求',request_id='revision-create',kind='game_ui')
        pid=original['project_id'];before=self.bridge.store.get(pid)
        revised=self.bridge.plugin_revise(pid,'改为紫色，其他条件保持',before['input_revision'])
        from workflow_context import consume
        context=self.research_prepare(_app(self.bridge),'改为紫色，其他条件保持','image',pid)
        consume(_app(self.bridge),pid,context['id'],'改为紫色，其他条件保持')
        self.assertEqual(revised['model_calls'],0)
        self.assertEqual(len(self.bridge.store.list()),1)
        self.assertEqual(self.bridge.plugin_task(pid)['budget']['calls'],0)
        a=self.bridge.plugin_render(pid,'render-once')
        b=self.bridge.plugin_render(pid,'render-once')
        self.assertEqual(a['project_id'],pid);self.assertTrue(b['idempotent'])
        self.assertEqual(dispatch.call_count,2)
        save_job(_app(self.bridge),dict(id='unknown',project_id=pid,status='needs_reconciliation'))
        with self.assertRaisesRegex(ValueError,'未知'):
            self.bridge.plugin_revise(pid,'不能覆盖在途输入',revised['input_revision'])
        with self.assertRaisesRegex(ValueError,'未知'):
            self.bridge.plugin_render(pid,'another')
        self.assertEqual(dispatch.call_count,2)
        self.assertEqual(self.bridge.plugin_tasks()['projects'][0]['project_id'],pid)

    @patch('api_plugin.workbench',return_value={'url':'fixture'})
    @patch('configured_production.readiness',return_value={'configured_ready':True})
    def test_render_unknown_receipt_is_preserved_and_never_replayed(self,ready,panel):
        from configured_production import save_job
        self.enable()
        with patch('configured_production.request_design',return_value={'status':'started'}):
            pid=self.bridge.plugin_create(requirement='待修订',request_id='initial',kind='game_ui')['project_id']
        project=self.bridge.store.get(pid)
        self.bridge.plugin_revise(pid,'新需求',project['input_revision'])
        from workflow_context import consume
        context=self.research_prepare(_app(self.bridge),'新需求','image',pid)
        consume(_app(self.bridge),pid,context['id'],'新需求')
        def ambiguous(app,args,operation):
            save_job(app,dict(id=operation,project_id=pid,status='needs_reconciliation'))
            raise TimeoutError('synthetic unknown')
        with patch('configured_production.request_design',side_effect=ambiguous) as send:
            first=self.bridge.plugin_render(pid,'same-render')
            again=self.bridge.plugin_render(pid,'same-render')
        self.assertEqual(first['status'],'needs_reconciliation')
        self.assertEqual(again['job_id'],first['job_id'])
        self.assertTrue(again['idempotent']);send.assert_called_once()


    def test_internal_and_host_images_require_the_same_composed_plan(self):
        import io
        from PIL import Image
        self.enable()
        with patch('configured_production.readiness',return_value={'configured_ready':True}), patch('configured_production.request_design') as legacy:
            result=self.bridge.plugin_create(requirement='合成测试海报',request_id='compose-api',kind='posters',max_images=2)
        legacy.assert_not_called()
        self.assertEqual(result['status'],'composition_required')
        pid=result['project_id']
        self.assertEqual(self.bridge.plugin_render(pid,'before-plan')['status'],'composition_required')
        self.bridge.plugin_external_step(pid,'create','bypass',capabilities=['image_generation'])
        with self.assertRaisesRegex(ValueError,'compose/start'):
            self.bridge.plugin_external_step(pid,'claim','bypass',owner='test',session_id='test',scene_id='test')
        brief = dict(
            subject='战士立于古堡前', composition='战士居中，古堡退入远景',
            light='左上方暖光照亮铠甲', lettering='奇迹 MU', constraints='保留题字原文',
            regions=[
                dict(name='战士', box=[0.2, 0.1, 0.8, 0.8], structure='铠甲与羽翼', finish='旧化金属', detail='focal'),
                dict(name='远景', box=[0, 0, 1, 0.5], structure='古堡与雾层', finish='低对比石墙', detail='quiet'),
            ],
        )
        deliverable = dict(id='poster', name='海报', canvas=[256, 256], display_size=[128, 128], visual_brief=brief)
        plan = dict(deliverables=[deliverable])
        workflow = next(row for row in tools(plugin_mode=True) if row['name'] == 'plugin_workflow')
        deliverable_schema = workflow['inputSchema']['properties']['plan']['properties']['deliverables']['items']
        self.assertNotIn('visual_brief', deliverable_schema['required'])
        brief_schema = deliverable_schema['properties']['visual_brief']
        self.assertEqual(set(brief_schema['required']), set(brief))
        self.assertEqual(set(brief_schema['properties']['regions']['items']['required']), set(brief['regions'][0]))
        with self.assertRaisesRegex(ValueError, r'visual_brief.*缺少 light.*不支持 lighting'):
            malformed = dict(brief, lighting=brief['light'])
            del malformed['light']
            self.bridge.plugin_workflow('compose', project_id=pid,
                                        plan=dict(deliverables=[dict(deliverable, visual_brief=malformed)]))
        self.bridge.plugin_workflow('compose', project_id=pid, plan=plan)
        run=self.bridge.plugin_workflow('start',project_id=pid)
        step=run['next_actions'][0]['step_id']
        claim=self.bridge.plugin_external_step(pid,'claim',step,owner='test',session_id='test',scene_id='test')
        prepared=self.bridge.plugin_external_step(pid,'prompt',step,claim_token=claim['claim_token'],
            optimized_prompt='Synthetic golden block',target_tool='yingzao.configured_image',
            tool_arguments=dict(size='256x256'))['prompt_execution']
        self.assertIn('本款生图前去 AI 预检', prepared['tool_arguments']['prompt'])
        self.assertIn('准确题字：奇迹 MU', prepared['tool_arguments']['prompt'])
        self.assertIn('旧化金属', prepared['tool_arguments']['prompt'])
        self.assertIn('通用生图绘画基线', prepared['tool_arguments']['prompt'])
        self.assertEqual(prepared['painting_baseline']['version'], 'yingzao-painting-baseline-1')
        buffer=io.BytesIO()
        Image.new('RGB',(256,256),'gold').save(buffer,'PNG')
        config={'live_available':True,'models':{'image':'fixture'}}
        with patch('configured_production.configuration',return_value=({},config)), patch('robot.Provider.image',return_value=(buffer.getvalue(),{})) as image:
            receipt=self.bridge.plugin_render(pid,'composed-first')
            replay=self.bridge.plugin_render(pid,'composed-first')
        image.assert_called_once_with(prepared['tool_arguments']['prompt'],'256x256')
        self.assertTrue(replay['idempotent'])
        self.assertEqual(receipt['status'],'node_returned')
        self.assertEqual(receipt['workflow']['next_actions'][0]['unit'],'host_artifact_refine')
        self.assertFalse(receipt['workflow']['production_completed'])
        self.assertFalse(receipt['workflow']['selected_deliveries'])
        self.assertEqual(self.bridge.plugin_task(pid)['budget']['images'],1)

    @patch('api_plugin.show_task', return_value={'url':'fixture'})
    @patch('configured_production.readiness', return_value={'configured_ready':True})
    def test_composed_inputs_are_preflighted_and_scene_defaults_are_isolated(self, ready, display):
        from PIL import Image

        self.enable()
        path = self.root/'poster-reference.png'
        Image.new('RGB', (32, 32), 'gold').save(path)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        ref = dict(path=str(path), sha256=sha, role='style')
        scenes = set()
        for n in range(2):
            pid = self.bridge.plugin_create(requirement='测试海报', request_id=f'refs-{n}',
                kind='posters', reference_files=[ref])['project_id']
            item = dict(id='poster', name='海报')
            with self.assertRaisesRegex(ValueError, 'reference_sha256'):
                self.bridge.plugin_workflow('compose', project_id=pid, plan=dict(deliverables=[item]))
            item['reference_sha256'] = [sha]
            self.bridge.plugin_workflow('compose', project_id=pid,
                plan=dict(deliverables=[item, dict(id='another', name='另一张', reference_sha256=[])]))
            actions = self.bridge.plugin_workflow('start', project_id=pid)['next_actions']
            for action in actions:
                claim = self.bridge.plugin_external_step(pid, 'claim', action['step_id'], owner='test')
                self.assertEqual(claim['scene_id'], action['scene_id'])
                scenes.add(claim['scene_id'])
                if action['deliverable_id'] != 'poster':
                    continue
                prompt = dict(claim_token=claim['claim_token'], optimized_prompt='Synthetic poster')
                with self.assertRaisesRegex(ValueError, '使用：yingzao.configured_image'):
                    self.bridge.plugin_external_step(pid, 'prompt', claim['id'], **prompt,
                        target_tool='image_gen.imagegen', tool_arguments={})
                with patch('configured_production.configuration', return_value=({}, {'supported_quality':[]})):
                    with self.assertRaisesRegex(ValueError, '尚未声明支持质量参数'):
                        self.bridge.plugin_external_step(pid, 'prompt', claim['id'], **prompt,
                            tool_arguments={'quality':'high'})
                self.assertNotIn('prompt_execution', self.bridge.plugin_external_step(pid, 'get', claim['id']))
                prepared = self.bridge.plugin_external_step(pid, 'prompt', claim['id'], **prompt,
                    tool_arguments={})['prompt_execution']
                self.assertEqual(prepared['target_tool'], action['target_tool'])
                self.assertEqual([ref['sha256'] for ref in prepared['references']], [sha])
                self.assertEqual(prepared['tool_arguments']['referenced_image_paths'], [prepared['references'][0]['path']])
                with self.assertRaisesRegex(ValueError, '当前作品|参考图路径'):
                    self.bridge.plugin_external_step(pid, 'prompt', claim['id'], **prompt,
                        tool_arguments=dict(referenced_image_paths=[str(self.root/'unbound.png')]))
                with self.assertRaisesRegex(ValueError, '输出尺寸'):
                    self.bridge.plugin_external_step(pid, 'prompt', claim['id'], **prompt,
                        tool_arguments=dict(size='1024'))
                with self.assertRaisesRegex(ValueError, '支持 size、background、quality'):
                    self.bridge.plugin_external_step(pid, 'prompt', claim['id'], **prompt,
                        tool_arguments=dict(size='1024x1024', width=1280, height=720))
                from composed_image_route import validate_prompt
                from prompt_engine import host_prompt
                project = dict(requirement='测试海报', input_revision=1, _directory=str(path.parent),
                               attachments=[dict(file=path.name, sha256=sha, role='style')])
                bound = host_prompt(project, 'Synthetic poster', action['target_tool'],
                                    dict(size='1280x720', referenced_image_paths=[str(path)]))
                self.assertEqual(validate_prompt(bound), '1280x720')
                self.assertEqual(bound['tool_arguments']['referenced_image_paths'], [str(path)])
            self.assertEqual(self.bridge.plugin_task(pid)['budget']['calls'], 0)
        self.assertEqual(len(scenes), 4)

    @patch('api_plugin.show_task', return_value={'url':'fixture'})
    @patch('configured_production.readiness', return_value={'configured_ready':True})
    def test_failed_pre_dispatch_validation_can_correct_only_the_original_node(self, ready, display):
        import time
        from PIL import Image

        self.enable()
        pid = self.bridge.plugin_create(requirement='测试海报', request_id='recover-configured',
            kind='posters', max_images=1)['project_id']
        self.bridge.plugin_workflow('compose', project_id=pid, plan=dict(deliverables=[dict(id='poster', name='海报')]))
        step = self.bridge.plugin_workflow('start', project_id=pid)['next_actions'][0]['step_id']
        claim = self.bridge.plugin_external_step(pid, 'claim', step, owner='test')
        prompt = dict(claim_token=claim['claim_token'], optimized_prompt='Synthetic poster')
        config = {'live_available':True, 'models':{'image':'fixture'}}
        with patch('configured_production.configuration', return_value=({}, dict(config, supported_quality=['high']))):
            self.bridge.plugin_external_step(pid, 'prompt', step, **prompt, tool_arguments={'quality':'high'})
        output = self.root/'returned.png'
        Image.new('RGB', (32, 32), 'gold').save(output)

        with patch('configured_production.configuration', return_value=({}, config)), \
                patch('robot.Provider.image', return_value=(output.read_bytes(), {})) as image:
            self.bridge.plugin_render(pid, 'old-quality', background=True, step_id=step)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                old = self.bridge.plugin_render(pid, 'old-quality', step_id=step)
                if old['status'] == 'not_started':
                    break
                time.sleep(.05)
            self.assertEqual(old['status'], 'not_started')
            self.assertIn('尚未声明支持质量参数', old['error'])
            image.assert_not_called()
            corrected = self.bridge.plugin_external_step(pid, 'prompt', step, **prompt, tool_arguments={})
            self.assertEqual(corrected['attempt_id'], claim['attempt_id'])
            self.assertEqual(corrected['prompt_corrections'][0]['dispatch']['request_id'], 'old-quality')
            result = self.bridge.plugin_render(pid, 'corrected-quality', step_id=step)
            self.assertEqual(result['status'], 'node_returned')
            self.assertEqual(self.bridge.plugin_render(pid, 'old-quality', step_id=step)['status'], 'not_started')
            image.assert_called_once()
        self.assertEqual(self.bridge.plugin_task(pid)['budget']['calls'], 1)

    @patch('api_plugin.show_task', return_value={'url':'fixture'})
    @patch('configured_production.readiness', return_value={'configured_ready':True})
    def test_composed_provider_return_survives_failed_disk_write_without_replay(self, ready, display):
        import errno
        from PIL import Image

        self.enable()
        pid = self.bridge.plugin_create(requirement='临时文件回归图', request_id='archive-error',
            kind='image', max_images=2)['project_id']
        items = [dict(id=key, name=key) for key in ('first', 'second')]
        self.bridge.plugin_workflow('compose', project_id=pid, plan=dict(deliverables=items))
        actions = self.bridge.plugin_workflow('start', project_id=pid)['next_actions']
        steps = {}
        for action in actions:
            sid = action['step_id']
            claim = self.bridge.plugin_external_step(pid, 'claim', sid, owner='test')
            self.bridge.plugin_external_step(pid, 'prompt', sid, claim_token=claim['claim_token'],
                optimized_prompt='Synthetic image', tool_arguments={})
            steps[action['deliverable_id']] = sid
        output = self.root/'provider-return.png'
        Image.new('RGB', (32, 32), 'gold').save(output)
        config = {'live_available':True, 'models':{'image':'fixture'}}
        original_write = Path.write_bytes

        def write_with_full_disk(path, data):
            if path.parent.name == 'composed-images' and path.suffix == '.tmp':
                original_write(path, b'')
                raise OSError(errno.ENOSPC, 'No space left on device')
            return original_write(path, data)

        with patch('configured_production.configuration', return_value=({}, config)), \
                patch('robot.Provider.image', return_value=(output.read_bytes(), {})) as image:
            with patch('pathlib.Path.write_bytes', new=write_with_full_disk):
                result = self.bridge.plugin_render(pid, 'first-render', step_id=steps['first'])
            self.assertEqual(result['status'], 'needs_reconciliation')
            self.assertTrue(result['error']['provider_returned'])
            self.assertNotIn('raw_file', result['error'])
            first = self.bridge.plugin_external_step(pid, 'get', steps['first'])
            self.assertEqual(first['failure']['stage'], 'archive')
            self.assertEqual(first['status'], 'needs_reconciliation')
            self.assertEqual(self.bridge.plugin_render(pid, 'first-render', step_id=steps['first'])['status'],
                             'needs_reconciliation')
            self.assertEqual(self.bridge.plugin_render(pid, 'first-other-id', step_id=steps['first'])['status'],
                             'not_started')
            image.assert_called_once()
            self.assertEqual(self.bridge.plugin_render(pid, 'second-render', step_id=steps['second'])['status'],
                             'node_returned')
        self.assertEqual([row['status'] for row in self.bridge.plugin_task(pid)['budget']['records']],
                         ['returned', 'returned'])

    def test_old_running_image_receipt_exposes_expired_lease_even_with_live_process(self):
        from composed_image_route import queued_status

        marker = dict(request_id='old-in-flight', sending=True)
        step = dict(status='running', lease_until=100, configured_dispatch=marker)
        receipt = dict(request_id=marker['request_id'], status='queued')
        with patch('production_store.execution_owner_alive', return_value=True), \
                patch('composed_image_route.time.time', return_value=120):
            self.assertEqual(queued_status(None, None, receipt, step=step)['status'], 'needs_reconciliation')
            self.assertEqual(queued_status(None, None, receipt, step=dict(step, status='returned'))['status'], 'node_returned')

    @patch('api_plugin.show_task',return_value={'url':'fixture'})
    def test_background_composed_requests_overlap_and_same_id_only_checks_receipt(self, display):
        import io
        import time
        from PIL import Image
        from image_concurrency import configure

        self.enable()
        configure(self.bridge.store,2)
        with patch('configured_production.readiness',return_value={'configured_ready':True}):
            pid=self.bridge.plugin_create(requirement='两张测试海报',request_id='background',
                                          kind='posters',max_images=2)['project_id']
        self.bridge.plugin_workflow('compose',project_id=pid,plan=dict(deliverables=[
            dict(id=key,name=key,canvas=[256,256],display_size=[128,128]) for key in ('first','second')
        ]))
        run=self.bridge.plugin_workflow('start',project_id=pid)
        steps={}
        for row in run['next_actions']:
            key,sid=row['deliverable_id'],row['step_id']
            claim=self.bridge.plugin_external_step(pid,'claim',sid,owner='test',
                                                   session_id='test',scene_id=key)
            self.bridge.plugin_external_step(pid,'prompt',sid,claim_token=claim['claim_token'],
                optimized_prompt='Synthetic '+key,target_tool='yingzao.configured_image',
                tool_arguments=dict(size='256x256'))
            steps[key]=sid
        self.assertEqual(set(steps),{'first','second'})

        buffer=io.BytesIO()
        Image.new('RGB',(256,256),'gold').save(buffer,'PNG')
        started=threading.Event()
        both_started=threading.Event()
        finish=threading.Event()
        requests=[]
        lock=threading.Lock()

        def delayed(prompt,size):
            with lock:
                requests.append(prompt)
                started.set()
                if len(requests)==2:
                    both_started.set()
            if not finish.wait(12):
                raise TimeoutError('test gate')
            return buffer.getvalue(),{}

        config={'live_available':True,'models':{'image':'fixture'}}
        with patch('configured_production.configuration',return_value=({},config)), patch('robot.Provider.image',side_effect=delayed):
            try:
                first=self.bridge.plugin_render(pid,'render-first',background=True,step_id=steps['first'])
                self.assertEqual(first['status'],'queued')
                self.assertTrue(started.wait(5))
                replay=self.bridge.plugin_render(pid,'render-first',background=True,step_id=steps['first'])
                self.assertEqual(replay['status'],'running')
                self.assertTrue(replay['idempotent'])
                second=self.bridge.plugin_render(pid,'render-second',background=True,step_id=steps['second'])
                self.assertEqual(second['status'],'queued')
                self.assertTrue(both_started.wait(5),'second request did not enter while the first was in flight')
            finally:
                finish.set()
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                receipts=[self.bridge.plugin_render(pid,'render-'+key,step_id=sid)
                          for key,sid in steps.items()]
                project = self.bridge.store.get(pid)
                dispatches = [project['external_steps'][sid]['configured_dispatch'] for sid in steps.values()]
                if all(row['status']=='node_returned' for row in receipts) and all(marker.get('finished') for marker in dispatches):
                    break
                time.sleep(.05)
            self.assertEqual([row['status'] for row in receipts],['node_returned','node_returned'],
                             [row.get('error') for row in receipts])
        self.assertEqual(len(requests),2)
        self.assertEqual(self.bridge.plugin_task(pid)['budget']['images'],2)

    def test_independent_images_dispatch_before_third_reference_observation(self):
        import io
        import time
        from PIL import Image

        self.enable()
        with patch('configured_production.readiness', return_value={'configured_ready':True}), \
                patch('workflow_context.prepare', side_effect=self.original_prepare), \
                patch('api_plugin.show_task',return_value={}):
            task = self.bridge.plugin_create(kind='image', request_id='staged-images', requirement='三张独立风景图')
        pid, context = task['project_id'], task['workflow_context_id']
        self.bridge.plugin_workflow('search',context_id=context,query='参考检索',sources=fixture_sources())
        refs = []
        for index, color in enumerate(('red','green','blue')):
            path = self.root / f'{index}.png'
            Image.new('RGB',(16,16),color).save(path)
            refs.append(dict(path=str(path),role='identity',purpose=f'第 {index + 1} 张的参考'))
        results = self.bridge.plugin_workflow('reference_read',context_id=context,sources=refs)['results']
        self.assertEqual(len(results),3)
        repeated = self.bridge.plugin_workflow('reference_read',context_id=context,reference=refs[0])
        self.assertTrue(repeated['reused'])
        pending = self.bridge.plugin_workflow('reference_read',context_id=context,
                                              reference=dict(refs[0],purpose='意外加入'))
        self.bridge.plugin_workflow('reference_remove',context_id=context,
                                   reference=dict(reference_id=pending['reference']['id']))
        templates = [r['bind_template'] for r in results]
        for index, template in enumerate(templates):
            template['anchors'] = [dict(id=f'color-{index}',description='参考主色',box=[0,0,1,1],
                                         priority='hard',acceptance='核对实际候选主色')]
        partial = self.bridge.plugin_workflow('reference_bind',context_id=context,
                                             sources=[templates[0],{},templates[1]])['results']
        self.assertIn('error',partial[1])
        self.bridge.plugin_workflow('design',context_id=context,
            plan=dict(intent='三张独立构图',choices=[],preserve=[],avoid=[]))
        project = self.bridge.store.get(pid)
        self.assertIn('design_plan',project['workflow_context'])
        bindings = project['grounded_reference_bindings']
        attachments = {a['id']:a['sha256'] for a in project['attachments']}
        hashes = [attachments[bindings[r['reference']['id']]] for r in results]
        self.bridge.plugin_workflow('compose',project_id=pid,plan=dict(staged_references=True,deliverables=[
            dict(id=f'work-{i}',name=f'图 {i}',reference_sha256=[fingerprint],canvas=[1024,1024],display_size=[128,128])
            for i,fingerprint in enumerate(hashes)]))
        flow = self.bridge.plugin_workflow('start',project_id=pid)
        self.assertEqual(flow['nodes']['work-2-preflight']['status'],'awaiting_references')
        action = next(a for a in flow['next_actions'] if a['unit']=='host_image' and a['deliverable_id']=='work-0')
        sid = action['step_id']
        claim = self.bridge.plugin_external_step(pid,'claim',sid,owner='fixture')
        image = io.BytesIO()
        Image.new('RGB',(1024,1024),'red').save(image,format='PNG')
        entered, release = threading.Event(), threading.Event()

        def provider(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise TimeoutError('fixture timed out')
            return image.getvalue(), {}

        config = {'live_available':True,'models':{'image':'fixture'}}
        with patch('configured_production.configuration',return_value=({},config)), \
                patch('provider_extras.edit_image',side_effect=provider) as model:
            try:
                prompt = self.bridge.plugin_external_step(pid,'prompt',sid,claim_token=claim['claim_token'],
                    optimized_prompt='绘制第一张',tool_arguments={'size':'1024x1024'})
                with patch('api_settings._crypt',side_effect=AssertionError('preview must not decrypt')):
                    receipt = self.bridge.plugin_external_step(pid,'get',sid)['dispatch_preview']
                self.assertEqual(receipt['endpoint'],'images/edits')
                self.assertEqual([entry['sha256'] for entry in receipt['uploads']],[hashes[0]])
                self.assertEqual(receipt['prompt_sha256'],prompt['prompt_execution']['prompt_sha256'])
                self.assertFalse(entered.is_set())
                prompt = self.bridge.plugin_external_step(pid,'prompt',sid,claim_token=claim['claim_token'],
                    optimized_prompt='绘制第一张',tool_arguments={'size':'1024x1024'},dispatch_now=True)
                self.assertEqual(prompt['dispatch_receipt']['status'],'queued')
                self.assertTrue(entered.wait(5))
                self.bridge.plugin_workflow('reference_bind',context_id=context,reference=templates[2])
                with self.assertRaisesRegex(ValueError,'只能补齐'):
                    changed = {**templates[0],'anchors':[dict(templates[0]['anchors'][0],description='变更主色')]}
                    self.bridge.plugin_workflow('reference_bind',context_id=context,reference=changed)
                flow = self.bridge.plugin_workflow('status',project_id=pid)
                self.assertTrue(any(a['deliverable_id']=='work-2' for a in flow['next_actions']))
            finally:
                release.set()
                deadline = time.monotonic()+10
                while time.monotonic()<deadline:
                    row = self.bridge.plugin_external_step(pid,'get',sid)
                    if row.get('configured_dispatch',{}).get('finished'):
                        break
                    time.sleep(.025)
            self.assertEqual(row['status'],'returned')
            self.assertEqual(model.call_count,1)
        from plugin_surface import record_image_visible
        stamp = time.time()
        record_image_visible(self.bridge.store,pid,row['candidate_id'],stamp)
        record_image_visible(self.bridge.store,pid,row['candidate_id'],stamp+.01)
        with self.bridge.store.connect() as db:
            self.assertEqual(db.execute('SELECT visible_at FROM browser_image_visibility').fetchone()[0],stamp)
        self.assertTrue(self.bridge.store.file(pid,'image-previews/'+row['files'][0]['sha256']+'.png').is_file())

    def test_schema_and_plugin_skill_are_consistent(self):
        catalog={t['name']:t for t in tools()}
        for name in ('plugin_status','plugin_configure','plugin_workbench','plugin_create','plugin_task','plugin_pause','plugin_continue'):
            self.assertIn(name,catalog)
        schema=catalog['plugin_create']['inputSchema']
        self.assertEqual(schema['required'],['requirement','request_id'])
        plugin=Path(__file__).resolve().parents[1]/'plugins/yingzao'
        self.assertEqual(json.loads((plugin/'mcp.json').read_text())['mcpServers']['yingzao_api']['args'],['--api-plugin-mcp'])
        self.assertNotIn('skills',json.loads((plugin/'.codex-plugin/plugin.json').read_text(encoding='utf-8')))

    def test_host_workbench_handoff_never_launches_system_browser(self):
        self.bridge.plugin_configure(True)
        with patch('webbrowser.open',side_effect=AssertionError('system browser must be explicit')),patch('api_settings.load_api_settings',side_effect=AssertionError('no credentials')):
            created=self.bridge.plugin_create(requirement='隔离宿主工序',request_id='browser-host-route')
            display=created['workbench'];self.assertEqual(display['host_browser_handoff']['target'],'agent_browser')
            self.assertFalse(display['browser_launch_accepted']);self.assertFalse(display['frontend_seen'])
            same=self.bridge.plugin_workbench(project_id=created['project_id'])
            self.assertEqual(same['url'],display['url'])
        with patch('plugin_runtime.launch_browser',return_value=dict(accepted=True,pending=False)) as browser:
            explicit=self.bridge.plugin_workbench(project_id=created['project_id'],browser_target='system')
            browser.assert_called_once_with(explicit['url'])

    def test_external_process_visible_without_fake_image_or_claim_token(self):
        from plugin_surface import snapshot
        import time
        self.bridge.plugin_configure(True)
        context=self.bridge.plugin_workflow(action='prepare',requirement='宿主进度隔离验证',kind='image')
        self.bridge.plugin_workflow(action='search',context_id=context['id'],status='completed',sources=fixture_sources(),query='Isolated protocol regression without external factual dependencies')
        self.bridge.plugin_workflow(action='design',context_id=context['id'],plan=dict(intent='Isolated protocol test',choices=[],preserve=[],avoid=['model calls']))
        created=self.bridge.plugin_create(requirement='宿主进度隔离验证',request_id='external-visible',settings={'workflow_context_id':context['id']})
        pid=created['project_id']
        self.bridge.plugin_workflow(action='compose',project_id=pid,plan=dict(host_tools=['fixture.image'],deliverables=[dict(id='fixture',name='Synthetic progress fixture')]))
        workflow=self.bridge.plugin_workflow(action='start',project_id=pid);step=workflow['next_actions'][0]['step_id']
        claim=self.bridge.plugin_external_step(project_id=pid,step_id=step,action='claim',owner='fixture',scene_id='fixture-scene',session_id='fixture-session')
        self.bridge.plugin_external_step(project_id=pid,step_id=step,action='progress',claim_token=claim['claim_token'],sequence=1,event=dict(phase='waiting',observed_at=time.time(),scene_id='fixture-scene',session_id='fixture-session',message='尚未派发模型'))
        view=snapshot(_app(self.bridge),pid);rows=view['external_process']
        self.assertEqual(rows[0]['events'][0]['event']['message'],'尚未派发模型')
        self.assertEqual(rows[0]['files_count'],0);self.assertNotIn('claim_token',rows[0])
        self.assertNotIn(claim['claim_token'],json.dumps(rows));self.assertEqual(view['models'],[])


if __name__=='__main__':unittest.main()

