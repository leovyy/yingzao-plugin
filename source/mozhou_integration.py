"""Book-scoped integration. Reuses all Yingzao workflows; no second mascot."""
import hashlib
import json
import sqlite3
import time
from pathlib import Path


def operate(bridge, action='library', scope=None, book_id=None, title='', project_id=None, query='', tool='mozhou.image_generation', arguments=None, claim_token=None, files=None, tool_receipt=None, source=None, model=None, step_id=None):
    from configured_mcp import _app
    app = _app(bridge)
    if action == 'connection':
        import os
        if os.environ.get('YINGZAO_EMBEDDED_HOST')!='mozhou':raise ValueError('当前不是墨舟嵌入连接。')
        if not isinstance(source,str) or not isinstance(model,str):raise ValueError('需要墨舟当前真实连接的来源与型号。')
        os.environ['YINGZAO_MOZHOU_SOURCE']=source
        os.environ['YINGZAO_MOZHOU_MODEL']=model
        app.mozhou_connection=dict(source=source,model=model)
        if scope and book_id:app.mozhou_book=dict(scope=scope,book_id=book_id,title=title)
        return dict(connected=bool(model),source=source,model=model,credentials_copied=False)
    if action == 'status':
        from configured_production import readiness
        return dict(api_configured=bool(readiness(app,require_review=False)['configured_ready']),model_calls=0)
    if action == 'panel':
        from api_plugin import workbench
        value = workbench(bridge, open_browser=False)
        return dict(url=value['url'].replace('workbench.html', 'plugin.html?embedded=mozhou'), mascot=False)
    if not isinstance(scope, str) or not scope or not isinstance(book_id, str) or not book_id:
        raise ValueError('需要当前墨舟空间与作品编号。')
    key = hashlib.sha256(json.dumps([scope, book_id], ensure_ascii=False).encode()).hexdigest()
    with app.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS mozhou_book_libraries (book_key TEXT PRIMARY KEY, project_id TEXT NOT NULL)')
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT project_id FROM mozhou_book_libraries WHERE book_key=?', (key,)).fetchone()
        if row:
            pid = row[0]
        else:
            doc = bridge.store.create('墨舟本书的独立本地工作记忆子库。仅记录本书的真实制作与作者明确要求，不混入其他书。', title=(title or '未命名作品')[:80])
            pid = doc['id']
            bridge.store.change(pid, lambda value: value.update(phase='library', mozhou_book=dict(key=key, book_id=book_id)))
            db.execute('INSERT INTO mozhou_book_libraries VALUES (?,?)', (key, pid))
    if action in ('prepare_art', 'complete_art'):
        from external_steps import operate as step
        doc=bridge.store.get(project_id)
        if doc.get('mozhou_book',{}).get('key')!=key:raise ValueError('绘图任务不属于当前书籍。')
        sid=step_id or doc.get('mozhou_current_step') or 'mozhou-art'
        if action=='complete_art':
            return bridge.plugin_external_step(project_id,'submit',sid,claim_token=claim_token,files=files,tool_receipt=tool_receipt)
        if doc.get('api_plugin',{}).get('composition_policy')==1 or doc.get('active_workflow_run'):
            from workflow_composition import compose,start,snapshot
            if not doc.get('active_workflow_run'):
                compose(app,project_id,dict(host_tools=[tool],deliverables=[dict(id='art',name='本书插画',reference_sha256=[a['sha256'] for a in doc.get('attachments',[])])]))
                start(app,project_id)
            workflow=snapshot(app,project_id)
            action_node=next(iter(workflow['next_actions']),None)
            if not action_node or action_node['unit'] not in ('host_image','host_artifact_refine'):
                return dict(status='workflow_action_required',workflow=workflow,model_calls=0)
            sid=action_node['step_id']
            if action_node['unit']=='host_artifact_refine' and not workflow['nodes'][action_node['node_id']].get('artifact_diagnosis'):
                return dict(status='diagnosis_required',step_id=sid,workflow=workflow,model_calls=0)
        else:
            step(bridge.store,project_id,'create',sid,capabilities=['image_generation'],target_profile=dict(application='mozhou'))
        claimed=step(bridge.store,project_id,'claim',sid,owner='mozhou',scene_id='mozhou:'+project_id,session_id=key,lease_seconds=3600)
        if claimed.get('status')=='needs_reconciliation':return claimed
        bridge.store.change(project_id,lambda p:p.update(mozhou_current_step=sid))
        prepared=step(bridge.store,project_id,'prompt',sid,claim_token=claimed['claim_token'],optimized_prompt=doc['requirement'],target_tool=tool,tool_arguments=arguments or {})
        return dict(prepared,claim_token=claimed['claim_token'],workflow=snapshot(app,project_id) if doc.get('api_plugin',{}).get('composition_policy')==1 or doc.get('active_workflow_run') else None)
    if action == 'library':
        from plugin_memory import operate as memory
        value=memory(app, action='recall', project_id=pid, query=query)
        from work_memory import recall_work
        related=[p for p in bridge.store.list() if p.get('mozhou_book',{}).get('key')==key and p['id']!=pid]
        for child in related:
            value['work_memories'].extend(dict(row,source_project_id=child['id']) for row in recall_work(app.root,query,child['id'],limit=20))
        value['projects']=[dict(id=pid,title=title,phase='library')]+[dict(id=p['id'],title=p['title'],phase=p['phase']) for p in related]
        return dict(library_id=pid, book_id=book_id, title=title, **value)
    if action == 'link':
        doc = bridge.store.get(project_id)
        existing = doc.get('mozhou_book')
        if existing and existing.get('key') != key:
            raise ValueError('制作任务已属于其他作品。')
        bridge.store.change(project_id, lambda value: value.update(mozhou_book=dict(key=key, book_id=book_id, library_id=pid)))
        return dict(library_id=pid, project_id=project_id)
    if action == 'tasks':
        return dict(library_id=pid, projects=[dict(id=p['id'], title=p['title'], phase=p['phase']) for p in bridge.store.list() if p.get('mozhou_book', {}).get('key') == key and p['id'] != pid])
    raise ValueError('墨舟集成操作无效。')


def link_book_project(app,project_id,book):
    # Workbench uses this adapter without a second model or a second settings file.
    class BookScope:
        def __init__(self):
            self.store=app.store
            self.data_root=app.root
            self._configured_app=app
    return operate(BookScope(),action='link',project_id=project_id,**book)
