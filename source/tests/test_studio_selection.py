"""多图审片以真实版本和原件校验为准，离线替代视觉回复，禁止测试派发。"""
import json
import base64
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image
from api_plugin import initialize
from configured_mcp import _app
from production_host_bridge import ProductionBridge
import studio_selection as selection
import studio_director as sd
import genesis_studio as studio


def sample():
    return dict(comparison='正侧面与俯拍的空间结构不同',frames=[
        dict(index=i,verdict=vote,composition='证据',reason='取舍',
             discovery=dict(box=[100,100,400,500],detail='逆光透过裂口'))
        for i,vote in enumerate(['keep','pass_over','explore'],1)],
        ideas=[dict(title='灯的内部',why='打破街景',prompt='纸面上的光')])

class Selection(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bridge=ProductionBridge(Path(folder.name))
        self.addCleanup(bridge.close)
        self.app=_app(bridge)
        initialize(self.app)
        self.pid=bridge.plugin_workflow('studio',requirement='站台',
            studio=dict(op='open',title='试映',request_id='winter'))['project_id']
        self.ids=[]
        for color in ('blue','orange','green'):
            self.app.store.add_images(self.pid,[Image.new('RGB',(200,100),color)])
            item=self.app.store.get(self.pid)['attachments'][-1]
            self.ids.append(sd._write(self.app,self.pid,'record',source='input:'+item['id'])['current'])
        self.args=dict(action='screen',base=self.ids[-1],pid=self.pid,versions=self.ids,rejected=[],intent='灯与雪')
        self.client=MagicMock()
        self.client.sent=False
        self.response=sample()
        def generate(model,payload,image):
            self.assertEqual(len(image),3)
            self.paths=list(image)
            self.assertEqual([sd._digest(p.read_bytes()) for p in image],self.hashes)
            self.assertEqual(set(payload['input']),{'intent','count','rejected'})
            return dict(output=[dict(content=[dict(text=json.dumps(self.response))])],codex_receipt={'fixture':True})
        self.client.generate.side_effect=generate
        self.hashes=[v['sha256'] for v in sd._studio(self.app,self.pid,'inspect')['versions'].values()]
        for p in (patch.object(sd,'_connect_studio',return_value=(self.client,dict(default_model='fixture'))),
                  patch.object(sd.threading,'Thread',side_effect=lambda target,args,**kw:MagicMock(start=lambda:target(*args)))):
            p.start()
            self.addCleanup(p.stop)

    def show(self,**updates):
        job=sd.dispatch(self.app,dict(self.args,**updates))
        return sd.dispatch(self.app,dict(pid=self.pid,base=self.ids[-1],action='screen_watch',group=job['source']))

    def pattern(self):
        return dict(axis='light',kind='habit',title='亮边总在指路',effect='预告了结局',test='暗处能否看清动作',
                    samples=[dict(index=i,detail='描亮的门框') for i in [1,2]],
                    exceptions=[dict(index=3,detail='阴天散射光')])

    def test_pattern_reference_survives_bad_entry(self):
        p=self.pattern()
        self.response['patterns']=[dict(p,axis='invented'),p]
        self.response['ideas'][0]['probe']=2
        self.response['ideas'].append(dict(title='自由稿',prompt='自由构图',why='试试',probe=1))
        row=self.show()
        a,b=row['result']['ideas']
        self.assertEqual(a['probe']['exceptions'][0]['id'],self.ids[2])
        self.assertNotIn('probe',b)
        key=sd._write(self.app,self.pid,'adopt',group=row['source'],proposal=a['proposal'])['idea']
        idea=sd._studio(self.app,self.pid,'inspect')['ideas'][key]
        self.assertEqual(idea['direction'],a['prompt'])
        self.assertEqual(idea['review']['probe'],a['probe'])

    def test_invalid_evidence_does_not_block_art(self):
        p=self.pattern()
        self.response['patterns']=[dict(p,exceptions=p['samples']),dict(p,samples=p['samples'][:1]),
            dict(p,samples=p['samples']+[dict(index=True,detail='假下标')]),dict(p,kind='ban')]
        self.response['ideas'][0]['probe']=True
        result=self.show()['result']
        self.assertEqual(result['patterns'],[])
        self.assertNotIn('probe',result['ideas'][0])

    def test_blind_comparison_never_infers_success(self):
        import genesis_native as native
        self.response['patterns']=[self.pattern()]
        row=self.show()
        p=row['result']['patterns'][0]
        state=sd._studio(self.app,self.pid,'inspect')
        # 回放夹具只验证对照名单和判断隔离，不能把例外当成成功或人工定稿。
        origin=dict(direction='原稿',parents=self.ids[:2],review=dict(intent=row['intent'],probe=p,rejected=[]))
        state['ideas']={'take':origin}
        state['versions'][self.ids[2]]['idea']='take'
        plan=native.blind_comparison(state['versions'],self.ids[2],origin)
        self.assertEqual(plan,dict(intent=row['intent'],versions=self.ids,rejected=[],omitted=[]))
        read=selection._readback(row,state)[0]
        self.assertEqual(read['matches'],[dict(index=0,role='exception')])
        self.assertFalse(read['prompt_matches_proposal'])
        row['result']['patterns']=[]
        self.assertEqual(selection._readback(row,state)[0]['matches'],[])
        state['versions'][self.ids[0]]['sha256']='changed'
        self.assertEqual(selection._readback(row,state),[])

    def test_compare_all_frames_only_once(self):
        original=sd._studio(self.app,self.pid,'inspect')
        self.response['frames'].reverse()
        saved=self.show()
        self.assertEqual(saved['state'],'done')
        self.assertEqual(saved['result']['decision'],'keep')
        self.assertEqual(saved['result']['frames'][0]['discovery']['box'],[20,10,80,50])
        self.assertEqual(saved,self.show(versions=self.ids[::-1]))
        self.client.generate.assert_called_once()
        self.assertFalse(any(p.exists() for p in self.paths))
        self.assertNotIn('receipt',saved)
        self.assertNotIn('token',saved)
        self.assertEqual(original,sd._studio(self.app,self.pid,'inspect'))

    def test_all_rejected_overrides_keep_and_does_not_teach(self):
        saved=self.show(rejected=self.ids)
        self.assertEqual(saved['result']['decision'],'rethink')
        self.assertTrue(all(x['verdict']=='pass_over' for x in saved['result']['frames']))
        self.assertEqual(sd._studio(self.app,self.pid,'recall')['choices'],{})
        self.assertEqual(self.show()['result']['decision'],'keep')
        self.assertEqual(self.client.generate.call_count,2)

    def moves(self):
        # 复核动作不能代替原件上的取舍，也不能借意外发现处扩大修改范围。
        for frame,action in zip(self.response['frames'],('stop','rethink','repair')):
            frame['move']=dict(action=action,protect='保留轮廓',test='缩小后看受力',prompt='修好旧缝',box=[200,300,600,800])

    def test_traces_next_action_without_replacing_visual_review(self):
        self.moves()
        row=self.show()
        for key,action in zip(self.ids,('stop','rethink','repair')):
            step=sd._studio(self.app,self.pid,'next',base=key)
            move=step['review_move']
            self.assertEqual((move['action'],move['group']),(action,row['source']))
            self.assertEqual(step['steps'][0]['action'],'preview')
            self.assertFalse(step['human_confirmed'] or step['dispatched'])
            if action!='repair':
                self.assertNotIn('box',move)
                self.assertNotIn('prompt',move)
        self.assertEqual(move['box'],[40,30,120,80])
        self.assertNotIn('review_move',sd._studio(self.app,self.pid,'next'))
        self.client.generate.assert_called_once()
        self.show(rejected=self.ids)
        for key in self.ids:
            self.assertNotIn('review_move',sd._studio(self.app,self.pid,'next',base=key))

    def test_never_guess_a_repair_or_overrule_veto(self):
        self.moves()
        a,b,c=self.response['frames']
        a['move']['action']='inspect'
        b['move']['action']='stop'
        c['move']['box']=[0,0,1000,1000]
        frames=self.show()['result']['frames']
        self.assertEqual(frames[0]['move']['action'],'inspect')
        self.assertNotIn('prompt',frames[0]['move'])
        self.assertNotIn('move',frames[1])
        self.assertNotIn('move',frames[2])
        self.assertIn('discovery',frames[2])
        self.assertNotIn('review_move',sd._studio(self.app,self.pid,'next',base=self.ids[2]))

    def test_repair_follows_exact_group_and_box_after_return(self):
        self.moves()
        group=self.show()['source']
        base=self.ids[-1]
        args=dict(group=group,base=base,value='另用粗线修这一针',box=[40,30,120,80],feather=0)
        for change in (dict(base=self.ids[0]),dict(group='wrong'),dict(box=[39,30,120,80]),
                       dict(regions=[[40,30,90,65],[80,50,120,80]])):
            with self.assertRaises(ValueError):
                sd._write(self.app,self.pid,'redraw',**dict(args,**change))
        row=sd._write(self.app,self.pid,'redraw',**args)
        ticket=row['request_id']
        draw,_=sd._claim(self.app,self.pid,ticket,base)
        self.assertTrue(draw['prompt'].endswith(args['value']))
        self.assertNotIn('缩小后看受力',draw['prompt'])
        # 离线夹具模拟迟到的回图，新一轮取舍不应覆盖已送出的复核依据。
        self.show(intent='另一轮',rejected=self.ids)
        data=io.BytesIO()
        Image.new('RGB',(80,50),'red').save(data,format='PNG')
        v=sd._capture(self.app,self.pid,ticket,data.getvalue())['version']
        step=sd._studio(self.app,self.pid,'next',base=v)
        self.assertEqual(step['review_target'],dict(group=group,base=base,box=args['box'],
            protect='保留轮廓',test='缩小后看受力',rewritten=True))
        self.assertNotIn('review_move',step)
        self.assertFalse(step['human_confirmed'])

    def test_three_detail_views_are_readonly_and_do_not_expand_redraw(self):
        before=sd._studio(self.app,self.pid,'inspect')
        boxes=[[6,5,40,38],[40,30,120,80],[50,45,150,85]]
        shot=sd._studio(self.app,self.pid,'audition',versions=self.ids,regions=boxes,size=[100,80])
        self.assertEqual([f['box'] for f in shot['frames']],boxes)
        self.assertEqual([f['sha256'] for f in shot['frames']],self.hashes)
        with self.assertRaises(ValueError):
            sd._studio(self.app,self.pid,'audition',versions=self.ids,regions=boxes[:2])
        with self.assertRaises(ValueError):
            sd._write(self.app,self.pid,'redraw',base=self.ids[0],box=[6,5,150,85],regions=boxes,value='缝补')
        self.assertEqual(sd._studio(self.app,self.pid,'inspect'),before)

    def test_adopt_carries_judgment_without_drawing_or_teaching(self):
        review=self.show(rejected=self.ids)
        group=review['source']
        read=sd._studio(self.app,self.pid,'proposals',base=self.ids[0],group=group)
        self.assertEqual(read['result'],review['result'])
        args=dict(group=group,proposal=read['result']['ideas'][0]['proposal'])
        change=sd._write(self.app,self.pid,'adopt',**args)
        key=change['idea']
        self.assertEqual(change['created'],[key])
        self.assertFalse(change['dispatched'])
        again=sd._write(self.app,self.pid,'adopt',**args)
        self.assertEqual((again['created'],again['idea'],again['revision']),([],key,change['revision']))
        state=sd._studio(self.app,self.pid,'inspect')
        self.assertEqual(state['tickets'],{})
        self.assertFalse(state['ideas'][key]['chosen'])
        self.assertEqual(state['taste_count'],0)
        draft=sd._studio(self.app,self.pid,'next',idea=key)['drafts'][0]
        self.assertEqual(draft['parents'],self.ids)
        self.assertEqual(draft['review'],dict(args,why='打破街景',intent='灯与雪',rejected=self.ids))
        self.assertEqual(draft['action'],'consider')
        self.client.generate.assert_called_once()

    def test_adopt_checks_receipt_source_and_parameters(self):
        first=self.show()
        second=self.show(intent='完全不同的主题')
        token=first['result']['ideas'][0]['proposal']
        args=dict(group=first['source'],proposal=token)
        # 同名同文也不能挪用另一场审片的提案，浏览器不能代写判断。
        for extra in (dict(proposal='bad'),dict(group=second['source']),dict(direction='替换')):
            with self.assertRaises(ValueError):
                sd._write(self.app,self.pid,'adopt',**dict(args,**extra))
        v=sd._studio(self.app,self.pid,'inspect')['versions'][self.ids[0]]
        self.app.store.file(self.pid,v['file']).write_bytes(b'corrupt')
        with self.assertRaises(ValueError):sd._write(self.app,self.pid,'adopt',**args)
        self.assertEqual(sd._studio(self.app,self.pid,'inspect')['ideas'],{})

    def test_return_distinguishes_rewritten_prompt_and_original(self):
        row=self.show()
        idea=row['result']['ideas'][0]
        saved=sd._write(self.app,self.pid,'adopt',group=row['source'],proposal=idea['proposal'])
        key=saved['idea']
        for i,prompt in enumerate([idea['prompt'],'换一个角度画']):
            # 本地合成回执只验证关联和来源，不用模拟画面作审美判断。
            req=f'return-{i}'
            rev=sd._studio(self.app,self.pid,'inspect')['revision']
            stage=studio.execute(self.app,self.pid,prompt,dict(op='stage',expected_revision=rev,
                request_id=req,idea=key,label='构图',mode='direct',tool='image_gen.imagegen'))
            self.assertEqual(stage['tool_arguments'],dict(prompt=prompt,transparent_background=False))
            if i==0:
                self.assertEqual(sd._studio(self.app,self.pid,'next',idea=key)['drafts'][0]['action'],'check_receipts')
            data=io.BytesIO()
            Image.new('RGB',(160+i,90),'olive').save(data,format='PNG')
            digest=sd._digest(data.getvalue())
            sd._studio(self.app,self.pid,'receive',request_id=req,offset=0,final=True,sha256=digest,
                       data=base64.b64encode(data.getvalue()).decode())
            version=sd._write(self.app,self.pid,'capture',ticket=req,sha256=digest)['version']
            result=sd._studio(self.app,self.pid,'next',base=version)
            self.assertNotIn('drafts',result)
            step=result['steps'][0]
            self.assertEqual(step['review']['proposal'],idea['proposal'])
            self.assertEqual(step['prompt_matches_proposal'],i==0)
            self.assertEqual(step['action'],'preview')
        self.client.generate.assert_called_once()

    def test_missing_or_duplicate_omits_entire_verdict(self):
        self.response['frames'][2]['index']=1
        result=self.show()
        self.assertIn('编号',result['message'])
        self.assertNotIn('result',result)
        self.assertEqual(self.show()['state'],'invalid')
        self.client.generate.assert_called_once()

    def test_unknown_never_replays(self):
        self.client.sent=True
        self.client.generate.side_effect=TimeoutError()
        self.assertEqual(self.show()['state'],'unknown')
        self.assertEqual(self.show()['state'],'unknown')
        self.client.generate.assert_called_once()

    def test_inputs_and_attachment_tamper(self):
        for extra in (dict(versions=self.ids[:1]),dict(versions=self.ids+['other']),
                      dict(versions=self.ids*2),dict(rejected=['other']),dict(path='test'),dict(intent='')):
            with self.assertRaises(ValueError):self.show(**extra)
        v=sd._studio(self.app,self.pid,'inspect')['versions'][self.ids[0]]
        self.app.store.file(self.pid,v['file']).write_bytes(b'corrupt')
        self.assertEqual(self.show()['state'],'not_sent')
        self.client.generate.assert_not_called()

    def test_only_final_unambiguous_object(self):
        sources=[dict(rejected=False,size=[400,100]) for _ in self.ids]
        text=json.dumps(self.response)
        self.assertEqual(selection.parse('正在对照\n```json\n'+text+'\n```',sources,sd._rect)['decision'],'keep')
        with self.assertRaises(ValueError):selection.parse(text+'\n'+text,sources,sd._rect)

    def test_fresh_and_unrelated_record_do_not_dispatch(self):
        # 打开空白试映页和查询无关编号都只读，不连接视觉服务。
        query=dict(pid=self.pid,base=self.ids[-1],action='screen_watch',group='')
        self.assertEqual(sd.dispatch(self.app,query),{})
        self.show()
        self.assertEqual(sd.dispatch(self.app,dict(query,group='other')),{})
        self.client.generate.assert_called_once()

    def test_director_can_discard_every_candidate_without_author_veto(self):
        for f in self.response['frames']:f['verdict']='pass_over'
        saved=self.show()['result']
        self.assertEqual(saved['decision'],'rethink')
        self.assertEqual(saved['ideas'][0]['title'],'灯的内部')
        self.assertFalse(any(x['rejected'] for x in saved['frames']))

    def test_rethink_retains_evidence_but_requires_a_usable_route(self):
        # 全部无效的空方案不能让任务变成已完成，重开不重复派发。
        self.response['ideas']=[None,dict(title='换景',why='空',prompt='   ')]
        saved=self.show(rejected=self.ids)
        self.assertEqual(saved['state'],'incomplete')
        self.assertEqual(saved['result']['decision'],'rethink')
        self.assertEqual(saved['result']['frames'][0]['discovery']['detail'],'逆光透过裂口')
        self.assertEqual(self.show(rejected=self.ids),saved)
        self.client.generate.assert_called_once()
        self.assertEqual(self.show()['state'],'done')

    def test_formatting_alone_is_not_a_second_route(self):
        idea=self.response['ideas'][0]
        idea['prompt']='WIDE  从灯内看雪'
        self.response['ideas'].append(dict(idea,prompt='wide\n从灯内看雪'))
        routes=self.show()['result']['ideas']
        self.assertEqual(len(routes),1)
        self.assertRegex(routes[0].pop('proposal'),r'^[0-9a-f]{64}$')
        self.assertEqual(routes,[idea])

    def test_pair_evidence_binds_actual_inputs_and_preserves_veto(self):
        # 模型给出倒序下标和重复观察，只展示一对，不能借此复活否决稿。
        samples=[dict(index=i,box=[100,200,800,700],detail='亮边') for i in (3,1)]
        pair=dict(kind='habit',title='相同亮边',effect='材质难分',experiment='用面代替轮廓',samples=samples)
        self.response['pairs']=[pair,dict(pair,samples=samples[::-1])]
        result=self.show(rejected=[self.ids[0]])['result']
        self.assertEqual(len(result['pairs']),1)
        a,b=result['pairs'][0]['samples']
        self.assertEqual([a['id'],b['id']],[self.ids[2],self.ids[0]])
        self.assertEqual(a['sha256'],self.hashes[2])
        self.assertEqual(b['box'],[20,20,160,70])
        self.assertEqual(result['frames'][0]['verdict'],'pass_over')

    def test_unbound_pair_is_not_evidence(self):
        a=dict(index=1,box=[100,200,800,700],detail='逆光')
        pair=dict(kind='motif',title='窗',effect='光的走向',experiment='换方向')
        self.response['pairs']=[dict(pair,samples=[a,b]) for b in (
            a,None,dict(a,index=True),dict(a,index=4),dict(a,index=2,box=[100,200,800,1100]),
            dict(a,index=2,detail=''))]
        result=self.show()['result']
        self.assertEqual(result['pairs'],[])
        self.assertEqual(result['decision'],'keep')
