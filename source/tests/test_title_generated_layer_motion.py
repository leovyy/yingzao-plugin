import tempfile,unittest,hashlib
from pathlib import Path
from PIL import Image,ImageDraw
from title_generated_layer_motion import prepare,frame,_leaves

class GeneratedLayerMotionTests(unittest.TestCase):
    def test_fixed_castle_dynamic_mist_anchored_leaves_and_exact_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);paths={}
            for name in ('fog','foreground','leaves'):
                im=Image.new('RGBA',(128,64));d=ImageDraw.Draw(im)
                if name=='fog':d.ellipse((5,15,120,61),fill=(120,30,170,200))
                elif name=='foreground':d.rectangle((48,24,78,38),fill='gold');d.rectangle((20,5,25,15),fill='white')
                else:d.polygon([(30,48),(18,34),(19,45)],fill=(110,45,130,255))
                im.save(p/(name+'.png'));paths[name]=p/(name+'.png')
            sheet=Image.new('RGBA',(96,64));d=ImageDraw.Draw(sheet)
            for i in range(24):d.ellipse((i%6*16+3,i//6*16+3,i%6*16+13,i//6*16+13),fill=(190,30,70,255))
            sheet.save(p/'petals.png');paths['petals']=p/'petals.png';before={k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in paths.items()}
            s=prepare(paths,(128,64),[dict(root=[30,48],tip=[18,34],amplitude=3,phase=.1)])
            for t in [0,.13,.37,.62,.9]:
                result=frame(s,t);self.assertEqual(result.getpixel((60,30)),(255,215,0,255));self.assertEqual(_leaves(s,t).getpixel((30,48)),Image.open(paths['leaves']).getpixel((30,48)))
            self.assertNotEqual(frame(s,0).tobytes(),frame(s,.3).tobytes());self.assertEqual(frame(s,0).tobytes(),frame(s,1).tobytes())
            self.assertEqual(before,{k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in paths.items()})
