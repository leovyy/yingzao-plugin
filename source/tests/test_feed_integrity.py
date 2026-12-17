from tests.recognition_fixture import fixture_recognition
import io,json,tempfile,threading,unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from PIL import Image,PngImagePlugin
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from plugin_aesthetics import upload
from aesthetic_library import get,image_path,_normalized_pixels

def png(size=(180,240),metadata=False):
    out=io.BytesIO();info=PngImagePlugin.PngInfo()
    if metadata:info.add_text('Note','changed metadata')
    Image.new('RGBA',size,(70,100,120,99)).save(out,'PNG',pnginfo=info,compress_level=0)
    return out.getvalue()

class FeedIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
    def test_dedupe_before_compression_and_lossless_formats(self):
        raw=png();first=upload(self.app,raw,'first.png')['case']
        with patch('plugin_aesthetics._pack_reference',side_effect=AssertionError('duplicate must skip compression')):
            for name,data in [('renamed.png',raw),('metadata.png',png(metadata=True))]:
                result=upload(self.app,data,name,collection='another');self.assertTrue(result['duplicate']);self.assertEqual(result['case']['id'],first['id'])
            with Image.open(io.BytesIO(raw)) as im:
                out=io.BytesIO();im.save(out,'WEBP',lossless=True)
            self.assertTrue(upload(self.app,out.getvalue(),'other.webp')['duplicate'])
        row=get(self.root,first['id']);self.assertEqual((self.root/row['original']).read_bytes(),raw)
        with Image.open(image_path(self.root,row,False)) as packed,Image.open(io.BytesIO(raw)) as original:
            self.assertEqual(_normalized_pixels(packed)[1],_normalized_pixels(original)[1])
        self.assertLess(row['compression']['after'],row['compression']['before'])
        self.assertEqual(row['user_preference']['value'],'unknown')
    def test_other_private_scope_not_returned(self):
        a=self.bridge.store.create('private A')['id'];b=self.bridge.store.create('private B')['id']
        first=upload(self.app,png(),'a.png',project_id=a)
        second=upload(self.app,png(),'b.png',project_id=b)
        self.assertFalse(second['duplicate']);self.assertNotEqual(first['case']['id'],second['case']['id'])
    def test_host_workflow_without_api_is_real_and_idempotent(self):
        self.bridge.plugin_configure(True)
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no credentials')),patch('configured_mcp.start',side_effect=AssertionError('no API')),patch('api_plugin.show_task',return_value={'display_status':'fixture_not_displayed'}):
            first=self.bridge.plugin_create(requirement='design a cat',request_id='one',kind='image')
            second=self.bridge.plugin_create(requirement='design a cat',request_id='one',kind='image')
        self.assertEqual(first['status'],'host_workflow_ready');self.assertEqual(first['project_id'],second['project_id']);self.assertTrue(second['idempotent'])
        self.assertEqual(self.bridge.store.get(first['project_id'])['api_plugin']['route'],'host_session')
        self.assertFalse(first['credentials_loaded']);self.assertFalse(first['dispatched'])
        with self.assertRaises(ValueError):self.bridge.plugin_create(requirement='different',request_id='one')
    def test_three_different_images_really_overlap_and_unknown_does_not_block(self):
        from desktop_settings import update
        from automatic_reference_analysis import tick
        from ledger import LedgerStore
        self.bridge.plugin_configure(True);self.bridge.plugin_settings_update({'use_internal_api':True})
        update(self.root,{'analysis_backend':'internal_api'})
        ids=[upload(self.app,png((40+i,60)),str(i)+'.png')['case']['id'] for i in range(3)]
        config=dict(live_available=True,models={'vision':'vision-fixture'},text_mode='responses',base_url='https://fixture.invalid',assistant_api={'enabled':False},config_error='')
        barrier=threading.Barrier(3);active=0;maximum=0;guard=threading.Lock()
        from aesthetic_library import FIELDS
        text=json.dumps(dict(recognition=fixture_recognition(),observations={k:'visible shape' for k in FIELDS},tags=['shape'],applications=['layering'],hypotheses=[]))
        def provider(*args):
            nonlocal active,maximum
            with guard:active+=1;maximum=max(maximum,active)
            barrier.wait(5)
            with guard:active-=1
            return dict(output=[dict(type='message',content=[dict(type='output_text',text=text)])],usage={})
        with patch('configured_production.configuration',return_value=({},config)),patch('robot.Provider.call',side_effect=provider) as call,ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(lambda ident:tick(self.app,case_id=ident),ids))
        self.assertEqual(maximum,3);self.assertEqual(call.call_count,3)
        self.assertTrue(all(r['state']=='completed' for r in results));self.assertEqual(len(LedgerStore(self.root).rows()),3)
        another=upload(self.app,png((70,80)),'unknown.png')['case']['id']
        with patch('configured_production.configuration',return_value=({},config)),patch('robot.Provider.call',side_effect=TimeoutError()) as call:
            self.assertEqual(tick(self.app,case_id=another)['state'],'needs_attention')
            tick(self.app,case_id=another);self.assertEqual(call.call_count,1)
        fresh=upload(self.app,png((71,80)),'fresh.png')['case']['id']
        with patch('configured_production.configuration',return_value=({},config)),patch('robot.Provider.call',return_value=dict(output=[dict(type='message',content=[dict(type='output_text',text=text)])],usage={})) as call:
            self.assertEqual(tick(self.app,case_id=fresh)['state'],'completed');self.assertEqual(call.call_count,1)

if __name__=='__main__':unittest.main()
