from tests.research_fixture import sources as fixture_sources
import hashlib,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from workflow_context import prepare,search,design,consume
from reference_grounding import read_reference,bind
from external_steps import operate

class HostPromptTests(unittest.TestCase):
    def test_supporting_pose_reference_is_hash_bound_and_cannot_change_before_submit(self):
        self.ready(reference=True)
        project=self.bridge.store.get(self.pid);reference=str(self.bridge.store.file(self.pid,project['attachments'][0]['file']))
        pose=self.root/'supporting-pose.png';Image.new('RGBA',(24,32),'red').save(pose)
        operate(self.bridge.store,self.pid,'create','pose-layer',capabilities=['code_implementation'])
        claim=operate(self.bridge.store,self.pid,'claim','pose-layer',owner='agent',session_id='pose-test',scene_id='pose-test');token=claim['claim_token']
        row=operate(self.bridge.store,self.pid,'prompt','pose-layer',claim_token=token,asset_id='roar',optimized_prompt='Synthetic isolated effect guided by this pose',target_tool='image_gen',tool_arguments=dict(referenced_image_paths=[reference,str(pose)]))
        prepared=row['asset_prompt_executions']['roar']
        self.assertEqual(prepared['supporting_inputs'][0]['sha256'],hashlib.sha256(pose.read_bytes()).hexdigest())
        from external_steps import _verify_prompt_images
        _verify_prompt_images(prepared)
        Image.new('RGBA',(24,32),'blue').save(pose)
        with self.assertRaises(ValueError):_verify_prompt_images(prepared)

    def test_unused_prepared_asset_keeps_cancelled_history_without_inventing_a_model_return(self):
        self.ready(reference=True);project=self.bridge.store.get(self.pid);reference=str(self.bridge.store.file(self.pid,project['attachments'][0]['file']))
        operate(self.bridge.store,self.pid,'create','parts',capabilities=['code_implementation'])
        claim=operate(self.bridge.store,self.pid,'claim','parts',owner='agent',session_id='parts-test',scene_id='parts-test');token=claim['claim_token'];prepared={}
        for name in ('used','unused'):
            row=operate(self.bridge.store,self.pid,'prompt','parts',claim_token=token,asset_id=name,optimized_prompt='Synthetic isolated component '+name,target_tool='image_gen',tool_arguments=dict(referenced_image_paths=[reference]))
            prepared[name]=row['asset_prompt_executions'][name]
        evidence=dict(execution_state='checkpoint',operation_id='parts',checkpoint_path=reference,checkpoint_sha256=hashlib.sha256(Path(reference).read_bytes()).hexdigest(),observation='Synthetic fixture: unused prompt was never dispatched',abandoned_assets=[dict(asset_id='unused',prompt_sha256=prepared['unused']['prompt_sha256'],outcome='not_sent',reason='Synthetic cancelled preparation, no tool call')])
        operate(self.bridge.store,self.pid,'reconcile','parts',claim_token=token,evidence=evidence)
        p=self.root/'used.png';Image.new('RGBA',(24,32),'gold').save(p);sha=hashlib.sha256(p.read_bytes()).hexdigest();pr=prepared['used']
        receipt=dict(application='synthetic-source-asset-fixture',version='test',implementation_sha256='fixture',operation_id='parts',asset_generations=[dict(asset_id='used',application=pr['target_tool'],prompt_sha256=pr['prompt_sha256'],tool_arguments=pr['tool_arguments'],request_id='synthetic-known-return',output_sha256=sha)])
        saved=operate(self.bridge.store,self.pid,'submit','parts',claim_token=token,files=[dict(path=str(p),sha256=sha,format='png')],tool_receipt=receipt)
        self.assertEqual(saved['asset_prompt_executions']['unused']['status'],'cancelled_not_dispatched')
        self.assertEqual(saved['asset_prompt_executions']['used']['status'],'tool_input_reported')

    def test_generated_motion_assets_have_independent_immutable_inputs_and_all_outputs(self):
        self.ready(reference=True)
        project=self.bridge.store.get(self.pid);reference=str(self.bridge.store.file(self.pid,project['attachments'][0]['file']))
        operate(self.bridge.store,self.pid,'create','motion',capabilities=['code_implementation'])
        claim=operate(self.bridge.store,self.pid,'claim','motion',owner='agent',session_id='motion-test',scene_id='motion-test')
        token=claim['claim_token'];prepared={}
        for name in ('default','phase-a','phase-b'):
            args=dict(claim_token=token,optimized_prompt='Synthetic complete motion keyframe '+name,target_tool='image_gen',tool_arguments=dict(transparent_background=True,referenced_image_paths=[reference]))
            if name!='default':args['asset_id']=name
            row=operate(self.bridge.store,self.pid,'prompt','motion',**args)
            prepared[name]=row['prompt_execution'] if name=='default' else row['asset_prompt_executions'][name]
            if name!='default':
                self.assertIn('独立制作素材',prepared[name]['prompt'])
                self.assertNotIn('用户原始需求及最新修订',prepared[name]['prompt'])
                self.assertEqual(prepared[name]['original_requirement'],self.requirement)
        with self.assertRaisesRegex(ValueError,'不能覆盖'):
            operate(self.bridge.store,self.pid,'prompt','motion',claim_token=token,asset_id='phase-a',optimized_prompt='Different synthetic motion',target_tool='image_gen',tool_arguments=dict(transparent_background=True,referenced_image_paths=[reference]))
        files=[];generations=[]
        for i,(name,p) in enumerate(prepared.items()):
            path=self.root/('generated-'+name+'.png');Image.new('RGBA',(24,32),('red','green','blue')[i]).save(path);h=hashlib.sha256(path.read_bytes()).hexdigest()
            files.append(dict(path=str(path),sha256=h,format='png'));generations.append(dict(asset_id=name,application=p['target_tool'],prompt_sha256=p['prompt_sha256'],tool_arguments=p['tool_arguments'],request_id='synthetic-'+name,output_sha256=h))
        receipt=dict(application='synthetic-motion-fixture',version='test',implementation_sha256='fixture',operation_id='motion',asset_generations=generations[:-1])
        with self.assertRaisesRegex(ValueError,'逐个回写'):
            operate(self.bridge.store,self.pid,'submit','motion',claim_token=token,files=files,tool_receipt=receipt)
        receipt['asset_generations']=generations
        saved=operate(self.bridge.store,self.pid,'submit','motion',claim_token=token,files=files,tool_receipt=receipt)
        self.assertEqual(saved['status'],'returned');self.assertEqual(saved['asset_prompt_executions']['phase-b']['status'],'tool_input_reported')

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close)
        self.app=_app(self.bridge);self.requirement='可爱小女孩，保留黄色帽子；禁止文字，不改变参考构图。'
        self.pid=self.bridge.store.create(self.requirement)['id']
        self.context=prepare(self.app,self.requirement,'image',self.pid)
        self.bridge.store.change(self.pid,lambda doc:doc.update(api_plugin=dict(route='host_session',kind='game_ui')))
    def ready(self,reference=False):
        if reference:
            file=self.root/'layout.png';Image.new('RGB',(24,32),'gold').save(file)
            ref=read_reference(self.app,self.context['id'],dict(path=str(file),role='layout',purpose='保留右侧主体和左侧留白'))['reference']
            bind(self.app,self.context['id'],dict(reference_id=ref['id'],inspection_sha256=ref['inspection_sha256'],anchors=[dict(id='space',description='左侧留白',box=[0,0,.4,1],priority='hard',acceptance='左侧无新增主体')]))
        search(self.app,self.context['id'],'仅按已给参考编辑，无外部事实或未知接口，无需联网',fixture_sources(),status='completed')
        design(self.app,self.context['id'],dict(intent='保留布局，优化人物可爱度',choices=[],preserve=['黄色帽子'],avoid=['文字']))
        consume(self.app,self.pid,self.context['id'],self.requirement)
    def claim(self):
        operate(self.bridge.store,self.pid,'create','image')
        return operate(self.bridge.store,self.pid,'claim','image',owner='agent',session_id='test',scene_id=self.pid)
    def test_all_image_workflow_kinds_require_optimized_prompt(self):
        self.ready();claim=self.claim()
        for kind in ('image','game_ui','web_ui','posters','novel','animation'):
            with self.subTest(kind=kind):
                self.bridge.store.change(self.pid,lambda doc:doc['api_plugin'].update(kind=kind))
                with self.assertRaisesRegex(ValueError,'生图前'):
                    operate(self.bridge.store,self.pid,'progress','image',claim_token=claim['claim_token'],sequence=1,event=dict(phase='executing',session_id='test',scene_id=self.pid,observed_at=time.time()))
    def test_actual_reference_changed_before_prepare_or_execution_is_rejected(self):
        self.ready(reference=True);claim=self.claim();project=self.bridge.store.get(self.pid)
        path=self.bridge.store.file(self.pid,project['attachments'][0]['file']);original=path.read_bytes()
        args=dict(claim_token=claim['claim_token'],optimized_prompt='保留黄色参考构图',target_tool='image_gen',tool_arguments=dict(referenced_image_paths=[str(path)]))
        Image.new('RGB',(24,32),'blue').save(path)
        with self.assertRaisesRegex(ValueError,'SHA256'):
            operate(self.bridge.store,self.pid,'prompt','image',**args)
        path.write_bytes(original);operate(self.bridge.store,self.pid,'prompt','image',**args)
        Image.new('RGB',(24,32),'blue').save(path)
        with self.assertRaisesRegex(ValueError,'SHA256'):
            operate(self.bridge.store,self.pid,'progress','image',claim_token=claim['claim_token'],sequence=1,event=dict(phase='executing',session_id='test',scene_id=self.pid,observed_at=time.time()))
    def test_new_workflow_cannot_reuse_previous_reference_coverage_without_reading(self):
        from reference_grounding import validate_ready
        self.ready(reference=True)
        context=prepare(self.app,self.requirement,'image',self.pid)
        self.assertEqual(len(context['prior_reference_inputs']),1)
        search(self.app,context['id'],'无需联网',fixture_sources(),status='completed')
        design(self.app,context['id'],dict(intent='同一原项目的新一轮方案',choices=[],preserve=[],avoid=[]))
        consume(self.app,self.pid,context['id'],self.requirement)
        with self.assertRaisesRegex(ValueError,'逐张'):validate_ready(self.bridge.store.get(self.pid))
    def test_claim_requires_actual_preparation(self):
        consume(self.app,self.pid,self.context['id'],self.requirement)
        # 默认不要求搜索，但受管工序仍需先绑定真实设计。
        with self.assertRaisesRegex(ValueError,'design'):self.claim()

    def test_claim_requires_real_sources_when_requested(self):
        # 严格检索用独立项目，避免将不同输入绑定到同一个工序编号。
        strict=prepare(self.app,self.requirement,'image',self.pid,research='required')
        consume(self.app,self.pid,strict['id'],self.requirement)
        with self.assertRaisesRegex(ValueError,'联网'):self.claim()
    def test_revised_host_task_keeps_project_and_prepares_new_context_without_api(self):
        self.ready();self.bridge.plugin_configure(True)
        self.bridge.store.change(self.pid,lambda doc:doc['api_plugin'].update(kind='image'))
        original=self.bridge.store.get(self.pid)
        with patch('api_settings.load_api_settings',side_effect=AssertionError('no credentials')),patch('api_plugin.workbench',return_value={'fixture':True}):
            revised=self.bridge.plugin_revise(self.pid,'保留黄色帽子，增加微笑，不增加文字',original['input_revision'])
            rendered=self.bridge.plugin_render(self.pid,'same-project-new-revision')
            replay=self.bridge.plugin_render(self.pid,'same-project-new-revision')
        self.assertEqual(rendered['status'],'composition_required');self.assertEqual(rendered['project_id'],self.pid)
        self.assertFalse(rendered['dispatched']);self.assertEqual(rendered['internal_api_calls'],0)
        self.assertTrue(replay['idempotent']);self.assertEqual(replay['project_id'],self.pid)
        self.assertEqual(revised['input_revision'],original['input_revision']+1)
    def test_prompt_binds_visual_direction_references_and_exact_tool_input(self):
        self.ready(reference=True);claim=self.claim();token=claim['claim_token']
        with self.assertRaisesRegex(ValueError,'图片参数'):
            operate(self.bridge.store,self.pid,'prompt','image',claim_token=token,optimized_prompt='温柔笑容',target_tool='image_gen',tool_arguments={})
        project=self.bridge.store.get(self.pid);path=str(self.bridge.store.file(self.pid,project['attachments'][0]['file']))
        prepared=operate(self.bridge.store,self.pid,'prompt','image',claim_token=token,optimized_prompt='温柔笑容，黄色帽子，可爱女孩',target_tool='image_gen',tool_arguments=dict(referenced_image_paths=[path],transparent_background=True))['prompt_execution']
        self.assertIn(self.requirement,prepared['tool_arguments']['prompt']);self.assertIn('左侧留白',prepared['prompt'])
        self.assertEqual(prepared['tool_arguments']['referenced_image_paths'],[path]);self.assertTrue(prepared['tool_arguments']['transparent_background'])
        self.assertEqual(prepared['status'],'prepared_not_dispatched');self.assertEqual(prepared['model_calls'],0)
        from plugin_surface import snapshot
        shown=snapshot(self.app,self.pid)['visual_prompts'][0]
        self.assertEqual(shown['prompt'],prepared['tool_arguments']['prompt']);self.assertEqual(shown['target_tool'],'image_gen')
        output=self.root/'candidate.png';Image.new('RGB',(32,32),'gold').save(output)
        files=[dict(path=str(output),sha256=hashlib.sha256(output.read_bytes()).hexdigest(),format='png')]
        receipt=dict(application='image_gen',version='test',implementation_sha256='test',operation_id='image')
        with self.assertRaisesRegex(ValueError,'prompt_sha256'):
            operate(self.bridge.store,self.pid,'submit','image',claim_token=token,files=files,tool_receipt=receipt)
        receipt.update(prompt_sha256=prepared['prompt_sha256'],request_id='actual-import-fixture',tool_arguments=prepared['tool_arguments'])
        receipt['tool_arguments']=dict(receipt['tool_arguments'],prompt='wrong prompt')
        with self.assertRaisesRegex(ValueError,'实际tool_arguments'):
            operate(self.bridge.store,self.pid,'submit','image',claim_token=token,files=files,tool_receipt=receipt)
        receipt['tool_arguments']=prepared['tool_arguments']
        returned=operate(self.bridge.store,self.pid,'submit','image',claim_token=token,files=files,tool_receipt=receipt)
        self.assertEqual(returned['status'],'returned');self.assertEqual(returned['prompt_execution']['verification'],'agent_reported_tool_input_not_independent_dispatch_observation')
    def test_execution_cannot_precede_prompt_and_active_prompt_cannot_change(self):
        self.ready();claim=self.claim();token=claim['claim_token']
        event=dict(phase='executing',session_id='test',scene_id=self.pid,observed_at=time.time())
        with self.assertRaisesRegex(ValueError,'生图前'):
            operate(self.bridge.store,self.pid,'progress','image',claim_token=token,sequence=1,event=event)
        args=dict(claim_token=token,optimized_prompt='黄色帽子，可爱女孩，禁止文字',target_tool='image_gen',tool_arguments={})
        operate(self.bridge.store,self.pid,'prompt','image',**args)
        with self.assertRaisesRegex(ValueError,'不能覆盖'):
            operate(self.bridge.store,self.pid,'prompt','image',**dict(args,optimized_prompt='擅自更换身份'))
        operate(self.bridge.store,self.pid,'progress','image',claim_token=token,sequence=1,event=event)
        with self.assertRaisesRegex(ValueError,'已执行'):
            operate(self.bridge.store,self.pid,'prompt','image',**args)

if __name__=='__main__':unittest.main()
