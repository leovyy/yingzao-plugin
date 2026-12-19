import json,subprocess,tempfile,time,unittest,os,signal
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen
from production_host_bridge import ProductionBridge
from api_plugin import workbench
from desktop_settings import update

class UILifetimeTests(unittest.TestCase):
    def test_timeline_hashes_preview_without_reading_unconsumed_archive_and_rejects_changed_preview(self):
        import hashlib,zipfile
        from PIL import Image
        from configured_mcp import _app
        from external_steps import operate
        from plugin_surface import snapshot
        from task_review import _file_hash
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();update(root,{'auto_analyze':False});bridge=ProductionBridge(root)
            try:
                pid=bridge.store.create('Synthetic timeline payload regression')['id'];app=_app(bridge)
                operate(bridge.store,pid,'create','preview-only',capabilities=['code_implementation'])
                c=operate(bridge.store,pid,'claim','preview-only',owner='synthetic-test',session_id='test',scene_id='test')
                image=root/'preview.png';Image.new('RGBA',(24,32),'gold').save(image);archive=root/'payload.zip'
                with zipfile.ZipFile(archive,'w') as z:z.writestr('synthetic.txt','fixture, not generated production output')
                files=[dict(path=str(p),format=p.suffix[1:],sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in (image,archive)]
                row=operate(bridge.store,pid,'submit','preview-only',claim_token=c['claim_token'],files=files,tool_receipt=dict(application='synthetic-fixture',version='test',implementation_sha256='fixture',operation_id='preview-only'))
                with patch('task_review._file_hash',wraps=_file_hash) as observed:result=snapshot(app,pid)
                self.assertTrue(any(r.get('candidate_id')==row['candidate_id'] for r in result['models']))
                self.assertFalse(any(Path(c.args[1]).suffix=='.zip' for c in observed.call_args_list))
                staged=Path(row['files'][0]['file']);Image.new('RGBA',(24,32),'blue').save(staged)
                result=snapshot(app,pid)
                self.assertFalse(any(r.get('candidate_id')==row['candidate_id'] and r.get('preview_file') for r in result['models']))
            finally:bridge.close()

    def test_lazy_recorded_download_checks_bytes_even_if_size_and_mtime_are_preserved(self):
        from workbench_core import Workbench
        import hashlib
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();app=Workbench(root);file=root/'synthetic.zip';file.write_bytes(b'fixture-payload-A');stamp=file.stat();expected=hashlib.sha256(file.read_bytes()).hexdigest()
            with patch('workbench_core.sha',side_effect=AssertionError('Link registration must not read complete archive')):ident=app.register_file(file,expected_sha256=expected)
            file.write_bytes(b'fixture-payload-B');os.utime(file,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
            with self.assertRaisesRegex(ValueError,'更新'):app.file(ident)

    def test_readonly_workbench_remains_available_during_long_composition_lock(self):
        import threading
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();update(root,{'auto_analyze':False});bridge=ProductionBridge(root)
            locked=threading.Event();release=threading.Event();worker=None
            try:
                from configured_mcp import _app
                pid=bridge.store.create('真实压缩期间读取画布状态')['id'];handoff=workbench(bridge,project_id=pid,open_browser=False);app=_app(bridge)
                def running():
                    with app.lock:locked.set();release.wait(8)
                worker=threading.Thread(target=running);worker.start();self.assertTrue(locked.wait(2))
                started=time.monotonic()
                with urlopen(handoff['url'].split('workbench.html')[0]+'api/plugin/state?project='+pid,timeout=2) as reply:result=json.load(reply)
                self.assertEqual(result['project']['id'],pid);self.assertLess(time.monotonic()-started,2)
                self.assertTrue(worker.is_alive(),'GET must return while the operation still owns its lock')
            finally:
                release.set()
                if worker:worker.join(3)
                bridge.close()

    def test_restart_preserves_old_browser_url_and_project(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();update(root,{'auto_analyze':False})
            first=ProductionBridge(root);second=None
            try:
                pid=first.store.create('原任务不重建')['id']
                old=workbench(first,project_id=pid,open_browser=False)
                first.close()
                second=ProductionBridge(root)
                new=workbench(second,project_id=pid,open_browser=False)
                self.assertEqual(old['url'],new['url'])
                with urlopen(new['url'].split('workbench.html')[0]+'api/plugin/state?project='+pid,timeout=3) as reply:value=json.load(reply)
                self.assertEqual(value['project']['id'],pid)
                self.assertEqual(len(second.store.list()),1)
            finally:
                first.close()
                if second:second.close()
    def test_port_owned_by_another_process_is_not_stopped(self):
        import socket
        from configured_mcp import _app
        from workbench_server import WorkbenchServer
        from plugin_runtime import start_reusable_server,publish
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder,socket.socket() as foreign:
            if os.name=='nt':foreign.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            foreign.bind(('127.0.0.1',0));foreign.listen();port=foreign.getsockname()[1]
            root=Path(folder);bridge=ProductionBridge(root);server=None
            try:
                publish(SimpleNamespace(url='http://127.0.0.1:'+str(port)+'/'+'a'*32+'/',id='old'),root)
                server=start_reusable_server(root,WorkbenchServer,core=_app(bridge),background_services=False,plugin_mode=True)
                self.assertNotEqual(server.server.server_port,port)
                self.assertEqual(foreign.getsockname()[1],port)
            finally:
                if server:server.close()
                bridge.close()
    def test_legacy_reusable_listener_cannot_share_new_server_port(self):
        import socket
        from configured_mcp import _app
        from workbench_server import WorkbenchServer
        from plugin_runtime import start_reusable_server,publish
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder,socket.socket() as legacy:
            legacy.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            legacy.bind(('127.0.0.1',0));legacy.listen();port=legacy.getsockname()[1]
            root=Path(folder);bridge=ProductionBridge(root);server=None
            try:
                publish(SimpleNamespace(url='http://127.0.0.1:'+str(port)+'/'+'a'*32+'/',id='legacy'),root)
                server=start_reusable_server(root,WorkbenchServer,core=_app(bridge),background_services=False,plugin_mode=True)
                self.assertNotEqual(server.server.server_port,port,'New and legacy listeners must never share an address')
                self.assertEqual(legacy.getsockname()[1],port)
            finally:
                if server:server.close()
                bridge.close()
    @unittest.skipUnless(__import__('shutil').which('node'),'Node required for shipped browser transport regression')
    def test_browser_failures_are_classified_and_posts_never_retried(self):
        script=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync(process.argv[1],'utf8');
let calls=[],failure=true,status=200,invalid=false;
const context={URL,AbortController,setTimeout,clearTimeout,root:new URL('http://127.0.0.1:12345/fixture/'),fetch:async(url,options)=>{calls.push(options);if(failure)throw new TypeError('Failed to fetch');return {ok:status===200,status,json:async()=>{if(invalid)throw new SyntaxError('bad JSON');return {saved:true,error:'fixture error'};}};}};
vm.createContext(context);vm.runInContext(source.split('\n').find(l=>l.startsWith('async function api('))+'\nthis.call=api;',context);
(async()=>{
await assert.rejects(context.call('api/plugin/state'),e=>e.kind==='connection'&&e.message.includes('本机工作台')&&!e.message.includes('Failed to fetch'));
calls=[];await assert.rejects(context.call('api/plugin/open-folder',{id:'fixture'}),e=>e.kind==='connection'&&e.message.includes('不会自动重复提交'));
assert.equal(calls.length,1);assert.equal(calls[0].method,'POST');
failure=false;status=403;await assert.rejects(context.call('api/plugin/state'),e=>e.kind==='expired_address');
status=200;invalid=true;await assert.rejects(context.call('api/plugin/state'),e=>e.kind==='invalid_response');
invalid=false;assert.equal((await context.call('api/plugin/state')).saved,true);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
        path=Path(__file__).resolve().parents[1]/'workbench_assets/plugin-workbench.js'
        result=subprocess.run(['node','-e',script,str(path)],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
    def test_address_recovery_rejects_other_roots_and_remote_urls(self):
        from plugin_runtime import retained_endpoint,publish
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);server=SimpleNamespace(url='http://127.0.0.1:45678/'+'a'*32+'/',id='test')
            value=publish(server,root);self.assertEqual(retained_endpoint(root)['port'],45678)
            value['url']='https://example.com/'+'a'*32+'/'
            (root/'plugin-ui-endpoint.json').write_text(json.dumps(value))
            self.assertIsNone(retained_endpoint(root))
            value['url']=server.url;value['root_fingerprint']='other-root'
            (root/'plugin-ui-endpoint.json').write_text(json.dumps(value))
            self.assertIsNone(retained_endpoint(root))
    def test_detached_plugin_page_survives_originating_bridge_close(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();update(root,{'auto_analyze':False})
            bridge=ProductionBridge(root);bridge.plugin_configure(False);bridge._persistent_ui=True
            children=[];real_popen=subprocess.Popen;endpoint_pid=None
            def spawn(*args,**kwargs):
                child=real_popen(*args,**kwargs);children.append(child);return child
            try:
                with patch('plugin_runtime.subprocess.Popen',side_effect=spawn),patch('plugin_runtime.launch_browser',side_effect=AssertionError('no browser')):
                    opened=workbench(bridge,open_browser=False)
                self.assertEqual(len(children),1);bridge.close()
                endpoint=json.loads((root/'plugin-ui-endpoint.json').read_text(encoding='utf-8'))
                self.assertNotEqual(endpoint['pid'],os.getpid());endpoint_pid=endpoint['pid']
                with urlopen(endpoint['url']+'api/plugin/identity',timeout=3) as reply:identity=json.load(reply)
                self.assertEqual(identity['instance_id'],endpoint['instance_id'])
                self.assertFalse((root/'account-ledger.json').exists())
                self.assertFalse((root/'desktop-entry-status.json').exists())
            finally:
                bridge.close()
                if endpoint_pid and endpoint_pid not in [c.pid for c in children]:
                    try:os.kill(endpoint_pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                for child in children:
                    if child.poll() is None:child.terminate()
                    child.wait(timeout=8)

if __name__=='__main__':unittest.main()
