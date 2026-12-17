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


@lru_cache(maxsize=4)
def _verified_loopback_proxy(host, interval):
    for address,port in candidate_proxy_endpoints(host)[:4]:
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
