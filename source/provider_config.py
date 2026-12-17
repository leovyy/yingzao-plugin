"""Restricted OpenAI-compatible provider URL construction.

Configuration validation never resolves DNS. Before EVERY actual request, call
assert_public_destination on its full URL, or use safe_opener() which resolves
and pins a public IP for each HTTPS connection, with redirects and proxies off.
The standalone assertion is not DNS pinning; use the supplied transport.
No credentials, connection tests, discovery or endpoint guessing happen here.
"""
import ipaddress
import re
import socket
from urllib.parse import urlsplit, urlunsplit

DEFAULT_BASE_URL = 'https://api.openai.com/v1'
ALLOWED_ENDPOINTS = frozenset(('responses', 'chat/completions', 'images/generations', 'images/edits', 'models'))


class ProviderConfigError(ValueError):
    """A supplied provider address cannot be used safely."""


def _public_ip(address):
    ip = ipaddress.ip_address(address)
    # Reject mapped/transition forms rather than allowing ambiguous destinations.
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped or ip.sixtofour or ip.teredo:
            return False
    return (ip.is_global and not ip.is_private and not ip.is_reserved
            and not ip.is_loopback and not ip.is_link_local
            and not ip.is_multicast and not ip.is_unspecified)


def validate_base_url(value):
    """Return a canonical HTTPS base URL, with no network or DNS activity.

    Public DNS names are syntactically accepted here, not declared safe/resolved.
    Custom base paths (e.g. /api/v1) are accepted; no /v1 suffix is invented.
    Percent encoding and unusual path characters are deliberately unsupported.
    """
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ProviderConfigError('Provider URL must be a nonempty HTTPS URL.')
    if any(ord(c) <= 32 or ord(c) == 127 for c in value) or '\\' in value:
        raise ProviderConfigError('Whitespace, controls and backslashes are not allowed in provider URLs.')
    if '%' in value or '?' in value or '#' in value:
        raise ProviderConfigError('Encoded escapes, queries and fragments are not allowed.')
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ProviderConfigError('Invalid provider URL authority.') from None
    if parsed.scheme.lower() != 'https' or not parsed.netloc or not host:
        raise ProviderConfigError('Provider URL must use HTTPS and have a host.')
    if parsed.username is not None or parsed.password is not None or '@' in parsed.netloc:
        raise ProviderConfigError('Credentials must not appear in the provider URL.')
    if parsed.netloc.endswith(':') or (port is not None and not 1 <= port <= 65535):
        raise ProviderConfigError('Invalid provider port.')
    if host.endswith('.'):
        raise ProviderConfigError('Trailing-dot hostnames are not supported.')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode('idna').decode('ascii').lower()
        except UnicodeError:
            raise ProviderConfigError('Invalid international hostname.') from None
        labels = host.split('.')
        if (len(host) > 253 or len(labels) < 2
                or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels)):
            raise ProviderConfigError('Use a fully qualified public hostname.')
        if (host == 'localhost' or host.endswith(('.localhost', '.local', '.internal', '.home', '.lan'))
                or re.fullmatch(r'[0-9.]+', host)):
            raise ProviderConfigError('Local and ambiguous numeric hostnames are not allowed.')
        authority_host = host
    else:
        if not _public_ip(str(ip)):
            raise ProviderConfigError('Provider IP must be publicly routable.')
        authority_host = '[' + ip.compressed + ']' if ip.version == 6 else ip.compressed
    path = parsed.path
    if path and (not path.startswith('/') or not re.fullmatch(r'/[A-Za-z0-9_~./-]*', path)):
        raise ProviderConfigError('Unsupported provider base path characters.')
    if any(segment in ('.', '..') for segment in path.split('/')) or '//' in path:
        raise ProviderConfigError('Relative or empty path segments are not allowed.')
    authority = authority_host + (':' + str(port) if port is not None and port != 443 else '')
    return urlunsplit(('https', authority, path.rstrip('/'), '', ''))


def endpoint(base, path):
    """Append exactly one of the supported API paths; never URL-join arbitrary input."""
    if path not in ALLOWED_ENDPOINTS:
        raise ProviderConfigError('Unsupported provider endpoint.')
    return validate_base_url(base) + '/' + path


def assert_public_destination(url, resolver=socket.getaddrinfo):
    """Resolve at request time and reject if ANY answer is non-public.

    No HTTP request is made. Errors fail closed. Resolver injection supports
    offline tests; production callers should leave it at socket.getaddrinfo.
    This does not authorize billing, data transfer or arbitrary endpoints.
    """
    normalized = validate_base_url(url)
    parsed = urlsplit(normalized)
    host = parsed.hostname
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            answers = resolver(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except (OSError, ValueError):
            raise ProviderConfigError('Provider DNS resolution failed; request blocked.') from None
        if not answers:
            raise ProviderConfigError('Provider DNS returned no addresses; request blocked.')
        try:
            for family, socktype, proto, canonname, sockaddr in answers:
                if family not in (socket.AF_INET, socket.AF_INET6) or not _public_ip(sockaddr[0]):
                    raise ProviderConfigError('Provider DNS includes a non-public address; request blocked.')
        except (ValueError, TypeError, IndexError):
            raise ProviderConfigError('Provider DNS answer is invalid or non-public; request blocked.') from None
    # Literal addresses were already checked by validate_base_url.


# The transport below pins the validated numeric destination for this connection.
# It ignores proxy environment variables, rejects redirects, and preserves the
# original DNS hostname for TLS SNI and certificate verification.
import http.client
import ssl
from urllib.request import HTTPHandler, HTTPSHandler, HTTPRedirectHandler, HTTPCookieProcessor, ProxyHandler, build_opener


def _public_addresses(host, port, resolver=socket.getaddrinfo):
    try:
        answers = resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError):
        raise ProviderConfigError('Provider DNS resolution failed; request blocked.') from None
    if not answers:
        raise ProviderConfigError('Provider DNS returned no addresses; request blocked.')
    validated = []
    try:
        for family, socktype, proto, canonname, sockaddr in answers:
            if family not in (socket.AF_INET, socket.AF_INET6) or not _public_ip(sockaddr[0]):
                raise ProviderConfigError('Provider DNS includes a non-public address; request blocked.')
            # Rebuild sockaddr using a canonical numeric IP and the intended port.
            address = str(ipaddress.ip_address(sockaddr[0]))
            target = (address, port) if family == socket.AF_INET else (address, port, 0, 0)
            validated.append((family, socket.SOCK_STREAM, proto, target))
    except (ValueError, TypeError, IndexError):
        raise ProviderConfigError('Provider DNS answer is invalid or non-public; request blocked.') from None
    return validated


class PublicHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection with public-IP DNS pinning and normal TLS validation."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Never accept weakened verification, even from an injected context.
        if self._context.verify_mode != ssl.CERT_REQUIRED or not self._context.check_hostname:
            raise ProviderConfigError('TLS certificate and hostname verification are required.')

    def connect(self):
        if self._tunnel_host:
            raise ProviderConfigError('Proxy tunnels are not supported.')
        host = self.host
        authority = '[' + host + ']' if ':' in host else host
        validate_base_url('https://' + authority + ':' + str(self.port))
        addresses = _public_addresses(host, self.port)
        last_error = None
        for family, socktype, proto, target in addresses:
            raw = socket.socket(family, socktype, proto)
            try:
                timeout = socket.getdefaulttimeout() if self.timeout is socket._GLOBAL_DEFAULT_TIMEOUT else self.timeout
                raw.settimeout(timeout)
                if self.source_address:
                    raw.bind(self.source_address)
                raw.connect(target)  # Numeric sockaddr: no second DNS lookup.
                self.sock = self._context.wrap_socket(raw, server_hostname=host)
                return
            except (OSError, ValueError) as exc:
                raw.close()
                last_error = exc
        raise OSError('Could not establish a verified public HTTPS connection.') from last_error


class PublicHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        # Validate the full URL before transport; only supported API callers should
        # construct requests with endpoint(), which provides path allowlisting.
        validate_base_url(req.full_url)
        # Python 3.12 removed HTTPSHandler._check_hostname. The SSL context
        # already enforces certificate and hostname validation.
        return self.do_open(PublicHTTPSConnection, req, context=self._context)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderConfigError('Provider redirects are blocked; no automatic retry.')


class _NoHTTP(HTTPHandler):
    def http_open(self, req):
        raise ProviderConfigError('Plain HTTP is not allowed.')


def safe_opener():
    """Return a proxy-free opener with pinned public HTTPS and no redirects."""
    return build_opener(ProxyHandler({}), PublicHTTPSHandler(), _NoRedirect(), _NoHTTP())


OFFICIAL_REQUESTS = {
    'https://auth.openai.com/.well-known/openid-configuration': 'GET',
    'https://auth.openai.com/.well-known/jwks.json': 'GET',
    'https://auth.openai.com/api/accounts/oauth/token': 'POST',
    'https://api.openai.com/v1/models': 'GET',
    'https://api.openai.com/v1/responses': 'POST',
}


class _OfficialHTTPSHandler(HTTPSHandler):
    allowed_requests = OFFICIAL_REQUESTS

    def https_request(self, req):
        if self.allowed_requests.get(req.full_url) != req.get_method():
            raise ProviderConfigError('Unsupported official connection endpoint or method.')
        return self.do_request_(req)


class _OfficialApiKeyHTTPSHandler(_OfficialHTTPSHandler):
    # Keep the API-key route separate from the account login/OAuth route.
    allowed_requests = {DEFAULT_BASE_URL + '/' + path: 'GET' if path == 'models' else 'POST'
                        for path in ALLOWED_ENDPOINTS}


def configured_api_opener(request):
    """Use the system proxy only for the fixed OpenAI API endpoints."""
    if urlsplit(request.full_url).hostname == 'api.openai.com':
        return build_opener(ProxyHandler(), _OfficialApiKeyHTTPSHandler(context=ssl.create_default_context()),
                            _NoRedirect(), _NoHTTP())
    return safe_opener()


def official_opener(cookie_jar=None):
    """Fixed OpenAI endpoints via system proxy, verified TLS, no redirects.

    Separate from arbitrary relay URLs. ProxyHandler reads Windows/system
    proxy settings, as QTO does. TLS checks the destination through CONNECT.
    """
    handlers = [ProxyHandler(), _OfficialHTTPSHandler(context=ssl.create_default_context()),
                _NoRedirect(), _NoHTTP()]
    # Authentication may retain only its own attempt-local, in-memory server
    # cookies. Other callers keep their existing cookie-free transport.
    if cookie_jar is not None:
        handlers.append(HTTPCookieProcessor(cookie_jar))
    return build_opener(*handlers)
