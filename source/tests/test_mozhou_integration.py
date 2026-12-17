from tests.research_fixture import sources as fixture_sources
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from production_host_bridge import ProductionBridge, tools


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.environment=patch.dict(os.environ,{'YINGZAO_EMBEDDED_HOST':'mozhou','YINGZAO_MOZHOU_GATEWAY_URL':'','YINGZAO_MOZHOU_GATEWAY_TOKEN':''})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        from mozhou_gateway import resume
        resume()
        self.tmp=tempfile.TemporaryDirectory()
        self.bridge=ProductionBridge(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.bridge.close)
        self.scope=dict(scope='synthetic-profile',book_id='book-1',title='合成测试书')

    def test_library_is_idempotent_and_isolated_by_book_and_profile(self):
        first=self.bridge.plugin_mozhou(**self.scope)
        again=self.bridge.plugin_mozhou(**self.scope)
        other=self.bridge.plugin_mozhou(**dict(self.scope,book_id='book-2'))
        profile=self.bridge.plugin_mozhou(**dict(self.scope,scope='other-profile'))
        self.assertEqual(first['library_id'],again['library_id'])
        self.assertEqual(3,len({first['library_id'],other['library_id'],profile['library_id']}))
        self.bridge.plugin_memory(action='remember',project_id=first['library_id'],text='本书使用蓝色城门。',source_message_id='synthetic-user-1',operation_id='synthetic-memory')
        self.assertTrue(self.bridge.plugin_mozhou(**self.scope)['memories'])
        self.assertFalse(self.bridge.plugin_mozhou(**dict(self.scope,book_id='book-2'))['memories'])

    @patch('webbrowser.open',return_value=False)
    def test_host_art_has_full_context_without_internal_api_and_a_bound_prompt(self,_):
        self.bridge.plugin_configure(True)
        self.assertFalse(self.bridge.plugin_status()['use_internal_api'])
        requirement='依据合成小说的世界观与原文绘制原创插画。'
        workflow=self.bridge.plugin_workflow(requirement=requirement,kind='novel')
        self.bridge.plugin_workflow(action='search',context_id=workflow['id'],query='测试仅绑定作者虚构世界，无需外部事实查询。',sources=fixture_sources(),status='completed')
        self.bridge.plugin_workflow(action='design',context_id=workflow['id'],plan=dict(intent='根据原文绘制',choices=[],preserve=['人物身份'],avoid=['未来剧情']))
        context=dict(source='墨舟',book_id='book-1',book_title='合成测试书',chapter_id='chapter-1',chapter_title='进城',world='虚构规则。'*5000,characters='阿青是访客。',chapter_text='阿青站在蓝色城门之前。',selection_note='只画进门前的一刻。')
        value=self.bridge.plugin_create(requirement=requirement,request_id='synthetic-host-art',kind='novel',settings=dict(execution_backend='host_session',workflow_context_id=workflow['id'],novel_context=context))
        pid=value['project_id']
        self.assertEqual('host_session',value['backend'])
        self.assertEqual(context['world'],self.bridge.store.get(pid)['story_context']['world'])
        self.bridge.plugin_mozhou(action='link',project_id=pid,**self.scope)
        prepared=self.bridge.plugin_mozhou(action='prepare_art',project_id=pid,tool='mozhou.connected_model.image_generation',arguments=dict(source='codex',model='synthetic-model'),**self.scope)
        prompt=prepared['prompt_execution']
        self.assertIn(context['chapter_text'],prompt['tool_arguments']['prompt'])
        self.assertIn(context['world'],prompt['tool_arguments']['prompt'])
        self.assertEqual(hashlib.sha256(prompt['tool_arguments']['prompt'].encode()).hexdigest(),prompt['prompt_sha256'])
        self.assertFalse(self.bridge.plugin_status()['use_internal_api'])
        self.assertIn('plugin_mozhou',[t['name'] for t in tools(plugin_mode=True)])

    def test_existing_connection_and_creation_chain_inherits_mozhou_model(self):
        from configured_mcp import _app
        from connected_text_model import settings
        app=_app(self.bridge)
        value=self.bridge.plugin_mozhou(action='connection',source='codex',model='synthetic-current-model',**self.scope)
        self.assertFalse(value['credentials_copied'])
        self.assertEqual('synthetic-current-model',settings(app.root)['model'])
        with patch('task_conversation.configured_reply',return_value=dict(status='synthetic-accepted')):
            result=app.operation('create_project',dict(title='本书制作',requirement='合成插画任务',backend='auto'),ident='synthetic-create')
        project=self.bridge.store.get(result['result']['project_id'] if 'result' in result else result['project_id'])
        library=self.bridge.plugin_mozhou(**self.scope)
        self.assertEqual(project['mozhou_book']['library_id'],library['library_id'])

    def test_switch_stops_only_registered_embedded_clients(self):
        import mozhou_gateway
        class Client:
            mozhou_thread_id='synthetic-thread'
            mozhou_turn_id='synthetic-turn'
            def __init__(self):self.closed=False;self.requests=[]
            def write(self,value):self.requests.append(value)
            def close(self):self.closed=True;mozhou_gateway.unregister(self)
        own=Client();other=Client();mozhou_gateway.register(own)
        self.bridge.plugin_configure(False)
        self.assertTrue(own.closed)
        self.assertFalse(other.closed)
        self.assertEqual(own.requests[0]['method'],'turn/interrupt')
        self.bridge.plugin_configure(True)
        mozhou_gateway.ensure_running()


if __name__=='__main__':
    os.environ['YINGZAO_EMBEDDED_HOST']='mozhou'
    unittest.main(verbosity=2)
