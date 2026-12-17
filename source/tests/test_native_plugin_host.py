# 开源仓库的插件市场位于仓库根目录。
"""Use the installed Codex parser and real MCP client, not a manual placeholder replacement."""
import json,os,queue,shutil,subprocess,tempfile,threading,unittest
from pathlib import Path
from tests.test_plugin_distribution import CLI
SOURCE=Path(__file__).resolve().parents[1]
PUBLIC=SOURCE.parent/'plugins/yingzao'

class NativeManifestTests(unittest.TestCase):
    def test_both_distribution_layers_use_portable_root_and_mcp_schemas(self):
        for plugin in (PUBLIC,SOURCE/'plugins/yingzao'):
            manifest=json.loads((plugin/'plugin.json').read_text(encoding='utf-8'))
            mcp=json.loads((plugin/'mcp.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['$schema'],'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json')
            self.assertEqual(mcp['$schema'],'https://agent-plugins.org/schemas/1.0.0/mcp.schema.json')
            self.assertEqual(manifest['version'],json.loads((plugin/'.codex-plugin/plugin.json').read_text(encoding='utf-8'))['version'])
            self.assertFalse(mcp['mcpServers']['yingzao_api']['command'].startswith('${'))

    @unittest.skipUnless(os.name=='nt' and CLI.is_file(),'Installed Codex CLI required for actual native MCP initialization')
    def test_actual_codex_expands_root_and_discovers_native_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();market=root/'market';plugin=market/'plugins/yingzao';plugin.mkdir(parents=True)
            shutil.copy2(PUBLIC/'plugin.json',plugin/'plugin.json');(plugin/'.codex-plugin').mkdir();shutil.copy2(PUBLIC/'.codex-plugin/plugin.json',plugin/'.codex-plugin/plugin.json')
            catalog=market/'.agents/plugins/marketplace.json';catalog.parent.mkdir(parents=True);catalog.write_text(json.dumps(dict(name='yingzao-native-fixture',plugins=[dict(name='yingzao',source={'source':'local','path':'./plugins/yingzao'},policy={'installation':'AVAILABLE','authentication':'ON_USE'})])),encoding='utf-8')
            mcp=json.loads((PUBLIC/'mcp.json').read_text(encoding='utf-8'));server=mcp['mcpServers']['yingzao_api'];server['command']='powershell.exe';server['args']=['-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File','${PLUGIN_ROOT}/fixture.ps1']
            (plugin/'mcp.json').write_text(json.dumps(mcp),encoding='utf-8')
            script="""$ErrorActionPreference='Stop'
while($null -ne ($line=[Console]::ReadLine())){
 $r=$line|ConvertFrom-Json;$value=@{}
 switch($r.method){
 'initialize' {$value=@{protocolVersion=$r.params.protocolVersion;serverInfo=@{name='native-settings-fixture';version='1.0.0'};capabilities=@{tools=@{};experimental=@{'openai/settings'=@{readTool='settings_read';updateTool='settings_update'}}}}}
 'tools/list' {$value=@{tools=@(@{name='settings_read';description='Read settings';inputSchema=@{type='object';properties=@{}};annotations=@{readOnlyHint=$true}},@{name='settings_update';description='Update settings';inputSchema=@{type='object';properties=@{}}})}}
 'resources/list' {$value=@{resources=@()}}
 'resources/templates/list' {$value=@{resourceTemplates=@()}}
 }
 if($null -ne $r.id){[Console]::Out.WriteLine((@{jsonrpc='2.0';id=$r.id;result=$value}|ConvertTo-Json -Depth 15 -Compress))}
}
"""
            (plugin/'fixture.ps1').write_text(script,encoding='utf-8-sig')
            env=dict(os.environ,CODEX_HOME=str(root/'empty-codex-home'))
            Path(env['CODEX_HOME']).mkdir()
            for args in (['plugin','marketplace','add',str(market),'--json'],['plugin','add','yingzao@yingzao-native-fixture','--json']):
                result=subprocess.run([str(CLI),*args],env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=45)
                self.assertEqual(result.returncode,0,result.stderr.decode('utf-8',errors='replace'))
            process=subprocess.Popen([str(CLI),'app-server'],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL);inbox=queue.Queue()
            def read():
                for line in process.stdout:
                    try:inbox.put(json.loads(line))
                    except ValueError:pass
            thread=threading.Thread(target=read,daemon=True);thread.start();ident=0
            def rpc(method,params):
                nonlocal ident
                ident+=1;process.stdin.write((json.dumps(dict(id=ident,method=method,params=params))+'\n').encode());process.stdin.flush()
                while True:
                    response=inbox.get(timeout=30)
                    if response.get('id')==ident:self.assertNotIn('error',response);return response['result']
            try:
                rpc('initialize',dict(clientInfo={'name':'native-settings-test','version':'1'},capabilities={'experimentalApi':True}));process.stdin.write(b'{"method":"initialized"}\n');process.stdin.flush()
                rows=rpc('mcpServerStatus/list',dict(serverName='yingzao_api',detail='full'))['data'];self.assertEqual(len(rows),1)
                row=rows[0];self.assertIsNone(row['toolsError']);self.assertEqual(row['serverInfo']['name'],'native-settings-fixture')
                self.assertEqual(row['serverCapabilities']['experimental']['openai/settings']['readTool'],'settings_read')
                self.assertEqual(set(row['tools']),{'settings_read','settings_update'})
            finally:
                process.terminate();process.wait(timeout=8);thread.join(timeout=2);process.stdin.close();process.stdout.close()
