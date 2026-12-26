"""宿主自由出图的本地回执。无生成、联网、路径读取或后台重放。"""
import genesis_references as refs
import base64
import hashlib
import json
import os
import sqlite3
import uuid

CHUNK=768*1024
MAX_FILE=40*1024*1024
PARAMS={
    'open':'request_id title',
    'stage':'mode direction choices tool label transparent base preview_sha256 references adapter observation idea revision_of borrow',
    'world':'attribute versions',
    'next':'base idea',
    'screening':'',
    'audition':'versions attribute size regions',
    'shelve':'ticket reason',
    'cut':'base observation composition discovery reason verdict ideas',
    'receive':'request_id offset data sha256 final',
    'arrival':'request_id',
    'capture':'ticket sha256',
    'observe':'base box size preview_sha256 finding next_step checks sights',
}
HELP=('可选宿主联调。open 以 request_id 和外层 requirement 建独立项目。stage 带 label 和 tool，返回文字生图参数，不调用工具。'
      '宿主自行生成后，按 stage 的 request_id 用 receive 传原图，offset 为原始字节偏移，data 为每段独立 Base64，'
      'sha256 是整份原件的哈希，final 标记末段。arrival 查进度。capture 用 ticket 和 sha256 登记为候选。'
      'observe 按 preview 的 base、box、size 和 preview_sha256 记录实际看图后的 finding 和 next_step。stage 在 assist 模式可以指定该 base 与 preview_sha256 借用最新一条对应建议。'
      'next 查各分支看图、取舍和待核对事项。director.action 为 rethink 时，按 evidence 换机位或叙事，用 burst 提交独立构思；review_ideas 先看已有方向，check_receipts 只查回执。world 按同名 sights 读取本项目视觉记忆。stage 可选 borrow 数组，逐项给 base、observation、name，按序在 references 后借用明确指定的图像区域。'
      'direct 也可携带 base、observation、preview_sha256 做迭代对账，不拼入任何文字。'
      '可选导演操作 screening 查看候选和探索线索。audition 按 versions 和单幅 size 并排试映，可用 attribute 复查同名细节，或对多稿按顺序传 regions 每幅一个原像素矩形，比较不同部位的材质、光线与受力，不保存选区。cut 用 base 和 observation 绑定看图证据，写 composition、reason、可选 discovery 和 verdict（keep 推荐、explore 再试、pass_over 暂放），可附 ideas 自由延伸。shelve 用 ticket、reason 搁置未回图的草案，不撤销外部请求。不会替人定稿。')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def open_project(app,requirement,spec,string):
    # 只为明确请求创建项目，确定性编号使并发打开或进程重启不会产生第二份项目。
    request=string(spec.get('request_id'))
    requirement=string(requirement,12000)
    title=string(spec.get('title','创世纪 · 自由创作'),80).strip()
    pid=uuid.uuid5(uuid.NAMESPACE_URL,'yingzao:studio:'+request).hex
    try:app.store.create(requirement,title,project_id=pid)
    except sqlite3.IntegrityError:pass
    def attach(doc):
        if doc.get('deleted_at') or doc['requirement']!=requirement or doc['title']!=title:
            raise ValueError('原项目已变更或请求编号重复，未创建新项目。')
        route=dict(route='host_session',kind='image',request_id=request,studio_only=True)
        if doc.get('api_plugin',route)!=route:raise ValueError('不能接管其他任务。')
        doc['api_plugin']=route
    app.store.change(pid,attach)
    return dict(project_id=pid,model_calls=0,network_calls=0,status='open',instruction='先 inspect 获取当前修订。')


def review_gaps(state,base):
    """检查已有看图依据。这里只核对覆盖范围，不从像素推断动作是否正确。"""
    row=state['versions'][base]
    notes=row.get('observations',[])
    if not notes:return ['未看图']
    final=notes[-1]
    current={c['trait']:c['status'] for c in final.get('checks',[])}
    gaps=[]
    if final['box']!=[0,0,*row['size']]:gaps.append('需看整稿')
    # 同一条返工链里的问题不能靠换名、换稿、追加一条空观察来抹去。
    # 独立创作的灵感和仅借用风格的参考不继承其他作品的审查项。
    required=set()
    seen=set()
    parent=row.get('revision_of') or row.get('derived_from')
    while parent in state['versions'] and parent not in seen:
        seen.add(parent)
        ancestor=state['versions'][parent]
        for note in ancestor.get('observations',[]):
            required.update(c['trait'] for c in note.get('checks',[]) if c['status']=='issue')
        parent=ancestor.get('revision_of') or ancestor.get('derived_from')
    native=set()
    outstanding=set()
    for note in notes:
        l,t,r,b=note['box']
        for check in note.get('checks',[]):
            trait=check['trait']
            if check['status']!='pass':
                outstanding.add(trait)
                native.discard(trait)
                if check['status']=='issue':required.add(trait)
            elif note['size']==[r-l,b-t]:
                # 只承认本稿、最近一次问题之后的原像素观察，允许小图整幅查看。
                # 整图标注了同名部位时，其他区域的原尺寸截图不能充当该部位的复核。
                area=final.get('sights',{}).get(trait,{}).get('box')
                if not area or l<=area[0]<area[2]<=r and t<=area[1]<area[3]<=b:
                    native.add(trait)
    for trait in sorted(required|outstanding|set(current)|set(final.get('changes',{}).get('pending',[]))):
        status=current.get(trait)
        if status!='pass':
            label={'issue':'待修','unknown':'未确认'}.get(status,'未复核')
            gaps.append(label+' · '+trait)
        elif trait in required and trait not in native:
            gaps.append('缺原尺寸复核 · '+trait)
    return gaps


def cut(state,spec,fetch,string):
    base=string(spec.get('base'))
    fetch(base)
    row=state['versions'][base]
    verdict=spec.get('verdict')
    if not row.get('idea') or verdict not in ('keep','explore','pass_over'):
        raise ValueError('请指定有灵感来源的作品与有效的取舍。')
    notes=row.get('observations',[])
    if not notes or notes[-1]['id']!=string(spec.get('observation')):
        raise ValueError('请先核对本稿最新的看图依据。')
    # 保留原决策、当时看到的预览与理由。局部观察可以启发分支，不冒充整稿审查。
    note=notes[-1]
    whole=note['box']==[0,0,*row['size']]
    if verdict=='keep' and not whole:raise ValueError('推荐整稿前请先查看完整画面。')
    if verdict=='keep':
        gaps=review_gaps(state,base)
        if gaps:raise ValueError('整稿暂不可推荐：'+'；'.join(gaps)+'。用 preview 取原尺寸局部，observe 记录同名检查项，再复核整稿。')
    item=dict(base=base,idea=row['idea'],observation=note['id'],preview_sha256=note['preview_sha256'],
              whole=whole,verdict=verdict,composition=string(spec.get('composition'),1000),
              reason=string(spec.get('reason'),2000),human_confirmed=False)
    if 'discovery' in spec:item['discovery']=string(spec['discovery'],1600)
    state.setdefault('cuts',[]).append(item)
    return item


def screening(state):
    # 新回图不自动挤掉推荐图。旧观察有更新时保留历史理由并提示复查。
    latest={};picks={};recheck=[];blocked={}
    for item in reversed(state.get('cuts',[])):
        base=item['base']
        if base in latest:continue
        latest[base]=item
        notes=state['versions'][base].get('observations',[])
        stale=not notes or notes[-1]['id']!=item['observation']
        if item['verdict']=='keep':
            # 升级后也复查历史推荐，保留旧取舍原文供查证，不迁移或改写用户的选择。
            gaps=review_gaps(state,base)
            if gaps:blocked[base]=gaps
            elif not stale:picks.setdefault(item['idea'],base)
        if stale or base in blocked:recheck.append(base)
    return dict(picks=picks,latest=latest,recheck=recheck,blocked=blocked,automatic_replay=False,human_confirmed=False)


def world(state,spec,string):
    # 从项目内当前有效的看图记录重建索引。相同名字只表示可对照，不推断为同一身份。
    versions=state['versions']
    keys=spec.get('versions',list(versions))
    if not isinstance(keys,list) or any(string(k) not in versions for k in keys) or len(set(keys))!=len(keys):
        raise ValueError('只能查询本项目内不重复的版本。')
    wanted=string(spec['attribute'],40) if 'attribute' in spec else None
    motifs={}
    for key in keys:
        row=versions[key]
        note=next((n for n in reversed(row.get('observations',[])) if n['id']==row.get('sight_note')),None)
        if not note:continue
        for name,sight in note.get('sights',{}).items():
            if wanted and wanted!=name:continue
            motifs.setdefault(name,[]).append(dict(base=key,observation=note['id'],name=name,idea=row.get('idea'),
                label=row.get('label'),preview_sha256=note['preview_sha256'],**sight))
    return dict(motifs=motifs,scope='project',human_confirmed=False,automatic_replay=False)


def _direct(state,steps,pending):
    # 技术上无缺陷并不代表值得保留。取舍只作用于对应版本和当时的观察。
    report=screening(state)
    evidence=[]
    for step in steps:
        key=step['base']
        cut=report['latest'].get(key)
        if not cut:continue
        if key in report['recheck']:
            step['recheck']=True
            if step['action']=='consider':step['action']='inspect'
            continue
        step['verdict']=cut['verdict']
        if cut['verdict']=='pass_over':
            step['action']='pass_over'
            if cut['whole']:
                evidence.append({k:cut[k] for k in ('base','observation','composition','reason','discovery') if k in cut})
        elif step['action']=='consider':
            step['action']='explore' if cut['verdict']=='explore' else 'keep'

    # 只有全部分支的整稿都被放弃，才整理重构依据；同分支的旧推荐仍然有效。
    if not evidence or len(evidence)!=len(steps):return None
    picks=[report['picks'][s['idea']] for s in steps if s['idea'] in report['picks']]
    bases={item['base'] for item in evidence}
    # 单查父稿时，子方向的原件和回执可能不在当前过滤范围，不能因此再派一次。
    children={k for k,v in state.get('ideas',{}).items() if bases.intersection(v.get('parents',[]))}
    waiting=[k for k,t in state['tickets'].items() if t.get('idea') in children
             and not t.get('shelved') and t['status']!='captured']
    if pending or waiting:return dict(action='check_receipts',related_tickets=waiting,evidence=evidence)
    if picks:return dict(action='review_picks',versions=picks)
    used={v.get('idea'):k for k,v in state['versions'].items()}
    arrived=[k for idea,k in used.items() if idea in children and k not in bases
             and report['latest'].get(k,{}).get('verdict')!='pass_over']
    if arrived:return dict(action='review_successors',versions=arrived)
    routes=[k for k in state.get('ideas',{}) if k in children and k not in used]
    action='review_ideas' if routes else 'rethink'
    return dict(action=action,evidence=evidence,ideas=routes,
                brief='保留原题。对照被否决的空间关系，换机位或叙事事件。可借用意外发现，避免仅换色或叠特效。')


def blind_comparison(versions,base,origin):
    # 看新稿时仅预选能证明旧关系的原件，不把上次的评分、诊断、反例说明或提案传入模型。
    review=origin.get('review',{})
    probe=review.get('probe')
    if not probe:return None
    ids=[]
    seen={versions[base]['sha256']}
    for item in probe['samples']:
        key=item['id']
        if (key not in origin['parents'] or versions.get(key,{}).get('sha256')!=item['sha256']
                or item['sha256'] in seen):return None
        ids.append(key)
        seen.add(item['sha256'])
    if len(ids)<2:return None
    # 同看最多六幅。证据超出时明示待补的版本，绝不声称已对全组复审。
    return dict(versions=ids[:5]+[base],omitted=ids[5:],intent=review['intent'],
                rejected=[key for key in ids[:5] if key in review['rejected']])


def next_steps(state,spec,string):
    # 只列候选的下一步。未回图的请求只能查回执，不能当成失败再发一次。
    idea=string(spec['idea']) if 'idea' in spec else None
    if idea and idea not in state.get('ideas',{}):raise ValueError('没有该灵感。')
    base=string(spec['base']) if 'base' in spec else None
    versions=state['versions']
    if base and (base not in versions or idea and versions[base].get('idea')!=idea):
        raise ValueError('版本与查询范围不匹配。')
    pending=[dict(ticket=k,status=t['status'],idea=t.get('idea')) for k,t in state.get('tickets',{}).items()
             if t['status']!='captured' and not t.get('shelved') and (not idea or t.get('idea')==idea)
             and (not base or base in (t.get('base'),t.get('revision_of')))]
    latest={}
    for key,row in versions.items():
        if base and key!=base or idea and row.get('idea')!=idea:continue
        if not base and not row.get('ticket') and not row.get('idea'):continue
        latest[row.get('idea') or key]=key
    # 保存的审片随分支回看，不把旧图、反例或推翻理由自动塞给绘图模型。
    ideas=state.get('ideas',{})
    drafts=[]
    if not base:
        waiting={t['idea'] for t in pending}
        shelved={t.get('idea') for t in state.get('tickets',{}).values() if t.get('shelved')}
        for k,v in ideas.items():
            if not v.get('review') or k in latest or (idea and k!=idea):continue
            action='check_receipts' if k in waiting else 'shelved' if k in shelved else 'consider'
            drafts.append(dict(idea=k,title=v['title'],parents=v['parents'],review=v['review'],action=action))
    steps=[]
    for key in latest.values():
        row=versions[key]
        notes=row.get('observations',[])
        step=dict(base=key,idea=row.get('idea'),action='preview',label=row.get('label'))
        origin=ideas.get(step['idea'],{})
        if origin.get('review'):
            # 允许导演改写，但只有逐字一致时才标为原提案的实测。
            step.update(review=origin['review'],parents=origin['parents'],
                        prompt_matches_proposal=row.get('prompt_sha256')==sha(origin['direction'].encode()))
            blind=blind_comparison(versions,key,origin)
            if blind:step['blind_comparison']=blind
        if notes:
            note=notes[-1]
            issues=[c for c in note.get('checks',[]) if c['status']=='issue']
            unknown=[c['trait'] for c in note.get('checks',[]) if c['status']=='unknown']
            delta=note.get('changes',{})
            # 只在确有缺陷时建议返工。漏检、未知及局部证据都不等同于整图通过。
            partial=note['box']!=[0,0,*row['size']]
            gaps=review_gaps(state,key)
            action='revise' if issues else 'inspect' if gaps else 'consider'
            step['review_gaps']=gaps
            step.update(action=action,observation=note['id'],preview_sha256=note['preview_sha256'],
                        issues=issues,unknown=unknown,partial=partial,changes=delta,suggestion=note['next_step'])
        steps.append(step)
    reply=dict(steps=steps,pending=pending,automatic_replay=False,human_confirmed=False,dispatched=False)
    if drafts:reply['drafts']=drafts
    if state.get('cuts'):
        direction=_direct(state,steps,pending)
        if direction:reply['director']=direction
    return reply


def feedback(spec,state,fetch,string):
    if 'base' not in spec and 'preview_sha256' not in spec and 'observation' not in spec:return spec
    # 只有明确指定作品和预览的辅助模式才带入建议。观察原文、历史提示和整图都不发送。
    if spec.get('mode') not in ('assist','direct') or not spec.get('base') or not spec.get('preview_sha256'):
        raise ValueError('复用观察须指定模式、版本和预览指纹。')
    fetch(spec['base'])
    notes=state['versions'][spec['base']].get('observations',[])
    chosen=next((n for n in reversed(notes) if n['preview_sha256']==spec['preview_sha256'] and ('observation' not in spec or n.get('id')==string(spec['observation']))),None)
    if not chosen:raise ValueError('未找到匹配的观察。')
    if spec['mode']=='direct':
        # 仅建立前后两次视觉检查的对应关系。宿主决定如何画，原文无需容纳旧的修正意见。
        if not spec.get('observation'):raise ValueError('原文迭代请明确指定观察编号。')
        return spec
    direction=string(spec['direction'],24000)+'\n' if 'direction' in spec else ''
    suggestion=chosen['next_step']
    if 'observation' in spec and chosen.get('checks'):
        # 有逐项证据时只取明确的问题，未知项留待补看。
        fixes=[r['adjust'] for r in chosen['checks'] if r['status']=='issue' and r.get('adjust')]
        if not fixes:raise ValueError('没有已确认的可用修正建议，可直接自由创作。')
        suggestion='；'.join(item.rstrip('。；') for item in fixes)+'。'
    return dict(spec,direction=direction+'仅参考这条调整建议：'+suggestion)


def issue(state,doc,requirement,spec,draft,string,request,fetch,read):
    label=string(spec.get('label'),100)
    tool=string(spec.get('tool'),160)
    transparent=spec.get('transparent',False)
    if type(transparent) is not bool:raise ValueError('透明选项无效。')
    if request in state['tickets']:raise ValueError('已登记该请求。')
    # 只使用显式勾选的项目区域，不附加原图或猜测陌生工具的能力。
    cards,adapter,args=refs.prepare(state,spec,draft,fetch,read,string)
    row=dict(label=label,declared_tool=tool,requirement=requirement,tool_arguments=args,
             choices=draft['choices'],prompt_sha256=draft['prompt_sha256'],base=spec.get('base'),feedback_preview=spec.get('preview_sha256'),
             input_revision=doc['input_revision'],status='prepared',ingested=0)
    # 不携带图片的纯文字返工同样需要跨稿比较，保留所选观察。
    row['observation']=spec.get('observation')
    # 灵感与实际输入参考分开，保留跨次回图的分支关系。
    if 'idea' in spec:row['idea']=spec['idea']
    if 'revision_of' in spec:
        # 修订来源必须实际随请求绑定，不能凭入库顺序推断原图。
        previous=string(spec['revision_of'])
        if not any(c['base']==previous for c in cards):raise ValueError('修订版需显式携带对应来源的参考。')
        row['revision_of']=previous
    state['tickets'][request]=row
    if cards or 'adapter' in spec:
        row.update(status='awaiting_handoff',references=cards,adapter=adapter)
        return dict(ticket=request,status=row['status'],sha256=refs.seal(row),references=cards,
                    prompt=draft['prompt'],declared_tool=tool,adapter=adapter,transparent=transparent,
                    automatic_replay=False,dispatched=False,instruction='核对工具与参考后，通过 handoff 单次领取。')
    return dict(ticket=request,**row,automatic_replay=False,dispatched=False,
                instruction='仅生成草案。工具可用性与授权由宿主核对。未知结果只查回执，禁止自动重发。')


def transfer(db,pid,state,spec,attrs,string):
    request=string(spec.get('request_id'))
    row=state['tickets'].get(request)
    if not row:raise ValueError('找不到本项目的请求。')
    def receipt():
        return dict(attrs,ticket=request,status=row['status'],bytes=row['ingested'],sha256=row.get('sha256'),
                    version=row.get('version'),chunk_bytes=CHUNK,automatic_replay=False)
    if spec['op']=='arrival':return receipt()
    offset=spec.get('offset')
    final=spec.get('final')
    data=spec.get('data')
    fingerprint=spec.get('sha256')
    if type(offset) is not int or not 0<=offset<MAX_FILE or offset%CHUNK or type(final) is not bool:
        raise ValueError('原件分段参数无效。')
    if not isinstance(fingerprint,str) or len(fingerprint)!=64 or any(c not in '0123456789abcdef' for c in fingerprint):
        raise ValueError('需要原图 SHA256。')
    if not isinstance(data,str) or len(data)>CHUNK*4//3:raise ValueError('分段过大。')
    raw=base64.b64decode(data,validate=True)
    if not raw or (not final and len(raw)!=CHUNK) or offset+len(raw)>MAX_FILE or (not final and offset+len(raw)==MAX_FILE):
        raise ValueError('原件分段长度无效。')
    if row.get('sha256',fingerprint)!=fingerprint:raise ValueError('同一请求不能绑定另一份原图。')
    # 只允许完全相同的分段重传。结束后也保留每段的指纹，方便宿主在丢失回执后对账。
    mark=[sha(raw),final]
    chunks=row.setdefault('chunks',[])
    if offset<row['ingested']:
        if chunks[offset//CHUNK]!=mark:raise ValueError('分段与已有回执冲突。')
        return dict(receipt(),idempotent=True)
    if offset!=row['ingested'] or row['status'] not in ('prepared','receiving'):
        raise ValueError('请先查询 arrival 确认偏移，不能跳段或重复结束。')
    db.execute('CREATE TABLE IF NOT EXISTS genesis_parts(pid TEXT,ticket TEXT,pos INTEGER,data BLOB,PRIMARY KEY(pid,ticket,pos))')
    db.execute('INSERT INTO genesis_parts VALUES(?,?,?,?)',(pid,request,offset,raw))
    row.update(sha256=fingerprint,status='receiving',ingested=offset+len(raw))
    chunks.append(mark)
    if final:
        if sha(join(db,pid,request))!=fingerprint:raise ValueError('原件指纹不符，未确认末段。')
        row['status']='received'
    db.execute('UPDATE genesis_work SET document=? WHERE pid=?',(json.dumps(state,ensure_ascii=False),pid))
    return receipt()


def join(db,pid,request):
    return b''.join(r[0] for r in db.execute('SELECT data FROM genesis_parts WHERE pid=? AND ticket=? ORDER BY pos',(pid,request)))


def capture(db,app,pid,state,spec,key,string,load_image):
    ticket=string(spec.get('ticket'))
    row=state['tickets'].get(ticket)
    if not row or row['status']!='received' or row['sha256']!=spec.get('sha256'):
        raise ValueError('尚无匹配的完整原件，或已经登记。')
    raw=join(db,pid,ticket)
    if sha(raw)!=row['sha256']:raise ValueError('原件损坏，未自动重发。')
    # 原始字节和像素工作副本分别保存；未经观察的返回只能是候选。
    rel='genesis/originals/'+row['sha256']+'.png'
    p=app.store.file(pid,rel)
    p.parent.mkdir(exist_ok=True,parents=True)
    temp=p.with_name(uuid.uuid4().hex+'.tmp')
    try:
        temp.write_bytes(raw)
        load_image(temp,row['sha256'])
        try:os.link(temp,p)
        except FileExistsError:pass
    finally:temp.unlink(missing_ok=True)
    image=load_image(p,row['sha256'])
    row.update(version=key,status='captured')
    db.execute('DELETE FROM genesis_parts WHERE pid=? AND ticket=?',(pid,ticket))
    meta=dict(parent=None,ticket=ticket,references=row.get('references',[]),feedback_observation=row.get('observation'),derived_from=row['base'] if row.get('feedback_preview') else None,label=row['label'],original=rel,
              source_sha256=row['sha256'],prompt_sha256=row['prompt_sha256'],source='host_reported',
              reviewed_by_human=False)
    if row.get('idea'):meta['idea']=row['idea']
    if row.get('revision_of'):meta['revision_of']=row['revision_of']
    return image,meta


def observe(state,base,spec,fetch,preview,string):
    image=fetch(base)
    proof=preview(image,spec)
    if proof['preview_sha256']!=spec.get('preview_sha256'):
        # thumbnail 二次套用已取整的宽高会再少一像素。按原长边复算，仅在尺寸与哈希双重一致时采用。
        size=spec.get('size')
        if not size or list(size)==proof['size']:raise ValueError('观察与预览不一致，请重新看图。')
        proof=preview(image,dict(spec,size=[max(size)]*2))
        if proof['size']!=list(size) or proof['preview_sha256']!=spec.get('preview_sha256'):
            raise ValueError('观察与预览不一致，请重新看图。')
    # 校验具体预览，不从一次读取推断模型理解或人工认可。
    note=dict(id=uuid.uuid4().hex,checks=refs.checks(spec.get('checks',[]),string),base=base,box=proof['box'],size=proof['size'],preview_sha256=proof['preview_sha256'],
              finding=string(spec.get('finding'),3000),next_step=string(spec.get('next_step'),1200),
              author='agent_reported',human_confirmed=False)
    # 只允许标注本次实际可见的区域。以原稿坐标存储，缩放后仍能精确对齐。
    if 'sights' in spec:
        sights=spec['sights']
        if not isinstance(sights,list):raise ValueError('看图标记应为列表。')
        note['sights']={}
        l,t,r,b=proof['box']
        for item in sights:
            if not isinstance(item,dict) or set(item)!={'name','box','reason'}:raise ValueError('请提供标记名称、区域和依据。')
            name=string(item['name'],40).strip()
            box=item['box']
            if name in note['sights'] or not isinstance(box,list) or len(box)!=4 or not all(type(n) is int for n in box):
                raise ValueError('看图标记重复或无效。')
            if not (l<=box[0]<box[2]<=r and t<=box[1]<box[3]<=b):raise ValueError('标记超出已查看区域。')
            note['sights'][name]=dict(box=box,reason=string(item['reason'],1200))
        state['versions'][base]['sight_note']=note['id']
    state['versions'][base].setdefault('observations',[]).append(note)
    note['changes']=refs.plan(state,base,note['id'],fetch)['changes']
    return note

