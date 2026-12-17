import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from blender_recovery import recovery_file,process_status
from blender_native_actions import native_actions,export_header


class RecoveryTests(unittest.TestCase):
    def test_recovery_requires_explicit_unchanged_bytes_and_rejected_status(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'saved.blend';source.write_bytes(b'original-recovery')
            self.assertIsNone(recovery_file(root))
            value=dict(schema=1,blend=str(source),sha256=hashlib.sha256(source.read_bytes()).hexdigest(),scene='Authored',review_status='rejected_recovery_startpoint')
            (root/'recovery.json').write_text(json.dumps(value));self.assertEqual(recovery_file(root),value)
            source.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'fingerprint'):recovery_file(root)
    def test_technical_completion_does_not_imply_art_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'saved.blend';source.write_bytes(b'recovery')
            value=dict(schema=1,blend=str(source),sha256=hashlib.sha256(source.read_bytes()).hexdigest(),scene='Authored',review_status='accepted')
            (root/'recovery.json').write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError,'not acceptance'):recovery_file(root)
    def test_real_status_stops_when_queue_is_empty_and_retains_failure(self):
        self.assertEqual(process_status(True,[],[],[],None),'idle')
        self.assertEqual(process_status(True,[],['one'],[],None),'executing')
        self.assertEqual(process_status(None,['one'],[],[],None),'needs_reconciliation')
        self.assertEqual(process_status(True,[],[],['one'],'failed'),'failed')
        self.assertEqual(process_status(True,[],['later'],['one'],'failed'),'failed')
        self.assertEqual(process_status(True,['old-running'],['later'],[],'needs_reconciliation'),'needs_reconciliation')
        self.assertEqual(process_status(True,[],[],[],'internal_review'),'internal_review')
    def test_variable_native_frames_and_root_lock_are_not_viewport_keys(self):
        data=dict(actions=['idle','walk'],poses=[[None]*6,[None]*8],keys=8,native_actions=[dict(index=0,frames=6,locked=False),dict(index=1,frames=8,locked=True)])
        rows=native_actions(data);self.assertEqual([r['frames'] for r in rows],[6,8])
        self.assertTrue(export_header({'yingzao_native_action':json.dumps(rows[1])},25)['locked'])
        data['native_actions'][1]['frames']=7
        with self.assertRaisesRegex(ValueError,'samples'):native_actions(data)
    def preview_fixture(self,relative='recover-preview.png',status='completed',with_receipt=True,with_hash=True):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        project=Path(temp.name);root=project/'models'/'_live-session';(root/'receipts').mkdir(parents=True)
        (root/'live-state.json').write_text(json.dumps(dict(stage='idle',status='idle',events=[])))
        image=root/relative;image.parent.mkdir(parents=True,exist_ok=True);image.write_bytes(b'actual-render-fixture')
        if with_receipt:
            row=dict(id='one',kind='preview',status=status,output_file=relative)
            if with_hash:row['output_sha256']=hashlib.sha256(image.read_bytes()).hexdigest()
            (root/'receipts'/'one.json').write_text(json.dumps(row))
        store=type('Store',(),{'directory':lambda self,pid:project})()
        owned=patch('blender_live_session.active_sessions',return_value=[dict(directory=str(root),pid=12)])
        owned.start();self.addCleanup(owned.stop)
        return store,image
    def test_workbench_uses_actual_fingerprinted_preview_without_version_name_assumption(self):
        from model_live_snapshot import snapshot
        store,image=self.preview_fixture()
        self.assertEqual(snapshot(store,'task')['latest_saved_preview'],str(image))
        image.write_bytes(b'changed')
        self.assertIsNone(snapshot(store,'task')['latest_saved_preview'])
    def test_legacy_preview_path_requires_matching_completed_receipt(self):
        from model_live_snapshot import snapshot
        store,image=self.preview_fixture('reference-v99/threequarter.png')
        self.assertEqual(snapshot(store,'task')['latest_saved_preview'],str(image))
        image.write_bytes(b'tampered-legacy-image')
        self.assertIsNone(snapshot(store,'task')['latest_saved_preview'])
    def test_legacy_glob_without_receipt_or_hash_is_not_actual_preview(self):
        from model_live_snapshot import snapshot
        for options in (dict(with_receipt=False),dict(with_hash=False),dict(status='running'),dict(status='failed')):
            with self.subTest(options=options):
                store,image=self.preview_fixture('reference-v99/threequarter.png',**options)
                self.assertIsNone(snapshot(store,'task')['latest_saved_preview'])
    def test_missing_preview_file_is_not_returned(self):
        from model_live_snapshot import snapshot
        for relative in ('recover-preview.png','reference-v99/threequarter.png'):
            with self.subTest(relative=relative):
                store,image=self.preview_fixture(relative)
                self.assertEqual(snapshot(store,'task')['latest_saved_preview'],str(image))
                image.unlink()
                self.assertIsNone(snapshot(store,'task')['latest_saved_preview'])


if __name__=='__main__':unittest.main()
