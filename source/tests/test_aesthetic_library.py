from tests.recognition_fixture import fixture_recognition
import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from workbench_core import Workbench
from production_host_bridge import ProductionBridge
from aesthetic_library import feed,get,search,image_path,feedback,guidance,FIELDS,validate_analysis
from aesthetic_learning import request_analysis


def analysis():
    return dict(recognition=fixture_recognition(),observations={key:'暗黑西幻，低饱和配色，留白较多' for key in FIELDS},
                tags=['暗黑西幻'],applications=['游戏界面'],hypotheses=['可能偏爱金属材质'])


class AestheticTests(unittest.TestCase):
    def setUp(self):
        enabled=patch('execution_policy.CONNECTED_MODEL_ENABLED',True);enabled.start();self.addCleanup(enabled.stop)
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Workbench(self.temp.name)
        self.pid=self.app.store.create('暗黑西幻界面','测试')['id'];self.app.select(project_id=self.pid)
        buffer=io.BytesIO();Image.new('RGBA',(1600,80),(21,15,32,128)).save(buffer,'PNG');self.data=buffer.getvalue()

    def fed(self,**kwargs):
        data=self.data
        if kwargs.get('project_id'):
            buffer=io.BytesIO()
            Image.new('RGBA',(1600,80),(len(kwargs['project_id']),15,32,128)).save(buffer,'PNG')
            data=buffer.getvalue()
        return feed(self.app.root,data,'参考.png','暗黑西幻',**kwargs)['case']

    def bridge(self,capabilities):
        bridge=ProductionBridge(self.temp.name);bridge.connect(capabilities);self.addCleanup(bridge.close);return bridge

    def test_original_and_alpha_preserved_preview_separate_dedup_and_scope(self):
        row=self.fed();self.assertEqual(image_path(self.app.root,row,False).read_bytes(),self.data)
        with Image.open(image_path(self.app.root,row)) as preview:
            self.assertEqual(preview.size,(1536,77));self.assertEqual(preview.getpixel((0,0))[3],128)
        duplicate=feed(self.app.root,self.data,'改名.png','暗黑西幻');self.assertTrue(duplicate['duplicate'])
        self.assertEqual(row['id'],duplicate['case']['id']);self.assertEqual(row['user_preference']['value'],'liked')
        other=self.fed(project_id='other');self.assertEqual(len(search(self.app.root)),1)
        with self.assertRaises(ValueError):get(self.app.root,other['id'],self.pid)
        self.assertEqual(len(search(self.app.root,project_id='other')),2)

    def test_duplicate_pixels_skip_cross_project_and_collection_after_compression(self):
        from aesthetic_library import compress_library,database
        row=self.fed(project_id=self.pid)
        compress_library(self.app.root)
        with database(self.app.root) as db:db.execute('DELETE FROM case_image_pixels')  # legacy library
        recoded=io.BytesIO()
        with Image.open(image_path(self.app.root,row,False)) as image:image.save(recoded,'WEBP',lossless=True,exact=True)
        repeated=feed(self.app.root,recoded.getvalue(),'同一张.webp','其他案例集')
        self.assertTrue(repeated['duplicate']);self.assertEqual(repeated['case']['id'],row['id'])
        self.assertEqual(len(search(self.app.root,project_id=self.pid)),1)

    def test_ordinary_import_does_not_become_liked_case(self):
        self.app.upload_image(self.data,'task.png');self.assertEqual(search(self.app.root),[])

    def test_existing_images_compress_without_changing_cases(self):
        from aesthetic_library import compress_library,delete
        from compression_pipeline import rgba
        row=self.fed();root=self.app.root
        old_preview=image_path(root,row);previous=old_preview.read_bytes()
        compress_library(root)
        packed=image_path(root,row);content=packed.read_bytes()
        self.assertLess(len(content),len(previous))
        self.assertEqual(rgba(content),rgba(previous));self.assertFalse(old_preview.exists())
        self.assertEqual(rgba(image_path(root,row,False).read_bytes()),rgba(self.data))
        compress_library(root)
        self.assertEqual(packed,image_path(root,row));self.assertEqual(content,packed.read_bytes())
        from aesthetic_library import database,_save
        clone=dict(row,id='legacy-duplicate',scope=self.pid)
        with database(root) as db:_save(db,clone)
        self.assertEqual(image_path(root,clone),packed)
        self.assertTrue(feed(root,self.data,'改名.png','暗黑西幻')['duplicate'])
        delete(root,row['id']);self.assertTrue(packed.exists())
        delete(root,clone['id'],self.pid);self.assertFalse(packed.exists())

    def test_bad_image_and_changed_preview_rejected(self):
        with self.assertRaises((ValueError,OSError)):feed(self.app.root,b'not image','bad.png')
        row=self.fed();image_path(self.app.root,row).write_bytes(b'changed')
        with self.assertRaises(ValueError):image_path(self.app.root,row)
        self.assertEqual(image_path(self.app.root,row,False).read_bytes(),self.data)

    def test_feedback_is_explicit_versioned_and_searchable(self):
        row=self.fed();changed=feedback(self.app.root,row['id'],'不喜欢按钮的金属质感',expected_revision=1)
        self.assertEqual(changed['feedback'][0]['source'],'explicit_user')
        self.assertEqual(changed['user_preference'],row['user_preference'])
        with self.assertRaises(ValueError):feedback(self.app.root,row['id'],'旧页面反馈',expected_revision=1)
        self.assertEqual(search(self.app.root,'金属')[0]['id'],row['id'])

    def test_analysis_schema_separates_hypotheses_and_rejects_negative_preference(self):
        result=validate_analysis(analysis());self.assertEqual(result['preference_hypotheses'][0]['status'],'unconfirmed')
        with self.assertRaises(ValueError):validate_analysis(dict(analysis(),user_dislikes=['金属']))

    def test_host_reads_original_job_and_commits_once_with_provenance(self):
        from aesthetic_library import compress_library
        bridge=self.bridge(['text','vision']);row=self.fed()
        with patch('robot.Provider.call',side_effect=AssertionError('no API fallback')):
            queued=request_analysis(self.app,row['id']);duplicate=request_analysis(self.app,row['id'])
            self.assertEqual(queued['job_id'],duplicate['job_id'])
            request=bridge.next_workbench_request();self.assertEqual(request['kind'],'aesthetic')
            self.assertEqual(Path(request['inputs']['image_path']),image_path(self.app.root,row))
            compress_library(self.app.root)
            self.assertEqual(Path(request['inputs']['image_path']),image_path(self.app.root,row))
            args=dict(request_id=request['id'],claim_token=request['claim_token'],status='completed',summary='已分析视觉特征',analysis=analysis())
            with self.assertRaises(ValueError):bridge.complete_workbench_request(**dict(args,claim_token='wrong'))
            with self.assertRaises(ValueError):bridge.complete_workbench_request(**dict(args,analysis=None))
            result=bridge.complete_workbench_request(**args);self.assertEqual(result,bridge.complete_workbench_request(**args))
            with self.assertRaises(ValueError):bridge.complete_workbench_request(**dict(args,analysis=dict(analysis(),tags=['不同结果'])))
        saved=get(self.app.root,row['id']);self.assertEqual(saved['status'],'analyzed')
        self.assertEqual(saved['analysis_job']['provenance']['backend'],'host_session')
        self.assertNotEqual(Path(request['inputs']['image_path']),image_path(self.app.root,saved))
        self.assertEqual(saved['revision'],2)
        feedback(self.app.root,row['id'],'不喜欢按钮的金属质感',expected_revision=2)
        prompt=guidance(self.app.root,'暗黑西幻',self.pid)
        self.assertIn('不喜欢按钮的金属质感',prompt);self.assertNotIn('可能偏爱金属材质',prompt)
        self.assertEqual(guidance(self.app.root,'完全无关xxxx',self.pid),'')

    def test_connected_text_only_never_falls_back_or_claims_vision_request(self):
        text=self.bridge(['text']);row=self.fed()
        with patch('configured_production.configuration',side_effect=AssertionError('must not load API')):
            self.assertEqual(request_analysis(self.app,row['id'])['status'],'needs_capability')
            vision=self.bridge(['text','vision']);request_analysis(self.app,row['id'])
            self.assertEqual(text.next_workbench_request()['status'],'idle')
            request=vision.next_workbench_request()
            vision.complete_workbench_request(request['id'],request['claim_token'],'needs_attention','看图工具暂不可用')
        self.assertEqual(get(self.app.root,row['id'])['status'],'needs_attention')
        self.assertTrue(request_analysis(self.app,row['id'])['idempotent'])

    def test_missing_configuration_keeps_positive_case_without_creating_request(self):
        row=self.fed()
        with patch('configured_production.text_readiness',return_value={'ready':False}):
            self.assertEqual(request_analysis(self.app,row['id'])['status'],'needs_configuration')
        self.assertIsNone(get(self.app.root,row['id'])['analysis_job'])

    def run_api(self,output=None,error=None,compressed=False):
        row=self.fed();calls=[]
        if compressed:
            from aesthetic_library import compress_library
            compress_library(self.app.root)
        def call(executor,path,payload):
            calls.append((path,payload))
            if error:raise error
            return {'output':[{'content':[{'type':'output_text','text':json.dumps(output or analysis())}]}],'usage':{'total_tokens':33}}
        with patch('host_connections.connections',return_value=[]),patch('configured_production.text_readiness',return_value={'ready':True}),patch('configured_production.configuration',return_value=({}, {'models':{'vision':'saved-vision'}})),patch('robot.Provider'),patch('budgeted_executor.BudgetedApiExecutor.call',call):
            result=request_analysis(self.app,row['id'])
            with self.app.lock:workers=list(self.app.workers)
            for worker in workers:worker.join(10);self.assertFalse(worker.is_alive())
            self.assertTrue(request_analysis(self.app,row['id'])['idempotent'])
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][1]['model'],'saved-vision')
        image=calls[0][1]['input'][0]['content'][1]['image_url']
        self.assertTrue(image.startswith('data:image/webp;base64,' if compressed else 'data:image/png;base64,'))
        self.assertEqual(result['status'],'started')
        return get(self.app.root,row['id'])

    def test_configured_api_uses_saved_vision_model_and_real_preview_once(self):
        row=self.run_api();self.assertEqual(row['status'],'analyzed')
        self.assertEqual(row['analysis_job']['provenance']['model'],'saved-vision')
        self.assertEqual(row['analysis_job']['provenance']['usage']['total_tokens'],33)
        self.assertEqual(image_path(self.app.root,row).suffix,'.webp')

    def test_configured_api_accepts_previously_compressed_reference(self):
        self.assertEqual(self.run_api(compressed=True)['status'],'analyzed')

    def test_uncertain_api_result_keeps_case_and_never_resends(self):
        error=RuntimeError('连接中断');error.outcome='unknown'
        row=self.run_api(error=error);self.assertEqual(row['status'],'uncertain')
        self.assertIsNone(row['analysis']);self.assertEqual(row['user_preference']['value'],'liked')

    def test_feature_choices_autosave_and_unselected_terms_are_removed_from_old_index(self):
        from aesthetic_library import database,preference_options,select_preference,select_all_preferences
        marker='plumglintmarker'
        result=analysis()
        result['hypotheses']=['可能吸引用户的是'+marker+'，尚未确认。','自然影像和线条']
        row=self.run_api(output=result)
        with database(self.app.root) as db:
            db.execute('INSERT OR IGNORE INTO case_terms VALUES (?,?)',(row['id'],marker))
            db.execute('PRAGMA user_version=0')
        self.assertEqual(search(self.app.root,marker),[])
        self.assertNotIn(marker,guidance(self.app.root,'暗黑西幻'))
        option=preference_options(get(self.app.root,row['id']))[0]
        self.assertEqual(option['text'],marker)
        liked=select_preference(self.app.root,row['id'],option['id'],'liked',None)
        self.assertEqual(search(self.app.root,marker)[0]['id'],row['id'])
        self.assertIn('"choice": "liked"',guidance(self.app.root,'暗黑西幻'))
        with self.assertRaisesRegex(ValueError,'更新'):
            select_all_preferences(self.app.root,row['id'],'disliked',row['revision'])
        disliked=select_all_preferences(self.app.root,row['id'],'disliked',liked['revision'])
        self.assertEqual(disliked['count'],2)
        self.assertEqual(search(self.app.root,marker),[])
        self.assertIn('"choice": "disliked"',guidance(self.app.root,'暗黑西幻'))
        select_preference(self.app.root,row['id'],option['id'],None,'disliked')
        choices=preference_options(get(self.app.root,row['id']))
        self.assertEqual([item['choice'] for item in choices],[None,'disliked'])

    def test_library_choice_updates_global_and_other_projects_without_pagination(self):
        from aesthetic_library import database,_save,preference_options,select_library_preferences
        cases=[self.fed(),self.fed(project_id=self.pid),self.fed(project_id='another-project')]
        with database(self.app.root) as db:
            for row in cases:
                row.update(status='analyzed',analysis=validate_analysis(analysis()))
                _save(db,row)
        saved=select_library_preferences(self.app.root,'liked')
        self.assertEqual(saved,dict(cases=3,options=3,changed=3))
        self.assertEqual(select_library_preferences(self.app.root,'liked')['changed'],0)
        self.assertEqual(select_library_preferences(self.app.root,'disliked')['changed'],3)
        for row in cases:
            current=get(self.app.root,row['id'],row['scope'])
            self.assertEqual(preference_options(current)[0]['choice'],'disliked')
            self.assertEqual(current['user_preference']['value'],'liked')

    def test_delete_removes_analysis_search_and_preview(self):
        from aesthetic_library import delete
        row=self.run_api()
        preview=image_path(self.app.root,row)
        original=image_path(self.app.root,row,False)
        self.assertTrue(search(self.app.root,'暗黑西幻',analyzed_only=True))
        self.assertTrue(delete(self.app.root,row['id'])['deleted'])
        self.assertFalse(search(self.app.root,'暗黑西幻'))
        self.assertFalse(preview.exists())
        self.assertFalse(original.exists())
        from aesthetic_library import database
        with database(self.app.root) as db:
            self.assertIsNotNone(db.execute('SELECT revision FROM case_tombstones WHERE id=?',(row['id'],)).fetchone())

    def test_deleted_while_connected_analysis_runs_cannot_reappear(self):
        from aesthetic_library import delete
        import threading
        entered,release=threading.Event(),threading.Event()
        row=self.fed()
        (self.app.root/'chat-model.json').write_text(json.dumps({'enabled':True,'model':'vision','vision_models':['vision']}))
        def call(executor,path,payload):
            self.assertTrue(executor.image.is_file())
            entered.set()
            if not release.wait(5):raise TimeoutError
            return {'output':[{'content':[{'type':'output_text','text':json.dumps(analysis())}]}]}
        with patch('connected_text_model.ConnectedTextExecutor.call',autospec=True,side_effect=call):
            self.assertEqual(request_analysis(self.app,row['id'])['status'],'started')
            try:
                self.assertTrue(entered.wait(5))
                delete(self.app.root,row['id'])
            finally:
                release.set()
                for worker in list(self.app.workers):worker.join(5)
        self.assertEqual(search(self.app.root,''),[])

    def test_task_center_shows_only_safe_analysis_retries(self):
        from aesthetic_library import database,_save
        from progress_hub import snapshot
        row=self.fed()
        job=dict(id='failed-vision',backend='connected_model',project_id=self.pid,status='needs_attention',
                 error='创建分析会话时请求被拒绝',outcome='not_sent',created_at=1)
        row.update(status='needs_attention',analysis_job=job)
        with database(self.app.root) as db:_save(db,row)
        hub=snapshot(self.app,quick=[],model_jobs=[],requests=[],gimp={})
        self.assertEqual(hub['counts']['attention'],1)
        card=next(item for item in hub['tasks'] if item['id']==job['id'])
        self.assertEqual(card['case_id'],row['id'])
        self.assertTrue(card['can_analyze'])
        job['outcome']='unknown'
        with database(self.app.root) as db:_save(db,row)
        hub=snapshot(self.app,quick=[],model_jobs=[],requests=[],gimp={})
        self.assertFalse(next(item for item in hub['tasks'] if item['id']==job['id'])['can_analyze'])

    def test_repair_runs_more_than_four_safe_analyses_without_waiting(self):
        import threading
        from aesthetic_library import database,_save
        from progress_hub import snapshot
        (self.app.root/'chat-model.json').write_text(json.dumps({'enabled':True,'model':'vision'}))
        ids=[]
        for index in range(7):
            buf=io.BytesIO()
            Image.new('RGB',(16,16),(index*30,50,60)).save(buf,'PNG')
            row=feed(self.app.root,buf.getvalue(),f'参考{index}.png')['case']
            row.update(status='needs_attention',analysis_job=dict(id='old-'+str(index),backend='connected_model',
                       project_id=self.pid,status='needs_attention',created_at=1,
                       outcome='unknown' if index==0 else 'not_sent'))
            with database(self.app.root) as db:_save(db,row)
            ids.append(row['id'])
        release=threading.Event();filled=threading.Event();lock=threading.Lock()
        calls=[];active=0;peak=0
        def call(executor,path,payload):
            nonlocal active,peak
            with lock:
                calls.append(executor.image);active+=1;peak=max(peak,active)
                if active==len(ids)-1:filled.set()
            try:
                if not release.wait(8):raise TimeoutError
                return {'output':[{'content':[{'type':'output_text','text':json.dumps(analysis())}]}]}
            finally:
                with lock:active-=1
        with patch('connected_text_model.ConnectedTextExecutor.call',autospec=True,side_effect=call):
            try:
                repair=self.app.operation('task_repair',{})
                self.assertEqual(repair['result'],dict(analysis=len(ids)-1,local=0,skipped=0))
                self.assertTrue(filled.wait(5))
                hub=snapshot(self.app,quick=[],model_jobs=[],requests=[],gimp={})
                self.assertEqual(hub['counts'],dict(running=6,waiting=0,attention=1))
                again=self.app.operation('task_repair',{})
                self.assertEqual(again['result']['analysis'],0)
            finally:
                release.set()
                for worker in list(self.app.workers):worker.join(8)
        self.assertEqual(len(set(calls)),len(ids)-1)
        self.assertEqual(peak,6)
        self.assertEqual(get(self.app.root,ids[0])['analysis_job']['id'],'old-0')
        self.assertTrue(all(get(self.app.root,ident)['status']=='analyzed' for ident in ids[1:]))


if __name__=='__main__':unittest.main()
