"""Saved folders are real, task-bound, read-only and safe to open."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from production_store import ProductionStore
from plugin_artifacts import locations,open_folder


class PluginArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=SimpleNamespace(root=Path(self.temp.name),store=ProductionStore(self.temp.name))
        self.pid=self.app.store.create('独立素材')['id']
        file=self.app.store.directory(self.pid)/'design/test.png';file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(b'fixture')
        self.app.store.change(self.pid,lambda p:p['design_versions'].append(dict(id='a'*32,file='design/test.png',sha256=hashlib.sha256(b'fixture').hexdigest())))

    def test_real_project_and_artifact_directories_without_calls(self):
        with patch('robot.Provider.call',side_effect=AssertionError('no model')):
            result=locations(self.app,self.pid)
        artifact=result['artifacts'][0]
        self.assertEqual(artifact['folder_path'],str(self.app.store.directory(self.pid)/'design'))
        self.assertEqual(artifact['file_name'],'test.png')
        self.assertTrue(Path(result['project_folder']['path']).is_dir())

    def test_open_only_known_current_folder_id(self):
        folder=locations(self.app,self.pid)['artifacts'][0]['folder_id']
        with patch('plugin_artifacts.os.startfile',create=True) as launch,patch('plugin_artifacts.os.name','nt'):
            result=open_folder(self.app,self.pid,folder)
            launch.assert_called_once();self.assertEqual(result['status'],'launch_accepted');self.assertFalse(result['shown'])
            with self.assertRaises(ValueError):open_folder(self.app,self.pid,'0'*64)
            with self.assertRaises(ValueError):open_folder(self.app,self.pid,'C:/Windows')
        other=self.app.store.create('第二个任务')['id']
        with self.assertRaises(ValueError):open_folder(self.app,other,folder)

    def test_deleted_file_does_not_remain_as_openable_artifact_folder(self):
        current=locations(self.app,self.pid);folder=current['artifacts'][0]['folder_id']
        Path(current['artifacts'][0]['file_path']).unlink()
        self.assertEqual(locations(self.app,self.pid)['artifacts'],[])
        with self.assertRaises(ValueError):open_folder(self.app,self.pid,folder)

    def test_recorded_exports_only_and_no_outside_paths(self):
        export=self.app.root/'creative-delivery'/self.pid/'revision'/'作品.zip';export.parent.mkdir(parents=True);export.write_bytes(b'fixture')
        self.app.store.change(self.pid,lambda p:p.update(creative_deliveries=[dict(archive=str(export))],task_review=dict(archive=str(self.app.root/'secret.zip'))))
        kinds=[r['kind'] for r in locations(self.app,self.pid)['folders']]
        self.assertIn('delivery',kinds);self.assertNotIn('review',kinds)

    def test_traversal_record_does_not_expose_outside_file(self):
        self.app.store.change(self.pid,lambda p:p['design_versions'][0].update(file='../secret.txt'))
        self.assertEqual(locations(self.app,self.pid)['artifacts'],[])

    def test_model_and_vfx_saved_files_have_real_folders(self):
        self.app.store.add_asset(self.pid,dict(name='模型',prompt='模型',kind='icon',size='256x256'))
        aid=self.app.store.get(self.pid)['assets'][0]['id']
        for relative in ('model/object.glb','vfx/manifest.json'):
            file=self.app.store.directory(self.pid)/relative;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(b'fixture')
        self.app.store.change(self.pid,lambda p:p['assets'][0].update(model_outputs=[dict(glb='model/object.glb')],vfx_outputs=[dict(manifest='vfx/manifest.json')]))
        rows=locations(self.app,self.pid)['artifacts']
        self.assertTrue(any(r['kind']=='model' and r['file_name']=='object.glb' for r in rows))
        self.assertTrue(any(r['kind']=='vfx' and r['file_name']=='manifest.json' for r in rows))

    def test_symlink_or_reparse_directory_rejected(self):
        from plugin_artifacts import _inside
        with patch('plugin_artifacts.Path.is_symlink',return_value=True):
            with self.assertRaises(ValueError):_inside(self.app.store.directory(self.pid),self.app.store.root)
