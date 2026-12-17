"""Real saved frames, completion recovery and presentation; no model calls."""
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw
from workbench_core import Workbench
from production_engine import import_result
from configured_production import run_local_delivery,save_job,tracked_job,complete_local_delivery,local_export_key
from sprite_animation import render,sha
from vfx_workflow import approve,run_animations
from workbench_media import media

class VfxProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Workbench(self.temp.name);self.store=self.app.store
        self.pid=self.store.create('制作电光旋斩特效')['id']
        self.store.change(self.pid,lambda p:(p.update(api_plugin=dict(review_surface='host_chat'),
            review_policy='host_chat',creation_workflow=dict(kind='vfx')),p['settings'].update(delivery='vfx',review=False)))
        spec=dict(canvas=[64,64],frames=8,fps=8,motion='burst',loop=False,blend_mode='additive')
        p=self.store.add_asset(self.pid,dict(name='电光',prompt='黑底电光',kind='illustration',size='256x256',transparent=False,animation=spec))
        self.aid=p['assets'][0]['id'];self.source=Path(self.temp.name)/'source.png'
        image=Image.new('RGB',(256,256),'black');ImageDraw.Draw(image).line((40,80,190,170),fill=(50,150,255),width=20);image.save(self.source)
        import_result(self.store,self.pid,self.aid,self.source)
        approve(self.store,self.pid,[self.aid],reviewer=dict(kind='agent',name='test',tool='fixture'))

    def test_callback_only_announces_real_saved_immutable_frames(self):
        records=[]
        def progress(value):
            if value['frames']:
                row=value['frames'][-1];self.assertEqual(sha(Path(value['folder'])/row['file']),row['sha256'])
            records.append(value)
        render(self.source,Path(self.temp.name)/'render',dict(canvas=[64,64],frames=8,fps=8,motion='burst',loop=False,blend_mode='additive'),on_progress=progress)
        counts=[r['completed'] for r in records if r['stage']=='animation_frames']
        self.assertEqual(counts,list(range(1,9)));self.assertEqual(records[-1]['stage'],'animation_completed')

    def test_local_resume_refreshes_original_job_and_retains_error_history(self):
        save_job(self.app,dict(id='original',project_id=self.pid,status='needs_attention',error='old transparent error'))
        self.store.change(self.pid,lambda p:p.update(plugin_production=dict(status='needs_attention',error='old transparent error')))
        with patch('robot.Provider.call',side_effect=AssertionError('no network')):
            result=run_local_delivery(self.app,self.pid,lambda runner:run_animations(runner,self.pid,[self.aid]))
        self.assertEqual(result['status'],'production_complete')
        self.assertEqual(result['delivery_kind'],'offline_vfx_assets');self.assertFalse(result['engine_acceptance'])
        job=tracked_job(self.app,self.pid);self.assertEqual(job['id'],'original');self.assertNotIn('error',job)
        self.assertEqual(job['local_completion_history'][-1]['previous_error'],'old transparent error')
        p=self.store.get(self.pid);self.assertEqual(p['runs'][-1]['frame_progress']['completed'],8)
        self.assertFalse(result['human_approved']);self.assertIsNone(self.store.execution_lease(self.pid))
        _,models=media(self.app,p);self.assertEqual(models[0]['playback']['blend_mode'],'additive')
        self.assertEqual(models[0]['playback']['frames'],8)
        self.assertEqual(len(models[0]['playback']['frame_files']),8)
        for frame in models[0]['playback']['frame_files']:
            self.assertTrue(self.app.file(frame['file']).is_file())
        with patch('vfx_workflow.render',side_effect=AssertionError('must reuse saved output')):
            again=run_local_delivery(self.app,self.pid,lambda runner:run_animations(runner,self.pid,[self.aid]))
        self.assertEqual(again['delivery']['directory'],result['delivery']['directory'])
        manifest=json.loads((Path(result['delivery']['directory'])/'素材清单.json').read_text(encoding='utf-8'))
        self.assertFalse(manifest['assets'][0]['engine_acceptance'])

    def test_same_design_with_new_local_output_exports_new_package(self):
        first=run_local_delivery(self.app,self.pid,lambda runner:run_animations(runner,self.pid,[self.aid]))
        old=self.store.get(self.pid);old_key=local_export_key(old)
        asset=self.store.asset(old,self.aid);original=asset['vfx_outputs'][-1]
        folder=render(self.source,self.store.directory(self.pid)/'animations'/self.aid,asset['animation'])
        candidate=dict(original,manifest=str((folder/'animation.json').relative_to(self.store.directory(self.pid))).replace('\\','/'),
            manifest_sha256=sha(folder/'animation.json'),preview=str((folder/'preview.webp').relative_to(self.store.directory(self.pid))).replace('\\','/'))
        self.store.change(self.pid,lambda p:self.store.asset(p,self.aid)['vfx_outputs'].append(candidate))
        current=self.store.get(self.pid)
        self.assertEqual(current['input_revision'],old['input_revision'])
        self.assertEqual(current['assets'][0]['current_version'],old['assets'][0]['current_version'])
        self.assertNotEqual(local_export_key(current),old_key)
        second=complete_local_delivery(self.app,self.pid)
        self.assertNotEqual(second['delivery']['directory'],first['delivery']['directory'])
        self.assertTrue(Path(first['delivery']['directory']).is_dir())
        third=complete_local_delivery(self.app,self.pid)
        self.assertEqual(third['delivery']['directory'],second['delivery']['directory'])

    def test_export_key_includes_model_payload_and_signature(self):
        from model_workflow import signature
        project=self.store.get(self.pid);asset=project['assets'][0]
        model=dict(source_version=asset['current_version'],signature=signature(asset),input_revision=project['input_revision'],
                   blend='models/first.blend',glb='models/first.glb',preview='models/first.png',sha256=dict(blend='1'*64,glb='2'*64,preview='3'*64))
        asset['model_outputs']=[model];first=local_export_key(project)
        changed=copy.deepcopy(project);changed['assets'][0]['model_outputs'][-1]['sha256']['glb']='4'*64
        self.assertNotEqual(local_export_key(changed),first)
        changed=copy.deepcopy(project);changed['assets'][0]['model_outputs'][-1]['signature']='5'*64
        self.assertNotEqual(local_export_key(changed),first)

    def test_inflight_step_prevents_overwriting_job_status(self):
        save_job(self.app,dict(id='original',project_id=self.pid,status='needs_attention',error='old'))
        rid=self.store.start(self.pid,'animating',self.aid)
        with self.assertRaisesRegex(ValueError,'在途'):complete_local_delivery(self.app,self.pid)
        self.assertEqual(tracked_job(self.app,self.pid)['error'],'old')
        self.store.finish(self.pid,rid,error='test stopped')

    def test_local_failure_cannot_leave_previous_success_as_current(self):
        save_job(self.app,dict(id='original',project_id=self.pid,status='production_complete'))
        def failed(runner):raise ValueError('actual local failure')
        with self.assertRaisesRegex(ValueError,'actual local failure'):
            run_local_delivery(self.app,self.pid,failed)
        job=tracked_job(self.app,self.pid)
        self.assertEqual(job['status'],'needs_attention');self.assertIn('actual local failure',job['error'])
        self.assertEqual(self.store.get(self.pid)['phase'],'needs_attention')

if __name__=='__main__':unittest.main()
