"""Actual sampler/lock invariants. These are not aesthetic acceptance tests."""
import unittest
import numpy as np
from PIL import Image
from original_material_transfer import render

class OriginalMaterialTests(unittest.TestCase):
    def test_original_alpha_light_boxes_and_every_outside_pixel_remain_exact(self):
        a=np.zeros((80,160,4),np.uint8);a[10:70,10:150]=[220,150,40,255]
        a[15:25,15:145]=[15,100,240,120]
        a[30:40,30:45]=[250,25,10,255]
        a[45:52,100:112]=[255,250,245,255]
        a[0:5,:,0:3]=[17,39,81]  # Hidden RGB is part of the preservation contract.
        b=a.copy();b[10:70,10:150,:3]=[245,190,65]
        original=Image.fromarray(a);donor=Image.fromarray(b);before=original.tobytes()
        output,mask,protected,proof=render(original,donor,[160,80],[[8,8,152,72]],[[60,25,80,60]])
        out=np.array(output);selected=np.array(mask)>0;locks=np.array(protected)>0
        self.assertGreater(proof['changed_pixels'],100)
        self.assertTrue(np.array_equal(out[~selected],a[~selected]))
        self.assertTrue(np.array_equal(out[locks],a[locks]))
        self.assertTrue(np.array_equal(out[:,:,3],a[:,:,3]))
        self.assertEqual(original.tobytes(),before)
        self.assertTrue(proof['protected_rgba_unchanged']);self.assertEqual(proof['source_scale'],1)

    def test_empty_metal_matte_cannot_be_reported_as_a_successful_repair(self):
        source=Image.new('RGBA',(100,60),(20,30,220,255))
        with self.assertRaisesRegex(ValueError,'没有足够'):render(source,source,[100,60],[[0,0,100,60]],[[0,0,10,10]])

    def test_explicit_restore_only_retains_original_and_does_not_claim_material_refinement(self):
        a=np.zeros((40,80,4),np.uint8);a[:,:,:3]=[19,31,57];a[5:35,5:75]=[240,30,10,128]
        original=Image.fromarray(a);donor=Image.new('RGBA',original.size,'gold')
        out,mask,protected,proof=render(original,donor,[80,40],[],[[0,0,80,40]],True)
        self.assertEqual(out.tobytes(),original.tobytes());self.assertEqual(mask.getextrema(),(0,0));self.assertEqual(protected.getextrema(),(255,255))
        self.assertFalse(proof['material_refinement_claimed']);self.assertTrue(proof['original_reference_restored'])
