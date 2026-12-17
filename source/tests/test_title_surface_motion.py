import unittest
import numpy as np
from title_surface_motion import setup,frame


class TitleSurfaceMotionTests(unittest.TestCase):
    def fixture(self):
        a=np.zeros((100,180,4),dtype=np.float32)
        a[30:75,15:165]=[1,.18,.025,1]
        a[40:65,35:145]=[1,.9,.6,1]
        a[42:63:3,38:142:3,:3]=[.85,.65,.30]
        return a
    def test_source_fire_and_glyph_surface_both_move_without_glyph_coverage_drift(self):
        a=self.fixture();original=a.copy();s=setup(a)
        x=np.array(frame(a,s,0));y=np.array(frame(a,s,.27))
        glyph=(s['face']>.95)&(a[:,:,3]==1)
        flame=s['motion']>.5
        self.assertTrue(np.array_equal(a,original))
        self.assertTrue(np.all(x[glyph,3]==255));self.assertTrue(np.all(y[glyph,3]==255))
        self.assertGreater(np.abs(x[glyph,:3].astype(float)-y[glyph,:3]).mean(),1)
        self.assertGreater(np.abs(x[flame].astype(float)-y[flame]).mean(),1)
        self.assertEqual(x.shape,a.shape)
    def test_transport_is_periodic_and_transparent_padding_stays_transparent(self):
        a=self.fixture();s=setup(a)
        self.assertTrue(np.array_equal(np.array(frame(a,s,0)),np.array(frame(a,s,1))))
        self.assertTrue((np.array(frame(a,s,.4))[0,:,3]==0).all())
        frames=[np.array(frame(a,s,i/20)) for i in range(20)]
        differences=[np.abs(frames[(i+1)%20].astype(float)-f).mean() for i,f in enumerate(frames)]
        self.assertLessEqual(differences[-1],max(differences[:-1])*1.25)

if __name__=='__main__':unittest.main()
