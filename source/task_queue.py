"""Persistent concurrent task queue. Restart never replays submitted work."""
from collections import deque
import copy
import json
from pathlib import Path
import threading
import time
from robot import RobotError, _ROOT_LOCKS, _REGISTRY_LOCK, _QUEUED_TASKS, interrupted_status


class TaskQueue:
    def __init__(self, root, on_event=None, *, max_workers=4):
        if type(max_workers) is not int or not 1<=max_workers<=64:raise ValueError('并发任务数须为1～64。')
        self.max_workers=max_workers
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.on_event = on_event
        self.path = self.root / 'queue-state.json'
        self._condition = threading.Condition(threading.RLock())
        self._persistence_lock = threading.Lock()
        self._revision = 0
        self._persisted_revision = -1
        self._pending = deque()
        self._records = {}
        self._jobs = {}
        self._previews = {}  # Volatile image metadata, never queue/task persistence.
        self._closed = False
        with _REGISTRY_LOCK:
            self._task_lock = _ROOT_LOCKS.setdefault(str(self.root.resolve()),threading.RLock())
        self._recover()
        self._workers=[threading.Thread(target=self._work,name='Yingzao-generation'+('' if i==0 else '-'+str(i+1)),daemon=True) for i in range(max_workers)]
        self._worker=self._workers[0]  # Compatibility for lifecycle callers.
        for worker in self._workers:worker.start()

    def _recover(self):
        if not self.path.exists():
            return
        try:
            if self.path.is_symlink():
                raise ValueError()
            rows = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(rows, list):
                raise ValueError()
            for row in rows:
                if not isinstance(row, dict):
                    continue
                tid = row.get('task_id', '')
                if len(tid) != 32 or any(c not in '0123456789abcdef' for c in tid):
                    continue
                task_path = self.root / tid / 'task.json'
                if not task_path.exists():
                    continue
                task = json.loads(task_path.read_text(encoding='utf-8'))
                if (row.get('status')=='uncertain' and task.get('status') in ('uncertain','needs_resume')
                        and interrupted_status(task)=='needs_resume'):
                    # A prior release may already have marked the observed
                    # preparing-only deadlock as uncertain. Reconcile both
                    # files, but only with the same conservative format proof.
                    row.update(status='needs_resume',stage='interrupted',message='上次仅完成准备，尚无请求记录；请确认后恢复排队。')
                    if task.get('status')!='needs_resume':
                        task['status']='needs_resume';self._write_task(task_path,task)
                elif row.get('status') in ('queued','running','cancelling'):
                    if task.get('status') in ('running','uncertain'):
                        recovered = interrupted_status(task)
                        row.update(status=recovered, stage='interrupted', message='上次仅完成准备，尚无请求记录；请确认后恢复排队。' if recovered=='needs_resume' else '上次执行已中断，结果未知；不会自动重新提交。')
                        if task.get('status') != recovered:
                            task['status'] = recovered
                            self._write_task(task_path, task)
                    elif task.get('status') in ('planned','queued','needs_resume'):
                        row.update(status='needs_resume', stage='interrupted', message='上次尚未执行，请确认后恢复排队。')
                        task['status'] = 'needs_resume'
                        self._write_task(task_path, task)
                    else:
                        row.update(status=task.get('status','failed'),stage='completed',message='已按任务记录恢复，不会重复执行。')
                self._records[tid] = row
            self._save()
        except (OSError, ValueError, TypeError, KeyError):
            # Leave damaged metadata available for diagnosis; task.json remains authoritative.
            self._records = {}

    @staticmethod
    def _write_task(path, value):
        temporary = path.with_suffix('.queue.tmp')
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(path)

    def _capture_locked(self):
        # Rows contain primitive values and an error mapping that is replaced,
        # never mutated. Capture shallow independent rows under the short state
        # lock; recursive copying/JSON encoding must happen after releasing it.
        self._revision += 1
        # Bound completed history only. Never discard queued, interrupted or
        # unknown tasks merely because a large batch contains >2000 entries.
        terminal={'awaiting_review','accepted','completed','failed','cancelled'}
        recent={row['task_id'] for row in [r for r in self._records.values() if r.get('status') in terminal][-2000:]}
        return self._revision, [dict(row) for row in self._records.values() if row.get('status') not in terminal or row['task_id'] in recent]

    def _save(self, snapshot=None):
        # No Robot/config/credential object is serialized in queue records.
        # GC may run during JSON allocation. Never do it while the UI's queue
        # state lock is held: a Tk finalizer can need the main event loop.
        if snapshot is None:
            with self._condition:snapshot=self._capture_locked()
        revision, rows = snapshot
        encoded = json.dumps(rows, ensure_ascii=False, indent=2)
        with self._persistence_lock:
            if revision <= self._persisted_revision:return
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(encoded, encoding='utf-8')
            temporary.replace(self.path)
            self._persisted_revision = revision

    def _emit(self, event):
        if callable(self.on_event):
            try:
                self.on_event(copy.deepcopy(event))
            except Exception:
                pass

    def submit(self, robot, tid, automatic=False, revise=False):
        if Path(robot.root).resolve() != self.root.resolve():
            raise RobotError('任务不属于此队列目录。')
        with self._condition:
            if self._closed:raise RobotError('任务队列已关闭。')
            if tid in self._jobs:return tid
        # Task file I/O/validation is deliberately outside the queue condition.
        # The second check below reserves exactly one job before publication.
        task=robot.get(tid)
        revise=bool(revise or (task['status']=='needs_resume' and task.get('queued_revision')))
        with self._condition:
            if self._closed:
                raise RobotError('任务队列已关闭。')
            if tid in self._jobs:
                return tid
            if task['status'] not in (('needs_revision','needs_resume') if revise else ('planned','needs_resume')):
                raise RobotError('此任务无法重新排队；结果未知的任务不会重复提交。')
            if automatic and not (task.get('revision_request',{}).get('automatic') if revise else task['spec'].get('automatic')):
                raise RobotError('此任务未确认启用自动优化。')
            cancel = threading.Event()
            row = {'task_id':tid, 'stage':'queued', 'status':'queued', 'message':'等待前面的任务完成',
                   'created_at':time.time(), 'updated_at':time.time()}
            self._records[tid] = row
            job = {'robot':robot.clone_for_task(), 'cancel':cancel, 'automatic':automatic, 'revise':revise, 'ready':False,
                   'publication_lock':threading.Lock()}
            self._jobs[tid] = job
            self._pending.append(tid)
        try:
            # Cancellation/idle-close can remove this not-yet-ready job while
            # persistence waits. Serialize only its task-file publication with
            # their task-file transition, never while holding the condition.
            with job['publication_lock']:
                with self._condition:publish=not self._closed and self._jobs.get(tid) is job
                if publish:
                    task['status']='queued'
                    if revise:task['queued_revision']=True
                    with robot.lock:
                        robot.save(task)
                        _QUEUED_TASKS.add((str(self.root.resolve()),tid))
            with self._condition:
                snapshot=self._capture_locked()
                queued_event={**row, 'task':task}
            self._save(snapshot)
            # Dispatch is gated until both durable queue metadata and the
            # queued event exist. A spurious wake or another job's completion
            # must not let this work overtake its queued notification.
            with self._condition:publish=not self._closed and self._jobs.get(tid) is job
            if publish:self._emit(queued_event)
        except Exception:
            rollback=False
            with self._condition:
                if self._jobs.get(tid) is job:
                    rollback=True
                    self._jobs.pop(tid,None)
                    if tid in self._pending:self._pending.remove(tid)
                    row.update(status='needs_resume',stage='interrupted',message='排队记录保存失败，未执行请求；请确认后恢复。',updated_at=time.time())
            if rollback:
                with robot.lock:
                    _QUEUED_TASKS.discard((str(self.root.resolve()),tid))
                    task['status']='needs_resume';robot.save(task)
            raise
        with self._condition:
            if not self._closed and self._jobs.get(tid) is job:
                job['ready']=True
                self._condition.notify_all()
        return tid

    def snapshot(self):
        with self._condition:
            captured = [dict(row) for row in self._records.values()]
            previews = {tid:dict(value) for tid,value in self._previews.items()}
        rows = copy.deepcopy(captured)
        for row in rows:
            try:
                # Windows will deny replace while a reader has the file open.
                # Keep only the bounded file read under Robot's publication
                # lock; JSON allocation/decoding stays outside every lock.
                with self._task_lock:
                    raw=(self.root / row['task_id'] / 'task.json').read_text(encoding='utf-8')
                row['task'] = json.loads(raw)
                if row.get('status') in ('running','cancelling') and row['task_id'] in previews:
                    row['task']['live_preview']=previews[row['task_id']]
            except (OSError,ValueError):
                pass
        return rows

    def cancel(self, tid):
        cancelled_job=None
        resume_path=None
        with self._condition:
            row = self._records.get(tid)
            job = self._jobs.get(tid)
            if row is None:
                raise RobotError('找不到排队任务。')
            if row['status'] == 'queued' and job is not None:
                job['cancel'].set()
                self._pending.remove(tid)
                self._jobs.pop(tid,None)
                cancelled_job=job
                row.update(status='cancelled', stage='cancelled', message='已取消，未提交图片请求。', updated_at=time.time())
            elif job is not None:
                job['cancel'].set()
                row.update(status='cancelling', message='已请求停止后续步骤；正在等待已提交请求返回。', updated_at=time.time())
            elif row['status'] == 'needs_resume':
                resume_path=self.root / tid / 'task.json'
                row.update(status='cancelled',stage='cancelled',message='已取消待恢复任务。',updated_at=time.time())
            snapshot=self._capture_locked()
            result = dict(row)
        if cancelled_job is not None:
            with cancelled_job['publication_lock']:
                with cancelled_job['robot'].lock:
                    task=cancelled_job['robot'].get(tid);task['status']='cancelled'
                    cancelled_job['robot'].save(task)
                    _QUEUED_TASKS.discard((str(self.root.resolve()),tid))
        elif resume_path is not None:
            task=json.loads(resume_path.read_text(encoding='utf-8'));task['status']='cancelled'
            self._write_task(resume_path,task)
        self._save(snapshot)
        result=copy.deepcopy(result)
        self._emit(result)
        return result

    def _progress(self, tid, event):
        if event.get('kind')=='preview':
            preview=event.get('task',{}).get('live_preview',{})
            # Stream payloads contain only an already-written local filename;
            # keep raw image data out of queue metadata and event replay.
            if (preview.get('path')!='generation-preview.png' or type(preview.get('sequence')) is not int
                    or not 0<=preview['sequence']<=2):return
            with self._condition:
                if tid not in self._jobs or self._records[tid].get('status') not in ('running','cancelling'):return
                self._previews[tid]=dict(preview)
            self._emit(event)
            return
        with self._condition:
            self._previews.pop(tid,None)
            row = self._records[tid]
            row.update(stage=event.get('stage','running'), message=event.get('message',''), updated_at=time.time())
            if row['status'] != 'cancelling':
                row['status'] = 'running'
            snapshot=self._capture_locked()
        self._save(snapshot)
        self._emit(event)

    def _work(self):
        while True:
            with self._condition:
                while not self._closed and (not self._pending or not self._jobs[self._pending[0]].get('ready')):
                    self._condition.wait()
                if self._closed:
                    return
                tid = self._pending.popleft()
                job = self._jobs[tid]
                row = self._records[tid]
                row.update(status='running', stage='preparing', message='开始执行', updated_at=time.time())
                snapshot=self._capture_locked()
            self._save(snapshot)
            robot = job['robot']
            previous = robot.event_sink
            robot.event_sink = lambda event: self._progress(tid,event)
            error = None
            try:
                if job['automatic']:
                    if job['revise']:task = robot.generate_automatic(tid,cancel_event=job['cancel'],revise=True)
                    else:task = robot.generate_automatic(tid,cancel_event=job['cancel'])
                else:
                    task = robot.generate(tid,True,job['revise'],cancel_event=job['cancel'])
                status = task['status']
            except Exception as exc:
                task = robot.get(tid)
                error = exc.as_dict() if hasattr(exc,'as_dict') else {'message':str(exc) if isinstance(exc,RobotError) else '任务执行失败，请检查任务记录。','code':'workflow_error','stage':'workflow','outcome':'unknown'}
                status = task.get('status','failed')
                if status in ('running','queued'):
                    status = 'failed';task['status']=status;robot.save(task)
            finally:
                robot.event_sink = previous
                with robot.lock:_QUEUED_TASKS.discard((str(self.root.resolve()),tid))
            with self._condition:
                row=self._records[tid]
                self._previews.pop(tid,None)
                row.update(status=status,stage='completed' if status=='awaiting_review' else status,
                           message=task.get('automatic_stop_reason') or ('图片已保存，等待查看' if status=='awaiting_review' else (error or {}).get('message','任务已停止')),
                           updated_at=time.time())
                if error is not None:row['error']=error
                self._jobs.pop(tid,None)
                snapshot=self._capture_locked()
                final_row=dict(row)
            self._save(snapshot)
            final={**copy.deepcopy(final_row),'task':task}
            self._emit(final)

    def close(self, wait=False):
        with self._condition:
            self._closed=True
            for job in self._jobs.values():job['cancel'].set()
            self._condition.notify_all()
        if wait:
            deadline=time.monotonic()+5
            for worker in self._workers:worker.join(timeout=max(0,deadline-time.monotonic()))

    def try_close_idle(self):
        """Atomically prevent a worker from starting between idle check and exit."""
        paused=[]
        with self._condition:
            if any(row.get('status') in ('running','cancelling') for tid,row in self._records.items() if tid in self._jobs):
                return False
            self._closed=True
            for tid in list(self._pending):
                job=self._jobs.pop(tid,None)
                if job is None:continue
                job['cancel'].set()
                paused.append((tid,job))
                self._records[tid].update(status='needs_resume',stage='paused',message='程序已退出，重新打开后请确认恢复。',updated_at=time.time())
            self._pending.clear();snapshot=self._capture_locked();self._condition.notify_all()
        for tid,job in paused:
            with job['publication_lock']:
                with job['robot'].lock:
                    task=job['robot'].get(tid);task['status']='needs_resume';job['robot'].save(task)
                    _QUEUED_TASKS.discard((str(self.root.resolve()),tid))
        self._save(snapshot)
        return True
