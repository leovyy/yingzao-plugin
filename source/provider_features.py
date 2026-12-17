"""Bounded, explicitly invoked provider discovery and reasoning settings.

A listed model ID is not proof of Responses, image, vision, or effort support.
No feature probing, alternate endpoint guesses, or silent fallback is performed.
'off' omits the effort parameter; it does NOT promise the model will not reason.
Contracts: https://developers.openai.com/api/reference/resources/models/methods/list
https://developers.openai.com/api/docs/guides/reasoning
"""
import json
import os
import re
from errors import ProviderError, provider_error
from urllib.request import Request
from provider_config import DEFAULT_BASE_URL, endpoint, configured_api_opener, validate_base_url

EFFORTS = ('off', 'low', 'medium', 'high')
IMAGE_QUALITY = ('low', 'medium', 'high', 'xhigh', 'max')
MAX_MODELS = 1000
MAX_MODEL_RESPONSE_BYTES = 1024 * 1024


def reasoning_payload(config):
    effort = config.get('reasoning_effort', 'off')
    if effort not in EFFORTS:
        raise ValueError('Unsupported reasoning effort; use off, low, medium, or high.')
    return {} if effort == 'off' else {'reasoning': {'effort': effort}}


def image_options(config):
    """Send only explicitly declared quality values; auto uses provider defaults."""
    quality=config.get('quality','auto')
    if quality != 'auto' and quality not in IMAGE_QUALITY:
        raise ProviderError('图片质量设置无效，请重新选择。','configuration','image',outcome='not_sent')
    supported=config.get('supported_quality',[])
    if quality=='auto':return {}
    if not supported:
        raise ProviderError('服务尚未声明支持质量参数，请使用“服务默认”，或在服务设置中确认质量能力。',
                            'parameters','image',outcome='not_sent')
    if not isinstance(supported,(tuple,list)) or quality not in supported:
        raise ProviderError('所选服务未声明支持此质量，请改用服务默认或受支持的质量。',
                            'parameters','image',outcome='not_sent')
    return {'quality':quality}


def capability_states(config, verified=()):
    """Metadata only: a model name is never used to guess interface capability."""
    capabilities={name:'unverified' for name in ('models','image_generation','image_edit','responses','vision','quality')}
    declared=config.get('capabilities',{})
    if isinstance(declared,dict):
        for name,state in declared.items():
            if name in capabilities and state in ('unverified','declared','verified','unsupported'):
                capabilities[name]=state
    if config.get('supported_quality'):capabilities['quality']='declared'
    for name in verified:
        if name in capabilities:capabilities[name]='verified'
    return capabilities


def check_connection(config, api_key=None):
    """Explicit read-only authenticated model-catalog check; never paid probing."""
    try:
        models=list_models(config,api_key=api_key)
        message='已连接并读取模型目录；图片生成、编辑与文字能力仍需实际任务验证。'
        if models and all(name.lower().startswith(('gpt-image','dall-e','imagen-')) for name in models):
            message+=' 当前密钥的目录仅列出生图模型；未发现文字/视觉模型。直接出图和修改可用，检查/自动返工须另行开通并配置视觉模型。'
        return {'ok':True,'status':'reachable','message':message,
                'model_count':len(models),'models':models,'capabilities':capability_states(config,('models',))}
    except Exception as exc:
        error=exc if isinstance(exc,ProviderError) else ProviderError(
            '无法读取模型目录，请检查服务地址、密钥及中转授权；也可手动填写图片模型。',
            'configuration','models',outcome='not_sent')
        return {'ok':False,'status':'error','message':str(error),'model_count':0,'models':[],
                'capabilities':capability_states(config),'error':error.as_dict()}


def list_models(config, api_key=None):
    """One authenticated GET to the chosen provider's /models; return safe IDs."""
    from robot import RobotError
    key = os.environ.get('OPENAI_API_KEY', '') if api_key is None else api_key
    if not isinstance(key, str) or not key or len(key) > 4096 or not key.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in key):
        raise RobotError('API credential required to list models. No request sent.')
    try:
        url = endpoint(config.get('base_url', DEFAULT_BASE_URL), 'models')
    except (ValueError, TypeError, AttributeError):
        raise RobotError('Invalid provider configuration. No model-list request sent.') from None
    approved_configured_relay = False
    if os.getenv('IMAGE_ROBOT_ALLOW_RELAY') == '1':
        try:
            approved_configured_relay = url == validate_base_url(os.getenv('IMAGE_ROBOT_BASE_URL', '')) + '/models'
        except ValueError:
            pass
    if url != DEFAULT_BASE_URL + '/models' and config.get('relay_consent') is not True and not approved_configured_relay:
        raise RobotError('Explicit relay consent required to send credentials and list models.')
    request = Request(url, headers={'Authorization': 'Bearer ' + key,
                                   'Accept': 'application/json'}, method='GET')
    try:
        with configured_api_opener(request).open(request, timeout=30) as response:
            raw = response.read(MAX_MODEL_RESPONSE_BYTES + 1)
        if len(raw) > MAX_MODEL_RESPONSE_BYTES:
            raise ValueError('oversized model response')
        result = json.loads(raw)
        rows = result.get('data') if isinstance(result, dict) else None
        if not isinstance(rows, list) or len(rows) > MAX_MODELS:
            raise ValueError('invalid or oversized model list')
        ids = set()
        for row in rows:
            model = row.get('id') if isinstance(row, dict) else None
            # IDs remain opaque, not capabilities. Reject controls/markup/paths
            # with query syntax; accept common relay namespace/model formats.
            if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}', model):
                raise ValueError('unsafe model ID')
            ids.add(model)
        return sorted(ids)
    except Exception as exc:
        # Provider errors may contain credentials or echoed request headers.
        raise provider_error(exc,stage='models') from None
