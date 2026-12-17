"""Integration fixtures; synthetic pictures/observations are not art acceptance."""
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from workflow_context import prepare,search,design,consume
from reference_grounding import read_reference,bind
from tests.research_fixture import sources,visual
from workflow_composition import compose,start,snapshot
from external_steps import operate


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close)
        self.app=_app(self.bridge);self.store=self.bridge.store
        self.requirement='两款称号，独立字体设计、精细材质，减少AI感。'
        self.pid=self.store.create(self.requirement)['id'];self.refs=[]
        ctx=prepare(self.app,self.requirement,'image',self.pid)
        for index,color in enumerate(('gold','cyan')):
            path=self.root/f'ref{index}.png';Image.new('RGBA',(32,16),color).save(path)
            ref=read_reference(self.app,ctx['id'],dict(path=str(path),role='reference',purpose='Synthetic identity fixture'))['reference']
            bind(self.app,ctx['id'],dict(reference_id=ref['id'],inspection_sha256=ref['inspection_sha256'],anchors=[dict(id='whole',description='Synthetic color rectangle',box=[0,0,1,1],priority='hard',acceptance='Fixture only')]))
            self.refs.append(path)
        search(self.app,ctx['id'],'Synthetic design fixture',sources())
        design(self.app,ctx['id'],dict(intent='Synthetic composition fixture',choices=[],preserve=[],avoid=[],visual_design=visual()))
        consume(self.app,self.pid,ctx['id'],self.requirement)
        # add_images normalizes bytes; use the actual registered attachment hashes.
        self.store.add_images(self.pid,[Image.open(p).copy() for p in self.refs],role='reference')
        self.store.change(self.pid,lambda d:d.update(api_plugin=dict(route='host_session',kind='image')))
        p=self.store.get(self.pid)
        spec=dict(host_tools=['image_gen.imagegen'],feedback='字体普通、塑料感，保留主题',max_reworks=2,
                  deliverables=[dict(id=k,name=k,reference_sha256=[p['attachments'][i]['sha256']],canvas=[32,16],display_size=[16,8]) for i,k in enumerate(('a','b'))])
        compose(self.app,self.pid,spec);self.run=start(self.app,self.pid)

    def test_game_ui_preparation_declares_native_visual_review(self):
        context = prepare(self.app, 'fixture for game UI', 'game_ui')
        self.assertEqual(context['quality_policy'], 1)
        self.assertIn('native_detail', context['quality_contract']['review_fields']['visual_quality']['inspections'])

    def test_legacy_null_quality_contract_does_not_break_review_state(self):
        row = self.returned('a')
        self.store.change(self.pid, lambda project: project['external_steps'][row['id']].update(quality_contract=None))
        checked = self.bridge.plugin_external_step(self.pid, 'review', row['id'],
            candidate_id=row['candidate_id'], request_id='legacy-quality-review',
            review=dict(reviewer={'kind':'agent'}, criteria=[dict(status='satisfied', evidence='Fixture validation')]))
        self.assertEqual(checked['review']['outcome'], 'satisfied')
        state = snapshot(self.app, self.pid)
        self.assertNotEqual(state['status'], 'review_invalidated')
        from task_contracts import facts
        self.assertEqual(facts(self.store.get(self.pid))['quality']['human_accepted'], False)

    def test_cancel_stops_only_this_workflow_and_keeps_returned_files(self):
        row = self.returned('a')
        state = self.bridge.plugin_workflow('cancel', project_id=self.pid)
        self.assertEqual(state['id'], self.run['id'])
        self.assertEqual(state['status'], 'cancelled')
        self.assertEqual(state['next_actions'], [])
        saved = self.store.get(self.pid)['external_steps'][row['id']]
        self.assertEqual(saved['files'], row['files'])
        self.assertTrue(Path(saved['files'][0]['file']).is_file())

    def test_legacy_route_normalizes_without_changing_backends(self):
        current = self.store.get(self.pid)['settings']
        for stored, backend in [('host', 'host_session'), ('configured_api', 'configured_api')]:
            restored = self.store.settings(dict(current, route=stored, execution_backend=backend))
            self.assertEqual(restored['execution_backend'], backend)
            self.assertNotIn('route', restored)
        with self.assertRaisesRegex(ValueError, '执行路线不一致'):
            self.store.settings(dict(current, route='host', execution_backend='configured_api'))

    def step(self,key,unit='host_image'):
        return next(a['step_id'] for a in snapshot(self.app,self.pid)['next_actions'] if a['deliverable_id']==key and a['unit']==unit)

    def returned(self,key,unit='host_image',transparent=False,fill=None):
        ident=self.step(key,unit)
        claim=self.bridge.plugin_external_step(self.pid,'claim',ident,owner='fixture',session_id='fixture',scene_id=ident)
        project=self.store.get(self.pid);target=claim['target_profile']
        if unit in ('host_image','host_artifact_refine'):
            refs=[str(self.store.directory(self.pid)/r['file']) for r in project['attachments'] if r['sha256'] in target['reference_sha256']]
            if target.get('parent_candidate_id'):
                parent=next(r for r in project['external_steps'].values() if r.get('candidate_id')==target['parent_candidate_id']);refs.append(parent['files'][0]['file'])
            if claim.get('edit_input'):refs=[claim['edit_input']['file']]
            if unit=='host_artifact_refine':
                from artifact_refinement import DOMAINS,diagnose
                diag=dict(step_id=ident,parent_candidate_id=target['parent_candidate_id'],observations=[dict(domain=k,finding='Synthetic observation only',change='Synthetic targeted edit',preserve='Synthetic fixture identity') for k in DOMAINS])
                if not target.get('surface_contract'):diag['regions']=[dict(id='fixture',box=[.1,.2,.9,.8],defect='pseudo_texture',finding='Synthetic detail',change='Synthetic color change',preserve='Fixture outline')]
                diagnose(self.app,self.pid,diag)
                if fill is None:
                    parent=next(r for r in project['external_steps'].values() if r.get('candidate_id')==target['parent_candidate_id'])
                    with Image.open(parent['files'][0]['file']) as im:fill='red' if im.convert('RGBA').getpixel((4,4))[:3]==(255,165,0) else 'orange'
            prepared=self.bridge.plugin_external_step(self.pid,'prompt',ident,claim_token=claim['claim_token'],optimized_prompt='Synthetic fixture; improve字形与材质，减少AI感',target_tool='image_gen.imagegen',tool_arguments=dict(referenced_image_paths=refs))['prompt_execution']
        path=self.root/(ident+'.png');pic=Image.new('RGBA',(32,16),fill or ('gold' if key=='a' else 'cyan'))
        if transparent:
            from PIL import ImageDraw
            pic=Image.new('RGBA',(32,16));ImageDraw.Draw(pic).rectangle((2,2,29,13),fill=fill or ('gold' if key=='a' else 'cyan'))
        if unit=='host_export':
            parent=next(r for r in project['external_steps'].values() if r.get('candidate_id')==target['parent_candidate_id'])
            with Image.open(parent['files'][0]['file']) as im:pic=im.convert('RGBA')
        pic.save(path)
        display=self.root/(ident+'-small.png');Image.new('RGBA',(16,8),'gold').save(display)
        files=[dict(path=str(p.resolve()),format='png',sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in (path,display)]
        receipt=dict(application='fixture' if unit=='host_export' else 'image_gen.imagegen',version='fixture',implementation_sha256='fixture',operation_id=ident)
        if unit in ('host_image','host_artifact_refine'):receipt.update(request_id='fixture-'+ident,prompt_sha256=prepared['prompt_sha256'],tool_arguments=prepared['tool_arguments'])
        return self.bridge.plugin_external_step(self.pid,'submit',ident,claim_token=claim['claim_token'],files=files,tool_receipt=receipt)

    def review(self,row,passed=True):
        info=operate(self.store,self.pid,'get',row['id'])
        views=[dict(kind=k,**{x:f[x] for x in ('file','sha256')},finding='Synthetic inspection; not real acceptance') for k,f in [('whole',row['files'][0]),('native_detail',row['files'][0]),('display',row['files'][1])]]
        comparisons=[]
        for f in info['baseline_sources']:
            views.append(dict(kind='baseline',file=f['file'],sha256=f['sha256'],finding='Synthetic baseline inspection'))
            comparisons.append(dict(baseline_sha256=f['sha256'],outcome='not_worse',finding='Synthetic comparison'))
        criteria=[dict(id=c,status='satisfied' if passed else 'not_satisfied',finding='Synthetic observation',repair='字体和材质定向修复') for c in row['quality_contract']['criteria']]
        review=dict(reviewer={'kind':'agent'},criteria=[dict(status='satisfied',evidence='Fixture technical checks')],visual_quality=dict(schema=1,inspections=views,display_size=[16,8],criteria=criteria,comparisons=comparisons))
        if info.get('region_evidence'):
            review['visual_quality']['region_reviews']=[dict(id=r['id'],before_sha256=r['before']['sha256'],after_sha256=r['after']['sha256'],status='satisfied' if passed else 'not_satisfied',finding='Synthetic region evidence only',repair='Synthetic directed correction') for r in info['region_evidence']['regions']]
        return self.bridge.plugin_external_step(self.pid,'review',row['id'],candidate_id=row['candidate_id'],request_id='fixture-review-'+row['id'],review=review)

    def test_individual_hand_evidence_is_bound_to_native_candidate_pixels(self):
        from creative_quality import hand_review_required,validate_hands
        p=self.root/'hands.png'
        Image.new('RGBA',(256,128),'purple').save(p)
        bounds=[10,10,50,60]
        with Image.open(p) as im:
            fingerprint=hashlib.sha256(im.crop(bounds).tobytes()).hexdigest()
        work=dict(requirement='检查手指关节',workflow_context={})
        self.assertTrue(hand_review_required(work,dict(workflow_binding={'run_id':'example'})))
        hand=dict(box=bounds,pixel_sha256=fingerprint,wrist='Fixture wrist',
                  fingers='Fixture fused fingers',contact='Fixture grip',status='not_satisfied')
        evidence=dict(finding='Synthetic evidence for one hand',hands=[hand])
        self.assertEqual(validate_hands(dict(file=p),evidence),['not_satisfied'])
        with self.assertRaisesRegex(ValueError,'原尺寸'):
            validate_hands(dict(file=p),None)
        evidence['hands'][0]['box']=[10,10,55,60]
        with self.assertRaisesRegex(ValueError,'像素不符'):
            validate_hands(dict(file=p),evidence)

    def test_selected_methods_enter_real_host_arguments_and_baselines_are_scoped(self):
        row=self.returned('a');prompt=row['prompt_execution']['tool_arguments']['prompt']
        self.assertIn('适度减少均匀铺满',prompt);self.assertIn('lettering_design',prompt)
        self.assertIn('本款生图前去 AI 预检',prompt)
        stages=snapshot(self.app,self.pid)['nodes']
        self.assertEqual(stages['a-preflight']['status'],'completed')
        self.assertEqual(stages['a-diagnose1']['status'],'awaiting_diagnosis')
        finished=self.returned('a','host_artifact_refine')
        stages=snapshot(self.app,self.pid)['nodes']
        self.assertEqual(stages['a-diagnose1']['status'],'completed')
        self.assertEqual(stages['a-review1']['artifact_stage'],'post_edit_visual_review')
        self.assertEqual(stages['a-compress']['status'],'queued')
        self.review(finished)
        info=operate(self.store,self.pid,'get',row['id'])
        self.assertEqual(len(info['baseline_sources']),1)
        self.assertEqual(start(self.app,self.pid)['id'],self.run['id'])

    def test_clean_first_pass_still_requires_independent_review_prior_to_compression(self):
        from artifact_refinement import DOMAINS,diagnose
        parent=self.returned('a')
        finish=self.step('a','host_artifact_refine')
        diagnose(self.app,self.pid,dict(step_id=finish,parent_candidate_id=parent['candidate_id'],verdict='no_defects',
            observations=[dict(domain=k,finding='Synthetic fixture has no defect',
                               change='No edit needed on fixture',preserve='All current pixels') for k in DOMAINS]))
        staged=snapshot(self.app,self.pid)
        self.assertTrue(staged['nodes']['a-finish1']['edit_skipped'])
        self.assertEqual(staged['nodes']['a-review1']['artifact_stage'],'unchanged_candidate_visual_review')
        self.assertEqual(staged['nodes']['a-compress']['status'],'queued')
        self.assertFalse(staged['selected_deliveries'])
        self.review(parent)
        self.assertEqual(staged['nodes']['a-review1']['source_step'],parent['id'])
        self.assertEqual(snapshot(self.app,self.pid)['nodes']['a-review1']['status'],'completed')

    def test_failure_replans_only_one_work_and_requires_its_own_pass(self):
        self.returned('a');row=self.returned('a','host_artifact_refine');self.review(row,False)
        current=snapshot(self.app,self.pid)
        self.assertTrue(any(e['kind']=='targeted_rework' for e in current['events']))
        self.assertEqual(len([a for a in current['next_actions'] if a['deliverable_id']=='b']),1)
        self.assertEqual(self.step('b'),next(a['step_id'] for a in self.run['next_actions'] if a['deliverable_id']=='b'))
        repaired=self.returned('a','host_artifact_refine');self.assertEqual(repaired['target_profile']['parent_candidate_id'],row['candidate_id'])
        self.assertIn('本次只编辑',repaired['prompt_execution']['prompt'])
        self.review(repaired)
        self.assertEqual(snapshot(self.app,self.pid)['production_completed'],False)

    def test_original_composition_regression_rebinds_real_tool_input_to_original(self):
        self.returned('a');failed=self.returned('a','host_artifact_refine');self.review(failed)
        info=operate(self.store,self.pid,'get',failed['id'])
        evidence=copy.deepcopy(info['review']['evidence'])
        next(c for c in evidence['visual_quality']['criteria'] if c['id']=='composition')['status']='not_satisfied'
        original=next(b for b in info['baseline_sources'] if b['role']=='reference')
        next(c for c in evidence['visual_quality']['comparisons'] if c['baseline_sha256']==original['sha256'])['outcome']='regressed'
        self.bridge.plugin_external_step(self.pid,'reassess',failed['id'],candidate_id=failed['candidate_id'],request_id='original-regression',reason='Synthetic composition regression',review=evidence)
        # Only the rejected work changes; its next edit uses the original bytes.
        repaired=self.returned('a','host_image')
        target=repaired['target_profile'];self.assertTrue(target['reference_rebase'])
        self.assertNotIn('parent_candidate_id',target)
        self.assertEqual(repaired['prompt_execution']['tool_arguments']['referenced_image_paths'],[original['file']])
        self.assertEqual(self.step('b'),next(a['step_id'] for a in self.run['next_actions'] if a['deliverable_id']=='b'))

    def test_complete_two_real_receipt_paths_without_auto_approving_or_cross_delivery(self):
        for key in ('a','b'):
            row=self.returned(key)
            with self.assertRaises(ValueError):self.bridge.plugin_select_delivery(self.pid,row['candidate_id'],row['files'][0]['file'],row['files'][0]['sha256'])
            self.review(self.returned(key,'host_artifact_refine'))
            self.returned(key,'host_export')
            action=next(a for a in snapshot(self.app,self.pid)['next_actions'] if a['deliverable_id']==key and a['unit']=='host_review')
            compressed=operate(self.store,self.pid,'get',action['step_id'])
            self.assertTrue(compressed['tool_receipt']['compression_proofs'][0]['lossless'])
            self.review(compressed)
        final=snapshot(self.app,self.pid)
        self.assertTrue(final['production_completed']);self.assertEqual(set(final['selected_deliveries']),{'a','b'})
        self.assertFalse(final['human_accepted'])

    def test_animation_continuation_requires_real_frames_playback_and_sequence_archive(self):
        from sequence_composition import animate
        self.returned('a',transparent=True);self.review(self.returned('a','host_artifact_refine',transparent=True));self.returned('a','host_export',transparent=True)
        static=operate(self.store,self.pid,'get',self.step('a','host_review'));self.review(static)
        plan=dict(request_id='fixture-animation',profiles=[dict(id='a',profile='dragon_glow',frames=8,fps=8,strength=1)],finding='Synthetic request for frames, not art acceptance')
        run=animate(self.app,self.pid,plan);self.assertNotIn('a',run['selected_deliveries'])
        with self.assertRaisesRegex(ValueError,'序列帧'):self.bridge.plugin_select_delivery(self.pid,static['candidate_id'],static['files'][0]['file'],static['files'][0]['sha256'])
        self.assertEqual(animate(self.app,self.pid,plan)['plan']['sha256'],run['plan']['sha256'])
        node=next(n for n in run['next_actions'] if n['unit']=='host_animate')
        from unittest.mock import patch
        from title_theme_motion import frame as real_frame
        count=0
        def interrupted(state,t):
            nonlocal count
            count+=1
            if count==2:raise RuntimeError('Synthetic interrupted native frame')
            return real_frame(state,t)
        with patch('title_theme_motion.frame',side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError,'interrupted'):animate(self.app,self.pid,dict(node_id=node['node_id'],request_id='fixture-native-render'))
        with self.assertRaisesRegex(ValueError,'检查点'):animate(self.app,self.pid,dict(node_id=node['node_id'],request_id='fixture-unsafe-retry'))
        folder=self.root/'workflow-results'/run['id']/node['node_id'];checkpoint=folder/'render-state.json';prefix=hashlib.sha256((folder/'frame-0000.png').read_bytes()).hexdigest()
        claim=operate(self.store,self.pid,'claim',node['step_id'],owner='native-title-sequence',session_id=run['id'],scene_id=node['step_id'])
        operate(self.store,self.pid,'reconcile',node['step_id'],claim_token=claim['claim_token'],evidence=dict(execution_state='checkpoint',operation_id=node['step_id'],checkpoint_path=str(checkpoint.resolve()),checkpoint_sha256=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),observation='Synthetic native worker stopped after one saved frame; actual prefix and checkpoint verified.'))
        from external_steps import _stage
        from workflow_composition import advance
        def fail_archive(store,pid,files):
            if any(Path(f['path']).name=='title-sequence-complete.zip' for f in files):
                raise OSError(28,'No space left on device')
            return _stage(store,pid,files)
        with patch('external_steps._stage',side_effect=fail_archive), self.assertRaises(OSError):
            animate(self.app,self.pid,dict(node_id=node['node_id'],request_id='fixture-native-explicit-resume'))
        pending=next(r for r in self.store.get(self.pid)['external_steps'].values() if r.get('prepared_sequence_return'))
        marker=pending['prepared_sequence_return']
        operate(self.store,self.pid,'reconcile',pending['id'],claim_token=pending['claim_token'],
                evidence=dict(execution_state='checkpoint',operation_id=pending['id'],checkpoint_path=marker['path'],
                              checkpoint_sha256=marker['sha256'],observation='Fixture: checked packaged files after staging failed.'))
        resume=dict(node_id=pending['target_profile']['workflow_binding']['node_id'],request_id='fixture-submit-existing')
        with patch('title_scene_delivery.package',side_effect=AssertionError('unexpected repack')), patch('title_compact_runtime.export',side_effect=AssertionError('unexpected export')):
            advance(self.app,self.pid,native_resume=resume)
        self.assertEqual(hashlib.sha256((folder/'frame-0000.png').read_bytes()).hexdigest(),prefix)
        row=operate(self.store,self.pid,'get',self.step('a','host_review'));seq=row['tool_receipt']['sequence']
        self.assertEqual(len(seq['native_frame_sha256']),8);self.assertTrue(row['quality_contract']['animated'])
        import zipfile
        archive=next(f['file'] for f in row['files'] if f['sha256']==seq['archive_sha256'])
        with zipfile.ZipFile(archive) as z:
            for prefix,hashes in [('native/',seq['native_frame_sha256']),('display-16x8/',seq['display_frame_sha256'])]:
                for i,h in enumerate(hashes):self.assertEqual(hashlib.sha256(z.read(prefix+f'frame-{i:04}.png')).hexdigest(),h)
        self.assertIn('motion_rhythm',row['quality_contract']['criteria'])
        info=operate(self.store,self.pid,'get',row['id']);files={f['sha256']:f for f in row['files']}
        views=[dict(kind='whole',file=files[h]['file'],sha256=h,finding='Synthetic frame inspection, not art approval') for h in seq['native_frame_sha256']]
        views += [dict(kind='native_detail',**{k:row['files'][0][k] for k in ('file','sha256')},finding='Synthetic native fixture'),dict(kind='display',**{k:row['files'][1][k] for k in ('file','sha256')},finding='Synthetic display fixture')]
        views += [dict(kind='baseline',**{k:b[k] for k in ('file','sha256')},finding='Synthetic baseline') for b in info['baseline_sources']]
        evidence=dict(reviewer=dict(kind='agent'),criteria=[dict(status='satisfied',evidence='Synthetic checks')],visual_quality=dict(schema=1,display_size=[16,8],inspections=views,criteria=[dict(id=k,status='satisfied',finding='Synthetic observation') for k in row['quality_contract']['criteria']],comparisons=[dict(baseline_sha256=b['sha256'],outcome='not_worse',finding='Synthetic comparison') for b in info['baseline_sources']]))
        evidence['visual_quality']['region_reviews']=[dict(id=r['id'],before_sha256=r['before']['sha256'],after_sha256=r['after']['sha256'],status='satisfied',finding='Synthetic frame base surface proof') for r in info.get('region_evidence',{}).get('regions',[])]
        with self.assertRaisesRegex(ValueError,'播放文件'):
            self.bridge.plugin_external_step(self.pid,'review',row['id'],candidate_id=row['candidate_id'],request_id='fixture-missing-playback',review=evidence)
        missing=copy.deepcopy(evidence);missing['visual_quality']['inspections']=[v for v in views if v['sha256']!=seq['native_frame_sha256'][3]]
        with self.assertRaisesRegex(ValueError,'逐一检查'):
            self.bridge.plugin_external_step(self.pid,'review',row['id'],candidate_id=row['candidate_id'],request_id='fixture-missing-frame',review=missing)
        preview=files[seq['preview_sha256']];evidence['visual_quality']['playback']=dict(file=preview['file'],sha256=preview['sha256'],cycles_observed=2,finding='Synthetic playback evidence, not real-world acceptance')
        with self.assertRaisesRegex(ValueError,'display_playback'):
            self.bridge.plugin_external_step(self.pid,'review',row['id'],candidate_id=row['candidate_id'],request_id='fixture-native-only',review=evidence)
        display=files[seq['display_preview_sha256']]
        evidence['visual_quality']['display_playback']=dict(file=display['file'],sha256=display['sha256'],cycles_observed=2,finding='Synthetic game-size loop observation')
        self.bridge.plugin_external_step(self.pid,'review',row['id'],candidate_id=row['candidate_id'],request_id='fixture-real-sequence-review',review=evidence)
        selected=snapshot(self.app,self.pid)['selected_deliveries']['a'];self.assertTrue(selected['file'].endswith('.zip'))
        self.assertEqual(selected['sha256'],seq['archive_sha256'])
        rejected=copy.deepcopy(evidence)
        next(c for c in rejected['visual_quality']['criteria'] if c['id']=='motion_rhythm').update(status='not_satisfied',repair='Synthetic lower strength correction')
        self.bridge.plugin_external_step(self.pid,'reassess',row['id'],candidate_id=row['candidate_id'],request_id='fixture-motion-reassessment',reason='Synthetic rhythm regression',review=rejected)
        self.assertNotIn('a',snapshot(self.app,self.pid)['selected_deliveries'])
        self.assertTrue(any(n['status']=='animation_rework' for n in snapshot(self.app,self.pid)['next_actions']))
        plan['request_id']='fixture-animation-repair';plan['profiles'][0]['strength']=.7
        repaired=animate(self.app,self.pid,plan)
        self.assertTrue(any(n['unit']=='host_animate' and n['node_id']!=node['node_id'] for n in repaired['next_actions']))

    def test_project_snapshot_exposes_only_sanitized_actual_sequence_progress(self):
        from production_panel import project_state
        self.store.change(self.pid,lambda d:d.update(sequence_progress=dict(a=dict(stage='animation_frames',completed=7,total=20,source_sha256='private'),invalid=dict(stage='bad',completed=99,total=20)),delivery_scope=dict(media='title_animation',finding='Premium motion requested',secret='hidden')))
        value=project_state(self.store,self.pid)
        self.assertEqual(value['sequence_progress'],dict(a=dict(stage='animation_frames',completed=7,total=20)))
        self.assertEqual(value['delivery_scope'],dict(media='title_animation',finding='Premium motion requested'))

    def test_surface_revision_requires_every_actual_changed_crop_and_blocks_old_delivery(self):
        from surface_refinement import refine,validate
        from creative_quality import require_delivery_review
        self.returned('a',transparent=True);self.review(self.returned('a','host_artifact_refine',transparent=True));self.returned('a','host_export',transparent=True)
        source=operate(self.store,self.pid,'get',self.step('a','host_review'));self.review(source)
        regions=[dict(id='metal',box=[.1,.2,.5,.7],defect='pseudo_texture',finding='Synthetic unwanted marks',change='Synthetic smoother plane',preserve='Synthetic silhouette'),dict(id='joint',box=[.5,.2,.9,.7],defect='fused_structure',finding='Synthetic fused joint',change='Synthetic coherent joint',preserve='Synthetic fixture identity')]
        value=dict(request_id='synthetic-material-correction',finding='Synthetic user region correction',deliverables=[dict(id='a',source_candidate_id=source['candidate_id'],regions=regions)])
        run=refine(self.app,self.pid,value);self.assertNotIn('a',run['selected_deliveries'])
        self.assertNotEqual(run['status'],'review_invalidated')
        self.assertEqual(refine(self.app,self.pid,value)['plan']['sha256'],run['plan']['sha256'])
        with self.assertRaisesRegex(ValueError,'旧候选'):require_delivery_review(self.store.get(self.pid),source)
        ident=self.step('a','host_artifact_refine');before=operate(self.store,self.pid,'get',ident)['region_evidence']
        self.assertTrue(all('before' in r and 'after' not in r for r in before['regions']))
        row=self.returned('a','host_artifact_refine',transparent=True,fill='cyan')
        info=operate(self.store,self.pid,'get',row['id']);proof=info['region_evidence'];self.assertTrue(all(r['changed_pixels']>0 for r in proof['regions']))
        with self.assertRaisesRegex(ValueError,'每处缺陷'):validate(self.store.directory(self.pid),row,{})
        reviews=[dict(id=r['id'],before_sha256=r['before']['sha256'],after_sha256=r['after']['sha256'],status='satisfied',finding='Synthetic changed region, not real art acceptance') for r in proof['regions']]
        self.assertEqual(validate(self.store.directory(self.pid),row,dict(region_reviews=reviews)),['satisfied','satisfied'])
        empty=self.root/'erased-region.png';Image.new('RGBA',(32,16)).save(empty)
        erased=copy.deepcopy(row);erased['files'][0].update(file=str(empty.resolve()),sha256=hashlib.sha256(empty.read_bytes()).hexdigest())
        from surface_refinement import evidence as region_evidence
        erased_proof=region_evidence(self.store.directory(self.pid),erased)
        erased_reviews=[dict(id=r['id'],before_sha256=r['before']['sha256'],after_sha256=r['after']['sha256'],status='satisfied',finding='Synthetic invalid erasure') for r in erased_proof['regions']]
        with self.assertRaisesRegex(ValueError,'主体被移走或清空'):validate(self.store.directory(self.pid),erased,dict(region_reviews=erased_reviews))
        tampered=copy.deepcopy(reviews);tampered[0]['after_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'实际修改前后'):validate(self.store.directory(self.pid),row,dict(region_reviews=tampered))
        views=[dict(kind=k,file=f['file'],sha256=f['sha256'],finding='Synthetic visual fixture') for k,f in [('whole',row['files'][0]),('native_detail',row['files'][0]),('display',row['files'][1])]]
        views += [dict(kind='baseline',file=b['file'],sha256=b['sha256'],finding='Synthetic baseline fixture') for b in info['baseline_sources']]
        review=dict(reviewer=dict(kind='agent'),criteria=[dict(status='satisfied',evidence='Synthetic technical checks')],visual_quality=dict(schema=1,display_size=[16,8],inspections=views,region_reviews=reviews,criteria=[dict(id=k,status='satisfied',finding='Synthetic condition only') for k in row['quality_contract']['criteria']],comparisons=[dict(baseline_sha256=b['sha256'],outcome='not_worse',finding='Synthetic comparison') for b in info['baseline_sources']]))
        self.bridge.plugin_external_step(self.pid,'review',row['id'],candidate_id=row['candidate_id'],request_id='synthetic-regional-pass',review=review)
        export=operate(self.store,self.pid,'get',self.step('a','host_export'))
        self.assertEqual(export['target_profile']['surface_contract']['id'],proof['contract_id'])

    def test_explicit_pending_candidate_replacement_never_replays_an_unknown_native_request(self):
        from sequence_composition import animate
        self.returned('a',transparent=True);self.review(self.returned('a','host_artifact_refine',transparent=True));self.returned('a','host_export',transparent=True)
        self.review(operate(self.store,self.pid,'get',self.step('a','host_review')))
        value=dict(request_id='first-native',profiles=[dict(id='a',profile='dragon_glow',frames=8,fps=8,strength=1)],finding='Synthetic baseline animation')
        run=animate(self.app,self.pid,value);node=next(n for n in run['next_actions'] if n['unit']=='host_animate')
        revised=copy.deepcopy(value);revised.update(request_id='premium-correction',replace_pending=True,finding='Synthetic user premium correction');revised['profiles'][0]['profile']='dragon_royal'
        with self.assertRaisesRegex(ValueError,'先处理原节点'):animate(self.app,self.pid,revised)
        animate(self.app,self.pid,dict(node_id=node['node_id'],request_id='render-baseline'))
        old=operate(self.store,self.pid,'get',self.step('a','host_review'))
        run=animate(self.app,self.pid,revised)
        self.assertEqual(run['nodes']['a-animation1-final']['status'],'superseded')
        self.assertEqual(old['review']['status'],'pending')
        self.assertEqual(next(n for n in run['next_actions'] if n['unit']=='host_animate')['parameters']['sequence']['profile'],'dragon_royal')

    def test_initial_animation_requirement_includes_frames_and_survives_keyframe_rework(self):
        from workflow_engine import control
        control(self.app,self.pid,'cancel')
        self.store.change(self.pid,lambda d:d['workflow_context'].update(kind='animation'))
        p=self.store.get(self.pid)
        compose(self.app,self.pid,dict(host_tools=['image_gen.imagegen'],deliverables=[dict(id='a',name='剑开天门',reference_sha256=[p['attachments'][0]['sha256']],canvas=[32,16],display_size=[16,8])]))
        run=start(self.app,self.pid)
        self.assertEqual(run['plan']['deliverables'][0]['sequence']['frames'],20)
        self.returned('a',transparent=True);self.review(self.returned('a','host_artifact_refine',transparent=True),False)
        self.assertTrue(any(n['id']=='a-repair1-animate' for n in snapshot(self.app,self.pid)['plan']['nodes']))
        self.review(self.returned('a','host_artifact_refine',transparent=True));self.returned('a','host_export',transparent=True)
        row=operate(self.store,self.pid,'get',self.step('a','host_review'))
        self.assertEqual(row['quality_contract']['stage'],'keyframe');self.assertFalse(row['quality_contract']['animated'])
        self.review(row)
        current=snapshot(self.app,self.pid)
        self.assertFalse(current['production_completed']);self.assertEqual(current['selected_deliveries'],{})
        self.assertTrue(any(n['unit']=='host_animate' for n in current['next_actions']))

    def test_animation_revision_reuses_reviewed_keyframe_and_registers_thirty_frames(self):
        from sequence_composition import animate
        from workflow_engine import control
        control(self.app,self.pid,'cancel');self.store.change(self.pid,lambda d:d['workflow_context'].update(kind='animation'))
        p=self.store.get(self.pid)
        compose(self.app,self.pid,dict(host_tools=['image_gen.imagegen'],deliverables=[dict(id='a',name='剑开天门',reference_sha256=[p['attachments'][0]['sha256']],canvas=[32,16],display_size=[16,8])]))
        start(self.app,self.pid);self.returned('a',transparent=True);self.review(self.returned('a','host_artifact_refine',transparent=True));self.returned('a','host_export',transparent=True)
        self.review(operate(self.store,self.pid,'get',self.step('a','host_review')))
        original=snapshot(self.app,self.pid);node=next(n for n in original['next_actions'] if n['unit']=='host_animate')
        animate(self.app,self.pid,dict(node_id=node['node_id'],request_id='first-source-bound-sequence'))
        self.assertFalse(self.store.get(self.pid).get('selected_deliveries'));self.assertFalse(self.store.get(self.pid).get('sequence_sources'))
        revised=animate(self.app,self.pid,dict(request_id='smooth-thirty-frame-correction',replace_pending=True,finding='Synthetic: preserve latest keyframe, fix playback cadence without new image generation.',profiles=[dict(id='a',profile='sword_royal',frames=30,fps=15,strength=1)]))
        node=next(n for n in revised['next_actions'] if n['unit']=='host_animate')
        rendered=animate(self.app,self.pid,dict(node_id=node['node_id'],request_id='render-thirty-real-frames'))
        final=next(n for n in rendered['next_actions'] if n['unit']=='host_review')
        row=operate(self.store,self.pid,'get',final['step_id'])
        self.assertEqual(len(row['files']),70)
        self.assertEqual(len(row['tool_receipt']['sequence']['native_frame_sha256']),30)
        self.assertEqual(len(row['tool_receipt']['sequence']['display_frame_sha256']),30)
        progress=self.store.get(self.pid)['sequence_progress']['a']
        self.assertEqual((progress['completed'],progress['total'],progress['stage']),(30,30,'awaiting_visual_review'))

    def test_final_visual_failure_keeps_executed_compression_as_rework_input(self):
        from workflow_composition import advance,_load
        from workflow_engine import save
        self.returned('a');self.review(self.returned('a','host_artifact_refine'));self.returned('a','host_export')
        row=operate(self.store,self.pid,'get',self.step('a','host_review'));self.review(row,False)
        self.assertEqual(snapshot(self.app,self.pid)['nodes']['a-compress']['status'],'completed')
        self.assertTrue(self.step('a','host_image'))
        # A prior 0.7.15 run is repaired using its verified receipt, without a new encoder call.
        run=_load(self.app,self.pid);run['nodes']['a-compress']['status']='superseded';save(self.app,run)
        before=len(self.store.get(self.pid)['external_steps']);advance(self.app,self.pid)
        self.assertEqual(snapshot(self.app,self.pid)['nodes']['a-compress']['status'],'completed')
        self.assertEqual(len(self.store.get(self.pid)['external_steps']),before)

    def test_unplanned_step_cannot_be_claimed_and_input_change_invalidates_run(self):
        operate(self.store,self.pid,'create','free',capabilities=['image_generation'])
        with self.assertRaisesRegex(ValueError,'组合计划'):operate(self.store,self.pid,'claim','free',owner='fixture',session_id='fixture',scene_id='free')
        self.store.change(self.pid,lambda d:d.update(requirement=d['requirement']+' changed'))
        self.assertFalse(snapshot(self.app,self.pid)['production_completed'])

    def test_native_resume_requires_reconciliation_and_stable_id_and_never_replays_models(self):
        from unittest.mock import patch
        from workflow_composition import advance
        self.returned('a');self.review(self.returned('a','host_artifact_refine'))
        with patch('compression_pipeline.optimize_png',side_effect=RuntimeError('Synthetic native interruption')):
            with self.assertRaisesRegex(RuntimeError,'native interruption'):self.returned('a','host_export')
        step=next(r for r in self.store.get(self.pid)['external_steps'].values() if r['id'].endswith('a-compress'))
        value=dict(node_id='a-compress',request_id='explicit-native-resume')
        with self.assertRaisesRegex(ValueError,'reconcile'):advance(self.app,self.pid,native_resume=value)
        parent=next(r for r in self.store.get(self.pid)['external_steps'].values() if r.get('candidate_id')==step['target_profile']['parent_candidate_id'])
        checkpoint=parent['files'][0]
        operate(self.store,self.pid,'reconcile',step['id'],claim_token=step['claim_token'],evidence=dict(execution_state='checkpoint',operation_id=step['id'],checkpoint_path=checkpoint['file'],checkpoint_sha256=checkpoint['sha256'],observation='Synthetic native worker stopped; source export is the verified checkpoint; no model request.'))
        result=advance(self.app,self.pid,native_resume=value)
        self.assertTrue(any(a['unit']=='host_review' and a['deliverable_id']=='a' for a in result['next_actions']))
        count=len(self.store.get(self.pid)['external_steps'])
        advance(self.app,self.pid,native_resume=value)
        self.assertEqual(len(self.store.get(self.pid)['external_steps']),count)
        with self.assertRaisesRegex(ValueError,'模型请求'):advance(self.app,self.pid,native_resume=dict(node_id='b-make1',request_id='forbidden-model-replay'))

    def test_public_pause_stops_the_composed_orchestrator(self):
        from api_plugin import initialize
        initialize(self.app)
        self.bridge.plugin_pause(self.pid)
        self.assertEqual(snapshot(self.app,self.pid)['next_actions'],[])
        self.assertEqual(snapshot(self.app,self.pid)['status'],'paused')
        resumed=self.bridge.plugin_continue(self.pid,'resume-composition')
        self.assertEqual(resumed['status'],'awaiting_host')
        count=len(self.store.get(self.pid)['external_steps'])
        self.bridge.plugin_continue(self.pid,'resume-composition')
        self.assertEqual(len(self.store.get(self.pid)['external_steps']),count)
        self.assertFalse(self.store.get(self.pid).get('pause_requested'))

    def test_plugin_settings_roundtrip_accepts_routing_metadata(self):
        from production_store import ProductionStore
        p=self.store.get(self.pid);settings=dict(p['settings'],execution_backend='host_session',requires_image_generation=True)
        self.assertEqual(ProductionStore.settings(settings)['execution_backend'],'host_session')

    def test_pause_resume_and_start_after_rework_are_idempotent(self):
        from workflow_engine import control
        ident=self.step('a')
        self.assertEqual(control(self.app,self.pid,'pause')['status'],'paused')
        self.assertEqual(snapshot(self.app,self.pid)['next_actions'],[])
        with self.assertRaisesRegex(ValueError,'有效组合'):operate(self.store,self.pid,'claim',ident,owner='fixture',session_id='fixture',scene_id=ident)
        self.assertEqual(control(self.app,self.pid,'resume')['status'],'awaiting_host')
        self.returned('a');self.review(self.returned('a','host_artifact_refine'),False)
        self.assertEqual(start(self.app,self.pid)['id'],self.run['id'])

    def test_diagnosis_is_required_and_edit_working_copy_preserves_source_rgba(self):
        parent=self.returned('a');ident=self.step('a','host_artifact_refine')
        claim=self.bridge.plugin_external_step(self.pid,'claim',ident,owner='fixture',session_id='fixture',scene_id=ident)
        prepared=claim['edit_input'];transform=prepared['transform'];self.assertTrue(transform['source_pixels_unchanged'])
        with Image.open(prepared['file']) as im,Image.open(parent['files'][0]['file']) as source:
            x,y=transform['offset'];self.assertEqual(im.crop((x,y,x+source.width,y+source.height)).tobytes(),source.convert('RGBA').tobytes())
        with self.assertRaisesRegex(ValueError,'逐项诊断'):
            self.bridge.plugin_external_step(self.pid,'prompt',ident,claim_token=claim['claim_token'],optimized_prompt='Synthetic fixture',target_tool='image_gen.imagegen',tool_arguments=dict(referenced_image_paths=[prepared['file']]))

    def test_native_repair_reuses_mask_and_proves_outside_pixels_unchanged(self):
        from workflow_composition import native_repair
        self.returned('a');failed=self.returned('a','host_artifact_refine');self.review(failed,False)
        action=next(a for a in snapshot(self.app,self.pid)['next_actions'] if a['deliverable_id']=='a')
        value=dict(node_id=action['node_id'],source_step_id=failed['id'],remove_boxes=[[0,0,2,2]],finding='Synthetic alpha correction, not art acceptance')
        run=native_repair(self.app,self.pid,value)
        step=next(a['step_id'] for a in run['next_actions'] if a['deliverable_id']=='a')
        row=operate(self.store,self.pid,'get',step);self.assertTrue(row['tool_receipt']['outside_rgba_unchanged'])
        with Image.open(row['files'][0]['file']) as im,Image.open(failed['files'][0]['file']) as before:
            self.assertEqual(im.getpixel((0,0))[3],0);self.assertEqual(im.getpixel((3,3)),before.getpixel((3,3)))
        self.assertEqual(row['tool_receipt']['changed_pixels'],4);self.review(row)

    def test_explicit_native_canvas_fit_uses_registered_source_and_rejects_content_clipping(self):
        from workflow_composition import native_repair
        self.returned('a',transparent=True);failed=self.returned('a','host_artifact_refine',transparent=True);self.review(failed,False)
        action=next(a for a in snapshot(self.app,self.pid)['next_actions'] if a['deliverable_id']=='a')
        value=dict(node_id=action['node_id'],source_step_id=failed['id'],remove_boxes=[],finding='Synthetic explicit alpha-bounds fit',canvas_fit=dict(source_sha256=failed['files'][0]['sha256'],source_box=[4,4,20,12],target_box=[1,1,31,15]))
        with self.assertRaisesRegex(ValueError,'丢弃明显可见主体'):native_repair(self.app,self.pid,value)
        self.assertEqual(self.step('a','host_artifact_refine'),action['step_id'])
        value['canvas_fit']['source_box']=[2,2,30,14]
        run=native_repair(self.app,self.pid,value);row=operate(self.store,self.pid,'get',next(a['step_id'] for a in run['next_actions'] if a['deliverable_id']=='a'))
        proof=row['tool_receipt'];self.assertEqual(proof['canvas_fit']['max_discarded_alpha'],0)
        self.assertTrue(proof['canvas_fit']['uniform_scale']);self.assertFalse(proof['outside_rgba_unchanged']);self.assertEqual(proof['model_calls'],0)

    def test_original_reference_material_transfer_executes_in_the_real_composed_mask_adapter(self):
        from workflow_composition import native_repair
        from surface_refinement import refine
        self.returned('a');failed=self.returned('a','host_artifact_refine');self.review(failed,False)
        refine(self.app,self.pid,dict(request_id='fixture-vfx-restoration',finding='Synthetic user restores original light',deliverables=[dict(id='a',source_candidate_id=failed['candidate_id'],regions=[dict(id='light',box=[.1,.2,.9,.8],defect='lighting',finding='Synthetic dimmed light',change='Synthetic original restore',preserve='Original light fixture')])]))
        action=next(a for a in snapshot(self.app,self.pid)['next_actions'] if a['deliverable_id']=='a')
        project=self.store.get(self.pid);ref=project['attachments'][0]
        run=native_repair(self.app,self.pid,dict(node_id=action['node_id'],source_step_id=failed['id'],remove_boxes=[],finding='Synthetic original light preservation',donor_restore=dict(base_reference_sha256=ref['sha256'],material_boxes=[[0,0,32,16]],protect_boxes=[[0,0,4,4]])))
        row=operate(self.store,self.pid,'get',next(a['step_id'] for a in run['next_actions'] if a['deliverable_id']=='a'))
        proof=row['tool_receipt'];self.assertEqual(proof['base_reference_sha256'],ref['sha256']);self.assertEqual(proof['donor_candidate_id'],failed['candidate_id'])
        self.assertTrue(proof['outside_rgba_unchanged']);self.assertTrue(proof['protected_rgba_unchanged']);self.assertTrue(proof['alpha_unchanged'])
        self.assertEqual(proof['model_calls'],0);self.assertEqual(len(row['files']),4)
        self.assertEqual(row['target_profile']['surface_contract']['id'],self.store.get(self.pid)['surface_revisions']['a']['id'])

    def test_compiler_rejects_missing_fixed_stage_and_cross_work_dependency(self):
        from work_library import compile_plan
        original=copy.deepcopy(self.store.get(self.pid)['work_plan'])
        value={k:original[k] for k in ('title','nodes','mode','deliverables','requirement_digest','concurrency')}
        for n in value['nodes']:n.pop('unit_version',None)
        bad=copy.deepcopy(value);node=next(n for n in bad['nodes'] if n['id']=='a-review1');node['depends_on']=['b-finish1']
        with self.assertRaisesRegex(ValueError,'不同作品'):compile_plan(bad,self.pid)
        bad=copy.deepcopy(value);bad['nodes']=[n for n in bad['nodes'] if n['id']!='a-finish1'];next(n for n in bad['nodes'] if n['id']=='a-review1')['depends_on']=['a-make1']
        with self.assertRaisesRegex(ValueError,'必须拼接'):compile_plan(bad,self.pid)

    def test_export_cannot_be_selected_before_mandatory_compression(self):
        self.returned('a');self.review(self.returned('a','host_artifact_refine'));row=self.returned('a','host_export')
        self.review(row)
        with self.assertRaisesRegex(ValueError,'固定无损压缩'):self.bridge.plugin_select_delivery(self.pid,row['candidate_id'],row['files'][0]['file'],row['files'][0]['sha256'])

    def test_catalog_has_native_and_guide_status_and_never_loads_credentials(self):
        from unittest.mock import patch
        from workflow_repository import catalog
        with patch('api_settings.load_api_settings',side_effect=AssertionError('No secrets')):value=catalog()
        self.assertEqual(value['counts']['units'],29)
        self.assertEqual(value['mandatory_stages'],['host_artifact_preflight','host_artifact_diagnose','host_artifact_refine','host_review','host_compress'])
        self.assertEqual(len(value['refinement']['phases']),5);self.assertFalse(value['credentials_loaded'])

    def test_qijimu_map_prepare_uses_map_steps_and_keeps_other_workflows_routed(self):
        from workflow_repository import skill_catalog, skills_for
        from workflow_context import prepare
        catalog = {item['id'] for item in skill_catalog()}
        self.assertIn('qijimu-map-production', catalog)
        for brief in ('QiJiMU 地图绘制', '奇迹 MU 小地图底图重做', '魔之谷绘制地图'):
            with self.subTest(brief=brief):
                result = prepare(self.app, brief)
                self.assertEqual(result['workflow']['label'], 'QiJiMU 地图制作')
                self.assertIn(('readback','原生读回与坐标校验'), result['workflow']['steps'])
                self.assertEqual([item['id'] for item in result['workflow_skills']], ['qijimu-map-production'])
                self.assertNotIn('painting_baseline', result)
                self.assertEqual(result['model_calls'], 0)
        icon = skills_for(None, 'game_ui', 'QiJiMU 制作地图图标')
        self.assertEqual([item['id'] for item in icon], ['baoyu-image-gen'])
        effect = skills_for(None, 'vfx', 'QiJiMU 地图上的技能特效')
        self.assertEqual([item['id'] for item in effect], ['qijimu-asset-pipeline','qijimu-skill-vfx'])

    def test_independent_bridges_cannot_overwrite_each_others_diagnoses(self):
        from concurrent.futures import ThreadPoolExecutor
        from artifact_refinement import DOMAINS,diagnose
        parents={key:self.returned(key) for key in ('a','b')}
        def worker(key):
            bridge=ProductionBridge(self.root)
            try:
                return diagnose(_app(bridge),self.pid,dict(step_id=self.step(key,'host_artifact_refine'),parent_candidate_id=parents[key]['candidate_id'],observations=[dict(domain=k,finding='Synthetic concurrent '+key,change='Synthetic edit',preserve='Synthetic identity') for k in DOMAINS],regions=[dict(id='fixture',box=[.1,.2,.9,.8],defect='pseudo_texture',finding='Synthetic detail',change='Synthetic change',preserve='Fixture')]))
            finally:bridge.close()
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(worker,('a','b')))
        current=snapshot(self.app,self.pid)
        self.assertEqual({current['nodes'][k+'-finish1']['artifact_diagnosis']['sha256'] for k in ('a','b')},{r['sha256'] for r in results})

    def test_reassess_revokes_only_the_selected_failed_work(self):
        compressed={}
        for key in ('a','b'):
            self.returned(key);self.review(self.returned(key,'host_artifact_refine'));self.returned(key,'host_export')
            ident=next(a['step_id'] for a in snapshot(self.app,self.pid)['next_actions'] if a['deliverable_id']==key)
            row=operate(self.store,self.pid,'get',ident);self.review(row);compressed[key]=operate(self.store,self.pid,'get',ident)
        self.assertTrue(snapshot(self.app,self.pid)['production_completed'])
        row=compressed['a'];evidence=copy.deepcopy(row['review']['evidence']);c=evidence['visual_quality']['criteria'][0]
        c.update(status='not_satisfied',finding='Synthetic later-discovered defect',repair='Synthetic targeted correction')
        self.bridge.plugin_external_step(self.pid,'reassess',row['id'],candidate_id=row['candidate_id'],request_id='synthetic-reassess',reason='Synthetic correction',review=evidence)
        final=snapshot(self.app,self.pid);self.assertFalse(final['production_completed']);self.assertNotIn('a',final['selected_deliveries']);self.assertIn('b',final['selected_deliveries'])

    def test_native_compression_refresh_is_idempotent_and_never_regenerates(self):
        from workflow_composition import optimize_delivery
        self.returned('a');self.review(self.returned('a','host_artifact_refine'));self.returned('a','host_export')
        ident=next(a['step_id'] for a in snapshot(self.app,self.pid)['next_actions'] if a['deliverable_id']=='a');self.review(operate(self.store,self.pid,'get',ident))
        count=len(self.store.get(self.pid)['external_steps']);value=dict(deliverable_ids=['a'],request_id='synthetic-native-refresh')
        refreshed=optimize_delivery(self.app,self.pid,value);self.assertNotIn('a',refreshed['selected_deliveries'])
        action=next(a for a in refreshed['next_actions'] if a['deliverable_id']=='a');self.assertEqual(action['unit'],'host_review')
        self.assertEqual(len(self.store.get(self.pid)['external_steps']),count+1)
        self.assertEqual(optimize_delivery(self.app,self.pid,value)['plan']['sha256'],refreshed['plan']['sha256'])


if __name__=='__main__':unittest.main()
