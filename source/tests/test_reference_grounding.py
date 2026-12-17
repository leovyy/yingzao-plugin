import hashlib,io,math,tempfile,unittest
from pathlib import Path
from PIL import Image
from production_host_bridge import ProductionBridge
from configured_mcp import _app
from workflow_context import prepare,consume
from reference_grounding import read_reference,bind,prompt,criteria

class GroundingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.bridge=ProductionBridge(self.root);self.addCleanup(self.bridge.close);self.app=_app(self.bridge)
        self.file=self.root/'reference.png';Image.new('RGBA',(80,120),(100,140,80,100)).save(self.file)
        self.context=prepare(self.app,'按指定参考布局制作','image')
    def source(self):return read_reference(self.app,self.context['id'],dict(path=str(self.file),role='layout',purpose='只采用左侧留白与主体占比，不采用配色'))
    def anchor(self):return dict(id='left-space',description='主体位于右半区，左侧保持留白',box=[0,0,1,1],priority='hard',acceptance='查看原尺寸，左半区没有新增主体；对照布局参考')
    def test_real_image_and_constraint_enter_project_not_just_summary(self):
        source=self.source();self.assertEqual(source['inspection_image']['type'],'image');ref=source['reference']
        bind(self.app,self.context['id'],dict(reference_id=ref['id'],inspection_sha256=ref['inspection_sha256'],anchors=[self.anchor()]))
        pid=self.bridge.store.create('按指定参考布局制作')['id'];consume(self.app,pid,self.context['id'],'按指定参考布局制作')
        project=self.bridge.store.get(pid);self.assertEqual(len(project['attachments']),1)
        self.assertEqual(project['attachments'][0]['role'],'layout');self.assertIn(ref['id'],project['grounded_reference_bindings'])
        self.assertIn('left-space',prompt(project));self.assertEqual(len(criteria(project)),1)
        path=self.bridge.store.file(pid,project['attachments'][0]['file'])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),project['attachments'][0]['sha256'])
    def test_wrong_view_invalid_regions_and_changed_reference_rejected(self):
        ref=self.source()['reference'];spec=dict(reference_id=ref['id'],inspection_sha256='0'*64,anchors=[self.anchor()])
        with self.assertRaises(ValueError):bind(self.app,self.context['id'],spec)
        spec['inspection_sha256']=ref['inspection_sha256'];spec['anchors'][0]['box']=[0,0,math.nan,1]
        with self.assertRaises(ValueError):bind(self.app,self.context['id'],spec)
        spec['anchors']=[self.anchor()];Path(ref['path']).write_bytes(b'changed')
        with self.assertRaises(ValueError):bind(self.app,self.context['id'],spec)
    def test_unbound_reference_never_becomes_verified_application(self):
        ref=self.source()['reference'];pid=self.bridge.store.create('按指定参考布局制作')['id']
        consume(self.app,pid,self.context['id'],'按指定参考布局制作');project=self.bridge.store.get(pid)
        self.assertIn('unresolved',prompt(project));self.assertIn('unread',criteria(project)[0][0])
        self.assertFalse(project['workflow_context']['aesthetics']['applied'])
    def test_reference_save_preserves_concurrent_web_receipt(self):
        from workflow_context import read,search
        from reference_grounding import _save
        stale=read(self.app,self.context['id']);stale['reference_sources']=[]
        search(self.app,self.context['id'],'actual query',[dict(url='https://example.org/actual-source',title='Source',finding='actual fetched observation')])
        _save(self.app,stale)
        self.assertEqual(read(self.app,self.context['id'])['web_search']['query'],'actual query')

if __name__=='__main__':unittest.main()
