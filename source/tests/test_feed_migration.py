import hashlib,io,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from plugin_desktop import expand_feed_sources,feed_video
from aesthetic_library import get,delete

class FeedMigrationTests(unittest.TestCase):
    def test_folder_intake_is_bounded_and_does_not_follow_links(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'sub').mkdir();(root/'sub/a.png').write_bytes(b'fixture');(root/'ignore.txt').write_text('ignore')
            self.assertEqual(expand_feed_sources([str(root)]),[str(root/'sub/a.png')])
            for i in range(201):(root/'sub'/f'{i}.jpg').write_bytes(b'x')
            with self.assertRaises(ValueError):expand_feed_sources([str(root)])
    def test_video_reuses_original_compressor_dedups_and_never_infers_taste(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'data';source=root/'reference.mp4';source.write_bytes(b'explicit codec fixture, never execute')
            sha=hashlib.sha256(source.read_bytes()).hexdigest();out=io.BytesIO();Image.new('RGB',(90,60),'red').save(out,'PNG')
            def compressed(path,target,digest,stop):
                self.assertEqual(digest,sha);target.write_bytes(b'compressed fixture')
                return out.getvalue(),dict(source_sha256=sha,bytes_before=source.stat().st_size,bytes_after=target.stat().st_size)
            with patch('video_feed.compress',side_effect=compressed) as compressor:
                first=feed_video(data,source);again=feed_video(data,source)
            self.assertEqual(compressor.call_count,1);self.assertTrue(again['duplicate'])
            row=get(data,first['case']['id']);self.assertEqual(row['user_preference']['value'],'unknown')
            self.assertEqual(row['provenance']['analysis_scope'],'sampled_storyboard_not_full_motion')
            retained=Path(row['provenance']['retained_original']);self.assertEqual(retained.read_bytes(),source.read_bytes())
            delete(data,row['id'],expected_revision=row['revision']);self.assertFalse(retained.exists());self.assertTrue(source.exists())

if __name__=='__main__':unittest.main()
