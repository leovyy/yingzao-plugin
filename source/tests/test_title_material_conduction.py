import tempfile,unittest
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw
from title_material_conduction import prepare,frame

class MaterialConductionTests(unittest.TestCase):
    def test_light_follows_real_stroke_body_preserving_alpha_geometry_and_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'art.png';im=Image.new('RGBA',(320,120));draw=ImageDraw.Draw(im);rects=[];contacts=[]
            for i in range(4):
                x=40+i*65;draw.rectangle((x,15,x+35,104),fill=(30,100,155,255));draw.line((x+12,20,x+20,100),fill=(210,155,40,255),width=3)
                rects.append([x,15,36,90]);contacts.append([x+18,60])
            draw.rectangle((10,57,307,62),fill=(60,170,200,255));im.save(p);before=p.read_bytes();base=np.array(im)
            state=prepare(p,sword_polygon=[[10,57],[307,57],[307,62],[10,62]],glyph_rects=rects,contacts=contacts)
            rendered=[np.array(frame(state,i/19)) for i in range(20)]
            self.assertEqual(p.read_bytes(),before)
            self.assertTrue(all(np.array_equal(a[:,:,3],base[:,:,3]) for a in rendered))
            self.assertTrue(all(np.array_equal(a[base[:,:,3]==0],base[base[:,:,3]==0]) for a in rendered))
            self.assertTrue(all(np.array_equal(a,base) for a in rendered[-3:]))
            self.assertGreater(len({a.tobytes() for a in rendered}),10)
            self.assertEqual(len(state['metadata']),4)

    def test_requires_four_real_glyph_annotations(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'art.png';Image.new('RGBA',(50,50)).save(p)
            with self.assertRaisesRegex(ValueError,'Four'):
                prepare(p,sword_polygon=[],glyph_rects=[],contacts=[])
