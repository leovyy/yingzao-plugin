"""Local Codex image tool observations. Never dispatch a model from a hook."""
import base64
import hashlib
import io
import json
import os
import re
import tempfile
import time
from contextlib import closing
from pathlib import Path

from agent_request import clean, connection
from production_store import ProductionStore


IMAGE_TOOLS = {'imagegen', 'image_gen', 'image_gen.imagegen', 'image_gen__imagegen'}
MAX_IMAGE = 40 * 1024 * 1024


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def result_object(event):
    result = event.get('tool_response')
    if not isinstance(result, dict) or result.get('isError'):
        return {}
    if result.get('structuredContent'):
        return result['structuredContent']
    for item in result.get('content', []):
        if isinstance(item, dict) and item.get('type') == 'text':
            try:
                return json.loads(item['text'])
            except (KeyError, ValueError):
                pass
    return result


def image_bytes(result):
    """Only consume inline output from the original call. Never follow a URL."""
    if isinstance(result, dict):
        url = result.get('image_url')
        if isinstance(url, str):
            match = re.fullmatch(r'data:image/(?:png|jpeg|webp|gif);base64,(.+)', url, re.S)
            if match and len(match[1]) <= (MAX_IMAGE + 2) // 3 * 4:
                return base64.b64decode(match[1], validate=True)
        if result.get('type') == 'image' and isinstance(result.get('data'), str):
            return image_bytes({'image_url': 'data:' + str(result.get('mimeType')) + ';base64,' + result['data']})
        result = result.get('content', result.get('output', result.get('body')))
    if isinstance(result, list):
        for item in result:
            data = image_bytes(item)
            if data:
                return data
    return None


def saved_bytes(event):
    """Accept an exact saved-path receipt only inside this call's generated image directory."""
    result = event.get('tool_response')
    if isinstance(result, dict):
        hint = result.get('output_hint', '')
        path = result.get('saved_path')
    else:
        hint, path = result if isinstance(result, str) else '', None
    if not path:
        match = re.search(r'(?im)Saved as (.+?\.(?:png|jpg|jpeg|webp|gif)) by default\b', hint)
        if not match:
            return None
        path = match[1]
    session = event.get('session_id', '')
    if not re.fullmatch(r'[\w-]+', session):
        return None
    codex = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    folders = [codex / 'generated_images' / session]
    if event.get('cwd'):
        folders.append(Path(event['cwd']) / 'generated_images')
    file = Path(path)
    if (file.is_absolute() and not file.is_symlink() and file.resolve().parent in folders
            and file.is_file() and file.stat().st_size <= MAX_IMAGE):
        return file.read_bytes()
    return None


def _save(store, pid, data):
    from PIL import Image
    from external_steps import _stage
    if len(data) > MAX_IMAGE:
        raise ValueError('宿主原图超过40MiB。')
    with Image.open(io.BytesIO(data)) as image:
        extension = {'PNG': 'png', 'JPEG': 'jpg', 'WEBP': 'webp', 'GIF': 'gif'}[image.format]
        image.verify()
    with tempfile.NamedTemporaryFile(suffix='.' + extension, delete=False) as temporary:
        path = Path(temporary.name)
    try:
        path.write_bytes(data)
        return _stage(store, pid, [dict(path=str(path), sha256=hashlib.sha256(data).hexdigest(), format=extension)])[0]
    finally:
        path.unlink(missing_ok=True)


def _show(root, store, pid):
    from plugin_runtime import open_ui
    if os.environ.get('YINGZAO_EMBEDDED_HOST') == 'mozhou':
        return
    endpoint = open_ui(root, browser=False)
    if pid in endpoint.get('visible_projects', []):
        return
    from api_plugin import open_image_project
    open_image_project(store, pid, endpoint['url'] + 'workbench.html?project=' + pid)


def archive_return(bridge, project_id, step_id, claim_token, request_id, offset, data, final, source_returned_at=None):
    """Receive bounded chunks through the existing 2 MiB MCP transport."""
    from runtime_identity import VERSION
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 160 or type(final) is not bool:
        raise ValueError('宿主原图回执编号或结束标志无效。')
    if type(offset) is not int or offset < 0 or offset % 4 or not isinstance(data, str) or not 0 < len(data) <= 512*1024:
        raise ValueError('原图分块无效。')
    block = base64.b64decode(data, validate=True)
    position = offset // 4 * 3
    if position + len(block) > MAX_IMAGE or not final and len(block) % 3:
        raise ValueError('原图超出限制或分块未对齐。')
    store = bridge.store
    folder = store.directory(project_id) / 'external' / 'incoming'
    spool = folder / digest([step_id, claim_token, request_id])
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        record = db.execute('SELECT document FROM projects WHERE id=?', (project_id,)).fetchone()
        doc = json.loads(record[0]) if record else {}
        step = doc.get('external_steps', {}).get(step_id) or {}
        prompt = step.get('prompt_execution', {})
        if (not claim_token or step.get('claim_token') != claim_token or prompt.get('target_tool') not in IMAGE_TOOLS
                or step.get('input_revision') != doc.get('input_revision') or step.get('status') not in ('running','returned')):
            raise ValueError('原图与已领取的宿主生图工序不匹配。')
        if step['status'] == 'returned':
            if step.get('tool_receipt', {}).get('request_id') != request_id:
                raise ValueError('工序已绑定另一调用回执。')
            archived = Path(step['files'][0]['file'])
            with archived.open('rb') as stream:
                stream.seek(position)
                if stream.read(len(block)) != block or final and stream.read(1):
                    raise ValueError('原图分块重放内容不一致。')
            return dict(status='returned', candidate_id=step['candidate_id'])
        db.execute('CREATE TABLE IF NOT EXISTS host_image_returns(project TEXT,step TEXT,claim TEXT,request TEXT,PRIMARY KEY(project,step,claim))')
        binding = (project_id, step_id, digest(claim_token))
        db.execute('INSERT OR IGNORE INTO host_image_returns VALUES(?,?,?,?)', (*binding, request_id))
        if db.execute('SELECT request FROM host_image_returns WHERE project=? AND step=? AND claim=?', binding).fetchone()[0] != request_id:
            raise ValueError('该工序已开始接收另一份回执。')
        folder.mkdir(parents=True, exist_ok=True)
        with spool.open('r+b' if spool.exists() else 'w+b') as stream:
            end = stream.seek(0, 2)
            if position > end:
                raise ValueError('原图分块缺失。')
            stream.seek(position)
            prior = stream.read(len(block))
            if not block.startswith(prior):
                raise ValueError('原图分块重放内容不一致。')
            stream.write(block[len(prior):])
            if final and end > position + len(block):
                raise ValueError('原图结束位置不一致。')
            if final:
                stream.seek(0)
                original = stream.read()
    if not final:
        return dict(status='receiving')
    artifact = _save(store, project_id, original)
    adapter = Path(__file__).with_name('workflow_guides') / 'image' / 'host-image-batch.js'
    receipt = dict(application=prompt['target_tool'], request_id=request_id, operation_id=step_id,
        version=VERSION, implementation_sha256=hashlib.sha256(adapter.read_bytes()).hexdigest(),
        implementation_scope='yingzao_host_adapter', prompt_sha256=prompt['prompt_sha256'], tool_arguments=prompt['tool_arguments'])
    if type(source_returned_at) in (int,float) and step['created_at'] <= source_returned_at <= time.time()+2:
        receipt['host_tool_returned_at'] = source_returned_at
    result = bridge.plugin_external_step(project_id, 'submit', step_id, claim_token=claim_token,
        files=[dict(path=artifact['file'], sha256=artifact['sha256'], format=artifact['format'])], tool_receipt=receipt)
    spool.unlink(missing_ok=True)
    return dict(status=result['status'], candidate_id=result['candidate_id'])


def observe(root, event):
    name = event.get('hook_event_name')
    tool = event.get('tool_name')
    args = event.get('tool_input') or {}
    scope_fields = [event.get('session_id'), event.get('turn_id'), event.get('agent_id') or 'main']
    if not all(isinstance(value, str) and value for value in scope_fields):
        return
    scope = digest(scope_fields)
    # A mention only arms this turn. Actual image dispatch is required to make a project.
    if name == 'UserPromptSubmit':
        prompt = event.get('prompt', '')
        if (re.search(r'(?:不(?:要|需|再)?|别|禁(?:止)?)\s*(?:使?用|启用|让|通过)?\s*映造', prompt)
                or not re.search(r'(?:用|让|通过|请|启用)\s*映造|\[\$?映造\]|@映造|^\s*映造\s*(?:生图|画|生成|制作)', prompt)):
            return
        key, pid = 'intent', ''
    elif (name == 'PostToolUse' and tool == 'mcp__yingzao_api__plugin_workflow'
          and args.get('action','prepare') == 'prepare' and result_object(event).get('id')):
        pid = args.get('project_id') or ''
        key = 'project:' + pid if pid else 'intent'
    elif name == 'PostToolUse' and tool in ('mcp__yingzao_api__plugin_create', 'mcp__yingzao_api__plugin_external_step'):
        result = result_object(event)
        pid = result.get('project_id')
        if not pid or tool.endswith('external_step') and args.get('action') != 'prompt':
            return
        prepared = result.get('prompt_execution', {})
        key = digest(prepared['tool_arguments']) if prepared.get('target_tool') in IMAGE_TOOLS else 'project:' + pid
    elif name in ('PreToolUse', 'PostToolUse') and tool in IMAGE_TOOLS:
        key = None
    else:
        return
    with closing(connection(root)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS image_hook_scope(scope TEXT, binding TEXT, pid TEXT, PRIMARY KEY(scope,binding,pid))')
        if key is not None:
            db.execute('INSERT OR IGNORE INTO image_hook_scope VALUES(?,?,?)', (scope, key, pid))
            return
        call = event.get('tool_use_id')
        if not isinstance(call, str) or not call or not isinstance(args, dict):
            return
        call_key = digest([scope, call])
        query = 'SELECT pid FROM image_hook_scope WHERE scope=? AND binding=?'
        original = db.execute(query, (scope, 'call:' + call_key)).fetchone()
        if original:
            pid = original[0]
            if name == 'PreToolUse':
                return dict(hookSpecificOutput=dict(hookEventName=name, permissionDecision='deny',
                    permissionDecisionReason='此宿主调用编号已登记，请核对原图回执。'))
        else:
            bindings = db.execute('SELECT binding,pid FROM image_hook_scope WHERE scope=?', (scope,)).fetchall()
            exact = {p for binding,p in bindings if binding == digest(args)}
            choices = exact or {p for binding,p in bindings if p and not binding.startswith('call:')}
            if len(choices) > 1:
                raise ValueError('本次生图匹配多个任务，需要原工序的准确参数。')
            if not choices and ('intent','') not in bindings:
                return
            pid = next(iter(choices), scope[:32])
            store = ProductionStore(root)
            if choices:
                # Its adapter already owns the slot, timeline and original return.
                rows = store.get(pid).get('external_steps', {}).values()
                if any(step.get('prompt_execution', {}).get('tool_arguments') == args and
                       any(entry['event'].get('reservation_id') for entry in step.get('events', [])) for step in rows):
                    return
            if not choices:
                with store.connect() as projects:
                    exists = projects.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone()
                if not exists:
                    prompt = clean(args.get('prompt') or '宿主生图')
                    store.create(prompt[:12000], prompt[:64], project_id=pid)
                store.change(pid, lambda doc: doc.setdefault('api_plugin', dict(
                    route='host_session', kind='image', request_id=scope, accepted_at=time.time())))
            db.execute('INSERT INTO image_hook_scope VALUES(?,?,?)', (scope, 'call:' + call_key, pid))

    store = ProductionStore(root)
    def start(doc):
        if doc.get('deleted_at') or not doc.get('api_plugin'):
            raise ValueError('生图回执的任务不可用。')
        calls = doc.setdefault('host_image_calls', {})
        matched = [step for step in doc.get('external_steps', {}).values()
                   if step.get('input_revision') == doc['input_revision'] and step.get('status') in ('claimed','running')
                   and step.get('prompt_execution', {}).get('tool_arguments') == args]
        target = matched[0].get('target_profile', {}) if len(matched) == 1 else {}
        calls.setdefault(call_key, dict(id=call_key, revision=doc['input_revision'], status='running',
            started=time.time(), arguments_sha256=digest(args), deliverable_id=target.get('deliverable_id'),
            source_step_id=matched[0]['id'] if len(matched) == 1 else None))
        if calls[call_key]['arguments_sha256'] != digest(args):
            raise ValueError('相同调用编号的参数已变化。')
    doc = store.change(pid, start)
    row = doc['host_image_calls'][call_key]
    if name == 'PreToolUse':
        if row['status'] == 'running':
            _show(root, store, pid)
        return
    result = event.get('tool_response')
    failed = isinstance(result, dict) and (result.get('isError') or result.get('success') is False)
    try:
        data = None if failed else image_bytes(result) or saved_bytes(event)
        artifact = _save(store, pid, data) if data else None
    except (ValueError, OSError, KeyError):
        artifact = None
    def finish(doc):
        row = doc['host_image_calls'][call_key]
        if row.get('artifact'):
            if artifact and artifact != row['artifact']:
                raise ValueError('相同调用编号已绑定另一张原图。')
            return
        row.update(ended=time.time(), status='returned' if artifact else 'failed' if failed else 'needs_reconciliation')
        if artifact:
            row['artifact'] = artifact
    store.change(pid, finish)
    if not original:
        _show(root, store, pid)


def present(app, project, state):
    for row in sorted(project.get('host_image_calls', {}).values(), key=lambda item: item['started'], reverse=True):
        status = row['status']
        current = row['revision'] == project['input_revision']
        if status == 'running' and time.time() > row['started'] + 7200:
            status = 'needs_reconciliation'
        artifact = row.get('artifact')
        if current:
            events = [dict(event=dict(phase='executing', observed_at=row['started'], message='宿主已接到生图调用，等待原图返回。'))]
            if status != 'running':
                phase, message = {'returned': ('preview_saved', '原图已自动保存。'), 'failed': ('failed', '宿主报告生图失败。'),
                                  'needs_reconciliation': ('waiting', '等待原调用的可读取图片回执。')}[status]
                events.append(dict(event=dict(phase=phase, observed_at=row.get('ended', row['started']), message=message)))
            state['external_process'].append(dict(id=row['id'], host_image=True, status=status, events=events,
                created_at=row['started'], lease_until=row['started'] + 7200, prompt_prepared=True, files_count=int(bool(artifact))))
        if artifact:
            path = Path(artifact['file'])
            if path.is_file() and path.resolve().is_relative_to(app.store.directory(project['id']).resolve()):
                file_id = app.register_file(path, expected_sha256=artifact['sha256'])
                state['models'].append(dict(id=row['id'], candidate_id=row['id'], deliverable_id=row.get('deliverable_id'),
                    source_step_id=row.get('source_step_id'), kind='external_preview', name='宿主生图 · 原始返回',
                    input_current=current, preview_file=file_id, master_file=file_id, returned_at=row['ended'], accepted=False))
