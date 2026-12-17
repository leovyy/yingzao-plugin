"""Independent local 3D-service configuration; never borrow 2D credentials."""
import base64,copy,json,threading,time,os,math
from pathlib import Path
from api_settings import _crypt,_write

LOCK=threading.RLock()
DEFAULT=dict(schema=1,provider='meshy',enabled=False,base_url='https://api.meshy.ai',ai_model='meshy-7.1',geometry_resolution='2k',texture_model='meshy-7',texture_resolution='4k')
FIELDS={'enabled','api_key','forget_key','geometry_resolution','texture_resolution'}

def root_path(value):return Path(value if isinstance(value,(str,os.PathLike)) else value.root)
def path_for(value):return root_path(value)/'model-service-settings.json'
def _read(value):
    path=path_for(value)
    if path.is_symlink():raise ValueError('3D 服务设置不能使用符号链接。')
    if not path.exists():return dict(settings=copy.deepcopy(DEFAULT))
    if path.stat().st_size>65536:raise ValueError('3D 服务设置过大。')
    try:
        doc=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(doc,dict):raise ValueError()
        settings=doc['settings']
        if not isinstance(settings,dict):raise ValueError()
        if set(settings)!=set(DEFAULT) or any(settings[k]!=DEFAULT[k] for k in ('schema','provider','base_url','ai_model','texture_model')):raise ValueError()
        if type(settings['enabled']) is not bool or settings['geometry_resolution'] not in ('2k','standard') or settings['texture_resolution'] not in ('2k','4k','8k'):raise ValueError()
        if set(doc)-{'settings','credential','last_check'}:raise ValueError()
        return doc
    except (ValueError,KeyError,TypeError):raise ValueError('3D 服务配置无效，请重新保存；不会读取图片 API 密钥。') from None

def public_settings(value):
    with LOCK:doc=_read(value)
    result=dict(doc['settings']);configured=bool(doc.get('credential'))
    result.update(configured=configured,credential_storage='windows_dpapi_current_user',status='disabled' if not result['enabled'] else 'saved_not_verified' if configured else 'not_configured',last_check=doc.get('last_check'))
    return result

def save_settings(value,updates):
    if not isinstance(updates,dict) or set(updates)-FIELDS:raise ValueError('3D 服务只接受启用、独立密钥及精度设置。')
    if any(k in updates and type(updates[k]) is not bool for k in ('enabled','forget_key')):raise ValueError('3D 服务开关须为布尔值。')
    if 'api_key' in updates and (not isinstance(updates['api_key'],str) or len(updates['api_key'])>8192 or any(ord(c)<32 for c in updates['api_key'])):raise ValueError('3D 服务密钥格式无效。')
    for key,allowed in [('geometry_resolution',('2k','standard')),('texture_resolution',('2k','4k','8k'))]:
        if key in updates and updates[key] not in allowed:raise ValueError('不支持的3D精度档位；不会自动降级。')
    with LOCK:
        doc=_read(value);settings=doc['settings']
        for key in ('enabled','geometry_resolution','texture_resolution'):
            if key in updates:settings[key]=updates[key]
        if updates.get('forget_key'):doc.pop('credential',None)
        key=updates.get('api_key','').strip()
        if key:
            secret=json.dumps(dict(provider='meshy',base_url=DEFAULT['base_url'],key=key)).encode()
            doc['credential']=base64.b64encode(_crypt(secret)).decode('ascii')
        doc.pop('last_check',None);path=path_for(value);path.parent.mkdir(parents=True,exist_ok=True);_write(path,doc)
    return public_settings(value)

def private_settings(value,*,require_enabled=True):
    with LOCK:doc=_read(value)
    settings=dict(doc['settings'])
    if require_enabled and not settings['enabled']:raise ValueError('专用3D服务未启用；不会改用2D图片服务或手工配方。')
    if not doc.get('credential'):raise ValueError('专用3D服务未配置密钥，请在插件设置填写；不接受聊天传密钥。')
    try:
        secret=json.loads(_crypt(base64.b64decode(doc['credential'],validate=True),decrypt=True))
        if secret.get('provider')!='meshy' or secret.get('base_url')!=DEFAULT['base_url'] or not isinstance(secret.get('key'),str) or not secret['key']:raise ValueError()
        settings['api_key']=secret['key'];return settings
    except Exception:raise ValueError('当前 Windows 用户无法读取专用3D密钥，请在插件设置重新保存。') from None

def check_settings(value):
    """Official free balance GET; no create/generation request or automatic retry."""
    checked=time.time()
    with LOCK:
        before=_read(value)
        token=json.dumps([before['settings'],before.get('credential')],sort_keys=True)
    try:
        settings=private_settings(value,require_enabled=False)
        from remote_model_jobs import api_request,RemoteRequestError
        reply=api_request(settings,'GET','/openapi/v1/balance');balance=reply.get('balance')
        if type(balance) not in (int,float) or not math.isfinite(balance) or balance<0:raise ValueError('鉴权响应未包含有效余额。')
        result=dict(ok=True,status='authenticated',http_status=200,balance=balance,checked_at=checked,message='专用3D服务鉴权成功；尚未启动生成，也不代表产物质量已验收。',billable_task_started=False)
    except Exception as exc:
        status=getattr(exc,'http_status',None)
        result=dict(ok=False,status='not_configured' if isinstance(exc,ValueError) else 'check_failed',http_status=status,checked_at=checked,message='专用3D服务尚未配置或鉴权未成功；未启动生成。',billable_task_started=False)
    with LOCK:
        doc=_read(value)
        if json.dumps([doc['settings'],doc.get('credential')],sort_keys=True)!=token:
            return dict(ok=False,status='settings_changed',http_status=None,checked_at=checked,message='检查期间3D设置已更改；旧配置检查不适用于当前配置，未启动生成。',billable_task_started=False)
        doc['last_check']=result;path=path_for(value);path.parent.mkdir(parents=True,exist_ok=True);_write(path,doc)
    return result
