"""Actual local animation files and HTTP, never providers or credential loading."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen
from urllib.error import HTTPError
from PIL import Image,ImageDraw
from workbench_core import Workbench
from production_engine import import_design
from title_animation import prepare,render
from animation_surface import snapshot,file,current_status


class AnimationSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Workbench(Path(self.temp.name)/'data');self.pid=self.app.store.create('火焰称号')['id']
        im=Image.new('RGBA',(128,80));ImageDraw.Draw(im).rectangle((20,30,108,55),fill=(250,80,10,255))
        self.source=Path(self.temp.name)/'title.png';im.save(self.source);import_design(self.app.store,self.pid,self.source)
        self.app.store.change(self.pid,lambda p:(p.update(creation_workflow=dict(kind='animation')),p['settings'].update(title_animation=dict(frames=8))))
    def complete(self):return prepare(self.app,self.pid)
    def test_single_playback_contract_reaches_surface_and_browser(self):
        import shutil,subprocess
        self.app.store.change(self.pid,lambda p:p['settings']['title_animation'].update(loop=False))
        self.complete()
        view=snapshot(self.app,self.pid,self.app.store.get(self.pid))['current']
        self.assertIs(view['loop'],False)
        node=shutil.which('node')
        if not node:self.skipTest('Node runtime is unavailable; browser player check was not run')
        script=Path(__file__).resolve().parents[1]/'production_panel_frontend'/'animation-player.test.mjs'
        result=subprocess.run([node,str(script)],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
    def test_real_animation_is_current_and_downloads_do_not_load_keys(self):
        d=self.complete()
        with patch('configured_production.configuration',side_effect=AssertionError('no keys/models')):
            s=snapshot(self.app,self.pid,self.app.store.get(self.pid))
            self.assertEqual(s['current']['key'],d['key']);self.assertEqual(len(s['current']['frames']),8)
            self.assertIn('runtime_url',s['current'])
            self.assertEqual(file(self.app,self.pid,d['key'],'atlas.png').read_bytes(),(Path(d['folder'])/'atlas.png').read_bytes())
        self.app.store.change(self.pid,lambda p:p['settings'].update(title_animation=dict(frames=16)))
        self.assertIsNone(snapshot(self.app,self.pid,self.app.store.get(self.pid))['current'])
    def test_only_latest_matching_renderer_version_is_current(self):
        from unittest.mock import patch
        first=self.complete()
        with patch('title_animation.RENDERER','title-test-new-version'):
            last=self.complete()
        state=snapshot(self.app,self.pid,self.app.store.get(self.pid))
        self.assertNotEqual(first['key'],last['key'])
        self.assertEqual(state['current']['key'],last['key'])
        self.assertEqual(sum(v['current'] for v in state['versions']),1)
    def test_tamper_and_outside_files_are_rejected(self):
        d=self.complete();(Path(d['folder'])/'preview.webp').write_bytes(b'bad')
        state=snapshot(self.app,self.pid,self.app.store.get(self.pid));self.assertIsNone(state['current']);self.assertTrue(state['issues'])
        for name in ('../secret','api-settings.json','unknown.png'):
            with self.assertRaises(ValueError):file(self.app,self.pid,d['key'],name)
        other=self.app.store.create('other')['id']
        with self.assertRaises(ValueError):file(self.app,other,d['key'],'atlas.png')
    def test_saved_frames_are_observable_before_animation_is_finished(self):
        p=self.app.store.get(self.pid);source=p['design_versions'][-1];folder=self.app.root/'creative-delivery'/self.pid/'live';key='a'*24;seen=[]
        def progress(value):
            self.app.store.change(self.pid,lambda p:p.update(animation_progress=dict(value,key=key,folder=str(folder),input_revision=p['input_revision'],source_sha256=source['sha256'],contract=dict(frames=8,fps=8))))
            if value['stage']=='animation_frames':
                s=snapshot(self.app,self.pid,self.app.store.get(self.pid))
                self.assertEqual(len(s['progress']['frames']),value['completed'])
                self.assertFalse((folder/'animation.json').exists());seen.append(value['completed'])
        render(self.source,folder,dict(frames=8),on_progress=progress)
        self.assertEqual(seen,list(range(1,9)))
    def test_unknown_billing_is_separate_from_current_execution(self):
        p=self.app.store.get(self.pid);p['runs']=[dict(id='old',status='uncertain',resolved='user_authorized_new_attempt_outcome_still_unknown')]
        s=current_status(p,dict(status='production_complete'),dict(unknown_outcomes=1))
        self.assertEqual(s['status'],'production_complete');self.assertEqual(s['historical_unknown_outcomes'],1)
        p['runs'].append(dict(id='new',status='uncertain'))
        self.assertEqual(current_status(p,dict(status='production_complete'),{})['status'],'needs_reconciliation')
    def test_dead_execution_owner_is_not_presented_as_live(self):
        p=self.app.store.get(self.pid);p['runs']=[dict(id='orphan',status='running',stage='design')]
        s=current_status(p,{'status':'running'}, {},owner_alive=False)
        self.assertEqual(s['status'],'needs_reconciliation');self.assertEqual(s['orphaned_run'],'orphan')
        self.assertIsNone(s['active_run'])
        self.assertEqual(current_status(p,{'status':'running'}, {},owner_alive=None)['status'],'running')
    def test_failed_local_revision_is_not_old_delivery_success(self):
        p=self.app.store.get(self.pid);p['animation_progress']={'status':'failed','error':'disk full'}
        self.assertEqual(current_status(p,{'status':'production_complete'}, {})['status'],'failed')
        p['runs'].append(dict(id='live',status='running',stage='title_animation'))
        self.assertEqual(current_status(p,{'status':'production_complete'}, {})['status'],'running')
    def test_http_serves_animation_and_script_but_not_arbitrary_file(self):
        from workbench_server import WorkbenchServer
        d=self.complete();server=WorkbenchServer(self.app.root,core=self.app,plugin_mode=True,background_services=False)
        with patch('urllib.request.urlopen',side_effect=AssertionError('no network')):
            server.start()
            try:
                self.assertIn(b'animationView',urlopen(server.url+'animation-workbench.js').read())
                state=json.loads(urlopen(server.url+'api/plugin/state?project='+self.pid).read())
                route=state['animations']['current']['preview_url']
                self.assertEqual(urlopen(server.url+route).headers['Content-Type'],'image/webp')
                self.assertIn('attachment',urlopen(server.url+state['animations']['current']['runtime_url']).headers['Content-Disposition'])
                with self.assertRaises(HTTPError):urlopen(server.url+'api/plugin/animation/'+self.pid+'/'+d['key']+'/api-settings.json')
            finally:server.close()
