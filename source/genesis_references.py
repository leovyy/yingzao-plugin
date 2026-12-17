"""创世纪项目内的区域参考、宿主参数映射和逐项看图记录。不派发、不探测外部服务。"""
import hashlib
import json
import re

PARAMS={'pin':'base box attribute value exclude','unpin':'choice','handoff':'ticket sha256 tool',
        'detail':'choice size','plan_fix':'base observation','capabilities':''}
HELP=('pin 用 base、box、attribute、value、exclude 保存本项目参考区，detail 以 choice 看区域，unpin 撤回。'
      'stage 在 assist 模式显式按顺序给 references（区域编号）。特殊工具可用 adapter 映射参数。'
      '有区域或自定义映射的草案需核对送出内容与权限，handoff 带 ticket、tool、sha256 和新修订号，只取一次参数。'
      'observe 可附 checks，plan_fix 以 base 和 observation 查未通过项，不自动返工。capabilities 查能力。')
DEFAULT=dict(prompt='prompt',images='referenced_image_paths',alpha='transparent_background')
STATUS=['pass','issue','unknown']


def fields():
    text=dict(type='string')
    check=dict(type='object',required=['trait','status','evidence'],additionalProperties=False,
               properties=dict(trait=text,status=dict(type='string',enum=STATUS),evidence=text,adjust=text))
    adapter=dict(type='object',required=['prompt'],additionalProperties=False,
                 properties=dict(prompt=text,images=text,alpha=text,limit=dict(type='integer',minimum=0)))
    return dict(references=dict(type='array',items=text,uniqueItems=True),adapter=adapter,
                checks=dict(type='array',items=check),observation=text)


def capabilities():
    return dict(scope='local',native='image_gen.imagegen',mapping=DEFAULT,
                declared_only=True,external_tools_discovered=False,dispatched=False,
                inputs=['text','ordered_project_crops'],output='static PNG',
                advice='按实际工具声明映射文字、路径列表和透明选项。未知参数或其他媒体可直接由宿主处理。')


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def pin(state,spec,base,key,fetch,bounds,store,string):
    # 保存独立像素副本，移除原文件的元数据和全透明像素里的隐藏颜色。
    image=fetch(base)
    rect=bounds(image,spec.get('box'))
    region=image.crop(rect)
    region.info.clear()
    alpha=region.getchannel('A')
    if not alpha.getbbox():raise ValueError('所选区域没有可见内容。')
    region.paste((0,0,0,0),mask=alpha.point([255]+[0]*255))
    info=dict(id=key,base=base,source_sha256=state['versions'][base]['sha256'],box=list(rect),
              attribute=string(spec.get('attribute')),value=string(spec.get('value'),2000),
              exclude=string(spec.get('exclude'),2000))
    artifact,_=store(region)
    card=dict(info,**artifact)
    state['pins'][key]=card
    return card


def select(state,ids,fetch,read,string):
    if not isinstance(ids,list):raise ValueError('参考编号必须为列表。')
    if len(set(string(i) for i in ids))!=len(ids):raise ValueError('同一区域不要重复发送。')
    cards=[]
    paths=[]
    for key in ids:
        card=state['pins'].get(key)
        if not card:raise ValueError('参考不存在、已撤回或不属于本项目。')
        fetch(card['base'])
        if card['source_sha256']!=state['versions'][card['base']]['sha256']:
            raise ValueError('来源版本发生变化。')
        path,_=read(card)
        paths.append(str(path))
        cards.append(card)
    return cards,paths


def mapping(spec,count):
    # 仅映射数据字段，不接收命令、凭证、URL 或调用代码。适配器能力完全取自本次宿主声明。
    adapter=spec.get('adapter',DEFAULT)
    if not isinstance(adapter,dict) or 'prompt' not in adapter or set(adapter)-{'prompt','alpha','images','limit'}:
        raise ValueError('参数映射无效。')
    names=[v for k,v in adapter.items() if k!='limit']
    if any(not isinstance(k,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}',k) or
           k.lower() in ('command','script','url','token','api_key','password','shell','code','constructor','prototype') for k in names) or len(set(names))!=len(names):
        raise ValueError('参数名冲突或不支持。')
    limit=adapter.get('limit',count)
    if type(limit) is not int or limit<0 or count>limit or (count and 'images' not in adapter):
        raise ValueError('实际参考超过声明能力，未截断或改用其他服务。')
    if spec.get('transparent') and 'alpha' not in adapter:raise ValueError('工具未声明透明能力。')
    if 'adapter' in spec and spec.get('tool')=='image_gen.imagegen' and {k:v for k,v in adapter.items() if k!='limit'}!=DEFAULT:
        raise ValueError('内置工具须使用实际参数名。')
    return adapter


def prepare(state,spec,draft,fetch,read,string):
    cards,paths=select(state,spec.get('references',[]),fetch,read,string)
    if cards and spec.get('mode') not in ('assist','direct'):raise ValueError('原文模式不自动携带图片。')
    if cards and spec.get('tool')!='image_gen.imagegen' and 'adapter' not in spec:
        raise ValueError('其他工具需声明参考输入能力。')
    adapter=mapping(spec,len(cards))
    # 原文绑定保留参考原顺序、文件校验和一次领取，文字由宿主自行组织。
    if cards and spec.get('mode')=='assist':
        rules=['图%d只借%s：%s。不沿用：%s。'%(i,c['attribute'],c['value'],c['exclude']) for i,c in enumerate(cards,1)]
        prompt=draft['prompt']+'\n\n以下参考按输入顺序，仅用于指定特征。发生冲突时遵循本次原文。\n'+'\n'.join(rules)
        draft.update(prompt=prompt,prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
    args={adapter['prompt']:draft['prompt']}
    if 'alpha' in adapter:args[adapter['alpha']]=spec.get('transparent',False)
    if cards:args[adapter['images']]=paths
    return cards,adapter,args


def seal(row):
    return fingerprint({k:row[k] for k in ('declared_tool','tool_arguments','adapter','references','prompt_sha256')})


def handoff(state,spec,fetch,read,string):
    row=state['tickets'].get(string(spec.get('ticket')))
    if not row or row.get('shelved') or row['status']!='awaiting_handoff':raise ValueError('没有可领取的草案，未知请求不重发。')
    if spec.get('tool')!=row['declared_tool'] or spec.get('sha256')!=seal(row):
        raise ValueError('工具或送出清单不匹配。')
    cards,paths=select(state,[c['id'] for c in row['references']],fetch,read,string)
    # 领取前再次核实借用的观察。已替换的视觉记忆不能按旧票据静默发送。
    for card in cards:
        if card.get('observation') and state['versions'][card['base']].get('sight_note')!=card['observation']:
            raise ValueError('借用的视觉记忆已变更，请重新核对参考。')
    if cards!=row['references'] or (cards and paths!=row['tool_arguments'][row['adapter']['images']]):
        raise ValueError('参考内容或路径已变化。')
    if any(k not in state['choices'] for k in row['choices']):raise ValueError('选择已撤回。')
    # 领取只说明参数已经交给宿主。即使结果未知也不能再次下发。
    row['status']='prepared'
    return dict(ticket=spec['ticket'],declared_tool=row['declared_tool'],adapter=row['adapter'],tool_arguments=row['tool_arguments'],
                prompt_sha256=row['prompt_sha256'],references=cards,sha256=seal(row),dispatched=False,automatic_replay=False)


def checks(rows,string):
    if not isinstance(rows,list):raise ValueError('检查项应为列表。')
    result=[]
    seen=set()
    for row in rows:
        if not isinstance(row,dict) or set(row)-{'trait','status','evidence','adjust'} or row.get('status') not in STATUS:
            raise ValueError('检查项需要 trait、status、evidence。')
        name=string(row.get('trait'))
        if name in seen:raise ValueError('检查项重复。')
        seen.add(name)
        item=dict(trait=name,status=row['status'],evidence=string(row.get('evidence'),1600))
        if 'adjust' in row:
            if item['status']!='issue':raise ValueError('只能为已观察到的问题提出调整。')
            item['adjust']=string(row['adjust'],1200)
        result.append(item)
    return result


def plan(state,base,observation,fetch):
    fetch(base)
    note=next((n for n in state['versions'][base].get('observations',[]) if observation and n.get('id')==observation),None)
    if not note:raise ValueError('观察不属于该稿。')
    groups={s:[r for r in note.get('checks',[]) if r['status']==s] for s in STATUS}
    # 新旧检查项按特征名称比对。没有复核的部分只标为待看，绝不默认为通过。
    row=state['versions'][base]
    source=state['versions'].get(row.get('derived_from'),{})
    parent=next((n for n in source.get('observations',[]) if n.get('id') and n['id']==row.get('feedback_observation')),None)
    delta=dict(resolved=[],regressed=[],pending=[])
    if parent:
        actual={item['trait']:item['status'] for item in note.get('checks',[])}
        for prev in parent.get('checks',[]):
            trait=prev['trait']
            status=actual.get(trait,'unknown')
            if status=='unknown':delta['pending'].append(trait)
            elif prev['status']=='issue' and status=='pass':delta['resolved'].append(trait)
            elif prev['status']=='pass' and status=='issue':delta['regressed'].append(trait)
    return dict(observation=observation,base=base,preview_sha256=note['preview_sha256'],changes=delta,
                preserve=groups['pass'],issues=groups['issue'],unverified=groups['unknown'],
                automatic_replay=False,human_confirmed=False)

