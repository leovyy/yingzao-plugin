import ctypes as C
import hashlib,io,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from PIL import Image
from configured_mcp import _app
from production_host_bridge import ProductionBridge
from workbench_server import WorkbenchServer
from plugin_aesthetics import operate
from plugin_desktop import feed_images,install_image_drop
from local_http_proxy import _browser_proxies,_http_proxy,reference_model_environment
from web_image_drop import _image_connection


class BrowserProxyTests(unittest.TestCase):
    def test_reference_model_proxy_is_scoped_and_preserves_bypasses(self):
        with patch('local_http_proxy.urllib.request.getproxies_environment',return_value={'no':'.example.org'}), \
             patch('local_http_proxy._verified_loopback_proxy',return_value='http://127.0.0.1:17401') as probe:
            before=dict(os.environ)
            env=reference_model_environment()
            self.assertEqual(dict(os.environ),before)
        self.assertEqual(probe.call_args.args[0],'chatgpt.com')
        self.assertEqual(env['HTTPS_PROXY'],'http://127.0.0.1:17401')
        self.assertEqual(env['HTTP_PROXY'],env['HTTPS_PROXY'])
        self.assertEqual(env['NO_PROXY'],'.example.org,localhost,127.0.0.1,::1')

    def test_reference_model_keeps_existing_environment_proxy(self):
        with patch('local_http_proxy.urllib.request.getproxies_environment',return_value={'https':'http://configured.example:8080'}), \
             patch('local_http_proxy._verified_loopback_proxy') as probe:
            self.assertIsNone(reference_model_environment())
        probe.assert_not_called()

    @unittest.skipUnless(os.name=='nt','Browser launch discovery uses Windows process metadata')
    def test_discovers_only_loopback_http_browser_proxy(self):
        _browser_proxies.cache_clear()
        self.addCleanup(_browser_proxies.cache_clear)
        flags='http=127.0.0.1:17400;https=http://127.0.0.1:17401\nhttp://outside.example:8080\nsocks5://localhost:17402\n'
        with patch('local_http_proxy.subprocess.run',return_value=Mock(stdout=flags)) as run:
            self.assertEqual(_browser_proxies(1),(('127.0.0.1',17401),))
            self.assertEqual(_browser_proxies(1),(('127.0.0.1',17401),))
        run.assert_called_once()
        self.assertIsNone(_http_proxy('http://user:pass@localhost:7890',local_only=True))

    def test_dead_proxy_falls_through_to_working_proxy_with_tls(self):
        import ssl
        conn=_image_connection('i.pinimg.com',10)
        dead=Mock()
        dead.connect.side_effect=TimeoutError()
        working=Mock()
        with patch('web_image_drop.candidate_proxy_endpoints',return_value=(('127.0.0.1',1),('127.0.0.1',2))), \
             patch('web_image_drop.http.client.HTTPSConnection',side_effect=[dead,working]) as factory:
            conn.connect()
        dead.close.assert_called_once()
        working.set_tunnel.assert_called_once_with('i.pinimg.com',443)
        self.assertIs(conn.sock,working.sock)
        self.assertTrue(factory.call_args.kwargs['context'].check_hostname)
        self.assertEqual(factory.call_args.kwargs['context'].verify_mode,ssl.CERT_REQUIRED)

    def test_unavailable_proxy_uses_pinned_direct_and_unrelated_hosts_never_discover(self):
        conn=_image_connection('i.pinimg.com',10)
        dead=Mock()
        dead.connect.side_effect=OSError()
        with patch('web_image_drop.candidate_proxy_endpoints',return_value=(('127.0.0.1',1),)) as discovery, \
             patch('web_image_drop.http.client.HTTPSConnection',return_value=dead), \
             patch('provider_config.PublicHTTPSConnection') as direct:
            conn.connect()
            outside=_image_connection('outside.example',10)
        discovery.assert_called_once_with('i.pinimg.com')
        direct.return_value.connect.assert_called_once()
        self.assertIs(conn.sock,direct.return_value.sock)
        self.assertIs(outside,direct.return_value)


class DesktopFeedTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name).resolve();self.root=self.base/'data'
        self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
        self.server=WorkbenchServer(self.root,core=self.app,plugin_mode=True,background_services=False).start();self.addCleanup(self.server.close)
        self.ui=patch('plugin_runtime.open_ui',return_value={'url':self.server.url});self.ui.start();self.addCleanup(self.ui.stop)
        self.models=patch('robot.Provider.call',side_effect=AssertionError('Desktop intake must not invent a vision analysis'));self.models.start();self.addCleanup(self.models.stop)
        out=io.BytesIO();Image.new('RGB',(24,16),(50,80,20)).save(out,'PNG');self.raw=out.getvalue()
        self.file=self.base/'original.png';self.file.write_bytes(self.raw)

    def test_file_intake_and_repeat_share_original_store(self):
        first=feed_images(self.root,paths=[str(self.file)]);again=feed_images(self.root,paths=[str(self.file)])
        self.assertEqual((first['state'],first['saved'],again['duplicates']),('saved',1,1))
        rows=operate(self.app)['cases'];self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['sha256'],hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(rows[0]['user_preference']['value'],'unknown');self.assertFalse(rows[0]['can_guide_generation'])
        self.assertEqual((self.root/'desktop-feed-status.json').read_text(encoding='utf-8').count('not_analyzed'),1)

    def test_browser_html_reaches_http_upload_preserves_source_and_cleans_download(self):
        url='https://i.pinimg.com/736x/example.png';downloads=[]
        def download(actual,folder):
            self.assertEqual(actual,url);p=Path(folder)/'image.png';p.write_bytes(self.raw);downloads.append(p)
            return dict(path=str(p),source_url=actual)
        payload={'html':f'Version:1.0\r\nSourceURL:https://www.pinterest.com/\r\n<!--StartFragment--><a href="https://www.pinterest.com/pin/123/"><img src="{url}"></a><!--EndFragment-->','url':'https://www.pinterest.com/pin/123/'}
        with patch('web_image_drop.fetch_image',side_effect=download):result=feed_images(self.root,payload=payload)
        self.assertEqual((result['state'],result['saved']),('saved',1));self.assertFalse(downloads[0].exists())
        row=operate(self.app)['cases'][0];self.assertEqual(row['provenance']['source_url'],url)
        self.assertEqual(row['sha256'],hashlib.sha256(self.raw).hexdigest());self.assertIsNone(row['analysis'])

    def test_partial_batch_keeps_saved_receipt_and_retry_deduplicates(self):
        missing=self.base/'missing.png';result=feed_images(self.root,paths=[str(self.file),str(missing)])
        self.assertEqual((result['state'],result['saved'],len(result['failed'])),('partial',1,1))
        self.assertEqual(len(operate(self.app)['cases']),1)
        again=feed_images(self.root,paths=[str(self.file)]);self.assertEqual(again['duplicates'],1)

    def test_unsupported_link_produces_visible_failure_receipt(self):
        result=feed_images(self.root,payload={'url':'http://localhost/private.png'})
        self.assertEqual(result['state'],'failed');self.assertTrue(result['failed'][0]['message'])
        self.assertEqual(operate(self.app)['total'],0)
        stored=json.loads((self.root/'desktop-feed-status.json').read_text(encoding='utf-8'))
        self.assertEqual(stored['state'],'failed');self.assertEqual(stored['model_calls'],0)

    @unittest.skipUnless(os.name=='nt','Actual Windows OLE HGLOBAL and Tk registration required')
    def test_actual_ole_html_and_url_callbacks_dispatch_to_local_intake(self):
        import tkinter as tk
        from ctypes import wintypes as W
        from ole_files import ComObject,DATA,HR,PTR,DWORD,FORMATETC,STGMEDIUM
        window=tk.Tk();window.withdraw();window.update();self.addCleanup(window.destroy)
        received=[]
        def event(kind,value):
            if kind=='web_drop':received.append(feed_images(self.root,payload=value[0]))
        target=install_image_drop(window,event);self.addCleanup(target.close)
        self.assertEqual(len(target.handles),2)
        kernel=C.WinDLL('kernel32');kernel.GlobalAlloc.argtypes=[W.UINT,C.c_size_t];kernel.GlobalAlloc.restype=PTR
        kernel.GlobalLock.argtypes=[PTR];kernel.GlobalLock.restype=PTR;kernel.GlobalUnlock.argtypes=[PTR]
        url='https://i.pinimg.com/736x/example.png'
        class BrowserData(ComObject):
            def __init__(self,number,raw):
                super().__init__(DATA)
                def query(this,fmt):return 0 if fmt.contents.cfFormat==number else -2147221404
                def get(this,fmt,medium):
                    if query(this,fmt):return -2147221404
                    handle=kernel.GlobalAlloc(2,len(raw));pointer=kernel.GlobalLock(handle);C.memmove(pointer,raw,len(raw));kernel.GlobalUnlock(handle)
                    medium.contents.tymed=1;medium.contents.handle=handle;medium.contents.release=None;return 0
                self.build([(HR,(C.POINTER(FORMATETC),C.POINTER(STGMEDIUM)),get),(HR,(PTR,PTR),lambda *a:-2147467263),(HR,(C.POINTER(FORMATETC),),query)])
        def download(actual,folder):
            self.assertEqual(actual,url);p=Path(folder)/'download.png';p.write_bytes(self.raw);return dict(path=str(p),source_url=actual)
        with patch('web_image_drop.fetch_image',side_effect=download):
            for kind,text in [('html',f'<!--StartFragment--><img src="{url}"><!--EndFragment-->'),('url_w',url)]:
                number=next(n for n,k in target.formats if k==kind)
                data=BrowserData(number,(text+'\0').encode('utf-16-le' if kind.endswith('_w') else 'utf-8'))
                effect=DWORD(1);self.assertEqual(target.enter(None,data.pointer,0,0,C.pointer(effect)),0);self.assertEqual(effect.value,1)
                self.assertEqual(target.drop(None,data.pointer,0,0,C.pointer(effect)),0);self.assertEqual(effect.value,1);target.poll()
        self.assertEqual(len(received),2);self.assertEqual(received[0]['saved'],1);self.assertEqual(received[1]['duplicates'],1)
        self.assertEqual(operate(self.app)['total'],1)

