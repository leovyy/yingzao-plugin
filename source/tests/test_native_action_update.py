import copy,math,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from blender_native_actions import validate_update
class NativeActionUpdateTests(unittest.TestCase):
 def setUp(self):
  self.headers={'walk':dict(index=2,frames=2,locked=True)}
  self.data=dict(rig_sha256='a'*64,before_sha256='b'*64,updates=[dict(name='walk',header=self.headers['walk'].copy(),poses=[[[[0.,0.,0.],[0.,0.,0.]]],[[[0.,0.,.1],[.1,0.,0.]]]])])
 def test_valid_fixed_numeric_keys(self):self.assertIs(validate_update(self.data,['root'],self.headers),self.data)
 def reject(self,change):
  data=copy.deepcopy(self.data);change(data)
  with self.assertRaises(ValueError):validate_update(data,['root'],self.headers)
 def test_reject_changed_native_header(self):self.reject(lambda d:d['updates'][0]['header'].update(locked=False))
 def test_reject_missing_native_frame(self):self.reject(lambda d:d['updates'][0]['poses'].pop())
 def test_reject_unknown_action(self):self.reject(lambda d:d['updates'][0].update(name='run'))
 def test_reject_arbitrary_script(self):self.reject(lambda d:d.update(script='bpy.ops.wm.quit_blender()'))
 def test_reject_nan(self):self.reject(lambda d:d['updates'][0]['poses'][0][0][0].__setitem__(0,float('nan')))
 def test_reject_infinity(self):self.reject(lambda d:d['updates'][0]['poses'][0][0][1].__setitem__(0,float('inf')))
 def test_reject_large_translation(self):self.reject(lambda d:d['updates'][0]['poses'][0][0][0].__setitem__(0,21))
 def test_reject_boolean(self):self.reject(lambda d:d['updates'][0]['poses'][0][0][1].__setitem__(0,True))
 def test_reject_duplicate(self):self.reject(lambda d:d['updates'].append(copy.deepcopy(d['updates'][0])))
if __name__=='__main__':unittest.main()
