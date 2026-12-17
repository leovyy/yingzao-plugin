import copy,json,tempfile,unittest
from pathlib import Path
from robot import configured_config
from production_benchmark import ProductionBenchmark,prepare
from quality_benchmark import contract
from tests.test_project_executor_integration import LocalProvider,picture


class ObservedProvider(LocalProvider):
    def image(self,prompt,size,**kwargs):
        self.benchmark_request_observer('images/generations',dict(model=self.config['models']['image'],prompt=prompt,size=size))
        return super().image(prompt,size,**kwargs)
    def call(self,path,payload):
        observer=getattr(self,'benchmark_request_observer',None)
        if observer:observer(path,payload)
        if isinstance(payload['input'],str):return dict(output=[dict(content=[dict(type='output_text',text='一个红色方块，完整轮廓。')])],usage={})
        return super().call(path,payload)


class ProductionBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)/'experiment'
        self.config=configured_config({'OPENAI_API_KEY':'SYNTHETIC','IMAGE_ROBOT_TEXT_MODE':'responses','OPENAI_TEXT_MODEL':'fixture-text','OPENAI_VISION_MODEL':'fixture-vision','OPENAI_IMAGE_MODEL':'fixture-image'})
        spec=contract(brief='一个完整的红色方块',references=[],canvas='256x256',image_model=self.config['models']['image'],image_tool='images.generations/edits',review_model=self.config['models']['vision'],
            limits=dict(max_calls=20,max_images=3,max_text_calls=17,max_usd=None),criteria=['完整红色方块'])
        self.manifest=prepare(self.root,self.config,[dict(id='fixture',contract=spec,reference_paths=[])],'synthetic fixture; no external references')
        self.provider=ObservedProvider(self.config);self.benchmark=ProductionBenchmark(self.root,self.config,self.provider)
    def test_fresh_groups_use_real_production_runner_and_exact_direct_text(self):
        self.assertEqual(len(self.manifest['entries']),9)
        for arm in ('direct','agent','optimized'):
            pid=next(e['project_id'] for e in self.manifest['entries'] if e['repeat']==1 and e['arm']==arm)
            result=self.benchmark.run_one(pid)
            self.assertEqual(result['status'],'collected',result);self.assertTrue(result['outgoing_verified'])
            self.assertEqual(result['runner'],'ProjectRunner.run');self.assertFalse(result['human_accepted'])
            if arm=='direct':
                from painting_baseline import apply
                self.assertEqual(result['actual_requests'][0]['prompt'],apply('一个完整的红色方块'))
            if arm=='optimized':self.assertTrue(result['versions'][0]['visual_reviews'])
            with self.assertRaises(ValueError):self.benchmark.run_one(pid)
    def test_manifest_tampering_or_hidden_route_changes_never_call_provider(self):
        config=copy.deepcopy(self.config);config['models']['image']='different'
        runner=ProductionBenchmark(self.root,config,self.provider)
        with self.assertRaisesRegex(ValueError,'配置'):runner.run_one(self.manifest['entries'][0]['project_id'])
        self.assertEqual(self.provider.image_calls,0)
        (self.root/'production-contract.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'指纹'):self.benchmark.run_one(self.manifest['entries'][0]['project_id'])
        self.assertEqual(self.provider.image_calls,0)

if __name__=='__main__':unittest.main()
