import unittest,tempfile
from pathlib import Path
from PIL import Image,ImageDraw
from title_resonance_motion import load_layers,frame,glyph_frame,sword_pose
from title_animation import render,inspect
class TitleResonanceTests(unittest.TestCase):
 def test_vertical_thrust_accelerates_then_holds(self):
  poses=[sword_pose(t,720) for t in (.20,.25,.30,.35,.40,.45,.50)]
  self.assertTrue(all(p['x_offset']==0 and p['rotation']==0 for p in poses))
  distances=[poses[i+1]['tip_y']-poses[i]['tip_y'] for i in range(3)]
  self.assertGreater(distances[1],distances[0]);self.assertGreater(distances[2],distances[1])
  self.assertAlmostEqual(poses[3]['tip_y'],poses[-1]['tip_y'])
 def fixture(self,folder):
  letters=Image.new('RGBA',(320,180));d=ImageDraw.Draw(letters)
  for i in range(4):d.polygon([(12+i*80,80),(55+i*80,75),(65+i*80,125),(15+i*80,130)],fill=(235,240,245,255))
  gate=Image.new('RGBA',letters.size);d=ImageDraw.Draw(gate);d.rectangle((60,20,150,100),fill=(30,80,110,255));d.rectangle((170,20,260,100),fill=(30,80,110,255))
  sword=Image.new('RGBA',letters.size);d=ImageDraw.Draw(sword);d.polygon([(80,140),(180,30),(190,45)],fill='white');d.line((164,30,200,55),fill='gold',width=8);d.line((185,36,209,10),fill='navy',width=7)
  for key,im in [('letters',letters),('gate',gate),('sword',sword)]:im.save(folder/(key+'.png'))
  return {k:folder/(k+'.png') for k in ('letters','gate','sword')}
 def test_four_glyphs_deform_and_actual_sword_manifest(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);paths=self.fixture(root);layers=load_layers(paths,(320,180));self.assertEqual(len(layers['glyphs']),4)
   for g in layers['glyphs']:
    first,_=glyph_frame(g,0);hit,_=glyph_frame(g,.4);self.assertNotEqual(first.tobytes(),hit.tobytes())
   m=render(paths['letters'],root/'result',dict(frames=20,fps=10,flames=False,effect_style='sword_gate'),layer_sources=paths)
   self.assertEqual(m['renderer'],'title-sword-glyph-resonance-1');self.assertEqual(set(m['layer_sources']),set(paths));self.assertTrue(inspect(root/'result')['ok'])

 def test_full_height_source_is_explicitly_contained_without_clipping(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);paths=self.fixture(root)
   letters=Image.new('RGBA',(320,180));draw=ImageDraw.Draw(letters)
   for i in range(4):draw.rectangle((i*80+3,1,i*80+72,178),fill=(230,245,255,255))
   letters.save(paths['letters']);original=paths['letters'].read_bytes()
   layers=load_layers(paths,(320,180));layout=layers['layout']['letters']
   self.assertLess(layout['uniform_scale'],1);self.assertEqual(layout['source_alpha_rect'],[3,1,313,179])
   for g in layers['glyphs']:
    self.assertGreaterEqual(g['x'],0);self.assertGreaterEqual(g['y'],0)
    self.assertLessEqual(g['x']+g['image'].width,layers['size'][0])
    self.assertLessEqual(g['y']+g['image'].height,layers['size'][1])
   self.assertEqual(paths['letters'].read_bytes(),original)
