from tests.recognition_fixture import fixture_recognition
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from PIL import Image
from production_host_bridge import ProductionBridge, tools
from configured_mcp import _app
from workbench_server import WorkbenchServer
from plugin_aesthetics import recover, operate, confirm_recovered_likes, analyze_batch, batch_status, reconcile_interrupted
from aesthetic_library import get, guidance, database


class PluginAestheticsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.install=Path(self.temp.name);self.root=self.install/'data'
        self.source=self.install/'SharedAesthetics-legacy-media-fixture';self.source.mkdir()
        out=io.BytesIO();Image.new('RGBA',(32,24),(20,30,40,99)).save(out,'PNG')
        self.data=out.getvalue();(self.source/'original.png').write_bytes(self.data)
        self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close);self.app=_app(self.bridge)

    def test_lossless_idempotent_recovery_is_not_analysis_or_preference(self):
        with patch('robot.Provider.call',side_effect=AssertionError('no model')):
            first=recover(self.root);again=recover(self.root)
        self.assertEqual(first['imported'],1);self.assertEqual(again['duplicates'],1)
        self.assertEqual((self.source/'original.png').read_bytes(),self.data)
        row=operate(self.app)['cases'][0]
        self.assertEqual(row['user_preference']['value'],'unknown')
        self.assertIsNone(row['analysis']);self.assertFalse(row['can_guide_generation'])
        self.assertEqual(guidance(self.root,'应用原审美素材'), '')
        self.assertEqual(Path(row['provenance']['original_path']),self.source/'original.png')

    def test_explicit_liked_and_feedback_use_current_source_and_revision(self):
        recover(self.root);self.assertEqual(confirm_recovered_likes(self.root,'本轮用户：全部喜欢')['changed'],1)
        self.assertEqual(confirm_recovered_likes(self.root,'本轮用户：全部喜欢')['changed'],0)
        row=operate(self.app)['cases'][0];self.assertEqual(row['user_preference']['value'],'liked')
        self.assertEqual(row['user_preference']['source_message_id'],'本轮用户：全部喜欢')
        changed=operate(self.app,action='feedback',ident=row['id'],text='只参考配色',expected_revision=row['revision'])
        self.assertEqual(changed['case']['revision'],row['revision']+1)
        with self.assertRaises(ValueError):operate(self.app,action='feedback',ident=row['id'],text='过期写入',expected_revision=row['revision'])

    def test_plugin_http_images_schema_and_no_cloud(self):
        recover(self.root)
        server=WorkbenchServer(self.root,core=self.app,plugin_mode=True,background_services=False).start();self.addCleanup(server.close)
        with patch('robot.Provider.call',side_effect=AssertionError('no model')):
            req=Request(server.url+'api/plugin/aesthetics',data=b'{"action":"list"}',headers={'Content-Type':'application/json','Origin':server.origin})
            data=json.load(urlopen(req));self.assertEqual(data['total'],1)
            self.assertEqual(urlopen(server.url+data['cases'][0]['original_url']).read(),self.data)
        self.assertIn('plugin_aesthetics',{r['name'] for r in tools(plugin_mode=True)})
        self.assertEqual(self.bridge.store.list(),[])

    def test_latest_extraction_orders_the_combined_library_before_pagination(self):
        from aesthetic_catalog import publish_value
        from aesthetic_library import _save
        from plugin_aesthetics import upload

        def case(name,color):
            output=io.BytesIO()
            Image.new('RGB',(24,24),color).save(output,'PNG')
            return upload(self.app,output.getvalue(),name)['case']

        older=case('older.png','red')
        newest=case('newest.png','blue')
        undated=case('undated.png','green')
        pending=case('pending.png','white')
        with database(self.root) as db:
            for row,stamp in ((newest,300),(older,100),(undated,None)):
                row.update(status='analyzed',analysis=dict(tags=['contrast']),
                           analysis_job=dict(status='completed',completed_at=stamp))
                _save(db,row)
        packaged=publish_value(dict(newest,id='package',analyzed_at=200,analysis_job=None))
        packaged.update(id='bundle:'+'a'*64,library_source='bundled',status='analyzed',
                        sha256='b'*64,scope='global',match_hashes=['b'*64])
        with patch('bundled_preferences.rows',return_value=[packaged]):
            operate(self.app,action='feedback',ident=older['id'],expected_revision=older['revision'],text='只参考配色')
            ids=[operate(self.app,offset=i,limit=1)['cases'][0]['id'] for i in range(5)]
            self.assertEqual(ids,[row['id'] for row in (newest,packaged,older,undated,pending)])
            self.assertEqual(operate(self.app)['cases'][0]['analyzed_at'],300)
            self.assertEqual(operate(self.app,status='not_analyzed')['cases'][0]['id'],pending['id'])

    def test_feed_read_failure_is_reported_separately_from_analysis(self):
        (self.root/'desktop-feed-status.json').write_text(json.dumps(dict(
            state='failed',source_kind='web',saved=0,duplicates=0,
            failed=[dict(message='HTTPS read failed')],cases=[],model_calls=0)),encoding='utf-8')
        data=operate(self.app)
        self.assertEqual(data['desktop_feed']['message'],'HTTPS read failed')
        self.assertEqual(data['desktop_feed']['failed'],1)
        self.assertEqual(data['pending'],0)
        self.assertEqual(data['model_calls'],0)

    def test_unknown_analysis_persists_and_never_redispatches_or_creates_projects(self):
        recover(self.root)
        config={'models':{'vision':'vision-fixture'},'text_mode':'responses'}
        with patch('configured_production.configuration',return_value=({},config)),patch('robot.Provider.call',side_effect=TimeoutError()) as call:
            result=analyze_batch(self.app,'本轮全部喜欢并分析')
            self.assertEqual(result['unknown'],1)
            again=analyze_batch(self.app,'本轮全部喜欢并分析')
        self.assertEqual(call.call_count,1);self.assertEqual(again['status'],'needs_attention')
        row=operate(self.app)['cases'][0];self.assertIsNone(row['analysis'])
        directory=Path(row['analysis_job']['request_directory'])
        self.assertTrue((directory/'request.json').is_file());self.assertTrue((directory/'state.json').is_file())
        self.assertEqual(self.bridge.store.list(),[])

    def test_success_is_validated_and_reused_with_usage(self):
        recover(self.root);confirm_recovered_likes(self.root,'真实本轮喜欢来源')
        value=dict(recognition=fixture_recognition(),observations={k:'可见局部设计细节' for k in ('palette','composition','lighting','materials','typography','motifs','density')},tags=['岩甲'],applications=['角色岩甲分层设计'],hypotheses=['局部冷光'])
        response=dict(output=[{'type':'message','content':[{'type':'output_text','text':'说明\n'+json.dumps(value,ensure_ascii=False)+'\n结束'}]}],usage={'input_tokens':12,'output_tokens':14})
        with patch('configured_production.configuration',return_value=({},dict(models={'vision':'vision-fixture'},text_mode='responses'))),patch('robot.Provider.call',return_value=response) as call:
            first=analyze_batch(self.app,'真实本轮分析来源');second=analyze_batch(self.app,'真实本轮分析来源')
        self.assertEqual(call.call_count,1);self.assertEqual(first['completed'],1);self.assertEqual(second['skipped'],1)
        row=operate(self.app)['cases'][0];self.assertTrue(row['can_guide_generation'])
        self.assertIn('岩甲',guidance(self.root,'岩甲'))
        saved=json.loads((Path(row['analysis_job']['request_directory'])/'state.json').read_text())
        self.assertEqual(saved['usage']['input_tokens'],12)

    def test_proven_dead_owner_is_quarantined_and_unsent_cases_continue(self):
        recover(self.root)
        first=operate(self.app)['cases'][0]
        folder=self.root/'memory/aesthetics/analysis-requests/old'
        folder.mkdir(parents=True)
        (folder/'state.json').write_text('{"status":"running"}')
        with database(self.root) as db:
            row=get(self.root,first['id']);row.update(status='analyzing',analysis_job=dict(id='f'*32,status='running',request_directory=str(folder),outcome='unknown'));from aesthetic_library import _save;_save(db,row);db.commit()
        journal=self.root/'memory/aesthetics/plugin-analysis-batch.json'
        journal.write_text(json.dumps(dict(status='running',pid=99999999,started=1,completed=0,total=2)))
        with patch('production_store._process_state',return_value=(False,None)):
            self.assertEqual(batch_status(self.root)['status'],'interrupted')
            self.assertEqual(len(reconcile_interrupted(self.root)['quarantined']),1)
        self.assertEqual(get(self.root,first['id'])['analysis_job']['status'],'uncertain')
        out=io.BytesIO();Image.new('RGB',(20,20),'red').save(out,'PNG');(self.source/'second.png').write_bytes(out.getvalue());recover(self.root)
        value=dict(recognition=fixture_recognition(),observations={k:'可见设计特征' for k in ('palette','composition','lighting','materials','typography','motifs','density')},tags=['红色'],applications=['红色强调区域'],hypotheses=[])
        response=dict(output=[{'type':'message','content':[{'type':'output_text','text':json.dumps(value)}]}])
        with patch('configured_production.configuration',return_value=({},dict(models={'vision':'vision-fixture'},text_mode='responses'))),patch('robot.Provider.call',return_value=response) as call:
            result=analyze_batch(self.app,'原授权',continue_unsubmitted=True)
        self.assertEqual(call.call_count,1);self.assertEqual(result['completed'],1);self.assertEqual(result['unknown'],1)
        self.assertEqual((folder/'interrupted-state.json').read_text().count('running'),1)


if __name__=='__main__':unittest.main()
