"""Synthetic registration/flow/anchor tests; never art or motion acceptance."""
import tempfile,unittest,hashlib
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw
from title_generated_motion import prepare,frame

class GeneratedMotionTests(unittest.TestCase):
    def test_invisible_rgb_cannot_drive_the_motion(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);groups=[[],[]]
            for group in range(2):
                for i in range(3):
                    im=Image.new('RGBA',(96,48),((240-i*40,20+i*70,180,0) if group else (0,0,0,0)));ImageDraw.Draw(im).ellipse((10+i*8,15,29+i*8,35),fill=(180,80,200,230));path=p/f'g{group}-{i}.png';im.save(path);groups[group].append(path)
            states=[prepare(paths[0],paths,[0,.33,.66],{},p/f'prepared-{i}') for i,paths in enumerate(groups)]
            for t in [.1,.45,.8]:self.assertEqual(frame(states[0],t).tobytes(),frame(states[1],t).tobytes())

    def test_actual_keyframe_flow_keeps_only_named_anchor_fixed_and_loops(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);paths=[]
            source=Image.new('RGBA',(128,64));d=ImageDraw.Draw(source);d.rectangle((52,4,62,20),fill='gold');source.save(p/'source.png')
            for i in range(4):
                im=source.copy();d=ImageDraw.Draw(im);d.ellipse((12+i*8,33,30+i*8,52),fill=(160,55,190,230));im.save(p/f'k{i}.png');paths.append(p/f'k{i}.png')
            before=[hashlib.sha256(f.read_bytes()).hexdigest() for f in paths]
            s=prepare(p/'source.png',paths,[0,.25,.5,.75],dict(locked_polygons=[[[52,4],[62,4],[62,20],[52,20]]]),p/'prepared')
            frames=[np.array(frame(s,i/30)) for i in range(30)];original=np.array(source)
            for out in frames:self.assertTrue(np.array_equal(out[5:20,53:62],original[5:20,53:62]))
            self.assertGreater(len({f.tobytes() for f in frames}),25)
            self.assertFalse(np.array_equal(frames[0][30:55],frames[5][30:55]),'fixing a castle must not freeze the whole mist layer')
            self.assertEqual(frame(s,0).tobytes(),frame(s,1).tobytes())
            self.assertEqual(before,[hashlib.sha256(f.read_bytes()).hexdigest() for f in paths])

    def test_mismatched_generated_canvas_is_not_silently_distorted(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);Image.new('RGBA',(128,64)).save(p/'source.png');Image.new('RGBA',(80,80)).save(p/'square.png')
            with self.assertRaisesRegex(ValueError,'aspect'):
                prepare(p/'source.png',[p/'square.png']*3,[0,.3,.6],{},p/'out')
