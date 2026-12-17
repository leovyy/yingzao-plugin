"""Separate transport availability from actual host-declared model capabilities."""
import copy

GUIDANCE=('先发现当前宿主实际可调用的文字、看图和生图工具，再connect声明。'
 'Codex可显式加载$imagegen技能，并检查延迟加载工具；看图vision不等于生图imagegen。'
 '确有可调用生图工具才加入imagegen，并声明实际model/tool；不要把不存在的工具标成已接入。'
 '尚无生产执行的连接允许补充能力；已开始的执行保持模型、原返与额度不变。'
 '宿主没有生图工具时，明确报告缺口；只有用户明确选择软件服务后才使用其单独配置，不自动改用API。'
 '实际检索或生图时使用report_activity回报search或draw的prepare/running/completed/failed；仅在真实开始后报告running。'
 '长任务至少每两分钟回报一次可核实状态，完成时附证据；等待工具不虚构百分比，不把保存需求当作已完成。')

def describe(profile,capabilities=None):
    known=capabilities is not None;caps=set(capabilities or [])
    return dict(transport_connected=True,capabilities=sorted(caps),capabilities_known=known,
        image_ready=known and 'imagegen' in caps,text_ready=known and 'text' in caps,
        image_status='已绑定生图工具' if 'imagegen' in caps else '生图尚未绑定' if known else '生图能力尚未核实',
        guidance=GUIDANCE,models=copy.deepcopy(profile.get('models',{})))

def permit_addition(bridge,profile,capabilities):
    previous=bridge.host_profile;old=set(bridge.capabilities);new=set(capabilities)
    if not old<new:raise ValueError('连接能力已冻结；只能在尚无生产执行时补充实际可用能力，不能移除或静默换模型。')
    for key in ('id','name','version'):
        if profile[key]!=previous[key]:raise ValueError('宿主身份已冻结，补充生图能力不能切换宿主。')
    for role in ('text','vision','image'):
        expected=previous['models'][role]
        if expected.get('reported') and profile['models'][role]!=expected:raise ValueError('已有模型已冻结；补充能力不能静默更换原模型。')
    if not set(previous['output_roots'])<=set(profile['output_roots']):raise ValueError('不能在补充能力时移除原输出目录。')
    with bridge.broker.connection() as db:
        if db.execute('SELECT 1 FROM host_runs WHERE session_id=? LIMIT 1',(bridge.session_id,)).fetchone():
            raise ValueError('此连接已有冻结生产执行。请在新的宿主连接中先加载生图工具，再接入映造；原任务与原返保留，不重发请求。')
