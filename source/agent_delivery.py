"""Durable delivery of workbench requests to one explicitly bound Codex chat."""
import json
import re
import subprocess
import time

from workbench_requests import database


KINDS = ('design', 'image_handoff')


def binding(root):
    from execution_policy import BOUND_CHAT_DELIVERY_ENABLED
    if not BOUND_CHAT_DELIVERY_ENABLED:return {}
    path = root / 'codex-delivery.json'
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def configure(root, target):
    from execution_policy import require_chat_delivery
    require_chat_delivery()
    from open_source_jobs import write
    if not isinstance(target, str):
        raise ValueError('请填写 Codex 聊天链接或聊天 ID。')
    target = target.strip().removeprefix('codex://threads/')
    if target and not re.fullmatch(r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}', target):
        raise ValueError('请填写本机 Codex 聊天的完整链接或 UUID。')
    value = {'thread_id': target.lower()} if target else {}
    write(root / 'codex-delivery.json', value)
    return value


def design_context(project):
    return dict(project_title=project['title'], requirement=project['requirement'],
                style=project['style'], input_revision=project['input_revision'],
                style_revision=project.get('style_revision', 0),
                references=[dict(role=ref['role'], sha256=ref['sha256']) for ref in design_references(project)])


def design_references(project):
    refs = list(project['attachments'])
    initial = project.get('design_input') or {}
    if initial.get('stage') == 'initial':
        candidate = next((ref for ref in project['design_inputs'] if ref['id'] == initial['candidate_id']), None)
        if candidate is None:
            raise ValueError('已选设计初稿无法核对。')
        refs.insert(0, dict(candidate, role='target'))
    return refs


def message(row, project):
    inputs = row['inputs']
    if row['kind'] == 'image_handoff':
        brief, prompt, refs = inputs['original'], inputs['prompt'], inputs['references']
        context = f"上下文 SHA-256 {row['context_sha256']}，项目版本 {row['input_revision']}，画布 {inputs['size']}"
        execute = '核对上下文和参考图。先用 workbench 的 begin_image_handoff 登记，再按最终提示词生图一次。用 complete_workbench_request 回传原始 PNG。'
    else:
        saved = inputs.get('project_context')
        context_value = design_context(project)
        if (saved and saved != context_value) or (not saved and project['updated_at'] > row['created_at']):
            raise ValueError('项目上下文已变化。')
        brief, prompt, refs = context_value['requirement'], '', context_value['references']
        context = f"项目版本 {context_value['input_revision']}，风格 {context_value['style'] or '沿用项目'}"
        execute = '按领取结果中的项目和设置开始，沿用原项目和已有执行。依次处理文字提示词优化和生图，提交实际结果及请求回执。'

    def excerpt(value):
        return value if len(value) <= 2200 else value[:2200] + '\n…完整文本见 MCP 领取结果。'

    references = '\n'.join(f"{i}. {ref['role']} · SHA-256 {ref['sha256']}" for i, ref in enumerate(refs[:8], 1))
    if len(refs) > 8:
        references += f'\n其余 {len(refs)-8} 张见原项目。'
    text = (f"丫丫发来映造制作需求「{project['title']}」\n"
            f"请先通过映造 MCP 连接并声明实际可用的文字、看图和生图工具。然后用 next_workbench_request 按以下编号领取。\n"
            f"request_id={row['id']}\nproject_id={row['project_id']}\n{context}\n"
            f"请以领取结果和原项目保存的资料为准。若无法领取，停下来核对原请求。{execute}\n\n"
            f"原始需求\n{excerpt(brief)}\n\n参考图\n{references or '无'}")
    if prompt:
        text += '\n\n最终绘图提示词\n' + excerpt(prompt)
    return text


def deliver_next(app):
    """Reserve once before contacting Codex. Uncertain sends never replay automatically."""
    from connected_text_model import executable
    from image_handoff import validate_binding
    target = binding(app.root).get('thread_id')
    if not target:
        return False
    with database(app.root) as db, db:
        db.execute('BEGIN IMMEDIATE')
        match = db.execute(
            "SELECT document FROM host_requests WHERE status='pending' "
            "AND json_extract(document,'$.kind') IN (?,?) "
            "AND json_type(document,'$.delivery') IS NULL ORDER BY updated LIMIT 1", KINDS).fetchone()
        if not match:
            return False
        row = json.loads(match[0])
        delivery = row['delivery'] = dict(status='sending', started_at=time.time())
        db.execute('UPDATE host_requests SET document=? WHERE id=?', (json.dumps(row, ensure_ascii=False), row['id']))
    try:
        project = app.store.get(row['project_id'])
        if row['kind'] == 'image_handoff':
            validate_binding(app.store, row)
        prompt = message(row, project)
    except (OSError, ValueError, KeyError):
        delivery.update(status='blocked', message='原项目或参考已变化，请核对原请求。')
    else:
        tool = executable()
        if not tool:
            delivery.update(status='blocked', message='未找到 Codex 程序，原任务已保留。')
        else:
            command = [tool, 'queue', '--thread', target, '--resume', '--message', prompt]
            try:
                result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                output = (result.stderr + result.stdout).decode('utf-8', 'replace').lower()
                warning = 'resume' in output or 'daemon' in output or 'app-server-control' in output
                if result.returncode:
                    delivery.update(status='uncertain', message='Codex 未确认接收，请核对原聊天；未自动重发。')
                elif warning:
                    delivery.update(status='queued', message='Codex 已接受排队，未确认后台唤醒。')
                else:
                    delivery.update(status='queued', message='已送入绑定的 Codex 聊天队列。')
            except subprocess.TimeoutExpired:
                delivery.update(status='uncertain', message='Codex 未及时确认，请核对原聊天；未自动重发。')
            except OSError:
                delivery.update(status='blocked', message='未能启动 Codex 程序，原任务已保留。')
    delivery['finished_at'] = time.time()
    with database(app.root) as db, db:
        db.execute("UPDATE host_requests SET document=json_set(document,'$.delivery',json(?)) WHERE id=?",
                   (json.dumps(delivery, ensure_ascii=False), row['id']))
    return True


def status(row):
    delivery = row.get('delivery') or {}
    state = delivery.get('status')
    if state == 'sending':
        if time.time() - delivery['started_at'] > 45:
            return '发送结果待核对', '请核对原 Codex 聊天，避免重复发送。'
        return '丫丫正在发送给 Codex', '等待 Codex 确认排队。'
    if state:
        return ('已发送 · 等待 Agent 领取' if state == 'queued' else '发送需核对'), delivery['message']
    return '等待 Agent 领取', '宿主领取后继续处理'
