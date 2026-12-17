import unittest,tempfile
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw
from title_layer_motion import load_layers,frame
from title_animation import render,inspect
class TitleLayerMotionTests(unittest.TestCase):
 def test_independent_gates_and_locked_letters_roundtrip(self):
  with tempfile.TemporaryDirectory() as tmp:
   folder=Path(tmp);letters=Image.new('RGBA',(160,100));d=ImageDraw.Draw(letters);d.rectangle((30,72,130,90),fill=(240,245,250,255));letters.save(folder/'letters.png')
   gates=Image.new('RGBA',letters.size);d=ImageDraw.Draw(gates);d.rectangle((48,12,77,65),fill=(20,90,130,255));d.rectangle((82,12,112,65),fill=(20,90,130,255));gates.save(folder/'gate.png')
   paths={k:folder/(k+'.png') for k in ('letters','gate')};layers=load_layers(paths,letters.size)
   closed=frame(layers,0);opened=frame(layers,.5)
   offset=layers['source_offset'][0]
   self.assertEqual(closed.crop((30+offset,72,130+offset,90)).tobytes(),opened.crop((30+offset,72,130+offset,90)).tobytes())
   self.assertNotEqual(closed.crop((30,12,130,65)).tobytes(),opened.crop((30,12,130,65)).tobytes())
   m=render(paths['letters'],folder/'delivery',dict(frames=20,fps=10,flames=False,effect_style='sword_gate'),layer_sources=paths)
   self.assertEqual(m['renderer'],'title-layered-sword-gate-1');self.assertEqual(set(m['layer_sources']),set(paths));self.assertEqual(m['source_rect'],[0,0,*layers['size']]);self.assertTrue(inspect(folder/'delivery')['ok'])
 def test_reject_size_mismatch(self):
  with tempfile.TemporaryDirectory() as tmp:
   folder=Path(tmp)
   for key,size in [('letters',(160,100)),('gate',(80,100))]:
    im=Image.new('RGBA',size);ImageDraw.Draw(im).rectangle((1,1,30,30),fill='white');im.save(folder/(key+'.png'))
   with self.assertRaises(ValueError):load_layers({k:folder/(k+'.png') for k in ('letters','gate')},(160,100))

 def test_snapshot_tracks_both_layer_fingerprints(self):
  import json,copy
  from types import SimpleNamespace
  from animation_surface import snapshot
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);pid='a'*32;folder=root/'creative-delivery'/pid/'title-fixture';folder.mkdir(parents=True)
   for key in ('letters','gate'):
    im=Image.new('RGBA',(160,100));ImageDraw.Draw(im).rectangle((30,30,120,70),fill='white');im.save(root/(key+'.png'))
   paths={k:root/(k+'.png') for k in ('letters','gate')}
   m=render(paths['letters'],folder/'output',dict(frames=20,fps=10,flames=False,effect_style='sword_gate'),layer_sources=paths)
   folder=folder/'output';spec=m['contract'];assets=[dict(id=k,current_version=k,versions=[dict(id=k,sha256=m['layer_sources'][k]['sha256'])]) for k in ('letters','gate')]
   project=dict(id=pid,input_revision=1,design_versions=[],design_version=None,settings=dict(title_animation=spec),assets=assets,title_layer_composition=dict(letters='letters',gate='gate'),title_animations=[dict(key='b'*24,folder=str(folder),archive=str(folder/'称号动画.zip'),input_revision=1,source_sha256=m['source_sha256'])])
   app=SimpleNamespace(root=root)
   self.assertIsNotNone(snapshot(app,pid,project)['current'])
   project['assets'][1]['versions'][0]['sha256']='0'*64
   self.assertIsNone(snapshot(app,pid,project)['current'])
