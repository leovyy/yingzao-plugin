"""Actionable, credential-free provider errors; never retain upstream bodies."""
import re
import socket
import ssl
from urllib.error import HTTPError, URLError


class RobotError(Exception):
    """Public application error base retained for desktop and loopback callers."""


class ProviderError(RobotError, RuntimeError):
    def __init__(self, message, code='request_failed', stage='request', http_status=None,
                 outcome='unknown', request_id=None):
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.http_status = http_status
        self.outcome = outcome
        self.request_id = _safe_request_id(request_id)

    def as_dict(self):
        return {'message': str(self), 'code': self.code, 'stage': self.stage,
                'http_status': self.http_status, 'outcome': self.outcome,
                'request_id': self.request_id}


def _safe_request_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
        return None
    if value.lower().startswith(('sk-', 'bearer')):
        return None
    return value


def provider_error(exc, stage='request'):
    """Classify exception types/status only, without reading bodies or str(exc)."""
    if isinstance(exc, ProviderError): return exc
    from provider_config import ProviderConfigError
    if isinstance(exc, ProviderConfigError):
        return ProviderError('服务地址或网络目标未通过校验，请核对公网 HTTPS 基础地址及代理配置。',
                             'configuration', stage, outcome='not_sent')
    if isinstance(exc, HTTPError):
        status = exc.code
        code, message = {
            400: ('parameters', '服务拒绝了请求参数，请检查模型、尺寸和质量选项。'),
            401: ('authentication', 'API 密钥未通过验证，请打开服务设置重新输入该服务的密钥。'),
            403: ('permission', '当前账户无权使用所选模型或接口，请检查服务权限。'),
            404: ('endpoint_or_model', '未找到接口或模型，请核对 API 基础地址及模型名称。'),
            408: ('timeout', '服务请求超时，结果尚不确定，请先查看服务端任务记录。'),
            429: ('rate_limit', '模型接口返回 HTTP 429（请求受限）。仅凭此状态码不能确认余额不足；请核对原服务的限流、用量与请求记录，不自动重试或切换服务。'),
        }.get(status, ('service_error', '服务暂时无法完成请求，请检查服务状态及任务记录。'))
        outcome = 'rejected' if 400 <= status < 500 and status != 408 else 'unknown'
        headers = exc.headers
        request_id = headers.get('x-request-id') if headers is not None else None
        return ProviderError(message, code, stage, status, outcome, request_id)
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, ssl.SSLCertVerificationError):
        return ProviderError('TLS 证书校验失败，请检查系统时间、网络及代理证书配置。',
                             'certificate', stage, outcome='not_sent')
    if isinstance(reason, socket.gaierror):
        return ProviderError('服务域名解析失败，请核对地址和网络设置。',
                             'dns', stage, outcome='not_sent')
    if isinstance(reason, ConnectionRefusedError):
        return ProviderError('无法连接所选服务，请检查地址、端口和网络。',
                             'connection', stage, outcome='not_sent')
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return ProviderError('请求等待超时；服务端结果尚不确定，请先检查任务记录，避免重复提交。',
                             'timeout', stage, outcome='unknown')
    if isinstance(exc, URLError):
        return ProviderError('网络连接未完成，请检查网络和服务配置；已提交请求的结果可能尚不确定。',
                             'network', stage, outcome='unknown')
    return ProviderError('服务未返回可识别的结果，请检查接口兼容性；请先核对任务记录再决定重试。',
                         'invalid_response', stage, outcome='unknown')
