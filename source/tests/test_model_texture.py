from tests.research_fixture import sources as fixture_sources
import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PIL import Image
from production_host_bridge import ProductionBridge
from model_texture import operate,prompt_inputs
from texture_projection import pixels,sample,blend,camera_project,owned,file_sha
from blender_command_queue import receipt

class TextureMathTests(unittest.TestCase):
    def test_uv_full_quad_and_degenerate(self):
        seen=set()
        for uv in ([(0,0),(1,0),(1,1)],[(0,0),(1,1),(0,1)]):
            xy,bary=pixels(uv,32);self.assertTrue(np.allclose(bary.sum(1),1));seen.update(map(tuple,xy))
        self.assertEqual(len(seen),1024)
        self.assertEqual(len(pixels([(0,0)]*3,32)[0]),0)
        with self.assertRaises(ValueError):pixels([(0,0),(1,0),(float('nan'),1)],32)
    def test_camera_and_bottom_up_sampling(self):
        uv,visible=camera_project([[0,0,0],[3,0,0]],np.eye(4),np.eye(4))
        self.assertEqual(visible.tolist(),[True,False]);self.assertTrue(np.allclose(uv[0],[.5,.5]))
        image=np.array([[[1,0,0,1],[0,1,0,1]],[[0,0,1,1],[1,1,1,1]]])
        self.assertTrue(np.allclose(sample(image,[[.25,.25]])[0],[1,0,0,1]))
        self.assertTrue(np.allclose(sample(image,[[.5,.5]])[0],[.5,.5,.5,1]))
    def test_protection_and_unseen_pixels_retain_original(self):
        base=np.zeros((2,2,4),np.float32);allowed=np.array([[True,False],[True,False]])
        result,seen,_=blend(base,[(np.ones_like(base),np.array([[1,1],[0,0]]))],allowed)
        self.assertEqual(seen.sum(),1);self.assertTrue(np.array_equal(result[~allowed],base[~allowed]));self.assertEqual(result[1,0].sum(),0)
    def test_paths_cannot_escape(self):
        with tempfile.TemporaryDirectory() as name:
            for path in ('../out.png','C:/outside.png','a\\b.png'):
                with self.assertRaises(ValueError):owned(name,path)
    def test_texture_edits_always_require_actual_tool_prompt(self):
        from external_steps import _image_prompt_required
        self.assertTrue(_image_prompt_required({},dict(target_profile=dict(texture_view=dict(pack_id='p',view_id='v')))))
        self.assertTrue(_image_prompt_required({},dict(capabilities=['texture_view_edit'])))

class TextureHostTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.bridge=ProductionBridge(Path(self.tmp.name));self.addCleanup(self.bridge.close)
        from configured_mcp import _app
        self.store=self.bridge.store;self.app=_app(self.bridge);self.pid=self.store.create('纹理测试')['id']
        self.params=dict(collection='Owned',views=[dict(id='front',camera='Front',size=[64,64])],texture_resolution=64)
    def call(self,action,parameters=None,operation_id=None):return operate(self.app,action,self.pid,'pack',parameters,operation_id)
    def frozen(self):
        self.call('prepare',self.params);queued=self.call('queue_capture',operation_id='capture')
        root=Path(queued['session_root']);folder=root/'texture/pack'
        path=folder/'front-render.png';Image.new('RGBA',(64,64),'white').save(path)
        pack=dict(pack_id='pack',views=[dict(id='front',render=path.name,render_sha256=file_sha(path),size=[64,64])],files=[dict(file=path.name,sha256=file_sha(path))])
        output=folder/'result-capture.json';output.write_text(json.dumps(pack))
        receipt(root,queued['command'],'completed',output_file=output.relative_to(root).as_posix(),output_sha256=file_sha(output))
        return path
    def test_prepare_is_idempotent_while_internal_api_is_off(self):
        with patch('api_settings.load_api_settings',side_effect=AssertionError('No model configuration needed')):
            self.assertEqual(self.call('prepare',self.params)['status'],'prepared_not_executed')
            self.assertTrue(self.call('prepare',self.params)['idempotent'])
            self.assertEqual(self.call('queue_capture',operation_id='capture')['model_calls'],0)
        changed=dict(self.params,texture_resolution=128)
        with self.assertRaises(ValueError):self.call('prepare',changed)
    def test_old_blender_consumer_rejected_without_writing_command(self):
        self.call('prepare',self.params)
        root=self.store.directory(self.pid)/'models/_live-session'
        (root/'runtime-ready.json').write_text(json.dumps(dict(protocol=1,implementation_sha256='old')))
        with self.assertRaisesRegex(ValueError,'执行器版本不同'):self.call('queue_capture',operation_id='capture')
        self.assertFalse((root/'commands/capture.json').exists())
    def test_host_orchestration_has_no_numpy_import_dependency(self):
        import builtins
        original=builtins.__import__
        def guard(name,*args,**kwargs):
            if name=='numpy':raise AssertionError('Only the Blender worker needs array math')
            return original(name,*args,**kwargs)
        with patch('builtins.__import__',side_effect=guard):
            self.call('prepare',self.params)
            self.assertEqual(self.call('queue_capture',operation_id='capture')['status'],'queued_not_executed')
    def test_queue_and_running_never_claim_actual_capture(self):
        self.call('prepare',self.params)
        with self.assertRaisesRegex(ValueError,'采集'):self.call('inputs',dict(view_id='front'))
        queued=self.call('queue_capture',operation_id='capture')
        receipt(queued['session_root'],queued['command'],'running')
        with self.assertRaisesRegex(ValueError,'尚未实际完成'):self.call('inputs',dict(view_id='front'))
        self.assertEqual(self.call('status')['commands']['capture']['status'],'running')
    def test_frozen_view_is_prompt_reference_and_tampering_rejected(self):
        path=self.frozen();inputs=self.call('inputs',dict(view_id='front'))
        refs=prompt_inputs(self.store,self.pid,inputs['target_profile'])
        self.assertEqual(refs[0]['sha256'],file_sha(path));self.assertEqual(refs[0]['role'],'target')
        Image.new('RGBA',(64,64),'black').save(path)
        with self.assertRaisesRegex(ValueError,'变化'):self.call('inputs',dict(view_id='front'))
    def test_unknown_or_resized_result_not_accepted(self):
        self.frozen()
        with self.assertRaisesRegex(ValueError,'原外部工具'):self.call('accept_view',dict(view_id='front',step_id='unknown'))
        folder=self.store.directory(self.pid);image=folder/'fixture.png';Image.new('RGBA',(32,32),'red').save(image)
        step=dict(id='edit',status='returned',target_profile=dict(texture_view=dict(pack_id='pack',view_id='front')),prompt_execution=dict(prompt_sha256='exact'),tool_receipt=dict(request_id='fixture-only',prompt_sha256='exact'),files=[dict(file=str(image),sha256=file_sha(image))])
        self.store.change(self.pid,lambda d:d.setdefault('external_steps',{}).update(edit=step))
        with self.assertRaisesRegex(ValueError,'尺寸'):self.call('accept_view',dict(view_id='front',step_id='edit'))
    def test_invalid_prepare_leaves_no_host_state(self):
        for params in (dict(self.params,views=self.params['views']*2),dict(self.params,render_mode='unknown'),dict(self.params,objects='all')):
            with self.assertRaises(ValueError):self.call('prepare',params)
        self.assertFalse((self.store.directory(self.pid)/'models/_live-session/texture/pack/host.json').exists())
    def test_actual_external_contract_freezes_and_accepts_only_exact_return(self):
        from external_steps import operate as external
        from workflow_context import prepare,search,design,consume
        context=prepare(self.app,'纹理测试','models',self.pid)
        search(self.app,context['id'],'隔离固定图像验证，不涉及外部事实',fixture_sources(),status='completed')
        design(self.app,context['id'],dict(intent='冻结相机与轮廓',choices=[],preserve=['轮廓'],avoid=['改变结构']))
        consume(self.app,self.pid,context['id'],'纹理测试')
        self.store.change(self.pid,lambda d:d.update(api_plugin=dict(route='host_session',kind='models')))
        path=self.frozen();inputs=self.call('inputs',dict(view_id='front'))
        external(self.store,self.pid,'create','edit',capabilities=['image_editing','texture_view_edit'],target_profile=inputs['target_profile'])
        claim=external(self.store,self.pid,'claim','edit',owner='test',scene_id=self.pid,session_id='fixture')
        token=claim['claim_token']
        with self.assertRaisesRegex(ValueError,'图片参数'):
            external(self.store,self.pid,'prompt','edit',claim_token=token,optimized_prompt='保留结构，仅修改底色',target_tool='image_gen',tool_arguments={})
        prompt=external(self.store,self.pid,'prompt','edit',claim_token=token,optimized_prompt='保留结构，仅修改底色',target_tool='image_gen',tool_arguments=dict(referenced_image_paths=[str(path)]))['prompt_execution']
        self.assertEqual(prompt['references'][0]['sha256'],file_sha(path))
        image=Path(self.tmp.name)/'edited.png';Image.new('RGBA',(64,64),'red').save(image)
        reported=dict(application='image_gen',version='fixture',implementation_sha256='fixture-only',operation_id='edit',request_id='fixture-not-generated',prompt_sha256=prompt['prompt_sha256'],tool_arguments=prompt['tool_arguments'])
        external(self.store,self.pid,'submit','edit',claim_token=token,files=[dict(path=str(image),sha256=file_sha(image),format='png')],tool_receipt=reported)
        accepted=self.call('accept_view',dict(view_id='front',step_id='edit'))
        self.assertEqual(accepted['status'],'received_not_visually_accepted')
        self.assertEqual(self.call('queue_project',operation_id='project')['status'],'queued_not_executed')

if __name__=='__main__':unittest.main()
