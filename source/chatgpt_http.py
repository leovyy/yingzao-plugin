"""Attempt-local anonymous HTTP context for the independent ChatGPT sign-in.

No browser or other application's cookies are imported. Discovery, code
exchange and public-key requests share server-set cookies in memory only.
Reusing an urllib opener does not imply a pooled or reused TCP connection.
"""
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.request import Request

DISCOVERY = 'https://auth.openai.com/.well-known/openid-configuration'
ISSUER = 'https://auth.openai.com'
AUTHORIZE = ISSUER + '/api/accounts/authorize'
TOKEN = ISSUER + '/api/accounts/oauth/token'
JWKS = ISSUER + '/.well-known/jwks.json'

_DISCOVERY_FIELDS = {
    'issuer': ISSUER,
    'authorization_endpoint': AUTHORIZE,
    'token_endpoint': TOKEN,
    'jwks_uri': JWKS,
}
_LOGIN_REQUESTS = {DISCOVERY: 'GET', TOKEN: 'POST', JWKS: 'GET'}


def validate_discovery(value):
    """Verify public metadata without accepting a new destination or method.

    Extra standard metadata is intentionally ignored; the four routing and
    identity fields must match the app's fixed official contract exactly.
    """
    if not isinstance(value, dict) or any(
        value.get(name) != expected for name, expected in _DISCOVERY_FIELDS.items()
    ):
        raise ValueError('官方登录服务信息不匹配，已停止本次授权。')
    return dict(_DISCOVERY_FIELDS)


class _AuthCookiePolicy(DefaultCookiePolicy):
    """Accept server cookies only from this context's fixed official origin."""
    def set_ok(self, cookie, request):
        return request.origin_req_host == 'auth.openai.com' and super().set_ok(cookie, request)

    def return_ok(self, cookie, request):
        return request.origin_req_host == 'auth.openai.com' and super().return_ok(cookie, request)


class _LoginOpener:
    """Restrict the cookie-bearing opener to three exact login endpoints."""
    def __init__(self, owner):
        self._owner = owner

    def open(self, request, data=None, timeout=30):
        owner = self._owner
        if owner.closed:
            raise ValueError('本次登录网络上下文已关闭。')
        req = request if isinstance(request, Request) else Request(request, data=data)
        if data is not None and isinstance(request, Request):
            req.data = data
        if _LOGIN_REQUESTS.get(req.full_url) != req.get_method():
            raise ValueError('登录网络上下文不支持此地址或请求方式。')
        return owner._http.open(req, timeout=timeout)


class OfficialLoginContext:
    """One sign-in attempt's server cookies, discarded on success or failure."""
    def __init__(self):
        from provider_config import official_opener
        self._cookies = CookieJar(policy=_AuthCookiePolicy())
        self._http = official_opener(cookie_jar=self._cookies)
        self.closed = False
        self.opener = _LoginOpener(self)

    def __enter__(self):
        if self.closed:
            raise ValueError('本次登录网络上下文已关闭。')
        return self

    def __exit__(self, *unused):
        self.close()

    def close(self):
        if not self.closed:
            self.closed = True
            self._cookies.clear()
            self._http.close()
            self._http = None

    def __repr__(self):
        return '<OfficialLoginContext closed=' + str(self.closed) + '>'
