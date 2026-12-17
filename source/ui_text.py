"""Plain Chinese UI copy and value translation, independent of Tk or providers."""
PURPOSES={'海报主视觉':'poster','插画':'illustration','产品概念图':'product'}
SIZES={'方形（1:1）':'1024x1024','横图（3:2）':'1536x1024','竖图（2:3）':'1024x1536'}
SIZE_CHOICES={'方形 · 1024×1024':'1024x1024','横图 · 1536×1024':'1536x1024',
              '竖图 · 1024×1536':'1024x1536','横屏 · 1280×720':'1280x720',
              '竖屏 · 720×1280':'720x1280','方形 · 2048×2048':'2048x2048','由服务决定 · auto':'auto'}
SIZES.update(SIZE_CHOICES)

def normalize_size(value):
    from output_size import normalize_size as normalize
    return normalize(SIZES.get(value,value))
MODES={'免费演示 · 不生成 AI 图片':'demo','真实出图 · 单独 API 计费':'live'}
STATE_LABELS={'planned':'等你确认绘图说明','queued':'排队中','running':'正在处理','awaiting_review':'图片已准备好，请你检查','needs_revision':'已记录问题，可以继续修改','accepted':'你已接受这张图','uncertain':'执行结果不确定，先核对使用记录','failed':'未完成','cancelled':'已停止后续执行','needs_resume':'待你确认恢复'}
HINTS={'poster':'安排主体和留白，不擅自添加品牌标志；文字需要你最后核对。','illustration':'突出主体，统一画面风格，避免添加无关物品。','product':'保持产品形状和材质，使用清晰光线，不虚构产品功能。'}

def translate_values(values):
    result=dict(values)
    try:result['size']=normalize_size(result.get('size',''))
    except ValueError as exc:raise ValueError('请检查输出尺寸：'+str(exc)) from None
    try:
        result['skill']=PURPOSES[result['skill']];result['mode']=MODES[result['mode']]
        amount=result.get('budget')
        result['budget']=None if amount is None or str(amount).strip()=='' else float(amount)
        result['max_revisions']=int(result.get('max_revisions',0))
        result['max_images']=int(result['max_images']) if result.get('max_images') not in ('',None) else 1+result['max_revisions']
        if result.get('max_calls') not in ('',None):result['max_calls']=int(result['max_calls'])
    except (KeyError,ValueError,TypeError):raise ValueError('请检查用途、输出尺寸和金额；金额只能填写数字，例如 1。') from None
    return result

def research_summary(task):
    runs=task.get('research_runs',[])
    if not isinstance(runs,list):return []
    runs=[row for row in runs if isinstance(row,dict)]
    if not runs:return []
    labels={'started':'查询中','returned':'已完成','failed':'未完成','uncertain':'结果未确认'}
    lines=['','检索记录：'+str(len(runs))+' 次尝试（资料不能覆盖你的原始要求）']
    if len(runs)>5:lines.append('以下显示最近5次，完整记录随任务导出。')
    for row in runs[-5:]:
        round_number=row.get('round_index','?')
        query=row.get('query','');query=query if isinstance(query,str) else ''
        lines.append('第 '+str(round_number)+' 轮 · '+labels.get(row.get('status'),'状态未记录')+' · '+query[:300])
        references=row.get('references',[])
        if isinstance(references,list):
            for source in references[:4]:
                if not isinstance(source,dict):continue
                title=source.get('title','来源');url=source.get('url','')
                if isinstance(title,str) and isinstance(url,str):lines.append('  来源：'+title[:120]+' '+url[:1200])
    return lines


def task_summary(t):
    s=t['spec'];mode='免费演示（程序占位图，不是 AI 图片）' if s['mode']=='demo' else '真实出图（内容发送至 所选服务商，API 单独计费）'
    inverse=lambda options,value:next((k for k,v in options.items() if v==value),value)
    lines=['本次绘图说明', '状态：'+STATE_LABELS.get(t['status'],'请查看任务记录'),'', '你想画的是：',s['prompt'],'','一定要保留：']
    lines+=s['requirements'] or ['未单独填写；仍以你的原始描述为准。']
    expands=s.get('expand_prompt',t.get('provider',{}).get('text_mode')=='responses' and not s.get('automatic'))
    lines+=['','提示词处理：'+('先整理描述，再生成图片' if expands else '直接按描述生成'),
            '自动返工：'+('开启，最多 '+str(s.get('max_auto_reworks',1))+' 次' if s.get('automatic') else '关闭')]
    if s.get('allow_search'):lines+=['资料更新：'+('每轮生成/返工前更新' if s.get('search_policy','once')=='each_round' else '仅首次搜索')]
    lines+=['','画面安排（程序建议，不是你已指定的要求）：',HINTS[s['skill']],'','用途：'+inverse(PURPOSES,s['skill']),'比例：'+inverse(SIZES,s['size']),'模式：'+mode,'参考图片：'+('已选择，并确认使用权' if s.get('has_reference') else '没有选择'),'人工修改：每次提交前确认，版本保留在同一任务中。','联网查资料：'+('开启；只搜索你填写的查询词' if s['allow_search'] else '关闭'),'让 AI 帮忙检查图片：'+('开启；仅供参考，仍由你决定' if s.get('auto_review') else '关闭')]
    if s['mode']=='live':lines+=['','接收服务：'+t.get('provider',{}).get('base_url','https://api.openai.com/v1'),'辅助模式：'+('只调用图片接口，本地整理说明' if t.get('provider',{}).get('text_mode')=='local' else '完整流程，需 Responses 兼容接口')]
    if s['mode']=='live':lines+=['文字模型：'+t.get('models',{}).get('text','未指定'),'图片模型：'+t.get('models',{}).get('image','未指定'),'视觉模型：'+t.get('models',{}).get('vision',t.get('models',{}).get('text','未指定')),'思考参数：'+({'off':'不发送（由服务商默认决定）','low':'低','medium':'中','high':'高'}.get(t.get('reasoning_effort','off'),'未知'))]
    if s['mode']=='live':
        lines+=['','执行边界：','最多生成 '+str(s.get('max_images',1))+' 张；最多修改 '+str(s.get('max_revisions',0))+' 次。']
        if s.get('max_calls') is not None:lines+=['最多外部调用 '+str(s['max_calls'])+' 次。']
        if t.get('estimate') is None or (t.get('estimate')==0 and not t.get('rates',{}).get('image') and not t.get('rates',{}).get('text')):
            lines+=['费用未知：未设置单次金额估算，按张数和调用次数限制执行。']
        elif t.get('rates') and (not t['rates'].get('image') or
                ((t.get('provider',{}).get('text_mode')=='responses' or s.get('auto_review')) and not t['rates'].get('text'))):
            lines+=['部分费用未知：已配置项目估算 '+str(t['estimate'])+' 美元，不能作为完整任务费用。']
        else:lines+=['按配置估算预留 '+str(t['estimate'])+' 美元；已预留 '+str(t.get('reserved',0))+' 美元。']
        if s.get('budget') is not None:lines+=['金额停止额度 '+str(s['budget'])+' 美元（本地估算）。']
        lines+=['这是本地估算，不是供应商账单硬上限。真实账单可能不同。']
    else:lines+=['','本次不会联网调用模型，不产生 API 费用。','演示可以体验流程，但不能展示真实画质或参考图效果。']
    if t.get('assistant',{}).get('assistant_route')=='chatgpt':lines+=['','文字与检查：已连接 ChatGPT 账户 '+t['assistant'].get('assistant_model','')+'，使用套餐/可用额度；图片仍走独立 API。']
    if s.get('prompt_skill',{}).get('id') not in (None,'none'):
        lines+=['','提示词辅助：'+('智能辅助（构图与主体一致）' if s['prompt_skill']['id']=='smart' else '已应用此前选择的构图/主体规则')]
    if s.get('draft_direction'):lines+=['','你确认采用的 ChatGPT 文字草案（不替代原始要求）：',s['draft_direction']]
    if t.get('expanded_direction'):lines+=['','AI 补充的画面建议：',t['expanded_direction']]
    lines+=research_summary(t)
    if t.get('research'):
        facts=t['research'] if isinstance(t['research'],str) else ''
        lines+=['','最近资料摘要（可能有误，不能代替你确认事实/授权）：',facts[:1500]+('\n完整资料随任务记录导出。' if len(facts)>1500 else '')]
    if t.get('references') and not t.get('research_runs'):
        lines+=['','资料来源：']
        for r in t['references'][:12]:lines += [r.get('title','来源')+'：'+r.get('url','')]
    if t.get('visual_reviews'):
        lines+=['','AI 图片检查建议（不是通过保证）：']
        for r in t['visual_reviews']:lines.append(review_summary(r.get('assessment')) if r.get('assessment') else '检查未完成。原图仍在，请人工核对；不会自动重试。')
    if t['reviews']:
        lines+=['','你最近的意见：', '这张可以。' if t['reviews'][-1]['accepted'] else t['reviews'][-1]['issues']]
    if t['status']=='uncertain':lines+=['','下一步：不要直接重复生成。先到供应商账户检查请求与费用记录，再决定是否新建任务。']
    return '\n'.join(lines)

ERRORS={
'Live mode needs API key, configured call reservations and explicit external-data consent.':'真实出图尚未准备好。请检查 API 服务、图片模型、密钥与内容外发确认；金额估算可以留空。',
'Configured full-run reservation exceeds budget. Reduce limits or raise budget.':'按当前记账金额计算，任务额度不够。请在“更多选项”减少修改次数，或核对并调整停止额度；不要随意调低记账金额。',
'Budget must be >0 and <=100 USD.':'任务停止额度需要大于 0、不超过 100 美元。只填数字。',
'Reference rights and external-use consent required.':'请选择有权使用的参考图，并勾选图片授权；不确定时请先移除参考图。',
'Text missing or exceeds length limit.':'文字为空或太长。请填写画面描述；描述最多 4000 字符，单条必须保留的要求最多 300 字符，修改意见最多 1500 字符。',
'Remove credentials or email addresses before continuing. Sensitive data must not be submitted.':'文字中可能含密钥或邮箱。请先移除敏感信息，再继续。',
'Provider configuration changed or unavailable. Create a new reviewed plan.':'API与模型设置已变化或不可用。请重新点击“下一步：检查绘图说明”，不要执行旧计划。',
'Revision/image limit reached.':'已达到本次允许的图片数或修改轮数。不会继续扣用额度；需要更多图片时请重新整理任务。',
'Task not found.':'找不到这个任务，可能已删除。请打开其他已有任务或重新开始。',
'Reject a candidate with specific feedback before revision.':'先在图片下方写明要改哪里，再点击“还要修改”，最后确认下一轮。',
}
def friendly_error(message):
    if hasattr(message,'as_dict'):message=message.as_dict()
    if isinstance(message,dict):
        known={'authentication','permission','endpoint_or_model','rate_limit','parameters','timeout','certificate','dns','connection','network','service_error','invalid_response','request_failed','configuration'}
        text=message.get('message') if message.get('code') in known else '服务请求未完成，请检查服务配置与任务记录。'
        if not isinstance(text,str):text='服务请求未完成，请检查服务配置与任务记录。'
        if message.get('stage') in ('oauth','oauth_discovery','oauth_token','oauth_jwks'):
            stage={'oauth':'ChatGPT 登录','oauth_discovery':'读取登录服务信息','oauth_token':'换取登录令牌','oauth_jwks':'读取公开签名公钥'}[message['stage']]
            return stage+'未完成：'+text+(' 可在“服务与模型 → 登录诊断”查看安全错误编号。' if message.get('request_id') else '')
        stage={'models':'读取模型目录','connect':'检查连接','image':'生成图片','images/generations':'生成图片',
               'edit':'编辑图片','images/edits':'编辑图片','responses':'文字处理','review':'检查图片','request':'服务请求'}.get(message.get('stage'),'服务请求')
        status=message.get('http_status')
        return stage+'失败：'+text+('（HTTP '+str(status)+'）' if type(status) is int else '')
    message=str(message)
    if message in ERRORS:return ERRORS[message]
    if 'uncertain' in message.lower() or 'no automatic retry' in message.lower() or 'do not retry' in message.lower():
        return '请求未完成或结果不确定，系统不会自动重复提交。请先核对供应商的请求和费用记录；已完成图片会保留。'
    return '操作未完成。'+message


def validate_account_settings(values,existing_key=False,current_base='https://api.openai.com/v1',existing_assistant_key=False,current_assistant_base='',allow_text_only=False):
    import math
    result={k:'' if v is None else str(v).strip() for k,v in values.items()}
    from provider_config import validate_base_url, DEFAULT_BASE_URL
    try:base=validate_base_url(result.get('IMAGE_ROBOT_BASE_URL',DEFAULT_BASE_URL))
    except ValueError:raise ValueError('服务地址需为公网 HTTPS 地址，不能包含密钥、参数、内网地址或跳转路径。请填写服务商提供的 API 基础地址。') from None
    if base!=current_base and not result.get('OPENAI_API_KEY'):raise ValueError('切换服务地址时必须重新输入适用于该服务的密钥，不能自动沿用原密钥。')
    if base!=DEFAULT_BASE_URL and result.get('IMAGE_ROBOT_ALLOW_RELAY')!='1':raise ValueError('请先明确同意该中转服务接收你的 API 密钥、提示词和图片。')
    result['IMAGE_ROBOT_BASE_URL']=base
    text_mode=result.get('IMAGE_ROBOT_TEXT_MODE','local')
    if text_mode not in ('responses','local'):raise ValueError('请选择完整流程或只调用图片接口。')
    result['IMAGE_ROBOT_TEXT_MODE']=text_mode
    if not result.get('OPENAI_API_KEY') and not existing_key and not (allow_text_only and result.get('IMAGE_ROBOT_ASSISTANT_ENABLED')=='1'):
        raise ValueError('还没有 API 密钥。请仅在本机输入；也可以关闭此窗口继续免费演示。')
    if not result.get('OPENAI_API_KEY'):result.pop('OPENAI_API_KEY',None)
    assistant_enabled=result.get('IMAGE_ROBOT_ASSISTANT_ENABLED','0')
    if assistant_enabled not in ('0','1'):raise ValueError('请选择是否使用独立文字与看图 API。')
    result['IMAGE_ROBOT_ASSISTANT_ENABLED']=assistant_enabled
    protocol=result.get('IMAGE_ROBOT_ASSISTANT_PROTOCOL','responses')
    assistant_key=result.get('OPENAI_ASSISTANT_API_KEY','')
    raw_assistant_base=result.get('IMAGE_ROBOT_ASSISTANT_BASE_URL','')
    assistant_base=raw_assistant_base or DEFAULT_BASE_URL
    invalid_draft=''
    if protocol not in ('responses','chat_completions'):invalid_draft='请选择 Responses 或 Chat Completions 文字与看图协议。'
    try:assistant_base=validate_base_url(assistant_base)
    except ValueError:invalid_draft='文字与看图服务地址需为不含密钥、参数的公网 HTTPS API 基础地址。'
    if assistant_key and (len(assistant_key)>4096 or not assistant_key.isascii() or any(ord(c)<=32 or ord(c)==127 for c in assistant_key)):
        invalid_draft='独立文字与看图 API 密钥格式无效，请重新粘贴。'
    # An empty optional address may use the safe default only without an old
    # credential: otherwise that fallback would silently rebind the old key.
    if not raw_assistant_base and (assistant_key or existing_assistant_key):
        invalid_draft='文字与看图服务地址为空，不能沿用旧服务密钥。'
    if invalid_draft:
        if assistant_enabled=='1':raise ValueError(invalid_draft)
        # Disabling an unfinished second service must not prevent saving the
        # independent image service. Discard the invalid draft's trust/key as
        # one unit; never attach it to a replacement/normalized destination.
        assistant_base=DEFAULT_BASE_URL;protocol='responses';assistant_key=''
        # Presence with an empty value explicitly tells the settings UI to
        # clear, rather than refill, this key from the current environment.
        result['OPENAI_ASSISTANT_API_KEY']=''
        result['IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY']='0'
    result['IMAGE_ROBOT_ASSISTANT_PROTOCOL']=protocol
    result['IMAGE_ROBOT_ASSISTANT_BASE_URL']=assistant_base
    if assistant_enabled=='1':
        if assistant_base!=current_assistant_base and not assistant_key:raise ValueError('切换文字与看图服务地址时必须重新输入该服务的密钥，不能沿用图片或旧文字密钥。')
        if assistant_base!=DEFAULT_BASE_URL and result.get('IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY')!='1':raise ValueError('请明确同意独立文字与看图服务接收密钥、文字与待检查图片。')
        if not assistant_key and not existing_assistant_key:raise ValueError('请填写独立文字与看图 API 密钥，不能使用图片密钥替代。')
    if not assistant_key and not invalid_draft:result.pop('OPENAI_ASSISTANT_API_KEY',None)
    for key in ('IMAGE_ROBOT_IMAGE_RESERVE_USD','IMAGE_ROBOT_TEXT_RESERVE_USD'):
        if key=='IMAGE_ROBOT_TEXT_RESERVE_USD' and text_mode=='local' and assistant_enabled!='1':
            result[key]='0';continue
        raw=result.get(key,'')
        if raw=='':result[key]='';continue
        try:n=float(raw)
        except ValueError:raise ValueError('每次调用的记账金额必须填写数字，单位是美元；不确定时请先核对价格。') from None
        if not math.isfinite(n) or n<0:raise ValueError('金额估算须为有限的非负数字；不估算费用时可以留空。')
    for key in (('OPENAI_TEXT_MODEL','OPENAI_IMAGE_MODEL') if text_mode=='responses' or assistant_enabled=='1' else ('OPENAI_IMAGE_MODEL',)):
        if not result.get(key):raise ValueError('模型名称不能为空；不确定时请保留默认名称。')
    result['OPENAI_VISION_MODEL']=result.get('OPENAI_VISION_MODEL') or result.get('OPENAI_TEXT_MODEL','')
    effort=result.get('IMAGE_ROBOT_REASONING_EFFORT','off')
    if effort not in ('off','low','medium','high'):raise ValueError('请选择有效的思考强度。')
    result['IMAGE_ROBOT_REASONING_EFFORT']=effort
    from provider_features import IMAGE_QUALITY
    quality=result.get('IMAGE_ROBOT_QUALITY','auto')
    if quality != 'auto' and quality not in IMAGE_QUALITY:raise ValueError('请选择服务默认或服务支持的精细质量。')
    result['IMAGE_ROBOT_QUALITY']=quality
    default_mode=result.get('IMAGE_ROBOT_DEFAULT_MODE','live')
    if default_mode not in ('demo','live'):raise ValueError('默认模式无效。')
    result['IMAGE_ROBOT_DEFAULT_MODE']=default_mode
    workflow=result.get('IMAGE_ROBOT_DEFAULT_WORKFLOW','quick')
    if workflow not in ('quick','precise','automatic'):raise ValueError('请选择快速出图、精细创作或自动优化。')
    result['IMAGE_ROBOT_DEFAULT_WORKFLOW']=workflow
    if 'IMAGE_ROBOT_DEFAULT_STYLE' in result:
        from style_presets import normalize_style
        try:result['IMAGE_ROBOT_DEFAULT_STYLE']=normalize_style(result['IMAGE_ROBOT_DEFAULT_STYLE'])
        except Exception as exc:raise ValueError(str(exc)) from None
    source=result.get('IMAGE_ROBOT_ASSISTANT_SOURCE','auto')
    if source not in ('auto','api','local'):raise ValueError('文字与检查来源无效。')
    result['IMAGE_ROBOT_ASSISTANT_SOURCE']=source
    search_policy=result.get('IMAGE_ROBOT_SEARCH_POLICY','each_round')
    if search_policy not in ('each_round','once'):raise ValueError('请选择每轮更新资料或仅首次搜索。')
    result['IMAGE_ROBOT_SEARCH_POLICY']=search_policy
    if 'IMAGE_ROBOT_MAX_AUTO_REWORKS' in result:
        try:reworks=int(result['IMAGE_ROBOT_MAX_AUTO_REWORKS'])
        except (ValueError,TypeError):raise ValueError('自动返工次数须为0～5的整数。') from None
        if not 0<=reworks<=5:raise ValueError('自动返工次数须为0～5的整数。')
    if 'IMAGE_ROBOT_CHATGPT_MODEL' in result:
        model=result['IMAGE_ROBOT_CHATGPT_MODEL']
        if not isinstance(model,str) or len(model)>200 or any(ord(c)<32 for c in model):raise ValueError('ChatGPT 模型名称无效。')
    for key,limit in (('IMAGE_ROBOT_MAX_IMAGES',4),('IMAGE_ROBOT_MAX_REVISIONS',2),('IMAGE_ROBOT_MAX_CALLS',20)):
        if key not in result or result[key]=='':continue
        try:number=int(result[key])
        except ValueError:raise ValueError('张数、修改次数和调用上限需要填写整数。') from None
        minimum=0 if key=='IMAGE_ROBOT_MAX_REVISIONS' else 1
        if not minimum<=number<=limit:raise ValueError('张数、修改次数或调用上限超出允许范围。')
    if 'IMAGE_ROBOT_SUPPORTED_QUALITY' in result:
        import json
        try:supported=json.loads(result['IMAGE_ROBOT_SUPPORTED_QUALITY'])
        except ValueError:raise ValueError('质量能力声明格式无效。') from None
        if not isinstance(supported,list) or any(q not in IMAGE_QUALITY for q in supported):raise ValueError('质量能力声明格式无效。')
    if 'IMAGE_ROBOT_AUTO_REVIEW' in result and result['IMAGE_ROBOT_AUTO_REVIEW'] not in ('0','1'):
        raise ValueError('自动检查设置无效。')
    if 'IMAGE_ROBOT_AUTO_REWORK' in result and result['IMAGE_ROBOT_AUTO_REWORK'] not in ('0','1'):
        raise ValueError('自动返工设置无效。')
    if 'IMAGE_ROBOT_IMAGE_STREAM' in result and result['IMAGE_ROBOT_IMAGE_STREAM'] not in ('0','1'):
        raise ValueError('过程预览设置无效。')
    return result


def review_summary(text):
    import json
    if not isinstance(text,str):return 'AI 检查返回了无法识别的格式，请自行检查图片。'
    raw=text.strip()
    if raw.startswith('```'):
        raw='\n'.join(raw.splitlines()[1:-1])
    try:data=json.loads(raw)
    except (ValueError,TypeError):return text
    if not isinstance(data,dict):return text
    result=[]
    if isinstance(data.get('summary'),str):result.append(data['summary'])
    labels={'satisfied':'看起来符合','not_satisfied':'可能不符合','uncertain':'看不清，需要你确认'}
    for item in data.get('criteria',[]) if isinstance(data.get('criteria'),list) else []:
        if isinstance(item,dict):
            requirement=item.get('requirement') if isinstance(item.get('requirement'),str) else '检查项'
            status=item.get('status') if isinstance(item.get('status'),str) else ''
            evidence=item.get('evidence') if isinstance(item.get('evidence'),str) else ''
            result.append(requirement+'：'+labels.get(status,'需要你确认')+'。'+evidence)
    issues=data.get('issues')
    if isinstance(issues,list):result+=['建议注意：'+x for x in issues if isinstance(x,str)]
    if isinstance(data.get('suggested_correction'),str):result.append('可考虑这样修改：'+data['suggested_correction'])
    return '\n'.join(result) if result else text
