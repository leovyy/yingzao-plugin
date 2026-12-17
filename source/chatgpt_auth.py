"""Independent, user-initiated ChatGPT OAuth for Yingzao. No borrowed credentials.

Session-only tokens: nothing secret is persisted. No refresh or background login.
Only host UUID and verified registration metadata survive restart. No email saved.
Each sign-in keeps its own anonymous discovery cookies in memory until it ends.
Contracts checked 2026-10-30 in official SIWC OSS sign-in/token/session documentation.
"""
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request
from urllib.error import HTTPError, URLError
import socket
import ssl
import uuid
import webbrowser

ISSUER='https://auth.openai.com'
AUTHORIZE=ISSUER+'/api/accounts/authorize'
TOKEN=ISSUER+'/api/accounts/oauth/token'
JWKS=ISSUER+'/.well-known/jwks.json'
RESOURCE='https://api.openai.com/v1'
APP_NAME='Yingzao Desktop Robot'
# No offline_access: first release deliberately does not maintain renewable sessions.
SCOPES='openid profile email resource.invoke chatgpt.tokens.use.direct'
# Only the explicit authorization action requests the complete standard set;
# it can also finish a first registration whose exchange has not succeeded yet.
# Returned refresh tokens are still not retained or used by this session-only app.
STANDARD_SCOPES='openid profile email offline_access resource.invoke chatgpt.tokens.use.direct'
INFERENCE_URLS=frozenset((RESOURCE+'/responses',RESOURCE+'/models'))
CLIENT_RE=re.compile(r'oaiapp_[A-Za-z0-9_-]{1,200}\Z')

OAUTH_CODES=frozenset(('invalid_request','invalid_client','invalid_grant','unauthorized_client','unsupported_grant_type','invalid_scope','access_denied','server_error','temporarily_unavailable','interaction_required','consent_required','login_required','invalid_token'))
RESPONSE_SHAPES=frozenset(('oauth_error','json_object','json_other','non_json','empty','oversized','unavailable'))
AUTH_STAGES=frozenset(('oauth','oauth_discovery','oauth_token','oauth_jwks','oauth_identity','oauth_callback'))
AUTH_CODES=frozenset(('authentication','permission','endpoint_or_model','rate_limit','parameters','timeout','certificate','dns','connection','network','service_error','invalid_response','request_failed','configuration'))
AUTH_OPERATIONS=frozenset(('saved_connection','pending_registration','new_registration'))

def _safe_auth_request_id(value):
    if not isinstance(value,str):return None
    pattern=r'(?:req_[A-Za-z0-9]{8,80}|[A-Fa-f0-9]{32}|[A-Fa-f0-9]{8}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{12}|[A-Fa-f0-9]{16}-[A-Za-z]{3})'
    return value if re.fullmatch(pattern,value) else None

class AuthError(RuntimeError):
    """A safe diagnostic envelope. Never attach upstream bodies or descriptions."""
    def __init__(self,message,*,stage='oauth',code='authentication',http_status=None,oauth_code=None,request_id=None,response_shape=None,retryable=False,operation=None):
        super().__init__(message)
        self.stage=stage if isinstance(stage,str) and stage in AUTH_STAGES else 'oauth'
        self.code=code if isinstance(code,str) and code in AUTH_CODES else 'authentication'
        self.http_status=http_status if type(http_status) is int and 100<=http_status<=599 else None
        self.oauth_code=oauth_code if isinstance(oauth_code,str) and oauth_code in OAUTH_CODES else None
        self.request_id=_safe_auth_request_id(request_id)
        self.response_shape=response_shape if isinstance(response_shape,str) and response_shape in RESPONSE_SHAPES else None
        self.operation=operation if isinstance(operation,str) and operation in AUTH_OPERATIONS else None
        # Informational only: nothing in this module automatically resends an
        # authorization-code exchange, even when an upstream may be transient.
        self.retryable=bool(retryable and self.http_status and 500<=self.http_status<=599)
    def __str__(self):
        text=super().__str__()
        prefix={'oauth_discovery':'读取登录服务信息失败：','oauth_token':'兑换登录授权失败：','oauth_jwks':'获取登录签名公钥失败：'}.get(self.stage,'')
        return prefix+text if prefix and not text.startswith(prefix) else text
    def as_dict(self):
        # Structured UI consumers render the stage themselves. Plain string
        # consumers still receive the legacy, useful stage-prefixed message.
        return {'message':RuntimeError.__str__(self),'stage':self.stage,'code':self.code,'http_status':self.http_status,
                'oauth_code':self.oauth_code,'request_id':self.request_id,'response_shape':self.response_shape,'retryable':self.retryable,'operation':self.operation}

def _header_request_id(headers):
    for key in ('x-request-id','request-id','openai-request-id','cf-ray'):
        try:value=headers.get(key) if headers is not None else None
        except Exception:value=None
        safe=_safe_auth_request_id(value)
        if safe:return safe
    return None

def _oauth_error_code(value):
    """A null/unknown code must not hide a recognized error type."""
    error=value.get('error') if isinstance(value,dict) else None
    candidates=(error.get('code'),error.get('type')) if isinstance(error,dict) else (error,)
    return next((item for item in candidates if isinstance(item,str) and item in OAUTH_CODES),None)


def _response_metadata(raw,limit):
    """Inspect a bounded JSON shape; only a finite OAuth code can escape."""
    if not isinstance(raw,(bytes,bytearray)):return 'unavailable',None,None
    if len(raw)>limit:return 'oversized',None,None
    if not raw:return 'empty',None,None
    try:value=json.loads(raw)
    except (ValueError,TypeError,UnicodeError):return 'non_json',None,None
    if not isinstance(value,dict):return 'json_other',None,None
    if 'error' in value:
        return 'oauth_error',_oauth_error_code(value),value
    return 'json_object',None,value

def _http_auth_error(stage,status,oauth_code=None,request_id=None,response_shape='unavailable'):
    suffix=' 未自动重试；重新登录会获取新的授权码。不要分享授权链接或凭据。'
    code='authentication'
    if oauth_code=='invalid_grant':detail='本次登录授权码已过期、失效或已使用。请重新点击“登录 ChatGPT”，不要重复提交旧回调。'
    elif oauth_code in ('invalid_client','unauthorized_client'):
        code='configuration';detail='本应用的登录注册未被接受。请保留注册记录并重新发起登录；持续出现时需核对本应用注册配置。'
    elif status==403 or oauth_code=='access_denied':
        code='permission';detail='登录服务拒绝了本次授权。请核对账户、套餐或组织权限，并检查代理是否拦截。'
    elif status==429:
        code='rate_limit';detail='登录请求过于频繁，请稍后再重新发起登录。'
    elif (status is not None and 500<=status<=599) or oauth_code in ('server_error','temporarily_unavailable'):
        code='service_error';detail='登录请求未完成，原因尚未确定；仅凭此错误无法区分官方服务、系统代理上游或授权配置。请保留诊断，不要连续重复相同登录操作；原有会话不会被替换。'
    elif status==401 or oauth_code in ('login_required','interaction_required','consent_required','invalid_token'):
        detail='登录授权未被接受，请重新发起登录并由本人完成授权。'
    elif status in (404,405):
        code='configuration';detail='登录接口或请求方式未被接受，请更新应用并核对官方登录接口。'
    elif response_shape=='oauth_error':detail='登录服务返回授权错误，请重新发起登录；若持续出现，可提供不含凭据的诊断信息以便核查。'
    elif status is not None and 400<=status<=499:
        code='parameters';detail='登录服务未接受本次请求，请重新发起登录；持续出现时需核对本应用登录配置。'
    else:
        code='invalid_response';detail='登录服务返回的数据格式不可用，请稍后重新发起登录。'
    if status is not None:detail='HTTP '+str(status)+'：'+detail
    return AuthError(detail+suffix,stage=stage,code=code,http_status=status,oauth_code=oauth_code,request_id=request_id,response_shape=response_shape,retryable=bool(status is not None and 500<=status<=599))

def _network_auth_error(stage,exc):
    reason=exc.reason if isinstance(exc,URLError) else exc
    if isinstance(reason,ssl.SSLCertVerificationError):code='certificate';detail='TLS 证书校验失败，请检查系统代理与可信证书配置。'
    elif isinstance(reason,(TimeoutError,socket.timeout)):code='timeout';detail='登录连接超时，请检查系统代理或网络后重新开始。授权兑换结果可能未知，不要重放旧授权码。'
    elif isinstance(reason,socket.gaierror):code='dns';detail='登录域名解析失败，请检查网络与系统代理。'
    elif isinstance(exc,URLError) or isinstance(reason,OSError):code='connection';detail='无法连接登录服务，请检查系统代理与网络。'
    elif isinstance(exc,(ValueError,TypeError)):code='invalid_response';detail='登录服务返回的数据格式无效。'
    else:code='request_failed';detail='登录连接处理未完成，请检查网络与本应用版本。'
    return AuthError(detail+' 未自动重试；请重新发起登录，不要分享授权链接或凭据。',stage=stage,code=code,response_shape='unavailable')


def dependencies_available():
    try:
        import jwt
        import cryptography
        return hasattr(jwt,'PyJWK') and hasattr(jwt,'decode')
    except ImportError:return False


def _request_json(url, form=None, *, opener=None):
    """Fixed auth endpoints, system proxy, verified TLS, bounded body, no retry."""
    from provider_config import official_opener
    from chatgpt_http import DISCOVERY
    if url not in (DISCOVERY,TOKEN,JWKS) or (url==TOKEN)!=(form is not None):raise AuthError('登录地址不受支持。')
    data=urlencode(form).encode('ascii') if form is not None else None
    request=Request(url,data=data,headers={'Accept':'application/json',**({'Content-Type':'application/x-www-form-urlencoded'} if form is not None else {})},method='POST' if form is not None else 'GET')
    stage='oauth_token' if form is not None else 'oauth_discovery' if url==DISCOVERY else 'oauth_jwks'
    failure=None
    try:
        with (opener if opener is not None else official_opener()).open(request,timeout=30) as response:
            status=response.status;request_id=_header_request_id(getattr(response,'headers',None))
            limit=256*1024 if status==200 else 8192
            raw=response.read(limit+1)
        shape,oauth_code,value=_response_metadata(raw,limit)
        if status!=200 or shape=='oauth_error':failure=_http_auth_error(stage,status,oauth_code,request_id,shape)
        elif shape!='json_object':failure=_http_auth_error(stage,status,None,request_id,shape)
        else:return value
    except HTTPError as exc:
        request_id=_header_request_id(exc.headers)
        try:
            try:raw=exc.read(8192+1)
            except Exception:raw=None
            shape,oauth_code,_=_response_metadata(raw,8192)
            failure=_http_auth_error(stage,exc.code,oauth_code,request_id,shape)
        finally:
            try:exc.close()
            except Exception:pass
    except Exception as exc:failure=_network_auth_error(stage,exc)
    # Raise after the handler so __context__ cannot retain an upstream HTTPError
    # response (possibly containing a sensitive body). Only the safe envelope is
    # passed to the UI; authorization-code requests are never automatically retried.
    raise failure from None


def validate_identity(id_token,client_id,nonce,jwks):
    """Verify signature/claims through maintained PyJWT+cryptography, never decode-and-trust."""
    if not dependencies_available():raise AuthError('缺少 PyJWT 和 cryptography 登录依赖；请运行 install-chatgpt-support.bat 安装可选登录支持。')
    import jwt
    try:
        if not isinstance(id_token,str) or len(id_token)>32768:raise ValueError()
        header=jwt.get_unverified_header(id_token)
        algorithm=header.get('alg');kid=header.get('kid')
        if algorithm not in ('RS256','PS256','ES256') or not isinstance(kid,str) or not kid:raise ValueError()
        keys=jwks.get('keys')
        if not isinstance(keys,list) or len(keys)>100:raise ValueError()
        candidates=[k for k in keys if isinstance(k,dict) and k.get('kid')==kid and k.get('use','sig')=='sig' and k.get('alg',algorithm)==algorithm]
        if len(candidates)!=1:raise ValueError()
        key=jwt.PyJWK.from_dict(candidates[0],algorithm=algorithm).key
        claims=jwt.decode(id_token,key=key,algorithms=[algorithm],issuer=ISSUER,audience=client_id,leeway=5,
                          options={'require':['iss','aud','exp','iat','sub','nonce']})
        if not isinstance(claims['sub'],str) or not 0<len(claims['sub'])<=512:raise ValueError()
        if not isinstance(claims['nonce'],str) or not hmac.compare_digest(claims['nonce'],nonce):raise ValueError()
        aud=claims['aud']
        if (isinstance(aud,list) and len(aud)>1 or 'azp' in claims) and claims.get('azp')!=client_id:raise ValueError()
        return claims
    except Exception:raise AuthError('身份验证未通过，原账户不会被替换。请重新登录。') from None


def parse_callback(path,host,expected_host,state,requested_client):
    """Consume only a matching callback. Never include callback values in errors."""
    if not isinstance(path,str) or len(path)>8192 or host!=expected_host:raise AuthError('无效登录回调。')
    parsed=urlsplit(path)
    if parsed.path!='/auth/callback' or parsed.scheme or parsed.netloc or parsed.fragment:raise AuthError('无效登录回调。')
    try:values=parse_qs(parsed.query,keep_blank_values=True,strict_parsing=True,max_num_fields=20)
    except ValueError:raise AuthError('无效登录回调。') from None
    if any(len(v)!=1 for v in values.values()):raise AuthError('无效登录回调。')
    values={k:v[0] for k,v in values.items()}
    if not hmac.compare_digest(values.get('state',''),state):raise AuthError('登录状态不匹配。')
    if 'error' in values:return {'denied':True}
    client=values.get('client_id') or requested_client
    if requested_client=='dynamic_agent_client':
        if not CLIENT_RE.fullmatch(client):raise AuthError('注册尚未完成。')
    elif client!=requested_client:raise AuthError('登录账户注册不匹配。')
    code=values.get('code','')
    if not code or len(code)>4096 or any(ord(c)<32 for c in code):raise AuthError('无效登录回调。')
    return {'code':code,'client_id':client}


class CallbackServer(HTTPServer):
    allow_reuse_address=False
    def get_request(self):
        sock,addr=super().get_request();sock.settimeout(1);return sock,addr
    def handle_error(self,*args):pass


class AuthSession:
    def __init__(self,auth_dir,transport=None,browser_open=None):
        # A custom transport is a deterministic test seam. Normal application
        # sign-ins create a fresh official HTTP/cookie context for each attempt.
        self.directory=Path(auth_dir);self._transport=transport;self._browser_open=browser_open or webbrowser.open
        self._lock=threading.RLock();self._attempt_lock=threading.Lock();self._epoch=0;self._active=None;self._pending_client=None
        self._metadata=None
    def _load(self,create=False):
        if self._metadata is not None:return self._metadata
        path=self.directory/'registrations.json'
        try:
            if self.directory.is_symlink():raise ValueError()
            if not path.exists():
                if not create:return {'profiles':[]}
                metadata={'host_id':'urn:uuid:'+str(uuid.uuid4()),'profiles':[]}
            else:
                if path.is_symlink() or path.stat().st_size>65536:raise ValueError()
                metadata=json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(metadata,dict) or not metadata.get('host_id','').startswith('urn:uuid:'):raise ValueError()
                uuid.UUID(metadata['host_id'][9:])
                if not isinstance(metadata.get('profiles'),list) or len(metadata['profiles'])>100:raise ValueError()
                for p in metadata['profiles']:
                    if set(p)!={'profile_id','client_id','subject','issuer','label'} or not CLIENT_RE.fullmatch(p['client_id']) or p['issuer']!=ISSUER or not isinstance(p['subject'],str) or not re.fullmatch('[a-f0-9]{32}',p['profile_id']):raise ValueError()
            self._metadata=metadata
            if create and not path.exists():self._save()
            return metadata
        except (OSError,ValueError,TypeError,KeyError):raise AuthError('本应用的登录注册记录不可用。未读取其他应用凭据；请保留记录并检查权限。') from None
    def _save(self):
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        if self.directory.is_symlink():raise AuthError('登录记录目录不可为符号链接。')
        temp=self.directory/('metadata-'+uuid.uuid4().hex+'.tmp')
        try:
            fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(self._metadata,f,ensure_ascii=False)
            temp.replace(self.directory/'registrations.json')
        finally:
            if temp.exists():temp.unlink()
    def profiles(self):
        with self._lock:return [{k:p[k] for k in ('profile_id','label','client_id')} for p in self._load()['profiles']]
    def status(self):
        with self._lock:
            if self._active and self._active['expires_at']<=time.time():self._active=None
            if not self._active:return {'signed_in':False,'plan_enabled':False,'session_only':True}
            return {k:self._active[k] for k in ('profile_id','label','expires_at','plan_enabled')}|{'signed_in':True,'session_only':True}
    def logout(self):
        with self._lock:self._epoch+=1;self._active=None
        return {'signed_in':False,'remote_revocation_confirmed':False,'message':'已清除本次会话凭据并保留注册。未确认服务端撤销；可在 ChatGPT 设置中断开此应用。'}
    def forget_profile(self,profile_id,*,confirm=False):
        """Remove this app's local mapping, not its remote ChatGPT authorization."""
        if confirm is not True:raise AuthError('需要明确选择移除本机连接。')
        if not self._attempt_lock.acquire(False):raise AuthError('请先完成或取消正在进行的登录。')
        try:
            with self._lock:
                metadata=self._load();profiles=metadata.get('profiles',[])
                if not any(p['profile_id']==profile_id for p in profiles):raise AuthError('找不到所选连接。')
                updated=dict(metadata,profiles=[p for p in profiles if p['profile_id']!=profile_id])
                self._metadata=updated
                try:self._save()
                except Exception:
                    self._metadata=metadata
                    raise AuthError('移除本机连接失败，原记录已保留。请检查写入权限。') from None
                if self._active and self._active.get('profile_id')==profile_id:self._active=None
                self._pending_client=None;self._epoch+=1
                return {'removed':True,'remote_revocation_confirmed':False}
        finally:self._attempt_lock.release()
    def access_token_for(self,url):
        with self._lock:
            if url not in INFERENCE_URLS:raise AuthError('ChatGPT 会话仅可用于官方规划接口，不能用于图片接口或中转站。')
            if not self.status()['signed_in'] or not self._active['plan_enabled']:raise AuthError('请先登录并授权 ChatGPT 计划使用；过期后需要重新登录。')
            return self._active['access_token']
    def sign_in(self,confirm=False,profile_id=None,cancel_event=None,timeout=180,standard_reconnect=False):
        if confirm is not True:raise AuthError('需要你明确选择 Continue with ChatGPT 后才能登录。')
        if type(standard_reconnect) is not bool:raise AuthError('授权确认方式无效。')
        if not dependencies_available():raise AuthError('缺少 PyJWT 和 cryptography 登录依赖；请运行 install-chatgpt-support.bat。没有打开浏览器或联系登录服务。')
        if not self._attempt_lock.acquire(False):raise AuthError('已有登录正在进行，请先完成或取消。')
        cancel_event=cancel_event or threading.Event()
        context=None
        operation=None
        try:
            if not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or not 1<=timeout<=600:raise AuthError('登录等待时间不受支持。')
            if cancel_event.is_set():raise AuthError('登录已取消。')
            with self._lock:
                metadata=self._load(create=True);saved=next((p.copy() for p in metadata['profiles'] if p['profile_id']==profile_id),None)
                if profile_id is not None and saved is None:raise AuthError('找不到所选注册，请重新选择账户。')
                epoch=self._epoch;host_id=metadata['host_id']
                operation='saved_connection' if saved else 'pending_registration' if self._pending_client else 'new_registration'
            client=saved['client_id'] if saved else (self._pending_client or 'dynamic_agent_client')
            state=secrets.token_urlsafe(32);nonce=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64)
            challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
            transport=self._transport
            if transport is None:
                from chatgpt_http import DISCOVERY,OfficialLoginContext,validate_discovery
                context=OfficialLoginContext()
                def transport(url,form=None):return _request_json(url,form,opener=context.opener)
                discovery=transport(DISCOVERY)
                try:validate_discovery(discovery)
                except (ValueError,TypeError):raise AuthError('官方登录服务信息与允许的地址不一致，已停止登录。',stage='oauth_discovery',code='configuration') from None
            if cancel_event.is_set() or self._epoch!=epoch:raise AuthError('登录已取消。')
            received={}
            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*args):pass
                def do_GET(handler):
                    try:
                        result=parse_callback(handler.path,handler.headers.get('Host'),f'127.0.0.1:{handler.server.server_port}',state,client)
                        if received:raise AuthError('已处理。')
                        received.update(result);status=200;body=b'Yingzao: callback received. Return to the app to see verification status.'
                    except Exception:status=400;body=b'Invalid callback. Return to Yingzao.'
                    handler.send_response(status);handler.send_header('Content-Type','text/plain; charset=utf-8');handler.send_header('Content-Length',str(len(body)));handler.send_header('Cache-Control','no-store');handler.send_header('Referrer-Policy','no-referrer');handler.send_header('Content-Security-Policy',"default-src 'none'");handler.end_headers();handler.wfile.write(body)
            with CallbackServer(('127.0.0.1',0),Handler) as server:
                server.timeout=.2;redirect=f'http://127.0.0.1:{server.server_port}/auth/callback'
                params={'client_id':client,'ext_agent_host_id':host_id,'response_type':'code','redirect_uri':redirect,'scope':STANDARD_SCOPES if standard_reconnect else SCOPES,'resource':RESOURCE,'state':state,'nonce':nonce,'code_challenge_method':'S256','code_challenge':challenge}
                if standard_reconnect:params['prompt']='consent'
                if client=='dynamic_agent_client':params['agent_name_hint']=APP_NAME
                if cancel_event.is_set() or self._epoch!=epoch:raise AuthError('登录已取消。')
                if not self._browser_open(AUTHORIZE+'?'+urlencode(params)):raise AuthError('无法打开系统浏览器；未交换凭据。')
                deadline=time.monotonic()+timeout
                while not received:
                    if cancel_event.is_set() or self._epoch!=epoch:raise AuthError('登录已取消。')
                    if time.monotonic()>=deadline:raise AuthError('登录等待已超时，请重新开始。')
                    server.handle_request()
            if received.get('denied'):raise AuthError('你未授权本次登录，没有交换凭据。')
            if cancel_event.is_set() or self._epoch!=epoch:raise AuthError('登录已取消。')
            issued=received['client_id']
            # Keep failed new-registration exchanges reusable in this process only.
            # Do not persist this unverified client as an account registration.
            if not saved:self._pending_client=issued
            tokens=transport(TOKEN,{'grant_type':'authorization_code','client_id':issued,'code':received['code'],'code_verifier':verifier,'redirect_uri':redirect,'resource':RESOURCE})
            # Validate token-response shape before fetching public keys, including
            # injected transports returning a HTTP-200 OAuth error object.
            if not isinstance(tokens,dict):raise _http_auth_error('oauth_token',200,response_shape='json_other')
            if 'error' in tokens:
                raise _http_auth_error('oauth_token',200,oauth_code=_oauth_error_code(tokens),response_shape='oauth_error')
            access=tokens.get('access_token');expires=tokens.get('expires_in');scope=tokens.get('scope','');identity=tokens.get('id_token');token_type=tokens.get('token_type')
            if not isinstance(identity,str) or not 1<=len(identity)<=32768 or not isinstance(token_type,str) or token_type.lower()!='bearer' or not isinstance(access,str) or not 1<=len(access)<=32768 or not isinstance(expires,(int,float)) or isinstance(expires,bool) or not math.isfinite(expires) or not 0<expires<=86400 or not isinstance(scope,str):
                raise _http_auth_error('oauth_token',200,response_shape='json_object')
            claims=validate_identity(tokens.get('id_token'),issued,nonce,transport(JWKS))
            if saved and claims['sub']!=saved['subject']:raise AuthError('账户身份与所选注册不一致，原账户不会被替换。')
            granted=set(scope.split());enabled={'resource.invoke','chatgpt.tokens.use.direct'}<=granted
            with self._lock:
                if cancel_event.is_set() or self._epoch!=epoch:raise AuthError('登录已取消。')
                profile=saved or next((p for p in metadata['profiles'] if p['client_id']==issued and p['subject']==claims['sub']),None)
                newly_registered=profile is None
                if profile is None:
                    if len(metadata['profiles'])>=100:raise AuthError('已达到本机注册记录上限，请使用已有账户。')
                    if any(p['client_id']==issued for p in metadata['profiles']):raise AuthError('注册身份冲突，未覆盖记录。')
                    profile={'profile_id':uuid.uuid4().hex,'label':'ChatGPT 账户 '+str(len(metadata['profiles'])+1),'client_id':issued,'subject':claims['sub'],'issuer':ISSUER}
                    metadata['profiles'].append(profile)
                self._save()
                if self._pending_client==issued:self._pending_client=None
                self._active={**profile,'access_token':access,'expires_at':min(time.time()+expires,float(claims['exp'])),'plan_enabled':enabled}
                # ID and any unexpected refresh tokens are intentionally not retained.
                return self.status()|{'newly_registered':newly_registered}
        except AuthError as exc:
            exc.operation=operation
            raise
        except Exception:raise AuthError('登录未完成，原账户不会被替换。未自动重试；不要分享授权链接或凭据。',operation=operation) from None
        finally:
            try:
                if context is not None:context.close()
            finally:self._attempt_lock.release()
