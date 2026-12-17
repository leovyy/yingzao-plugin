"""Layout-first contract, plugin dispatch and local composition; no paid calls."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

from layout_first import normalize,bind,snapshot,materialize,export
from production_store import ProductionStore
from production_host_bridge import ProductionBridge,tools


def fixture():
    return dict(schema=1,canvas=[1024,768],background='#ffffff',nodes=[
        dict(id='panel',kind='box',rect=[32,32,960,704],color='#edf2fa'),
        dict(id='title',kind='text',rect=[64,48,800,60],text='库存 / Inventory',font_size=24),
        dict(id='hero',kind='image',rect=[64,144,256,256],asset=dict(name='hero',prompt='完整独立角色，四周透明',kind='illustration',size='256x256',transparent=True)),
        dict(id='button',kind='image',rect=[400,500,160,64],source_rect=[48,96,160,64],asset=dict(name='button',prompt='完整按钮，仅当前控件，无文字，绘制于指定区域，区域外全透明',kind='button',size='256x256',transparent=True))])


class LayoutFirstTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=ProductionStore(self.temp.name);self.pid=self.store.create('游戏 UI 库存页面')['id']

    def put(self,aid,size,color=(50,80,120,255),rect=None):
        path=self.store.directory(self.pid)/(aid+'.png');path.parent.mkdir(parents=True,exist_ok=True)
        image=Image.new('RGBA',size,(0,0,0,0))
        if rect:image.paste(color,tuple(rect))
        else:image.paste(color,(10,10,size[0]-10,size[1]-10))
        image.save(path);rid=self.store.start(self.pid,'generate',aid)
        self.store.finish(self.pid,rid,version=dict(file=path.name,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),pixel_size=list(size),source='fixture'))

    def test_full_binding_snapshots_native_crop_and_export_preserve_sources(self):
        doc=bind(self.store,self.pid,fixture());a,b=doc['assets']
        self.assertEqual(len(doc['assets']),2)
        self.assertFalse(doc['settings']['make_design'])
        self.assertEqual(snapshot(self.store,doc)['ready_slots'],0)
        self.put(a['id'],(256,256));self.put(b['id'],(256,256),rect=[56,104,200,152])
        raw=self.store.get(self.pid)['assets'][1]['current_version']
        self.assertEqual(materialize(self.store,self.pid,b['id'])['status'],'satisfied')
        doc=self.store.get(self.pid);cropped=doc['assets'][1]
        self.assertNotEqual(cropped['current_version'],raw)
        self.assertEqual(len(cropped['versions']),2)
        self.assertTrue(snapshot(self.store,doc)['geometry_complete'])
        original=self.store.get(self.pid)['input_revision'];result=export(self.store,self.pid)
        folder=Path(result['directory']);manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        self.assertFalse(manifest['engine_acceptance']);self.assertFalse(manifest['font_metrics_verified'])
        self.assertEqual(Image.open(folder/'composite.png').size,(1024,768))
        self.assertTrue((folder/'preview-disabled.html').is_file())
        self.assertTrue(export(self.store,self.pid)['idempotent'])
        self.assertEqual(self.store.get(self.pid)['input_revision'],original)
        image=Image.open(folder/'composite.png').convert('RGBA')
        self.assertEqual(image.getpixel((410,510)),(50,80,120,255))
        (folder/'preview.html').write_text('tampered')
        with self.assertRaisesRegex(ValueError,'已改变'):export(self.store,self.pid)

    def test_invalid_or_incomplete_geometry_never_silently_adapts(self):
        for change in [lambda x:x['nodes'][2].update(rect=[950,144,256,256]),
                       lambda x:x['nodes'][3].pop('source_rect'),
                       lambda x:x['nodes'][3].update(source_rect=[0,0,159,64]),
                       lambda x:x['nodes'][3].update(state='hover')]:
            doc=fixture();change(doc)
            with self.assertRaises(ValueError):normalize(doc)
        doc=bind(self.store,self.pid,fixture());aid=doc['assets'][1]['id']
        self.put(aid,(256,256),rect=[0,0,256,256]);original=self.store.get(self.pid)['assets'][1]['current_version']
        result=materialize(self.store,self.pid,aid)
        self.assertEqual(result['status'],'not_satisfied')
        self.assertEqual(self.store.get(self.pid)['assets'][1]['current_version'],original)
        self.assertFalse(snapshot(self.store,self.store.get(self.pid))['geometry_complete'])

    def test_shared_nodes_and_states_keep_one_asset_and_same_geometry(self):
        value=fixture();value['nodes']=value['nodes'][:3]
        value['nodes'][2]['asset_key']='hero_shared'
        other=copy.deepcopy(value['nodes'][2]);other.update(id='hero_second',rect=[500,144,256,256]);value['nodes'].append(other)
        doc=bind(self.store,self.pid,value)
        self.assertEqual(len(doc['assets']),1)
        self.assertEqual(doc['layout_design']['nodes'][2]['asset_id'],doc['layout_design']['nodes'][3]['asset_id'])
        self.assertEqual(bind(self.store,self.pid,value)['input_revision'],doc['input_revision'])
        value['canvas']=[1200,800]
        with self.assertRaisesRegex(ValueError,'冻结'):bind(self.store,self.pid,value)

    def test_plugin_dispatch_binds_layout_before_any_model_and_replay_is_stable(self):
        import workflow_context
        from tests.research_fixture import researched_prepare
        prepared=patch('workflow_context.prepare',side_effect=researched_prepare(workflow_context.prepare))
        prepared.start();self.addCleanup(prepared.stop)
        bridge=ProductionBridge(Path(self.temp.name)/'plugin');self.addCleanup(bridge.close);bridge.plugin_configure(True);bridge.plugin_settings_update({"use_internal_api":True})
        observed=[]
        def dispatch(app,args,operation):
            project=app.store.get(args['project_id']);observed.append(project)
            self.assertTrue(project['layout_design']);self.assertEqual(len(project['assets']),2)
            return dict(status='started',job_id=operation)
        with patch('api_plugin.show_task',return_value={'url':'fixture'}),patch('configured_production.readiness',return_value={'configured_ready':True}),patch('configured_production.request_design',side_effect=dispatch):
            args=dict(requirement='游戏 UI 界面',request_id='layout-fixed',kind='game_ui',layout_design=fixture())
            first=bridge.plugin_create(**args);again=bridge.plugin_create(**args)
            self.assertEqual(first['project_id'],again['project_id']);self.assertTrue(again['idempotent']);self.assertEqual(len(observed),1)
            args['layout_design']['background']='#000000'
            rejected=bridge.plugin_create(**args)
            self.assertIn('不同输入',rejected['error']);self.assertEqual(len(observed),1)
        catalog={r['name']:r for r in tools(plugin_mode=True)}
        self.assertIn('layout_design',catalog['plugin_create']['inputSchema']['properties'])
        self.assertIn('plugin_layout_export',catalog)

    def test_web_requires_layout_but_native_only_layout_needs_no_api(self):
        bridge=ProductionBridge(Path(self.temp.name)/'plugin');self.addCleanup(bridge.close);bridge.plugin_configure(True);bridge.plugin_settings_update({"use_internal_api":True})
        with self.assertRaisesRegex(ValueError,'layout_design'):bridge.plugin_create(requirement='网页',request_id='missing',kind='web_ui',settings={'requires_image_generation':True})
        value=fixture();value['nodes']=value['nodes'][:2]
        with patch('api_plugin.show_task',return_value={'url':'fixture'}),patch('configured_production.readiness',side_effect=AssertionError('no API read')),patch('configured_production.request_design',side_effect=AssertionError('no dispatch')):
            result=bridge.plugin_create(requirement='网页线框与文字',kind='web_ui',request_id='native-only',layout_design=value)
        self.assertEqual(result['status'],'layout_ready');self.assertEqual(result['model_calls'],0)
        self.assertTrue(bridge.store.get(result['project_id']).get('layout_design'));self.assertTrue(Path(result['layout']['manifest']).is_file())
