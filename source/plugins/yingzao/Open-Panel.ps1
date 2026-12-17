param([string]$DataRoot,[string]$ProjectId)
$ErrorActionPreference='Stop'
try {
 if($ProjectId -and $ProjectId -notmatch '^[a-f0-9]{32}$'){throw '项目编号无效。'}
 $runtime=Join-Path $PSScriptRoot 'runtime/Yingzao.exe'
 $arguments=@('--api-plugin-ui')
 if(Test-Path -LiteralPath $runtime){$executable=$runtime}
 else {
  $configPath=Join-Path $PSScriptRoot 'local-runtime.json'
  if(-not (Test-Path -LiteralPath $configPath)){throw '缺少完整运行时或本机开发运行时登记。'}
  $config=Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
  $executable=$config.python
  $arguments=@('-X','utf8',('"'+$config.launcher+'"'),'--api-plugin-ui')
  if(-not $DataRoot){$DataRoot=$config.data_root}
 }
 if($DataRoot){if(-not [IO.Path]::IsPathRooted($DataRoot)){throw '数据目录须为绝对路径。'};$arguments+=('"'+$DataRoot+'"')}
 if($ProjectId){if(-not $DataRoot){throw '打开指定任务须提供原数据目录。'};$arguments+=$ProjectId}
 Start-Process -FilePath $executable -ArgumentList $arguments -WindowStyle Hidden | Out-Null
}catch{[Console]::Error.WriteLine($_.Exception.Message);exit 1}
