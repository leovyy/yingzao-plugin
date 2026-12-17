"""Real stdio requests: a discover probe must safely fall back to initialize."""
import json,os,subprocess,sys,tempfile,unittest
from pathlib import Path

class PluginProtocolFallbackTests(unittest.TestCase):
    def test_discovery_falls_back_without_poisoning_native_settings(self):
        source=Path(__file__).resolve().parents[1]
        script="from unittest.mock import patch; from production_host_bridge import run; import sys\nwith patch('plugin_desktop.ensure',return_value={}): run(sys.argv[1],plugin_mode=True)"
        with tempfile.TemporaryDirectory() as folder:
            requests=[('server/discover',{}),('initialize',dict(protocolVersion='2026-07-28',capabilities={},clientInfo=dict(name='actual-stdio-regression',version='1'))),
                ('tools/list',{}),('resources/templates/list',{}),('tools/call',dict(name='plugin_settings_read',arguments={})),
                ('tools/call',dict(name='plugin_settings_update',arguments={'set':{'desktop_size':215,'api_image_model':'fixture-new-model','model_texture':'8k'}})),
                ('tools/call',dict(name='plugin_settings_read',arguments={}))]
            payload=''.join(json.dumps(dict(jsonrpc='2.0',id=i,method=m,params=p))+'\n' for i,(m,p) in enumerate(requests))
            env=dict(os.environ,PYTHONPATH=str(source)+os.pathsep+str(source.parent/'.venv/Lib/site-packages'))
            child=subprocess.run([sys.executable,'-X','utf8','-c',script,folder],input=payload.encode(),capture_output=True,env=env,timeout=25)
            self.assertEqual(child.returncode,0,child.stderr.decode(errors='replace'))
            rows=[json.loads(line) for line in child.stdout.splitlines()];self.assertEqual(len(rows),len(requests))
            self.assertEqual(rows[0]['error']['code'],-32601)
            init=rows[1]['result'];self.assertEqual(init['protocolVersion'],'2025-11-25')
            self.assertEqual(init['capabilities']['experimental']['openai/settings']['readTool'],'plugin_settings_read')
            self.assertEqual(rows[3]['result'],{'resourceTemplates':[]})
            self.assertIn('api_image_stream',rows[4]['result']['structuredContent']['values'])
            saved=rows[-1]['result']['structuredContent']['values']
            self.assertEqual((saved['desktop_size'],saved['api_image_model'],saved['model_texture']),(215,'fixture-new-model','8k'))
