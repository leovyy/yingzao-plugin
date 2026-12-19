"""Discover configured HTTP CONNECT proxies without reading credentials or changing settings."""

from functools import lru_cache
import http.client
import ipaddress
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


def _http_proxy(setting, *, local_only=False):
    if not setting:return None
    try:
        proxy=urlsplit(setting if '://' in setting else 'http://'+setting)
        if (proxy.scheme!='http' or not proxy.hostname or proxy.username or proxy.password
                or proxy.query or proxy.fragment or proxy.path not in ('','/')):
            return None
        host=proxy.hostname
        if local_only:
            host=ipaddress.ip_address('127.0.0.1' if host=='localhost' else host)
            if not host.is_loopback:return None
        return str(host),proxy.port or 80
    except ValueError:
        return None


@lru_cache(maxsize=1)
def _browser_proxies(interval):
    """Read explicit Chromium launch proxies. Only loopback HTTP endpoints qualify."""
    if os.name!='nt':return ()
    powershell=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    command=r'''
    Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe' OR Name='brave.exe'" |
      ForEach-Object {
        if ($_.CommandLine -and $_.CommandLine -notmatch '(?:^|\s)--(?:type=|no-proxy-server\b)') {
          $flag=[regex]::Match($_.CommandLine,'(?:^|[\s"])--proxy-server(?:=|\s+)(?:"([^"]+)"|([^\s"]+))')
          if ($flag.Success) { $flag.Groups[1].Value + $flag.Groups[2].Value }
        }
      }
    '''
    try:
        result=subprocess.run([str(powershell),'-NoLogo','-NoProfile','-NonInteractive','-Command',command],
                              capture_output=True,text=True,errors='replace',check=True,timeout=4,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (OSError,subprocess.SubprocessError):
        return ()
    endpoints=[]
    for value in result.stdout.splitlines():
        rules=dict(part.split('=',1) for part in value.split(';') if '=' in part)
        candidates=(rules.get('https') or rules.get('http') or '') if rules else value
        for setting in candidates.split(','):
            endpoint=_http_proxy(setting.strip(),local_only=True)
            if endpoint and endpoint not in endpoints:endpoints.append(endpoint)
    return tuple(endpoints)


def candidate_proxy_endpoints(host):
    env=urllib.request.getproxies_environment()
    if env.get('no') and urllib.request.proxy_bypass_environment(host,env):return ()
    registry=getattr(urllib.request,'getproxies_registry',dict)()
    if registry and urllib.request.proxy_bypass_registry(host):return ()
    configured=[]
    for proxies in (registry,env):
        endpoint=_http_proxy(proxies.get('https') or proxies.get('http'))
        if endpoint:configured.append(endpoint)
    return tuple(dict.fromkeys([*configured,*_browser_proxies(int(time.monotonic()//15))]))


@lru_cache(maxsize=1)
def _local_clients(interval):
    """只取当前桌面会话内代理客户端的回环监听。无需命令行、订阅内容或管理员权限。"""
    if os.name!='nt':return ()
    exe=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    command=r"""
    $session=(Get-Process -Id $PID).SessionId
    $names='hysteria','hysteria2','mihomo','clash','clash-meta','sing-box','xray','v2ray','verge-mihomo'
    $clients=@(Get-Process -Name $names -ErrorAction SilentlyContinue |
        Where-Object { $_.SessionId -eq $session -and $_.ProcessName -in $names })
    if($clients.Count -gt 0) {
      Get-NetTCPConnection -State Listen -OwningProcess $clients.Id -ErrorAction SilentlyContinue |
        Where-Object { $_.OwningProcess -in $clients.Id -and $_.LocalAddress -in '127.0.0.1','::1' } |
        ForEach-Object { "$($_.LocalAddress) $($_.LocalPort)" }
    }
    """
    try:
        proc=subprocess.run([str(exe),'-NoProfile','-NonInteractive','-NoLogo','-Command',command],
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),text=True,errors='replace',
            capture_output=True,check=True,timeout=6)
    except (OSError,subprocess.SubprocessError):
        return ()
    result=[]
    for row in proc.stdout.splitlines():
        parts=row.split()
        if len(parts)!=2 or parts[0] not in ('127.0.0.1','::1'):continue
        if not parts[1].isascii() or not parts[1].isdigit() or len(parts[1])>5:continue
        port=int(parts[1])
        if 0<port<65536 and (parts[0],port) not in result:result.append((parts[0],port))
    return tuple(result)


def _model_routes(host,interval):
    # 用户明确要求直连时不尝试其他路由。仅模型子进程使用补充候选，其他下载路径保持原行为。
    env=urllib.request.getproxies_environment()
    if env.get('no') and urllib.request.proxy_bypass_environment(host,env):return
    registry=getattr(urllib.request,'getproxies_registry',dict)()
    if registry and urllib.request.proxy_bypass_registry(host):return
    seen=set()
    for batch in (lambda:candidate_proxy_endpoints(host),lambda:_local_clients(interval)):
        for endpoint in batch()[:6]:
            if endpoint not in seen:
                seen.add(endpoint)
                yield endpoint


@lru_cache(maxsize=4)
def _verified_loopback_proxy(host, interval):
    # 不能凭进程名选端口。仅接受 CONNECT 成功且站点 TLS 证书校验通过的端口。
    deadline=time.monotonic()+12
    for address,port in _model_routes(host,interval):
        if time.monotonic()>=deadline:break
        try:
            if not ipaddress.ip_address(address).is_loopback:
                continue
        except ValueError:
            continue
        connection=http.client.HTTPSConnection(address,port,timeout=3)
        connection.set_tunnel(host,443)
        try:
            connection.connect()
            authority=f'[{address}]' if ':' in address else address
            return f'http://{authority}:{port}'
        except (OSError,http.client.HTTPException):
            continue
        finally:
            connection.close()
    return None


def refresh_model_routes():
    # 只清理本进程的临时发现缓存。重建子进程时仍遵守用户的代理、直连和证书设置。
    _browser_proxies.cache_clear()
    _local_clients.cache_clear()
    _verified_loopback_proxy.cache_clear()


def reference_model_environment():
    """Apply a verified local proxy to the Codex child process only."""
    existing=urllib.request.getproxies_environment()
    if any(existing.get(key) for key in ('https','http','all')):
        return None
    proxy=_verified_loopback_proxy('chatgpt.com',int(time.monotonic()//15))
    if not proxy:
        return None
    environment=os.environ.copy()
    environment.update(HTTPS_PROXY=proxy,HTTP_PROXY=proxy)
    bypass=','.join(dict.fromkeys([part.strip() for part in existing.get('no','').split(',') if part.strip()]
                                  +['localhost','127.0.0.1','::1']))
    environment['NO_PROXY']=bypass
    return environment
