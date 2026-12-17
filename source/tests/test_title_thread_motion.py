import tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
from title_thread_motion import load_layers,frame,pose
from title_animation import render,inspect
class TitleThreadTests(unittest.TestCase):
 def fixture(self,root):
  for key in ('letters','gate','sword'):
   im=Image.new('RGBA',(320,180));d=ImageDraw.Draw(im)
   if key=='letters':
    for i in range(4):d.rectangle((5+i*80,30,65+i*80,160),outline='cyan',width=12)
   elif key=='sword':
    d.polygon([(4,90),(308,83),(318,90),(308,97)],fill='silver');d.rectangle((65,60,74,120),fill='gold')
   else:d.rectangle((60,20,260,130),fill='gold')
   im.save(root/(key+'.png'))
  return {key:root/(key+'.png') for key in ('letters','gate','sword')}
 def test_acceleration_stop_full_sword_and_sources_unchanged(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);paths=self.fixture(root);before={k:p.read_bytes() for k,p in paths.items()};layers=load_layers(paths,(320,180))
   self.assertEqual(layers['layout']['excluded_layers'],['gate']);w,h=layers['size']
   xs=[pose(t,w)['tip_x'] for t in (.15,.30,.45,.60)]
   self.assertGreater(xs[2]-xs[1],xs[1]-xs[0]);self.assertGreater(xs[3]-xs[2],xs[2]-xs[1])
   self.assertEqual(frame(layers,.85).tobytes(),frame(layers,.95).tobytes())
   self.assertGreaterEqual(round(pose(.95,w)['tip_x'])-layers['sword'].width,0)
   self.assertLessEqual(round(pose(.95,w)['tip_x']),w)
   self.assertEqual(before,{k:p.read_bytes() for k,p in paths.items()})
 def test_twenty_frame_nonloop_manifest_and_preview(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);paths=self.fixture(root)
   m=render(paths['letters'],root/'out',dict(frames=20,fps=10,flames=False,effect_style='sword_thread',loop=False),layer_sources=paths,variant=dict(id='thread',name='one-sword'))
   self.assertEqual(m['renderer'],'title-horizontal-sword-thread-1');self.assertFalse(m['loop']);self.assertEqual(m['excluded_layers'],['gate']);self.assertEqual(m['variant_id'],'thread');self.assertTrue(inspect(root/'out')['ok'])
