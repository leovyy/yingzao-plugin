"""Product entry policy; saved connections remain available for historical audit."""
import os
CONNECTED_MODEL_ENABLED = os.environ.get('YINGZAO_EMBEDDED_HOST')=='mozhou'
BOUND_CHAT_DELIVERY_ENABLED = False


def require_connected_model():
    if not CONNECTED_MODEL_ENABLED:
        raise ValueError('应用内直连模型入口已停用；请使用原生 MCP 或明确选择内部 API。历史连接与会话保留。')


def require_chat_delivery():
    if not BOUND_CHAT_DELIVERY_ENABLED:
        raise ValueError('绑定聊天投递已停用；原生 MCP 领取、回填和状态通道继续保留。')


def set_mode(app,pid,mode,expected_revision):
    if mode not in ('original','compiled','organized','reviewed'):raise ValueError('执行方式无效。')
    project=app.store.get(pid)
    if project['input_revision']!=expected_revision:raise ValueError('任务输入已变化，请刷新后选择。')
    from workflow_engine import runs
    from configured_production import tracked_job
    job=tracked_job(app,pid)
    if (app.store.execution_lease(pid) or any(r['status'] in ('running','paused','needs_attention') for r in runs(app,pid))
            or job and job['status'] in ('queued','running','needs_reconciliation')
            or any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in project['runs'])):
        raise ValueError('原任务仍在执行或待核对，不能更换处理方式。')
    with app.connection() as db:
        from workflow_engine import unfinished_request
        if unfinished_request(db,pid):raise ValueError('原制作请求尚未结束，不能更换处理方式。')
    settings=dict(project['settings'],prompt_mode='original' if mode=='original' else 'compiled',
        organize_prompt=mode=='organized',review=mode=='reviewed')
    if mode=='original':settings.update(search_enabled=False,auto_tools=False,process_transparency=False)
    updated=app.store.update_input(pid,requirement=project['requirement'],title=project['title'],style=project['style'],settings=settings)
    return dict(mode=mode,input_revision=updated['input_revision'],model_calls=0)
