from tests.recognition_fixture import fixture_recognition
import base64,io,json,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from api_plugin import configure,configure_internal_api
from plugin_aesthetics import upload,operate,upgrade_reference
from aesthetic_library import FIELDS,get,image_path
from automatic_reference_analysis import tick,snapshot
from workbench_server import WorkbenchServer
from web_image_drop import fetch_reference

def png(size):
    out=io.BytesIO();Image.new('RGB',size,(30,70,100)).save(out,'PNG');return out.getvalue()
def response():
    value=dict(recognition=fixture_recognition(),observations={key:'可见深色底与金属边框' for key in FIELDS},tags=['深色金属'],applications=['用于界面层级与局部强调'],hypotheses=['环形组件与局部亮色'])
    return dict(output=[dict(type='message',content=[dict(type='output_text',text=json.dumps(value))])],usage={})

class AutomaticReferenceTests(unittest.TestCase):
    def test_large_reference_sends_labelled_details_in_same_request(self):
        row=upload(self.app,png((2200,2300)),'large-reference.png')['case']
        with patch('robot.Provider.call',return_value=response()) as call:
            self.assertEqual(tick(self.app)['state'],'completed')
        self.assertEqual(call.call_count,1)
        payload=call.call_args.args[1]
        self.assertEqual(sum(c['type']=='input_image' for c in payload['input'][0]['content']),5)
        self.assertIn('坐标仍基于第一张完整图',payload['instructions'])
        saved=get(self.root,row['id']);request=json.loads((Path(saved['analysis_job']['request_directory'])/'request.json').read_text(encoding='utf-8'))
        self.assertEqual(request['recognition_version'],2);self.assertEqual(len(request['detail_views']),4)
        self.assertEqual(saved['analysis']['recognition']['version'],2)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()/'data'
        self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
        configure(self.app,True);configure_internal_api(self.app,True)
        from desktop_settings import update
        update(self.root,{'analysis_backend':'internal_api'})
        config=dict(live_available=True,models={'vision':'vision-fixture'},text_mode='responses',base_url='https://api.openai.com/v1',assistant_api={'enabled':False},config_error='')
        self.config=patch('configured_production.configuration',return_value=({'OPENAI_API_KEY':'fixture'},config));self.config.start();self.addCleanup(self.config.stop)

    def test_codex_agent_works_with_internal_api_off_and_does_not_read_api_credentials(self):
        from desktop_settings import update
        update(self.root,{'analysis_backend':'codex_agent'});configure_internal_api(self.app,False)
        row=upload(self.app,png((90,160)),'reference.png')['case']
        with patch('configured_production.configuration',side_effect=AssertionError('Host path must not load API credentials')),patch('connected_text_model.Client') as client,patch('robot.Provider.call',side_effect=AssertionError('No API fallback')):
            instance=client.return_value;instance.models.return_value={'default_model':'host-selected','vision_models':['host-selected']};instance.generate.return_value=response()
            self.assertEqual(tick(self.app)['state'],'completed');self.assertEqual(tick(self.app)['state'],'idle')
            client.assert_called_once_with(self.root,reference_analysis=True);self.assertEqual(instance.generate.call_count,1)
            self.assertEqual(instance.generate.call_args.args[0],'host-selected')
            with Image.open(instance.generate.call_args.kwargs['image']) as image:self.assertEqual(image.size,(90,160))
        self.assertEqual(get(self.root,row['id'])['analysis_job']['backend'],'codex_agent')

    def test_only_proven_missing_host_capability_allows_enabled_api_fallback(self):
        from desktop_settings import update
        update(self.root,{'analysis_backend':'codex_agent'});upload(self.app,png((90,160)),'reference.png')
        with patch('connected_text_model.Client') as client,patch('robot.Provider.call',return_value=response()) as api:
            instance=client.return_value;instance.models.return_value={'default_model':'text-only','vision_models':[]}
            self.assertEqual(tick(self.app)['state'],'completed');self.assertEqual(api.call_count,1);instance.generate.assert_not_called()

    def test_host_timeout_does_not_switch_to_api_or_repeat(self):
        from desktop_settings import update
        update(self.root,{'analysis_backend':'codex_agent'});row=upload(self.app,png((90,160)),'reference.png')['case']
        with patch('connected_text_model.Client') as client,patch('robot.Provider.call') as api:
            instance=client.return_value;instance.models.return_value={'default_model':'host-selected','vision_models':['host-selected']};instance.generate.side_effect=TimeoutError()
            self.assertEqual(tick(self.app)['state'],'needs_attention');self.assertEqual(tick(self.app)['state'],'needs_attention')
            self.assertEqual(instance.generate.call_count,1);api.assert_not_called()
        self.assertEqual(get(self.root,row['id'])['analysis_job']['outcome'],'unknown')

    def test_unknown_host_capability_is_not_treated_as_permission_for_api(self):
        from desktop_settings import update
        update(self.root,{'analysis_backend':'codex_agent'});row=upload(self.app,png((90,160)),'reference.png')['case']
        with patch('connected_text_model.Client') as client,patch('robot.Provider.call') as api:
            instance=client.return_value;instance.models.return_value={'default_model':'host-selected','vision_models':[],'vision_capabilities_known':{'host-selected':False}}
            self.assertEqual(tick(self.app)['state'],'host_unavailable');instance.generate.assert_not_called();api.assert_not_called()
        self.assertIsNone(get(self.root,row['id'])['analysis_job'])

    def test_saved_reference_automatically_analyzes_original_once_without_invented_preference(self):
        row=upload(self.app,png((900,1600)),'reference.png')['case']
        def inspect(path,payload):
            self.assertEqual(path,'responses');part=payload['input'][0]['content'][1]
            raw=base64.b64decode(part['image_url'].split(',',1)[1])
            with Image.open(io.BytesIO(raw)) as im:self.assertEqual((im.format,im.size),('PNG',(900,1600)))
            self.assertNotIn('用户已在本轮明确全部喜欢',payload['instructions']);return response()
        with patch('robot.Provider.call',side_effect=inspect) as call:
            self.assertEqual(tick(self.app)['state'],'completed');self.assertEqual(tick(self.app)['state'],'idle')
        self.assertEqual(call.call_count,1);saved=get(self.root,row['id']);self.assertEqual(saved['status'],'analyzed')
        self.assertEqual(saved['user_preference']['value'],'unknown');self.assertEqual(snapshot(self.root)['completed'],1)
        self.assertTrue(operate(self.app,action='recall',query='深色金属')['aesthetic_examples'])

    def test_internal_api_off_waits_then_resumes_without_reupload(self):
        row=upload(self.app,png((50,80)),'ref.png')['case'];configure_internal_api(self.app,False)
        with patch('robot.Provider.call',return_value=response()) as call:
            self.assertEqual(tick(self.app)['state'],'internal_api_disabled');self.assertEqual(call.call_count,0)
            self.assertIsNone(get(self.root,row['id'])['analysis_job']);configure_internal_api(self.app,True)
            self.assertEqual(tick(self.app)['state'],'completed');self.assertEqual(call.call_count,1)

    def test_image_only_configuration_prompts_once_and_valid_settings_resume(self):
        row=upload(self.app,png((50,80)),'ref.png')['case'];prompts=[]
        bad=dict(live_available=True,models={'vision':'gpt-image-2.5-sunburst'},text_mode='responses',assistant_api={'enabled':False})
        with patch('configured_production.configuration',return_value=({},bad)),patch('robot.Provider.call') as call:
            for _ in range(2):self.assertEqual(tick(self.app,on_configuration_required=lambda:prompts.append(True))['state'],'configuration_required')
            call.assert_not_called()
        self.assertEqual(len(prompts),1);self.assertIsNone(get(self.root,row['id'])['analysis_job'])
        with patch('robot.Provider.call',return_value=response()) as call:self.assertEqual(tick(self.app)['state'],'completed');self.assertEqual(call.call_count,1)

    def test_unknown_request_is_retained_and_not_replayed(self):
        row=upload(self.app,png((50,80)),'ref.png')['case']
        with patch('robot.Provider.call',side_effect=TimeoutError()) as call:
            self.assertEqual(tick(self.app)['state'],'needs_attention');self.assertEqual(tick(self.app)['state'],'needs_attention')
        self.assertEqual(call.call_count,1);saved=get(self.root,row['id']);self.assertEqual(saved['analysis_job']['outcome'],'unknown');self.assertIsNone(saved['analysis'])

    def test_background_server_starts_without_analysis_button_and_duplicate_does_not_resend(self):
        entered=threading.Event();release=threading.Event()
        def pending(*args):entered.set();self.assertTrue(release.wait(10));return response()
        with patch('robot.Provider.call',side_effect=pending) as call:
            server=WorkbenchServer(self.root,core=self.app,plugin_mode=True,background_services=False,automatic_analysis=True).start()
            try:
                def send():
                    req=Request(server.url+'api/plugin/aesthetics/upload',data=png((50,80)),headers={'Origin':server.origin,'Content-Type':'image/png','X-Image-Name':'fixture.png'})
                    with urlopen(req,timeout=3) as reply:return json.load(reply)
                first=send();self.assertTrue(entered.wait(5));again=send();self.assertTrue(again['duplicate']);self.assertFalse(release.is_set())
                release.set();deadline=time.monotonic()+5
                while not get(self.root,first['case']['id']).get('analysis') and time.monotonic()<deadline:time.sleep(.05)
                self.assertEqual(get(self.root,first['case']['id'])['status'],'analyzed');self.assertEqual(call.call_count,1)
            finally:release.set();server.close()

    def test_pinterest_original_variant_and_fallback_use_actual_pixels(self):
        url='https://i.pinimg.com/236x/58/aa/c3/58aac32039a7f7b60bb87c88b1573ae1.jpg';attempts=[]
        with tempfile.TemporaryDirectory() as folder:
            def fetch(actual,target,stop=None):
                attempts.append(actual)
                if '/originals/' in actual:raise ValueError('unavailable')
                p=Path(target)/'source.png';p.write_bytes(png((564,1001)));return dict(path=str(p),source_url=actual)
            with patch('web_image_drop.fetch_image',side_effect=fetch):result=fetch_reference(url,folder)
            self.assertIn('/originals/',attempts[0]);self.assertIn('/736x/',attempts[1]);self.assertEqual(result['size'],[564,1001]);self.assertEqual(result['dragged_url'],url)

    def test_upgrade_keeps_case_identity_feedback_and_previous_original(self):
        url='https://i.pinimg.com/236x/58/aa/c3/58aac32039a7f7b60bb87c88b1573ae1.jpg'
        row=upload(self.app,png((236,419)),'old.png',source_url=url)['case'];old=image_path(self.root,row,False);old_bytes=old.read_bytes()
        operate(self.app,action='like',ident=row['id'],expected_revision=1,source_id='explicit-test-click')
        def fetch(actual,folder):
            p=Path(folder)/'hq.png';p.write_bytes(png((564,1001)));return dict(path=str(p),source_url=actual.replace('/236x/','/originals/'))
        with patch('web_image_drop.fetch_reference',side_effect=fetch):saved=upgrade_reference(self.root,row['id'])
        self.assertTrue(saved['upgraded']);new=saved['case'];self.assertEqual(new['id'],row['id']);self.assertEqual(new['size'],[564,1001])
        self.assertEqual(new['user_preference']['value'],'liked');self.assertEqual(old.read_bytes(),old_bytes);self.assertEqual(operate(self.app)['total'],1)
        self.assertEqual(new['provenance']['retained_previous_sources'][0]['sha256'],row['sha256'])
