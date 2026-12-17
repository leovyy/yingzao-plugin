"""Local API preferences; credentials are Windows DPAPI current-user ciphertext."""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import uuid

FIELDS = frozenset(('IMAGE_ROBOT_BASE_URL', 'IMAGE_ROBOT_ALLOW_RELAY', 'IMAGE_ROBOT_TEXT_MODE',
    'IMAGE_ROBOT_REASONING_EFFORT', 'IMAGE_ROBOT_IMAGE_RESERVE_USD', 'IMAGE_ROBOT_TEXT_RESERVE_USD',
    'OPENAI_TEXT_MODEL', 'OPENAI_IMAGE_MODEL', 'OPENAI_VISION_MODEL',
    'IMAGE_ROBOT_QUALITY', 'IMAGE_ROBOT_SUPPORTED_QUALITY', 'IMAGE_ROBOT_DEFAULT_MODE',
    'IMAGE_ROBOT_DEFAULT_WORKFLOW', 'IMAGE_ROBOT_MAX_REVISIONS', 'IMAGE_ROBOT_MAX_IMAGES',
    'IMAGE_ROBOT_MAX_CALLS', 'IMAGE_ROBOT_AUTO_REVIEW', 'IMAGE_ROBOT_MAX_AUTO_REWORKS',
    'IMAGE_ROBOT_ASSISTANT_SOURCE','IMAGE_ROBOT_CHATGPT_MODEL',
    'IMAGE_ROBOT_ASSISTANT_ENABLED','IMAGE_ROBOT_ASSISTANT_BASE_URL','IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY',
    'IMAGE_ROBOT_ASSISTANT_PROTOCOL','IMAGE_ROBOT_SEARCH_POLICY','IMAGE_ROBOT_AUTO_REWORK','IMAGE_ROBOT_IMAGE_STREAM','IMAGE_ROBOT_DEFAULT_STYLE'))

class SettingsError(ValueError): pass

def _crypt(data, decrypt=False):
    if os.name != 'nt': raise SettingsError('记住密钥需要 Windows 当前用户加密支持。')
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    library = ctypes.WinDLL('crypt32', use_last_error=True)
    function = library.CryptUnprotectData if decrypt else library.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise SettingsError('Windows 无法解密或保存密钥。请在当前 Windows 用户下重新输入。')
    free = ctypes.WinDLL('kernel32', use_last_error=True).LocalFree
    free.argtypes = [ctypes.c_void_p]; free.restype = ctypes.c_void_p
    try: return ctypes.string_at(output.data, output.size)
    finally: free(output.data)

def _read(path):
    path = Path(path)
    if path.is_symlink(): raise SettingsError('API 设置文件不能是符号链接。')
    if not path.exists(): return None
    if path.stat().st_size > 131072: raise SettingsError('API 设置文件过大，请重新保存。')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value,dict) or value.get('version') != 1 or not isinstance(value.get('settings'),dict):
        raise SettingsError('API 设置格式无效，请重新保存。')
    return value

def _write(path, value):
    path = Path(path)
    if path.is_symlink(): raise SettingsError('API 设置文件不能是符号链接。')
    temporary = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('x',encoding='utf-8') as stream:
            json.dump(value,stream,ensure_ascii=False,indent=2)
        temporary.replace(path)
    finally:
        if temporary.exists(): temporary.unlink()

def save_api_settings(path, values, remember_key=True, remember_assistant_key=None,*,allow_text_only=False):
    from ui_text import validate_account_settings
    try:
        checked = validate_account_settings(values,current_base=values.get('IMAGE_ROBOT_BASE_URL',''),
            current_assistant_base=values.get('IMAGE_ROBOT_ASSISTANT_BASE_URL',''),allow_text_only=allow_text_only)
        settings = {k:v for k,v in checked.items() if k in FIELDS}
        value = {'version':1,'settings':settings}
        if remember_key and checked.get('OPENAI_API_KEY'):
            secret = json.dumps({'base_url':settings['IMAGE_ROBOT_BASE_URL'],
                                 'key':checked['OPENAI_API_KEY']}).encode('utf-8')
            value['credential'] = base64.b64encode(_crypt(secret)).decode('ascii')
        if remember_assistant_key is None:remember_assistant_key=remember_key
        if remember_assistant_key and checked.get('OPENAI_ASSISTANT_API_KEY'):
            secret=json.dumps({'base_url':settings.get('IMAGE_ROBOT_ASSISTANT_BASE_URL',''),
                               'key':checked['OPENAI_ASSISTANT_API_KEY']}).encode('utf-8')
            value['assistant_credential']=base64.b64encode(_crypt(secret)).decode('ascii')
        _write(path,value)
    except SettingsError: raise
    except ValueError as exc:raise SettingsError(str(exc)) from None
    except Exception: raise SettingsError('无法保存 API 设置，未更改已保存配置。请检查目录写入权限。') from None

def load_api_settings(path):
    try:
        value = _read(path)
        if value is None: return {}
        settings = {k:v for k,v in value['settings'].items() if k in FIELDS and isinstance(v,str)}
        if value.get('credential'):
            secret = json.loads(_crypt(base64.b64decode(value['credential'],validate=True),decrypt=True))
            if secret.get('base_url') != settings.get('IMAGE_ROBOT_BASE_URL'):
                raise SettingsError('保存的密钥与服务地址不匹配，请重新输入并保存。')
            settings['OPENAI_API_KEY'] = secret['key']
        if value.get('assistant_credential'):
            secret=json.loads(_crypt(base64.b64decode(value['assistant_credential'],validate=True),decrypt=True))
            if secret.get('base_url')!=settings.get('IMAGE_ROBOT_ASSISTANT_BASE_URL'):
                raise SettingsError('保存的文字/看图密钥与服务地址不匹配，请重新输入并保存。')
            settings['OPENAI_ASSISTANT_API_KEY']=secret['key']
        from ui_text import validate_account_settings
        # Validate configuration without requesting or manufacturing a credential.
        return validate_account_settings(settings,existing_key='OPENAI_API_KEY' not in settings,
            current_base=settings.get('IMAGE_ROBOT_BASE_URL',''),
            existing_assistant_key='OPENAI_ASSISTANT_API_KEY' not in settings,
            current_assistant_base=settings.get('IMAGE_ROBOT_ASSISTANT_BASE_URL',''))
    except SettingsError: raise
    except Exception: raise SettingsError('无法读取 API 设置，请重新输入并保存。不会显示密钥或原始错误。') from None

def _credential_field(role):
    if role not in ('image','assistant'):raise SettingsError('密钥所属服务无效。')
    return 'credential' if role=='image' else 'assistant_credential'


def forget_api_key(path,role='image'):
    try:
        value = _read(path)
        if value is not None:
            value.pop(_credential_field(role),None)
            _write(path,value)
    except Exception: raise SettingsError('无法清除已保存的密钥，请检查文件权限。') from None

def restore_api_settings(path, environment):
    values = load_api_settings(path)
    if values:
        # A saved endpoint must never inherit a different provider's env key.
        environment.pop('OPENAI_API_KEY',None)
        environment.pop('OPENAI_ASSISTANT_API_KEY',None)
        environment.update(values)

def remembers_api_key(path,role='image'):
    try:
        value = _read(path)
        return bool(value.get(_credential_field(role))) if value is not None else os.name=='nt'
    except Exception: return False
