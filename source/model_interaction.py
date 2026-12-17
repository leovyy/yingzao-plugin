"""User responses to native agent questions; answers never enter operation logs."""
import math,time,uuid
from threading import Event


def ask(agent,method,params,timeout=300):
    questions=method in ('item/tool/requestUserInput','tool/requestUserInput')
    mode='questions' if questions else params.get('mode','form')
    if mode not in ('questions','form','url'):
        from companion_agent import ConversationNeedsAttention
        raise ConversationNeedsAttention('连接工具要求当前映造尚不支持的身份验证或交互表单，请在原宿主完成：'+str(params.get('message') or params.get('description') or mode))
    ident=uuid.uuid4().hex;event=Event();app=agent.app
    row=dict(id=ident,project_id=agent.pid,mode=mode,message=params.get('message','丫丫需要补充信息'),
             questions=params.get('questions',[]),schema=params.get('requestedSchema',{}),url=params.get('url'),server=params.get('serverName'))
    if not hasattr(app,'model_interactions'):app.model_interactions={}
    with app.lock:app.model_interactions[ident]=dict(row=row,event=event,result=None)
    try:
        deadline=time.monotonic()+timeout
        while not event.wait(.2) and not app.closed.is_set() and time.monotonic()<deadline:pass
        with app.lock:result=app.model_interactions[ident]['result']
        if result is None:
            from companion_agent import ConversationNeedsAttention
            raise ConversationNeedsAttention('等待补充信息已结束，原任务与回执已保留。请在原任务继续。')
        return result
    finally:
        with app.lock:app.model_interactions.pop(ident,None)


def _validate(value,spec):
    kind=spec.get('type','string' if any(k in spec for k in ('enum','oneOf','anyOf')) else None);valid=False
    if kind=='string':valid=isinstance(value,str)
    elif kind=='boolean':valid=type(value) is bool
    elif kind in ('number','integer'):valid=type(value) in (int,float) and math.isfinite(value) and (kind!='integer' or int(value)==value)
    elif kind=='array':
        valid=isinstance(value,list) and all(isinstance(v,str) for v in value) and len(value)==len(set(value))
        if valid:
            for v in value:_validate(v,spec.get('items',{}))
    if not valid:raise ValueError('请填写符合类型的值。')
    choices=spec.get('enum') or [r['const'] for r in (spec.get('oneOf') or spec.get('anyOf') or []) if 'const' in r]
    if choices and value not in choices:raise ValueError('请选择列出的选项。')
    for low,high,current in [('minLength','maxLength',len(value) if isinstance(value,str) else None),('minItems','maxItems',len(value) if isinstance(value,list) else None),('minimum','maximum',value if type(value) in (int,float) else None)]:
        if current is not None and ((spec.get(low) is not None and current<spec[low]) or (spec.get(high) is not None and current>spec[high])):raise ValueError('填写内容超出允许范围。')


def answer(app,args):
    with app.lock:
        pending=getattr(app,'model_interactions',{}).get(args.get('id'))
        if not pending or pending['event'].is_set():raise ValueError('此问题已结束。')
        row=pending['row'];decision=args.get('decision')
        if decision not in ('accept','decline'):raise ValueError('请选择答复或取消。')
        values=args.get('values',{})
        if not isinstance(values,dict):raise ValueError('答复无效。')
        if row['mode']=='questions':
            questions=row['questions'];allowed={q['id'] for q in questions}
            if set(values)-allowed:raise ValueError('答复包含未知问题。')
            if decision=='accept' and any(not isinstance(values.get(q['id']),str) or not values[q['id']].strip() for q in questions):raise ValueError('请回答全部问题。')
            result=dict(answers={q['id']:dict(answers=[values[q['id']]]) for q in questions} if decision=='accept' else {})
        else:
            if decision=='accept' and row['mode']=='form':
                schema=row['schema'];props=schema.get('properties',{})
                if set(values)-set(props) or set(schema.get('required') or [])-set(values):raise ValueError('请填写必填项。')
                for key,value in values.items():_validate(value,props[key])
            result=dict(action=decision,content=values if decision=='accept' and row['mode']=='form' else None)
        pending['result']=result;pending['event'].set()
    return dict(message='你的答复已返回当前模型。')
