"""Synthetic motion invariants, not a visual acceptance test."""
import unittest
import numpy as np
from PIL import Image
from title_theme_motion import prepare,frame,PROFILES,_warp

class ThemeMotionTests(unittest.TestCase):
    def test_flattened_purple_art_never_warps_castle_or_attached_foliage(self):
        y,x=np.mgrid[:160,:360];a=np.zeros((160,360,4),np.uint8)
        a[3:-3,3:-3,:3]=np.stack(((x*13)%100+80,(y*17)%60+15,(x*7+y*3)%110+100),axis=-1)[3:-3,3:-3]
        a[3:-3,3:-3,3]=255;s=prepare(Image.fromarray(a),'moon_royal')
        for i in range(20):
            self.assertTrue(np.array_equal(_warp(s,i*2*np.pi/20),a),'flattened castle, leaves and moon are not cloud geometry')
            result=np.array(frame(s,i/20));castle=(s['x']>.20)&(s['x']<.37)&(s['y']>.09)&(s['y']<.32)
            self.assertTrue(np.array_equal(result[castle],a[castle]),'castle pixels must remain stationary even under glow/particle layers')

    def test_red_material_flow_keeps_original_silhouette_and_alpha(self):
        a=np.zeros((80,160,4),np.uint8);a[8:70,10:150]=[220,30,40,255];a[20:35,125:155]=[180,20,30,90]
        s=prepare(Image.fromarray(a),'dragon_royal')
        for phase in np.linspace(0,2*np.pi,13):
            result=_warp(s,phase)
            self.assertTrue(np.array_equal(result[:,:,3],a[:,:,3]))
            self.assertTrue(np.array_equal(result[s['protected']],a[s['protected']]))

    def test_all_profiles_have_twenty_real_periodic_frames_and_lock_glyph_pixels(self):
        y,x=np.mgrid[:64,:128];a=np.zeros((64,128,4),np.uint8)
        a[:,:,:3]=np.stack(((x*17+y*3)%220+20,(x*3+y*11)%220+20,(x*7+y*13)%220+20),axis=-1)
        a[4:60,4:124,3]=255;source=Image.fromarray(a);before=source.tobytes()
        for profile in ('sword_energy','moon_mist','dragon_glow'):
            s=prepare(source,profile);frames=[np.array(frame(s,i/20)) for i in range(20)]
            self.assertEqual(len({f.tobytes() for f in frames}),20)
            self.assertEqual(frame(s,0).tobytes(),frame(s,1).tobytes())
            for f in frames:
                self.assertTrue(np.array_equal(f[:,:,3],a[:,:,3]))
                self.assertTrue(np.array_equal(f[s['protected']],a[s['protected']]))
        self.assertEqual(source.tobytes(),before)

    def test_premium_profiles_keep_glyphs_periodic_and_add_real_peripheral_motion(self):
        y,x=np.mgrid[:80,:160];a=np.zeros((80,160,4),np.uint8)
        a[8:72,12:148,:3]=[30,60,180];a[8:72,12:148,3]=255
        source=Image.fromarray(a);original=source.tobytes()
        for profile in ('sword_royal','moon_royal','dragon_royal'):
            s=prepare(source,profile);frames=[np.array(frame(s,i/20)) for i in range(20)]
            self.assertEqual(frame(s,0).tobytes(),frame(s,1).tobytes())
            self.assertEqual(len({f.tobytes() for f in frames}),20)
            for f in frames:
                self.assertTrue(np.array_equal(f[s['protected']],a[s['protected']]))
                self.assertEqual(f[0,:,3].max(),0);self.assertEqual(f[:,0,3].max(),0)
            self.assertTrue(any(np.any(f[:,:,3]!=a[:,:,3]) for f in frames))
        self.assertEqual(source.tobytes(),original)
