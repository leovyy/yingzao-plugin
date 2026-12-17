"""Plugin-owned memory view over the original local databases; no second store."""
from companion_memory import (list_memories, recall, stats, remember, update,
                              forget, history, export_memories)
from work_memory import browse_work, recall_work


def operate(app, action='list', project_id=None, query='', offset=0, ident=None,
            text=None, expected_revision=None, source_message_id=None,
            operation_id=None, kind=None, pinned=None,enabled=None,
            all_projects=False, work_offset=0):
    if project_id is not None:app.store.get(project_id)
    if not isinstance(query,str) or len(query)>2000:raise ValueError('检索文字最长2000字。')
    if type(offset) is not int or offset<0:raise ValueError('分页偏移须为非负整数。')
    if type(work_offset) is not int or work_offset < 0:raise ValueError('工作记录分页偏移须为非负整数。')
    if type(all_projects) is not bool or (all_projects and (project_id is not None or action not in ('browse','export'))):
        raise ValueError('全部项目范围只用于浏览和导出。')
    if action=='distill':
        from local_library import distill
        return distill(text,source_message_id)
    if action in ('list','recall','browse'):
        from pathlib import Path
        root=Path(app.root)
        if action == 'browse':
            items = list_memories(root, project_id, limit=21, offset=offset, include_expired=True,
                                  all_projects=all_projects, query=query)
            more = len(items) > 20
            items = items[:20]
            work, work_total = browse_work(root, query, project_id, all_projects=all_projects, offset=work_offset)
        else:
            items = (recall(root,query,project_id,limit=50) if query or action=='recall'
                     else list_memories(root,project_id,limit=100,offset=offset,include_expired=True))
            work = recall_work(root,query,project_id,limit=20)
            more, work_total = False, len(work)
        return dict(project_id=project_id,memories=items,memory_status=stats(root,project_id,all_projects=all_projects),
                    work_memories=work,work_total=work_total,work_offset=work_offset,has_more_memories=more,
                    projects=[{k:p[k] for k in ('id','title','phase')} for p in app.store.list()],
                    offset=offset,model_calls=0,storage='existing_local_databases',
                    storage_details=dict(root=str(root),long_term=str(root/'memory/memory.sqlite3'),
                        explanation='记忆和原回执仅在插件本地目录保存，不连接共享云库。'),
                    note='工作记录来自原回执，不代表用户偏好或人工批准。通用范围不混入其他项目记录。')
    if action=='remember':
        if not isinstance(operation_id,str) or not 1<=len(operation_id)<=160:
            raise ValueError('保存记忆需要稳定 operation_id。')
        result=remember(app.root,text,project_id=project_id,source_message_id=source_message_id,
                        ident=operation_id,kind=kind or 'fact',pinned=False if pinned is None else pinned,source_project_id=project_id)
        from local_library import memory_view
        result=dict(result,local_file=memory_view(app.root))
        return result
    if action in ('update','forget') and type(expected_revision) is not int:
        raise ValueError('修改或忘记须提供已读 expected_revision，不能覆盖并发更正。')
    if action=='update':
        result=update(app.root,ident,text,expected_revision=expected_revision,project_id=project_id,
                      source_message_id=source_message_id,kind=kind,pinned=pinned)
        from local_library import memory_view
        result=dict(result,local_file=memory_view(app.root))
        return result
    if action=='forget':
        from companion_memory import get
        get(app.root,ident,project_id) # A wrong scope is not a successful deletion.
        result=forget(app.root,ident,project_id=project_id,expected_revision=expected_revision)
        from local_library import memory_view
        result=dict(result,local_file=memory_view(app.root))
        return result
    if action=='history':return dict(id=ident,history=history(app.root,ident,project_id))
    if action=='export':return export_memories(app.root,project_id,all_projects=all_projects)
    raise ValueError('记忆操作无效。工作回执只读，不通过记忆界面改写。')
