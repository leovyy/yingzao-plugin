"""图层堆栈、蒙版回执和晚到的重绘候选。"""
import base64
import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

import studio_layers
from configured_mcp import _app
from api_plugin import initialize
from production_host_bridge import ProductionBridge


class Layers(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge=ProductionBridge(Path(temp.name))
        self.addCleanup(self.bridge.close)
        self.app=_app(self.bridge)
        initialize(self.app)
        project=self.bridge.plugin_workflow('studio',requirement='海面上加一盏灯',studio=dict(op='open',title='远海',request_id='waves'))
        self.pid=project['project_id']
        pic=Image.new('RGBA',(150,100),(18,28,45,255))
        ImageDraw.Draw(pic).ellipse((16,20,85,85),fill=(230,160,100,255))
        self.base=self.capture(pic,'source')['version']

    def go(self,op,**data):
        return self.bridge.plugin_workflow('studio',project_id=self.pid,studio=dict(op=op,**data))

    def write(self,op,rid,**data):
        return self.go(op,request_id=rid,expected_revision=self.go('inspect')['revision'],**data)

    def capture(self,pic,key):
        if key=='source':
            self.write('stage',key,label='底图',tool='image_gen.imagegen')
        stream=io.BytesIO();pic.save(stream,'PNG')
        data=stream.getvalue();sha=hashlib.sha256(data).hexdigest()
        self.go('receive',request_id=key,offset=0,data=base64.b64encode(data).decode(),sha256=sha,final=True)
        return self.write('capture',key+'-saved',ticket=key,sha256=sha)

    def test_stack(self):
        # 隐藏、复制、旋转和重新定位不改变底图原件。
        rows=[dict(source='original'),dict(source='original',x=10,y=12,locked=False,scale=58,angle=35,opacity=78,flip=True,tint=90)]
        original_revision=self.go('inspect')['revision']
        out=self.write('stack','compose',base=self.base,layers=rows)
        self.assertGreater(out['changed'],0)
        self.assertEqual(len(set(l['id'] for l in out['layers'])),2)
        out2=self.write('stack','hide',base=out['version'],layers=[dict(source=out['layers'][0]['id'])])
        self.assertEqual(out2['sha256'],self.go('inspect')['versions'][self.base]['sha256'])
        self.assertTrue(self.go('stack',request_id='compose',expected_revision=original_revision,base=self.base,layers=rows)['idempotent'])
        for bad in [dict(source='../tmp'),dict(source='original',opacity=101),dict(source='original',scale=True),dict(source='original',asset='abc')]:
            with self.assertRaises(ValueError):self.write('stack','bad',base=self.base,layers=[bad])

    def test_late_redraw(self):
        # 回图绑定当时的选区，其他分支即使变成当前稿也不会被覆盖。
        ticket=self.write('redraw','books',base=self.base,box=[8,12,77,88],value='把灯塔换成书',feather=5)
        self.assertFalse(ticket['dispatched'])
        self.assertEqual(self.go('inspect')['redraws']['books']['intent'],'把灯塔换成书')
        params=dict(ticket='books',tool='image_gen.imagegen',sha256=ticket['sha256'])
        reply=self.write('handoff','one',**params)
        self.assertEqual(len(reply['tool_arguments']['referenced_image_paths']),1)
        with self.assertRaises(ValueError):self.write('handoff','two',**params)
        changed=self.write('apply','color',base=self.base,box=[78,80,100,92],rgb=[80,150,100])
        out=self.capture(Image.new('RGBA',(80,80),'white'),'books')
        self.assertEqual(out['current'],changed['version'])
        self.assertEqual(out['parent'],self.base)
        self.assertEqual(out['outside_changed'],0)
        self.assertEqual(len(out['layers']),2)
        self.assertEqual(self.go('inspect')['redraws'],{})
        self.assertEqual(self.go('arrival',request_id='books')['status'],'captured')
        self.assertEqual(self.write('stack','same',base=out['version'],layers=[dict(source=l['id']) for l in out['layers']])['sha256'],out['sha256'])

    def test_matte(self):
        from unittest.mock import patch
        specs=dict(base=self.base,feather=0,strokes=[dict(path=[[40,36],[45,40]],radius=4,keep=False)])
        # 固定推理输出，只检验修边和指纹绑定；真实模型另在安装包测试。
        mask=Image.new('L',(150,100));ImageDraw.Draw(mask).ellipse((16,20,85,85),fill=255)
        with patch.object(studio_layers,'saliency',return_value=mask),patch.object(studio_layers,'model') as sam:
            import numpy as np
            sam.return_value.predict.return_value=[dict(mask=np.asarray(mask)>0,predicted_iou=.95,stability=.9)]
            preview=self.go('isolate',**specs)
            with self.assertRaises(ValueError):self.write('separate','wrong',sha256='bad',**specs)
            split=self.write('separate','ok',sha256=preview['sha256'],**specs)
            self.assertEqual(len(split['layers']),3)
            self.assertEqual(split['changed'],0)
            subject=split['layers'][-1]['id']
            plan=self.write('redraw','object',base=split['version'],subject=subject,value='金色',feather=0)
            self.assertEqual(plan['references'][0]['box'],preview['box'])
            self.assertEqual(len(self.go('directions',base=self.base)['options']),3)
            self.assertGreater(self.write('grade','tone',base=self.base,choice='night')['changed'],0)


    def test_parent_keeps_its_own_layers(self):
        # 真图回归：已有两层的底稿再试色，不得改变历史轨迹。
        from unittest.mock import patch
        layers=[dict(source='original'),dict(source='original',scale=52,locked=False)]
        base=self.write('stack','two',base=self.base,layers=layers)
        with patch.object(studio_layers,'saliency',return_value=Image.new('L',(150,100),240)):
            derived=self.write('grade','three',base=base['version'],choice='ember')
        self.assertEqual(len(derived['layers']),3)
        rows=self.go('inspect')['versions']
        self.assertEqual(rows[base['version']]['layers'],base['layers'])

    def test_director_generation(self):
        # 替身只模拟宿主事件，项目、选区、回执和存盘使用真实服务。
        import studio_director as sd
        from unittest.mock import patch,MagicMock
        import json
        def call(op,**values):
            return sd.dispatch(self.app,dict(pid=self.pid,base=self.base,action=op,**values))
        self.assertFalse(call('watch')['auto'])
        with self.assertRaises(ValueError):call('read',path='C:/')
        with self.assertRaises(ValueError):call('paint',ticket='source')
        self.assertTrue(call('auto',enabled=True)['auto'])
        self.write('redraw','ticket',base=self.base,box=[2,4,64,64],value='一朵金色的花')
        data=io.BytesIO()
        Image.new('RGB',(62,60),'orange').save(data,'PNG')
        host=MagicMock()
        host.config={}
        host.models.return_value=dict(default_model='test',vision_models=['test'],reasoning_efforts={})
        host.rpc.side_effect=[dict(model='test',thread={'id':'one'}),dict(turn={'id':'edit'})]
        host.deferred=[
            dict(method='item/completed',params=dict(threadId='one',turnId='unrelated',item=dict(type='imageGeneration',id='wrong'))),
            dict(method='item/completed',params=dict(threadId='one',turnId='edit',item=dict(type='imageGeneration',status='completed',id='ok',result=base64.b64encode(data.getvalue()).decode()))),
            dict(method='turn/completed',params=dict(threadId='one',turn=dict(id='edit',status='completed')))]
        with patch('connected_text_model.Client',return_value=host),patch.object(sd.threading,'Thread') as worker:
            call('paint',ticket='ticket')
            call('paint',ticket='ticket')
            self.assertEqual(worker.call_count,1)
            sd._worker(*worker.call_args.kwargs['args'])
            info=call('watch')['paints']['ticket']
            self.assertEqual(info['state'],'done',info)
            self.assertEqual(info['result']['outside'],0)
            self.assertGreater(info['result']['changed'],0)
            self.assertEqual(self.go('inspect')['current'],self.base)
            call('paint',ticket='ticket')
            self.assertEqual(worker.call_count,1)
            host.generate.return_value={'output':[{'content':[{'text':json.dumps(dict(reading='主体',keep='保留',risk='亮度',ideas=[
                dict(title=str(i),why='明暗',prompt='侧光'+str(i),box=[100,100,600,700]) for i in range(3)]))}]}],'codex_receipt':{'model':'test'}}
            call('read')
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertEqual(call('read')['review']['result']['ideas'][0]['box'],[15,10,90,70])
            self.assertEqual(worker.call_count,2)
            self.assertEqual(hashlib.sha256(Path(host.generate.call_args.kwargs['image']).read_bytes()).hexdigest(),self.go('inspect')['versions'][self.base]['sha256'])

    def test_director_unknown(self):
        import studio_director as sd
        from unittest.mock import patch,MagicMock
        # 未发送时可手动重新连接，一旦领取后结果不明，不能再次调用。
        host=MagicMock()
        host.config={}
        host.sent=False
        host.models.side_effect=OSError()
        self.write('redraw','k',base=self.base,box=[2,4,64,64],value='花')
        def request(op='paint'):
            return sd.dispatch(self.app,dict(pid=self.pid,base=self.base,action=op,**({'ticket':'k'} if op=='paint' else {})))
        with patch('connected_text_model.Client',return_value=host),patch.object(sd.threading,'Thread') as worker:
            request()
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertEqual(request('watch')['paints']['k']['state'],'not_sent')
            host.models.side_effect=None
            host.models.return_value=dict(default_model='test',vision_models=['test'])
            request()
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertEqual(request()['paints']['k']['state'],'unknown')
            self.assertEqual(worker.call_count,2)
        with self.assertRaises(ValueError):sd._generated(dict(status='completed',inputImages=[dict(sha256='foreign')]),'real')
        with self.assertRaises(ValueError):sd._generated(dict(status='completed',savedPath=__file__),'real')
        with self.assertRaises(ValueError):sd._parse('{"ideas":[]}',(80,80))

    def test_fragment_consensus(self):
        import numpy as np
        # 近旁的多次命中小块保留，单次漂浮噪点和远物不并入。
        a=np.zeros((200,200),dtype='uint8')
        a[40:140,40:140]=255
        a[50:60,146:154]=a[90:100,146:154]=a[184:192,184:192]=255
        support=a>0
        support[90:100,146:154]=False
        output=np.asarray(studio_layers.refine(Image.fromarray(a),[],False,support))
        self.assertEqual(list(output[[53,95,188],[148,148,188]]),[255,0,0])


    def test_director_locate(self):
        import studio_director as sd
        import uuid
        from unittest.mock import patch,MagicMock
        # 单句输入需要先看图定位，不允许空框或整幅自动覆盖。
        args=dict(pid=self.pid,base=self.base,action='locate',ticket=str(uuid.uuid4()),intent='把圆点换成月亮',feather=5)
        host=MagicMock()
        host.config={}
        host.models.return_value=dict(default_model='test',vision_models=['test'])
        host.generate.return_value={'output':[{'content':[{'text':'{"box":[0,0,1000,1000]}'}]}]}
        with patch('connected_text_model.Client',return_value=host),patch.object(sd.threading,'Thread') as worker:
            sd.dispatch(self.app,args)
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertEqual(sd.dispatch(self.app,args)['paints'][args['ticket']]['state'],'unclear')
            self.assertNotIn(args['ticket'],self.go('inspect')['redraws'])
            host.generate.return_value['output'][0]['content'][0]['text']='{"box":[100,100,600,850]}'
            data=io.BytesIO()
            Image.new('RGB',(75,75),'orange').save(data,'PNG')
            args['ticket']=str(uuid.uuid4())
            sd.dispatch(self.app,args)
            with patch.object(sd,'_render',return_value=(data.getvalue(),{})) as render:
                sd._worker(*worker.call_args.kwargs['args'])
                self.assertEqual(render.call_count,1)
                self.assertIn(args['intent'],render.call_args.args[2]['prompt'])
            job=sd.dispatch(self.app,dict(pid=self.pid,base=self.base,action='watch'))['paints'][args['ticket']]
            self.assertEqual(job['result']['outside'],0)
            self.assertEqual(self.go('inspect')['versions'][job['result']['version']]['paint_box'],[15,10,90,85])


    def test_received_only_restart(self):
        # 在分段落盘后模拟版本写入失败，再次接续绝不连接或调用上游。
        import studio_director as sd
        from unittest.mock import patch,MagicMock
        key='local-archive'
        start=dict(pid=self.pid,base=self.base,action='paint',ticket=key)
        watch={k:v for k,v in start.items() if k!='ticket'}
        watch['action']='watch'
        self.write('redraw',key,base=self.base,box=[4,4,38,47],value='海里的倒影')
        client=MagicMock()
        client.config={}
        client.models.return_value=dict(default_model='test',vision_models=['test'])
        b=io.BytesIO();Image.new('RGB',(34,43),'teal').save(b,'PNG')
        with patch('connected_text_model.Client',return_value=client) as connect,patch.object(sd.threading,'Thread') as thread, \
             patch.object(sd,'_render',return_value=(b.getvalue(),dict(input_verified=True))) as render:
            sd.dispatch(self.app,start)
            with patch.object(sd,'_finish',side_effect=OSError('模拟归档失败')):
                sd._worker(*thread.call_args.kwargs['args'])
            report=sd.dispatch(self.app,watch)['paints'][key]
            self.assertTrue(report['resumable'])
            self.assertEqual(self.go('arrival',request_id=key)['status'],'received')
            resume=dict(start,action='resume')
            sd.dispatch(self.app,resume)
            with self.assertRaises(ValueError):sd.dispatch(self.app,resume)
            sd._worker(*thread.call_args.kwargs['args'])
            report=sd.dispatch(self.app,watch)['paints'][key]
            self.assertEqual(report['state'],'done')
            self.assertEqual(report['result']['outside'],0)
            self.assertTrue(report['result']['input_verified'])
            self.assertEqual(connect.call_count,1)
            self.assertEqual(render.call_count,1)
            with self.assertRaises(ValueError):sd.dispatch(self.app,resume)
            self.assertEqual(self.go('inspect')['current'],self.base)

    def test_focus_geometry_and_original_request(self):
        # 整图定位结果只可提供裁片和内部目标框。越界、反向或过大选区都不可触发生图。
        import studio_director as sd
        import json
        from unittest.mock import MagicMock
        m=MagicMock()
        def locate(obj):
            m.generate.return_value={'output':[{'content':[{'text':json.dumps(obj)}]}]}
            return sd._locate(m,'test','sample','请添加一艘船',(200,400))
        valid=dict(box=[100,100,900,900],focal_box=[300,300,700,600],path='elsewhere',prompt='改写')
        self.assertEqual(locate(valid),{'box':[20,40,180,360],'focal_box':[60,120,140,240]})
        for f in ([0,0,900,900],[345,300,320,600],[400,0,980,450],[1.5,300,700,600],[False,300,700,600],[]):
            self.assertIsNone(locate(dict(valid,focal_box=f)))
        with self.assertRaises(ValueError):
            self.write('redraw','wrong-focal',base=self.base,box=[10,10,110,80],focal_box=[9,9,55,60],value='新帆')
        self.write('redraw','right-focal',base=self.base,box=[10,10,110,80],focal_box=[20,20,60,55],value='新帆')
        plan=self.go('inspect')['redraws']['right-focal']
        self.assertEqual(plan['intent'],'新帆')
        self.assertIn('10% 至 50%',plan['prompt'])
        self.assertIn('参考图宽的 40%',plan['prompt'])
        self.assertTrue(plan['prompt'].endswith('\n新帆'))

    def test_impact_after_scaling_not_aesthetic_verdict(self):
        a=Image.new('RGBA',(100,80),(1,1,1,255))
        b=a.copy()
        b.putpixel((35,52),(255,255,255,255))
        self.assertEqual(studio_layers._impact(a,b),dict(peak=254,over20=1,subtle=True))
        self.assertFalse(studio_layers._impact(a,Image.new('RGBA',a.size,'orange'))['subtle'])

    def test_refocus_exclusions_and_cache(self):
        import numpy as np
        from unittest.mock import patch
        import genesis_studio as gs
        m=Image.new('L',(100,100))
        ImageDraw.Draw(m).rectangle((10,20,80,60),fill=255)
        piece=Image.new('L',m.size)
        ImageDraw.Draw(piece).rectangle((10,20,40,60),fill=255)
        src=Image.new('RGBA',m.size,'white')
        with patch.object(studio_layers,'segment',return_value=(m,'',None)):
            together,detail=studio_layers._refocus(src,piece,[(15,30,1)],None,'whole',gs.bounds,gs.vector)
            self.assertEqual(detail,'整体校验')
            self.assertTrue(together.getpixel((70,50)))
            for mode,clicks in [('part',[(15,30,1)]),('whole',[(15,30,1),(70,50,0)])]:
                a,_=studio_layers._refocus(src,piece,clicks,None,mode,gs.bounds,gs.vector)
                self.assertFalse(a.getpixel((70,50)))
        with patch.object(studio_layers,'_predict',return_value=(piece,'局部')) as pred:
            def take(spec):
                return studio_layers.segment(src,dict(spec,feather=0),gs.bounds,gs.vector,image_sha='test-cache')[0]
            data={'points':[[16,33,1]]}
            take(data)
            change=take(dict(data,strokes=[{'radius':4,'keep':False,'path':[[15,33]]}]))
            self.assertFalse(change.getpixel((15,33)))
            self.assertTrue(take(data).getpixel((15,33)))
            self.assertEqual(pred.call_count,1)
            take(dict(data,scope='part'));self.assertEqual(pred.call_count,2)
            with self.assertRaises(ValueError):take(dict(data,scope='external'))

    def test_current_host_call_and_strict_return(self):
        from unittest.mock import MagicMock
        import json
        import studio_director as sd
        # 相同会话中出现非图片或错误来源，均不得把文字当成结果，也不得扫描其他文件。
        path=Path(self.app.root)/'rect.png'
        Image.new('RGB',(64,48),'navy').save(path)
        sha=sd._digest(path.read_bytes())
        args=dict(prompt='只保留一束光',referenced_image_paths=[str(path)])
        def invoke(rows):
            client=MagicMock();client.config={}
            client.rpc.side_effect=[dict(model='test',thread={'id':'t'}),dict(turn={'id':'q'})]
            client.deferred=[dict(method='item/completed',params=dict(threadId='t',turnId='q',item=item)) for item in rows]
            client.deferred.append(dict(method='turn/completed',params=dict(threadId='t',turn=dict(id='q',status='completed'))))
            data,proof=sd._render(client,'test',args,sha)
            submitted=client.rpc.call_args.args[1]['input']
            self.assertEqual(json.loads(submitted[0]['text']),args)
            self.assertEqual(submitted[1]['path'],str(path))
            return proof
        item=dict(id='image',type='imageGeneration',inputImages=[{'sha256':sha}],result=base64.b64encode(path.read_bytes()).decode(),status='completed')
        self.assertTrue(invoke([item])['input_verified'])
        for rows in ([{'type':'agentMessage','text':'done'}],[item,dict(item,id='duplicate')],[dict(item,inputImages=[])],[dict(item,inputImages=[{}])]):
            with self.assertRaises(sd.ImageReceiptError):invoke(rows)


    def test_unstable_seed_must_not_veto_other_scales(self):
        # 初始外扩框将背景混入时，其他尺度的一致轮廓不能被它全部否决。
        import numpy as np
        seed=np.zeros((30,50),dtype=bool)
        seed[12:21,7:39]=True
        leak=seed.copy()
        leak[0:12,11:35]=True
        clean=dict(mask=seed,predicted_iou=.91,stability=.94)
        outlier=dict(mask=leak,predicted_iou=.93,stability=.35)
        winner,votes,count=studio_layers._consensus([[outlier],[clean],[outlier,dict(clean)]],seed,
            lambda row:(3,row['predicted_iou']+.10*row['stability']))
        self.assertIs(winner,clean)
        self.assertEqual(count,2)
        self.assertTrue(np.array_equal(votes,seed*2))

    def test_same_point_explicit_scale_switch(self):
        # 默认选中整物，明确选择局部时可取同一组分割结果里较小的部件。
        import numpy as np
        import genesis_studio as gs
        from unittest.mock import patch
        pic=Image.new('RGBA',(100,100),'white')
        full=np.zeros((100,100),bool);full[10:95,10:95]=True
        part=np.zeros_like(full);part[61:91,20:52]=True
        options=[dict(mask=full,predicted_iou=.72,stability=.87),dict(mask=part,predicted_iou=.54,stability=.73)]
        with patch.object(studio_layers,'model') as sam,patch.object(studio_layers,'saliency',return_value=Image.new('L',pic.size)):
            sam.return_value.predict.return_value=options
            spec=dict(points=[[30,80,1]],feather=0)
            whole=studio_layers.segment(pic,dict(spec,scope='whole'),gs.bounds,gs.vector)[0]
            piece=studio_layers.segment(pic,dict(spec,scope='part'),gs.bounds,gs.vector)[0]
            self.assertTrue(np.array_equal(np.asarray(whole)>0,full))
            self.assertTrue(np.array_equal(np.asarray(piece)>0,part))
            spec=dict(points=[[30,80,1],[89,80,1]],feather=0,scope='part')
            self.assertTrue(studio_layers.segment(pic,spec,gs.bounds,gs.vector)[0].getpixel((89,80)))

    def test_editor_controls(self):
        # 编辑入口变化时，保证拆层、回退、保存和退出仍具备触发点；交互另在实际工作台测试。
        import re
        assets=Path(__file__).resolve().parents[1]/'workbench_assets'
        js=(assets/'studio-layers.js').read_text('utf8')
        html=(assets/'plugin-workbench.html').read_text('utf8')
        bindings=re.findall(r"\bon\('([a-z-]+)'",js)
        for key in ('auto','find','empty','split','last','save','undo','redo','remove','more','close','reset',
                    'smart','rect','obj','read','eye','submit','fine','estimate','focus-layer'):
            with self.subTest(key=key):
                self.assertEqual(bindings.count(key),1)
                self.assertEqual(html.count('id="at-'+key+'"'),1)


    def test_auto_read_needs_live_consent(self):
        import studio_director as sd
        from unittest.mock import patch
        def call(action,**kw):
            return sd.dispatch(self.app,dict(pid=self.pid,action=action,base=self.base,**kw))
        # 先开再关后到达的旧页面请求只能读缓存；已经发出的未知请求也不会因重新打开而再发。
        with patch.object(sd.threading,'Thread') as worker:
            call('auto',enabled=True)
            call('auto',enabled=False)
            self.assertIsNone(call('auto_read')['review'])
            worker.assert_not_called()
            call('auto',enabled=True)
            call('auto_read')
            app,pid,key,row=worker.call_args.kwargs['args']
            sd._update(app,pid,key,row['token'],'unknown')
            self.assertEqual(call('auto_read')['review']['state'],'unknown')
            self.assertEqual(worker.call_count,1)

    def test_match_requires_linked_receipt(self):
        # 使用本机实际回执表和裁片，替身只代替图像与文本模型。
        import studio_director as sd
        import json
        from unittest.mock import MagicMock,patch
        intent='把远处的墨点改成琥珀灯，宽度约为整幅画的十分之一。'
        self.write('redraw','glow',base=self.base,box=[5,9,77,90],value=intent)
        client=MagicMock()
        client.config={}
        client.models.return_value=dict(default_model='model',vision_models=['model'])
        data=io.BytesIO()
        Image.new('RGB',(72,81),'gold').save(data,'PNG')
        def make(client,model,args,sha):
            return data.getvalue(),dict(input_verified=True,reference=sha,prompt_sha256=sd._digest(args['prompt'].encode()))
        with patch('connected_text_model.Client',return_value=client),patch.object(sd.threading,'Thread') as worker, \
             patch.object(sd,'_render',side_effect=make):
            sd.dispatch(self.app,dict(action='paint',pid=self.pid,base=self.base,ticket='glow'))
            sd._worker(*worker.call_args.kwargs['args'])
            view=sd.dispatch(self.app,dict(action='watch',pid=self.pid,base=self.base))
            key=view['paints']['glow']['result']['version']
            version=self.go('inspect')['versions'][key]
            self.assertEqual(sd._verified_intent(self.app,self.pid,key,version),intent)
            for other in (dict(version,source_sha256='bad'),dict(version,ticket='source'),dict(version,prompt_sha256='bad')):
                self.assertIsNone(sd._verified_intent(self.app,self.pid,key,other))
            self.assertIsNone(sd._verified_intent(self.app,self.pid,self.base,version))
            review=dict(reading='远处灯',keep='留白',risk='对比',match='比要求小',observed_box=[200,250,300,650],
                ideas=[dict(title=str(i),why='明暗',box=[100,100,600,700],prompt='侧光'+str(i)) for i in range(3)])
            client.generate.return_value={'output':[{'content':[{'text':json.dumps(review)}]}],'codex_receipt':{'model':'model'}}
            sd.dispatch(self.app,dict(action='read',pid=self.pid,base=key))
            sd._worker(*worker.call_args.kwargs['args'])
            checked=sd.dispatch(self.app,dict(action='watch',pid=self.pid,base=key))['review']
            self.assertEqual(checked['result']['observed_box'],[30,25,45,65])
            self.assertIn(intent,client.generate.call_args.args[1]['input'])
            self.assertEqual(hashlib.sha256(client.generate.call_args.kwargs['image'].read_bytes()).hexdigest(),version['sha256'])

    def test_observation_is_not_an_edit(self):
        import studio_director as sd
        import json
        # 无原意时忽略模型擅自附带的结论。观察框越界只忽略该框，不切换重绘范围。
        data=dict(reading='风向',keep='留白',risk='浪尖',match='浪太窄',observed_box=[-20,0,400,700],
            ideas=[dict(title=str(i),why='明暗',box=[100,100,600,700],prompt='涂色'+str(i)) for i in range(3)])
        self.assertNotIn('match',sd._parse(json.dumps(data),(100,100)))
        out=sd._parse(json.dumps(data),(100,100),compare=True)
        self.assertNotIn('observed_box',out)
        self.assertEqual(out['match'],'浪太窄')
        self.assertEqual(out['ideas'][0]['box'],[10,10,60,70])


    def test_local_matte_preserves_filaments_and_recovers_plate(self):
        # 固定粗轮廓，只测试底色推断。丝间空隙、淡色笔触和高光需同时保留。
        from unittest.mock import patch
        area=[94,13,140,80]
        spec=dict(base=self.base,box=area,value='三缕细丝')
        draft=self.write('redraw','filaments',feather=0,**spec)
        self.write('handoff','fine-claim',ticket='filaments',tool='image_gen.imagegen',sha256=draft['sha256'])
        patchpic=Image.new('RGBA',(46,67),(18,28,45,255))
        pen=ImageDraw.Draw(patchpic)
        pen.rectangle((5,7,40,22),fill=(213,142,67,255))
        for x in (12,21,30):pen.line((x,22,x,58),fill=(61,48,43,255))
        after=self.capture(patchpic,'filaments')
        contour=Image.new('L',(150,100))
        ImageDraw.Draw(contour).rectangle((96,16,137,75),fill=255)
        use=dict(base=after['version'],box=area,scope='part',fine=True)
        with patch.object(studio_layers,'_predict',return_value=(contour,'测试轮廓')):
            matte=self.go('isolate',**use)
            self.assertIn('无底片精抠',matte['engine'])
            mask=Image.open(io.BytesIO(base64.b64decode(matte['cutout']))).getchannel('A')
            left,top=matte['box'][:2]
            def alpha(x):return mask.getpixel((94+x-left,53-top))
            for x in (12,21,30):self.assertTrue(0<alpha(x)<255)
            for x in (14,18,23,28):self.assertEqual(alpha(x),0)
            # 不能把估算预览的回执套到手工底片，也不能替用户换阈值后静默保存。
            with self.assertRaises(ValueError):
                self.write('separate','bad-target',sha256=matte['sha256'],target=self.base,**use)
            with self.assertRaises(ValueError):
                self.write('separate','bad-noise',sha256=matte['sha256'],matte_floor=72,**use)
            result=self.write('separate','filament-layer',sha256=matte['sha256'],**use)
            self.assertEqual(result['changed'],0)
            self.assertEqual(result['sha256'],after['sha256'])
            self.assertEqual(result['layers'][-2]['name'],'补底 · 估算')
            self.assertIsNone(result['plate'])
            layers=[dict(source=entry['id']) for entry in result['layers']]
            hidden=self.write('stack','no-filaments',base=result['version'],layers=layers[:-1])
            self.assertEqual(hidden['sha256'],self.go('inspect')['versions'][self.base]['sha256'])
            # 像素尺寸输入可能产生小数倍率，保存后原图层和未改区域保持不变。
            scaled=self.write('stack','scale-exact',base=result['version'],layers=layers[:-1]+[dict(layers[-1],scale=4300/mask.width)])
            self.assertAlmostEqual(scaled['layers'][-1]['scale']*mask.width/100,43)

    def test_local_matte_rejects_unsampleable_inputs(self):
        from genesis_studio import bounds,vector
        from unittest.mock import patch
        image=Image.new('RGBA',(55,49),'navy')
        args=(dict(sha256='unmixed'),{},bounds,vector)
        # 透明底没有可信的三通道背景。实心全选、纯色无差异时均不能虚构透明度。
        blank=Image.new('RGBA',image.size)
        with self.assertRaisesRegex(ValueError,'透明'):studio_layers._estimate_plate(blank,*args)
        for param in [True,-1,97,3.5,'a']:
            with self.subTest(param=param),self.assertRaises(ValueError):
                studio_layers._estimate_plate(image,{},dict(matte_floor=param),bounds,vector)
        for full in (True,False):
            selected=Image.new('L',image.size,255 if full else 0)
            if not full:ImageDraw.Draw(selected).rectangle((8,10,39,40),fill=255)
            with patch.object(studio_layers,'segment',return_value=(selected,'测试轮廓',None)):
                with self.assertRaisesRegex(ValueError,'背景不足' if full else '色差太小'):
                    studio_layers._estimate_plate(image,*args)

    def test_clean_plate_lift_roundtrip_and_hide(self):
        # 先实际归档一次局部回图，边缘带微弱暗场变化。原位可无损合成，移开后应恢复干净底片。
        spec=dict(base=self.base,box=[88,17,145,88],value='半透明的琉璃')
        draft=self.write('redraw','glass',feather=4,**spec)
        self.write('handoff','glass-claim',ticket='glass',tool='image_gen.imagegen',sha256=draft['sha256'])
        part=Image.new('RGBA',(57,71),(19,33,49,255))
        p=ImageDraw.Draw(part)
        p.ellipse((16,8,46,35),fill=(245,154,77,255))
        p.line((23,29,8,65),width=1,fill=(72,56,26,255))
        after=self.capture(part,'glass')
        use=dict(base=after['version'],target=self.base,fine=True)
        matte=self.go('isolate',**use)
        with Image.open(io.BytesIO(base64.b64decode(matte['cutout']))) as cut:
            self.assertTrue(any(0<a<255 for a in cut.getchannel('A').tobytes()))
        result=self.write('separate','object-glass',sha256=matte['sha256'],**use)
        self.assertEqual(result['changed'],0)
        self.assertEqual(result['sha256'],after['sha256'])
        layers=[dict(source=entry['id']) for entry in result['layers']]
        self.assertEqual(result['layers'][-2]['cover']['id'],layers[-1]['source'])
        base=result['version']
        parent=self.go('inspect')['versions'][self.base]['sha256']
        # 隐藏和直接删除都应让原位恢复到干净底片，再次显示恢复原图。
        hidden=self.write('stack','no-glass',base=base,layers=layers[:-1]+[dict(layers[-1],visible=False)])
        self.assertEqual(hidden['sha256'],parent)
        self.assertEqual(self.write('stack','drop-glass',base=base,layers=layers[:-1])['sha256'],parent)
        self.assertEqual(self.write('stack','reveal-glass',base=hidden['version'],layers=layers[:-1]+[dict(layers[-1],visible=True)])['sha256'],after['sha256'])

    def test_fine_matte_limits_and_plate_fingerprint(self):
        # 另一稿在框外还有无关内容。换底片不能沿用已看过的蒙版指纹。
        c=self.write('apply','mark-1',base=self.base,box=[100,10,140,44],rgb=[244,137,43])
        alt=self.write('apply','mark-2',base=self.base,box=[1,3,8,7],rgb=[244,137,43])
        opt=dict(base=c['version'],target=self.base,fine=True,box=[95,7,120,60])
        first=self.go('isolate',**opt)
        self.assertLessEqual(first['box'][2],120)
        mixed=dict(opt,target=alt['version'])
        other=self.go('isolate',**mixed)
        self.assertNotEqual(first['sha256'],other['sha256'])
        with self.assertRaises(ValueError):self.write('separate','foreign',sha256=first['sha256'],**mixed)
        for fields in (dict(target=c['version']),dict(target='no-file'),dict(fine=1),dict(matte_floor=True),
                       dict(matte_floor=97),dict(matte_floor=-1),dict(points='a'),dict(scope='full')):
            with self.subTest(fields=fields),self.assertRaises(ValueError):self.go('isolate',**dict(opt,**fields))
        combo=self.write('separate','fine-ok',sha256=first['sha256'],**opt)
        self.assertNotIn('cover',combo['layers'][-2])
        self.assertEqual(combo['changed'],0)
        self.assertEqual(studio_layers._paint_extent({},dict(base='x',target='y',strokes=[1]),[0,0,1,2]),None)

    def test_plate_rejects_unaligned_or_empty(self):
        from genesis_studio import bounds,vector
        image=Image.new('RGBA',(48,48),'navy')
        for plate in (Image.new('RGBA',image.size,'white'),Image.new('RGBA',image.size,(255,255,255,0)),image):
            with self.assertRaises(ValueError):studio_layers._plate_mask(image,plate,{}, {},{},bounds,vector)

    def test_split_rounding_across_channels(self):
        import numpy as np
        from genesis_studio import bounds,vector
        # 同时覆盖亮底深色、暗底高光和 8 位极值，核对量化不会把补底染色。
        rng=np.random.default_rng(8021)
        a=rng.integers(0,256,(160,200,3),dtype='uint8')
        c=a.copy()
        c[0:80]=rng.integers(0,256,(80,200,3),dtype='uint8')
        c[0,:64]=0
        c[1,:64]=255
        pic,bg=[Image.fromarray(data).convert('RGBA') for data in (c,a)]
        mask,_,_=studio_layers._plate_mask(pic,bg,dict(sha256='p'),dict(sha256='b'),dict(matte_floor=0),bounds,vector)
        fg,box,back=studio_layers._unmix(pic,bg,mask)
        self.assertEqual(back.tobytes(),bg.crop(box).tobytes())
        self.assertEqual(Image.alpha_composite(back,fg).tobytes(),pic.crop(box).tobytes())

    def test_studio_reconnect_preserves_ticket(self):
        import studio_director as sd
        from connected_text_model import rpc_failure
        from unittest.mock import MagicMock,patch
        import uuid
        # 两段独立连接。定位已完成后若图像连接的只读检查超时，不可重复定位，也不可二次派发。
        args=dict(pid=self.pid,base=self.base,action='locate',ticket=str(uuid.uuid4()),intent='把圆点换成月亮',feather=5)
        eye,first,good=MagicMock(),MagicMock(),MagicMock()
        for c in (eye,first,good):
            c.config={};c.sent=False
            c.models.return_value=dict(default_model='test',vision_models=['test'])
        first.models.side_effect=rpc_failure('account/read',{'message':'workspace routing discovery timed out'},False)
        eye.generate.return_value={'output':[{'content':[{'text':'{"box":[100,100,600,850]}'}]}]}
        data=io.BytesIO()
        Image.new('RGB',(75,75),'orange').save(data,'PNG')
        with patch('connected_text_model.Client',side_effect=[eye,first,good]) as clients,patch.object(sd.threading,'Thread') as worker, \
             patch.object(sd,'_render',return_value=(data.getvalue(),{})) as painter,patch('local_http_proxy.refresh_model_routes') as refresh, \
             patch.object(sd,'_claim',wraps=sd._claim) as claim,patch.object(sd,'_update',wraps=sd._update) as updates:
            sd.dispatch(self.app,args)
            sd._worker(*worker.call_args.kwargs['args'])
            job=sd.dispatch(self.app,args)['paints'][args['ticket']]
            self.assertEqual(job['state'],'done')
            self.assertEqual(job['result']['outside'],0)
            self.assertIn('reconnecting',[c.args[4] for c in updates.call_args_list])
            self.assertEqual(clients.call_count,3)
            for operation in (refresh,claim,painter,eye.generate,worker,first.close,good.close):operation.assert_called_once()

    def test_studio_unsubmitted_text_visible_on_reopen(self):
        import studio_director as sd
        from unittest.mock import MagicMock,patch
        import uuid
        args=dict(pid=self.pid,base=self.base,action='locate',ticket=str(uuid.uuid4()),intent='只改塔影',feather=3)
        def watch():
            return sd.dispatch(self.app,dict(pid=self.pid,base=self.base,action='watch'))['paints'][args['ticket']]
        c=MagicMock();c.config={};c.sent=False;c.models.side_effect=OSError()
        with patch('connected_text_model.Client',return_value=c),patch.object(sd.threading,'Thread') as worker:
            sd.dispatch(self.app,args)
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertEqual(watch()['retry_locate'],dict(intent=args['intent'],feather=3))
            # 只读刷新不会派发，原编号也不能偷换需求。用户恢复一次后，多次到达仍是同一任务。
            with self.assertRaises(ValueError):sd.dispatch(self.app,dict(args,intent='不同请求'))
            worker.assert_called_once()
            sd.dispatch(self.app,args)
            sd.dispatch(self.app,args)
            self.assertNotIn('retry_locate',watch())
            self.assertEqual(worker.call_count,2)
            c.models.side_effect=None
            c.models.return_value=dict(default_model='test',vision_models=['test'])
            c.sent=True;c.generate.side_effect=OSError()
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertEqual(watch()['state'],'unknown')
            self.assertNotIn('retry_locate',watch())
            sd.dispatch(self.app,args)
            self.assertEqual(worker.call_count,2)

    def test_smart_draft_recovers_without_relocating(self):
        from unittest.mock import MagicMock,patch
        import uuid
        import studio_director as sd
        # 自动定位已收妥，图像连接尚未建立。这一阶段只允许原票号继续绘图。
        t=str(uuid.uuid4())
        def request(action,**kw):
            return sd.dispatch(self.app,dict(pid=self.pid,base=self.base,action=action,**kw))
        eye,offline,ok=MagicMock(),MagicMock(),MagicMock()
        for client in (eye,offline,ok):
            client.config={};client.sent=False
            client.models.return_value=dict(default_model='test',vision_models=['test'])
        eye.generate.return_value={'output':[{'content':[{'text':'{"box":[100,100,600,850]}'}]}]}
        offline.models.side_effect=OSError()
        data=io.BytesIO()
        Image.new('RGB',(75,75),'orange').save(data,'PNG')
        with patch('connected_text_model.Client',side_effect=[eye,offline,ok]),patch.object(sd.threading,'Thread') as worker, \
             patch.object(sd,'_render',return_value=(data.getvalue(),{})) as draw:
            args=dict(ticket=t,intent='一盏灯',feather=7)
            request('locate',**args)
            sd._worker(*worker.call_args.kwargs['args'])
            card=request('watch')['paints'][t]
            self.assertEqual((card['draft_intent'],card['located_feather']),('一盏灯',7))
            self.assertNotIn('retry_locate',card)
            request('locate',**args)
            worker.assert_called_once()
            request('paint',ticket=t)
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertEqual(request('watch')['paints'][t]['state'],'done')
            self.assertEqual(worker.call_count,2)
            draw.assert_called_once()
            eye.generate.assert_called_once()

    def test_pair_opt_in_and_real_regions(self):
        import json
        import studio_director as sd
        from unittest.mock import MagicMock,patch
        def call(op,base=None,**extra):
            return sd.dispatch(self.app,dict(pid=self.pid,base=base or self.base,action=op,**extra))
        # 只在本项目明确选择后才取出同一张票的裁片。当前全图、编辑前的区域和最终贴回结果顺序固定。
        self.assertFalse(call('watch')['paired'])
        with self.assertRaises(ValueError):call('paired',enabled='yes')
        self.assertTrue(call('paired',enabled=True)['paired'])
        self.assertTrue(call('auto',enabled=True)['paired'])
        self.assertTrue(call('paired',enabled=True)['auto'])
        self.write('redraw','fine',base=self.base,box=[8,9,78,89],value='改变灯罩',feather=6)
        client=MagicMock()
        client.sent=False;client.config={}
        client.models.return_value=dict(default_model='m',vision_models=['m'])
        def make(client,model,args,sha):
            data=io.BytesIO()
            Image.new('RGB',(70,80),'gold').save(data,'PNG')
            return data.getvalue(),dict(input_verified=True,reference=sha,prompt_sha256=sd._digest(args['prompt'].encode()))
        seen=[]
        def analyse(model,payload,image):
            self.assertEqual(len(image),3)
            self.assertIn('第三张',payload['instructions'])
            seen.extend(image)
            with Image.open(image[0]) as full,Image.open(image[1]) as before,Image.open(image[2]) as after:
                self.assertEqual(before.size,after.size)
                self.assertEqual(before.size,(70,80))
                self.assertEqual(after.convert('RGBA').tobytes(),full.convert('RGBA').crop((8,9,78,89)).tobytes())
                self.assertNotEqual(before.convert('RGBA').tobytes(),after.convert('RGBA').tobytes())
            ideas=[dict(title=str(i),why='位置',box=[100,100,500,500],prompt='灯影'+str(i)) for i in range(3)]
            reply=dict(reading='光',keep='远山',risk='过亮',match='可见',change='灯罩变亮，层次减少',prefer='上版',ideas=ideas)
            return {'output':[{'content':[{'text':json.dumps(reply)}]}],'codex_receipt':{'model':'m'}}
        client.generate.side_effect=analyse
        with patch('connected_text_model.Client',return_value=client),patch.object(sd.threading,'Thread') as worker,patch.object(sd,'_render',side_effect=make):
            call('paint',ticket='fine')
            sd._worker(*worker.call_args.kwargs['args'])
            key=call('watch')['paints']['fine']['result']['version']
            call('auto_read',key)
            sd._worker(*worker.call_args.kwargs['args'])
            result=call('watch',key)['review']
            self.assertEqual(result['state'],'done',result)
            self.assertEqual(result['result']['prefer'],'上版')
            self.assertIn('变亮',result['result']['change'])
            self.assertFalse(seen[2].exists())
            self.assertTrue(seen[0].exists() and seen[1].exists())
            v=self.go('inspect')['versions'][key]
            with self.app.connection() as db:
                stored=sd._record(db,self.pid,'read/'+v['sha256'])
            self.assertEqual(stored['review_images'][:2],[v['sha256'],v['references'][0]['sha256']])
            self.assertEqual(len(stored['review_images']),3)
            call('paired',key,enabled=False)
            self.assertEqual(call('auto_read',key)['review']['state'],'done')
            client.generate.assert_called_once()

    def test_pair_excludes_invalid_source_and_single_image_verdict(self):
        import json
        import studio_director as sd
        ideas=[dict(title=str(i),why='深度',box=[100,100,500,500],prompt='候选'+str(i)) for i in range(3)]
        text=json.dumps(dict(reading='光',keep='色',risk='亮',change='臆测',prefer='本版',ideas=ideas))
        self.assertNotIn('prefer',sd._parse(text,[100,100],compare=True))
        self.assertNotIn('change',sd._parse(text,[100,100],paired=True))
        # 伪造的局部与指纹错误时不能发送，也不能猜测其他路径。
        path=Path('not-transmitted')
        image=Image.new('RGBA',(50,50),'#999')
        for card in (None,{},dict(file='missing-test.png',sha256='bad',box=[0,0,50,50])):
            with sd._review_sources(self.app,self.pid,path,image,card) as (sources,proof):
                self.assertEqual(sources,path)
                self.assertFalse(proof)

    def test_pair_setting_revoked_while_connecting(self):
        import studio_director as sd
        from unittest.mock import MagicMock,patch
        def call(action,**kw):
            return sd.dispatch(self.app,dict(pid=self.pid,base=self.base,action=action,**kw))
        # 模拟用户在另一个标签页取消对照；旧的看图任务只能收到当前画面。
        host=MagicMock();host.sent=False;host.config={}
        host.models.return_value=dict(default_model='m',vision_models=['m'])
        host.generate.side_effect=OSError()
        with patch('connected_text_model.Client',return_value=host),patch.object(sd.threading,'Thread') as worker, \
             patch.object(sd,'_verified_intent',return_value=None) as intent:
            call('paired',enabled=True)
            call('read')
            call('paired',enabled=False)
            sd._worker(*worker.call_args.kwargs['args'])
            self.assertIsNone(intent.call_args.kwargs['pair'])
            host.generate.assert_called_once()
            self.assertIsInstance(host.generate.call_args.kwargs['image'],Path)
