"""Local accounting snapshots. Estimates, provider usage and manual payments stay separate."""
import csv
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import threading
import os
from urllib.parse import urlsplit

_LOCKS={}
_GUARD=threading.Lock()
TZ=timezone(timedelta(hours=8))
STATUSES={'started':'进行中','returned':'已返回','uncertain':'结果未知','failed':'失败'}
USAGE=('input_tokens','output_tokens','total_tokens','prompt_tokens','completion_tokens')

class _ProcessLock:
    """One reentrant thread lock plus a process lock around ledger read/replace."""
    def __init__(self,root):
        self.path=Path(root)/'account-ledger.lock';self.thread=threading.RLock();self.local=threading.local()
    def __enter__(self):
        self.thread.acquire()
        try:
            depth=getattr(self.local,'depth',0)
            if depth==0:
                self.path.parent.mkdir(parents=True,exist_ok=True)
                handle=self.path.open('a+b');self.local.handle=handle
                if handle.seek(0,2)==0:handle.write(b'0');handle.flush()
                handle.seek(0)
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(),msvcrt.LK_LOCK,1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(),fcntl.LOCK_EX)
            self.local.depth=depth+1;return self
        except Exception:
            if getattr(self.local,'handle',None):self.local.handle.close()
            self.thread.release();raise
    def __exit__(self,*args):
        try:
            self.local.depth-=1
            if self.local.depth==0:self.local.handle.close()
        finally:self.thread.release()

def amount(value):
    try:
        if isinstance(value,bool):return None
        result=Decimal(str(value))
        return result if result.is_finite() and 0<=result<=Decimal('1000000000') else None
    except (InvalidOperation,ValueError,TypeError):return None

def money(value):return '未知' if value is None else format(Decimal(str(value)),'.6f').rstrip('0').rstrip('.') or '0'

class LedgerStore:
    def __init__(self,root):
        self.root=Path(root);self.path=self.root/'account-ledger.json'
        with _GUARD:self.lock=_LOCKS.setdefault(str(self.root.resolve()),_ProcessLock(self.root))
    def _load(self):
        if not self.path.exists():return {}
        if self.path.is_symlink() or self.path.stat().st_size>32*1024*1024:raise ValueError('账本文件无效或过大。')
        doc=json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(doc,dict) or doc.get('version')!=1 or not isinstance(doc.get('records'),dict):raise ValueError('账本格式无效，已保留原文件。')
        for row in doc['records'].values():
            if not isinstance(row,dict) or any(not isinstance(row.get(k),str) for k in ('record_id','task_id','provider','time','status','kind','model')) or not isinstance(row.get('usage'),dict):
                raise ValueError('账本记录无效，已保留原文件。')
            row.setdefault('actual_usd',None);row.setdefault('estimate_usd',None)
        return doc['records']
    def _write(self,rows):
        self.root.mkdir(parents=True,exist_ok=True)
        if self.path.is_symlink():raise ValueError('账本文件不能是符号链接。')
        temp=self.path.with_suffix('.tmp')
        temp.write_text(json.dumps({'version':1,'records':rows},ensure_ascii=False,indent=2),encoding='utf-8')
        temp.replace(self.path)
    def sync_tasks(self,tasks):
        with self.lock:
            rows=self._load();changed=False
            for task in tasks:
                tid=task.get('id','')
                if not re.fullmatch('[a-f0-9]{32}',tid):continue
                if task.get('spec',{}).get('mode')!='live':continue
                provider=task.get('provider',{}).get('base_url','')
                parsed=urlsplit(provider)
                provider=parsed.scheme+'://'+parsed.netloc+parsed.path if parsed.scheme=='https' and not parsed.username and not parsed.query else '未记录服务'
                for index,call in enumerate(task.get('calls',[])):
                    if not isinstance(call,dict):continue
                    call_provider=call.get('provider_base_url') or provider
                    parsed_call=urlsplit(call_provider)
                    call_provider=parsed_call.scheme+'://'+parsed_call.netloc+parsed_call.path if parsed_call.scheme=='https' and not parsed_call.username and not parsed_call.query else provider
                    if call.get('billing_route')=='host_session':call_provider='宿主会话（插件）'
                    if call.get('billing_route')=='local_compute':call_provider='本机开源计算'
                    if call.get('billing_route')=='external_workflow':call_provider='ComfyUI外部工作流'
                    rid=tid+':'+str(index+1);previous=rows.get(rid,{})
                    stamp=call.get('started_at',task.get('created_at',0))
                    try:date=datetime.fromtimestamp(float(stamp),TZ).strftime('%Y-%m-%d %H:%M:%S')
                    except (ValueError,TypeError,OverflowError,OSError):date='时间未知'
                    status=call.get('status','uncertain')
                    if status=='started' and task.get('status') in ('uncertain','failed','cancelled','stopped'):status='uncertain'
                    reserve=amount(call.get('reservation_usd'))
                    estimate=str(reserve) if reserve is not None and reserve>0 else None
                    usage=call.get('usage') or {}
                    usage={k:usage[k] for k in USAGE if isinstance(usage,dict) and type(usage.get(k)) is int and usage[k]>=0}
                    row={'record_id':rid,'task_id':tid,'call_index':index+1,'time':date,
                        'time_source':'call' if call.get('started_at') else 'task_approximate',
                        'provider':call_provider,'kind':call.get('kind','unknown'),'status':status,
                        'billing_route':call.get('billing_route','api'),'stage':call.get('stage',''),'operation':call.get('operation',''),
                        'model':call.get('model') or (task.get('models',{}).get('image','') if call.get('kind')=='image' else '旧记录未记录具体辅助模型'),
                        'estimate_usd':estimate,'usage':usage,
                        'actual_usd':previous.get('actual_usd'),'actual_source':previous.get('actual_source')}
                    if call.get('billing_route')=='local_compute':row.update(estimate_usd='0',actual_usd='0',actual_source='local_no_api')
                    if row!=previous:rows[rid]=row;changed=True
            if changed:self._write(rows)
            return list(rows.values())
    def reconcile(self,task_reader=None):
        # Never hold ledger lock while acquiring Robot's root state lock.
        tasks=[];skipped=0
        for path in self.root.glob('*/task.json'):
            try:
                if path.stat().st_size>4*1024*1024:raise ValueError()
                tasks.append(task_reader(path.parent.name) if task_reader else json.loads(path.read_text(encoding='utf-8')))
            except (OSError,ValueError,KeyError):skipped+=1
        self.sync_tasks(tasks)
        if (self.root/'projects/projects.sqlite3').is_file():
            from production_store import ProductionStore
            self.sync_projects(ProductionStore(self.root).list())
        return self.rows(),skipped

    def sync_projects(self,projects):
        tasks=[]
        for project in projects:
            calls=[]
            for run in project.get('runs',[]):
                billing=run.get('billing')
                if not billing:continue
                call=dict(billing,kind='text',stage=run['stage'],started_at=run['started_at'],
                          status={'completed':'returned','running':'started','uncertain':'uncertain'}.get(run['status'],'failed'),
                          usage=run.get('result',{}).get('usage',{}))
                calls.append(call)
            if calls:tasks.append({'id':project['id'],'spec':{'mode':'live'},'provider':{},'calls':calls})
        return self.sync_tasks(tasks)
    def rows(self):
        with self.lock:return list(self._load().values())
    def set_actual(self,rid,value):
        result=amount(value)
        if result is None:raise ValueError('实付金额须为有限非负数字，单位为美元。')
        with self.lock:
            rows=self._load()
            if rid not in rows:raise ValueError('找不到这条调用记录。')
            if rows[rid].get('billing_route')=='local_compute':raise ValueError('本机计算没有API实付，不能录入供应商账单。')
            if rows[rid].get('billing_route')=='host_session':raise ValueError('宿主用量由宿主记录，不能作为软件API实付录入。')
            rows[rid]['actual_usd']=str(result);rows[rid]['actual_source']='manual'
            self._write(rows)

def select_rows(rows,start='',end='',provider='全部服务',status='全部状态'):
    for value in (start,end):
        if value and datetime.strptime(value,'%Y-%m-%d').strftime('%Y-%m-%d')!=value:raise ValueError('日期格式须为 YYYY-MM-DD。')
    if start and end and start>end:raise ValueError('开始日期不能晚于结束日期。')
    return sorted((r for r in rows if (not start or r['time'][:10]>=start) and
        (not end or r['time'][:10]<=end) and (provider=='全部服务' or r['provider']==provider) and
        (status=='全部状态' or STATUSES.get(r['status'],'结果未知')==status)),key=lambda r:r['time'],reverse=True)

def summarize(rows,group='day'):
    groups={}
    for r in rows:
        key=r['time'][:10] if group=='day' else r['provider'] if group=='provider' else r['task_id']
        g=groups.setdefault(key,{'count':0,'returned':0,'unknown_estimates':0,'estimate':Decimal(0),'actual':Decimal(0),'unknown_actual':0})
        g['count']+=1;g['returned']+=int(r['status']=='returned')
        for field,target,unknown in (('estimate_usd','estimate','unknown_estimates'),('actual_usd','actual','unknown_actual')):
            n=amount(r.get(field))
            if n is None:g[unknown]+=1
            else:g[target]+=n
    return groups

def export_csv(path,rows):
    def safe(value):
        text=str(value)
        return "'"+text if text.lstrip().startswith(('=','+','-','@')) or text.startswith(('\t','\r','\n')) else text
    with Path(path).open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['记录ID','时间(北京时间)','时间来源','服务','模型','任务ID','调用类型','状态','估算预留USD','手工实付USD','实付来源','服务返回用量','计费来源','用途'])
        for r in rows:
            writer.writerow([safe(r[k]) for k in ('record_id','time','time_source','provider','model','task_id','kind','status')]+
                [money(r.get('estimate_usd')),money(r.get('actual_usd')),r.get('actual_source') or '未接入账单',json.dumps(r['usage'],ensure_ascii=False),'宿主会话' if r.get('billing_route')=='host_session' else 'ChatGPT套餐' if r.get('billing_route')=='chatgpt_plan' else 'API',safe(r.get('operation') or '旧记录未保存')])

