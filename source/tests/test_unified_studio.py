"""受管生图复用创世纪视图，保留原任务回执和编辑事务的边界。"""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from api_plugin import initialize
from genesis_studio import execute,present,managed_image
from prompt_quality import reducing_artifacts
import studio_director


class UnifiedStudio(unittest.TestCase):
    def test_routing(self):
        for kind in ('image','novel','posters','game_ui','web_ui'):
            self.assertTrue(managed_image(dict(api_plugin=dict(kind=kind))))
        self.assertFalse(managed_image(dict(api_plugin=dict(kind='model'))))
        self.assertFalse(managed_image(dict(api_plugin=dict(kind='image',studio_only=True))))
        self.assertTrue(reducing_artifacts('生图效果非常差非常ai'))
        self.assertFalse(reducing_artifacts('使用 AI 工具'))

    @patch('plugin_runtime.launch_browser',side_effect=AssertionError('禁止自动打开系统浏览器'))
    def test_project(self,launch):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bridge=ProductionBridge(Path(folder.name))
        self.addCleanup(bridge.close)
        app=_app(bridge)
        initialize(app)
        bridge.client_info=dict(name='test')
        title='示例 · 冲刺礼包与月卡精绘'
        brief='制作冲刺礼包与月卡两幅画面'
        ctx=bridge.plugin_workflow(action='prepare',requirement=brief,kind='image')['id']
        bridge.plugin_workflow(action='search',context_id=ctx,status='not_required',sources=[],query='隔离验证工作台路由，无外部事实依赖')
        bridge.plugin_workflow(action='design',context_id=ctx,plan=dict(intent='隔离验证工作台路由',choices=[],preserve=[],avoid=['模型调用']))
        c=bridge.plugin_create(settings=dict(workflow_context_id=ctx),requirement=brief,request_id='probe',title=title,kind='posters',max_images=2)
        pid=c['project_id']
        plan=dict(host_tools=['image_gen.imagegen'],deliverables=[dict(id=k,name=n,canvas=[1024,1536],display_size=[512,768]) for k,n in [('gift','冲刺三档原画'),('card','月卡精绘')]])
        bridge.plugin_workflow(action='compose',project_id=pid,plan=plan)
        bridge.plugin_workflow(action='start',project_id=pid)
        self.assertTrue(c['workbench']['host_browser_handoff'])
        launch.assert_not_called()
        def snapshot():
            state={'models':[]}
            present(app,app.store.get(pid),state)
            return state['genesis']
        self.assertEqual(snapshot()['session']['outputs'],[])
        path=app.store.directory(pid)/'fixture.png'
        Image.new('RGB',(60,60),'blue').save(path)
        file=dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        def fixture(doc):
            # 同一回图、旧修订和越界文件均不能新增可见候选。
            rev=doc['input_revision']
            row=dict(status='returned',revision=rev,artifact=file,deliverable_id='card')
            doc['host_image_calls']=dict(first=row,duplicate=row,old=dict(row,revision=rev-1,artifact=dict(file,sha256='0'*64)),
                            outside=dict(row,artifact=dict(file,file=str(Path(folder.name)/'other.png'),sha256='1'*64)))
        Image.new('RGB',(50,50),'red').save(Path(folder.name)/'other.png')
        app.store.change(pid,fixture)
        before=app.store.get(pid)
        work=snapshot()
        self.assertEqual(len(work['session']['outputs']),1)
        self.assertFalse(work['versions'])
        studio_director._check(app,pid)
        spec=dict(op='record',source=work['session']['outputs'][0]['source'],request_id='edit',expected_revision=0)
        result=execute(app,pid,None,spec)
        self.assertEqual(result['version'],execute(app,pid,None,spec)['version'])
        self.assertEqual(len(snapshot()['versions']),1)
        self.assertEqual(app.store.get(pid),before)
        with self.assertRaisesRegex(ValueError,'受管'):
            execute(app,pid,None,dict(op='stage'))
        with self.assertRaisesRegex(ValueError,'回执'):
            studio_director._studio(app,pid,'capture',ticket='foreign',request_id='wrong',expected_revision=1)
        launch.assert_not_called()
        # 在同项目内走实际草案、领取、分段接收与合成，用本地样本代替模型返回。
        import io
        base=result['version']
        ticket=execute(app,pid,None,dict(op='redraw',base=base,box=[4,5,54,55],
                    feather=2,value='改成暖色',request_id='paint',expected_revision=1))
        self.assertFalse(ticket['dispatched'])
        with self.assertRaisesRegex(ValueError,'受管'):
            execute(app,pid,None,dict(op='handoff',ticket='paint'))
        args,_=studio_director._claim(app,pid,'paint',base)
        self.assertEqual(len(args['referenced_image_paths']),1)
        data=io.BytesIO()
        Image.new('RGB',(50,50),'red').save(data,'PNG')
        saved=studio_director._capture(app,pid,'paint',data.getvalue())
        self.assertEqual(saved['outside'],0)
        self.assertGreater(saved['changed'],0)
        self.assertEqual(app.store.get(pid),before)

    def test_references_are_explicit(self):
        from unittest.mock import Mock
        from workflow_composition import compose
        app=Mock()
        app.store.get.return_value=dict(api_plugin=dict(route='host_session'),attachments=[dict(sha256='a'*64)])
        with self.assertRaisesRegex(ValueError,'reference_sha256'):
            compose(app,'project',dict(host_tools=['image_gen.imagegen'],deliverables=[dict(id='gift',name='礼包')]))

    def test_poster_prompt_with_real_files(self):
        from workflow_composition import choose_methods
        from prompt_engine import host_prompt
        # 两种首稿都要保留用户原文，分区推导不能覆盖反馈或颠倒参考角色。
        req='制作月卡海报。只让旧银的磨损处反光，不画金色光环，不用悬浮底座。非常 AI。'
        brief=dict(subject='月卡与弯月',composition='弯月在左',light='窗外月光',lettering='无字',
                   constraints='保留月亮',regions=[
                       dict(name='月卡',box=[.2,.1,.8,.8],structure='银饰',finish='旧银',detail='focal'),
                       dict(name='远景',box=[0,0,1,.5],structure='古堡',finish='低对比',detail='quiet')])
        with tempfile.TemporaryDirectory() as folder:
            refs=[]
            for role,color in [('identity','blue'),('style','red')]:
                path=Path(folder)/(role+'.png')
                Image.new('RGB',(64,64),color).save(path)
                refs.append(dict(file=path.name,role=role,id=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
            project=dict(requirement=req,api_plugin=dict(kind='posters'),_directory=folder,input_revision=1,
                         attachments=refs,_workflow_methods=choose_methods(req,''),_workflow_name='月卡精绘')
            for visual in (None,brief):
                project['_visual_brief']=visual
                args=host_prompt(project,'只画月卡和月亮。','image_gen.imagegen',{})['tool_arguments']
                self.assertIn(req,args['prompt'])
                self.assertIn('本轮定向完成度修复',args['prompt'])
                self.assertIn('图1=identity、图2=style',args['prompt'])
                self.assertEqual(args['referenced_image_paths'],[str(Path(folder)/r['file']) for r in refs])
            with self.assertRaisesRegex(ValueError,'顺序'):
                host_prompt(project,'只画月卡。','image_gen.imagegen',dict(referenced_image_paths=args['referenced_image_paths'][::-1]))
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'SHA256'):
                host_prompt(project,'只画月卡和月亮。','image_gen.imagegen',{})

    def test_same_tick_status(self):
        from production_store import ProductionStore
        # 固定时钟重现连续回执使用相同项目时间戳导致的状态滞后。
        with tempfile.TemporaryDirectory() as home, patch('time.time',return_value=1798000000.0):
            store=ProductionStore(home)
            pid=store.create('连续回图')['id']
            a=store.change(pid,lambda doc:doc.update(title='第一张'))
            b=store.change(pid,lambda doc:doc.update(title='第二张'))
            self.assertGreater(b['updated_at'],a['updated_at'])
