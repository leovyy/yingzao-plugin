"""Truthful generation status presentation. Tk is updated only by the UI poller."""
import math
import time
from pathlib import Path
from urllib.parse import urlsplit
import tkinter as tk
from tkinter import ttk

ACTIVE = frozenset(('queued', 'running', 'started', 'cancelling'))

def follow_target(view):
    if not view.get('active'):return None
    return {'research':'research','brief':'brief','expanding':'brief','generating':'image','editing':'image','image':'image','saving':'image','reviewing':'image'}.get(view.get('stage'))
STAGES = {'queued': '等待执行', 'preparing': '准备画面', 'research': '查找资料',
          'brief': '整理提示词', 'expanding': '整理提示词', 'generating': '生成图片',
          'editing': '修改图片', 'image': '生成图片', 'saving': '保存图片',
          'reviewing': '检查图片', 'completed': '图片已保存', 'stopped': '已停止后续步骤',
          'cancelled': '已停止后续步骤', 'failed': '本轮未完成',
          'uncertain': '结果需要核查', 'needs_resume': '等待手动恢复'}
COLOURS = {'paper': '#ffffff', 'ink': '#253553', 'hint': '#65738b',
           'purple': '#755b92', 'lavender': '#efe9f6', 'line': '#e9e3f0',
           'mint': '#e7f4ef', 'green': '#316e5c', 'amber': '#8b5b35'}


def _plain(value, limit=300):
    return ' '.join(str(value or '').split())[:limit]


def _timestamp(value, fallback):
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else fallback


def duration(seconds):
    seconds = max(0, int(seconds))
    return str(seconds) + ' 秒' if seconds < 60 else str(seconds // 60) + ' 分 ' + str(seconds % 60) + ' 秒'


def progress_snapshot(task, queue_row=None, now=None):
    """Build finite user-facing facts; no inferred percentage or model thoughts."""
    if not task:
        return {'visible': False, 'active': False}
    now = time.time() if now is None else now
    queue_row = queue_row or {}
    status = queue_row.get('status', task.get('status', 'planned'))
    timeline = [row for row in task.get('timeline', []) if isinstance(row, dict)]
    last = timeline[-1] if timeline else {}
    stage = queue_row.get('stage') or last.get('stage') or status
    active = status in ACTIVE
    # A terminal queue status takes priority over its last in-flight stage.
    if status in ('failed', 'uncertain', 'needs_resume', 'cancelled', 'stopped'):
        stage = status
    artifacts = task.get('artifacts', [])
    visible = active or (not artifacts and status in ('failed', 'uncertain', 'needs_resume', 'cancelled', 'stopped'))
    round_start = max((i for i,row in enumerate(timeline) if row.get('stage')=='preparing'), default=0)
    round_timeline = timeline[round_start:]
    start = _timestamp(round_timeline[0].get('time'), now) if round_timeline else _timestamp(task.get('created_at'), now)
    end = now if active else _timestamp(last.get('time'), now)
    stage_start = _timestamp(last.get('time'), start)
    spec = task.get('spec', {})
    revision = task.get('revision_request') or {}
    review = revision.get('auto_review', spec.get('auto_review', False))
    is_revision=bool(task.get('revision_count',0) or revision)
    search_enabled=spec.get('allow_search', False) and (spec.get('search_policy','once')=='each_round' or not task.get('research_runs'))
    steps = [('preparing', '准备', True), ('research', '资料', search_enabled),
             ('brief', '整理', spec.get('expand_prompt', False) and not is_revision), ('generating', '出图', True),
             ('saving', '保存', True), ('reviewing', '检查', review)]
    seen = {row.get('stage') for row in round_timeline}
    current = {'editing': 'generating', 'image': 'generating', 'expanding': 'brief'}.get(stage, stage)
    chips = []
    for key, label, enabled in steps:
        state = 'current' if key == current and active else 'done' if key in seen else 'pending' if enabled else 'off'
        chips.append((label, state))
    if status == 'cancelling':
        hint = '已请求停止后续步骤；服务端已提交的请求可能继续并计费。'
    elif stage == 'research':
        hint = '正在查询你填写的公开资料；返回后会显示来源摘要。'
    elif stage in ('generating', 'editing', 'image'):
        hint = '图片请求处理中；接口若未返回中间图，此处会等待最终成图。'
    elif stage == 'reviewing':
        hint = '成图已保存，正在对照要求检查；检查结论仍需你确认。'
    elif status == 'queued':
        hint = '任务已排队，尚未执行。可以继续编辑下一条描述。'
    elif stage == 'uncertain':
        hint = '请先核对服务商记录和本地图片，再决定是否重新提交。'
    elif stage == 'needs_resume':
        hint = '任务不会自动重发，可在队列中确认恢复。'
    elif not active:
        hint = '没有自动重试；可查看任务队列或导出记录了解详情。'
    else:
        hint = '进度按实际步骤更新，不估算服务端完成百分比。'
    history = []
    for row in round_timeline[-5:]:
        stamp = _timestamp(row.get('time'), start)
        history.append(('+' + duration(stamp - start), _plain(row.get('message') or STAGES.get(row.get('stage'), row.get('stage')), 110)))
    research = ''
    for run in reversed(task.get('research_runs', [])):
        if not isinstance(run, dict) or run.get('status') != 'returned':
            continue
        facts = _plain(run.get('facts'), 250)
        hosts = []
        for ref in run.get('references', []):
            if not isinstance(ref, dict):
                continue
            try:
                parsed = urlsplit(ref.get('url', ''))
                host = parsed.hostname if parsed.scheme in ('http', 'https') else None
                if host and host not in hosts:
                    hosts.append(host)
            except (ValueError, TypeError):
                continue
        research = '资料已返回' + (' · ' + ' / '.join(hosts[:3]) if hosts else '')
        if facts:
            research += '\n' + facts
        break
    message = _plain(queue_row.get('message') or last.get('message'), 260)
    return {'visible': visible, 'active': active, 'task_id': task.get('id', ''), 'status': status,
            'stage': stage, 'stage_label': STAGES.get(stage, '处理中'), 'message': message,
            'prompt': _plain(spec.get('prompt'), 90), 'elapsed': duration(end - start),
            'stage_elapsed': duration(end - stage_start), 'steps': chips, 'history': history,
            'hint': hint, 'research': research,
            'round_label': '已保存 ' + str(len(artifacts)) + ' 个版本' if artifacts else '首张图片生成中' if active and status != 'queued' else '等待首张图片'}


def live_preview_path(task, task_directory):
    """Only accept task-owned previews, never a remote URL or arbitrary path."""
    preview = task.get('live_preview')
    if not isinstance(preview, dict) or not isinstance(preview.get('path'), str):
        return None
    if '://' in preview['path']:
        return None
    root = Path(task_directory).resolve()
    candidate = Path(preview['path'])
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        candidate = candidate.resolve()
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    return candidate if candidate.suffix.lower() == '.png' else None


class GenerationProgressPanel(tk.Frame):
    """A spacious live studio or compact strip above an existing result."""
    def __init__(self, parent, *, compact=False, on_queue=None, on_stop=None, on_details=None):
        super().__init__(parent, bg=COLOURS['paper'], highlightbackground=COLOURS['line'], highlightthickness=1, padx=16, pady=12 if compact else 20)
        self.compact = compact
        self.last_view = None
        self.preview_key = None
        self.preview_image = None
        top = tk.Frame(self, bg=COLOURS['paper']); top.pack(fill='x')
        self.clock = tk.Label(top, bg=COLOURS['paper'], fg=COLOURS['hint'], font=('Microsoft YaHei UI', 9)); self.clock.pack(side='right')
        self.heading = tk.Label(top, text='正在创作', bg=COLOURS['paper'], fg=COLOURS['purple'], font=('Microsoft YaHei UI', 11 if compact else 16, 'bold')); self.heading.pack(side='left')
        self.prompt = tk.Label(self, anchor='w', bg=COLOURS['paper'], fg=COLOURS['ink'], justify='left', font=('Microsoft YaHei UI', 10)); self.prompt.pack(fill='x', pady=(6, 8))
        self.chips = tk.Frame(self, bg=COLOURS['paper']); self.chips.pack(fill='x', pady=(0, 7))
        self.step_labels = []
        for _ in range(6):
            label = tk.Label(self.chips, padx=6, pady=3, font=('Microsoft YaHei UI', 9)); label.pack(side='left', padx=(0, 4)); self.step_labels.append(label)
        if compact:
            self.prompt.pack_forget();self.chips.pack_forget()
        self.hint = tk.Label(self, anchor='w', bg=COLOURS['paper'], fg=COLOURS['hint'], justify='left', font=('Microsoft YaHei UI', 9)); self.hint.pack(fill='x')
        self.activity=ttk.Progressbar(self,mode='indeterminate');self.activity.pack(fill='x',pady=(8,0));self.spinning=False;self.activity_timer=None
        if not compact:
            self.preview = tk.Label(self, bg=COLOURS['paper'], fg=COLOURS['hint'], font=('Microsoft YaHei UI', 9))
            self.events = tk.Label(self, anchor='nw', bg=COLOURS['paper'], fg=COLOURS['ink'], justify='left', font=('Microsoft YaHei UI', 9)); self.events.pack(fill='x', pady=(14, 5))
            self.research = tk.Label(self, anchor='w', bg=COLOURS['mint'], fg=COLOURS['green'], justify='left', padx=10, pady=8, font=('Microsoft YaHei UI', 9))
        actions = tk.Frame(self, bg=COLOURS['paper']); actions.pack(side='bottom',fill='x',pady=(9,0),before=top)
        if on_details:
            ttk.Button(actions, text='查看过程', command=on_details).pack(side='left')
        if on_queue:
            ttk.Button(actions, text='查看任务队列', command=on_queue).pack(side='left', padx=(0, 6))
        self.stop_button = ttk.Button(actions, text='停止后续步骤', command=on_stop) if on_stop else None
        if self.stop_button:self.stop_button.pack(side='right')
        self.bind('<Configure>', self._resize)

    def destroy(self):
        # ttk's Tcl autoincrement timer must stop before its interpreter closes.
        self.stop_activity()
        super().destroy()

    def stop_activity(self):
        self.spinning=False
        if self.activity_timer:
            try:self._root().after_cancel(self.activity_timer)
            except tk.TclError:pass
        self.activity_timer=None

    def animate_activity(self):
        self.activity_timer=None
        if not self.spinning:return
        self.activity.step(3)
        # Root-owned Python callback instead of a Tcl list timer. Both normal
        # window disposal and a root-wide timer cancellation can clean it up.
        self.activity_timer=self._root().after(45,self.animate_activity)

    def _resize(self, event=None):
        width = max(120, self.winfo_width() - 36)
        for label in (self.prompt, self.hint, getattr(self, 'events', None), getattr(self, 'research', None)):
            if label is not None:label.configure(wraplength=width)
        if not self.compact and self.last_view:
            self._fit_details()

    def _fit_details(self):
        if self.compact or not self.last_view:return
        height=self.winfo_height();has_preview=bool(self.preview_image)
        history=self.last_view.get('history',[])
        if has_preview and height<520:
            self.events.pack_forget();self.research.pack_forget()
            self.prompt.pack_forget()
        else:
            if not self.prompt.winfo_manager():self.prompt.pack(fill='x',pady=(6,8),before=self.chips)
            if not self.events.winfo_manager():self.events.pack(fill='x',pady=(14,5))
            count=2 if height<380 else 4
            self.events.configure(text='\n'.join(stamp+'  '+message for stamp,message in history[-count:]) or '任务等待执行，开始后将显示真实步骤。')
            if self.last_view.get('research') and height>=380:
                self.research.configure(text=self.last_view['research'] if height>=520 else self.last_view['research'].split('\n')[0])
                if not self.research.winfo_manager():self.research.pack(fill='x',pady=(6,0))
            else:self.research.pack_forget()

    def update_view(self, view):
        if view.get('active') and not self.spinning:self.spinning=True;self.animate_activity()
        elif not view.get('active') and self.spinning:self.stop_activity()
        if view == self.last_view:return
        self.last_view = view
        title = view.get('stage_label', '处理中')
        self.heading.configure(text=title)
        self.clock.configure(text='当前步骤 ' + view.get('stage_elapsed', '0 秒') + ' · 本轮 ' + view.get('elapsed', '0 秒'))
        self.prompt.configure(text=view.get('prompt', ''))
        for label, (text, state) in zip(self.step_labels, view.get('steps', [])):
            colours = (COLOURS['purple'], COLOURS['lavender']) if state == 'current' else (COLOURS['green'], COLOURS['mint']) if state == 'done' else (COLOURS['hint'], '#f4f4f6')
            label.configure(text=('● ' if state == 'current' else '✓ ' if state == 'done' else '') + text + (' · 跳过' if state == 'off' else ''), fg=colours[0], bg=colours[1])
        self.hint.configure(text=view.get('hint', ''))
        if not self.compact:
            self._fit_details()
        if self.stop_button:self.stop_button.configure(state='normal' if view.get('active') and view.get('status') != 'cancelling' else 'disabled')

    def show_preview(self, path):
        if self.compact:return
        try:
            key = (str(path), path.stat().st_mtime_ns) if path else None
            if key == self.preview_key:return
            self.preview_key = key; self.preview_image = None
            if path:
                from workbench import thumbnail
                self.preview_image = thumbnail(path, maximum=200)
            if self.preview_image:
                self.preview.configure(image=self.preview_image, text='中间预览 · 尚未完成', compound='top')
                self.preview.pack(pady=7)
            else:self.preview.pack_forget()
            self._fit_details()
        except (OSError, ValueError, tk.TclError):
            self.preview.pack_forget()
