import tempfile,unittest
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw
from title_keyframe_layer_composition import prepare,frame

class DirectKeyframeCompositionTests(unittest.TestCase):
    def test_actual_distinct_keys_supply_pixels_while_castle_remains_fixed(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);size=(160,80);keys=[]
            for i in range(4):
                im=Image.new('RGBA',size);ImageDraw.Draw(im).ellipse((8+i*3,10,145,72),fill=(70+i*35,50,180-i*20,220));p=root/f'key-{i}.png';im.save(p);keys.append(p)
            fg=Image.new('RGBA',size);ImageDraw.Draw(fg).rectangle((72,12,88,31),fill=(250,180,40,255));foreground=root/'fixed.png';fg.save(foreground)
            sheet=Image.new('RGBA',(144,96));d=ImageDraw.Draw(sheet)
            for r in range(4):
                for c in range(6):d.ellipse((c*24+5,r*24+6,c*24+17,r*24+18),fill=(190,15,50,255))
            particles=root/'particles.png';sheet.save(particles)
            state=prepare(keys,foreground,particles,root/'motion',size=size)
            for i,t in enumerate((0,.25,.5,.75)):
                actual=np.array(frame(state,t,particles=False));source=state['dynamic']['frames'][i];mask=(np.array(fg)[:,:,3]==0)&(source[:,:,3]>20)
                self.assertTrue((actual[mask]==source[mask]).all(),'Direct generated key pixels must enter output, not merely guide procedural motion')
            castle=np.array(fg)[:,:,3]==255
            for i in range(16):self.assertTrue((np.array(frame(state,i/16,particles=False))[castle]==np.array(fg)[castle]).all())
            self.assertEqual(frame(state,0).tobytes(),frame(state,1).tobytes())
            # Dedicated generated leaves retain one texture while their rooted
            # pose changes; unlike fog/leaf crossfades, no second outline source
            # is mixed into the same blade.
            leaf=Image.new('RGBA',size);ImageDraw.Draw(leaf).ellipse((12,35,40,47),fill=(160,80,210,255));leaf_file=root/'leaf.png';leaf.save(leaf_file)
            points=np.array([[[0,0],[159,0],[0,79],[159,79],[40,41],[12,41]]]*4,dtype=float)
            points[1,5]=[12,33];points[2,5]=[12,48];points[3,5]=[12,44]
            driver=dict(texture=leaf_file,pose_sources=keys,points=points.tolist(),fixed_indices=[0,1,2,3,4],control_authoring='Synthetic rooted mesh fixture only')
            rooted=prepare(keys,foreground,particles,root/'rooted',size=size,leaf_driver=driver)
            self.assertFalse(np.array_equal(np.array(frame(rooted,0,False))[33:50,10:42],np.array(frame(rooted,.25,False))[33:50,10:42]))
            self.assertTrue((np.array(frame(rooted,.25,False))[castle]==np.array(fg)[castle]).all())
            points[1,4]=[42,41];driver['points']=points.tolist()
            with self.assertRaisesRegex(ValueError,'roots must remain fixed'):
                prepare(keys,foreground,particles,root/'detached',size=size,leaf_driver=driver)
            with self.assertRaisesRegex(ValueError,'Repeated'):
                prepare([keys[0]]*4,foreground,particles,root/'invalid',size=size)

if __name__=='__main__':unittest.main()
