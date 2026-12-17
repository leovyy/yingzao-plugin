import unittest,numpy as np
from PIL import Image,ImageDraw
from title_anatomical_mesh import frame,triangles

class AnatomicalMeshTests(unittest.TestCase):
    def setUp(self):
        self.images=[]
        for color in [(255,10,20,255),(20,40,255,255)]:
            im=Image.new('RGBA',(20,20));ImageDraw.Draw(im).rectangle((4,4,15,15),fill=color);self.images.append(im)
        a=np.array([(0,0),(20,0),(0,20),(20,20),(5,5),(15,5),(8,9),(13,13)],float);b=a.copy();b[6,1]+=2;b[7,1]+=3
        self.points=np.array([a,b]);self.faces=triangles(self.points.mean(axis=0),(20,20))

    def test_loop_and_actual_key_pixels_are_exact(self):
        self.assertEqual(frame(self.images,self.points,[0,.5],0,self.faces).tobytes(),self.images[0].tobytes())
        self.assertEqual(frame(self.images,self.points,[0,.5],1,self.faces).tobytes(),self.images[0].tobytes())
        self.assertEqual(frame(self.images,self.points,[0,.5],.5,self.faces).tobytes(),self.images[1].tobytes())

    def test_intermediate_surface_does_not_dissolve_two_silhouettes(self):
        for t,expected in [(.10,(255,10,20)),(.40,(20,40,255))]:
            pixels=np.array(frame(self.images,self.points,[0,.5],t,self.faces));visible=pixels[:,:,3]>20
            self.assertTrue(visible.any());self.assertTrue(np.all(pixels[:,:,:3][visible]==expected))
            self.assertEqual(int(pixels[0,0,3]),0)
