import hashlib,io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from plugin_aesthetics import upload
from aesthetic_library import database,get,_save,FIELDS
from reference_reanalysis import plan,status,run,queued,resume_unsent,reconcile_saved,prepare_host_inspection,commit_host_inspection
from tests.recognition_fixture import fixture_recognition

class ReanalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.bridge=ProductionBridge(self.root/'data');self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
        self.bridge.plugin_configure(True)
        raw=io.BytesIO();Image.new('RGB',(80,120),'gold').save(raw,'PNG');self.raw=raw.getvalue()
        self.case=upload(self.app,self.raw,'gold.png')['case']
        self.old=dict(observations={k:'旧版金色观察' for k in FIELDS},tags=['old'],applications=['old'],preference_hypotheses=[dict(text='局部金色线框',status='unconfirmed')])
        with database(self.app.root) as db:
            r=get(self.app.root,self.case['id']);r.update(analysis=self.old,status='analyzed',analysis_job=dict(id='old-job',status='completed'),user_preference=dict(value='liked',basis='explicit_user_click'),preference_choices={hashlib.sha256('局部金色线框'.encode()).hexdigest():'liked'})
            _save(db,r)
        self.bundle=self.root/'bundle';(self.bundle/'media').mkdir(parents=True);sha=hashlib.sha256(self.raw).hexdigest();(self.bundle/'media'/(sha+'.png')).write_bytes(self.raw)
        self.bundle_id='a'*64
        value=dict(id='original-bundle-case',name='Package reference',collection='Package',feedback=[],revision=1,analysis=self.old,case_feature_choices=[],media=[dict(kind='image',name='image.png',sha256=sha,bytes=len(self.raw))])
        (self.bundle/'catalog.json').write_text(json.dumps(dict(schema=1,entries=[dict(kind='aesthetic',record_id=self.bundle_id,value=value)])),encoding='utf-8')
        p=patch('aesthetic_catalog.folder',return_value=self.bundle);p.start();self.addCleanup(p.stop)
    def result(self):
        value=dict(observations={k:'新版可定位金色观察' for k in FIELDS},tags=['gold'],applications=['contrast'],hypotheses=[],recognition=fixture_recognition())
        return dict(output=[dict(content=[dict(type='output_text',text=json.dumps(value))])],codex_receipt=dict(thread_id='fixture',turn_id='fixture'),usage={})
    def test_full_reanalysis_dedupes_preserves_history_taste_and_package(self):
        from bundled_preferences import database as bundle_db,rows
        with bundle_db(self.app.root) as db:db.execute('INSERT INTO choices VALUES(?,?,?,?,?)',(self.bundle_id,3,1,'disliked','actual-click'))
        before=(self.bundle/'catalog.json').read_bytes();first=plan(self.app,'explicit-user-all');again=plan(self.app,'explicit-user-all')
        self.assertEqual(first['batch_id'],again['batch_id']);self.assertEqual(first['total'],1)
        self.assertEqual(len(first['items'][0]['targets']),2)
        with patch('connected_text_model.Client') as client,patch('robot.Provider.call',side_effect=AssertionError('No API')):
            c=client.return_value;c.models.return_value=dict(default_model='current-host',vision_models=['current-host']);c.generate.return_value=self.result()
            result=run(self.app,queued(self.app.root)[0]);self.assertEqual(result['state'],'completed');self.assertEqual(c.generate.call_count,1)
            self.assertEqual(run(self.app,result['id'])['state'],'completed');self.assertEqual(c.generate.call_count,1)
        row=get(self.app.root,self.case['id']);self.assertEqual(row['analysis']['recognition']['version'],2);self.assertEqual(row['user_preference']['value'],'liked')
        from aesthetic_library import confirmed_choices
        self.assertIn(dict(text='局部金色线框',choice='liked'),confirmed_choices(row))
        with database(self.app.root) as db:history=json.loads(db.execute('SELECT document FROM case_analysis_history').fetchone()[0])
        self.assertEqual(history['analysis'],self.old);self.assertEqual(history['analysis_job']['id'],'old-job')
        packaged=rows(self.app.root,include_hidden=True)[0];self.assertTrue(packaged['hidden']);self.assertEqual(packaged['user_preference']['value'],'disliked');self.assertEqual(packaged['analysis']['recognition']['version'],2)
        self.assertEqual(packaged['analyzed_at'],row['analysis_job']['completed_at'])
        self.assertEqual((self.bundle/'catalog.json').read_bytes(),before)
    def test_unknown_original_not_redispatched_and_duplicate_plan_rejected(self):
        with database(self.app.root) as db:
            r=get(self.app.root,self.case['id']);r['analysis_job']=dict(id='unknown-original',status='uncertain',outcome='unknown');_save(db,r)
        p=plan(self.app,'reanalysis-unknown');self.assertEqual(p['counts']['blocked'],1);self.assertEqual(queued(self.app.root),[])
        with patch('connected_text_model.Client',side_effect=AssertionError('must not dispatch')):self.assertEqual(run(self.app,p['items'][0]['id'])['state'],'blocked')
        self.assertEqual(get(self.app.root,self.case['id'])['analysis_job']['id'],'unknown-original')
    def test_failed_new_analysis_keeps_old_analysis_and_never_replays(self):
        p=plan(self.app,'reanalysis-failure');ident=p['items'][0]['id']
        with self.assertRaises(ValueError):plan(self.app,'different-operation-same-cases')
        with patch('connected_text_model.Client') as client:
            c=client.return_value;c.models.return_value=dict(default_model='current-host',vision_models=['current-host']);c.generate.side_effect=TimeoutError()
            self.assertEqual(run(self.app,ident)['state'],'uncertain');self.assertEqual(run(self.app,ident)['state'],'uncertain');self.assertEqual(c.generate.call_count,1)
        self.assertEqual(get(self.app.root,self.case['id'])['analysis'],self.old)
        self.assertEqual(resume_unsent(self.app,p['batch_id'],'环境已核对')['resumed'],[])
    def test_low_disk_never_claims_or_dispatches(self):
        from types import SimpleNamespace
        p=plan(self.app,'low-disk');ident=p['items'][0]['id']
        with patch('shutil.disk_usage',return_value=SimpleNamespace(free=0)),patch('connected_text_model.Client',side_effect=AssertionError('No model on full disk')):
            self.assertEqual(run(self.app,ident)['state'],'storage_full')
        self.assertEqual(queued(self.app.root),[ident])
    def test_only_proven_unsent_can_resume_after_environment_repair(self):
        p=plan(self.app,'unsent');ident=p['items'][0]['id']
        with patch('connected_text_model.Client') as client:
            c=client.return_value;c.models.return_value=dict(default_model='host',vision_models=[])
            self.assertEqual(run(self.app,ident)['state'],'needs_attention');c.generate.assert_not_called()
        self.assertEqual(resume_unsent(self.app,p['batch_id'],'宿主能力配置已修复')['resumed'],[ident])
        self.assertEqual(resume_unsent(self.app,p['batch_id'],'重复核对')['resumed'],[])
    def test_saved_original_response_recovers_locally_without_model(self):
        p=plan(self.app,'saved-response');ident=p['items'][0]['id']
        with patch('connected_text_model.Client') as client:
            c=client.return_value;c.models.return_value=dict(default_model='host',vision_models=['host']);c.generate.return_value=self.result()
            self.assertEqual(run(self.app,ident)['state'],'completed')
        with database(self.app.root) as db:
            job=json.loads(db.execute('SELECT document FROM reference_reanalysis_jobs WHERE id=?',(ident,)).fetchone()[0]);job['status']='running'
            db.execute('UPDATE reference_reanalysis_jobs SET document=? WHERE id=?',(json.dumps(job),ident))
            row=get(self.app.root,self.case['id']);row['analysis']=self.old;_save(db,row)
        with patch('production_store._process_state',return_value=(False,None)),patch('connected_text_model.Client',side_effect=AssertionError('No redispatch')):
            result=reconcile_saved(self.app,p['batch_id'])
        self.assertEqual(result['recovered'],[ident]);self.assertEqual(result['model_calls'],0)
        self.assertEqual(get(self.app.root,self.case['id'])['analysis']['recognition']['version'],2)
    def test_current_agent_can_inspect_without_replaying_original_unknown_request(self):
        with database(self.app.root) as db:
            row=get(self.app.root,self.case['id']);row['analysis_job']=dict(id='original-unknown',status='uncertain',outcome='unknown');_save(db,row)
        batch=plan(self.app,'explicit-reanalysis');parent=batch['items'][0]['id']
        with patch('connected_text_model.Client',side_effect=AssertionError('No model replay')):
            prepared=prepare_host_inspection(self.app,parent,'current-agent-actually-inspected')
            analysis=json.loads(self.result()['output'][0]['content'][0]['text'])
            result=commit_host_inspection(self.app,prepared['job_id'],analysis,prepared['inspection_sha256'],'current-agent-actually-inspected')
        self.assertEqual(result['original_request_status_preserved'],'blocked');self.assertEqual(result['model_calls'],0)
        check=status(self.app.root,batch['batch_id']);self.assertEqual(check['counts']['blocked'],1)
        self.assertEqual(check['coverage'],dict(total=2,completed=2));self.assertEqual(check['open_issues'],0);self.assertEqual(check['historical_preserved'],1)
        with database(self.app.root) as db:history=json.loads(db.execute('SELECT document FROM case_analysis_history').fetchone()[0])
        self.assertEqual(history['analysis_job']['id'],'original-unknown');self.assertEqual(history['analysis_job']['status'],'uncertain')

if __name__=='__main__':unittest.main()
