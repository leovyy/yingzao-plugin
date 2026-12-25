"""多图审片以真实版本和原件校验为准，离线替代视觉回复，禁止测试派发。"""
import json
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
