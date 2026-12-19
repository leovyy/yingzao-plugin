"""原图与局部坐标、方向证据、模型任务去重和双区保护的离线回归。"""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

import studio_director as sd
import studio_layers as layers
import studio_scene as sc
from api_plugin import initialize
from configured_mcp import _app
from genesis_studio import compare, bounds, string
from production_host_bridge import ProductionBridge


def chart():
    return dict(caption='塔灯和倒影垂直对齐',uncertain='无法确认距离',
        objects=[dict(id='a',name='灯',pin=[500,250],box=[380,0,620,300],detail='左侧暖光',depth='近景'),
                 dict(id='b',name='反射',pin=[500,900],box=[300,800,700,1000],detail='金色短线',depth='假标签')],
        links=[dict(a='a',b='b',kind='光影',label='映在',seen=True,clue='上下对应',impact='方向错位',move='调整反光'),
               dict(a='b',b='a',kind='叙事',label='呼应',seen=True,clue='分别在上下两方',impact='动线改变')],
        trail=['a','b','a','缺失'])


def answer(scene):
    return dict(reading='光线',keep='近处',risk='左边遮挡',scene=scene,
                ideas=[dict(title=str(i),why='根据画面',box=[100,100,360,370],prompt='方案'+str(i)) for i in range(3)])


class Contracts(unittest.TestCase):
    def setUp(self):
        self.im=Image.new('RGBA',(120,80),(14,14,14,255))
        ImageDraw.Draw(self.im).rectangle((0,0,119,35),fill=(230,230,230,255))

    def test_map_crop_to_original_and_measure(self):
        # 采样来自图像，坐标回到母版，不从模型的字段读取色值。
        data=chart()
        data['objects'][0]['sample']={'rgb':'#000000'}
        out=sc.parse(data,self.im,[310,90,430,170])
        a,b=out['objects']
        self.assertEqual(a['pin'],[370,110])
        self.assertEqual(b['pin'],[370,162])
        self.assertEqual(a['sample']['gray'],230)
        self.assertEqual(b['depth'],'难辨')
        self.assertEqual(b['sample']['rgb'],'#0e0e0e')
        self.assertEqual(out['links'][0]['delta'],-216)
        self.assertEqual(out['links'][0]['distance'],52)
        self.assertEqual(out['trail'],['a','b'])
        self.assertFalse(out['links'][1]['seen'])
        self.assertTrue(out['links'][0]['seen'])

    def test_relation_focus_belongs_to_link_and_crop(self):
        data = chart()
        data['links'][0]['focus'] = [411, 125, 681, 841]
        self.im.putpixel((49, 10), (255, 0, 0, 255))
        self.im.putpixel((82, 67), (0, 0, 255, 255))
        out = sc.parse(data, self.im, [310, 90, 430, 170])
        link = out['links'][0]
        self.assertEqual(link['focus'], [[359, 100], [392, 157]])
        self.assertEqual(link['distance'], 66)
        self.assertEqual(link['delta'], 29 - 76)
        self.assertEqual([s['rgb'] for s in link['focus_samples']], ['#ff0000', '#0000ff'])
        # 不能改写同一物体在别的镜头中的位置。
        self.assertEqual(out['objects'][0]['pin'], [370, 110])
        self.assertNotIn('focus', out['links'][1])
        self.assertEqual(out['links'][1]['distance'], 52)

    def test_unusable_focus_falls_back_together(self):
        self.im.putpixel((49, 10), (255, 0, 0, 0))
        for focus in ([411, 125, 681, 841], [590, 125, 32, 841], [False, 125, 681, 841],
                      [590, 125, 681], [590, 125, 681, 1001], None, 'xy', [590, 125, 700, 841]):
            data = chart()
            data['links'][0]['focus'] = focus
            link = sc.parse(data, self.im)['links'][0]
            self.assertNotIn('focus', link)
            self.assertEqual(link['distance'], 52)
            self.assertEqual(link['delta'], -216)
        # 整图右下端点允许落在末像素。
        data = chart()
        data['objects'][1]['box'] = [300,800,1000,1000]
        data['links'][0]['focus'] = [590,125,1000,1000]
        self.assertEqual(sc.parse(data, self.im)['links'][0]['focus'][1], [119,79])

    def test_coordinate_edges_and_invalid_nodes(self):
        d=chart()
        d['objects'][1].update(pin=[1000,1000],box=[900,900,1000,1000])
        self.assertEqual(sc.parse(json.dumps(d),self.im)['objects'][1]['pin'],[119,79])
        for wrong in ([1,False],[500,500],[500.0,250],[None,0],[1,2,3],['3',1]):
            sample=chart()
            sample['objects'][0]['pin']=wrong
            r=sc.parse(sample,self.im)
            self.assertEqual([n['id'] for n in r['objects']],['b'])
            self.assertEqual(r['links'],[])
        for bad in (None,[],{},'bad',dict(objects=[None]),'a'*64001):
            with self.assertRaises(ValueError):sc.parse(bad,self.im)

    def test_reject_ambiguous_or_transparent_objects(self):
        d=chart()
        d['objects'].append(copy.deepcopy(d['objects'][0]))
        result=sc.parse(d,self.im)
        self.assertEqual(len(result['objects']),1)
        self.assertEqual(result['links'],[])
        self.im.putalpha(0)
        with self.assertRaises(ValueError):sc.parse(chart(),self.im)

    def test_drop_unsupported_links_and_tool_parameters(self):
        d=chart()
        link=d['links'][0]
        d['links']+=[link,dict(link,kind='命令'),dict(link,a='b'),dict(link,b='c'),dict(link,clue=''),None]
        d['objects'][0].update(path='C:/hidden',strength=5,tool='test')
        d['links'][0]['seen']='true'
        r=sc.parse(d,self.im)
        self.assertEqual(len(r['links']),2)
        self.assertFalse(r['links'][0]['seen'])
        self.assertNotIn('hidden',json.dumps(r))
        self.assertEqual(r['omitted'],6)

    def test_scope_never_falls_back_to_full(self):
        for bad in (None,[-1,1,100,70],[0,0,0,10],[1,1,124,79],[1,1,3,4],[True,0,30,40],[0,0,120,80]):
            with self.assertRaises(ValueError):sc.scope(bad,self.im.size)
        self.assertEqual(sc.scope([5,10,75,79],self.im.size),[5,10,75,79])

    def test_crop_cleanup_on_exception(self):
        with self.assertRaises(RuntimeError):
            with sc.source_image(None,self.im,[5,10,75,79]) as (path,tile,sha):
                self.assertEqual(tile.size,(70,69))
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),sha)
                raise RuntimeError
        self.assertFalse(path.exists())


class LinkedRepaint(unittest.TestCase):
    def setUp(self):
        self.im=Image.new('RGBA',(120,80),(14,14,14,255))
        self.row=dict(file='base',sha256='f'*64,size=self.im.size)
        self.saved={}
        self.pair=[[5,7,22,24],[81,55,117,79]]
        self.spec=dict(value='灯和倒影一起变冷',regions=self.pair,box=[5,7,117,79],feather=5)
    def save(self,im):
        k=str(len(self.saved));self.saved[k]=im.copy()
        return dict(file=k,size=im.size,sha256='a'*64)
    def read(self,row):return None,self.saved[row['file']]
    def plan(self,spec):
        return dict(layers.redraw_plan(self.im,self.row,spec,bounds,self.read,string,self.save),base='test')
    def done(self,plan):
        # 测试夹具模拟整个回图都变色，真实业务仍只能落在两个允许区域内。
        return layers.finish_redraw(self.row,self.im,Image.new('RGBA',(112,72),'red'),plan,self.read,self.save,compare)
    def test_keep_gap_and_return_both_counts(self):
        plan=self.plan(self.spec)
        self.assertIn('第二处',plan['prompt'])
        self.assertEqual(plan['intent'],self.spec['value'])
        out,meta=self.done(plan)
        self.assertEqual(meta['outside_changed'],0)
        self.assertTrue(all(n>0 for n in meta['region_changes']))
        self.assertEqual(meta['changed'],sum(meta['region_changes']))
        self.assertEqual(meta['paint_regions'],self.pair)
        self.assertEqual(out.crop((22,0,81,80)).tobytes(),self.im.crop((22,0,81,80)).tobytes())
    def test_overlapping_and_tiny_pair(self):
        for pair in ([[5,7,100,65],[81,55,117,79]],[[5,7,13,15],[20,20,117,79]]):
            record=self.plan(dict(self.spec,regions=pair,feather=96))
            out,meta=self.done(record)
            self.assertTrue(all(n>0 for n in meta['region_changes']))
            self.assertEqual(meta['outside_changed'],0)
    def test_reject_wider_mask_at_return(self):
        plan=self.plan(self.spec)
        self.saved[plan['mask']['file']].putpixel((50,38),(255,255,255,255))
        with self.assertRaisesRegex(ValueError,'保护区'):self.done(plan)
    def test_reject_invalid_or_ambiguous_pair(self):
        for bad in ([],[self.pair[0]],self.pair+[self.pair[0]],[[0,0,1,1],self.pair[1]],[[6,7,22,24],self.pair[1]],[self.spec['box'],self.pair[1]],None):
            with self.assertRaises(ValueError):self.plan(dict(self.spec,regions=bad))
        with self.assertRaises(ValueError):self.plan(dict(self.spec,focal_box=[9,9,33,33]))


class Tasks(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bridge=ProductionBridge(Path(folder.name))
        self.addCleanup(bridge.close)
        self.app=_app(bridge);initialize(self.app)
        self.pid=bridge.plugin_workflow('studio',requirement='读图',
            studio=dict(op='open',title='测试',request_id='open'))['project_id']
        self.app.store.add_images(self.pid,[Image.new('RGBA',(120,80),'#92a3ee')])
        original=self.app.store.get(self.pid)['attachments'][-1]
        added=sd._write(self.app,self.pid,'record',source='input:'+original['id'])
        self.base=added['current']
        self.client=MagicMock();self.client.sent=False
        self.mock=patch.object(sd,'_connect_studio',return_value=(self.client,dict(default_model='test')))
        self.mock.start();self.addCleanup(self.mock.stop)
        # 在本线程同步跑后台逻辑，所有账号与视觉输入均为夹具。
        thread=patch.object(sd.threading,'Thread',side_effect=lambda target,args,**kwargs:MagicMock(start=lambda:target(*args)))
        thread.start();self.addCleanup(thread.stop)
    def call(self,action,**values):
        return sd.dispatch(self.app,dict(pid=self.pid,base=self.base,action=action,**values))
    def complete(self,data):
        return dict(output=[dict(content=[dict(text=json.dumps(data,ensure_ascii=False))])],codex_receipt={'test':True})
    def test_director_reads_once_and_reuses_map(self):
        self.client.generate.return_value=self.complete(answer(chart()))
        self.call('auto',enabled=True)
        self.call('auto_read')
        old=self.call('watch')
        self.assertEqual(old['scene']['origin'],'review')
        self.assertEqual(len(old['review']['result']['ideas']),3)
        self.assertEqual(len(self.call('scene')['scene']['result']['objects']),2)
        self.client.generate.assert_called_once()
    def test_malformed_optional_scene_keeps_review(self):
        self.client.generate.return_value=self.complete(answer(dict(objects=[])))
        self.call('read')
        old=self.call('watch')
        self.assertIsNone(old['scene'])
        self.assertEqual(old['review']['state'],'done')
        self.client.generate.return_value=self.complete(chart())
        self.call('scene')
        self.assertEqual(self.call('watch')['scene']['state'],'done')
        self.assertEqual(self.client.generate.call_count,2)
    def test_focus_separate_and_cleanup(self):
        def read(model,payload,image):
            with Image.open(image) as im:self.assertEqual(im.size,(64,40))
            self.assertNotIn('file',payload)
            return self.complete(chart())
        self.client.generate.side_effect=read
        box=[5,8,69,48]
        self.call('detail',box=box);result=self.call('detail',box=box)
        self.assertEqual(result['details'][0]['result']['objects'][0]['pin'],[37,18])
        self.assertIsNone(result['scene'])
        self.client.generate.assert_called_once()
        self.assertFalse(self.client.generate.call_args.kwargs['image'].exists())
        self.assertEqual(sd._studio(self.app,self.pid,'inspect')['revision'],1)
    def test_reopen_older_focus_without_sending(self):
        # 当前只带回最近八处，重新框出第九处仍要命中原回执。
        self.client.generate.return_value=self.complete(chart())
        for x in range(9):self.call('detail',box=[x,8,69,48])
        old=self.call('watch')['details']
        self.assertEqual(len(old),8)
        self.assertEqual(old[-1]['region'][0],1)
        shown=self.call('detail',box=[0,8,69,48])['details']
        self.assertEqual(shown[0]['region'][0],0)
        self.assertEqual(shown[0]['state'],'done')
        self.assertEqual(self.client.generate.call_count,9)
    def test_unknown_not_replayed_and_bad_requests_blocked(self):
        self.client.generate.side_effect=ValueError()
        self.client.sent=True
        self.call('scene');self.assertEqual(self.call('scene')['scene']['state'],'unknown')
        self.client.generate.assert_called_once()
        for op,kw in [('scene',{'path':'local'}),('scene',{'source':'other'}),('detail',{}),('detail',{'box':None}),('detail',{'box':[-8,0,75,65]})]:
            with self.assertRaises(ValueError):self.call(op,**kw)
        self.client.generate.assert_called_once()
    def test_guard_other_version_and_task(self):
        initial=self.call('watch')
        self.assertIsNone(initial['scene'])
        self.assertEqual(initial['details'],[])
        with self.assertRaises(ValueError):sd.dispatch(self.app,dict(pid=self.pid,base='missing',action='scene'))
        self.client.generate.assert_not_called()

    def test_free_judgment_handles_mixed_and_empty_directions(self):
        # 允许保留原作和自由发散。坏框与重复内容只影响对应卡片。
        source=answer(chart())
        ideas=source['ideas']
        source.update(decision='keep',transfer=dict(attribute='呼应',value='两道光相互照应',exclude='不借主体'))
        for count in (0,1,2,3,5):
            source['ideas']=[dict(ideas[0],prompt='方向'+str(i)) for i in range(count)]
            read=sd._parse(json.dumps(source),(120,80))
            self.assertEqual(len(read['ideas']),count)
            self.assertEqual(read['transfer'],source['transfer'])
            self.assertEqual(read['decision'],'keep')
        fresh=dict(kind='rethink',title='倒转',why='把光放在下面',prompt='从水下起笔')
        pair=dict(fresh,kind='pair',regions=[o['box'] for o in chart()['objects']])
        source.update(decision='rethink',ideas=[fresh,pair,fresh,dict(ideas[0],box=[]),ideas[1],None])
        mixed=sd._parse(json.dumps(source),(120,80))
        self.assertNotIn('box',mixed['ideas'][0])
        self.assertEqual(len(mixed['ideas'][1]['regions']),2)
        self.assertEqual(mixed['omitted'],3)
        self.assertEqual(len(mixed['ideas']),3)

    def test_guess_only_suggests_no_image_or_replay(self):
        self.client.generate.return_value=self.complete(answer(chart()))
        self.call('read')
        ctx=sd._context(self.app,self.pid,self.call('watch')['review']['source'])
        self.assertEqual(len(ctx),2)
        self.assertFalse(sd._context(self.app,self.pid,'f'*64))
        for number in (True,0,-1,3,'1'):
            self.assertIsNone(sd._by_relation(ctx,number,'a',(120,80)))
        expected=sd._by_relation(ctx,1,'b',(120,80))
        self.assertGreater(expected['regions'][0][1],expected['regions'][1][1])
        self.client.generate.return_value=self.complete(dict(mode='both',relation=1,first='b',quotes=['水面','塔灯']))
        args=dict(ticket=str(sd.uuid.uuid4()),intent='让水面变冷',feather=3)
        with patch.object(sd,'_render') as render:
            self.call('locate',**args)
            self.call('locate',**args)
            job=self.call('watch')['paints'][args['ticket']]
            self.assertEqual(job['state'],'offered')
            self.assertEqual(job['offer']['regions'],expected['regions'])
            self.assertEqual(self.client.generate.call_count,2)
            render.assert_not_called()

    def test_explicit_two_targets_share_one_render(self):
        self.client.generate.return_value=self.complete(chart())
        self.call('scene')
        self.client.generate.return_value=self.complete(dict(mode='both',relation=1,first='a',quotes=['塔灯','倒影']))
        args=dict(ticket=str(sd.uuid.uuid4()),intent='把塔灯和倒影一起改冷',feather=3)
        data=sd.io.BytesIO()
        Image.new('RGB',(70,80),'orange').save(data,'PNG')
        with patch.object(sd,'_render',return_value=(data.getvalue(),{})) as render:
            self.call('locate',**args)
            job=self.call('watch')['paints'][args['ticket']]
            self.assertEqual(job['state'],'done',job)
            self.assertEqual(job['result']['outside'],0)
            render.assert_called_once()
            self.assertIn(args['intent'],render.call_args.args[2]['prompt'])

    def test_protected_quote_cannot_grant_edit_access(self):
        answer=dict(mode='both',regions=[o['box'] for o in chart()['objects']],quotes=['塔灯','倒影'])
        self.client.generate.return_value=self.complete(answer)
        plan=sd._locate(self.client,'test','fixture','塔灯调暗，倒影不要动',(120,80))
        self.assertIn('offer',plan)

    def test_whole_idea_stays_independent(self):
        body=dict(title='窗内',direction='改从窗内看',parents=[self.base],kind='rethink')
        result=sd._write(self.app,self.pid,'burst',ideas=[body])
        current=sd._studio(self.app,self.pid,'inspect')
        self.assertEqual(current['current'],self.base)
        self.assertFalse(result['dispatched'])
        self.assertEqual(current['ideas'][result['created'][0]],dict(body,chosen=False))
        with self.assertRaises(ValueError):
            sd._write(self.app,self.pid,'burst',ideas=[dict(body,kind='run')])
