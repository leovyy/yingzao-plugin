"""One reviewed submission creates a durable, explicitly numbered group of tasks."""
import copy
import uuid

def plan_batch(robot,spec,count=1):
    if type(count) is not int or not 1<=count<=4:raise ValueError('独立方案数须为 1～4。')
    tasks=[robot.plan(copy.deepcopy(spec)) for _ in range(count)]
    group=uuid.uuid4().hex
    ids=[task['id'] for task in tasks]
    for index,task in enumerate(tasks,1):
        task['batch']={'id':group,'index':index,'count':count,'task_ids':ids}
        from prompt_quality import build_execution_brief
        task['current_brief']=build_execution_brief(task)
        robot.save(task)
    return tasks

def planned_siblings(robot,task):
    group=task.get('batch',{})
    if not group:return [task]
    ids=group.get('task_ids');count=group.get('count')
    if (type(count) is not int or not 1<=count<=4 or not isinstance(ids,list)
            or len(ids)!=count or len(set(ids))!=count or task['id'] not in ids):
        raise ValueError('这组方案的任务记录不完整，请重新预览绘图说明。')
    tasks=[robot.get(tid) for tid in ids]
    for index,row in enumerate(tasks,1):
        sibling=row.get('batch',{})
        if sibling.get('id')!=group.get('id') or sibling.get('index')!=index or sibling.get('task_ids')!=ids:
            raise ValueError('这组方案的关联记录不一致，未提交额外任务。')
        if row.get('status')!='planned':raise ValueError('这组方案已有任务提交过，请到任务队列查看，不会重复执行。')
    return tasks

def authorization_summary(tasks):
    summary=copy.deepcopy(tasks[0])
    if len(tasks)>1:
        summary['estimate']=sum(t['estimate'] for t in tasks) if all(t.get('estimate') is not None for t in tasks) else None
        summary['spec']['max_images']=sum(t['spec'].get('max_images',1) for t in tasks)
        summary['spec']['max_calls']=sum(t['spec'].get('max_calls',1) for t in tasks)
    return summary
