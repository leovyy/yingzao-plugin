import tempfile,unittest
from pathlib import Path
from desktop_settings import read,update
from types import SimpleNamespace
class DesktopSettingsTests(unittest.TestCase):
 def test_old_visibility_is_never_exposed_or_reactivated(self):
  # 即使老用户开启了角色，迁移也只接受仍有效的参考分析设置。
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)
   (root/'desktop-settings.json').write_text('{"visible":true,"size":170,"analysis_concurrency":5,"revision":2}')
   first=read(root)
   self.assertNotIn('visible',first)
   self.assertEqual(first['analysis_concurrency'],5)
   with self.assertRaises(ValueError):update(root,dict(visible=True))
   with self.assertRaises(ValueError):update(root,dict(analysis_concurrency=9))
   with self.assertRaises(ValueError):update(root,dict(auto_analyze=True),expected_revision=0)
   self.assertEqual(update(root,dict(auto_analyze=False),2),read(root))
