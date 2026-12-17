import copy,json,unittest
from pathlib import Path
import shutil,subprocess
from plugin_surface import _status_presentation, _host_images_active

class WorkbenchStatusPayloadTests(unittest.TestCase):
    def test_global_counts_and_cached_sidebar_follow_external_writes(self):
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from production_store import ProductionStore
        from plugin_surface import _sidebar_snapshot
        import time
        with TemporaryDirectory() as folder:
            app=SimpleNamespace(store=ProductionStore(folder))
            editor=ProductionStore(folder)
            a,b=[editor.create(name)['id'] for name in ('A','B')]
            def start(doc,n):
                doc['external_steps']={str(i):dict(id=str(i),status='running',input_revision=doc['input_revision'],
                    lease_until=time.time()+600, prompt_execution=dict(target_tool='image_gen.imagegen'),
                    events=[dict(event=dict(phase='executing'))]) for i in range(n)}
            editor.change(a,lambda doc:start(doc,3))
            editor.change(b,lambda doc:start(doc,2))
            self.assertEqual(_sidebar_snapshot(app,{})[1],dict(tasks=2,images=5))
            with patch.object(app.store,'get',wraps=app.store.get) as get:
                _sidebar_snapshot(app,{})
                get.assert_not_called()
                editor.change(a,lambda doc:doc['external_steps']['0'].update(status='returned'))
                self.assertEqual(_sidebar_snapshot(app,{})[1],dict(tasks=2,images=4))
                get.assert_called_once_with(a)
            editor.change(b,lambda doc:doc['external_steps'].clear())
            self.assertEqual(_sidebar_snapshot(app,{})[1],dict(tasks=1,images=2))

    @unittest.skipUnless(shutil.which('node'), 'Node.js required for host adapter regression')
    def test_concurrent_host_image_adapter(self):
        subprocess.run(['node','--test',str(Path(__file__).with_name('host_image_batch.test.cjs'))],check=True)

    def test_host_image_count_requires_current_live_execution(self):
        row = dict(status='running', lease_until=20, input_revision=1,
                   prompt_execution=dict(target_tool='image_gen.imagegen'),
                   events=[dict(event=dict(phase='executing'))])
        variants = [row, dict(row, status='returned'), dict(row, lease_until=10),
                    dict(row, input_revision=0), dict(row, events=[]), dict(row, prompt_execution={})]
        self.assertEqual(_host_images_active(dict(input_revision=1, external_steps=dict(enumerate(variants))),10),1)

    def test_animation_status_keeps_review_and_blockers_without_duplicating_sources(self):
        review=dict(status='completed',outcome='not_satisfied',evidence={'reason':'flat muzzle'})
        original=dict(status='needs_attention',blocking_unknown_runs=['original-request'],facts=dict(status='review_failed',review=review,quality={'visual_outcome':'not_satisfied'},external_steps=[dict(id='animation',status='returned',input_revision=4,quality_contract={'animated':True},review=review,review_history=[{'outcome':'satisfied'}],files=[{'file':'frame.png','sha256':'a'*64}]*48,tool_receipt={'asset_generations':[{'prompt':'retained raw original input '*1000}]*12})]))
        before=copy.deepcopy(original);projected=_status_presentation(original)
        self.assertEqual(original,before)
        self.assertEqual(projected['blocking_unknown_runs'],['original-request'])
        self.assertEqual(projected['facts']['review'],review)
        self.assertEqual(projected['facts']['external_steps'][0]['review_history'],[{'outcome':'satisfied'}])
        self.assertNotIn('files',projected['facts']['external_steps'][0])
        self.assertNotIn('tool_receipt',projected['facts']['external_steps'][0])
        self.assertLess(len(json.dumps(projected)),len(json.dumps(original))//20)
        sidebar=_status_presentation(projected,sidebar=True)
        self.assertNotIn('facts',sidebar);self.assertEqual(sidebar['status'],'needs_attention')
