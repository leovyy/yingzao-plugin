import hashlib,tempfile,unittest,time
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from production_store import ProductionStore
from external_steps import operate

class ExternalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.store=ProductionStore(self.root);self.pid=self.store.create('external image')['id']
        operate(self.store,self.pid,'create','image',capabilities=['imagegen'],target_profile={'backend':'host'})
    def claim(self,**args):return operate(self.store,self.pid,'claim','image',owner='host',session_id='session',scene_id='image-scene',**args)
    def test_failed_copy_reclaims_only_its_partial_file(self):
        from external_steps import _stage
        path=self.root/'delivery.txt'
        path.write_bytes(b'original')
        files=[dict(path=str(path),format='txt',sha256=hashlib.sha256(path.read_bytes()).hexdigest())]
        def full_disk(source,target):
            target.write_bytes(b'partial')
            raise OSError(28,'No space left on device')
        with patch('shutil.copyfile',side_effect=full_disk), self.assertRaises(OSError):
            _stage(self.store,self.pid,files)
        folder=self.store.directory(self.pid)/'external'/'artifacts'
        self.assertEqual(list(folder.iterdir()),[])
        self.assertEqual(Path(_stage(self.store,self.pid,files)[0]['file']).read_bytes(),b'original')
    def test_long_default_and_heartbeat_do_not_invent_progress(self):
        row=self.claim();self.assertEqual(row['lease_seconds'],1800)
        with patch('external_steps.time.time',return_value=row['lease_until']-20):
            renewed=operate(self.store,self.pid,'heartbeat','image',claim_token=row['claim_token'],lease_seconds=3600)
        self.assertGreater(renewed['lease_until'],row['lease_until']);self.assertEqual(renewed['sequence'],0);self.assertEqual(renewed['events'],[])
        self.assertEqual(renewed['status'],'claimed')
    def test_expired_never_started_recovers_without_fake_checkpoint(self):
        row=self.claim(lease_seconds=120)
        with patch('external_steps.time.time',return_value=row['lease_until']+1):
            current=operate(self.store,self.pid,'get','image');self.assertEqual(current['lease_state'],'expired')
            self.assertIn('not_started',current['recovery_contract']['modes'])
            recovered=operate(self.store,self.pid,'reconcile','image',claim_token=row['claim_token'],evidence=dict(execution_state='not_started',operation_id='image',outcome='not_sent',observation='Host call ledger contains no external invocation; no image exists.'))
        self.assertEqual(recovered['attempt_id'],row['attempt_id']);self.assertEqual(recovered['status'],'claimed')
        self.assertNotIn('checkpoint_sha256',recovered['reconciliation'])
    def test_checkpoint_is_real_and_wrong_hash_rejected(self):
        row=self.claim();path=self.root/'checkpoint.json';path.write_text('{"state":"saved"}')
        evidence=dict(execution_state='checkpoint',operation_id='image',observation='Read the original saved state',checkpoint_path=str(path.resolve()),checkpoint_sha256='a'*64)
        with self.assertRaises(ValueError):operate(self.store,self.pid,'reconcile','image',claim_token=row['claim_token'],evidence=evidence)
        evidence['checkpoint_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(operate(self.store,self.pid,'reconcile','image',claim_token=row['claim_token'],evidence=evidence)['attempt_id'],row['attempt_id'])
    def test_late_real_return_does_not_require_recreation_or_generation(self):
        row=self.claim(lease_seconds=120);path=self.root/'real.png';Image.new('RGBA',(20,20),(20,50,90,255)).save(path)
        files=[dict(path=str(path.resolve()),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),format='png')]
        with patch('external_steps.time.time',return_value=row['lease_until']+10):
            returned=operate(self.store,self.pid,'submit','image',claim_token=row['claim_token'],files=files,tool_receipt=dict(application='host',version='fixture',implementation_sha256='b'*64,operation_id='image'))
        self.assertTrue(returned['late_return_reconciled']);self.assertEqual(returned['status'],'returned');self.assertEqual(returned['attempt_id'],row['attempt_id'])
    def test_expired_execution_is_not_allowed_to_claim_not_started(self):
        row=self.claim();operate(self.store,self.pid,'progress','image',claim_token=row['claim_token'],sequence=1,event=dict(phase='executing',message='Actual original operation dispatched',session_id='session',scene_id='image-scene',observed_at=time.time()))
        with self.assertRaises(ValueError):operate(self.store,self.pid,'reconcile','image',claim_token=row['claim_token'],evidence=dict(execution_state='not_started',operation_id='image',outcome='not_sent',observation='Cannot erase dispatch'))

if __name__=='__main__':unittest.main()
