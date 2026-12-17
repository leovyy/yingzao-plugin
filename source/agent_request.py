"""Local per-message execution briefs and evidence. Never runs a model or search.

Host observations and agent declarations are deliberately separate. Hooks are
not a universal tool monitor and cannot certify a model's hidden reasoning.
"""
import hashlib,json,re,sqlite3,time
from contextlib import closing
from pathlib import Path

POLICY = ('每条消息由当前Agent结合上下文、最新纠正和授权核对需求；简单问题直接回答，'
          '复杂任务只简述目标、范围与验证，不固定展示执行提示词。'
          '受管创作需求及后续修订在实际生图前由当前Agent整理成目标生图工具可执行的视觉提示词，'
          '保留原文、否定项、参考用途和修改边界；以plugin_external_step(action=prompt)'
          '返回的实际tool_arguments执行，产物回写时绑定prompt_sha256和原工具回执。'
          '优化结果可在任务记录查看；仅展示或记录不等于已经传入模型。'
          'plugin_request仅供适用任务记录需求与资料核对，不为普通问答强制建档或检索。'
          '不为需求核对另调模型或付费API。'
          '保留用户原义和否定项；后续消息合并原任务。按需核查适用AGENTS、技能、项目源码、'
          '本地记忆和审美库；时效事实、陌生接口、精确引用及用户要求搜索时实际联网，'
          '技术资料优先官方来源。受管图片参考先plugin_workflow(reference_read)读取原图，'
          '再reference_bind登记用途、区域锚点和硬软约束；联网资料保留原链接及实际观察。'
          '分别记录实际读取、联网结果、未检索原因及可核验来源，'
          '只写计划不算完成。所有参与Agent均遵守；主Agent最终汇总各Agent证据和缺口。'
          '启用时允许直接使用宿主创作能力，受管制作先plugin_workflow；内部API关闭仍由宿主执行。只有真实调用'
          '才显示“映造正在使用中”；工具未加载或hooks未信任时明确报告，不能伪称已接管。'
          '中间自审并继续，人工审查只在最终交付；未知请求不重发。')
CATEGORIES=('project_rules','skills','source','memory','aesthetics','web')

def clean(text):
    text=str(text)
    text=re.sub(r'(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]{12,})','[redacted]',text)
    return re.sub(r'(?i)((?:api[_ -]?key|token|secret|password|密钥)\s*[:=]\s*)[^\s,;]+',r'\1[redacted]',text)

def connection(root):
    folder=Path(root)/'memory';folder.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(folder/'agent-requests.sqlite3',timeout=15)
    db.execute('CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS observations(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
    return db

def _id(session,turn,agent):
    if not all(isinstance(v,str) and 0<len(v)<=300 for v in (session,turn,agent)):
        raise ValueError('需要真实session_id、turn_id和agent_id。')
    return hashlib.sha256(json.dumps([session,turn,agent]).encode()).hexdigest()

def begin(root,session_id,turn_id,agent_id,requirement):
    if not isinstance(requirement,str) or not requirement.strip() or len(requirement)>200000:
        raise ValueError('需要本条原始需求（最多200000字符）。')
    ident=_id(session_id,turn_id,agent_id);digest=hashlib.sha256(requirement.encode()).hexdigest()
    with closing(connection(root)) as db,db:
        old=db.execute('SELECT document FROM requests WHERE id=?',(ident,)).fetchone()
        if old:
            row=json.loads(old[0])
            if row['requirement_sha256']!=digest:raise ValueError('同一消息标识已绑定其他需求。')
            return row
        row=dict(id=ident,session_id=session_id,turn_id=turn_id,agent_id=agent_id,
                 requirement=clean(requirement),requirement_sha256=digest,created_at=time.time(),
                 optimized_prompt=None,research={},evidence=[],status='awaiting_agent_brief',
                 model_calls=0,cloud_uploads=0,hidden_reasoning_verified=False)
        db.execute('INSERT INTO requests VALUES(?,?)',(ident,json.dumps(row,ensure_ascii=False)))
    return row

def _change(root,ident,fn):
    with closing(connection(root)) as db,db:
        db.execute('BEGIN IMMEDIATE');saved=db.execute('SELECT document FROM requests WHERE id=?',(ident,)).fetchone()
        if not saved:raise ValueError('消息回执不存在。')
        row=json.loads(saved[0]);fn(row);row['updated_at']=time.time()
        db.execute('UPDATE requests SET document=? WHERE id=?',(json.dumps(row,ensure_ascii=False),ident))
    return row

def optimize(root,ident,optimized_prompt,research):
    if not isinstance(optimized_prompt,str) or not 1<=len(optimized_prompt)<=12000:
        raise ValueError('请提交当前Agent整理的执行提示词。')
    if not isinstance(research,dict) or set(research)!=set(CATEGORIES):
        raise ValueError('逐项评估project_rules/skills/source/memory/aesthetics/web。')
    for key,value in research.items():
        if not isinstance(value,dict) or set(value)!={'required','reason'} or type(value['required']) is not bool or not isinstance(value['reason'],str) or not value['reason'].strip():
            raise ValueError('每项检索须有required和实际适用理由。')
    def save(row):
        row.update(optimized_prompt=clean(optimized_prompt),research=research,status='brief_recorded',
                   optimizer='current_host_agent',display_instruction='按任务需要简述执行变化；此记录是需求说明，不是生图工具已执行的证据。')
    return _change(root,ident,save)

def evidence(root,ident,category,location,finding,query='',outcome='read'):
    if category not in CATEGORIES or outcome not in ('read','no_results','unavailable'):
        raise ValueError('检索类别或结果无效。')
    if not isinstance(finding,str) or not finding.strip():raise ValueError('需要实际发现或失败原因。')
    item=dict(category=category,location=clean(location),finding=clean(finding),query=clean(query),
              outcome=outcome,at=time.time(),verification='agent_reported')
    if category=='web' and outcome=='read':
        from urllib.parse import urlsplit
        url=urlsplit(location)
        if url.scheme not in ('https','http') or not url.hostname or url.username or url.password:
            raise ValueError('联网来源须为有效公开网址。')
        item['verification']='host_search_reported_not_independently_observed'
    elif outcome=='read':
        path=Path(location)
        if not path.is_absolute() or not path.is_file():raise ValueError('本地证据须为实际绝对文件路径。')
        item.update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),verification='file_bytes_verified_not_proof_of_comprehension')
    def save(row):
        if len(row['evidence'])>=200:raise ValueError('单条消息最多200项检索证据。')
        row['evidence'].append(item)
    return _change(root,ident,save)

def audit(root,ident=None,session_id=None):
    with closing(connection(root)) as db:
        rows=[json.loads(r[0]) for r in db.execute('SELECT document FROM requests')]
        observations=[json.loads(r[0]) for r in db.execute('SELECT document FROM observations')]
    if ident:rows=[r for r in rows if r['id']==ident]
    if session_id:rows=[r for r in rows if r['session_id']==session_id]
    result=[]
    for row in rows:
        missing=[];unavailable=[]
        if not row['optimized_prompt']:missing.append('optimized_prompt')
        for key in CATEGORIES:
            requirement=row['research'].get(key)
            if requirement is None:missing.append(key+':not_assessed');continue
            if not requirement['required']:continue
            items=[e for e in row['evidence'] if e['category']==key]
            if not any(e['outcome'] in ('read','no_results') for e in items):
                missing.append(key)
                if any(e['outcome']=='unavailable' for e in items):unavailable.append(key)
        seen=[o for o in observations if o.get('session_id')==row['session_id'] and o.get('turn_id')==row['turn_id'] and o.get('agent_id')==row['agent_id']]
        result.append(dict(row,missing=missing,unavailable=unavailable,
                           observed_tool_calls=seen,status='evidence_complete' if not missing else 'incomplete',
                           limitations=['资料回执不证明隐藏思维深度','宿主联网工具可能不触发工具钩子','工具记录不等于相关资料已被正确采用']))
    started={o['agent_id'] for o in observations if o.get('hook_event')=='SubagentStart' and (not session_id or o['session_id']==session_id)}
    missing_agents=sorted(started-{r['agent_id'] for r in result})
    return dict(requests=result,all_complete=bool(result) and not missing_agents and all(not r['missing'] for r in result),missing_agent_receipts=missing_agents,
                audit_scope='recorded_agents_only',unobserved_agents='not_verified',model_calls=0)

def hook(root,event):
    from host_image_capture import observe
    decision=observe(root,event)
    if decision:return decision
    name=event.get('hook_event_name');session=event.get('session_id','');turn=event.get('turn_id','')
    agent=event.get('agent_id') or 'main'
    if name=='UserPromptSubmit':
        # A chat message is not automatically a creation request. Do not retain
        # ordinary conversation or impose a mandatory prompt/audit round trip.
        context=POLICY
    elif name in ('SessionStart','SubagentStart'):
        if name=='SubagentStart':
            ident=hashlib.sha256(json.dumps([session,turn,agent,name]).encode()).hexdigest()
            with closing(connection(root)) as db,db:
                db.execute('INSERT OR REPLACE INTO observations VALUES(?,?)',(ident,json.dumps(dict(id=ident,session_id=session,turn_id=turn,agent_id=agent,hook_event=name,tool='SubagentStart',at=time.time()))))
        context=POLICY+'\n这是规则注入记录，不代表提示词已优化或资料已检索。'
    elif name=='PostToolUse':
        # Store bounded metadata, never arbitrary tool output, credentials or transcript.
        call=str(event.get('tool_use_id',''));tool=str(event.get('tool_name',''))
        ident=hashlib.sha256(json.dumps([session,turn,agent,call,tool]).encode()).hexdigest()
        item=dict(id=ident,session_id=session,turn_id=turn,agent_id=agent,tool=tool[:250],
                  at=time.time(),hook_event=name,verification='host_observed_completion_not_semantic_validation')
        with closing(connection(root)) as db,db:
            db.execute('INSERT OR REPLACE INTO observations VALUES(?,?)',(ident,json.dumps(item)))
        return {}
    elif name=='PreToolUse':return {}
    elif name=='Stop':
        check=audit(root,session_id=session);context='最终交付前核查本会话资料与提示词回执。'+json.dumps([
            dict(id=r['id'],agent=r['agent_id'],missing=r['missing']) for r in check['requests'] if r['missing']][-20:],ensure_ascii=False)
    else:return {}
    return dict(hookSpecificOutput=dict(hookEventName=name,additionalContext=context))

def run_hook(root):
    import sys
    try:
        from plugin_desktop import enabled
        if not enabled(root):
            sys.stdout.buffer.write(b'{}\n');sys.stdout.buffer.flush();return 0
        # Native image results can carry an inline original. Bound the wire
        # message separately from the decoded artifact and never persist it.
        limit=64*1024*1024
        raw=sys.stdin.buffer.read(limit+1)
        if len(raw)>limit:raise ValueError('宿主钩子回执超过64MiB。')
        event=json.loads(raw.decode('utf-8'));result=hook(root,event)
    except Exception:
        result=dict(systemMessage='映造消息记录未完成；不能据此认定默认规则生效。')
    sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False)+'\n').encode('utf-8'));sys.stdout.buffer.flush();return 0
