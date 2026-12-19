# 开源仓库的插件市场位于仓库根目录。
"""Exercise native settings discovery while a clean installation is still downloading."""
import json,os,queue,shutil,subprocess,tempfile,threading,time,unittest
from pathlib import Path
SOURCE=Path(__file__).resolve().parents[1]
PUBLIC=SOURCE.parent/'plugins/yingzao'
PS=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'

@unittest.skipUnless(os.name=='nt' and PS.is_file(),'Windows PowerShell 5.1 required')
class PluginBootstrapTests(unittest.TestCase):
 def test_native_settings_are_available_before_slow_failed_download(self):
  with tempfile.TemporaryDirectory() as folder:
   base=Path(folder);plugin=base/'plugin';shutil.copytree(PUBLIC,plugin);home=base/'home';data=base/'data'
   # No real network, no installed runtime and no user configuration in this fixture.
   release=home/'release-download'
   (plugin/'scripts/Update-Yingzao.ps1').write_text("param($HomePath,$DataPath)\nAdd-Content -LiteralPath (Join-Path $HomePath 'fixture-downloads.txt') -Value $PID\n$release=Join-Path $HomePath 'release-download'\n$deadline=[DateTime]::UtcNow.AddSeconds(60)\nwhile(-not(Test-Path -LiteralPath $release) -and [DateTime]::UtcNow -lt $deadline){Start-Sleep -Milliseconds 100}\nthrow 'Fixture download unavailable'\n",encoding='utf-8-sig')
   process=subprocess.Popen([str(PS),'-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(plugin/'scripts/Serve-Setup.ps1'),'-HomePath',str(home),'-DataPath',str(data)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
   inbox=queue.Queue()
   def reader():
    for line in process.stdout:
     try:inbox.put(json.loads(line))
     except ValueError:inbox.put({'bad_stdout':line.decode(errors='replace')})
   thread=threading.Thread(target=reader,daemon=True);thread.start();ident=0
   def rpc(method,params=None):
    nonlocal ident
    ident+=1;value=dict(jsonrpc='2.0',id=ident,method=method)
    if params is not None:value['params']=params
    process.stdin.write((json.dumps(value)+'\n').encode());process.stdin.flush()
    reply=inbox.get(timeout=15)
    self.assertNotIn('bad_stdout',reply)
    if method=='server/discover':
     self.assertEqual(reply.get('error',{}).get('code'),-32601);return reply
    self.assertNotIn('error',reply)
    self.assertEqual(reply['id'],ident);return reply['result']
   try:
    started=time.monotonic();discovery=rpc('server/discover',{})
    self.assertEqual(discovery['error']['code'],-32601)
    initialized=rpc('initialize',dict(protocolVersion='2025-11-25',capabilities={},clientInfo={'name':'settings-fixture','version':'1'}))
    self.assertIn('openai/settings',initialized['capabilities']['extensions'])
    tools=rpc('tools/list',{})['tools'];self.assertTrue(any(t['name']=='plugin_setup_retry' for t in tools));self.assertTrue({'plugin_create','plugin_aesthetics','plugin_workflow'}<={t['name'] for t in tools})
    self.assertNotIn('plugin_desktop',{t['name'] for t in tools})
    settings=rpc('tools/call',{'name':'plugin_settings_read','arguments':{}})['structuredContent']
    self.assertTrue(settings['layout'][0]['items']);self.assertFalse(release.exists())
    self.assertFalse((home/'current.json').exists())
    # Codex opens a separate MCP connection for the native settings page.
    requests=[dict(id=1,method='initialize',params={'protocolVersion':'2025-11-25','capabilities':{}}),
              dict(id=2,method='tools/call',params={'name':'plugin_settings_read','arguments':{}})]
    other=subprocess.run(process.args,input=b''.join((json.dumps(dict(jsonrpc='2.0',**msg))+'\n').encode() for msg in requests),capture_output=True,timeout=12,check=True)
    replies=[json.loads(line) for line in other.stdout.splitlines()]
    self.assertEqual(replies[1]['result']['structuredContent']['layout'][0]['items'][0]['tool'],'plugin_setup_retry')
    release.write_text('Installer may finish only after settings were read',encoding='utf-8')
    deadline=time.monotonic()+7
    while time.monotonic()<deadline:
     state=home/'bootstrap-state.json'
     if state.exists() and json.loads(state.read_text(encoding='utf-8'))['state']=='failed':break
     time.sleep(.1)
    self.assertEqual(json.loads(state.read_text(encoding='utf-8'))['state'],'failed')
    self.assertEqual(len((home/'fixture-downloads.txt').read_text().splitlines()),1)
    final=rpc('tools/call',{'name':'plugin_settings_read','arguments':{}})['structuredContent']
    self.assertIn('Fixture download unavailable',final['layout'][0]['title']);self.assertTrue(final['layout'][0]['items'])
    self.assertEqual(rpc('tools/call',{'name':'plugin_status','arguments':{}})['structuredContent']['state'],'failed')
   finally:
    release.write_text('Release fixture downloader during cleanup',encoding='utf-8')
    process.stdin.close()
    try:process.wait(timeout=5)
    except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
    errors=process.stderr.read().decode('utf-8',errors='replace');thread.join(timeout=2);process.stdout.close();process.stderr.close()
   self.assertEqual(process.returncode,0,errors)

