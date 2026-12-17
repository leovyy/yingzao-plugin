param([switch]$VerifyOnly,[string]$CodexPath,[string]$MarketplaceRoot,[string]$DataRoot)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
function Hash-File([string]$Path) {
 $stream=[IO.File]::OpenRead($Path)
 try {$hash=[Security.Cryptography.SHA256]::Create();try{return ([BitConverter]::ToString($hash.ComputeHash($stream))).Replace('-','').ToLowerInvariant()}finally{$hash.Dispose()}}finally{$stream.Dispose()}
}
function Private-Path([string]$Path) {
 $value=$Path.ToLowerInvariant()
 $value=$value.Replace('runtime/_internal/cv2/data/','runtime/_internal/cv2/cascade/')
 return $value -match '(^|/)(data|plugin-data|projects|host-inbox|logs|\.local|\.env[^/]*|api-settings\.json|app-settings\.json|desktop-settings\.json|team-cloud\.json|cloud-sync-settings\.json)(/|$)' -or $value -match '\.(sqlite3?|db|key|pem|pfx)$'
}
function File-List([string]$Root) {
 foreach($item in Get-ChildItem -LiteralPath $Root -Force) {
  if(($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0){throw '插件包含链接，未安装。'}
  if($item.PSIsContainer){File-List $item.FullName}else{$item}
 }
}
try {
 if([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT){throw '此插件包需要 Windows。'}
 $package=[IO.Path]::GetFullPath($PSScriptRoot)
 $reportPath=Join-Path $package 'BUNDLE_RESULT.json'
 if(-not (Test-Path -LiteralPath $reportPath)){throw '缺少 BUNDLE_RESULT.json；请先构建完整插件包。'}
 $report=Get-Content -LiteralPath $reportPath -Raw -Encoding UTF8 | ConvertFrom-Json
 $expected=@{}
 foreach($row in $report.files) {
  $rel=[string]$row.file
  if(-not $rel -or $rel.Contains('\') -or $rel -match '(^/|:|(^|/)\.\.?(/|$)|//)' -or $rel -eq 'BUNDLE_RESULT.json'){throw '清单包含无效相对路径。'}
  if($expected.ContainsKey($rel)){throw '清单包含重复路径。'}
  $expected[$rel]=$row
 }
 $actual=@{}
 foreach($file in File-List $package) {
  $rel=$file.FullName.Substring($package.Length+1).Replace('\','/')
  if(Private-Path $rel){throw "检测到私人数据：$rel"}
  if($rel -eq 'BUNDLE_RESULT.json'){continue}
  if(-not $expected.ContainsKey($rel)){throw "文件未列入清单：$rel"}
  if((Hash-File $file.FullName) -ne $expected[$rel].sha256){throw "文件校验失败：$rel"}
  $actual[$rel]=$true
 }
 foreach($rel in $expected.Keys){if(-not $actual.ContainsKey($rel)){throw "文件校验失败，缺失：$rel"}}
 if($VerifyOnly){@{verified=$true;writes_performed=$false;codex_invoked=$false}|ConvertTo-Json -Compress;exit 0}
 if(-not $CodexPath){$command=Get-Command codex.exe -ErrorAction SilentlyContinue;if($command){$CodexPath=$command.Source}}
 if(-not $CodexPath){$candidates=Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'OpenAI/Codex/bin/*/codex.exe') -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending;if($candidates){$CodexPath=$candidates[0].FullName}}
 if(-not $CodexPath -or -not (Test-Path -LiteralPath $CodexPath -PathType Leaf)){throw '未找到 Codex CLI，请指定 -CodexPath。'}
 $CodexPath=[IO.Path]::GetFullPath($CodexPath)
 if(-not $MarketplaceRoot){$MarketplaceRoot=Join-Path $env:LOCALAPPDATA 'Yingzao/plugin-marketplace'}
 $MarketplaceRoot=[IO.Path]::GetFullPath($MarketplaceRoot)
 if($DataRoot -and -not [IO.Path]::IsPathRooted($DataRoot)){throw '数据目录须为绝对路径。'}
 if($DataRoot){$DataRoot=[IO.Path]::GetFullPath($DataRoot)}
 $manifest=Get-Content -LiteralPath (Join-Path $package '.codex-plugin/plugin.json') -Raw -Encoding UTF8 | ConvertFrom-Json
 if($manifest.version -notmatch '^\d+\.\d+\.\d+$'){throw '版本编号无效。'}
 $plugins=Join-Path $MarketplaceRoot 'plugins';$target=Join-Path $plugins ('yingzao-'+$manifest.version)
 $mcp=Get-Content -LiteralPath (Join-Path $package 'mcp.json') -Raw -Encoding UTF8 | ConvertFrom-Json
 # Resolve the package template before comparing/reusing the installed config.
 # Legacy local stdio configurations must not rely on portable token expansion.
 $mcp.mcpServers.yingzao_api.command='./runtime/Yingzao.exe'
 if($DataRoot){$mcp.mcpServers.yingzao_api.args=@('--api-plugin-mcp',$DataRoot)}
 $reused=Test-Path -LiteralPath $target
 if($reused){
  $old=Get-Content -LiteralPath (Join-Path $target 'mcp.json') -Raw -Encoding UTF8 | ConvertFrom-Json
  if((ConvertTo-Json -InputObject $old.mcpServers.yingzao_api -Depth 20 -Compress) -ne (ConvertTo-Json -InputObject $mcp.mcpServers.yingzao_api -Depth 20 -Compress)){throw '同版本配置不同，不会覆盖原安装。'}
 }else{
  New-Item -ItemType Directory -Path $plugins -Force | Out-Null
  $stage=Join-Path $plugins ('.stage-'+[Guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $stage | Out-Null
  foreach($item in Get-ChildItem -LiteralPath $package -Force){Copy-Item -LiteralPath $item.FullName -Destination $stage -Recurse}
  [IO.File]::WriteAllText((Join-Path $stage 'mcp.json'),($mcp|ConvertTo-Json -Depth 30),(New-Object Text.UTF8Encoding($false)))
  if(-not ([IO.Path]::GetFullPath($target)).StartsWith($plugins+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)){throw '安装目标越界。'}
  Move-Item -LiteralPath $stage -Destination $target
 }
 $catalog=Join-Path $MarketplaceRoot '.agents/plugins/marketplace.json'
 if(Test-Path -LiteralPath $catalog){$market=Get-Content -LiteralPath $catalog -Raw -Encoding UTF8 | ConvertFrom-Json}else{$market=[pscustomobject]@{name='yingzao-local';interface=@{displayName='映造本机插件'};plugins=@()}}
 $entries=@($market.plugins);$entry=$entries|Where-Object {$_.name -eq 'yingzao'}|Select-Object -First 1
 if(-not $entry){$entry=[pscustomobject]@{name='yingzao'};$entries+=@($entry)}
 $entry|Add-Member -Force -NotePropertyName source -NotePropertyValue @{source='local';path=('./plugins/yingzao-'+$manifest.version)}
 $entry|Add-Member -Force -NotePropertyName policy -NotePropertyValue @{installation='AVAILABLE';authentication='ON_USE'}
 $entry|Add-Member -Force -NotePropertyName category -NotePropertyValue 'Design'
 $market.plugins=$entries
 New-Item -ItemType Directory -Path (Split-Path $catalog) -Force | Out-Null
 $tempCatalog=$catalog+'.'+[Guid]::NewGuid().ToString('N')+'.tmp'
 [IO.File]::WriteAllText($tempCatalog,($market|ConvertTo-Json -Depth 30),(New-Object Text.UTF8Encoding($false)))
 Move-Item -LiteralPath $tempCatalog -Destination $catalog -Force
 $out=& $CodexPath plugin marketplace add $MarketplaceRoot --json
 if($LASTEXITCODE -ne 0){throw 'Codex 注册本机插件市场失败。'}
 $out=& $CodexPath plugin add ('yingzao@'+$market.name) --json
 if($LASTEXITCODE -ne 0){throw 'Codex 安装插件失败。'}
 @{verified=$true;installed=$true;enabled=$true;plugin_source=$target;codex_path=$CodexPath;version_directory_reused=[bool]$reused;runtime_started=$false;current_chat_tools_verified=$false;writes_performed=$true;codex_invoked=$true}|ConvertTo-Json -Compress
}catch{[Console]::Error.WriteLine($_.Exception.Message);exit 1}
