import json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw
from title_atlas import layout
from title_scene_delivery import package
from title_animation import inspect,sha

class TitleAtlasTests(unittest.TestCase):
    def test_48_native_frames_keep_resolution_in_two_bounded_pages(self):
        pages=layout(48,(1920,832))
        self.assertEqual([p['count'] for p in pages],[36,12])
        self.assertTrue(all(p['columns']*1920<=8192 and p['rows']*832<=8192 for p in pages))
        with self.assertRaises(ValueError):layout(48,(8193,832))

    def test_multi_page_roundtrip_and_runtime_archive_include_every_page(self):
        with tempfile.TemporaryDirectory() as tmp,patch('title_atlas.MAX_EXTENT',64):
            root=Path(tmp);paths=[]
            for i in range(48):
                im=Image.new('RGBA',(16,16));ImageDraw.Draw(im).rectangle((2,2,13,13),fill=(i*5,40,180,255));p=root/f'input-{i}.png';im.save(p);paths.append(p)
            result=package(paths,root/'delivery',dict(frames=48,fps=24,loop=False,flames=False),source_sha256=sha(paths[0]),provenance={'kind':'actual small fixture'})
            folder=Path(result['folder']);spec=json.loads((folder/'atlas.json').read_text('utf-8'))
            self.assertEqual(len(spec['meta']['pages']),3);self.assertEqual(len(spec['frames']),48)
            self.assertTrue(inspect(folder)['atlas_roundtrip'])
            with zipfile.ZipFile(result['runtime_archive']) as z:
                runtime=json.loads(z.read('runtime.json'))
                for p in spec['meta']['pages']:
                    self.assertIn(p['image'],z.namelist());self.assertIn(p['data'],z.namelist())
                    self.assertEqual(runtime['files'][p['image']],sha(folder/p['image']))
            # A later page is verified as strictly as the first, not skipped.
            (folder/'atlas-001.png').write_bytes((folder/'atlas.png').read_bytes())
            with self.assertRaisesRegex(ValueError,'像素|指纹'):inspect(folder)
