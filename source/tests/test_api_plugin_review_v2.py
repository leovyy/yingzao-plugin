"""Evidence-bound Agent review protocol 2; no model or API calls."""
import copy
import hashlib
import json
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
from api_plugin_review import state,submit,schemas
from production_engine import import_result
from workbench_core import Workbench


class PluginReviewV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Workbench(self.temp.name);self.pid=self.app.store.create('红色按钮；文字可读；透明边缘')['id']
        self.bridge=SimpleNamespace(store=self.app.store,_configured_app=self.app,guard=threading.RLock())
        self.app.store.change(self.pid,lambda p:(p.update(review_policy='host_chat',api_plugin=dict(review_surface='host_chat',review_protocol=2),
            creation_workflow=dict(kind='image')),p['settings'].update(mode='live',delivery='images')))
        self.aid=self.app.store.add_asset(self.pid,dict(name='按钮',prompt='红色按钮；文字可读',kind='button',size='256x256',transparent=True,
            requirements=['主体完整']))['assets'][0]['id']
        self.image=self.app.root/'fixture.png';im=Image.new('RGBA',(256,256),'red');im.putpixel((0,0),(0,0,0,0));im.save(self.image)
        import_result(self.app.store,self.pid,self.aid,self.image)
        self.reviewer=dict(kind='agent',name='offline fixture',tool='local image inspection',model=None)

    def args(self):
        current=state(self.bridge,self.pid);judgments=[]
        catalog=current['review_evidence']['sources']
        for item in current['items']:
            sources=[s for s in catalog if s['item_id']==item['id']]
            direct=next(s for s in sources if s['role']=='current')
            crop=next(s for s in sources if s['role']=='current_crop')
            previous=next((s for s in sources if s['role']=='previous'),None)
            refs=[s for s in sources if s['role']=='reference']
            observations=[]
            for c in item['criteria']:
                used=[direct,crop]
                if c['source']=='visual_reference':used+=refs
                if previous:used.append(previous)
                row=dict(criterion_id=c['criterion_id'],finding='具体夹具观察 '+c['requirement'],views=[dict(source_id=s['source_id'],sha256=s['sha256'],box=s['box'],readability='readable') for s in used])
                if previous:row['comparison']=dict(previous_source_id=previous['source_id'],before='satisfied',after='satisfied',regression='not_lost')
                observations.append(row)
            judgments.append(dict(id=item['id'],sha256=item['sha256'],assessment=dict(criteria=[dict(c,status='satisfied',evidence='夹具视觉观察 '+c['criterion_id']) for c in item['criteria']]),observations=observations))
        return dict(project_id=self.pid,fingerprint=current['fingerprint'],judgments=judgments,reviewer=self.reviewer)

    def test_design_review_keeps_bound_reference_and_decode_separate(self):
        self.app.store.change(self.pid,lambda p:p.update(assets=[]))
        file=self.app.store.directory(self.pid)/'design.png';file.write_bytes(self.image.read_bytes())
        run=self.app.store.start(self.pid,'design')
        self.app.store.finish(self.pid,run,version=dict(file='design.png',sha256=hashlib.sha256(file.read_bytes()).hexdigest(),pixel_size=[256,256]))
        ref=self.app.store.directory(self.pid)/'reference.png';ref.write_bytes(self.image.read_bytes())
        self.app.store.change(self.pid,lambda p:p['attachments'].append(dict(id='b'*32,file='reference.png',sha256=hashlib.sha256(ref.read_bytes()).hexdigest(),role='layout',name='布局参考')))
        current=state(self.bridge,self.pid)
        self.assertEqual(current['review_protocol'],2)
        self.assertTrue(any(s['role']=='reference' for s in current['review_evidence']['sources']))
        self.assertTrue(any(c['source']=='visual_reference' for c in current['items'][0]['criteria']))
        self.assertTrue(any(c['check_id']=='design_decoded' for r in current['review_evidence']['technical_checks'] for c in r['checks']))
        self.assertFalse(current['human_accepted'])

    def test_title_review_binds_playable_preview_and_every_frame(self):
        from production_engine import import_design
        from title_animation import prepare
        self.app.store.change(self.pid,lambda p:(p.update(assets=[],creation_workflow=dict(kind='animation')),
            p['settings'].update(title_animation=dict(frames=8,fps=4,flames=False,effect_style='sword_gate'))))
        import_design(self.app.store,self.pid,self.image)
        output=prepare(self.app,self.pid)
        current=state(self.bridge,self.pid)
        self.assertTrue(current['ready']);self.assertFalse(current['blockers'])
        motion=next(i for i in current['items'] if i['kind']=='title_animation')
        self.assertEqual(motion['sha256'],hashlib.sha256((__import__('pathlib').Path(output['folder'])/'preview.webp').read_bytes()).hexdigest())
        evidence=current['review_evidence']
        frames=[s for s in evidence['sources'] if s['item_id']==motion['id'] and s['role']=='motion_frame']
        self.assertEqual(len(frames),8)
        self.assertTrue(any(c['source']=='visual_motion' for c in motion['criteria']))
        binding=next(b for b in evidence['item_bindings'] if b['item_id']==motion['id'])
        self.assertEqual(len(binding['motion_source_ids']),8)

    def test_nonloop_review_does_not_require_a_loop_seam(self):
        from production_engine import import_design
        from title_animation import prepare
        self.app.store.change(self.pid,lambda p:(p.update(assets=[],creation_workflow=dict(kind='animation')),
            p['settings'].update(title_animation=dict(frames=8,fps=4,flames=False,effect_style='sword_gate',loop=False))))
        import_design(self.app.store,self.pid,self.image);prepare(self.app,self.pid)
        current=state(self.bridge,self.pid)
        motion=next(i for i in current['items'] if i['kind']=='title_animation')
        text=next(c['requirement'] for c in motion['criteria'] if c['source']=='visual_motion')
        self.assertIn('非循环',text);self.assertNotIn('循环无跳变',text)

    def test_schema2_exposes_native_inputs_technical_and_actionable_visual_checks(self):
        current=state(self.bridge,self.pid)
        self.assertEqual(current['review_protocol'],2)
        self.assertTrue(current['review_evidence']['technical_checks'])
        sources=current['review_evidence']['sources']
        self.assertTrue(all(s['scale']==1 for s in sources))
        self.assertTrue(any(s['role']=='current_crop' and s['size']==[256,256] for s in sources))
        origins={c['source'] for c in current['items'][0]['criteria']}
        self.assertTrue({'visual_requirement','visual_native_detail','visual_alpha','visual_completeness'}.issubset(origins))

    def test_old_nonempty_evidence_is_insufficient_and_direct_call_cannot_bypass(self):
        args=self.args();args['judgments'][0].pop('observations')
        from task_review import complete_agent
        with self.assertRaisesRegex(ValueError,'observations'):complete_agent(self.app,args,'bypass-old')
        self.assertNotEqual(self.app.store.get(self.pid)['phase'],'completed')

    def test_full_bound_review_archives_native_evidence_without_model_calls(self):
        with (patch('configured_production.configuration',side_effect=AssertionError('no config')),
              patch('robot.Provider.call',side_effect=AssertionError('no model')),
              patch('robot.Provider.image',side_effect=AssertionError('no image'))):
            args=self.args();result=submit(self.bridge,**args,request_id='v2-full')
        self.assertEqual(result['outcome'],'satisfied');self.assertEqual(result['model_calls'],0)
        review=self.app.store.get(self.pid)['task_review']
        self.assertEqual(review['schema'],2);self.assertFalse(review['human_accepted'])
        with zipfile.ZipFile(self.app.file(result['archive_id'])) as z:
            manifest=json.loads(z.read('manifest.json'))
            for source in manifest['review']['inspection']['sources']:
                self.assertEqual(hashlib.sha256(z.read(source['archive_file'])).hexdigest(),source['sha256'])

    def test_fake_source_hash_arbitrary_path_and_invalid_box_are_rejected(self):
        for change in [lambda v:v.update(source_id='C:/secret.txt'),lambda v:v.update(sha256='0'*64),
                       lambda v:v.update(box=[0,0,9999,2]),lambda v:v.update(box=[False,0,1,1])]:
            args=self.args();change(args['judgments'][0]['observations'][0]['views'][0])
            with self.assertRaises(ValueError):submit(self.bridge,**args,request_id='bad-'+str(len(str(change))))

    def test_unclear_view_only_downgrades_its_own_criterion(self):
        args=self.args();j=args['judgments'][0];row=j['observations'][0];row['views'][0]['readability']='unreadable'
        with self.assertRaisesRegex(ValueError,'uncertain'):submit(self.bridge,**args,request_id='unclear-pass')
        j['assessment']['criteria'][0]['status']='uncertain'
        result=submit(self.bridge,**args,request_id='unclear-record')
        self.assertEqual(result['outcome'],'uncertain')
        saved=self.app.store.get(self.pid)['task_review']['judgments'][0]['assessment']['criteria']
        self.assertEqual(sum(c['status']=='uncertain' for c in saved),1)

    def test_duplicate_generic_observation_cannot_pass_every_standard(self):
        args=self.args()
        for row in args['judgments'][0]['observations']:row['finding']='看起来不错'
        with self.assertRaisesRegex(ValueError,'笼统'):submit(self.bridge,**args,request_id='generic')

    def test_previous_candidate_requires_per_criterion_comparison_and_records_loss(self):
        im=Image.open(self.image);im.putpixel((2,2),(0,0,255,255));im.save(self.image)
        import_result(self.app.store,self.pid,self.aid,self.image)
        args=self.args();j=args['judgments'][0]
        self.assertTrue(all('comparison' in o for o in j['observations']))
        broken=copy.deepcopy(args);broken['judgments'][0]['observations'][0].pop('comparison')
        with self.assertRaisesRegex(ValueError,'候选'):submit(self.bridge,**broken,request_id='no-before')
        j['assessment']['criteria'][0]['status']='not_satisfied';j['observations'][0]['comparison'].update(after='not_satisfied',regression='lost')
        result=submit(self.bridge,**args,request_id='loss')
        self.assertEqual(result['outcome'],'not_satisfied')
        inspection=self.app.store.get(self.pid)['task_review']['inspection']
        self.assertEqual(len(inspection['regressions']),1);self.assertEqual(inspection['selection_advisory'],'retain_previous_for_host_comparison')

    def test_reference_check_requires_all_actual_references(self):
        p=self.app.store.get(self.pid);path=self.app.store.file(self.pid,'refs/reference.png');path.parent.mkdir(exist_ok=True)
        Image.new('RGBA',(32,32),'green').save(path);sha=hashlib.sha256(path.read_bytes()).hexdigest();rid='a'*32
        self.app.store.change(self.pid,lambda p:(p['attachments'].append(dict(id=rid,file='refs/reference.png',sha256=sha,role='identity',name='角色参考')),
            p['assets'][0]['reference_ids'].append(rid)))
        args=self.args();j=args['judgments'][0]
        criterion=next(c for c in j['assessment']['criteria'] if c['source']=='visual_reference')
        obs=next(o for o in j['observations'] if o['criterion_id']==criterion['criterion_id'])
        obs['views']=[v for v in obs['views'] if not v['source_id'].startswith('reference:')]
        with self.assertRaisesRegex(ValueError,'参考'):submit(self.bridge,**args,request_id='missing-reference')

    def test_missing_reference_is_recorded_unreadable_without_fabricating_pass(self):
        path=self.app.store.file(self.pid,'refs/missing.png');rid='b'*32
        self.app.store.change(self.pid,lambda p:(p['attachments'].append(dict(id=rid,file='refs/missing.png',sha256='0'*64,role='identity',name='失效参考')),
            p['assets'][0]['reference_ids'].append(rid)))
        current=state(self.bridge,self.pid)
        source=next(s for s in current['review_evidence']['sources'] if s['role']=='reference')
        self.assertFalse(source['decoded']);self.assertNotIn('file_id',source)
        self.assertTrue(source['error'])

    def test_crop_box_cannot_claim_pixels_outside_visible_crop(self):
        # Use a source wider than a crop; only native pixels within the supplied
        # viewport may be cited, even though the full source is separately listed.
        im=Image.new('RGBA',(1024,256),'red');im.putpixel((0,0),(0,0,0,0));im.save(self.image)
        import_result(self.app.store,self.pid,self.aid,self.image)
        args=self.args();row=args['judgments'][0]['observations'][0]
        crop=next(v for v in row['views'] if ':crop:' in v['source_id']);crop['box']=[600,0,20,20]
        with self.assertRaisesRegex(ValueError,'局部图'):submit(self.bridge,**args,request_id='outside-crop')

    def test_legacy_marker_and_completed_review_stay_schema1(self):
        self.app.store.change(self.pid,lambda p:p['api_plugin'].pop('review_protocol'))
        current=state(self.bridge,self.pid);self.assertNotIn('review_protocol',current)
        args=dict(project_id=self.pid,fingerprint=current['fingerprint'],reviewer=self.reviewer,judgments=[dict(id=i['id'],sha256=i['sha256'],
            assessment=dict(criteria=[dict(c,status='uncertain',evidence='旧协议实测保留') for c in i['criteria']])) for i in current['items']])
        submit(self.bridge,**args,request_id='legacy')
        self.assertEqual(self.app.store.get(self.pid)['task_review']['schema'],1)
        self.assertEqual(state(self.bridge,self.pid)['status'],'completed')

    def test_schema_keeps_old_signature_and_adds_optional_v2_observations(self):
        schema=schemas()['plugin_review'];judgment=schema['properties']['judgments']['items']
        self.assertIn('observations',judgment['properties']);self.assertNotIn('observations',judgment['required'])

    def test_targeted_repair_is_bound_archived_and_never_dispatches(self):
        args=self.args();j=args['judgments'][0];row=j['observations'][0]
        j['assessment']['criteria'][0]['status']='not_satisfied'
        row['repair']=dict(defect='pixels',method='local_pixels',change='只修边缘alpha，保留文字与画布。')
        with (patch('robot.Provider.image',side_effect=AssertionError('no image')),
              patch('robot.Provider.call',side_effect=AssertionError('no model'))):
            result=submit(self.bridge,**args,request_id='targeted')
        plan=result['repair_plan'];action=plan['actions'][0]
        self.assertEqual(action['method'],'local_pixels');self.assertFalse(action['automatic_dispatch'])
        self.assertEqual(action['artifact_sha256'],j['sha256']);self.assertEqual(plan['fingerprint'],args['fingerprint'])
        self.assertEqual(len(plan['protected_criteria']),len(j['assessment']['criteria'])-1)
        with zipfile.ZipFile(self.app.file(result['archive_id'])) as z:
            self.assertEqual(json.loads(z.read('manifest.json'))['review']['inspection']['repair_plan'],plan)
        self.assertEqual(state(self.bridge,self.pid)['repair_plan'],plan)
        with patch('task_review.complete_agent',side_effect=AssertionError('no replay')):
            replay=submit(self.bridge,**args,request_id='targeted')
        self.assertTrue(replay['idempotent']);self.assertEqual(replay['repair_plan'],plan)

    def test_unknown_requests_evidence_and_missing_diagnosis_does_not_guess(self):
        args=self.args();j=args['judgments'][0]
        j['assessment']['criteria'][0]['status']='uncertain'
        j['assessment']['criteria'][1]['status']='not_satisfied'
        result=submit(self.bridge,**args,request_id='no-guess')
        self.assertEqual([a['method'] for a in result['repair_plan']['actions']],['collect_evidence','diagnose'])
        self.assertTrue(all(not a['capability_check_required'] for a in result['repair_plan']['actions']))

    def test_uncertain_cannot_initiate_content_repair_or_satisfied_rework(self):
        for status in ('uncertain','satisfied'):
            args=self.args();j=args['judgments'][0];j['assessment']['criteria'][0]['status']=status
            j['observations'][0]['repair']=dict(defect='content',method='image_generation',change='重新绘制。')
            with self.subTest(status=status),self.assertRaises(ValueError):
                submit(self.bridge,**args,request_id='invalid-repair-'+status)
        self.assertNotEqual(self.app.store.get(self.pid)['phase'],'completed')

    def test_regression_plan_uses_preserved_previous_without_selecting_it(self):
        im=Image.open(self.image);im.putpixel((2,2),(0,0,255,255));im.save(self.image)
        import_result(self.app.store,self.pid,self.aid,self.image)
        args=self.args();j=args['judgments'][0]
        j['assessment']['criteria'][0]['status']='not_satisfied'
        j['observations'][0]['comparison'].update(after='not_satisfied',regression='lost')
        j['observations'][0]['repair']=dict(defect='content',method='image_edit',change='对照上一版修复丢失的轮廓。')
        before=self.app.store.get(self.pid)['assets'][0]['current_version']
        result=submit(self.bridge,**args,request_id='repair-lost')
        action=result['repair_plan']['actions'][0]
        self.assertEqual(action['baseline']['source_id'],'previous:'+self.aid)
        self.assertNotEqual(action['baseline']['sha256'],j['sha256']);self.assertTrue(action['capability_check_required'])
        self.assertEqual(self.app.store.get(self.pid)['assets'][0]['current_version'],before)

    def test_invalid_repair_and_changed_advice_cannot_reuse_receipt(self):
        args=self.args();j=args['judgments'][0];j['assessment']['criteria'][0]['status']='not_satisfied'
        j['observations'][0]['repair']=dict(defect='pixels',method='unknown_tool',change='不支持的修法。')
        with self.assertRaises(ValueError):submit(self.bridge,**args,request_id='bad-method')
        j['observations'][0]['repair']['method']=[]
        with self.assertRaises(ValueError):submit(self.bridge,**args,request_id='malformed-method')
        j['observations'][0]['repair']['method']='local_pixels'
        submit(self.bridge,**args,request_id='same-advice')
        j['observations'][0]['repair']['change']='不同返工内容。'
        with self.assertRaisesRegex(ValueError,'不同判断'):submit(self.bridge,**args,request_id='same-advice')

    def test_repair_advice_becomes_stale_when_artifact_changes(self):
        args=self.args();j=args['judgments'][0];j['assessment']['criteria'][0]['status']='not_satisfied'
        submit(self.bridge,**args,request_id='before-artifact-change')
        im=Image.open(self.image);im.putpixel((2,2),(0,255,0,255));im.save(self.image)
        import_result(self.app.store,self.pid,self.aid,self.image)
        self.assertNotIn('repair_plan',state(self.bridge,self.pid))
        with self.assertRaisesRegex(ValueError,'变化'):submit(self.bridge,**args,request_id='stale-repair')

    def test_fresh_request_cannot_silently_ignore_changed_final_advice(self):
        args=self.args();j=args['judgments'][0];j['assessment']['criteria'][0]['status']='not_satisfied'
        j['observations'][0]['repair']=dict(defect='pixels',method='local_pixels',change='修复原始alpha边缘。')
        result=submit(self.bridge,**args,request_id='original-final')
        j['observations'][0]['repair']['change']='另一份互相冲突的修改要求。'
        with self.assertRaisesRegex(ValueError,'当前版本已完成审查'):
            submit(self.bridge,**args,request_id='new-id-same-artifact')
        self.assertEqual(state(self.bridge,self.pid)['repair_plan'],result['repair_plan'])

    def test_ui_compositions_schema2_preserve_native_exports_and_stable_completed_fingerprint(self):
        from layout_first import bind
        pid=self.app.store.create('网页布局；标题可读；独立角色完整')['id']
        self.app.store.change(pid,lambda p:(p.update(review_policy='host_chat',api_plugin=dict(review_surface='host_chat',review_protocol=2),
            creation_workflow=dict(kind='web_ui')),p['settings'].update(mode='live',delivery='images')))
        bind(self.app.store,pid,dict(schema=1,canvas=[600,400],nodes=[
            dict(id='title',kind='text',rect=[20,10,300,40],text='Title'),dict(id='hero',kind='image',rect=[20,80,256,256],
                asset=dict(name='hero',prompt='完整红色角色',size='256x256',kind='illustration',transparent=False))]))
        aid=self.app.store.get(pid)['assets'][0]['id'];import_result(self.app.store,pid,aid,self.image)
        self.pid=pid;args=self.args()
        with patch('production_engine.export_pack',side_effect=AssertionError('native layout only')):
            result=submit(self.bridge,**args,request_id='ui-v2')
        self.assertEqual(result['outcome'],'satisfied')
        self.assertEqual(state(self.bridge,pid)['status'],'completed')
        self.assertEqual(state(self.bridge,pid)['fingerprint'],args['fingerprint'])


if __name__=='__main__':unittest.main()
