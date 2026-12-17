#requires -Version 5.1
<## This script never writes a layout. Default: verify. Explicit -Apply: image resources only. ##>
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Root,[switch]$Apply,[switch]$VerifyOnly)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$script:Utf8=New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding=$script:Utf8
$script:Lock=$null
function Absolute([string]$Value) {
    if($Value -notmatch '^(?:[A-Za-z]:[\\/]|\\\\[^\\/]+[\\/][^\\/]+)'){throw '工程根目录必须为完整绝对路径。'}
    $full=[IO.Path]::GetFullPath($Value).TrimEnd('\','/')
    if($full -eq [IO.Path]::GetPathRoot($full).TrimEnd('\','/')){throw '请指定具体工程目录，不能使用驱动器根。'}
    return $full
}
function Inside([string]$Path,[string]$Directory) {
    return $Path.StartsWith($Directory+'\',[StringComparison]::OrdinalIgnoreCase)
}
function No-Reparse([string]$Path) {
    $current=$Path
    while($current) {
        if(Test-Path -LiteralPath $current){
            $item=Get-Item -LiteralPath $current -Force
            if(($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0){throw '路径含重解析点/链接，停止导入。'}
        }
        $parent=Split-Path -Parent $current;if($parent -eq $current){break};$current=$parent
    }
}
function Relative([string]$Directory,[string]$Name) {
    if(-not $Name -or $Name.Contains('\') -or $Name.Contains(':') -or $Name.StartsWith('/') -or
       @($Name.Split('/')|Where-Object {$_ -eq '' -or $_ -eq '.' -or $_ -eq '..'}).Count -gt 0){throw '映射含无效或越界相对路径。'}
    $path=[IO.Path]::GetFullPath((Join-Path $Directory $Name))
    if(-not (Inside $path $Directory)){throw '文件超出指定目录。'}
    No-Reparse $path
    return $path
}
function Hash([string]$Path) {
    if(-not (Test-Path -LiteralPath $Path -PathType Leaf)){throw '所需文件不存在，未修改任何布局。'}
    $algorithm=[Security.Cryptography.SHA256]::Create();$stream=[IO.File]::OpenRead($Path)
    try {return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-','').ToLowerInvariant()}
    finally {$stream.Dispose();$algorithm.Dispose()}
}
function Expected-Hash($Value) {
    if([string]$Value -notmatch '^[a-fA-F0-9]{64}$'){throw '映射缺少有效SHA256。'}
    return ([string]$Value).ToLowerInvariant()
}
function Pixel-Size([string]$Path) {
    $stream=[IO.File]::OpenRead($Path)
    try {
        $image=[System.Drawing.Image]::FromStream($stream,$false,$true)
        try {
            if($image.RawFormat.Guid -ne [System.Drawing.Imaging.ImageFormat]::Png.Guid){throw '交付及目标资源须为PNG。'}
            return @($image.Width,$image.Height)
        } finally {$image.Dispose()}
    } finally {$stream.Dispose()}
}
function Layout-Checks {
    foreach($row in $script:Map.layout_files) {
        $path=Relative $script:RootPath ([string]$row.path)
        if($row.path -notlike 'PoooMu_C/Client.Main/UI/*' -or
            ($row.path -notlike '*.txt' -and $row.path -notlike '*.ui.json')){throw '布局校验路径不属于支持的UI源码目录。'}
        if((Hash $path) -ne (Expected-Hash $row.sha256)){throw '布局TXT/JSON已变化，禁止使用旧原位契约；请重新导入布局。'}
    }
}
function Preflight {
    Layout-Checks
    $byResource=New-Object 'System.Collections.Generic.Dictionary[string,object]' ([StringComparer]::OrdinalIgnoreCase)
    $ready=New-Object 'System.Collections.Generic.List[object]'
    foreach($row in $script:Map.resources) {
        if($row.resource_id -notlike 'Data/Interface_PY/*.png'){throw '仅允许替换已声明的Interface_PY原PNG资源，不转换封装格式。'}
        $target=Relative $script:RootPath ([string]$row.resource_id)
        $source=Relative $script:Package ([string]$row.file)
        if($row.file -notlike 'materials/*.png'){throw '交付图片不在本包materials目录中。'}
        $wanted=Expected-Hash $row.sha256;$original=Expected-Hash $row.original_sha256
        if((Hash $source) -ne $wanted){throw '交付PNG哈希不符，未修改工程。'}
        $size=@($row.native_pixel_size)
        if($size.Count -ne 2 -or @($size|Where-Object {$_ -isnot [int] -and $_ -isnot [long]}).Count -gt 0 -or
            $size[0] -lt 1 -or $size[1] -lt 1 -or $size[0] -gt 8192 -or $size[1] -gt 8192){throw '原生像素尺寸无效。'}
        $actual=@(Pixel-Size $source);$oldSize=@(Pixel-Size $target)
        if($actual[0] -ne $size[0] -or $actual[1] -ne $size[1] -or
           $oldSize[0] -ne $size[0] -or $oldSize[1] -ne $size[1]){throw 'PNG原生尺寸与原位契约不符；不会缩放或裁切。'}
        $current=Hash $target
        if($current -ne $original -and $current -ne $wanted){throw '原资源已被其他操作修改，禁止覆盖；请重新核对资源版本。'}
        if($byResource.ContainsKey([string]$row.resource_id)) {
            $prior=$byResource[[string]$row.resource_id]
            if($prior.wanted -ne $wanted -or $prior.original -ne $original){throw '同一共享资源有多份不同候选，禁止顺序覆盖。'}
            continue
        }
        $item=@{relative=[string]$row.resource_id;source=$source;target=$target;wanted=$wanted;original=$original;
            before=$current;native_pixel_size=$size;already_applied=$current -eq $wanted}
        $byResource.Add([string]$row.resource_id,$item);$ready.Add($item)
    }
    return $ready.ToArray()
}
function Save-Receipt([string]$Path,$Value) {[IO.File]::WriteAllText($Path,($Value|ConvertTo-Json -Depth 20),$script:Utf8)}

try {
    if($Apply -and $VerifyOnly){throw '-Apply和-VerifyOnly不能同时使用。'}
    Add-Type -AssemblyName System.Drawing
    $script:RootPath=Absolute $Root;$script:Package=Absolute $PSScriptRoot
    No-Reparse $script:RootPath;No-Reparse $script:Package
    if(-not (Test-Path -LiteralPath $script:RootPath -PathType Container)){throw '工程目录不存在。'}
    $mapping=Relative $script:Package '导入映射.json'
    $script:Map=Get-Content -LiteralPath $mapping -Raw -Encoding UTF8 | ConvertFrom-Json
    if($script:Map.schema -ne 1 -or @($script:Map.resources).Count -eq 0 -or @($script:Map.layout_files).Count -eq 0){throw '没有可验证的原位资源与布局映射。'}
    $layouts=New-Object 'System.Collections.Generic.Dictionary[string,string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach($row in $script:Map.layout_files) {
        $key=[string]$row.path;$hash=Expected-Hash $row.sha256
        if($layouts.ContainsKey($key) -and $layouts[$key] -ne $hash){throw '同一布局文件有冲突校验，未修改。'}
        $layouts[$key]=$hash
    }
    $ready=@(Preflight)
    if(-not $Apply) {
        @{verified=$true;applied=$false;writes_performed=$false;resources=$ready.Count;
            already_applied=@($ready|Where-Object {$_.already_applied}).Count;layout_files=$layouts.Count;
            source_layout_files_written=$false;runtime_visual_verified=$false;
            next_step='本次仅验证。核对共享槽位影响后，显式加-Apply才替换原PNG；布局文件始终不写。'}|ConvertTo-Json -Depth 6
        exit 0
    }
    $lockPath=Join-Path $script:RootPath '.yingzao-resource-import.lock';No-Reparse $lockPath
    try {$script:Lock=[IO.File]::Open($lockPath,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)}
    catch {throw '此工程已有资源导入事务或无法取得锁，未覆盖资源。'}
    $ready=@(Preflight) # Recheck after taking the transaction lock.
    $backupParent=Relative $script:RootPath '.yingzao-imports'
    $backup=Relative $script:RootPath ('.yingzao-imports/'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
    if(Test-Path -LiteralPath $backup){throw '新事务备份目录已存在，未覆盖。'}
    New-Item -ItemType Directory -Path $backup | Out-Null
    $receiptPath=Join-Path $backup 'transaction.json'
    $receipt=@{schema=1;status='preparing';resources=@();applied_resources=@();rollback_errors=@();
        source_layout_files_written=$false;runtime_visual_verified=$false;layout_files=$script:Map.layout_files}
    $attempted=New-Object 'System.Collections.Generic.List[object]'
    try {
        $index=0
        foreach($item in $ready) {
            $index+=1;$number=$index.ToString('D4')
            $item.backup=Join-Path $backup ('original-'+$number+'.bin')
            $item.prepared=Join-Path $backup ('prepared-'+$number+'.png')
            [IO.File]::Copy($item.target,$item.backup,$false);[IO.File]::Copy($item.source,$item.prepared,$false)
            if((Hash $item.backup) -ne $item.before -or (Hash $item.prepared) -ne $item.wanted){throw '暂存或备份核验失败，未写资源。'}
            $receipt.resources+=@{resource_id=$item.relative;before_sha256=$item.before;after_sha256=$item.wanted;
                backup=[IO.Path]::GetFileName($item.backup);prepared=[IO.Path]::GetFileName($item.prepared);native_pixel_size=$item.native_pixel_size}
        }
        $receipt.status='prepared';Save-Receipt $receiptPath $receipt
        Layout-Checks
        foreach($item in $ready) {
            if($item.already_applied){continue}
            No-Reparse $item.target
            if((Hash $item.target) -ne $item.before){throw '写入前原资源已变化，停止事务。'}
            $attempted.Add($item)
            [IO.File]::Copy($item.prepared,$item.target,$true)
            if((Hash $item.target) -ne $item.wanted){throw '替换后资源哈希不符。'}
            $receipt.applied_resources+=@($item.relative)
        }
        Layout-Checks
        $receipt.status='completed';$receipt.layout_hashes_unchanged=$true;Save-Receipt $receiptPath $receipt
        @{verified=$true;applied=$true;resources=$ready.Count;changed_resources=$receipt.applied_resources.Count;
            backup_directory=$backup;layout_hashes_unchanged=$true;source_layout_files_written=$false;
            runtime_visual_verified=$false;note='已按原路径替换原PNG；画布/控件/锚点布局文件字节未变，真实编辑器和游戏仍需验收。'}|ConvertTo-Json -Depth 6
        exit 0
    } catch {
        $originalError=$_.Exception.Message
        foreach($item in $attempted) {
            try {
                No-Reparse $item.target
                if((Hash $item.target) -ne $item.before){[IO.File]::Copy($item.backup,$item.target,$true)}
                if((Hash $item.target) -ne $item.before){throw '原资源回滚核验失败。'}
            } catch {$receipt.rollback_errors+=@($item.relative+': '+$_.Exception.GetType().Name)}
        }
        $receipt.status=if($receipt.rollback_errors.Count -eq 0){'rolled_back'}else{'rollback_incomplete'}
        $receipt.error=$originalError
        try {Layout-Checks;$receipt.layout_hashes_unchanged=$true} catch {$receipt.layout_hashes_unchanged=$false}
        Save-Receipt $receiptPath $receipt
        throw ('资源导入失败；事务状态='+$receipt.status+'；备份保留于 '+$backup+'。原因：'+$originalError)
    }
} catch {
    [Console]::Error.WriteLine('原位导入未完成：'+$_.Exception.Message)
    exit 1
} finally {if($null -ne $script:Lock){$script:Lock.Dispose()}}
