"""Dedicated 3D service contracts. All remote transport is mocked, no real keys."""
import copy,io,json,struct,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from PIL import Image
from errors import ProviderError
import model_service_settings as settings
import remote_model_jobs as jobs
from open_source_jobs import write,load,sha
from open_source_tools import digest


def glb(*,bad_index=False):
    binary=struct.pack('<9f3H',0,0,0,1,0,0,0,1,0,0,1,9 if bad_index else 2)
    doc={'asset':{'version':'2.0'},'buffers':[{'byteLength':len(binary)}],'bufferViews':[{'buffer':0,'byteOffset':0,'byteLength':36},{'buffer':0,'byteOffset':36,'byteLength':6}], 'accessors':[{'bufferView':0,'componentType':5126,'count':3,'type':'VEC3'},{'bufferView':1,'componentType':5123,'count':3,'type':'SCALAR'}], 'meshes':[{'primitives':[{'attributes':{'POSITION':0},'indices':1}]}]}
    raw=json.dumps(doc,separators=(',',':')).encode();raw+=b' '*((-len(raw))%4);binary+=b'\0'*((-len(binary))%4)
    return b'glTF'+struct.pack('<II',2,28+len(raw)+len(binary))+struct.pack('<II',len(raw),0x4e4f534a)+raw+struct.pack('<II',len(binary),0x004e4942)+binary

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.view=self.root/'front.png';Image.new('RGBA',(64,64),'red').save(self.view)
        self.rows=[dict(role='front',file='front.png',sha256=sha(self.view))]
        self.inspect=jobs.inspect_views(self.root,self.rows)
        self.manifest=dict(schema=1,views=self.rows,review=dict(kind='agent',status='approved',reviewer='final_reviewer',single_object_views=True,coherent_object=True,view_digest=self.inspect['view_digest']))
        self.values=dict(settings.DEFAULT,enabled=True,api_key='fixture-3d-secret')
        self.spec=jobs.request_spec(self.values,jobs.prepare_views(self.root,self.manifest));self.folder=self.root/'job'

class SettingsTests(Base):
    def test_independent_encrypted_storage_no_2d_read_or_plaintext(self):
        (self.root/'api-settings.json').write_text('untouched-2d-fixture')
        with patch('api_settings.load_api_settings',side_effect=AssertionError('never read 2D')):
            row=settings.save_settings(self.root,dict(enabled=True,api_key='fixture-3d-secret'))
            self.assertTrue(row['configured']);self.assertNotIn('api_key',row)
            self.assertEqual(settings.private_settings(self.root)['api_key'],'fixture-3d-secret')
        self.assertNotIn('fixture-3d-secret',settings.path_for(self.root).read_text());self.assertEqual((self.root/'api-settings.json').read_text(),'untouched-2d-fixture')
        with patch('model_service_settings._crypt',side_effect=AssertionError('public must not decrypt')):self.assertTrue(settings.public_settings(self.root)['configured'])
    def test_save_blank_retains_key_forget_deletes_and_invalid_values_fail(self):
        settings.save_settings(self.root,dict(api_key='fixture-3d-secret',enabled=True));settings.save_settings(self.root,dict(api_key='',texture_resolution='8k'))
        self.assertEqual(settings.private_settings(self.root)['api_key'],'fixture-3d-secret')
        for row in ({'enabled':1},{'provider':'other'},{'geometry_resolution':'4k'},{'texture_resolution':'auto'},{'api_key':'bad\nkey'}):
            with self.subTest(row=row),self.assertRaises(ValueError):settings.save_settings(self.root,row)
        settings.save_settings(self.root,{'forget_key':True});self.assertFalse(settings.public_settings(self.root)['configured'])
        with self.assertRaises(ValueError):settings.private_settings(self.root)
    def test_check_only_free_balance_get_and_no_secret_in_error(self):
        settings.save_settings(self.root,dict(api_key='fixture-3d-secret',enabled=True))
        with patch('remote_model_jobs.api_request',return_value={'balance':12.5}) as request:
            row=settings.check_settings(self.root);self.assertTrue(row['ok']);self.assertFalse(row['billable_task_started'])
            self.assertEqual(request.call_args.args[1:],('GET','/openapi/v1/balance'))
        with patch('remote_model_jobs.api_request',side_effect=jobs.RemoteRequestError('fixture-3d-secret',403)):
            row=settings.check_settings(self.root);self.assertEqual(row['http_status'],403);self.assertNotIn('fixture-3d-secret',json.dumps(row))
    def test_missing_key_never_requests(self):
        with patch('remote_model_jobs.api_request') as request:self.assertFalse(settings.check_settings(self.root)['ok']);request.assert_not_called()

    def test_concurrent_setting_change_invalidates_check_and_nonfinite_balance_rejected(self):
        settings.save_settings(self.root,dict(api_key='fixture-3d-secret',enabled=True))
        def changed(*args):
            settings.save_settings(self.root,dict(geometry_resolution='standard'));return {'balance':10}
        with patch('remote_model_jobs.api_request',side_effect=changed):self.assertEqual(settings.check_settings(self.root)['status'],'settings_changed')
        self.assertIsNone(settings.public_settings(self.root)['last_check'])
        for balance in (float('nan'),float('inf'),True,-1):
            with patch('remote_model_jobs.api_request',return_value={'balance':balance}):self.assertFalse(settings.check_settings(self.root)['ok'])

class ViewTests(Base):
    def test_approved_frozen_front_first_and_original_crop(self):
        self.assertEqual(jobs.prepare_views(self.root,self.manifest)[0]['role'],'front')
        original=self.root/'original.png';Image.new('RGBA',(128,64),'red').save(original)
        rows=[dict(self.rows[0],source=dict(file='original.png',sha256=sha(original),crop=[0,0,64,64]))]
        self.assertEqual(jobs.inspect_views(self.root,rows)['views'][0]['source']['crop'],[0,0,64,64])
        Image.new('RGBA',(64,64),'blue').save(self.view);rows[0]['sha256']=sha(self.view)
        with self.assertRaisesRegex(ValueError,'原像素'):jobs.inspect_views(self.root,rows)
    def test_unreviewed_changed_duplicate_or_wrong_order_rejected(self):
        for change in ({'review':{}},{'views':[dict(self.rows[0],role='back')]},{'views':self.rows*2},{'views':[dict(self.rows[0],sha256='0'*64)]}):
            with self.subTest(change=change),self.assertRaises(ValueError):jobs.prepare_views(self.root,dict(self.manifest,**change))
        self.assertEqual(self.inspect['status'],'needs_agent_review');self.assertEqual(self.inspect['model_calls'],0)
    def test_outside_workspace_and_changed_before_send_no_post(self):
        bad=dict(self.manifest,views=[dict(self.rows[0],file='../outside.png')])
        with self.assertRaises(ValueError):jobs.prepare_views(self.root,bad)
        Image.new('RGBA',(64,64),'blue').save(self.view)
        with self.assertRaises(ValueError):jobs.step(self.folder,self.root,self.values,self.spec,transport=Mock(side_effect=AssertionError('no request')))
        self.assertFalse((self.folder/'job.json').exists())

class JobTests(Base):
    def test_post_durable_before_send_then_only_poll_same_task(self):
        calls=[]
        def remote(values,method,path,payload=None):
            calls.append((method,path))
            if method=='POST':
                state=load(self.folder/'job.json');self.assertEqual(state['state'],'creating');self.assertTrue((self.folder/'request.json').is_file());self.assertEqual(payload['geometry_resolution'],'2k');return {'result':'task-123'}
            return {'id':'task-123','status':'SUCCEEDED','progress':100,'model_urls':{'glb':'https://assets.meshy.ai/model.glb?signature=fixture'},'consumed_credits':20}
        self.assertEqual(jobs.step(self.folder,self.root,self.values,self.spec,transport=remote)['state'],'accepted')
        self.assertEqual(jobs.step(self.folder,self.root,self.values,self.spec,transport=remote)['state'],'succeeded')
        self.assertEqual(calls,[('POST',jobs.CREATE),('GET',jobs.CREATE+'/task-123')]);self.assertNotIn('fixture-3d-secret',(self.folder/'request.json').read_text())
    def test_unknown_never_reposts_and_known_rejection_does_not_replay(self):
        for error,state in ((TimeoutError('secret'),'unknown'),(jobs.RemoteRequestError('x',500),'unknown'),(jobs.RemoteRequestError('x',403),'rejected')):
            with self.subTest(state=state):
                folder=self.root/str(len(list(self.root.iterdir())))
                transport=Mock(side_effect=error)
                for _ in range(2):
                    with self.assertRaises(ProviderError):jobs.step(folder,self.root,self.values,self.spec,transport=transport)
                transport.assert_called_once();self.assertEqual(load(folder/'job.json')['state'],state)
    def test_crash_before_create_response_never_reposts(self):
        def crash(*args):raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):jobs.step(self.folder,self.root,self.values,self.spec,transport=crash)
        with self.assertRaises(ProviderError):jobs.step(self.folder,self.root,self.values,self.spec,transport=Mock(side_effect=AssertionError('no replay')))
    def test_poll_failure_keeps_id_and_allows_get_only(self):
        jobs.step(self.folder,self.root,self.values,self.spec,transport=lambda *a:{'result':'task-123'})
        with self.assertRaises(ProviderError):jobs.step(self.folder,self.root,self.values,self.spec,transport=Mock(side_effect=TimeoutError()))
        def get(*args):self.assertEqual(args[1],'GET');return {'id':'task-123','status':'PENDING'}
        self.assertEqual(jobs.step(self.folder,self.root,self.values,self.spec,transport=get)['task_id'],'task-123')
        self.assertEqual(load(self.folder/'job.json')['create_dispatches'],1)
    def test_changed_input_precision_or_order_never_sends(self):
        jobs.step(self.folder,self.root,self.values,self.spec,transport=lambda *a:{'result':'task-123'})
        spec=copy.deepcopy(self.spec);spec['parameters']['geometry_resolution']='standard'
        with self.assertRaises(ValueError):jobs.step(self.folder,self.root,self.values,spec,transport=Mock(side_effect=AssertionError('no send')))
    def test_concurrent_local_lock_blocks_duplicate_dispatch(self):
        with jobs.job_lock(self.folder):
            with self.assertRaises(ProviderError):jobs.step(self.folder,self.root,self.values,self.spec,transport=Mock(side_effect=AssertionError('no duplicate')))
    def test_strict_api_paths_reject_traversal_no_network(self):
        with patch('provider_config.safe_opener',side_effect=AssertionError('no network')):
            for path in (jobs.CREATE+'/../balance',jobs.CREATE+'/x/y',jobs.CREATE+'/x?key=secret'):
                with self.assertRaises(ValueError):jobs.api_request(self.values,'GET',path)

class DownloadTests(Base):
    def ready(self):
        write(self.folder/'job.json',dict(state='succeeded',task_id='task-123',model_urls={'glb':'https://assets.meshy.ai/model.glb?signature=fixture'}))
    def test_download_without_auth_and_immutable_master(self):
        self.ready();client=Mock()
        def opened(request,**kw):
            self.assertNotIn('Authorization',request.headers);self.assertNotIn('Cookie',request.headers);return io.BytesIO(glb())
        client.open.side_effect=opened
        result=jobs.download_master(self.folder,opener=client);self.assertEqual(result['triangles'],1);self.assertFalse(result['game_verified']);self.assertEqual(load(self.folder/'job.json')['state'],'completed')
        self.assertEqual(jobs.download_master(self.folder,opener=client)['glb_sha256'],result['glb_sha256']);client.open.assert_called_once()
        (self.folder/'master.glb').write_bytes(b'changed')
        with self.assertRaises(ValueError):jobs.download_master(self.folder,opener=client)
    def test_download_failure_preserves_task_and_resume_not_purchase(self):
        self.ready();client=Mock();client.open.side_effect=TimeoutError()
        with self.assertRaises(ProviderError):jobs.download_master(self.folder,opener=client)
        self.assertEqual(load(self.folder/'job.json')['task_id'],'task-123');self.assertEqual(load(self.folder/'job.json')['state'],'succeeded')
        client.open.side_effect=lambda *a,**kw:io.BytesIO(glb());jobs.download_master(self.folder,opener=client)
    def test_private_http_credential_url_blocked_before_download(self):
        self.ready();client=Mock()
        for url in ('http://assets.meshy.ai/model.glb','https://127.0.0.1/a','https://user:pass@assets.meshy.ai/a'):
            state=load(self.folder/'job.json');state['model_urls']['glb']=url;write(self.folder/'job.json',state)
            with self.assertRaises(ValueError):jobs.download_master(self.folder,opener=client)
        client.open.assert_not_called()
    def test_invalid_glb_and_index_rejected(self):
        path=self.root/'test.glb'
        for raw in (b'not-model',glb()[:-1],glb(bad_index=True)):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):jobs.validate_master(path)
        path.write_bytes(glb());self.assertEqual(jobs.validate_master(path)['vertices'],3)

class EntryTests(unittest.TestCase):
    def setUp(self):
        from production_host_bridge import ProductionBridge
        from configured_mcp import _app
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.bridge=ProductionBridge(Path(self.tmp.name));self.addCleanup(self.bridge.close);self.bridge.connect(['text'],host={'id':'codex','name':'Codex'});self.app=_app(self.bridge)
    def test_new_remote_start_refuses_2d_planning_and_configuration(self):
        from configured_mcp import start
        with patch('configured_production.readiness',side_effect=AssertionError('no 2D read')),patch('configured_production.request_design') as plan:
            with self.assertRaisesRegex(ValueError,'专用3D'):start(self.bridge,'制作BOSS模型',settings={'model_backend':'meshy'},workflow_kind='models',idempotency_key='fixture-start')
            plan.assert_not_called()
        self.assertEqual(self.bridge.store.list(),[])
    def test_remote_continue_without_2d_config_uses_host_review_only(self):
        from production_engine import import_result
        from model_workflow import approve
        from configured_production import continue_production
        store=self.bridge.store;p=store.create('制作BOSS 3D模型');pid=p['id'];p=store.update_input(pid,requirement=p['requirement'],title=p['title'],style='',settings=dict(p['settings'],model_backend='meshy',image_backend='comfyui'))
        store.add_asset(pid,dict(name='BOSS',kind='illustration',prompt='参考',size='256x256'));aid=store.get(pid)['assets'][0]['id'];fixture=Path(self.tmp.name)/'source.png';Image.new('RGB',(64,64),'red').save(fixture);import_result(store,pid,aid,fixture);approve(store,pid,[aid],reviewer={'kind':'agent','name':'final_reviewer'})
        class InlineThread:
            def __init__(self,target,**kw):self.target=target
            def start(self):self.target()
            def join(self,timeout=None):pass
        with patch('configured_production.configuration',side_effect=AssertionError('no 2D credentials')),patch('connected_text_model.settings',side_effect=AssertionError('no chat binding')),patch('remote_model_workflow.preflight') as preflight,patch('model_workflow.run_models') as run,patch('configured_production.threading.Thread',InlineThread),patch('open_source_provider.apply',side_effect=AssertionError('no image backend')),patch('task_review.run_agent_review',side_effect=AssertionError('no 2D review')):
            result=continue_production(self.app,dict(project_id=pid,backend='configured_api'),'fixture-continue')
            self.assertEqual(result['status'],'started');preflight.assert_called_once();run.assert_called_once()
        self.assertEqual(self.app.configured_jobs[pid]['status'],'needs_review')
    def test_remote_preflight_failure_never_dispatches(self):
        from remote_model_workflow import preflight
        from production_engine import ProjectRunner
        pid=self.bridge.store.create('3D模型')['id']
        with patch('model_service_settings.private_settings',side_effect=ValueError('未配置')),patch('remote_model_jobs.api_request') as api:
            with self.assertRaisesRegex(ValueError,'未配置'):preflight(ProjectRunner(self.bridge.store,SimpleNamespace(config={},provider=None)),pid)
            api.assert_not_called()

    def test_complete_remote_pipeline_archives_master_and_resume_has_no_purchase(self):
        from production_engine import ProjectRunner,import_result
        from model_workflow import approve,current_model
        from remote_model_workflow import run
        from open_source_tools import DEFAULT
        store=self.bridge.store;p=store.create('制作BOSS 3D模型');pid=p['id']
        store.update_input(pid,requirement=p['requirement'],title=p['title'],style='',settings=dict(p['settings'],model_backend='meshy'))
        store.add_asset(pid,dict(name='BOSS',kind='illustration',prompt='参考',size='256x256'));aid=store.get(pid)['assets'][0]['id']
        fixture=Path(self.tmp.name)/'source.png';Image.new('RGB',(256,256),'red').save(fixture);import_result(store,pid,aid,fixture);approve(store,pid,[aid],reviewer={'kind':'agent','name':'final_reviewer'})
        rows=[dict(role='front',file=store.get(pid)['assets'][0]['versions'][0]['file'],sha256=sha(store.file(pid,store.get(pid)['assets'][0]['versions'][0]['file'])))]
        inspected=jobs.inspect_views(store.directory(pid),rows)
        manifest=dict(schema=1,views=rows,review=dict(kind='agent',status='approved',reviewer='final_reviewer',single_object_views=True,coherent_object=True,view_digest=inspected['view_digest']))
        store.change(pid,lambda doc:doc['assets'][0].update(model_views=manifest))
        calls=[]
        def transport(values,method,path,payload=None):
            calls.append(method)
            return {'result':'task-123'} if method=='POST' else {'id':'task-123','status':'SUCCEEDED','model_urls':{'glb':'https://assets.meshy.ai/model.glb'},'consumed_credits':20}
        client=Mock();client.open.side_effect=lambda *a,**kw:io.BytesIO(glb());download=jobs.download_master
        def local(folder,argv,request,**kw):
            self.assertIn('--background',argv);(folder/'model.blend').write_bytes(b'fixture-blend');Image.new('RGB',(64,64),'red').save(folder/'preview.png');write(folder/'blender-result.json',{'ok':True,'meshes':1});kw['output_check'](folder)
        runner=ProjectRunner(store,SimpleNamespace(config={'execution_backend':'configured_api','execution_kind':'remote_model'},provider=None))
        with patch('model_service_settings.private_settings',return_value=dict(settings.DEFAULT,enabled=True,api_key='fixture-3d-secret')),patch('remote_model_jobs.api_request',side_effect=transport),patch('remote_model_jobs.download_master',side_effect=lambda folder:download(folder,opener=client)),patch('remote_model_workflow.executable',return_value='fixture-blender.exe'),patch('open_source_tools.load',return_value=copy.deepcopy(DEFAULT)),patch('remote_model_workflow.local_process',side_effect=local),patch('remote_model_workflow.time.sleep'),patch('robot.Provider.call',side_effect=AssertionError('no 2D calls')),patch('robot.Provider.image',side_effect=AssertionError('no 2D images')):
            runner.exclusive(pid,lambda:run(runner,pid,[aid]));model=current_model(store.get(pid),store.get(pid)['assets'][0]);self.assertIsNotNone(model);self.assertEqual(model['external_usage']['consumed_credits'],20);self.assertFalse(model['master_report']['game_verified'])
            self.assertEqual(sha(store.file(pid,model['glb'])),model['sha256']['glb'])
            runner.exclusive(pid,lambda:run(runner,pid,[aid]));self.assertEqual(calls,['POST','GET'])

class HTTPTests(EntryTests):
    def setUp(self):
        super().setUp()
        from workbench_server import WorkbenchServer
        self.server=WorkbenchServer(self.bridge.data_root,core=self.app,background_services=False,plugin_mode=True).start();self.addCleanup(self.server.close)
    def post(self,path,body):return urlopen(Request(self.server.url+path,data=json.dumps(body).encode(),headers={'Origin':self.server.origin,'Content-Type':'application/json'}),timeout=5)
    def test_plugin_get_save_check_no_production_side_effects(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no 2D settings')),patch('remote_model_jobs.api_request',return_value={'balance':10}) as api:
            with urlopen(self.server.url+'api/model-service-settings',timeout=5) as response:row=json.load(response)
            self.assertEqual(row['status'],'disabled')
            with self.post('api/model-service-settings',{'enabled':True,'api_key':'fixture-3d-secret'}) as response:row=json.load(response)
            self.assertTrue(row['configured']);self.assertNotIn('fixture-3d-secret',json.dumps(row))
            with self.post('api/model-service-settings/check',{}) as response:self.assertTrue(json.load(response)['ok'])
            self.assertEqual(api.call_args.args[1:],('GET','/openapi/v1/balance'))
        self.assertFalse(self.bridge.store.list())
    def test_check_rejects_payload_and_parallel_request(self):
        with patch('remote_model_jobs.api_request') as api:
            with self.assertRaises(HTTPError) as caught:self.post('api/model-service-settings/check',{'api_key':'fixture'})
            self.assertEqual(caught.exception.code,400)
            self.server.model_check_lock.acquire()
            try:
                with self.assertRaises(HTTPError) as caught:self.post('api/model-service-settings/check',{})
                self.assertEqual(caught.exception.code,409)
            finally:self.server.model_check_lock.release()
            api.assert_not_called()

if __name__=='__main__':unittest.main()

