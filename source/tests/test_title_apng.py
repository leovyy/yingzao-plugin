import tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
from title_apng import assemble

class StreamingApngTests(unittest.TestCase):
    def test_streamed_frames_keep_rgba_timing_and_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);paths=[];expected=[];durations=[67,66,67,67,66,67,67,66]
            for i in range(8):
                im=Image.new('RGBA',(40,24),(13,21,34,0));ImageDraw.Draw(im).rectangle((i*3,5,i*3+10,18),fill=(200,70,120,100+i*20));im.save(p/f'{i}.png');paths.append(p/f'{i}.png');expected.append(im.tobytes())
            result=assemble(paths,p/'loop.png',durations,True);self.assertEqual(result['reencoded_frames'],0)
            with Image.open(p/'loop.png') as im:
                self.assertEqual(im.n_frames,8);self.assertEqual(im.info['loop'],0)
                for i,rgba in enumerate(expected):
                    im.seek(i);self.assertEqual(im.convert('RGBA').tobytes(),rgba);self.assertEqual(im.info['duration'],durations[i])
            assemble(paths,p/'once.png',durations,False)
            with Image.open(p/'once.png') as im:self.assertEqual(im.info['loop'],1)

    def test_changed_canvas_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);Image.new('RGBA',(32,16)).save(p/'a.png');Image.new('RGBA',(32,17)).save(p/'b.png')
            with self.assertRaisesRegex(ValueError,'canvas'):
                assemble([p/'a.png',p/'b.png'],p/'invalid.png',[100,100])
