import tempfile,unittest
from pathlib import Path
from desktop_settings import read,update,operate
from types import SimpleNamespace
class DesktopSettingsTests(unittest.TestCase):
 def test_immediate_settings_validation_and_position_reset_do_not_touch_data(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);data=root/'memory';data.mkdir();(data/'keep').write_bytes(b'user')
   first=read(root);self.assertTrue(first['feed_enabled'])
   changed=update(root,dict(size=240,opacity=75,locked=True),expected_revision=0)
   self.assertEqual(read(root),changed)
   with self.assertRaises(ValueError):update(root,dict(size=20))
   with self.assertRaises(ValueError):update(root,dict(opacity=100),expected_revision=0)
   (root/'desktop-position.json').write_text('{"x":-10000,"y":400}')
   operate(SimpleNamespace(root=root),'reset_position')
   self.assertFalse((root/'desktop-position.json').exists());self.assertEqual((data/'keep').read_bytes(),b'user')
