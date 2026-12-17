"""Explicit model execution adapters. The production harness owns all decisions.

The host adapter never loads API settings or credentials, starts a second agent,
or falls back to HTTP. Its durable jobs are consumed by the connected host.
"""
import base64
from contextlib import contextmanager
import copy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from errors import ProviderError

BACKENDS = ('configured_api', 'host_session')
CAPABILITIES = ('text', 'vision', 'imagegen', 'search')
MAX_JOB_BYTES = 2 * 1024 * 1024


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()


def context(backend, *, session_id=None, capabilities=(), max_calls=24, max_images=8,host_profile=None):
    if backend not in BACKENDS:
        raise ValueError('未知模型执行后端。')
    if type(max_calls) is not int or not 1 <= max_calls <= 100:
        raise ValueError('项目模型调用上限须为 1～100。')
    if type(max_images) is not int or not 1 <= max_images <= 32:
        raise ValueError('项目图片调用上限须为 1～32。')
    caps = sorted(set(capabilities))
    if any(c not in CAPABILITIES for c in caps):
        raise ValueError('未知宿主能力。')
    if backend == 'host_session' and (not isinstance(session_id, str) or not session_id):
        raise ValueError('缺少已绑定宿主会话。')
    return {**({'host':copy.deepcopy(host_profile)} if host_profile else {}),'schema': 1, 'backend': backend,
            'origin': (host_profile['id']+'_host' if host_profile else 'codex_host') if backend == 'host_session' else 'desktop_manual',
            'session_id': session_id, 'capabilities': caps, 'fallback_policy': 'never',
            'max_model_calls': max_calls, 'max_image_calls': max_images}


class HostJobBroker:
    """SQLite check/claim/commit protocol, with no model/network activity."""
    def __init__(self, data_root, *, clock=time.time):
        self.root = Path(data_root).resolve() / 'host-jobs'
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'jobs.sqlite3'
        self.clock = clock
        self.changed = threading.Condition()
        self.closed = threading.Event()
        with self.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, '
                       'project_id TEXT NOT NULL, session_id TEXT NOT NULL, status TEXT NOT NULL, '
                       'idempotency_key TEXT UNIQUE NOT NULL, document TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS jobs_by_run ON jobs(run_id)')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db, timeout=15)
        db.execute('PRAGMA busy_timeout=15000')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _save(db, job):
        db.execute('UPDATE jobs SET status=?,document=? WHERE id=?',
                   (job['status'], json.dumps(job, ensure_ascii=False), job['id']))

    def get(self, job_id):
        with self.connection() as db:
            row = db.execute('SELECT document FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise ValueError('未找到宿主作业。')
        return json.loads(row[0])

    def list(self, run_id):
        with self.connection() as db:
            return [json.loads(r[0]) for r in db.execute(
                'SELECT document FROM jobs WHERE run_id=? ORDER BY rowid', (run_id,))]

    def store_image(self, data):
        from PIL import Image
        if not isinstance(data, bytes) or len(data) > 24 * 1024 * 1024:
            raise ValueError('宿主图片超过限制。')
        with Image.open(io.BytesIO(data)) as image:
            if image.format != 'PNG' or max(image.size) > 8192 or image.width * image.height > 40000000:
                raise ValueError('宿主作业仅接受有效 PNG。')
            image.load()
        name = hashlib.sha256(data).hexdigest() + '.png'
        folder = self.root / 'images'; folder.mkdir(exist_ok=True)
        path = folder / name
        if not path.exists():
            temporary = folder / (uuid.uuid4().hex + '.tmp')
            temporary.write_bytes(data)
            temporary.replace(path)
        return {'path': str(path), 'sha256': name[:-4]}

    def _budget(self,job):
        if not (self.root.parent/'projects'/'projects.sqlite3').is_file():return None
        from production_store import ProductionStore
        from production_budget import ProjectBudget
        return ProjectBudget(ProductionStore(self.root.parent),job['project_id'])

    def _budget_unknown(self,job):
        budget=self._budget(job)
        if budget:
            record=next((r for r in budget.snapshot()['records'] if r['call_id']=='host:'+job['id']),None)
            if record and record['status'] not in ('unknown','returned','released','rejected'):
                budget.fail('host:'+job['id'],'unknown')

    def _budget_finished(self,job):
        budget=self._budget(job)
        if budget:
            record=next((r for r in budget.snapshot()['records'] if r['call_id']=='host:'+job['id']),None)
            if record and record['status']=='returned' and record.get('usage')==job['result'].get('usage',{}):return
            if record and record['status']=='unknown':
                budget.reconcile('host:'+job['id'],outcome='returned',evidence='已保存并核对原宿主作业结果，未重新派发：'+job['id'])
            budget.finish('host:'+job['id'],job['result'].get('usage',{}))

    def submit(self, execution, run_id, project_id, kind, payload, *, idempotency_key):
        if self.closed.is_set():
            raise ProviderError('宿主连接已结束，未创建新作业；请显式恢复原执行。',code='host_disconnected',stage=kind,outcome='not_sent')
        if execution.get('backend') != 'host_session' or not execution.get('session_id'):
            raise ValueError('宿主作业需要明确的会话执行上下文。')
        capability = {'image': 'imagegen', 'review': 'vision', 'research': 'search'}.get(kind, 'text')
        missing_image=kind=='image' and capability not in execution['capabilities']
        if capability not in execution['capabilities'] and not missing_image:
            raise ProviderError('当前宿主缺少 '+capability+' 能力；不会切换到配置 API。',
                                code='host_capability', stage=kind, outcome='not_sent')
        if kind != 'image' and payload.get('images') and 'vision' not in execution['capabilities']:
            raise ProviderError('该步骤包含参考图，当前宿主缺少vision能力；不会调用配置API。',
                                code='host_capability', stage=kind, outcome='not_sent')
        if len(json.dumps(payload, ensure_ascii=False).encode()) > MAX_JOB_BYTES:
            raise ValueError('宿主作业说明过大。')
        now = self.clock()
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT document FROM jobs WHERE idempotency_key=?', (idempotency_key,)).fetchone()
            if old:
                job = json.loads(old[0])
                if (job['input_digest'] != digest(payload) or job['session_id'] != execution['session_id']
                        or job['kind'] != kind or job['run_id'] != run_id or job['project_id'] != project_id):
                    raise ValueError('同一幂等键不可替换输入或执行会话。')
                return job
            jobs = [json.loads(r[0]) for r in db.execute('SELECT document FROM jobs WHERE run_id=?', (run_id,))]
            counted = [j for j in jobs if not (j['status'] == 'failed' and j.get('failure', {}).get('outcome') == 'not_sent')]
            if len(counted) >= execution['max_model_calls'] or (kind == 'image' and sum(j['kind'] == 'image' for j in counted) >= execution['max_image_calls']):
                raise ProviderError('项目宿主调用额度已达上限，已有产出保留。', code='project_budget', stage=kind, outcome='not_sent')
            job = {'schema': 1, 'id': uuid.uuid4().hex, 'run_id': run_id,
                   'project_id': project_id, 'session_id': execution['session_id'],
                   'backend': 'host_session', 'host':copy.deepcopy(execution.get('host')),
                   'model_policy':'connected_host_current','fallback_policy':'never',
                   'kind': kind, 'model_role':'image' if kind=='image' else 'vision' if kind=='review' or payload.get('images') else 'text', 'status': 'pending',
                   'payload': payload, 'input_digest': digest(payload), 'created_at': now,
                   'idempotency_key': idempotency_key, 'lease': None, 'lease_expires': None}
            from work_memory import context as memory_context
            job['work_context']=memory_context(self.root.parent,str(payload.get('prompt',''))[:1200],project_id)
            budget=self._budget(job)
            if missing_image:
                job.update(status='failed',failure=dict(outcome='not_sent',code='host_capability',http_status=None,request_id=None,image_received=False,
                    message='当前宿主未声明生图能力；原图片操作已记录，未派发，不自动切配置API。'))
            if budget and not missing_image:
                from production_budget import BudgetExceeded
                try:budget.reserve('host:'+job['id'],{'image':'image','review':'vision','research':'search','plan':'planning'}.get(kind,'text'))
                except BudgetExceeded as exc:
                    raise ProviderError(str(exc),code='project_budget',stage=kind,outcome='not_sent') from None
            db.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)', (job['id'], run_id, project_id,
                       execution['session_id'], job['status'], idempotency_key, json.dumps(job, ensure_ascii=False)))
        with self.changed: self.changed.notify_all()
        return job

    def claim(self, run_id, session_id, *, lease_seconds=600):
        return self._claim_runs([run_id], session_id, lease_seconds=lease_seconds)[0]

    def claim_batch(self, run_ids, session_id, *, max_active=None, lease_seconds=600):
        if max_active is not None and (type(max_active) is not int or max_active < 1):
            raise ValueError('调用方指定的并行数须为正整数。')
        if (not isinstance(run_ids, list) or not run_ids
                or any(not isinstance(run_id, str) or not run_id for run_id in run_ids)
                or len(set(run_ids)) != len(run_ids)):
            raise ValueError('批量领取须提供不同的执行编号。')
        return self._claim_runs(run_ids, session_id, lease_seconds=lease_seconds, max_active=max_active)

    def _claim_runs(self, run_ids, session_id, *, lease_seconds, max_active=None):
        if type(lease_seconds) is not int or not 15 <= lease_seconds <= 1800:
            raise ValueError('作业租约须为15～1800秒。')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            active = 0
            if max_active is not None:
                active = sum(json.loads(row[0])['lease_expires'] >= now for row in db.execute(
                    "SELECT document FROM jobs WHERE session_id=? AND status IN ('claimed','dispatched')",
                    (session_id,)))
            results = []
            for run_id in run_ids:
                has_capacity = max_active is None or active < max_active
                result = self._claim_run(db, run_id, session_id, now, lease_seconds, has_capacity)
                active += int(not result.get('waiting'))
                results.append(dict(result, run_id=run_id))
            return results

    def _claim_run(self, db, run_id, session_id, now, lease_seconds, has_capacity):
        rows = db.execute('SELECT document FROM jobs WHERE run_id=? ORDER BY rowid', (run_id,)).fetchall()
        for row in rows:
            job = json.loads(row[0])
            if job['session_id'] != session_id:
                raise ValueError('作业不属于当前绑定会话。')
            if job['status'] == 'claimed' and job['lease_expires'] < now:
                # No dispatch receipt exists: no host tool may have been called.
                job.update(status='pending', lease=None, lease_expires=None)
                self._save(db, job)
            elif job['status'] == 'dispatched' and job['lease_expires'] < now:
                job.update(status='uncertain', waiting_reason='宿主请求结果未知，请先核对产物。')
                self._save(db, job)
                self._budget_unknown(job)
            if job['status'] in ('claimed', 'dispatched', 'uncertain'):
                return {'waiting': True, 'job_id': job['id'], 'status': job['status'],
                        'reason': job.get('waiting_reason', '作业已领取；不得重复调用模型。')}
            if job['status'] == 'pending':
                if not has_capacity:
                    return {'waiting': True, 'status': 'waiting_capacity', 'reason': '已达到本连接的批量并行上限。'}
                job.update(status='claimed', lease=uuid.uuid4().hex, lease_expires=now + lease_seconds)
                self._save(db, job)
                return job
        return {'waiting': True, 'status': 'waiting_harness', 'reason': '映造正在处理，或本轮已完成。'}

    def _authorized(self, job, session_id, lease):
        if job['session_id'] != session_id or not lease or job.get('lease') != lease:
            raise ValueError('会话或租约不匹配。')

    def mark_dispatched(self, job_id, session_id, lease):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT document FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row: raise ValueError('未找到作业。')
            job = json.loads(row[0]); self._authorized(job, session_id, lease)
            if job['status'] == 'dispatched': return dict(job, already_dispatched=True)
            if job['status'] != 'claimed' or job['lease_expires'] < self.clock():
                raise ValueError('作业不能派发；请重新核对当前状态。')
            job.update(status='dispatched', dispatched_at=self.clock())
            self._save(db, job)
        return dict(job, already_dispatched=False)

    def extend_lease(self,job_id,session_id,lease,*,lease_seconds=600):
        if type(lease_seconds) is not int or not 15<=lease_seconds<=1800:raise ValueError('作业租约须为15～1800秒。')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT document FROM jobs WHERE id=?',(job_id,)).fetchone()
            if not row:raise ValueError('未找到作业。')
            job=json.loads(row[0]);self._authorized(job,session_id,lease)
            if job['status'] not in ('claimed','dispatched') or job['lease_expires']<self.clock():
                raise ValueError('过期或结果未知的作业不能续租；请先核对原结果。')
            job['lease_expires']=self.clock()+lease_seconds;self._save(db,job)
        return job

    def complete(self, job_id, session_id, lease, result):
        if not isinstance(result, dict) or len(json.dumps(result, ensure_ascii=False).encode()) > MAX_JOB_BYTES:
            raise ValueError('宿主结果格式或大小无效。')
        if 'usage' in result and (not isinstance(result['usage'],dict) or len(json.dumps(result['usage']))>262144):
            raise ValueError('宿主usage须为受限对象；图片结果不会因无效账单元数据提前提交。')
        job = self.get(job_id); self._authorized(job, session_id, lease)
        if job['kind'] == 'image':
            image = result.get('image')
            if not isinstance(image, dict) or not isinstance(image.get('path'), str):
                raise ValueError('图片结果缺少已保存文件。')
            path = Path(image['path']).resolve(strict=True)
            if not path.is_relative_to(self.root / 'images'):
                raise ValueError('结果图片必须先原子导入宿主作业目录。')
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != image.get('sha256'):
                raise ValueError('结果图片哈希不符。')
        elif job['kind'] == 'research':
            if not isinstance(result.get('facts'), str) or not isinstance(result.get('sources'), list):
                raise ValueError('资料作业需返回 facts 与 sources。')
            if any(not isinstance(s, dict) or not isinstance(s.get('url'), str) or not s['url'].startswith('https://') for s in result['sources']):
                raise ValueError('资料来源须包含真实HTTPS网址。')
        elif not isinstance(result.get('text'), str) or not result['text'].strip():
            raise ValueError('文字/视觉作业需返回非空text。')
        result_digest = digest(result)
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            job = json.loads(db.execute('SELECT document FROM jobs WHERE id=?', (job_id,)).fetchone()[0])
            self._authorized(job, session_id, lease)
            if job['status'] == 'completed':
                if job['result_digest'] != result_digest: raise ValueError('不能覆盖已提交的作业结果。')
                self._budget_finished(job)
                return job
            if job['status'] not in ('dispatched', 'uncertain'):
                raise ValueError('尚未派发或已失败的作业不能提交结果。')
            # A late result reconciles the same dispatched attempt, never a new request.
            job.update(status='completed', result=result, result_digest=result_digest,
                       completed_at=self.clock(), late_result=job['status'] == 'uncertain' or job['lease_expires']<self.clock())
            from work_memory import summarize
            job['work_summary']=summarize('model_job',job_id,job['project_id'],str(job['payload'].get('prompt',''))[:600],
                '模型原返已保存；不代表本地应用成功或人工验收。', 'returned',evidence=dict(kind=job['kind'],result_digest=result_digest))
            self._save(db, job)
        with self.changed: self.changed.notify_all()
        self._budget_finished(job)
        return job

    def record_local_apply(self,job_id,session_id,status,message=None):
        if status not in ('completed','failed'):raise ValueError('本地回贴状态无效。')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT document FROM jobs WHERE id=?',(job_id,)).fetchone()
            if not row:raise ValueError('未找到宿主作业。')
            job=json.loads(row[0])
            if job['session_id']!=session_id or job['status']!='completed':raise ValueError('本地回贴仅处理当前连接已持久化原返。')
            job['local_apply']=dict(status=status,message=str(message or '')[:1000],at=self.clock());self._save(db,job)
            return job['local_apply']

    def fail(self, job_id, session_id, lease, *, outcome, message, failure=None):
        from image_attempts import failure_record
        details=failure_record(failure,outcome)
        if outcome not in ('not_sent', 'rejected', 'unknown'):
            raise ValueError('失败需明确请求结果。')
        if not isinstance(message, str) or not 1 <= len(message) <= 1000:
            raise ValueError('失败说明须为1～1000字，不能含密钥。')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT document FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row: raise ValueError('未找到作业。')
            job = json.loads(row[0]); self._authorized(job, session_id, lease)
            if job['status'] == 'completed': raise ValueError('已有结果不能改成失败。')
            if job['status'] not in ('claimed', 'dispatched', 'uncertain'): raise ValueError('作业未领取。')
            if outcome == 'not_sent' and job['status'] in ('dispatched', 'uncertain'):
                raise ValueError('已有派发记录，不能声称未提交。')
            job.update(status='uncertain' if outcome == 'unknown' else 'failed',
                       failure=dict(details,message=message), completed_at=self.clock())
            self._save(db, job)
        with self.changed: self.changed.notify_all()
        budget=self._budget(job)
        if budget:budget.fail('host:'+job['id'],outcome)
        return job

    def wait(self, job_id):
        while not self.closed.is_set():
            job = self.get(job_id)
            if job['status'] == 'completed': return copy.deepcopy(job['result'])
            if job['status'] == 'dispatched' and job['lease_expires'] < self.clock():
                # Expiry is detected even if the host stops polling the queue.
                with self.connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    current=json.loads(db.execute('SELECT document FROM jobs WHERE id=?',(job_id,)).fetchone()[0])
                    if current['status']=='dispatched' and current['lease_expires'] < self.clock():
                        current.update(status='uncertain',waiting_reason='宿主请求结果未知，请先核对产物。')
                        self._save(db,current)
                        self._budget_unknown(current)
                    job=current
            if job['status'] in ('failed', 'uncertain'):
                failure = job.get('failure', {})
                raise ProviderError(failure.get('message', '宿主结果未知，请先核对已产出文件。'),
                                    code='host_job', stage=job['kind'],
                                    outcome=failure.get('outcome', 'unknown'))
            with self.changed: self.changed.wait(.2)
        job=self.get(job_id)
        if job['status']=='completed':return copy.deepcopy(job['result'])
        outcome='not_sent' if job['status'] in ('pending','claimed') else 'unknown'
        if outcome=='unknown' and job['status']=='dispatched':
            with self.connection() as db:
                db.execute('BEGIN IMMEDIATE')
                current=json.loads(db.execute('SELECT document FROM jobs WHERE id=?',(job_id,)).fetchone()[0])
                if current['status']=='dispatched':
                    current.update(status='uncertain',waiting_reason='连接已关闭，核对原工具产物后再恢复。')
                    self._save(db,current);self._budget_unknown(current)
        raise ProviderError('宿主连接已结束，作业保留待恢复；不会调用配置API。', code='host_disconnected',
                            stage='host', outcome=outcome)

    def close(self):
        self.closed.set()
        with self.changed: self.changed.notify_all()


class ConfiguredApiExecutor:
    """Named adapter for the software's existing, explicit provider configuration."""
    backend = 'configured_api'
    def __init__(self, provider): self.provider = provider
    def __getattr__(self, name): return getattr(self.provider, name)


class HostSessionExecutor:
    """Provider-shaped adapter: model work is a job, never an HTTP request."""
    backend = 'host_session'
    credential = ''
    assistant_credential = ''
    def __init__(self, broker, execution, run_id, project_id):
        self.broker = broker; self.execution = copy.deepcopy(execution)
        self.run_id = run_id; self.project_id = project_id; self.sequence = 0
        self.config = {}

    def _binding(self):
        """Persist enough ownership to materialise a late result without replay."""
        binding={'project_id':self.project_id}
        project_db=self.broker.root.parent/'projects'/'projects.sqlite3'
        if not project_db.is_file():return binding
        db=sqlite3.connect(project_db)
        try:row=db.execute('SELECT document FROM projects WHERE id=?',(self.project_id,)).fetchone()
        finally:db.close()
        if not row:return binding
        project=json.loads(row[0])
        step=next((r for r in reversed(project['runs']) if r['status']=='running'),None)
        if not step:return binding
        binding.update(step_id=step['id'],stage=step['stage'],asset_id=step.get('asset_id'),
                       input_revision=step.get('input_revision'),asset_revision=step.get('asset_revision'),design_version_id=project.get('design_version'))
        asset=next((a for a in project['assets'] if a['id']==step.get('asset_id')),None)
        if asset:binding['version_id']=asset.get('current_version')
        if step['stage']=='set_review':
            prepared=next((j for j in reversed(project.get('set_review_jobs',[]))
                           if j.get('job_id')==step.get('quality_job_id') or
                           (not step.get('quality_job_id') and j.get('status')=='prepared')),None)
            if prepared:binding['quality_job_id']=prepared['job_id']
        if step['stage']=='aesthetic_review':
            binding.update(aesthetic_job_id=step.get('aesthetic_job_id'),asset_id=step.get('aesthetic_asset_id'))
        if step.get('task_id'):
            binding['task_id']=step['task_id']
            path=self.broker.root.parent/step['task_id']/'task.json'
            if path.is_file():
                task=json.loads(path.read_text(encoding='utf-8'))
                binding.update(call_index=len(task.get('calls',[]))-1,artifact_index=len(task.get('artifacts',[])),
                               artifact_id=task['artifacts'][-1]['id'] if task.get('artifacts') else None)
                if task.get('active_review_scope'):binding['review_scope']=task['active_review_scope']
        return binding

    def _execute(self, kind, payload):
        self.sequence += 1
        payload=dict(payload,binding=self._binding())
        key = self.run_id + ':' + digest({'kind':kind,'binding':payload['binding'],'payload':payload})
        job = self.broker.submit(self.execution, self.run_id, self.project_id, kind, payload, idempotency_key=key)
        return self.broker.wait(job['id'])

    def call(self, path, payload):
        if path != 'responses':
            raise ProviderError('宿主执行器仅接受结构化文字/看图作业。', outcome='not_sent')
        value = copy.deepcopy(payload)
        images = []
        for item in value.get('input', []) if isinstance(value.get('input'), list) else []:
            for part in item.get('content', []) if isinstance(item.get('content'), list) else []:
                if part.get('type') == 'input_image':
                    url = part.get('image_url', '')
                    if not url.startswith('data:image/png;base64,'): raise ValueError('宿主只读取项目PNG参考。')
                    image = self.broker.store_image(base64.b64decode(url.split(',', 1)[1], validate=True))
                    images.append(image); part.update(type='local_image', image=image); part.pop('image_url', None)
        instructions = str(value.get('instructions', ''))
        kind = 'review' if 'advisory visual reviewer' in instructions.lower() else 'plan' if '素材制作规划师' in instructions else 'text'
        result = self._execute(kind, {'request': value, 'images': images, 'expected_result': {'text': '模型原始文字或JSON字符串；不省略任何验收项。'}})
        return {'output': [{'content': [{'type': 'output_text', 'text': result['text']}]}],
                'usage': result.get('usage', {}), 'execution_backend': 'host_session'}

    def preflight_image(self,required_calls=1):
        counted=[j for j in self.broker.list(self.run_id) if not (j['status']=='failed' and j.get('failure',{}).get('outcome')=='not_sent')]
        if len(counted)+required_calls>self.execution['max_model_calls'] or sum(j['kind']=='image' for j in counted)>=self.execution['max_image_calls']:
            raise ProviderError('项目宿主剩余额度不足以完成本次已选择的文字/生图步骤；保留已完成结果，未调用新模型。',code='project_budget',stage='image',outcome='not_sent')

    def expand(self, prompt, search_query=None):
        if search_query:
            result = self._execute('research', {'query': search_query, 'prompt': prompt,
                'expected_result': {'facts': '有来源支持的事实', 'sources': [{'url': '真实检索来源HTTPS网址', 'title': '来源标题'}]}})
            return result['facts'], result['sources'], result.get('usage', {})
        result = self._execute('text', {'prompt': prompt, 'purpose':'prompt_optimization','expected_result': {'text': '只返回适配目标生图模型的最终绘图说明，保留全部原始要求、画布和参考用途，不返回解释或思考过程'}})
        return result['text'], [], result.get('usage', {})

    def image(self, prompt, size, *, on_partial=None):
        result = self._execute('image', {'prompt': prompt, 'size': size, 'images': [],
            'expected_result': {'image': '调用宿主内置生图工具，保存PNG，再由complete_model_job导入。'}})
        return self._returned_image(result), result.get('usage', {})

    def _returned_image(self,result):
        image=result['image'];path=Path(image['path']).resolve(strict=True)
        if not path.is_relative_to(self.broker.root/'images'):
            raise ProviderError('宿主图片不在原产物目录，未交付；请核对已保存文件。',stage='host_image',outcome='unknown')
        with path.open('rb') as stream:data=stream.read(24*1024*1024+1)
        if len(data)>24*1024*1024 or hashlib.sha256(data).hexdigest()!=image.get('sha256'):
            raise ProviderError('宿主图片在提交后被修改，未交付；不会重新调用生图。',stage='host_image',outcome='unknown')
        self.broker.store_image(data)
        return data

    def execute_image_edit(self, prompt, size, image_bytes, reference_images=None, *, on_partial=None):
        refs = list(reference_images or [])
        return self.image_with_roles(prompt, size, [image_bytes, *refs], [['target'], *([['reference']] * len(refs))])

    def image_with_roles(self, prompt, size, image_bytes, roles):
        images = [dict(self.broker.store_image(data), role='target' if 'target' in purposes else purposes[0], roles=purposes)
                  for data, purposes in zip(image_bytes, roles, strict=True)]
        edits_target = any(item['role'] == 'target' for item in images)
        instruction = ('先实际查看参考，调用宿主内置生图工具编辑明确的底图，保存PNG后提交。' if edits_target
                       else '先实际查看图片并按各自用途参考，生成新图，保存PNG后提交。')
        result = self._execute('image', {'prompt': prompt, 'size': size, 'images': images,
            'expected_result': {'image': instruction}})
        return self._returned_image(result), result.get('usage', {})


def host_robot(data_root, broker, execution, run_id, project_id):
    """Build without restoring API preferences or capturing inherited secrets."""
    from robot import Robot
    provider = HostSessionExecutor(broker, execution, run_id, project_id)
    # Discard all environment-derived provider configuration. No API key is read by
    # an HTTP provider: the adapter was passed explicitly to Robot.__init__.
    config = {'live_available': True, 'models': {'text': 'host-text', 'image': 'host-image', 'vision': 'host-vision'},
        'base_url': 'https://host-session.invalid', 'provider_host': 'host-session.invalid',
        'relay': False, 'text_mode': 'responses', 'image_text_mode': 'responses', 'config_error': '',
        'review_available': 'vision' in execution['capabilities'], 'reasoning_effort': 'off',
        'quality': 'auto', 'supported_quality': [], 'image_stream': False, 'image_reserve': 0,
        'text_reserve': 0, 'prices_configured': False, 'assistant_api': {'enabled': False},
        'execution_backend': 'host_session','execution_run_id':run_id}
    if execution.get('host'):
        config['host_identity']=copy.deepcopy(execution['host'])
        config['models']={k:v.get('model') or ('当前宿主'+k+'（型号未公开）') for k,v in execution['host']['models'].items()}
    robot = Robot(data_root, provider=provider, recover=False, config=config)
    provider.config = robot.config
    return robot
