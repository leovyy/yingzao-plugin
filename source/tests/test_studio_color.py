import unittest
from PIL import Image
from genesis_studio import modify

class StudioColorTest(unittest.TestCase):
    # 用灰阶和半透明像素验证明暗、边界及旧调用的默认行为。
    def test_color_protection(self):
        base=Image.new('RGBA',(256,3))
        for x in range(256):base.putpixel((x,1),(x,x,x,128))
        spec=dict(box=[0,1,256,2],rgb=[30,174,225])
        original,_=modify(base,spec,None)
        self.assertEqual(original.getpixel((80,1)),(30,174,225,128))
        tint,_=modify(base,dict(spec,blend='tint',protect=[[40,1,50,2]]),None)
        self.assertEqual(tint.getpixel((45,1)),base.getpixel((45,1)))
        self.assertNotEqual(tint.getpixel((80,1)),base.getpixel((80,1)))
        self.assertEqual(tint.getchannel('A').tobytes(),base.getchannel('A').tobytes())
        for x in range(256):
            self.assertLessEqual(abs(tint.convert('L').getpixel((x,1))-x),1)
        half,_=modify(base,dict(spec,strength=50),None)
        self.assertLessEqual(abs(half.getpixel((80,1))[0]-55),1)
        for bad in [dict(strength=101),dict(strength=0),dict(strength=True),dict(blend='bad')]:
            with self.assertRaises(ValueError):modify(base,dict(spec,**bad),None)


    def test_radial_mask(self):
        base=Image.new('RGBA',(280,160),(80,80,80,255))
        spec=dict(box=[10,10,270,150],rgb=[180,200,80],shape='radial')
        _,mask=modify(base,spec,None)
        self.assertEqual(mask.getpixel((140,80)),255)
        self.assertEqual(mask.getpixel((15,15)),0)
        self.assertGreater(mask.getpixel((220,80)),0)
        self.assertLess(mask.getpixel((220,80)),255)
        with self.assertRaises(ValueError):modify(base,dict(spec,shape='unknown'),None)
