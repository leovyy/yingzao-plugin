import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request,urlopen
from production_host_bridge import ProductionBridge,tools,read_panel_resource
from configured_mcp import _app


class PluginMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close)
        self.pid=self.bridge.store.create('角色工作记录')['id']
        self.other=self.bridge.store.create('另一个项目')['id']

    def remember(self,**kwargs):
        return self.bridge.plugin_memory(action='remember',text='保持原始透明像素',
                source_message_id='explicit-user-message',operation_id='stable-memory',**kwargs)

    def test_same_store_dedup_scope_and_revision(self):
        first=self.remember(project_id=self.pid);second=self.remember(project_id=self.pid)
        self.assertEqual(first['id'],second['id'])
        view=self.bridge.plugin_memory(project_id=self.pid)
        self.assertEqual(view['memories'][0]['id'],first['id'])
        self.assertEqual(self.bridge.plugin_memory(project_id=self.other)['memories'],[])
        changed=self.bridge.plugin_memory(action='update',project_id=self.pid,ident=first['id'],text='保留画布与alpha',expected_revision=1,source_message_id='user-correction')
        self.assertEqual(changed['revision'],2)
        with self.assertRaisesRegex(ValueError,'另一处修改'):
            self.bridge.plugin_memory(action='update',project_id=self.pid,ident=first['id'],text='旧写入',expected_revision=1,source_message_id='old')
        with self.assertRaisesRegex(ValueError,'范围'):
            self.bridge.plugin_memory(action='forget',project_id=self.other,ident=first['id'],expected_revision=2)
        self.assertEqual(len(self.bridge.plugin_memory(action='history',project_id=self.pid,ident=first['id'])['history']),2)
        self.assertEqual(list(self.root.glob('**/memory.sqlite3')),[self.root/'memory/memory.sqlite3'])

    def test_real_receipts_failed_and_unknown_not_preferences(self):
        run=self.bridge.store.start(self.pid,'planning');self.bridge.store.finish(self.pid,run,error='synthetic failure')
        result=self.bridge.plugin_memory(project_id=self.pid)
        self.assertEqual(result['work_memories'][0]['status'],'failed')
        self.assertFalse(result['work_memories'][0]['user_preference'])
        self.assertEqual(result['memories'],[])
        self.assertEqual(self.bridge.plugin_memory(project_id=self.other)['work_memories'],[])

    def test_disabled_plugin_memory_works_without_credentials_or_calls(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no keys')):
            self.remember()
            self.assertFalse(self.bridge.plugin_status()['enabled'])
            self.assertEqual(self.bridge.plugin_memory()['model_calls'],0)
            self.assertEqual(len(self.bridge.plugin_memory(action='export')['memories']),1)

    def test_storage_details_are_local_and_do_not_sync_or_decrypt(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no keys')):
            result=self.bridge.plugin_memory()
        self.assertEqual(result['storage_details']['long_term'],str(self.root/'memory/memory.sqlite3'))
        self.assertNotIn('shared_cache',result['storage_details'])
        self.assertNotIn('shared_memories',result)

    def test_plugin_app_resource_and_workbench_has_no_memory_view(self):
        catalog={t['name']:t for t in tools()}
        self.assertNotIn('resourceUri',catalog['plugin_open'].get('_meta',{}).get('ui',{}))
        source=Path(__file__).resolve().parents[1]
        workbench=(source/'workbench_assets/plugin-workbench.html').read_text(encoding='utf-8')
        self.assertNotIn('id="chat-memory"',workbench)
        from workbench_core import Workbench
        app=_app(self.bridge);Workbench.select(app,project_id=self.pid)
        with patch('api_settings.load_api_settings',return_value={}):
            from plugin_surface import snapshot;self.assertNotIn('memories',snapshot(app))

    def test_browse_all_projects_search_pages_and_preserves_the_original_scope(self):
        from workflow_engine import save
        from time import time
        saved=self.remember(project_id=self.pid)
        for index in range(24):
            target=self.pid if index%2 else self.other
            run=self.bridge.store.start(target,'planning')
            self.bridge.store.finish(target,run,error='原任务失败')
        save(_app(self.bridge),dict(id='legacy-run',project_id=self.other,plan={'title':'旧编排工作流'},
             status='paused',nodes={'a':{'status':'completed'},'b':{'status':'queued'}},created_at=time(),control='pause'))
        all_rows=self.bridge.plugin_memory(action='browse',all_projects=True)
        self.assertEqual(all_rows['memories'][0]['id'],saved['id'])
        self.assertEqual(all_rows['work_total'],25)
        self.assertEqual(all_rows['work_memories'][0]['status'],'paused')
        self.assertEqual(all_rows['work_memories'][0]['evidence']['node_status_counts'],{'completed':1,'queued':1})
        self.assertFalse(all_rows['work_memories'][0]['user_preference'])
        page=self.bridge.plugin_memory(action='browse',all_projects=True,work_offset=20)
        self.assertEqual(len(page['work_memories']),5)
        self.assertIsNone(next((row for row in page['work_memories'] if row in all_rows['work_memories']),None))
        query=self.bridge.plugin_memory(action='browse',all_projects=True,query='旧编排')
        self.assertEqual(query['work_total'],1)
        self.assertEqual(self.bridge.plugin_memory(action='browse',project_id=self.other)['work_total'],13)
        self.assertEqual(self.bridge.plugin_memory()['work_memories'],[])
        self.assertEqual(self.bridge.plugin_memory(action='export',all_projects=True)['memories'][0]['id'],saved['id'])
        with self.assertRaises(ValueError):
            self.bridge.plugin_memory(action='forget',all_projects=True,ident=saved['id'],expected_revision=1)

    def test_local_plugin_page_and_same_origin_memory_api(self):
        from api_plugin import open_plugin
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no credentials')):
            result=open_plugin(self.bridge,open_browser=False)
            response=urlopen(result['local_plugin_url']);html=response.read().decode()
            self.assertIn('工作记忆',html)
            self.assertIn('sha256-',response.headers['Content-Security-Policy'])
            self.assertNotIn("'unsafe-inline'",response.headers['Content-Security-Policy'])
            server=self.bridge._api_workbench
            request=Request(server.url+'api/plugin/memory',data=json.dumps({'action':'list'}).encode(),
                            headers={'Content-Type':'application/json','Origin':server.origin})
            self.assertEqual(json.load(urlopen(request))['storage'],'existing_local_databases')


if __name__=='__main__':unittest.main()
