import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from production_store import ProductionStore
from production_engine import ProjectRunner,import_result
from model_workflow import wants_model,approve,approved,current_model,run_models,DESIGN_RULES
from blender_model_job import validate_scene,execute
from robot import Robot
from tests.test_production import png,FakeProvider

class ModelingWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=ProductionStore(self.root)
        self.p=self.store.create('制作一把低模游戏剑的3D模型');self.pid=self.p['id']
        self.store.add_asset(self.pid,dict(name='游戏剑',kind='illustration',prompt='完整剑，正交三视图',size='256x256'))
        self.asset=self.store.get(self.pid)['assets'][0];self.aid=self.asset['id']
        self.fixture=self.root/'fixture.png';self.fixture.write_bytes(png())

    def test_auto_intent_does_not_confuse_3d_image_style_or_image_model(self):
        self.assertTrue(wants_model(self.p))
        for text in ('生成3D风格的游戏图标','生图模型应该用哪个','制作一个三维渲染海报'):
            p=copy.deepcopy(self.p);p['requirement']=text;self.assertFalse(wants_model(p))

    def test_design_phase_always_waits_for_human_and_never_dispatches_blender(self):
        runner=ProjectRunner(self.store,Robot(self.root/'tasks'))
        with patch('model_workflow.run_models') as model:runner.run(self.pid)
        p=self.store.get(self.pid);self.assertEqual(p['phase'],'model_design_review');self.assertTrue(p['pause_requested'])
        self.assertTrue(p['assets'][0]['current_version']);model.assert_not_called()
        with self.assertRaisesRegex(ValueError,'真实'):approve(self.store,self.pid,[self.aid])

    def test_approval_binds_exact_design_and_edits_invalidate_it(self):
        p=import_result(self.store,self.pid,self.aid,self.fixture);p=approve(self.store,self.pid,[self.aid])
        asset=p['assets'][0];self.assertTrue(approved(p,asset))
        changed=self.store.edit_asset(self.pid,self.aid,dict(asset,prompt='增加握柄长度'),asset['revision'])
        self.assertFalse(approved(changed,changed['assets'][0]))
        provider=FakeProvider();runner=ProjectRunner(self.store,Robot(self.root/'tasks',provider))
        with patch('production_tools.StdioMCP') as client:
            with self.assertRaisesRegex(ValueError,'尚未确认|已经更改'):run_models(runner,self.pid,[self.aid])
            client.assert_not_called()

    def test_design_prompt_is_modeling_specific_and_no_model_is_marked_finished(self):
        provider=FakeProvider();robot=Robot(self.root/'tasks',provider);robot.config.update(live_available=True,relay=False,review_available=True,text_mode='responses');provider.config=robot.config
        p=self.store.get(self.pid);self.store.update_input(self.pid,requirement=p['requirement'],title=p['title'],style='',settings=dict(p['settings'],mode='live',review=False))
        with patch.object(provider,'image',wraps=provider.image) as image:ProjectRunner(self.store,robot).run(self.pid)
        self.assertIn('正交',image.call_args.args[0]);self.assertIn('背面',image.call_args.args[0])
        with self.assertRaisesRegex(ValueError,'尚未完成模型'):self.store.lock_asset(self.pid,self.aid,True)
        self.assertIsNone(current_model(self.store.get(self.pid),self.store.get(self.pid)['assets'][0]))

    def test_scene_schema_rejects_code_nan_bad_mesh_and_external_job(self):
        scene={'objects':[{'name':'剑身','type':'cube','scale':[.1,.03,1]}],'notes':['静态初稿']}
        self.assertEqual(validate_scene(scene)['objects'][0]['type'],'cube')
        for change in ({'code':'import os'},{'objects':[dict(scene['objects'][0],scale=[float('nan'),1,1])]}, {'objects':[dict(type='mesh',vertices=[[0,0,0]]*3,faces=[[0,1,5]])]}):
            bad=dict(scene,**change)
            with self.assertRaises(ValueError):validate_scene(bad)
        job=self.root/'outside.json';job.write_text('{}')
        with patch('blender_model_job.subprocess.run') as process:
            with self.assertRaisesRegex(ValueError,'授权项目'):execute('blender.exe',self.root,job,[self.root])
            process.assert_not_called()

    def test_changed_design_hash_prevents_blender_start(self):
        p=import_result(self.store,self.pid,self.aid,self.fixture);p=approve(self.store,self.pid,[self.aid])
        source=self.store.file(self.pid,p['assets'][0]['versions'][0]['file']);workspace=self.store.directory(self.pid)
        folder=workspace/'model-jobs';folder.mkdir();job=folder/'job.json';job.write_text(json.dumps({'source':str(source),'source_sha256':'wrong','approved_at':1,'scene':{'objects':[]}}))
        with patch('blender_model_job.subprocess.run') as process:
            with self.assertRaisesRegex(ValueError,'发生改变'):execute('blender.exe',workspace,job,[self.root])
            process.assert_not_called()

    def test_default_visible_command_and_real_step_receipt(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as tmp:
            workspace=Path(tmp);source=workspace/'source.png';source.write_bytes(png())
            folder=workspace/'model-jobs';folder.mkdir();job=folder/'job.json'
            job.write_text(json.dumps(dict(source=str(source),source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                approved_at=1,scene=dict(objects=[dict(name='blade',type='cube')]))))
            def launched(command,root,output,**kwargs):
                self.assertNotIn('--background',command);self.assertIn('--live',command)
                self.assertTrue(kwargs['visible'])
                for name in ('model.blend','model.glb','preview.png'):(output/name).write_bytes(b'actual-local-fixture')
                (output/'live-state.json').write_text(json.dumps(dict(done=True,stage='完成',events=[dict(message='mesh created'),dict(message='material assigned')])))
                process=MagicMock();process.pid=123;return process
            events=[]
            with patch('blender_live_session.ensure_available'),patch('blender_live_session.launch',side_effect=launched):
                result=execute('blender.exe',workspace,job,[workspace],on_stage=events.append)
            self.assertTrue(result['visible']);self.assertEqual(events,['mesh created','material assigned'])
            self.assertTrue(Path(result['process_log']).is_file())

    def test_approved_model_pipeline_publishes_files_and_exports_same_project(self):
        from production_engine import export_pack
        import_result(self.store,self.pid,self.aid,self.fixture);approve(self.store,self.pid,[self.aid])
        config=self.store.root/'builtin-tools.json';config.write_text(json.dumps({'roots':[str(self.store.root)],'software':{'blender':'C:/synthetic/blender.exe'}}))
        provider=FakeProvider();robot=Robot(self.root/'tasks',provider)
        robot.config.update(live_available=True,relay=False,review_available=True,text_mode='responses');provider.config=robot.config
        scene={'objects':[{'name':'剑身','type':'cube','scale':[.1,.03,1]}],'notes':['需要人工校对细节']}
        provider.call=lambda *a,**kw:{'output':[{'content':[{'type':'output_text','text':json.dumps(scene)}]}]}
        folder=self.store.directory(self.pid)/'models/synthetic';folder.mkdir(parents=True)
        files={k:str(folder/name) for k,name in (('blend','model.blend'),('glb','model.glb'),('preview','preview.png'))}
        Path(files['blend']).write_bytes(b'BLENDER_fixture');Path(files['glb']).write_bytes(b'glTF_fixture');Path(files['preview']).write_bytes(png())
        with patch('production_tools.StdioMCP') as cls:
            cls.return_value.call.return_value={'structuredContent':dict(ok=True,**files)}
            run_models(ProjectRunner(self.store,robot),self.pid,[self.aid])
            cls.return_value.call.assert_called_once()
        p=self.store.get(self.pid);self.assertTrue(current_model(p,p['assets'][0]))
        self.store.lock_asset(self.pid,self.aid,True);pack=export_pack(self.store,self.pid,self.root)
        self.assertEqual(len(list(pack.glob('*.blend'))),1);self.assertEqual(len(list(pack.glob('*.glb'))),1)

    def test_model_reference_preserves_source_and_adds_distinct_views(self):
        from model_references import add_models
        from PIL import Image
        source=self.root/'reference.glb';source.write_bytes(b'synthetic-geometry')
        with patch('builtin_mcp.find_software',return_value={'blender':'C:/synthetic/blender.exe'}),patch('production_tools.StdioMCP') as cls:
            def call(name,args):
                self.assertEqual(name,'yingzao_preview_model')
                folder=Path(args['source']).parent/'views';folder.mkdir()
                views=[]
                for i,color in enumerate(('red','green','blue')):
                    path=folder/(str(i)+'.png');Image.new('RGB',(16,16),color).save(path);views.append(str(path))
                return {'structuredContent':{'ok':True,'views':views}}
            cls.return_value.call.side_effect=call
            p=add_models(self.store,self.pid,[source])
        self.assertEqual(len(p['attachments']),3)
        self.assertTrue(all(r['reference_type']=='model' for r in p['attachments']))
        self.assertEqual(self.store.file(self.pid,p['attachments'][0]['model_file']).read_bytes(),source.read_bytes())

if __name__=='__main__':unittest.main()
