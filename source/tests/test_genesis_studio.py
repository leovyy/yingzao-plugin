"""创世纪的真实桥接、隔离本地文件、回执及兼容性回归。"""
import tempfile
import unittest
from pathlib import Path
from urllib.request import urlopen
from unittest.mock import patch
from PIL import Image

from api_plugin import initialize
from production_host_bridge import ProductionBridge,tools
from configured_mcp import _app
from reference_grounding import validate_ready
from tests import test_host_image_capture as fixture


class Studio(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bridge=ProductionBridge(Path(folder.name))
        self.addCleanup(self.bridge.close)
        self.app=_app(self.bridge)
        initialize(self.app)
        self.pid=self.app.store.create('只借光，不要文字')['id']

    def go(self,op,**spec):
        return self.bridge.plugin_workflow('studio',project_id=self.pid,studio=dict(op=op,**spec))

    def write(self,op,n,**spec):
        return self.go(op,request_id='write'+str(n),expected_revision=n,**spec)

    def add(self,img,rev):
        self.app.store.add_images(self.pid,[img])
        last=self.app.store.get(self.pid)['attachments'][-1]
        return self.write('record',rev,source='input:'+last['id'])['current']

    def base(self):
        return self.add(Image.new('RGBA',(10,10),(12,22,33,0)),0)

    def test_readonly_pair_audition_in_original_coordinates(self):
        # 不同尺寸、不同位置的细节按传入顺序展示，不在项目里新增标记。
        self.native()
        a=self.add(Image.new('RGB',(120,200),'red'),0)
        b=self.add(Image.new('RGB',(300,140),'blue'),1)
        before=self.go('inspect')
        args=dict(versions=[b,a],regions=[[150,40,300,140],[15,80,75,200]],size=[60,60])
        shot=self.go('audition',**args)
        self.assertEqual([f['box'] for f in shot['frames']],args['regions'])
        self.assertEqual([f['display'] for f in shot['frames']],[[0,10,60,50],[83,0,113,60]])
        for bad in (dict(versions=[a,b]),dict(versions=[a]),dict(attribute='受力'),
                    dict(regions=[args['regions'][0]]),dict(regions=[None,None])):
            with self.assertRaises(ValueError):self.go('audition',**dict(args,**bad))
        self.assertEqual(self.go('inspect'),before)

    def test_codex_studio_workbench(self):
        self.bridge.client_info={'name':'codex-desktop'}
        with patch('plugin_runtime.launch_browser',side_effect=AssertionError('不能弹系统浏览器')):
            def start():
                return self.bridge.plugin_workflow('studio',requirement='试镜',studio=dict(op='open',request_id='open-iab'))
            result=start()
            self.pid=result['project_id']
            show=result['workbench']['host_browser_handoff']
            self.assertEqual(show['browser'],'iab')
            self.assertTrue(show['visible'])
            self.assertIn('project='+self.pid,show['url'])
            self.assertEqual(start()['workbench']['url'],show['url'])
            self.assertNotIn('workbench',self.go('inspect'))
            self.assertEqual(self.incoming()['workbench']['url'],show['url'])
            # 历史状态不能使已关闭页面留在在线状态。
            with patch('api_plugin.workbench',return_value=dict(url=show['url'],project_visible=True)):
                self.assertEqual(start()['workbench']['presentation']['next_action'],'none')
            with patch('api_plugin.workbench',return_value=dict(url=show['url'],project_visible=False)):
                self.assertEqual(start()['workbench']['presentation']['status'],'awaiting_host_browser')
            with patch('api_plugin.workbench',side_effect=OSError('busy')):
                self.assertFalse(start()['workbench']['blocks_production'])

    def test_project_taste_is_not_automatic_or_global(self):
        a=self.base()
        note=dict(base=a,attribute='视线',value='羽毛的反光',intent='keep',box=[1,2,6,8])
        keep=self.write('remember',1,**note)['choice']
        with self.assertRaises(ValueError):self.write('remember',2,**note)
        with self.assertRaises(ValueError):self.write('remember',2,**dict(note,box=[0,1,3,11]))
        avoid=self.write('remember',2,**dict(note,intent='avoid',value='眼神涣散'))['choice']
        explore=self.write('remember',3,**dict(note,intent='explore',value='环境倒影'))['choice']
        self.assertEqual(self.go('propose',mode='direct')['prompt'],'只借光，不要文字')
        draft=self.go('propose',mode='assist',choices=[avoid,explore])
        self.assertIn('请避开（视线）眼神涣散',draft['prompt'])
        self.assertNotIn('羽毛的反光',draft['prompt'])
        self.assertIn('可以另试',draft['prompt'])
        report=self.go('taste',attribute='视线')
        self.assertEqual(report['contrasts'],['视线'])
        self.assertEqual(report['lanes']['keep'][0]['box'],[1,2,6,8])
        self.assertFalse(report['dispatched'])
        self.assertEqual(self.go('taste',attribute='天空')['lanes']['keep'],[])
        original=self.pid
        self.pid=self.app.store.create('另一个项目')['id']
        self.assertFalse(any(self.go('taste')['lanes'].values()))
        self.pid=original
        self.write('forget',4,choice=keep)
        self.assertEqual(self.go('taste')['contrasts'],[])
        with self.assertRaises(ValueError):self.go('propose',mode='assist',choices=[keep])

    def test_taste_distinguishes_library_case_from_my_project(self):
        self.base()
        case=dict(case_id='c1',source='本地',case_feature_choices=[dict(choice='liked',text='留白'),dict(choice='disliked',text='泛光')])
        with patch('aesthetic_library.guidance',return_value=[case]) as guidance:
            data=self.go('taste',attribute='光')
            guidance.assert_called_once_with(self.app.root,'光',self.pid,structured=True)
            self.assertEqual(data['related'][0]['avoid'],['泛光'])
            self.assertEqual(data['related'][0]['keep'],['留白'])
            self.assertFalse(any(data['lanes'].values()))
            self.assertFalse(self.go('propose',mode='assist')['choices'])


    def test_focus_across_versions_is_not_a_reference(self):
        a=self.base()
        b=self.add(Image.new('RGB',(20,15),'orange'),1)
        # 同名焦点在不同构图有独立范围，浏览不能把它带入生成或修改当前稿。
        spec=dict(base=a,attribute='眼神',box=[1,2,5,7])
        first=self.write('focus',2,**spec)
        self.assertEqual(self.write('focus',2,**spec)['revision'],first['revision'])
        self.assertFalse(first['accepted'])
        with self.assertRaises(ValueError):self.write('focus',3,base=a,attribute='眼神',box=[1,1,18,14])
        with self.assertRaises(ValueError):self.write('focus',3,base='missing',attribute='眼神',box=[0,0,1,1])
        self.write('focus',3,base=b,attribute='眼神',box=[8,1,19,14])
        q=self.go('inspect')
        self.assertEqual(q['current'],b)
        self.assertEqual(q['versions'][a]['focus']['眼神'],spec['box'])
        self.assertEqual(self.go('recall')['pins'],{})
        self.write('unfocus',4,base=a,attribute='眼神')
        self.assertEqual(self.go('inspect')['versions'][a]['focus'],{})
        self.assertEqual(self.go('inspect')['versions'][b]['focus']['眼神'],[8,1,19,14])

    def test_no_preflight_for_native(self):
        text='  白昼。\n不要霓虹，也不要人物。  '
        with patch('workflow_context.prepare',side_effect=AssertionError),patch('work_memory.context',side_effect=AssertionError):
            result=self.bridge.plugin_workflow('studio',requirement=text,studio={'op':'propose','tool':'future/new-tool'})
        self.assertEqual(result['prompt'],text)
        self.assertFalse(result['dispatched'])
        self.assertEqual(result['network_calls'],0)
        self.assertEqual(len(self.app.store.list()),1)
        spec=next(x for x in tools(plugin_mode=True) if x['name']=='plugin_workflow')['inputSchema']['properties']
        self.assertIn('studio',spec['action']['enum'])
        self.assertIn('apply',spec['studio']['properties']['op']['enum'])

    def test_no_search_or_design_template_required(self):
        req='生成一款称号'
        for mode in ('optional','not_required','unavailable','no_results'):
            a=self.bridge.plugin_workflow
            context=a('prepare',requirement=req,kind='image')
            self.assertEqual(context['web_search']['status'],'optional')
            cid=context['id']
            if mode!='optional':a('search',context_id=cid,status=mode,query='实际情况',sources=[])
            plan=dict(intent='自由构图',choices=[],preserve=[],avoid=[])
            a('design',context_id=cid,plan=plan)
            pid=self.app.store.create(req)['id']
            from workflow_context import consume
            consume(self.app,pid,cid,req)
            doc=self.app.store.get(pid)
            doc['api_plugin']={'route':'host_session'}
            validate_ready(doc)
            doc['requirement']='已过期'
            with self.assertRaisesRegex(ValueError,'过期'):validate_ready(doc)

    def test_required_search_is_not_faked(self):
        context=self.bridge.plugin_workflow('prepare',requirement='查资料',research='required')
        with self.assertRaisesRegex(ValueError,'不允许'):
            self.bridge.plugin_workflow('search',context_id=context['id'],query='x',sources=[],status='not_required')

    def test_search_does_not_force_visual_adoption(self):
        from tests.research_fixture import sources,visual
        from creative_research import prompt_context
        for structured in (True,False):
            route=self.bridge.plugin_workflow
            row=route('prepare',requirement='查资料做纯文字称号',research='required')
            cid=row['id']
            plan=dict(intent='只排文字',choices=[],preserve=[],avoid=[])
            if structured:
                details=visual('new')
                details['symbols']=[]
                details['web_choices'][0]['use']=False
                plan['visual_design']=details
            with self.assertRaisesRegex(ValueError,'必须联网'):route('design',context_id=cid,plan=plan)
            route('search',context_id=cid,query='title',sources=sources())
            result=route('design',context_id=cid,plan=plan)
            self.assertEqual({k:result['design_plan'][k] for k in plan},plan)
            self.assertEqual(prompt_context(result),'')

    def test_preview_and_operation_boundaries(self):
        import io,base64
        a=self.base()
        result=self.go('preview',base=a,box=[1,2,5,10],size=[3,4])
        self.assertEqual(result['revision'],1)
        with Image.open(io.BytesIO(base64.b64decode(result['inspection_image']['data']))) as img:
            self.assertEqual(img.size,(2,4))
        for spec in [dict(size=[0,1]),dict(box=[1,1,0,2]),dict(rgb=[255,0,0]),dict(base=[])]:
            with self.assertRaises(ValueError):self.go('preview',**spec)
        with self.assertRaises(ValueError):self.write('select',1,base=a,rgb=[3,4,5])

    def test_failed_write_keeps_branch_recoverable(self):
        a=self.base()
        spec=dict(box=[2,2,4,4],rgb=[1,2,3])
        with patch('genesis_studio.os.link',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.write('apply',1,**spec)
        state=self.go('inspect')
        self.assertEqual((state['revision'],state['current']),(1,a))
        self.assertEqual(self.write('apply',1,**spec)['changed'],4)

    def test_text_is_one_layer(self):
        import os
        if not (Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts/msyh.ttc').is_file():
            self.skipTest('缺少本机微软雅黑字体')
        a=self.add(Image.new('RGBA',(300,120),'navy'),0)
        one=self.write('letter',1,base=a,box=[10,30,200,70],font='msyh',px=24,rgb=[255,255,255],value='12 月 20 日')
        with self.assertRaisesRegex(ValueError,'超出'):self.write('retype',2,value='日期过长'*5)
        with self.assertRaises(ValueError):self.write('retype',2,px=19,value='12 月 21 日')
        two=self.write('retype',2,value='12 月 21 日')
        self.assertEqual(two['outside_changed'],0)
        self.assertEqual(two['layer'],dict(one['layer'],value='12 月 21 日'))
        self.assertEqual(two['parent'],one['current'])
        self.assertGreater(two['changed'],0)
        with self.assertRaisesRegex(ValueError,'独立字层'):self.write('retype',3,base=a,value='12 月 22 日')

    def test_keep_raw_and_history(self):
        a=self.base()
        spec=dict(base=a,box=[1,1,5,6],rgb=[0,255,255])
        b=self.write('apply',1,**spec)
        self.assertEqual((b['changed'],b['outside_changed']),(20,0))
        self.assertEqual(self.go('compare',base=a,target=b['current'])['changed'],20)
        self.assertTrue(self.write('apply',1,**spec)['idempotent'])
        with self.assertRaisesRegex(ValueError,'请求编号'):self.write('apply',1,**dict(spec,box=[1,1,2,2]))
        with self.assertRaisesRegex(ValueError,'版本已变化'):self.go('select',request_id='late',expected_revision=0,base=a)
        self.write('select',2,base=a)
        c=self.write('apply',3,box=[0,0,1,1],rgb=[1,2,3])
        self.assertEqual(c['parent'],a)
        self.assertEqual(len(self.go('inspect')['versions']),3)
        for i,size in enumerate([[5,5],[2,2]],4):
            delivery=self.write('export',i,base=b['current'],size=size)
            self.assertEqual(delivery['current'],c['current'])
            self.assertFalse(delivery['accepted'])
            self.assertEqual(delivery['size'],size)
            self.assertEqual(delivery['model_calls'],0)

    def test_mask_target_and_integrity(self):
        a=self.base()
        b=self.add(Image.new('RGBA',(10,10),'red'),1)
        mask=Image.new('RGBA',(10,10))
        mask.putpixel((4,7),(0,0,0,255))
        mask.putpixel((3,7),(0,0,0,128))
        m=self.add(mask,2)
        result=self.write('apply',3,base=a,target=b,mask=m)
        self.assertEqual(result['changed'],2)
        with Image.open(self.app.store.file(self.pid,result['file'])) as im:
            self.assertEqual(im.getpixel((2,7)),(12,22,33,0))
            self.assertEqual(im.getpixel((4,7)),(255,0,0,255))
        self.app.store.file(self.pid,result['file']).write_bytes(b'tamper')
        with self.assertRaisesRegex(ValueError,'指纹'):self.write('export',4)
        with self.assertRaisesRegex(ValueError,'指纹'):self.write('apply',3,base=a,target=b,mask=m)

    def test_refuse_empty_or_outside(self):
        self.base()
        for box in [[0,0,10,10],[0,0,0,3],[0,0,11,9],[0,0,True,1]]:
            with self.assertRaises(ValueError):self.write('apply',1,box=box,rgb=[1,2,3])
        with self.assertRaisesRegex(ValueError,'未发生变化'):
            self.write('apply',1,box=[0,0,1,1],rgb=[12,22,33])
        self.assertEqual(self.go('inspect')['revision'],1)

    def test_choice_project_isolation_and_forget(self):
        self.base()
        key=self.write('remember',1,attribute='光向',value='从右向左',exclude='灯塔')['choice']
        self.assertNotIn('从右向左',self.go('propose')['prompt'])
        self.assertIn('从右向左',self.go('propose',mode='assist',choices=[key])['prompt'])
        other=self.app.store.create('另一个项目')['id']
        with self.assertRaises(ValueError):
            self.bridge.plugin_workflow('studio',project_id=other,studio=dict(op='propose',mode='assist',choices=[key]))
        self.write('forget',2,choice=key)
        self.assertEqual(self.go('recall')['choices'],{})
        with self.assertRaises(ValueError):self.go('propose',mode='assist',choices=[key])

    def native(self,key='gallery',text='  两枚红球。  '):
        self.pid=self.bridge.plugin_workflow('studio',requirement=text,studio=dict(op='open',request_id=key))['project_id']
        return self.pid

    def incoming(self,n=0,**extra):
        return self.write('stage',n,tool='image_gen.imagegen',label='不自动派发',**extra)

    def packet(self,n=0):
        import base64,hashlib,io
        from PIL.PngImagePlugin import PngInfo
        image=Image.new('RGB',(8,8),'navy')
        meta=PngInfo()
        meta.add_text('receipt','keep-me')
        buf=io.BytesIO()
        image.save(buf,'PNG',pnginfo=meta)
        data=buf.getvalue()
        return dict(request_id='write'+str(n),data=base64.b64encode(data).decode(),sha256=hashlib.sha256(data).hexdigest(),offset=0,final=True)

    def received(self,n=0):
        self.incoming(n)
        packet=self.packet(n)
        self.go('receive',**packet)
        return self.write('capture',n+1,ticket=packet['request_id'],sha256=packet['sha256'])

    def test_open_and_no_dispatch_on_duplicate(self):
        with self.assertRaises(ValueError):self.incoming()
        self.assertEqual(self.native(),self.native())
        with self.assertRaises(ValueError):self.native(text='需求冲突')
        row=self.incoming()
        self.assertEqual(row['tool_arguments'],dict(prompt='  两枚红球。  ',transparent_background=False))
        self.assertFalse(row['dispatched'])
        again=self.incoming()
        self.assertTrue(again['idempotent'])
        self.assertNotIn('tool_arguments',again)
        self.assertFalse(again['automatic_replay'])
        with self.assertRaises(ValueError):self.incoming(transparent=True)
        with self.assertRaises(ValueError):self.go('receive',**dict(self.packet(),request_id='other'))

    def test_receive_chunk_restart_and_mismatch(self):
        import base64
        self.native()
        self.incoming()
        packet=self.packet()
        raw=base64.b64decode(packet['data'])
        with patch('genesis_native.CHUNK',48):
            first=dict(packet,data=base64.b64encode(raw[:48]).decode(),final=False)
            with self.assertRaises(ValueError):self.go('receive',**dict(first,offset=48))
            self.assertEqual(self.go('receive',**first)['bytes'],48)
            self.assertTrue(self.go('receive',**first)['idempotent'])
            with self.assertRaises(ValueError):self.go('receive',**dict(first,data='A'*64))
            with self.assertRaises(ValueError):self.go('receive',**dict(first,sha256='0'*64))
            self.assertEqual(self.go('arrival',request_id='write0')['bytes'],48)
            for offset in range(48,len(raw),48):
                last=offset+48>=len(raw)
                part=dict(packet,offset=offset,final=last,data=base64.b64encode(raw[offset:offset+48]).decode())
                if last:
                    with self.assertRaises(ValueError):self.go('receive',**dict(part,data='YQ=='))
                self.go('receive',**part)
            self.assertEqual(self.go('arrival',request_id='write0')['status'],'received')

    def test_space_creative_branches_and_late_return(self):
        self.native()
        a=self.received()
        self.assertIn('inspection_image',a)
        self.assertIn(a['version'],self.go('inspect')['unseen'])
        view={k:a['look'][k] for k in ('size','base','preview_sha256')}
        self.write('observe',2,**view,finding='蓝色方形',next_step='继续看图',
                   sights=[dict(name='颜色',box=[0,0,5,6],reason='蓝色')])
        self.assertEqual(self.go('inspect')['unseen'],[])
        idea=dict(title='反向',direction='让蓝色漫出画外',parents=[a['version']])
        first=self.write('burst',3,ideas=[idea])['created'][0]
        self.write('pick',4,idea=first,chosen=True)
        trigger=self.write('spark',5,parents=[first,a['version']])['spark']
        with self.assertRaises(ValueError):self.write('burst',6,spark='expired',ideas=[idea])
        second=self.write('burst',6,spark=trigger['id'],ideas=[dict(title='另一个念头',direction='蓝色深处有一只鸟')])['created'][0]
        q=self.go('inspect')
        self.assertEqual(q['ideas'][second]['parents'],trigger['parents'])
        self.assertIsNone(q['spark'])
        # 收藏或派生都不能隐式改变原文。显式采用后，回图仍是独立候选。
        self.assertEqual(self.incoming(7)['tool_arguments']['prompt'],'  两枚红球。  ')
        with self.assertRaises(ValueError):self.incoming(8,idea=first)
        self.assertIn(idea['direction'],self.incoming(8,mode='assist',idea=first)['tool_arguments']['prompt'])
        packet=self.packet(8)
        self.go('receive',**packet)
        result=self.write('capture',9,ticket='write8',sha256=packet['sha256'])
        self.assertEqual(result['idea'],first)
        self.assertEqual(result['current'],a['version'])
        self.assertFalse(result['accepted'])

    def test_space_validation_and_project_isolation(self):
        self.native()
        key=self.base()
        # 限定观察依据，不能给裁切视图外的内容登记位置。
        view=self.go('preview',base=key,box=[2,2,8,8])
        with self.assertRaisesRegex(ValueError,'超出'):
            self.write('observe',1,base=key,box=view['box'],preview_sha256=view['preview_sha256'],
                       finding='蓝色',next_step='继续',sights=[dict(name='色块',box=[0,0,4,4],reason='边界')])
        for op,values in [('burst',dict(ideas=[dict(title='a',direction='b',parents=['foreign'])])),
                          ('pick',dict(idea='unknown',chosen=True)),('spark',dict(parents=['foreign'])),
                          ('arrange',dict(positions=[dict(id=key,x=True,y=0)])),
                          ('arrange',dict(positions=[dict(id='foreign',x=1,y=0)]))]:
            with self.assertRaises(ValueError):self.write(op,1,**values)
        point=dict(id=key,x=-400.5,y=312)
        self.write('arrange',1,positions=[point])
        self.assertTrue(self.write('arrange',1,positions=[point])['idempotent'])
        self.assertEqual(self.go('inspect')['positions'][key],[-400.5,312])

    def test_native_original_and_selection(self):
        import base64
        self.native()
        a=self.received()
        b=self.received(2)
        self.assertNotEqual(a['version'],b['version'])
        self.assertEqual(b['current'],a['version'])
        self.assertFalse(b['accepted'])
        self.assertIsNone(b['derived_from'])
        self.assertTrue(self.go('receive',**self.packet())['idempotent'])
        path=self.app.store.file(self.pid,a['original'])
        self.assertEqual(path.read_bytes(),base64.b64decode(self.packet()['data']))
        with self.assertRaises(ValueError):self.write('capture',4,ticket='write0',sha256=a['source_sha256'])
        path.write_bytes(b'damaged')
        with self.assertRaises(ValueError):self.write('capture',1,ticket='write0',sha256=a['source_sha256'])

    def test_confirm_image_then_follow_feedback(self):
        self.native()
        a=self.received()
        proof=self.go('preview',base=a['version'],box=[1,2,6,7])
        args=dict(base=a['version'],box=proof['box'],size=proof['size'],finding='观察记录',next_step='只改光向')
        with self.assertRaises(ValueError):self.write('observe',2,preview_sha256='0'*64,**args)
        note=self.write('observe',2,preview_sha256=proof['preview_sha256'],**args)
        self.assertFalse(note['observation']['human_confirmed'])
        with self.assertRaises(ValueError):self.incoming(3,base=a['version'],preview_sha256=proof['preview_sha256'])
        with self.assertRaises(ValueError):self.incoming(3,mode='assist',base=a['version'],preview_sha256='0'*64)
        chosen=self.incoming(3,mode='assist',base=a['version'],preview_sha256=proof['preview_sha256'])
        self.assertIn('只改光向',chosen['tool_arguments']['prompt'])
        self.assertNotIn('观察记录',chosen['tool_arguments']['prompt'])
        plain=self.incoming(4)
        self.assertNotIn('光向',plain['tool_arguments']['prompt'])

    def test_block_cross_project_and_stale_capture(self):
        first=self.native()
        self.incoming()
        packet=self.packet()
        self.native('other')
        with self.assertRaises(ValueError):self.go('receive',**packet)
        self.pid=first
        self.go('receive',**packet)
        with self.assertRaises(ValueError):self.write('capture',0,ticket='write0',sha256=packet['sha256'])
        state=self.go('inspect')
        self.assertEqual(state['tickets']['write0']['status'],'received')
        self.assertNotIn('tool_arguments',str(state))

    def region(self):
        self.native()
        a=self.received()
        p=self.write('pin',2,base=a['version'],box=[1,2,6,7],attribute='小鱼',value='金线红尾',exclude='肩带')
        return a['version'],p['pin']['id']

    def test_direct_revise_keeps_words_and_branch_without_repeating_inspiration(self):
        base,one=self.region()
        idea=self.write('burst',3,ideas=[dict(title='港口',direction='旧方向')])['created'][0]
        opts=dict(mode='direct',idea=idea,revision_of=base,references=[one],tool='image_gen.imagegen',label='局部修订')
        phrase='  只动纸船。\n保留指尖。 '
        # 归档到原灵感不表示允许改写新指令，附件授权与原来相同。
        with self.assertRaises(ValueError):self.write('stage',4,**opts)
        def stage(rid,**change):
            return self.bridge.plugin_workflow('studio',project_id=self.pid,requirement=phrase,
                studio=dict(dict(opts,**change),op='stage',request_id=rid,expected_revision=4))
        for change in [dict(references=[]),dict(revision_of='other'),dict(idea='missing'),dict(direction='旧方向')]:
            with self.assertRaises(ValueError):
                stage('try',**change)
        d=stage('write4')
        self.assertNotIn('tool_arguments',d)
        self.assertEqual(d['prompt'],phrase)
        actual=self.write('handoff',5,ticket=d['ticket'],sha256=d['sha256'],tool=opts['tool'])
        self.assertEqual(actual['tool_arguments']['prompt'],phrase)
        self.assertEqual(len(actual['tool_arguments']['referenced_image_paths']),1)
        packet=self.packet(4)
        self.go('receive',**packet)
        v=self.write('capture',6,ticket=d['ticket'],sha256=packet['sha256'])
        self.assertEqual((v['revision_of'],v['idea'],v['current']),(base,idea,base))
        self.assertFalse(v['accepted'])

    def test_reference_order_custom_tool_and_receipt(self):
        base,one=self.region()
        two=self.write('pin',3,base=base,box=[2,1,7,7],attribute='纸',value='纸纹',exclude='文字')['pin']['id']
        opts=dict(tool='future.painter',label='新能力',mode='assist',references=[two,one],
                  adapter=dict(prompt='brief',images='inputs',limit=2,alpha='rgba'))
        draft=self.write('stage',4,**opts)
        self.assertNotIn('tool_arguments',draft)
        self.assertEqual([c['id'] for c in draft['references']],[two,one])
        self.assertEqual(draft['status'],'awaiting_handoff')
        with self.assertRaises(ValueError):self.go('receive',**self.packet(4))
        take=dict(ticket='write4',sha256=draft['sha256'],tool=opts['tool'])
        for field in ('tool','ticket','sha256'):
            with self.assertRaises(ValueError):self.write('handoff',5,**dict(take,**{field:'bad'}))
        actual=self.write('handoff',5,**take)
        self.assertFalse(actual['dispatched'])
        self.assertEqual(set(actual['tool_arguments']),{'brief','inputs','rgba'})
        self.assertIn('图1只借纸',actual['tool_arguments']['brief'])
        self.assertEqual(len(actual['tool_arguments']['inputs']),2)
        self.assertNotIn('tool_arguments',self.write('handoff',5,**take))
        with self.assertRaises(ValueError):self.write('handoff',6,**take)

    def test_reference_revocation_does_not_bypass_intent(self):
        base,one=self.region()
        self.assertEqual(self.go('detail',choice=one)['size'],[5,5])
        d=self.incoming(3,mode='assist',references=[one])
        self.write('unpin',4,choice=one)
        with self.assertRaises(ValueError):self.write('handoff',5,tool=d['declared_tool'],ticket=d['ticket'],sha256=d['sha256'])
        plain=self.incoming(5)
        self.assertNotIn('referenced_image_paths',plain['tool_arguments'])
        self.assertNotIn('小鱼',plain['tool_arguments']['prompt'])

    def test_reference_rejects_bad_adapter_or_changed_bytes(self):
        base,one=self.region()
        for adapter in [dict(prompt='command'),dict(prompt='p',images='p'),dict(prompt='p',images='r',limit=0),
                        dict(prompt='p'),dict(prompt='p',url='file')]:
            with self.assertRaises(ValueError):
                self.write('stage',3,tool='another',label='草案',mode='assist',references=[one],adapter=adapter)
        with self.assertRaises(ValueError):self.incoming(3,references=[one])
        with self.assertRaises(ValueError):self.incoming(3,mode='assist',references=[one,one])
        d=self.incoming(3,mode='assist',references=[one])
        self.app.store.file(self.pid,d['references'][0]['file']).write_bytes(b'tampered')
        with self.assertRaises(ValueError):self.write('handoff',4,tool=d['declared_tool'],ticket=d['ticket'],sha256=d['sha256'])

    def test_checks_only_forward_proven_issues(self):
        self.native()
        first=self.received()
        base=first['version']
        view=self.go('preview',base=base)
        checks=[dict(trait='领针',status='pass',evidence='红色'),dict(trait='衣领',status='unknown',evidence='遮挡'),
                dict(trait='手势',status='issue',evidence='弯曲',adjust='调整手腕')]
        note=self.write('observe',2,base=base,preview_sha256=view['preview_sha256'],finding='有待改进',next_step='不应全传',checks=checks)['observation']
        d=self.incoming(3,mode='assist',base=base,observation=note['id'],preview_sha256=view['preview_sha256'])
        self.assertIn('调整手腕',d['tool_arguments']['prompt'])
        self.assertNotIn('不应全传',d['tool_arguments']['prompt'])
        self.assertNotIn('遮挡',d['tool_arguments']['prompt'])
        p=self.packet(3)
        self.go('receive',**p)
        new=self.write('capture',4,ticket=p['request_id'],sha256=p['sha256'])['version']
        revised=[dict(trait='手势',status='pass',evidence='自然'),dict(trait='领针',status='issue',evidence='消失')]
        n=self.write('observe',5,base=new,preview_sha256=view['preview_sha256'],finding='仍有问题',next_step='检查领针',checks=revised)['observation']
        self.assertEqual(n['changes'],dict(resolved=['手势'],pending=['衣领'],regressed=['领针']))
        with self.assertRaises(ValueError):self.go('plan_fix',base=base,observation=n['id'])

    def test_world_is_local_revocable_and_explicit(self):
        self.native()
        base=self.received()['version']
        self.assertEqual(self.go('next',base=base)['steps'][0]['action'],'preview')
        proof=self.go('preview',base=base)
        args=dict(base=base,preview_sha256=proof['preview_sha256'],finding='圆镜',next_step='保留',
                  sights=[dict(name='她',box=[1,1,6,6],reason='圆镜')])
        note=self.write('observe',2,**args)['observation']
        mem=dict(base=base,observation=note['id'],name='她')
        self.assertEqual(self.go('world',attribute='她')['motifs']['她'][0]['box'],[1,1,6,6])
        self.assertFalse(self.go('world',versions=[])['motifs'])
        self.assertFalse(self.go('recall')['pins'])
        for bad in [[dict(mem,base='elsewhere')],[dict(mem,observation='stale')],[mem,mem]]:
            with self.assertRaises(ValueError):self.incoming(3,mode='assist',borrow=bad)
        # 多次借用不堆叠重复的参考，旧观察被替换后两个草案都不可领取。
        a=self.incoming(3,mode='assist',borrow=[mem])
        b=self.incoming(4,mode='assist',borrow=[mem])
        self.assertEqual(a['references'],b['references'])
        self.assertEqual(len(self.go('recall')['pins']),1)
        self.write('observe',5,**dict(args,sights=[]))
        self.assertFalse(self.go('world')['motifs'])
        for item in [a,b]:
            with self.assertRaises(ValueError):
                self.write('handoff',6,ticket=item['ticket'],sha256=item['sha256'],tool='image_gen.imagegen')
        self.native('elsewhere')
        with self.assertRaises(ValueError):self.go('world',versions=[base])

    def test_direct_iteration_with_visual_memory(self):
        self.native()
        base=self.received()['version']
        proof=self.go('preview',base=base)
        check=dict(trait='神情',status='issue',evidence='遮挡',adjust='换机位')
        note=self.write('observe',2,base=base,preview_sha256=proof['preview_sha256'],finding='看不见',
                  next_step='改画侧脸',checks=[check],sights=[dict(name='灯塔',box=[1,1,6,6],reason='暖光')])
        step=note['next']['steps'][0]
        self.assertEqual(step['action'],'revise')
        args={k:step[k] for k in ('base','observation','preview_sha256')}
        mem=dict(base=base,name='灯塔',observation=step['observation'])
        def stage(**change):
            return self.bridge.plugin_workflow('studio',project_id=self.pid,requirement='  随风。  ',
                studio=dict(dict(args,**change),op='stage',mode='direct',label='画',borrow=[mem],
                            request_id='write3',expected_revision=3,tool='image_gen.imagegen'))
        for bad in [dict(observation='other'),dict(preview_sha256='0'*64)]:
            with self.assertRaises(ValueError):stage(**bad)
        a=stage()
        sent=self.write('handoff',4,ticket=a['ticket'],sha256=a['sha256'],tool='image_gen.imagegen')
        self.assertEqual(sent['tool_arguments']['prompt'],'  随风。  ')
        self.assertEqual(sent['references'][0]['observation'],step['observation'])
        self.assertEqual(self.go('next',base=base)['pending'][0]['status'],'prepared')
        packet=self.packet(3)
        self.go('receive',**packet)
        new=self.write('capture',5,ticket=a['ticket'],sha256=packet['sha256'])['version']
        for i,status in enumerate(['unknown','pass']):
            report=self.write('observe',6+i,base=new,preview_sha256=proof['preview_sha256'],finding='看图',
                      next_step='留作候选',checks=[dict(trait='神情',status=status,evidence='侧脸')])
            self.assertEqual(report['next']['steps'][0]['action'],['inspect','consider'][i])
        self.assertEqual(report['observation']['changes']['resolved'],['神情'])
        self.assertEqual(self.go('inspect')['current'],base)

    def test_plugin_has_no_desktop_entry(self):
        # 旧设置、编译版和 MCP 注册表都不应复活桌宠。
        from production_host_bridge import tools
        import plugin_desktop
        self.assertFalse(hasattr(plugin_desktop,'run') or hasattr(plugin_desktop,'ensure'))
        self.assertFalse({'plugin_desktop','plugin_settings_reset_desktop','desktop_mascot'} & {t['name'] for t in tools(plugin_mode=True)})

    def test_returned_preview_size_roundtrip(self):
        # 941×1670 按 810 缩略后，再用返回的实际宽高缩略曾经会少一行。
        self.native()
        key=self.add(Image.new('RGB',(941,1670),'orange'),0)
        view=self.go('preview',base=key,size=[810,810])
        self.assertEqual(view['size'],[456,810])
        opts=dict(base=key,size=view['size'],finding='画面',next_step='对照')
        with self.assertRaises(ValueError):
            self.write('observe',1,preview_sha256='0'*64,**opts)
        n=self.write('observe',1,preview_sha256=view['preview_sha256'],**opts)['observation']
        self.assertEqual(n['size'],view['size'])

    def test_keep_requires_current_native_recheck(self):
        self.native()
        idea=self.write('burst',0,ideas=[dict(title='弓',direction='射箭')])['created'][0]
        self.incoming(1,idea=idea,mode='assist')
        packet=self.packet(1)
        self.go('receive',**packet)
        shot=self.write('capture',2,ticket=packet['request_id'],sha256=packet['sha256'])
        base=shot['version']
        def see(n,status,**options):
            view=self.go('preview',base=base,**options)
            checks=[] if not status else [dict(trait='弓弦',status=status,evidence='上下梢')]
            return self.write('observe',n,base=base,finding='观察',next_step='复看',checks=checks,
                              preview_sha256=view['preview_sha256'],**options)['observation']['id']
        def recommend(n,note):
            return self.write('cut',n,base=base,verdict='keep',observation=note,composition='仰拍',reason='张力')
        # 空白观察或仅看缩略图不能取消上次指出的缺陷，失败不消耗修订号。
        for n,status in enumerate(['unknown','issue',None,'pass'],3):
            note=see(n,status,size=[4,4])
            with self.assertRaisesRegex(ValueError,'弓弦'):recommend(n+1,note)
        self.assertEqual(self.go('next',base=base)['steps'][0]['action'],'inspect')
        partial=see(7,'pass',box=[1,0,7,6])
        with self.assertRaises(ValueError):recommend(8,partial)
        done=see(8,'pass',size=[4,4])
        recommend(9,done)
        self.assertEqual(self.go('screening')['picks'][idea],base)
        see(10,'issue')
        self.assertFalse(self.go('screening')['picks'])
        self.assertIn(base,self.go('screening')['blocked'])

    def test_inherited_issues_do_not_accept_old_proofs(self):
        import genesis_native as native
        # 曾被推荐的稿件也须按当前证据重新计算。独立候选不会背上别人的问题。
        def item(status,size):
            return dict(id='look',size=size,box=[0,0,900,1600],
                        checks=[dict(trait='右肘',status=status,evidence='肩肘腕')])
        old=dict(size=[900,1600],observations=[item('issue',[900,1600])])
        child=dict(size=old['size'],revision_of='a',observations=[item('pass',[450,800])])
        state=dict(versions=dict(a=old,b=child),cuts=[dict(base='b',idea='archer',verdict='keep',observation='look')])
        self.assertFalse(native.screening(state)['picks'])
        self.assertEqual(native.screening(state)['blocked']['b'],['缺原尺寸复核 · 右肘'])
        child['observations'][0]['sights']={'右肘':dict(box=[600,100,800,300])}
        other=dict(item('pass',[200,200]),box=[0,0,200,200])
        child['observations'].insert(0,other)
        self.assertFalse(native.screening(state)['picks'])
        other['box']=[600,100,800,300]
        self.assertEqual(native.screening(state)['picks'],{'archer':'b'})
        child['observations'].pop(0)
        child.pop('revision_of')
        self.assertEqual(native.screening(state)['picks'],{'archer':'b'})

    def test_director_selection_and_screening(self):
        self.native()
        idea=self.write('burst',0,ideas=[dict(title='角度',direction='自由')])['created'][0]
        keys=[]
        for i in (1,5):
            self.incoming(i,mode='assist',idea=idea)
            packet=self.packet(i)
            self.go('receive',**packet)
            shot=self.write('capture',i+1,ticket=packet['request_id'],sha256=packet['sha256'])
            base=shot['version'];keys.append(base)
            note=self.write('observe',i+2,base=base,preview_sha256=shot['look']['preview_sha256'],
                            finding='背甲',next_step='比对',sights=[dict(name='翼根',box=[0,0,4,6],reason='看结构')])['observation']
            item=dict(base=base,observation=note['id'],verdict='keep' if i==1 else 'pass_over',
                      composition='侧面',reason='翼根',discovery='自然光')
            with self.assertRaises(ValueError):self.write('cut',i+3,**dict(item,observation='bad'))
            if i==5:item['ideas']=[dict(title='再看',direction='背面')]
            self.write('cut',i+3,**item)
        # 暂放的新稿不覆盖已有推荐。试映按显式顺序，不能替代单张的看图依据。
        self.assertEqual(self.go('screening')['picks'],{idea:keys[0]})
        # 最新一张已暂放，同一路线的旧推荐仍有价值。
        plan=self.go('next')
        self.assertEqual(plan['steps'][0]['action'],'pass_over')
        self.assertEqual(plan['director'],dict(action='review_picks',versions=[keys[0]]))
        scene=self.go('audition',versions=keys[::-1],attribute='翼根',size=[30,40])
        self.assertEqual(scene['size'],[68,40])
        self.assertEqual(scene['frames'][0]['base'],keys[1])
        with self.assertRaises(ValueError):self.go('audition',versions=keys,attribute='无')
        self.assertEqual(self.go('inspect')['revision'],9)
        self.write('observe',9,base=keys[0],preview_sha256=note['preview_sha256'],finding='重看',next_step='观察')
        self.assertEqual(self.go('screening')['recheck'],[keys[0]])
        self.assertFalse(self.go('screening')['picks'])
        self.assertEqual(self.go('next',base=keys[0])['steps'][0]['action'],'inspect')
        self.assertEqual(self.go('next')['director']['action'],'review_ideas')

    def test_rethink_whole_candidates_only_and_wait_for_receipts(self):
        self.native()
        ids=self.write('burst',0,ideas=[dict(title=s,direction=s) for s in ('剑','城门')])['created']
        keys=[]
        for i,idea in zip((1,5),ids):
            self.incoming(i,mode='assist',idea=idea)
            packet=self.packet(i)
            self.go('receive',**packet)
            shot=self.write('capture',i+1,ticket=packet['request_id'],sha256=packet['sha256'])
            base=shot['version'];keys.append(base)
            note=self.write('observe',i+2,base=base,preview_sha256=shot['look']['preview_sha256'],
                            finding='近看才可读',next_step='换景')['observation']
            if i==5:self.assertNotIn('director',self.go('next'))
            self.write('cut',i+3,base=base,observation=note['id'],composition='远景',
                       reason='缩图失去主体',verdict='pass_over',discovery='暖光引路')
        plan=self.go('next')
        self.assertEqual([s['action'] for s in plan['steps']],['pass_over']*2)
        self.assertEqual(plan['director']['action'],'rethink')
        self.assertEqual([e['base'] for e in plan['director']['evidence']],keys)
        self.assertEqual(plan['director']['evidence'][1]['discovery'],'暖光引路')
        self.assertFalse(plan['dispatched'])
        self.assertFalse(plan['human_confirmed'])
        route=self.write('burst',9,ideas=[dict(title='月',direction='弯月中的城',parents=keys)])['created'][0]
        self.assertEqual(self.go('next')['director']['ideas'],[route])
        self.incoming(10,mode='assist',idea=route)
        self.assertEqual(self.go('next')['director']['action'],'check_receipts')
        self.assertFalse(self.go('next')['automatic_replay'])
        packet=self.packet(10)
        self.assertEqual(self.go('next',base=keys[0])['director']['related_tickets'],[packet['request_id']])
        self.go('receive',**packet)
        new=self.write('capture',11,ticket=packet['request_id'],sha256=packet['sha256'])
        self.assertEqual(self.go('next',base=keys[0])['director'],
                         dict(action='review_successors',versions=[new['version']]))
        self.assertNotIn('director',self.go('next'))

    def test_shelved_request_accepts_late_arrival_without_replay(self):
        self.native()
        self.incoming()
        a=self.write('shelve',1,ticket='write0',reason='方向改变')
        self.assertFalse(a['automatic_replay'])
        self.assertEqual(self.go('next')['pending'],[])
        # 搁置只改变待办。外部迟到结果依然归属于原始票据。
        packet=self.packet(0)
        self.go('receive',**packet)
        self.write('capture',2,ticket=packet['request_id'],sha256=packet['sha256'])
        self.assertEqual(self.go('inspect')['tickets']['write0']['status'],'captured')

    def test_inward_feather_and_protected_island(self):
        base=self.add(Image.new('RGBA',(120,80),'red'),0)
        target=self.add(Image.new('RGBA',(120,80),'blue'),1)
        opt=dict(base=base,target=target,box=[5,8,115,75],protect=[[40,30,70,60]],feather=5)
        with self.assertRaises(ValueError):self.write('apply',2,**dict(opt,protect=[[0,0,120,80]]))
        with self.assertRaises(ValueError):self.write('apply',2,**dict(opt,feather=True))
        result=self.write('apply',2,**opt)
        self.assertEqual(result['outside_changed'],0)
        with Image.open(self.app.store.file(self.pid,result['file'])) as im:
            for pos in [(4,9),(40,30),(69,59),(60,60-1),(115,50)]:self.assertEqual(im.getpixel(pos),(255,0,0,255))
            self.assertEqual(im.getpixel((90,45)),(0,0,255,255))

    def test_series_order_and_isolation(self):
        self.native()
        a=self.received()['version']
        b=self.received(2)['version']
        with self.assertRaises(ValueError):self.write('lineup',4,versions=[a,a])
        with self.assertRaises(ValueError):self.write('lineup',4,versions=[a,'missing'])
        result=self.write('lineup',4,versions=[b,a])
        self.assertEqual(result['current'],a)
        self.assertFalse(result['accepted'])
        self.assertEqual(self.go('inspect')['lineup'],[b,a])
        self.native('not-same')
        self.assertEqual(self.go('inspect')['lineup'],[])

    def test_capture_to_workbench(self):
        # 模拟宿主工具事件；实际写文件并通过工作台 HTTP 接口回读，原件不得被本地稿覆盖。
        f=fixture.HostImageTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        initialize(f.app)
        f.hook('UserPromptSubmit',prompt='请用映造生成图片')
        f.image('PreToolUse')
        f.image('PostToolUse',tool_response=dict(image_url=f.output))
        pid=f.bridge.plugin_tasks()['projects'][0]['project_id']
        def go(op,**s):
            return f.bridge.plugin_workflow('studio',project_id=pid,studio=dict(op=op,**s))
        source=next(iter(go('inspect')['sources']))
        first=go('record',source=source,request_id='original',expected_revision=0)
        changed=go('apply',box=[2,3,5,7],rgb=[0,255,255],request_id='edit',expected_revision=1)
        self.assertEqual(changed['changed'],12)
        state=f.state(pid)
        self.assertTrue(any(m['id']==changed['current'] for m in state['models']))
        model=next(m for m in state['models'] if m['id']==first['current'])
        with urlopen(f.server.url+'api/file/'+model['preview_file']) as stream:
            with Image.open(stream) as pic:self.assertEqual(pic.getpixel((2,3)),(255,165,0,255))

