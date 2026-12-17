import json,tempfile,unittest
from pathlib import Path
from blender_command_queue import submit,pending,receipt,bounded_path,acknowledge_failure
from boss_reference_authoring import meshes,rig_data,prepare

class QueueTests(unittest.TestCase):
    def test_same_id_is_idempotent_but_changed_command_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            a=submit(name,'one','inspect',{});self.assertEqual(a,submit(name,'one','inspect',{}))
            with self.assertRaises(ValueError):submit(name,'one','inspect',{'changed':True})
            self.assertEqual(list(pending(name)),[a]);receipt(name,a,'completed');self.assertEqual(list(pending(name)),[])
    def test_running_receipt_never_replays_after_restart(self):
        with tempfile.TemporaryDirectory() as name:
            a=submit(name,'one','inspect',{});receipt(name,a,'running')
            with self.assertRaisesRegex(ValueError,'reconciliation'):list(pending(name))
    def test_arbitrary_code_and_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaises(ValueError):submit(name,'one','python',{'code':'x'})
            with self.assertRaises(ValueError):bounded_path(name,'../outside.blend')
    def test_contours_have_complete_uv_and_real_thickness_and_valid_bones(self):
        scene=meshes();names={b['name'] for b in rig_data()['bones']}
        self.assertGreater(len(scene),60)
        for part in scene:
            self.assertEqual(len(part['uvs']),sum(len(f) for f in part['faces']))
            self.assertGreater(max(p[1] for p in part['vertices'])-min(p[1] for p in part['vertices']),.01)
            self.assertIn(part['bone'],names)
            for uv in part['uvs']:self.assertTrue(all(0<=v<=1 for v in uv))
    def test_reference_bytes_change_diffuse_and_small_geometry_relief(self):
        from PIL import Image
        import boss_reference_authoring as author
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);a=root/'a.png';b=root/'b.png'
            Image.new('RGB',(3072,1536),(40,35,30)).save(a)
            Image.new('RGB',(3072,1536),(190,130,70)).save(b)
            first=prepare(root/'first',a);shape_a=meshes()[0]
            second=prepare(root/'second',b);shape_b=meshes()[0]
            self.assertNotEqual(first['atlas_sha256'],second['atlas_sha256'])
            self.assertNotEqual(shape_a['vertices'],shape_b['vertices'])
            self.assertFalse(second['automatic_reconstruction'])
        author.REFERENCE_PIXELS=None
    def test_tampered_pending_digest_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            a=submit(name,'one','inspect',{});a['data']={'bad':True}
            (Path(name)/'commands'/'one.json').write_text(json.dumps(a))
            with self.assertRaises(ValueError):list(pending(name))
    def test_acknowledgement_never_replays_or_relabels_failed_step(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);a=submit(root,'failed-one','inspect',{});b=submit(root,'later-two','inspect',{})
            prior=receipt(root,a,'failed',error='test error')
            (root/'blocked-command.json').write_text(json.dumps(prior))
            with self.assertRaises((ValueError,FileNotFoundError)):acknowledge_failure(root,'later-two')
            acknowledge_failure(root,'failed-one')
            self.assertFalse((root/'blocked-command.json').exists())
            self.assertEqual(json.loads((root/'receipts'/'failed-one.json').read_text())['status'],'failed')
            self.assertEqual(list(pending(root)),[b])

if __name__=='__main__':unittest.main()
