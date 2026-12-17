import unittest
import numpy as np
from boss_volume_authoring import meshes
from boss_skeleton_binding import euler
from qijimu_bmd import _rotation

class VolumeTests(unittest.TestCase):
    def test_new_parts_are_solid_with_per_part_uv_and_continuous_anatomy(self):
        parts=meshes();self.assertGreater(len(parts),100)
        lookup={p['name']:p for p in parts}
        for part in parts:
            self.assertEqual(len(part['uvs']),sum(map(len,part['faces'])))
            vertices=np.array(part['vertices']);extent=np.ptp(vertices,axis=0)
            self.assertGreater(extent.min(),.015)
            self.assertTrue(np.isfinite(vertices).all())
            self.assertTrue(all(0<=u<=1 and 0<=v<=1 for u,v in part['uvs']))
        for left,right in [('Arm_L','Elbow_L'),('Elbow_L','Forearm_L'),('Thigh_L','Knee_L'),('Knee_L','Calf_L')]:
            a=np.array(lookup['YZ_Volume_'+left]['vertices']);b=np.array(lookup['YZ_Volume_'+right]['vertices'])
            self.assertTrue(np.all(a.max(axis=0)>=b.min(axis=0)) and np.all(b.max(axis=0)>=a.min(axis=0)))
    def test_matrix_euler_roundtrip_for_retarget(self):
        for angle in [(0,0,0),(.2,-.6,1.1),(-1.7,.8,-2.4)]:
            source=_rotation(angle);self.assertTrue(np.allclose(_rotation(euler(source)),source,atol=1e-7))

if __name__=='__main__':unittest.main()
