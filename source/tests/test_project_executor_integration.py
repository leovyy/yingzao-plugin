import io,json,tempfile,unittest
from pathlib import Path
from PIL import Image
from robot import Robot,Provider
from production_store import ProductionStore
from production_engine import ProjectRunner,import_result
from production_budget import ProjectBudget

def picture():
 stream=io.BytesIO();Image.new('RGBA',(256,256),'red').save(stream,format='PNG');return stream.getvalue()

class LocalProvider(Provider):
 def __init__(self,config):
  super().__init__(config,credential='SYNTHETIC',assistant_credential='');self.image_calls=0;self.text_calls=0
 def image(self,prompt,size,*,on_partial=None):
  self.image_calls+=1;return picture(),{}
 def expand(self,prompt,search_query=None):
  assert search_query is None
  return '保留主体与原始约束的绘图说明',[],{}
 def call(self,path,payload):
  self.text_calls+=1
  text=payload['input'][0]['content'][0]['text']
  criteria=json.loads(text.split('Caller-owned acceptance checklist (IDs must be returned exactly):\n')[1])
  raw={'summary':'两个红色方块一致','criteria':[dict(row,status='satisfied',evidence='总览可见同样红色与比例的方块，各单元的asset_id清楚可读。') for row in criteria], 'issues':[], 'suggested_correction':''}
  return {'output':[{'content':[{'type':'output_text','text':json.dumps(raw,ensure_ascii=False)}]}],'usage':{}}

class ProjectExecutorIntegration(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.store=ProductionStore(self.root)
  self.config={'live_available':True,'models':{'text':'test-text','vision':'test-vision','image':'test-image'},
    'base_url':'https://api.example.com/v1','provider_host':'api.example.com','relay':False,'text_mode':'responses','image_text_mode':'responses',
    'review_available':True,'assistant_api':{'enabled':False},'reasoning_effort':'off','quality':'auto','supported_quality':[],
    'image_stream':False,'image_reserve':0,'text_reserve':0,'prices_configured':False,'execution_backend':'configured_api','config_error':''}
  self.provider=LocalProvider(self.config);self.robot=Robot(self.root,provider=self.provider,recover=False,config=self.config)
  self.project=self.store.create('制作两个红色方块')
  self.pid=self.project['id'];settings=dict(self.project['settings'],mode='live',make_design=False,search_enabled=False,review=False,auto_tools=False,process_transparency=False,reworks=0)
  self.store.update_input(self.pid,requirement=self.project['requirement'],title=self.project['title'],style='红色简洁',settings=settings)
  for name in ('甲','乙'):self.store.add_asset(self.pid,{'name':name,'prompt':'红色方块','kind':'illustration','size':'256x256','transparent':False})
 def tearDown(self):self.temp.cleanup()
 def test_global_image_cap_applies_across_assets_and_new_runners(self):
  budget=ProjectBudget(self.store,self.pid);budget.configure(max_images=1)
  ProjectRunner(self.store,self.robot).run(self.pid)
  ProjectRunner(self.store,self.robot).run(self.pid)
  self.assertEqual(self.provider.image_calls,1)
  self.assertEqual(budget.snapshot()['images'],1)
  self.assertEqual(sum(bool(a['current_version']) for a in self.store.get(self.pid)['assets']),1)
  self.assertEqual(self.robot.provider,self.provider)
 def test_set_review_shared_api_contract_is_cached_but_not_human_acceptance(self):
  source=self.root/'source.png';source.write_bytes(picture())
  for asset in self.store.get(self.pid)['assets']:import_result(self.store,self.pid,asset['id'],source)
  runner=ProjectRunner(self.store,self.robot)
  first=runner.review_set(self.pid);second=runner.review_set(self.pid)
  self.assertEqual(first['job_id'],second['job_id']);self.assertEqual(self.provider.text_calls,1)
  self.assertEqual(first['quality_status'],'satisfied')
  self.assertTrue(all(not a['locked'] for a in self.store.get(self.pid)['assets']))
  self.assertEqual(ProjectBudget(self.store,self.pid).snapshot()['calls'],1)

if __name__=='__main__':unittest.main()
