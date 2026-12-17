import tempfile,unittest,json,zipfile,math
from pathlib import Path
from PIL import Image,ImageDraw
from title_scene_delivery import package,_same_visible_rgba
from title_animation import sha

class TitleSceneDeliveryTests(unittest.TestCase):
    def test_webp_checkpoint_ignores_only_invisible_rgb_without_relaxing_alpha_or_visible_pixels(self):
        a=Image.new('RGBA',(8,8),(0,0,0,0));b=Image.new('RGBA',(8,8),(200,30,40,0));self.assertTrue(_same_visible_rgba(a,b))
        b.putpixel((3,3),(200,30,40,1));self.assertFalse(_same_visible_rgba(a,b))
        a.putpixel((3,3),(200,30,40,1));self.assertTrue(_same_visible_rgba(a,b))
        b.putpixel((3,3),(201,30,40,1));self.assertFalse(_same_visible_rgba(a,b))

    def test_recovery_reuses_verified_encoded_frames_and_rejects_changed_pixels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);paths=[]
            for i in range(8):
                x=round(20+12*math.sin(2*math.pi*i/8));p=root/f'input-{i}.png';im=Image.new('RGBA',(64,32));ImageDraw.Draw(im).ellipse((x,5,x+12,20),fill=(90,180,240,255));im.save(p);paths.append(p)
            args=dict(settings=dict(frames=8,fps=15,loop=True,flames=False),source_sha256=sha(paths[0]),provenance=dict(kind='synthetic actual checkpoint'))
            first=package(paths,root/'original',**args);again=package(paths,root/'recovered',resume_from=root/'original',auxiliary_archive=False,**args)
            for i in range(8):self.assertEqual(sha(root/'original'/f'frame-{i:04}.png'),sha(root/'recovered'/f'frame-{i:04}.png'))
            self.assertEqual(again['compression']['files']['frame-0000.png']['engine'],'reused-verified-encoded-png')
            self.assertIsNone(again['archive']);self.assertFalse((root/'recovered/称号动画.zip').exists())
            with zipfile.ZipFile(again['runtime_archive']) as archive:self.assertIn('atlas.png',archive.namelist())
            self.assertTrue(again['technical']['atlas_roundtrip'])
            Image.new('RGBA',(64,32),'red').save(root/'original/frame-0000.png')
            with self.assertRaisesRegex(ValueError,'Checkpoint PNG differs'):
                package(paths,root/'rejected',resume_from=root/'original',**args)

    def test_actual_rendered_pixels_and_one_shot_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);paths=[]
            for i in range(8):
                p=root/f'actual-{i}.png';image=Image.new('RGBA',(64,32));ImageDraw.Draw(image).rectangle((i*3,8,i*3+12,20),fill=(90,180,240,255));image.save(p);paths.append(p)
            before=[sha(p) for p in paths]
            result=package(paths,root/'delivery',dict(frames=8,fps=10,loop=False,flames=False,effect_style='sword_thread'),source_sha256=sha(paths[-1]),provenance=dict(kind='fixture_actual_rendered_frames'))
            self.assertTrue(result['technical']['atlas_roundtrip']);self.assertFalse(result['loop'])
            self.assertEqual(before,[sha(p) for p in paths])
            with zipfile.ZipFile(result['runtime_archive']) as archive:self.assertFalse(json.loads(archive.read('runtime.json'))['loop'])
            for i,p in enumerate(paths):
                with Image.open(p) as a,Image.open(Path(result['folder'])/f'frame-{i:04}.png') as b:self.assertEqual(a.convert('RGBA').tobytes(),b.convert('RGBA').tobytes())
            with self.assertRaisesRegex(ValueError,'overwrite'):
                package(paths,root/'delivery',dict(frames=8,fps=10,loop=False,flames=False,effect_style='sword_thread'),source_sha256=sha(paths[-1]),provenance={})

    def test_wrong_count_rejects_before_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'delivery'
            with self.assertRaisesRegex(ValueError,'count'):
                package([],folder,dict(frames=20),source_sha256='a'*64,provenance={})
            self.assertFalse(folder.exists())
