"""Equivalent path spelling preserves ownership; links still cannot bypass it."""
import ctypes,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from production_store import ProductionStore
from plugin_artifacts import _inside,locations

class PathIdentityTests(unittest.TestCase):
 def test_store_resolves_root_before_persisting_project_paths(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'sub').mkdir();alias=root/'sub/..'
   store=ProductionStore(alias);self.assertEqual(store.root,root.resolve()/'projects')
   pid=store.create('path identity')['id'];self.assertTrue(store.directory(pid).is_relative_to(root.resolve()))
   self.assertEqual(ProductionStore(root).get(pid)['id'],pid)
 def test_equivalent_root_spelling_does_not_hide_artifacts(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'sub').mkdir();file=root/'kept.txt';file.write_text('retained')
   self.assertEqual(_inside(file,root/'sub/..'),file.resolve())
   with self.assertRaises(ValueError):_inside(file,root/'sub')
 def test_inside_symlink_is_rejected_even_when_target_is_inside(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);target=root/'actual';target.mkdir();(target/'kept.txt').write_text('unchanged');link=root/'alias'
   try:link.symlink_to(target,target_is_directory=True)
   except OSError as exc:self.skipTest('Symlink privilege unavailable: '+str(exc))
   try:
    with self.assertRaises(ValueError):_inside(link/'kept.txt',root)
    self.assertEqual((target/'kept.txt').read_text(),'unchanged')
   finally:link.unlink()
 @unittest.skipUnless(os.name=='nt','Windows short paths only')
 def test_windows_short_root_and_long_file_refer_to_same_project(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder).resolve();get=ctypes.windll.kernel32.GetShortPathNameW
   get.argtypes=[ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_uint];get.restype=ctypes.c_uint
   buffer=ctypes.create_unicode_buffer(32768);length=get(str(root),buffer,len(buffer))
   if not length or Path(buffer.value)==root:self.skipTest('Volume does not provide a distinct 8.3 alias')
   alias=Path(buffer.value);store=ProductionStore(alias);pid=store.create('short alias')['id']
   file=store.directory(pid)/'design/preview.png';file.parent.mkdir(parents=True);file.write_bytes(b'owned fixture')
   store.change(pid,lambda p:p['design_versions'].append(dict(id='a'*32,file='design/preview.png')))
   rows=locations(SimpleNamespace(root=alias,store=store),pid)
   self.assertEqual(rows['artifacts'][0]['file_path'],str(file));self.assertEqual(_inside(file,alias/'projects'),file)
