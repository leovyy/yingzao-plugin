"""Versioned workflow/skill/retrieval receipts in the existing workbench store."""
import json,time,uuid,copy,hashlib
from pathlib import Path
from urllib.parse import urlsplit
from task_contracts import digest

GUIDES={'image':'image','game_ui':'ui','web_ui':'ui','models':'models','vfx':'vfx','animation':'vfx'}

def prepare(app,requirement,kind='auto',project_id=None,*,research='auto',use_library=False):
    # 旧策略 1 仍需真实来源，策略 2 由宿主按需求选择，未搜索不能冒充完成。
    if research not in ('auto','required'):raise ValueError('检索策略无效。')
    strict=research=='required'
    if not isinstance(requirement,str) or not requirement.strip():raise ValueError('需要实际需求。')
    from creation_workflows import infer,CATALOG
    kind=infer(requirement) if kind=='auto' else kind
    if kind not in CATALOG:raise ValueError('未知工作流。')
    if project_id and app.store.get(project_id)['requirement']!=requirement:raise ValueError('需求与原项目不一致。')
    from work_memory import context
    # 只有明确选择才检索案例，不改变现有项目已经保存的检索回执。
    if type(use_library) is not bool:raise ValueError('请明确是否查阅审美库。')
    recalled=context(app.root,requirement,project_id,use_library=use_library)
    examples=recalled.get('aesthetic_examples',[])
    from aesthetic_library import guidance as aesthetic_guidance
    records=aesthetic_guidance(app.root,requirement,project_id,structured=True) if use_library else []
    guide=Path(__file__).with_name('workflow_guides')/GUIDES.get(kind,'image')/'GUIDE.md'
    guide_text=guide.read_text(encoding='utf-8')
    row=dict(reference_protocol=1,research_policy=2,research_required=strict,internal_guide=dict(name=GUIDES.get(kind,'image'),sha256=hashlib.sha256(guide.read_bytes()).hexdigest(),instructions=guide_text,path=str(guide)),id=uuid.uuid4().hex,requirement_digest=digest(requirement),query=requirement,kind=kind,project_id=project_id,
        workflow=copy.deepcopy(CATALOG[kind]),guidance='internal_workflow_guides',
        aesthetics=dict(examples=examples,records=records,audit=recalled.get('retrieval_audit'),retrieved=bool(examples),applied=False,application_status='awaiting_design_decision'),
        extraction_hint='新喂图尚未分析时，先用plugin_aesthetics准备提炼并实际看图提交设计观察；不猜偏好，不自动调用付费API。',web_search=dict(status='required' if strict else 'optional',sources=[]),created_at=time.time(),model_calls=0,
        instruction=('本轮要求实际联网并记录来源。可放弃全部参考，visual_design 可选。' if strict else
                     '按需选择创作方法，无需例行搜索。用户要求联网时选择 required。设计可附 visual_design，不能伪造检索或观察。'))
    from workflow_repository import skills_for
    row['workflow_skills'] = skills_for(app, kind, requirement)
    map_work = any(skill['id']=='qijimu-map-production' for skill in row['workflow_skills'])
    if map_work:
        row['workflow'] = dict(label='QiJiMU 地图制作', hint='按地图方法使用本地工具制作场景或校准底图',
            steps=[('brief','地图身份与真实消费者'),('reference','场景参考与坐标基准'),
                   ('author','地形、摆放或俯视底图'),('readback','原生读回与坐标校验'),
                   ('review','场景及界面自审'),('deliver','地图资源与验收记录')])
        row['instruction'] += ' QiJiMU 地图按地图方法选择原生场景或正交俯视底图交付。沿工作区已有导出与本机绘制工具执行，验证客户端消费者和坐标。准备回执仅绑定方法；实际地图输出需要可用的本地工具及读回证据。'
    else:
        from painting_baseline import planning_guide
        row['painting_baseline'] = planning_guide()
    if project_id:
        existing=app.store.get(project_id)
        row['prior_reference_inputs']=[dict(path=str(app.store.file(project_id,a['file'])),role=a['role'],sha256=a['sha256'],instruction='本轮重新reference_read/reference_bind确认用途，不能沿用旧绑定证明新修订已识别。') for a in existing.get('attachments',[])]
    from production_guidance import prepare as production_prepare
    production=production_prepare(kind)
    if production:row['production_guide']=production
    from creative_research import FIELDS
    from creative_quality import guidance as quality_guidance
    if not map_work and kind in ('image', 'game_ui', 'posters', 'animation', 'vfx'):
        row['quality_policy'] = 1
        row['quality_contract'] = quality_guidance()
    row['design_contract']=dict(required=['intent','choices','preserve','avoid'],
        visual_design_required=False,visual_design_fields=sorted(FIELDS),
        modes=['new','edit','redesign'],symbols_count=None,
        web_choice_fields=['url','feature','use','reason'],
        search_source_fields=['url','title','finding'],
        search_verification='host_reported_not_independently_fetched',
        inspection='打开真实来源；以图片作视觉依据须实际看图并绑定区域；未观察的内容标为未知。')
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS plugin_workflow_context(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        db.execute('INSERT INTO plugin_workflow_context VALUES(?,?)',(row['id'],json.dumps(row,ensure_ascii=False)))
    return row

def read(app,context_id):
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS plugin_workflow_context(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        row=db.execute('SELECT document FROM plugin_workflow_context WHERE id=?',(context_id,)).fetchone()
    if not row:raise ValueError('工作流准备记录不存在。')
    return json.loads(row[0])

def _draft_project(app, context):
    pid = context.get('consumed_by')
    if not pid:
        return None
    project = app.store.get(pid)
    if (not context.get('preparing_in_project')
            or project.get('workflow_context', {}).get('id') != context['id']
            or digest(project['requirement']) != context['requirement_digest']
            or project.get('active_workflow_run') or project.get('work_plan')
            or project.get('phase') != 'draft'):
        raise ValueError('当前准备上下文已封存，请沿原项目准备新修订。')
    return pid


def _sync_preparation(app, pid, context, fields):
    if pid is None:
        return

    def update(project):
        if project.get('workflow_context', {}).get('id') != context['id']:
            raise ValueError('项目已切换准备上下文。')
        project['workflow_context'].update({key: copy.deepcopy(context[key]) for key in fields})

    app.store.change(pid, update)

def search(app,context_id,query,sources,status='completed'):
    row=read(app,context_id)
    if status not in ('completed','no_results','unavailable','not_required'):raise ValueError('联网检索状态无效。')
    if (row.get('research_policy')==1 or row.get('research_required')) and status=='not_required':raise ValueError('本轮制作必须联网搜索，不允许not_required跳过；失败或零命中须如实记录并补充搜索。')
    if not isinstance(query,str) or not query.strip() or not isinstance(sources,list) or len(sources)>30:raise ValueError('检索记录无效。')
    clean=[]
    for source in sources:
        if not isinstance(source,dict) or not source.get('title') or not source.get('finding'):raise ValueError('来源需要标题和实际观察。')
        url=urlsplit(source.get('url',''))
        if url.scheme not in ('https','http') or not url.hostname or url.username or url.password:raise ValueError('来源网址无效。')
        clean.append({k:source[k] for k in ('url','title','finding')})
    if status=='completed' and not clean:raise ValueError('完成检索需实际来源；零命中使用no_results。')
    if row.get('research_policy')==2 and status!='completed' and clean:raise ValueError('未完成检索不能登记来源。')
    if status=='not_required' and clean:raise ValueError('无需联网时用query说明适用理由，不附伪造的搜索来源。')
    row['web_search']=dict(status=status,query=query,sources=clean,recorded_at=time.time(),provider='host_agent_search',verification='host_reported_not_independently_fetched')
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        old=json.loads(db.execute('SELECT document FROM plugin_workflow_context WHERE id=?',(context_id,)).fetchone()[0])
        pid = _draft_project(app, old)
        if pid and old.get('design_plan'):
            raise ValueError('设计已绑定检索证据，请沿原项目准备新修订。')
        old['web_search']=row['web_search']
        db.execute('UPDATE plugin_workflow_context SET document=? WHERE id=?',(json.dumps(old,ensure_ascii=False),context_id))
        _sync_preparation(app, pid, old, ('web_search',))
    return old

def consume(app,pid,context_id,requirement,*,editable=False):
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        raw=db.execute('SELECT document FROM plugin_workflow_context WHERE id=?',(context_id,)).fetchone()
        if not raw:raise ValueError('工作流准备记录不存在。')
        row=json.loads(raw[0])
        if row['requirement_digest']!=digest(requirement) or row.get('project_id') not in (None,pid) or row.get('consumed_by') not in (None,pid):raise ValueError('工作流记录与任务输入不一致。')
        if editable and not row.get('design_plan'):
            row['preparing_in_project'] = True
        row['consumed_by']=pid
        db.execute('UPDATE plugin_workflow_context SET document=? WHERE id=?',(json.dumps(row,ensure_ascii=False),context_id))
    def save(doc):
        if digest(doc['requirement'])!=row['requirement_digest']:raise ValueError('消费工作流时需求变化。')
        doc['workflow_context']=copy.deepcopy(row)
    app.store.change(pid,save)
    from reference_grounding import attach
    attach(app,pid,row)
    return row


def design(app,context_id,plan):
    from robot import safe_text
    row=read(app,context_id)
    required = {'intent', 'choices', 'preserve', 'avoid'}
    if not isinstance(plan, dict):
        raise ValueError('design 的 plan 必须是对象，包含 intent、choices、preserve、avoid。')
    missing = required - plan.keys()
    extra = plan.keys() - required - {'visual_design'}
    if missing or extra:
        detail = []
        if missing:
            detail.append('缺少 ' + '、'.join(sorted(missing)))
        if extra:
            detail.append('不支持 ' + '、'.join(sorted(extra)))
        raise ValueError('设计方案字段无效：' + '；'.join(detail) + '。')
    from creative_research import validate_design
    validate_design(row,plan)
    safe_text(plan['intent'],2000,'设计意图')
    for key in ('preserve','avoid'):
        if not isinstance(plan[key],list) or len(plan[key])>20:raise ValueError('保护项与避免项最多20条。')
        for value in plan[key]:safe_text(value,400,'设计约束')
    if not isinstance(plan['choices'],list) or len(plan['choices'])>20:raise ValueError('参考取舍最多20项。')
    catalog={(r['source'],r['case_id']) for r in row['aesthetics'].get('records',[])}
    for choice in plan['choices']:
        if not isinstance(choice,dict) or set(choice)!={'source','case_id','feature','use','reason'}:raise ValueError('取舍需要source/case_id/feature/use/reason。')
        if (choice['source'],choice['case_id']) not in catalog:raise ValueError('只能引用本轮真实命中的审美案例。')
        if type(choice['use'])is not bool:raise ValueError('采用须为布尔值。')
        safe_text(choice['feature'],400,'参考特征');safe_text(choice['reason'],600,'取舍理由')
        if choice['use'] and row.get('reference_protocol')==1 and not any(s.get('case_id')==choice['case_id'] and s['status']=='bound_observations' for s in row.get('reference_sources',[])):
            raise ValueError('采用审美特征前须reference_read实际原图并reference_bind关键区域；命中摘要不等于精确执行。')
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE');old=json.loads(db.execute('SELECT document FROM plugin_workflow_context WHERE id=?',(context_id,)).fetchone()[0])
        pid = _draft_project(app, old)
        if pid and old.get('design_plan'):
            raise ValueError('已绑定任务的设计方案不能改写，请沿原任务修订。')
        if (old.get('reference_revision', 0) != row.get('reference_revision', 0)
                or old.get('web_search') != row.get('web_search')):
            raise ValueError('设计所用的参考或检索记录已变化，请核对当前上下文。')
        old['design_plan']=dict(plan,recorded_at=time.time(),basis='host_agent_design_decision',human_confirmed=False)
        old['aesthetics']['planned']=any(c['use'] for c in plan['choices'])
        old['aesthetics']['applied']=False
        old['aesthetics']['application_status']='planned_not_yet_reviewed'
        db.execute('UPDATE plugin_workflow_context SET document=? WHERE id=?',(json.dumps(old,ensure_ascii=False),context_id))
        _sync_preparation(app, pid, old, ('design_plan', 'aesthetics'))
    return old


def guide(app,context_id,stage_name=None,collection=None,texture_resolution=None,audit=False):
    from production_guidance import stage,audit_script
    row=read(app,context_id)
    pid=row.get('consumed_by') or row.get('project_id')
    if pid and digest(app.store.get(pid)['requirement'])!=row['requirement_digest']:raise ValueError('任务需求已变化，请重新prepare并沿原任务修订。')
    bound=row.get('production_guide')
    result=audit_script(bound,collection,texture_resolution) if audit else stage(bound,stage_name)
    receipt=dict(operation='audit_script' if audit else 'guide',stage='qa' if audit else stage_name,sha256=result['sha256'],catalog_sha256=result['catalog_sha256'])
    # Read receipts are local audit history, not proof of application or execution.
    with app.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        old=json.loads(db.execute('SELECT document FROM plugin_workflow_context WHERE id=?',(context_id,)).fetchone()[0])
        reads=old.setdefault('guide_reads',[])
        if receipt not in reads:reads.append(receipt)
        db.execute('UPDATE plugin_workflow_context SET document=? WHERE id=?',(json.dumps(old,ensure_ascii=False),context_id))
    if pid:
        def sync(project):
            current=project.get('workflow_context',{})
            if current.get('id')!=context_id or digest(project['requirement'])!=row['requirement_digest']:
                raise ValueError('指导读取所属工作流已变化，不能写入其他修订。')
            current['guide_reads']=copy.deepcopy(old['guide_reads'])
        if app.store.get(pid).get('workflow_context',{}).get('id')==context_id:
            app.store.change(pid,sync)
    return dict(result,context_id=context_id,requirement_digest=row['requirement_digest'],project_id=pid,read_receipt=receipt)
