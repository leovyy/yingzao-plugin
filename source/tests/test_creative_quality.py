import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_store import ProductionStore
from external_steps import operate
from task_contracts import select_delivery,delivery_state,facts


class CreativeQualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.store=ProductionStore(self.root)
        self.pid=self.store.create('称号动画，原图品质不能退步')['id']
        self.store.change(self.pid,lambda p:p.update(workflow_context=dict(quality_policy=1,kind='animation')))
        self.store.add_images(self.pid,[Image.new('RGBA',(40,20),'gold')],role='reference')

    def returned(self,stage,step=None,frames=True,zero_delay=False):
        step=step or stage
        profile=dict(quality_stage=stage,display_size=[20,10],frames=2,fps=10)
        operate(self.store,self.pid,'create',step,target_profile=profile,capabilities=['code_implementation'])
        claim=operate(self.store,self.pid,'claim',step,owner='fixture',session_id='fixture',scene_id=step)
        folder=self.root/step;folder.mkdir(exist_ok=True)
        Image.new('RGBA',(40,20),'red').save(folder/'whole.png')
        Image.new('RGBA',(20,10),'blue').save(folder/'small.png')
        files=[folder/'whole.png',folder/'small.png']
        if frames:
            Image.new('RGB',(40,20),'red').save(folder/'play.gif',save_all=True,append_images=[Image.new('RGB',(40,20),'blue')],duration=[100,0 if zero_delay else 100],loop=0)
            files.append(folder/'play.gif')
        args=[dict(path=str(p.resolve()),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),format=p.suffix[1:]) for p in files]
        return operate(self.store,self.pid,'submit',step,claim_token=claim['claim_token'],files=args,tool_receipt=dict(application='fixture',version='fixture',implementation_sha256='a'*64,operation_id=step))

    def review(self,row,regression=False):
        from creative_quality import baselines
        p=self.store.get(self.pid);refs=baselines(p,self.store.directory(self.pid),row)
        full=next(f for f in row['files'] if Path(f['file']).suffix=='.png' and f['bytes']>0)
        small=row['files'][1]
        views=[dict(kind=kind,file=f['file'],sha256=f['sha256'],finding='Fixture observation, not a real aesthetic acceptance') for kind,f in [('whole',full),('native_detail',full),('display',small)]]
        for ref in refs.values():views.append(dict(kind='baseline',file=ref['file'],sha256=ref['sha256'],finding='Fixture baseline inspected'))
        quality=dict(schema=1,display_size=[20,10],inspections=views,
            criteria=[dict(id=key,status='satisfied',finding='Fixture condition satisfied') for key in row['quality_contract']['criteria']],
            comparisons=[dict(baseline_sha256=sha,outcome='regressed' if regression else 'not_worse',finding='Fixture comparison: body distorted' if regression else 'Fixture comparison: no regression') for sha in refs])
        if row['quality_contract']['animated']:
            f=next((f for f in row['files'] if f['format']=='gif'),full)
            quality['playback']=dict(file=f['file'],sha256=f['sha256'],cycles_observed=2,finding='Fixture playback observation, no real model or user acceptance')
        return dict(reviewer=dict(kind='agent',name='fixture'),criteria=[dict(status='satisfied',evidence='technical fixture passed')],visual_quality=quality)

    def submit_review(self,row,review=None,action='review',request='review',**args):
        return operate(self.store,self.pid,action,row['id'],candidate_id=row['candidate_id'],request_id=request,review=review or self.review(row),**args)

    def keyframe(self):
        row=self.returned('keyframe',frames=False);self.submit_review(row,request='keyframe-review');return row

    def select(self,row):
        f=row['files'][0]
        return select_delivery(self.store,self.pid,row['candidate_id'],f['file'],f['sha256'],'png')

    def test_animation_waits_for_complete_keyframe_not_source_or_technical_pass(self):
        operate(self.store,self.pid,'create','motion',target_profile={'quality_stage':'animation'},capabilities=['code_implementation'])
        with self.assertRaisesRegex(ValueError,'完整关键画面'):
            operate(self.store,self.pid,'claim','motion',owner='fixture',session_id='fixture',scene_id='motion')
        with self.assertRaisesRegex(ValueError,'完整关键画面'):self.returned('source',frames=False)
        self.keyframe()
        source=self.returned('source',frames=False)
        self.submit_review(source,request='source-review')
        with self.assertRaisesRegex(ValueError,'源部件'):self.select(source)
        self.assertEqual(operate(self.store,self.pid,'claim','motion',owner='fixture',session_id='fixture',scene_id='motion')['status'],'claimed')

    def test_old_free_text_pass_is_rejected_and_unreviewed_delivery_cannot_be_selected(self):
        row=self.returned('keyframe',frames=False)
        review=dict(reviewer={'kind':'agent'},criteria=[dict(status='satisfied',evidence='all 20 frames inspected and technical checks passed')])
        with self.assertRaisesRegex(ValueError,'visual_quality'):self.submit_review(row,review)
        with self.assertRaisesRegex(ValueError,'审查'):self.select(row)

    def test_technical_pass_does_not_cancel_visual_regression(self):
        self.keyframe();row=self.returned('delivery')
        result=self.submit_review(row,self.review(row,regression=True))
        self.assertEqual(result['review']['technical_outcome'],'satisfied')
        self.assertEqual(result['review']['visual_outcome'],'not_satisfied')
        self.assertEqual(result['review']['outcome'],'not_satisfied')
        with self.assertRaisesRegex(ValueError,'复审否决'):self.select(row)

    def test_missing_baseline_display_or_actual_playback_cannot_pass(self):
        self.keyframe();row=self.returned('delivery')
        for change in ('baseline','display','playback'):
            r=self.review(row)
            if change=='baseline':r['visual_quality']['comparisons']=[]
            if change=='display':r['visual_quality']['display_size']=[188,88]
            if change=='playback':r['visual_quality']['playback']['cycles_observed']=0
            with self.subTest(change=change),self.assertRaises(ValueError):self.submit_review(row,r)

    def test_static_contact_sheet_and_zero_duration_gif_do_not_count_as_playback(self):
        self.keyframe()
        for step,frames,zero in [('static',False,False),('zero',True,True)]:
            row=self.returned('delivery',step,frames,zero)
            with self.subTest(step=step),self.assertRaisesRegex(ValueError,'真实多帧|零时长'):self.submit_review(row)

    def test_reassessment_preserves_history_and_invalidates_selected_delivery(self):
        self.keyframe();row=self.returned('delivery');self.submit_review(row);self.select(row)
        self.assertEqual(delivery_state(self.store.get(self.pid))['status'],'verified')
        self.assertEqual(facts(self.store.get(self.pid))['review']['outcome'],'satisfied')
        self.assertEqual(facts(self.store.get(self.pid))['status'],'agent_completed')
        changed=self.submit_review(row,self.review(row,regression=True),action='reassess',request='recheck',reason='Actual new inspection found distortion')
        self.assertEqual(changed['review_history'][0]['outcome'],'satisfied')
        self.assertEqual(delivery_state(self.store.get(self.pid))['status'],'review_blocked')
        self.assertEqual(facts(self.store.get(self.pid))['status'],'review_failed')
        again=self.submit_review(row,self.review(row,regression=True),action='reassess',request='recheck',reason='Actual new inspection found distortion')
        self.assertEqual(len(again['review_history']),1)
        with self.assertRaises(ValueError):self.submit_review(row,self.review(row),action='reassess',request='recheck',reason='change same request')

    def test_selected_pass_and_files_are_bound_and_sources_never_deliver(self):
        keyframe=self.keyframe()
        with self.assertRaisesRegex(ValueError,'静态关键画面'):self.select(keyframe)
        row=self.returned('delivery');self.submit_review(row);self.select(row)
        Path(row['files'][1]['file']).write_bytes(b'changed')
        self.assertEqual(delivery_state(self.store.get(self.pid))['status'],'review_blocked')
        with self.assertRaisesRegex(ValueError,'SHA256'):self.select(row)

    def test_get_returns_baselines_and_does_not_claim_independent_beauty_validation(self):
        row=self.returned('keyframe',frames=False)
        got=operate(self.store,self.pid,'get',row['id'])
        self.assertEqual(got['visual_review_contract']['schema'],1)
        self.assertEqual(len(got['baseline_sources']),1)
        self.assertIn('not_independent',self.submit_review(row)['review']['quality_verification'])

    def test_blender_cannot_skip_existing_guides_or_call_background_mcp(self):
        from creative_quality import validate_execution,before_claim
        p=self.store.get(self.pid)
        row=dict(quality_contract=dict(stage='animation'),target_profile=dict(application='blender'),scene_id='owned')
        with self.assertRaisesRegex(ValueError,'animation与qa'):before_claim(p,row)
        p['workflow_context']['guide_reads']=[dict(stage='animation'),dict(stage='qa')]
        with self.assertRaisesRegex(ValueError,'完整关键画面'):before_claim(p,row)
        receipt=dict(application='Blender',execution_mode='mcp_live',application_observation=dict(tool='fixture_mcp',owned_collection='fixture_collection',scene_id='owned'))
        with self.assertRaisesRegex(ValueError,'原生工程'):validate_execution(p,row,receipt,[])
        scene=[dict(file=str(self.root/'fixture.blend'),sha256='a'*64)]
        validate_execution(p,row,receipt,scene)
        receipt.update(execution_mode='cli_background',command=['blender','--background'],route_reason='batch_render_after_scene_review')
        receipt['application_observation']['finding']='Fixture scene was inspected; not actual Blender execution'
        row['quality_contract']['stage']='keyframe'
        with self.assertRaisesRegex(ValueError,'尚在关键画面'):validate_execution(p,row,receipt,scene)
        receipt['route_reason']='mcp_unavailable_controlled_fallback'
        with self.assertRaisesRegex(ValueError,'不可用观察'):validate_execution(p,row,receipt,scene)

    def test_changed_visual_plan_invalidates_keyframe_but_guide_reads_do_not(self):
        self.keyframe()
        self.store.change(self.pid,lambda p:p['workflow_context'].update(guide_reads=[dict(stage='animation')]))
        operate(self.store,self.pid,'create','motion',target_profile={'quality_stage':'animation'},capabilities=['code_implementation'])
        self.store.change(self.pid,lambda p:p['workflow_context'].update(design_plan={'intent':'different composition'}))
        with self.assertRaisesRegex(ValueError,'输入版本'):
            operate(self.store,self.pid,'claim','motion',owner='fixture',session_id='fixture',scene_id='motion')
        operate(self.store,self.pid,'create','new-motion',target_profile={'quality_stage':'animation'},capabilities=['code_implementation'])
        with self.assertRaisesRegex(ValueError,'完整关键画面'):
            operate(self.store,self.pid,'claim','new-motion',owner='fixture',session_id='fixture',scene_id='new-motion')


class WorkbenchPresentationTests(unittest.TestCase):
    def test_api_off_still_requires_project_page_and_replay_preserves_handoff(self):
        from production_host_bridge import ProductionBridge
        from api_plugin import task_presentation
        with tempfile.TemporaryDirectory() as folder:
            bridge=ProductionBridge(Path(folder))
            try:
                pid=bridge.store.create('Original project')['id']
                with patch('api_plugin.workbench',return_value=dict(url='http://127.0.0.1:12345/test/workbench.html?project='+pid,frontend_seen=True)),patch('api_settings.load_api_settings',side_effect=AssertionError('Must not read API credentials')):
                    a=task_presentation(bridge,pid);b=task_presentation(bridge,pid)
                self.assertEqual(a['presentation']['status'],'awaiting_host_browser','Another page heartbeat cannot prove this project opened')
                self.assertEqual(a['host_browser_handoff'],b['host_browser_handoff'])
                self.assertFalse(a['presentation']['internal_api_required'])
                self.assertEqual(bridge.store.get(pid)['workbench_presentation']['url'],a['url'])
            finally:bridge.close()

    def test_actual_project_heartbeat_and_host_artifacts_are_visible_without_internal_api(self):
        from production_host_bridge import ProductionBridge
        from configured_mcp import _app
        from workbench_server import WorkbenchServer
        from workbench_media import media
        from urllib.request import Request,urlopen
        with tempfile.TemporaryDirectory() as folder:
            bridge=ProductionBridge(Path(folder));server=None
            try:
                app=_app(bridge);pid=bridge.store.create('Host artwork')['id'];other=bridge.store.create('Other project')['id']
                bridge.store.change(pid,lambda p:p.update(workbench_presentation=dict(project_id=pid,url='fixture',status='awaiting_host_browser')))
                server=WorkbenchServer(Path(folder),core=app,background_services=False,plugin_mode=True).start()
                def presence(project):
                    data=json.dumps(dict(client_id='a'*32,project_id=project)).encode()
                    with urlopen(Request(server.url+'api/plugin/presence',data=data,headers={'Content-Type':'application/json','Origin':server.origin}),timeout=3) as response:return json.load(response)
                presence(other)
                self.assertEqual(bridge.store.get(pid)['workbench_presentation']['status'],'awaiting_host_browser')
                presence(pid)
                self.assertEqual(bridge.store.get(pid)['workbench_presentation']['status'],'frontend_connected')
                operate(bridge.store,pid,'create','host-art',capabilities=['code_implementation'])
                c=operate(bridge.store,pid,'claim','host-art',owner='fixture',scene_id='fixture',session_id='fixture')
                p=Path(folder)/'actual.png';Image.new('RGBA',(20,10),'gold').save(p)
                row=operate(bridge.store,pid,'submit','host-art',claim_token=c['claim_token'],files=[dict(path=str(p.resolve()),format='png',sha256=hashlib.sha256(p.read_bytes()).hexdigest())],tool_receipt=dict(application='fixture',version='fixture',implementation_sha256='a'*64,operation_id='host-art'))
                _,models=media(app,bridge.store.get(pid))
                actual=next(m for m in models if m.get('candidate_id')==row['candidate_id'])
                self.assertEqual(actual['kind'],'external_preview');self.assertIn('preview_file',actual)
                self.assertFalse(actual['accepted']);self.assertEqual(len(actual['files']),1)
            finally:
                if server:server.close()
                bridge.close()


if __name__=='__main__':unittest.main()
