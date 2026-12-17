import unittest
import numpy as np
from PIL import Image,ImageDraw
from title_landmark_motion import frame,inverse_map,_shape

class AnatomyMorphTests(unittest.TestCase):
    def test_persistent_painted_dragon_uses_one_texture_and_retains_selected_peak(self):
        size=(80,48);images=[Image.new('RGBA',size,c) for c in ('red','green','gold')]
        points=np.array([[ (0,0),(79,0),(79,47),(0,47),(35,24)],[(0,0),(79,0),(79,47),(0,47),(42,20)],[(0,0),(79,0),(79,47),(0,47),(30,27)]],float)
        peak=frame(images,points,[0,.3,.7],.7,texture_source=2)
        self.assertEqual(peak.tobytes(),images[2].tobytes())
        mid=np.array(frame(images,points,[0,.3,.7],.2,texture_source=2));active=mid[:,:,3]>250
        self.assertTrue((mid[active,:3]==[255,215,0]).all(),'Other generated key poses guide geometry without crossfading foreign texture')
        self.assertEqual(frame(images,points,[0,.3,.7],0,texture_source=2).tobytes(),frame(images,points,[0,.3,.7],1,texture_source=2).tobytes())

    def test_shared_anatomy_keeps_one_moving_eye_instead_of_crossfade_doubles(self):
        size=(160,80);images=[];points=[]
        anchors=[(0,0),(159,0),(159,79),(0,79)]
        for x in (45,75,55):
            image=Image.new('RGBA',size);ImageDraw.Draw(image).ellipse((x-4,34,x+4,42),fill=(255,180,40,255));images.append(image);points.append(anchors+[(x,38)])
        out=np.asarray(frame(images,points,[0,.35,.7],.175));alpha=out[:,:,3]
        # Aligned samples form one eye near the shared intermediate landmark,
        # rather than leaving half-strength original eyes at x45 and x75.
        self.assertLess(np.count_nonzero(alpha[:,40:50]>40),10)
        self.assertLess(np.count_nonzero(alpha[:,72:80]>40),10)
        active=np.where(alpha>160)[1];self.assertGreater(len(active),15);self.assertLess(active.max()-active.min(),12)

    def test_exact_generated_keyframes_and_periodic_loop_are_retained(self):
        images=[Image.new('RGBA',(48,32),c) for c in ('red','green','blue')];points=[[(0,0),(47,0),(47,31),(0,31)]]*3
        for t,image in zip([0,.3,.7],images):self.assertEqual(frame(images,points,[0,.3,.7],t).tobytes(),image.tobytes())
        self.assertEqual(frame(images,points,[0,.3,.7],1).tobytes(),images[0].tobytes())

    def test_hidden_rgb_does_not_bleed_and_coordinate_curve_is_continuous(self):
        size=(80,48);clean=[];dirty=[];anchors=[(0,0),(79,0),(79,47),(0,47),(35,24)];points=np.array([anchors,anchors,anchors],float)
        for colour in ((255,0,0),(0,255,0),(0,0,255)):
            image=Image.new('RGBA',size);ImageDraw.Draw(image).rectangle((30,19,40,29),fill=colour+(255,));clean.append(image)
            arr=np.array(image);arr[arr[:,:,3]==0,:3]=[210,0,255];dirty.append(Image.fromarray(arr))
        self.assertEqual(frame(clean,points,[0,.3,.7],.2).tobytes(),frame(dirty,points,[0,.3,.7],.2).tobytes())
        points[1,-1]=[42,20];points[2,-1]=[30,27]
        a=_shape(points,[0,.3,.7],.3-1e-6)[3];b=_shape(points,[0,.3,.7],.3+1e-6)[3]
        self.assertLess(np.abs(a-b).max(),.001)

if __name__=='__main__':unittest.main()
