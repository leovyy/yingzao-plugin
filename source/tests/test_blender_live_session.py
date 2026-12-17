import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from blender_live_session import active_sessions,ensure_available,launch,LiveSessionOpen

class BlenderLiveSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.output=self.root/'models'/'candidate';self.output.mkdir(parents=True)
    def receipt(self,**kwargs):
        data=dict(pid=42,started=123,live=True,directory=str(self.output),scene_file=str(self.output/'model.blend'))
        data.update(kwargs);(self.output/'local-process.json').write_text(json.dumps(data))
    def test_open_window_refuses_second_start_preserving_source(self):
        self.receipt();before=(self.output/'local-process.json').read_bytes()
        with patch('blender_live_session._process_state',return_value=(True,123)),patch('blender_live_session.subprocess.Popen') as process:
            with self.assertRaises(LiveSessionOpen) as error:
                launch(['blender.exe'],self.root,self.output,visible=True,stdout=None)
            self.assertEqual(error.exception.session['pid'],42);process.assert_not_called()
        self.assertEqual((self.output/'local-process.json').read_bytes(),before)
    def test_dead_or_recycled_pid_does_not_block(self):
        self.receipt()
        for state in ((False,None),(True,456)):
            with patch('blender_live_session._process_state',return_value=state):self.assertEqual(active_sessions(self.root),[])
    def test_unknown_process_is_not_assumed_closed(self):
        self.receipt()
        with patch('blender_live_session._process_state',return_value=(None,None)):
            with self.assertRaises(LiveSessionOpen):ensure_available(self.root)
    def test_headless_receipt_does_not_count_as_live_window(self):
        self.receipt(live=False,visible=False)
        with patch('blender_live_session._process_state') as process:
            self.assertEqual(active_sessions(self.root),[]);process.assert_not_called()
    def test_new_owned_window_registers_pid_and_creation_stamp(self):
        with patch('blender_live_session._process_state',return_value=(True,123)),patch('blender_live_session.subprocess.Popen') as process:
            process.return_value.pid=42
            launch(['blender.exe'],self.root,self.output,visible=True,stdout=None)
        marker=json.loads((self.root/'model-live-session.json').read_text())
        self.assertEqual(marker['started'],123);self.assertEqual(marker['pid'],42)
        with patch('blender_live_session._process_state',return_value=(True,123)):
            self.assertEqual(len(active_sessions(self.root)),1)

if __name__=='__main__':unittest.main()
