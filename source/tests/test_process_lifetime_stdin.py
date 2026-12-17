"""Windows stdin must stay idle without blocking native DLL initialization."""
import json,os,queue,subprocess,sys,tempfile,threading,unittest
from pathlib import Path

@unittest.skipUnless(os.name=='nt','Windows CRT/ReadFile interaction')
class StdinNativeImportTests(unittest.TestCase):
    def test_idle_pipe_allows_numpy_and_preserves_fragmented_utf8_and_shutdown(self):
        script=r'''
import json,sys,threading,time
from process_lifetime import Lifetime
ready=threading.Event();finished=threading.Event()
class Input:
    def fileno(self):
        fd=sys.stdin.fileno();ready.set();return fd
lifetime=Lifetime(sys.argv[1],'api-plugin-mcp')
def consume():
    rows=[]
    for line in lifetime.lines(Input(),1024):
        rows.append(json.loads(line))
        if len(rows)==2:
            print(json.dumps(rows,ensure_ascii=False),flush=True);finished.set();return
threading.Thread(target=consume,daemon=True).start()
assert ready.wait(3)
time.sleep(.1)
import numpy,cv2
print('native-ready',flush=True)
assert finished.wait(10)
lifetime.close()
print('closed-with-host-stdin-open',flush=True)
'''
        with tempfile.TemporaryDirectory() as folder:
            env=os.environ.copy();env['PYTHONPATH']=str(Path(__file__).resolve().parents[1])+os.pathsep+str(Path(__file__).resolve().parents[2]/'.venv/Lib/site-packages')
            p=subprocess.Popen([sys.executable,'-X','utf8','-c',script,folder],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            values=queue.Queue()
            def read():
                for line in p.stdout:values.put(line.decode('utf-8').strip())
            threading.Thread(target=read,daemon=True).start()
            try:
                self.assertEqual(values.get(timeout=15),'native-ready','NumPy blocked while host stdin was idle')
                payload=(json.dumps({'name':'剑开天门'},ensure_ascii=False)+'\n'+json.dumps({'name':'夜袭寡妇村'},ensure_ascii=False)+'\n').encode('utf-8')
                # Split in the middle of the first non-ASCII code point.
                split=payload.index('剑'.encode('utf-8'))+1
                p.stdin.write(payload[:split]);p.stdin.flush();p.stdin.write(payload[split:]);p.stdin.flush()
                self.assertEqual(json.loads(values.get(timeout=5)),[{'name':'剑开天门'},{'name':'夜袭寡妇村'}])
                self.assertEqual(values.get(timeout=5),'closed-with-host-stdin-open')
                self.assertEqual(p.wait(timeout=5),0)
            finally:
                p.stdin.close()
                if p.poll() is None:p.terminate();p.wait(timeout=5)
                p.stdout.close();p.stderr.close()
