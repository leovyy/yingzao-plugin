import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from blender_command_queue import submit,pending,receipt

class QueueCacheTests(unittest.TestCase):
 def setUp(self):self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup);self.root=Path(self.folder.name);self.cache={}
 def finish(self,identity='one'):
  c=submit(self.root,identity,'inspect',{});receipt(self.root,c,'running',started=10);receipt(self.root,c,'completed',finished=11);return c
 def test_completed_cache_avoids_json_reread(self):
  self.finish();self.assertEqual(list(pending(self.root,verified=self.cache)),[])
  with patch.object(Path,'read_text',side_effect=AssertionError('Should use verified stamp')):self.assertEqual(list(pending(self.root,verified=self.cache)),[])
 def test_new_command_remains_pending(self):
  self.finish();list(pending(self.root,verified=self.cache));submit(self.root,'two','inspect',{});self.assertEqual([r['id'] for r in pending(self.root,verified=self.cache)],['two'])
 def test_tampered_completed_input_invalidates_cache(self):
  self.finish();list(pending(self.root,verified=self.cache));p=self.root/'commands/one.json';v=json.loads(p.read_text());v['data']['bad']='tampered';p.write_text(json.dumps(v))
  with self.assertRaisesRegex(ValueError,'changed'):list(pending(self.root,verified=self.cache))
 def test_receipt_becoming_running_blocks(self):
  c=self.finish();list(pending(self.root,verified=self.cache));receipt(self.root,c,'running',started=12)
  with self.assertRaisesRegex(ValueError,'reconciliation'):list(pending(self.root,verified=self.cache))
 def test_completion_retains_original_start(self):
  self.finish();r=json.loads((self.root/'receipts/one.json').read_text());self.assertEqual(r['started'],10);self.assertEqual(r['finished'],11)
 def test_mismatched_filename_cannot_dispatch(self):
  submit(self.root,'one','inspect',{});(self.root/'commands/one.json').rename(self.root/'commands/other.json')
  with self.assertRaisesRegex(ValueError,'filename'):list(pending(self.root,verified=self.cache))
if __name__=='__main__':unittest.main()
