from tests.research_fixture import sources as fixture_sources
import base64,copy,hashlib,io,tempfile,unittest
from pathlib import Path
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from workflow_context import prepare,search,design,consume
from reference_grounding import read_reference,inspect_reference,bind,validate_ready,validate_recognition

class RecognitionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
        self.file=self.root/'large.png';image=Image.new('RGB',(2400,1200),'navy');image.paste('gold',(1200,0,2400,1200));image.save(self.file)
        self.context=prepare(self.app,'只使用右侧金色材质','image')
        self.source=read_reference(self.app,self.context['id'],dict(path=str(self.file),role='style',purpose='只采用金色材质，不采用构图'))['reference']
    def test_native_crop_pixel_exact_and_independent_of_thumbnail(self):
        result=inspect_reference(self.app,self.context['id'],dict(reference_id=self.source['id'],box=[.5,0,.5,1]))
        view=result['inspection'];self.assertEqual(view['size'],[1200,1200]);self.assertEqual(view['pixel_bounds'],[1200,0,2400,1200])
        data=base64.b64decode(result['inspection_image']['data']);self.assertEqual(hashlib.sha256(data).hexdigest(),view['sha256'])
        with Image.open(io.BytesIO(data)) as actual,Image.open(self.file) as original:
            self.assertEqual(actual.convert('RGBA').tobytes(),original.crop((1200,0,2400,1200)).convert('RGBA').tobytes())
        anchor=dict(id='gold',description='金色材质区域',box=[.5,0,.5,1],priority='hard',acceptance='只转移材质',detail_sha256=view['sha256'])
        bind(self.app,self.context['id'],dict(reference_id=self.source['id'],inspection_sha256=self.source['inspection_sha256'],anchors=[anchor]))
        anchor['box']=[0,0,.5,1]
        with self.assertRaisesRegex(ValueError,'覆盖'):
            bind(self.app,self.context['id'],dict(reference_id=self.source['id'],inspection_sha256=self.source['inspection_sha256'],anchors=[anchor]))
    def test_uncertain_hard_anchor_cannot_dispatch(self):
        bind(self.app,self.context['id'],dict(reference_id=self.source['id'],inspection_sha256=self.source['inspection_sha256'],anchors=[dict(id='tiny',description='小字无法辨认',box=[.5,0,.2,.2],priority='hard',acceptance='准确文字',certainty='uncertain')]))
        search(self.app,self.context['id'],'只按原图局部编辑，无需联网',fixture_sources(),status='completed')
        design(self.app,self.context['id'],dict(intent='只用金色',choices=[],preserve=[],avoid=[]))
        pid=self.bridge.store.create('只使用右侧金色材质')['id'];consume(self.app,pid,self.context['id'],'只使用右侧金色材质')
        self.bridge.store.change(pid,lambda doc:doc.update(api_plugin=dict(route='host_session',kind='image')))
        with self.assertRaisesRegex(ValueError,'uncertain'):validate_ready(self.bridge.store.get(pid))
    def test_uncertain_regions_never_become_design_rules(self):
        value=dict(version=2,regions=[dict(id='gold',box=[.5,0,.5,1],observation='金色块',certainty='observed')],transfer_rules=[dict(region_ids=['gold'],principle='局部暖色强调',applies_to='强调组件',avoid='不迁移整体构图')],limitations=['没有可辨认文字'])
        self.assertEqual(validate_recognition(value),value)
        value['regions'][0]['certainty']='uncertain'
        with self.assertRaisesRegex(ValueError,'uncertain'):validate_recognition(value)
        value['transfer_rules']=[];self.assertEqual(validate_recognition(value),value)

if __name__=='__main__':unittest.main()
