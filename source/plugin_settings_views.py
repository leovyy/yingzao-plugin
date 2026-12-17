"""Native settings and sealed local credential forms. No plaintext keys in MCP."""
import base64,copy,hashlib,json,secrets,threading,time
PANES={'api':'连接与密钥','memory':'工作记忆','aesthetics':'审美库','storage':'本地资料与更新','workflows':'工作流库'}
API_FIELDS={'IMAGE_ROBOT_BASE_URL','OPENAI_TEXT_MODEL','OPENAI_IMAGE_MODEL','OPENAI_VISION_MODEL','IMAGE_ROBOT_ALLOW_RELAY','IMAGE_ROBOT_ASSISTANT_ENABLED','IMAGE_ROBOT_ASSISTANT_BASE_URL','IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY','IMAGE_ROBOT_ASSISTANT_PROTOCOL','IMAGE_ROBOT_IMAGE_STREAM'}
API_NATIVE={
 'api_base':('IMAGE_ROBOT_BASE_URL',dict(type='string',title='图片服务地址',maxLength=2048)),
 'api_image_model':('OPENAI_IMAGE_MODEL',dict(type='string',title='生图模型',maxLength=256)),
 'api_text_model':('OPENAI_TEXT_MODEL',dict(type='string',title='文字模型',maxLength=256)),
 'api_vision_model':('OPENAI_VISION_MODEL',dict(type='string',title='看图模型（留空沿用文字模型）',maxLength=256)),
 'api_image_stream':('IMAGE_ROBOT_IMAGE_STREAM',dict(type='boolean',title='请求生成过程图',
    description='用于支持流式预览的内部图片服务。收到真实过程图时在节点展示，原图归档后再进入自审。')),
 'api_relay':('IMAGE_ROBOT_ALLOW_RELAY',dict(type='boolean',title='允许向图片服务发送需求与参考')),
 'api_assistant_enabled':('IMAGE_ROBOT_ASSISTANT_ENABLED',dict(type='boolean',title='使用独立文字与看图服务')),
 'api_assistant_base':('IMAGE_ROBOT_ASSISTANT_BASE_URL',dict(type='string',title='独立文字与看图服务地址',maxLength=2048)),
 'api_assistant_protocol':('IMAGE_ROBOT_ASSISTANT_PROTOCOL',dict(type='string',title='独立服务协议',enum=['responses','chat_completions'])),
 'api_assistant_relay':('IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY',dict(type='boolean',title='允许向独立服务发送内容'))}
MODEL_NATIVE={
 'model_enabled':('enabled',dict(type='boolean',title='启用独立 3D 服务')),
 'model_geometry':('geometry_resolution',dict(type='string',title='3D 母版几何精度',enum=['2k','standard'])),
 'model_texture':('texture_resolution',dict(type='string',title='3D 母版贴图精度',enum=['4k','8k','2k']))}
_SESSIONS={}
_SESSION_LOCK=threading.RLock()

def _credential_session(app,service):
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    with _SESSION_LOCK:
        now=time.monotonic()
        for key,row in list(_SESSIONS.items()):
            if row['expires']<now:_SESSIONS.pop(key)
        # A small bounded cache; each read gets a new single-use encryption key.
        while len(_SESSIONS)>=16:_SESSIONS.pop(next(iter(_SESSIONS)))
        ident=secrets.token_urlsafe(24);key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        _SESSIONS[ident]=dict(key=key,root=str(app.root.resolve()),service=service,expires=now+600)
    public=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    return dict(id=ident,public_key=base64.b64encode(public).decode(),algorithm='RSA-OAEP-256+A256GCM')

def _unseal(app,service,envelope):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not isinstance(envelope,dict) or set(envelope)!={'id','key','iv','data'}:raise ValueError('加密表单无效，请重新读取设置。')
    with _SESSION_LOCK:
        session=_SESSIONS.pop(envelope['id'],None)
    if not session or session['expires']<time.monotonic() or session['root']!=str(app.root.resolve()) or session['service']!=service:raise ValueError('加密表单已过期或已使用，请重新读取设置；没有重放保存。')
    try:
        decoded={k:base64.b64decode(envelope[k],validate=True) for k in ('key','iv','data')}
        if len(decoded['key'])!=256 or len(decoded['iv'])!=12 or len(decoded['data'])>32768:raise ValueError()
        key=session['key'].decrypt(decoded['key'],padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        value=json.loads(AESGCM(key).decrypt(decoded['iv'],decoded['data'],envelope['id'].encode()))
        allowed={'OPENAI_API_KEY','OPENAI_ASSISTANT_API_KEY'} if service=='api' else {'api_key'}
        if not isinstance(value,dict) or set(value)-allowed or any(not isinstance(v,str) or len(v)>8192 or any(ord(c)<32 for c in v) for v in value.values()):raise ValueError()
        return value
    except Exception:raise ValueError('加密表单校验失败，请重新读取设置；未保存密钥。') from None

def connection(app,service='api',action='read',values=None,revision=None,sealed_credentials=None,target=None,roles=None,request_id=None,confirm_paid=False):
    if service not in ('api','model'):raise ValueError('服务设置类别无效。')
    if action!='save' and (values is not None or sealed_credentials is not None):raise ValueError('只有保存操作接收表单。')
    if service=='api':
        if action=='read':result=preferences(app)
        elif action=='save':
            before=preferences(app)
            if revision!=before['revision']:raise ValueError('配置已被其他窗口修改，请重新读取后保存。')
            if not isinstance(values,dict) or set(values)-API_FIELDS:raise ValueError('连接设置不接受明文密钥。')
            secret=_unseal(app,service,sealed_credentials) if sealed_credentials is not None else {}
            if secret:
                from configured_production import save_settings
                save_settings(app,dict(values,**secret))
            else:preferences(app,'save',values,revision)
            result=preferences(app);result['saved']=True
        elif action=='catalog':return preferences(app,'catalog',target=target)
        elif action=='check':
            if confirm_paid is not True:raise ValueError('计费能力测试需要明确确认。')
            from configured_production import plugin_check_settings
            return plugin_check_settings(app,roles,request_id)
        else:raise ValueError('连接设置操作无效。')
    else:
        from model_service_settings import public_settings,save_settings,check_settings,path_for
        path=path_for(app);raw=path.read_bytes() if path.exists() else b''
        fingerprint=hashlib.sha256(raw).hexdigest()
        if action=='save':
            if revision!=fingerprint:raise ValueError('3D 配置已变化，请重新读取。')
            if not isinstance(values,dict) or set(values)-{'enabled','geometry_resolution','texture_resolution','forget_key'}:raise ValueError('3D 设置不接受明文密钥。')
            secret=_unseal(app,service,sealed_credentials) if sealed_credentials is not None else {}
            save_settings(app,dict(values,**secret))
        elif action=='check':return check_settings(app)
        elif action!='read':raise ValueError('3D 设置操作无效。')
        result=public_settings(app);result['revision']=hashlib.sha256(path.read_bytes() if path.exists() else b'').hexdigest()
    result['credential_session']=_credential_session(app,service)
    return result

def open_view(bridge,pane):
    if pane not in (*PANES, 'settings'):raise ValueError('设置分区无效。')
    from api_plugin import workbench
    from urllib.parse import urljoin
    panel=workbench(bridge,open_browser=False)
    return dict(pane=pane,title=PANES.get(pane,'映造设置'),settings_surface='local_settings_page',
                local_plugin_url=urljoin(panel['url'],'plugin.html#'+pane),
                browser_launch_accepted=False,model_calls=0)

def preferences(app,action='read',values=None,revision=None,target=None):
    if values is not None and action not in ('save','validate'):raise ValueError('仅保存操作接收非密钥配置。')
    from api_settings import _read,_write
    from provider_config import DEFAULT_BASE_URL,validate_base_url
    path=app.root/'api-settings.json'
    raw=path.read_bytes() if path.exists() else b'';fingerprint=hashlib.sha256(raw).hexdigest()
    value=_read(path) or dict(version=1,settings={})
    if action=='catalog':
        if target not in ('image','assistant'):raise ValueError('请选择已保存的服务类别。')
        from configured_production import model_catalog
        return model_catalog(app,target)
    if action in ('save','validate'):
        if revision!=fingerprint:raise ValueError('配置已变化，重新读取后保存；没有覆盖其他窗口。')
        if not isinstance(values,dict) or set(values)-API_FIELDS or any(not isinstance(v,str) or len(v)>2048 for v in values.values()):raise ValueError('仅接受非密钥配置；密钥只在本机表单填写。')
        updated=copy.deepcopy(value);settings=updated['settings'];settings.update(values)
        for field in ('IMAGE_ROBOT_ALLOW_RELAY','IMAGE_ROBOT_ASSISTANT_ENABLED','IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY'):
            if field in values and values[field] not in ('0','1',''):raise ValueError('服务开关无效。')
        for field,credential in (('IMAGE_ROBOT_BASE_URL','credential'),('IMAGE_ROBOT_ASSISTANT_BASE_URL','assistant_credential')):
            if field in values and values[field]:settings[field]=validate_base_url(values[field])
            if value.get(credential) and settings.get(field,'')!=value['settings'].get(field,''):raise ValueError('切换已有密钥的服务地址，请在本机密钥页为新地址重新保存；原配置未更改。')
        if 'IMAGE_ROBOT_ASSISTANT_PROTOCOL' in values and values['IMAGE_ROBOT_ASSISTANT_PROTOCOL'] not in ('responses','chat_completions',''):raise ValueError('服务协议无效。')
        current=path.read_bytes() if path.exists() else b''
        if hashlib.sha256(current).hexdigest()!=fingerprint:raise ValueError('保存期间配置变化，请重新读取。')
        if action=='save':
            path.parent.mkdir(parents=True,exist_ok=True);_write(path,updated);value=updated;fingerprint=hashlib.sha256(path.read_bytes()).hexdigest()
    elif action!='read':raise ValueError('配置操作无效。')
    return dict(values={k:value['settings'].get(k,'') for k in API_FIELDS},defaults=dict(IMAGE_ROBOT_BASE_URL=DEFAULT_BASE_URL,OPENAI_IMAGE_MODEL='gpt-image-1',OPENAI_TEXT_MODEL='gpt-4.1-mini',IMAGE_ROBOT_ASSISTANT_PROTOCOL='responses'),image_key_saved=bool(value.get('credential')),assistant_key_saved=bool(value.get('assistant_credential')),revision=fingerprint,saved=action=='save',model_calls=0,secrets_loaded=False)
