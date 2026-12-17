"""Real Windows PowerShell 5.1 and isolated Codex CLI package installation."""
import hashlib
import importlib.util
import json
import os
import queue
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest


SOURCE=Path(__file__).resolve().parents[1]
PLUGIN=SOURCE/'plugins/yingzao'
POWERSHELL=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
_cli=shutil.which('codex.exe')
_candidates=sorted((Path(os.environ.get('LOCALAPPDATA',''))/'OpenAI/Codex/bin').glob('*/codex.exe'),
                   key=lambda path:path.stat().st_mtime,reverse=True)
CLI=Path(_cli) if _cli else next(iter(_candidates),SOURCE/'missing-codex-fixture.exe')


def bundler():
    spec=importlib.util.spec_from_file_location('yingzao_distribution_bundler',PLUGIN/'scripts/build_bundle.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


@unittest.skipUnless(os.name=='nt' and POWERSHELL.is_file(),'Windows PowerShell 5.1 is required')
class PluginDistributionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);runtime=self.base/'frozen';runtime.mkdir()
        (runtime/'Yingzao.exe').write_bytes(b'EXPLICIT FAKE RUNTIME: do not launch')
        (runtime/'_internal/cv2/data').mkdir(parents=True)
        (runtime/'_internal/cv2/data/public.xml').write_bytes(b'<public-cascade/>')
        self.result=bundler().build_bundle(runtime,self.base/'解压插件-0.2.0')
        self.package=Path(self.result['directory'])
        keep=('SystemRoot','WINDIR','PATH','PATHEXT','TEMP','TMP','USERPROFILE','OS','COMSPEC',
              'PROGRAMFILES','PROCESSOR_ARCHITECTURE','HOMEDRIVE','HOMEPATH')
        self.env={key:value for key,value in os.environ.items() if key.upper() in {k.upper() for k in keep}}
        self.env.update(CODEX_HOME=str(self.base/'isolated-codex-home'),LOCALAPPDATA=str(self.base/'local-app-data'))
    def run_script(self,*arguments,ok=True):
        result=subprocess.run([str(POWERSHELL),'-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
            '-File',str(self.package/'Install-Plugin.ps1'),*map(str,arguments)],capture_output=True,env=self.env,timeout=60)
        stdout=result.stdout.decode('utf-8-sig',errors='replace');stderr=result.stderr.decode('utf-8-sig',errors='replace')
        if ok:self.assertEqual(result.returncode,0,stdout+'\n'+stderr)
        else:self.assertNotEqual(result.returncode,0,stdout+'\n'+stderr)
        return json.loads(stdout) if ok else stdout+'\n'+stderr
    def manifest(self):return json.loads((self.package/'BUNDLE_RESULT.json').read_text(encoding='utf-8'))
    def write_manifest(self,value):
        (self.package/'BUNDLE_RESULT.json').write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
    def hashes(self,root):
        return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}

    def host_plugin(self,catalog):
        # Inspect through the installed host parser from a separate empty
        # profile, where no plugin/runtime is installed. Never request MCP
        # inventory: this fixture's fake EXE must never be executed.
        env=dict(self.env,CODEX_HOME=str(self.base/'host-parser-home'))
        Path(env['CODEX_HOME']).mkdir()
        with tempfile.TemporaryFile() as stderr:
            process=subprocess.Popen([str(CLI),'app-server'],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,env=env)
            inbox=queue.Queue()
            def read():
                for line in process.stdout:
                    try:inbox.put(json.loads(line))
                    except ValueError:pass
            reader=threading.Thread(target=read,daemon=True);reader.start()
            def rpc(ident,method,params):
                process.stdin.write((json.dumps(dict(id=ident,method=method,params=params))+'\n').encode());process.stdin.flush()
                while True:
                    value=inbox.get(timeout=20)
                    if value.get('id')==ident:
                        self.assertNotIn('error',value)
                        return value['result']
            try:
                rpc(1,'initialize',dict(clientInfo=dict(name='yingzao-package-test',version='1'),capabilities=dict(experimentalApi=True)))
                process.stdin.write(b'{"method":"initialized","params":{}}\n');process.stdin.flush()
                return rpc(2,'plugin/read',dict(pluginName='yingzao',marketplacePath=str(catalog)))['plugin']
            finally:
                process.stdin.close();process.terminate();process.wait(timeout=5)
                reader.join(timeout=5);process.stdout.close()

    def test_dotted_version_archive_name_and_installers_are_complete(self):
        self.assertEqual(Path(self.result['zip']).name,'解压插件-0.2.0.zip')
        files={row['file'] for row in self.manifest()['files']}
        self.assertTrue({'Install-Plugin.ps1','安装映造插件.cmd','Open-Panel.ps1','打开映造看板.cmd'}<=files)
        self.assertTrue((PLUGIN/'Install-Plugin.ps1').read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertTrue((PLUGIN/'Open-Panel.ps1').read_bytes().startswith(b'\xef\xbb\xbf'))

    def test_panel_launcher_rejects_invalid_project_without_launching_runtime_or_models(self):
        result=subprocess.run([str(POWERSHELL),'-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
            '-File',str(self.package/'Open-Panel.ps1'),'-ProjectId','invalid-project'],capture_output=True,env=self.env,timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('项目编号无效',result.stderr.decode('utf-8-sig',errors='replace'))
        self.assertFalse(Path(self.env['CODEX_HOME']).exists())

    def test_verify_only_does_not_write_or_need_any_cli(self):
        before=self.hashes(self.base)
        result=self.run_script('-VerifyOnly','-CodexPath',str(self.base/'missing.exe'))
        self.assertTrue(result['verified']);self.assertFalse(result['writes_performed']);self.assertFalse(result['codex_invoked'])
        self.assertEqual(before,self.hashes(self.base))
        self.assertFalse(Path(self.env['CODEX_HOME']).exists());self.assertFalse(Path(self.env['LOCALAPPDATA']).exists())

    def test_windows_detection_does_not_depend_on_optional_os_environment(self):
        self.env.pop('OS',None)
        before=self.hashes(self.base)
        result=self.run_script('-VerifyOnly','-CodexPath',str(self.base/'missing.exe'))
        self.assertTrue(result['verified'])
        self.assertFalse(result['writes_performed']);self.assertFalse(result['codex_invoked'])
        self.assertEqual(before,self.hashes(self.base))

    def test_ps51_verify_works_with_inherited_current_shell_module_path(self):
        # A pwsh7 parent can pass a module path that lacks the PS5 script
        # implementation of Get-FileHash. The shipped installer uses .NET
        # streaming SHA256 and must not change the caller's module settings.
        env=os.environ.copy();env.update(CODEX_HOME=self.env['CODEX_HOME'],LOCALAPPDATA=self.env['LOCALAPPDATA'])
        before=self.hashes(self.base)
        result=subprocess.run([str(POWERSHELL),'-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
            '-File',str(self.package/'Install-Plugin.ps1'),'-VerifyOnly'],capture_output=True,env=env,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr.decode('utf-8-sig',errors='replace'))
        self.assertTrue(json.loads(result.stdout.decode('utf-8-sig'))['verified'])
        self.assertEqual(before,self.hashes(self.base))

    def test_corrupted_file_is_rejected_without_installation(self):
        (self.package/'mcp.json').write_text('{}',encoding='utf-8')
        self.assertIn('校验失败',self.run_script('-VerifyOnly',ok=False))
        self.assertFalse(Path(self.env['CODEX_HOME']).exists())

    def test_private_or_unlisted_files_are_rejected(self):
        file=self.package/'api-settings.json';file.write_text('SYNTHETIC NEVER A KEY')
        self.assertIn('私人数据',self.run_script('-VerifyOnly',ok=False));file.unlink()
        file=self.package/'extra.txt';file.write_text('unlisted')
        self.assertIn('未列入',self.run_script('-VerifyOnly',ok=False))

    def test_manifest_traversal_and_case_duplicate_are_rejected(self):
        manifest=self.manifest();changed=json.loads(json.dumps(manifest));changed['files'][0]['file']='../escape.txt';self.write_manifest(changed)
        self.assertIn('无效相对路径',self.run_script('-VerifyOnly',ok=False))
        changed=json.loads(json.dumps(manifest));duplicate=dict(changed['files'][0]);duplicate['file']=duplicate['file'].upper();changed['files'].append(duplicate);self.write_manifest(changed)
        self.assertIn('重复',self.run_script('-VerifyOnly',ok=False))

    def test_junction_is_rejected_without_following_or_modifying_target(self):
        target=self.base/'outside-target';target.mkdir();sentinel=target/'keep.txt';sentinel.write_text('not part of package')
        junction=self.package/'linked'
        quote=lambda p:"'"+str(p).replace("'","''")+"'"
        result=subprocess.run([str(POWERSHELL),'-NoProfile','-NonInteractive','-Command',
            'New-Item -ItemType Junction -Path '+quote(junction)+' -Value '+quote(target)+' | Out-Null'],
            capture_output=True,stdin=subprocess.DEVNULL,env=self.env,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr)
        try:self.assertIn('链接',self.run_script('-VerifyOnly',ok=False))
        finally:os.rmdir(junction)
        self.assertEqual(sentinel.read_text(),'not part of package')

    @unittest.skipUnless(CLI.is_file(),'This integration fixture requires the installed Codex CLI')
    def test_real_cli_default_install_is_idempotent_and_keeps_data_outside_cache(self):
        Path(self.env['CODEX_HOME']).mkdir()
        self.env['PATH']=str(CLI.parent)+os.pathsep+self.env.get('PATH','')
        before=self.hashes(self.package)
        result=self.run_script()
        self.assertTrue(result['installed']);self.assertTrue(result['enabled']);self.assertFalse(result['runtime_started'])
        target=Path(result['plugin_source']);self.assertTrue(target.is_dir())
        plugin=self.host_plugin(target.parent.parent/'.agents/plugins/marketplace.json')
        self.assertEqual(plugin['mcpServers'],['yingzao_api'])
        self.assertFalse(plugin.get('skills'));self.assertTrue(plugin['mcpServers'])
        self.assertEqual(target.parent.parent,Path(self.env['LOCALAPPDATA'])/'Yingzao/plugin-marketplace')
        self.assertEqual(list(target.parent.glob('.stage-*')),[])
        installed_before=self.hashes(target)
        again=self.run_script('-CodexPath',CLI)
        self.assertTrue(again['version_directory_reused']);self.assertEqual(installed_before,self.hashes(target))
        self.assertEqual(before,self.hashes(self.package))
        self.assertFalse((Path(self.env['LOCALAPPDATA'])/'Yingzao/plugin-data').exists())
        self.assertFalse(result['current_chat_tools_verified'])

    @unittest.skipUnless(CLI.is_file(),'This integration fixture requires the installed Codex CLI')
    def test_cli_is_discovered_in_desktop_local_app_data_without_path_entry(self):
        Path(self.env['CODEX_HOME']).mkdir()
        folder=Path(self.env['LOCALAPPDATA'])/'OpenAI/Codex/bin/fixture-version';folder.mkdir(parents=True)
        local_cli=folder/'codex.exe';shutil.copy2(CLI,local_cli)
        self.env['PATH']=str(POWERSHELL.parent)+os.pathsep+str(POWERSHELL.parents[2])
        result=self.run_script()
        self.assertEqual(result['codex_path'],str(local_cli))

    @unittest.skipUnless(CLI.is_file(),'This integration fixture requires the installed Codex CLI')
    def test_existing_marketplace_other_plugins_old_versions_and_custom_data_are_preserved(self):
        Path(self.env['CODEX_HOME']).mkdir()
        market=self.base/'现有 市场';catalog=market/'.agents/plugins/marketplace.json';catalog.parent.mkdir(parents=True)
        for name,version in [('old-yingzao','0.1.0'),('other','1.0.0')]:
            folder=market/'plugins'/name;folder.mkdir(parents=True)
            (folder/'plugin.json').write_text(json.dumps({'name':'yingzao' if name=='old-yingzao' else 'other','version':version}),encoding='utf-8')
        old=market/'plugins/old-yingzao/user-preserved.txt';old.write_text('keep previous version',encoding='utf-8')
        other={'name':'other','source':{'source':'local','path':'./plugins/other'},'category':'Productivity'}
        catalog.write_text(json.dumps({'name':'yingzao-local','custom':'must stay','plugins':[
            other,{'name':'yingzao','source':{'source':'local','path':'./plugins/old-yingzao'},'customEntry':'keep'}]}),encoding='utf-8')
        before=self.hashes(self.package);data=self.base/'共享 项目/data'
        result=self.run_script('-CodexPath',CLI,'-MarketplaceRoot',market,'-DataRoot',data)
        newer=json.loads(catalog.read_text(encoding='utf-8-sig'))
        self.assertEqual(newer['custom'],'must stay');self.assertEqual(newer['plugins'][0],other)
        self.assertEqual(newer['plugins'][1]['customEntry'],'keep');self.assertEqual(old.read_text(),'keep previous version')
        config=json.loads((Path(result['plugin_source'])/'mcp.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(config['mcpServers']['yingzao_api']['command'],'./runtime/Yingzao.exe')
        self.assertEqual(config['$schema'],'https://agent-plugins.org/schemas/1.0.0/mcp.schema.json')
        self.assertEqual(config['mcpServers']['yingzao_api']['args'],['--api-plugin-mcp',str(data)])
        self.assertEqual(before,self.hashes(self.package));self.assertFalse(data.exists())
        self.assertIn('不会覆盖',self.run_script('-CodexPath',CLI,'-MarketplaceRoot',market,'-DataRoot',self.base/'different-data',ok=False))
        self.assertEqual(newer,json.loads(catalog.read_text(encoding='utf-8-sig')))


if __name__=='__main__':unittest.main()
