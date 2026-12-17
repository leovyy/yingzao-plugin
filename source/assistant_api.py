"""Public configuration and explicit protocol adaptation for a second API.

Credentials remain in Provider instances, never in task/config snapshots.
Selecting Chat Completions is explicit; unsupported search is never downgraded.
"""
import os
from provider_config import validate_base_url, DEFAULT_BASE_URL
from errors import ProviderError

PROTOCOLS = ('responses','chat_completions')

def assistant_config(environment=None):
    env=os.environ if environment is None else environment
    enabled=env.get('IMAGE_ROBOT_ASSISTANT_ENABLED','0')=='1'
    error='';base=''
    protocol=env.get('IMAGE_ROBOT_ASSISTANT_PROTOCOL','responses')
    try:base=validate_base_url(env.get('IMAGE_ROBOT_ASSISTANT_BASE_URL') or DEFAULT_BASE_URL)
    except (ValueError,TypeError):error='文字与看图服务地址无效，请重新填写。'
    if protocol not in PROTOCOLS:error='文字与看图服务协议无效，请明确选择 Responses 或 Chat Completions。'
    relay=bool(base and base!=DEFAULT_BASE_URL)
    consent=env.get('IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY')=='1'
    if relay and not consent:error='请明确同意独立文字与看图服务接收密钥、文字和待检查图片。'
    if not env.get('OPENAI_ASSISTANT_API_KEY') and not error:error='请填写独立文字与看图服务的 API 密钥。'
    available=bool(enabled and base and not error)
    return {'enabled':enabled,'base_url':base,'relay':relay,'relay_consent':consent,
            'available':available,'live_available':available,'protocol':protocol,'config_error':error if enabled else ''}

def active_assistant(config):
    return config.get('assistant_route')!='chatgpt' and bool(config.get('assistant_api',{}).get('enabled'))

def public_assistant(config):
    if not active_assistant(config):return None
    value=config['assistant_api']
    return {'base_url':value.get('base_url',''),'protocol':value.get('protocol','responses')}

def require_assistant(config):
    if active_assistant(config) and not config['assistant_api'].get('available'):
        raise ProviderError(config['assistant_api'].get('config_error') or '独立文字与看图服务尚未准备好。',code='configuration',stage='text',outcome='not_sent')

def _unsupported(message):
    return ProviderError(message,code='parameters',stage='responses',outcome='not_sent')

def adapt_request(payload,protocol):
    if protocol=='responses':return 'responses',payload
    if protocol!='chat_completions':raise _unsupported('文字与看图协议无效，未发送请求。')
    if any(t.get('type')!='function' for t in payload.get('tools',[])) or payload.get('max_tool_calls'):
        raise _unsupported('Chat Completions 模式不支持这里的内置资料搜索，请关闭“画之前查资料”或明确选择支持搜索的 Responses 服务。')
    messages=[]
    if payload.get('instructions'):messages.append({'role':'system','content':payload['instructions']})
    source=payload.get('input')
    if isinstance(source,str):messages.append({'role':'user','content':source})
    elif isinstance(source,list):
        for item in source:
            if isinstance(item,dict) and item.get('type')=='function_call':
                call={'id':item['call_id'],'type':'function','function':{'name':item['name'],'arguments':item['arguments']}}
                if messages and messages[-1].get('role')=='assistant' and 'tool_calls' in messages[-1]:messages[-1]['tool_calls'].append(call)
                else:messages.append({'role':'assistant','content':None,'tool_calls':[call]})
                continue
            if isinstance(item,dict) and item.get('type')=='function_call_output':
                messages.append({'role':'tool','tool_call_id':item['call_id'],'content':item['output']});continue
            if isinstance(item,dict) and item.get('type')=='reasoning':continue
            if not isinstance(item,dict) or item.get('role') not in ('user','assistant','system'):raise _unsupported('此文字服务不支持该输入格式。')
            parts=item.get('content')
            if isinstance(parts,str):content=parts
            elif isinstance(parts,list):
                content=[]
                for part in parts:
                    if not isinstance(part,dict):raise _unsupported('此文字服务不支持该输入格式。')
                    if part.get('type') in ('input_text','output_text') and isinstance(part.get('text'),str):content.append({'type':'text','text':part['text']})
                    elif part.get('type')=='input_image' and isinstance(part.get('image_url'),str):
                        if not part['image_url'].startswith('data:image/png;base64,'):raise _unsupported('看图输入必须为本机读取的 PNG 图片，不会抓取远程图片。')
                        content.append({'type':'image_url','image_url':{'url':part['image_url'],'detail':part.get('detail','auto')}})
                    else:raise _unsupported('此文字服务不支持该输入类型，未发送请求。')
            else:raise _unsupported('此文字服务不支持该输入格式。')
            messages.append({'role':item['role'],'content':content})
    else:raise _unsupported('文字与看图请求缺少输入，未发送请求。')
    result={'model':payload.get('model'),'messages':messages,'store':False}
    if payload.get('tools'):
        result['tools']=[{'type':'function','function':{k:v for k,v in t.items() if k!='type'}} for t in payload['tools']]
        if 'parallel_tool_calls' in payload:result['parallel_tool_calls']=payload['parallel_tool_calls']
    if 'max_output_tokens' in payload:result['max_completion_tokens']=payload['max_output_tokens']
    if isinstance(payload.get('reasoning'),dict) and payload['reasoning'].get('effort'):result['reasoning_effort']=payload['reasoning']['effort']
    return 'chat/completions',result

def normalize_response(value,protocol):
    if protocol=='responses':return value
    try:
        choice=value['choices'][0]
        if choice.get('finish_reason') not in (None,'stop','tool_calls'):raise ValueError()
        message=choice['message'];output=[]
        for call in message.get('tool_calls',[]):
            if call['type']!='function':raise ValueError()
            function=call['function']
            if not all(isinstance(v,str) and v for v in (call['id'],function['name'],function['arguments'])):raise ValueError()
            output.append(dict(type='function_call',call_id=call['id'],name=function['name'],arguments=function['arguments']))
        content=message.get('content')
        if isinstance(content,list):content='\n'.join(part['text'] for part in content if isinstance(part,dict) and part.get('type')=='text' and isinstance(part.get('text'),str))
        if isinstance(content,str) and content.strip():output.insert(0,{'type':'message','role':'assistant','content':[{'type':'output_text','text':content}]})
        if not output:raise ValueError()
        return {'output':output,'usage':value.get('usage',{})}
    except (KeyError,IndexError,TypeError,ValueError):
        raise ProviderError('文字与看图服务已返回，但没有可用的文字结果；请核对供应商记录。',code='invalid_response',stage='responses',outcome='unknown') from None
