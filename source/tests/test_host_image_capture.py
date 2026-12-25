import base64
import hashlib
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen

from PIL import Image
from agent_request import hook
from configured_mcp import _app
from production_host_bridge import ProductionBridge
from workbench_server import WorkbenchServer


class HostImageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bridge = ProductionBridge(self.root)
        self.addCleanup(self.bridge.close)
        self.app = _app(self.bridge)
        self.server = WorkbenchServer(self.root, core=self.app, background_services=False, plugin_mode=True).start()
        self.addCleanup(self.server.close)
        endpoint = patch('plugin_runtime.open_ui', return_value=dict(url=self.server.url))
        endpoint.start()
        self.addCleanup(endpoint.stop)
        browser = patch('plugin_runtime.launch_browser', return_value=dict(accepted=True,pending=False))
        self.browser = browser.start()
        self.addCleanup(browser.stop)
        img = io.BytesIO()
        Image.new('RGBA',(32,16),'orange').save(img,format='PNG')
        self.raw = img.getvalue()
        self.output = 'data:image/png;base64,' + base64.b64encode(self.raw).decode()

    def hook(self, name, turn='t', **values):
        hook(self.root, dict(hook_event_name=name, session_id='s', turn_id=turn, **values))

    def image(self, name, turn='t', call='call', **values):
        self.hook(name, turn, tool_name='image_gen.imagegen', tool_use_id=call,
                  tool_input=dict(prompt='test fixture'), **values)

    def state(self, pid):
        with urlopen(self.server.url+'api/plugin/state?project='+pid) as response:
            return json.load(response)

    def test_direct_image_from_hook_to_actual_workbench_file(self):
        self.image('PreToolUse', turn='unrelated')
        self.assertFalse(self.bridge.store.list())
        self.hook('UserPromptSubmit', prompt='请用映造生成一张图片')
        self.image('PreToolUse')
        pid = self.bridge.plugin_tasks()['projects'][0]['project_id']
        # 回执只更新已连接的页面，不允许回退到系统浏览器。
        self.browser.assert_not_called()
        started = self.state(pid)
        self.assertEqual(started['host_image_counts']['images'],1)
        self.assertEqual(started['external_process'][0]['status'],'running')
        self.assertFalse(started['models'])
        self.image('PostToolUse', tool_response=dict(image_url=self.output))
        self.image('PostToolUse', tool_response=dict(image_url=self.output))
        self.browser.assert_not_called()
        done = self.state(pid)
        self.assertEqual(done['host_image_counts']['images'],0)
        self.assertEqual(done['external_process'][0]['status'],'returned')
        self.assertEqual(len(done['models']),1)
        with urlopen(self.server.url+'api/file/'+done['models'][0]['preview_file']) as image:
            self.assertEqual(image.read(),self.raw)

    def test_task_binding_and_missing_result(self):
        doc=self.bridge.store.create('existing')
        self.bridge.store.change(doc['id'],lambda p:p.update(api_plugin=dict(route='host_session')))
        self.hook('PostToolUse', tool_name='mcp__yingzao_api__plugin_create',tool_use_id='create',
                  tool_input={},tool_response=dict(structuredContent=dict(project_id=doc['id'])))
        self.image('PreToolUse')
        self.image('PostToolUse',tool_response=dict(output='unknown'))
        state=self.state(doc['id'])
        self.assertEqual(len(state['projects']),1)
        self.assertEqual(state['external_process'][0]['status'],'needs_reconciliation')
        self.assertEqual(state['models'],[])
        self.image('PostToolUse',tool_response=[dict(type='input_image',image_url=self.output)])
        self.assertEqual(self.state(doc['id'])['external_process'][0]['status'],'returned')

    def test_adapter_chunks_replay_and_submit_original_step(self):
        pid=self.bridge.store.create('fixture')['id']
        step=self.bridge.plugin_external_step
        step(pid,'create','art',capabilities=['image_generation'])
        claim=step(pid,'claim','art',owner='codex',scene_id='scene',session_id='s')
        token=claim['claim_token']
        prepared=step(pid,'prompt','art',claim_token=token,optimized_prompt='fixture image',target_tool='image_gen',tool_arguments={})
        self.assertIn('plugin_image_output',prepared['host_image_dispatch']['javascript'])
        step(pid,'progress','art',claim_token=token,sequence=1,event=dict(phase='executing',session_id='s',scene_id='scene',observed_at=time.time()))
        data=base64.b64encode(self.raw).decode()
        def send(offset,chunk,final):
            return self.bridge.plugin_image_output(project_id=pid,step_id='art',claim_token=token,
                request_id='dispatch',offset=offset,data=chunk,final=final)
        with self.assertRaises(ValueError):
            send(12,data[12:],True)
        for _ in range(2):
            self.assertEqual(send(0,data[:12],False)['status'],'receiving')
        with self.assertRaises(ValueError):
            send(0,'A'*12,False)
        self.assertEqual(send(12,data[12:],True),send(12,data[12:],True))
        self.assertEqual(step(pid,'get','art')['files'][0]['sha256'],hashlib.sha256(self.raw).hexdigest())
        self.assertTrue(self.state(pid)['models'][0]['preview_file'])
