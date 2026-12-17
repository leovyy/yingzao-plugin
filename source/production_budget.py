"""Transactional project-wide reservations shared by API and host executors.

Unknown remote outcomes retain their reservation until explicit reconciliation.
Amounts are estimates or separately supplied actuals, never invented $0 bills.
"""
from decimal import Decimal, InvalidOperation
import json
import re
import time


class BudgetExceeded(ValueError):
    pass


def _money(value):
    if value is None:return None
    if isinstance(value,bool):raise ValueError('金额须为非负数或未知。')
    try:amount=Decimal(str(value))
    except InvalidOperation:raise ValueError('金额格式无效。') from None
    if not amount.is_finite() or amount<0 or amount>1_000_000:raise ValueError('金额超出可用范围。')
    return str(amount)


class ProjectBudget:
    def __init__(self, store, pid, limits=None):
        store.get(pid)  # validate project identity before creating bookkeeping
        self.store=store;self.pid=pid
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS production_budget_limits (project_id TEXT PRIMARY KEY, document TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS production_budget_calls (project_id TEXT NOT NULL, call_id TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY (project_id,call_id))')
            db.execute('INSERT OR IGNORE INTO production_budget_limits VALUES (?,?)',(pid,json.dumps(dict(max_calls=None,max_images=None,max_text_calls=None,max_usd=None,tracking_started_at=time.time()))))
            document=json.loads(db.execute('SELECT document FROM production_budget_limits WHERE project_id=?',(pid,)).fetchone()[0])
            if 'tracking_started_at' not in document:
                records=self._rows(db)
                document['tracking_started_at']=min((row['created_at'] for row in records),default=time.time())
                db.execute('UPDATE production_budget_limits SET document=? WHERE project_id=?',(json.dumps(document),pid))
        if limits is not None:self.configure(**limits)

    def configure(self, **limits):
        if set(limits)-{'max_calls','max_images','max_text_calls','max_usd'}:raise ValueError('项目额度字段无效。')
        for key,value in limits.items():
            if key=='max_usd':limits[key]=_money(value)
            elif value is not None and (type(value) is not int or not 1<=value<=10000):raise ValueError('项目调用上限须为1～10000整数或留空。')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current=json.loads(db.execute('SELECT document FROM production_budget_limits WHERE project_id=?',(self.pid,)).fetchone()[0])
            current.update(limits)
            db.execute('UPDATE production_budget_limits SET document=? WHERE project_id=?',(json.dumps(current),self.pid))
        return self.snapshot()

    def _rows(self, db):
        return [json.loads(row[0]) for row in db.execute('SELECT document FROM production_budget_calls WHERE project_id=? ORDER BY call_id',(self.pid,))]

    def _snapshot(self, db):
        document=json.loads(db.execute('SELECT document FROM production_budget_limits WHERE project_id=?',(self.pid,)).fetchone()[0])
        limits={key:document[key] for key in ('max_calls','max_images','max_text_calls','max_usd')}
        rows=self._rows(db);held=[row for row in rows if row['status']!='released']
        amount=Decimal('0');unknown=0
        for row in held:
            value=row.get('actual_usd') if row.get('actual_usd') is not None else row.get('estimate_usd')
            if value is None:unknown+=1
            else:amount+=Decimal(value)
        actuals=[row['actual_usd'] for row in rows if row.get('actual_usd') is not None]
        return {'schema':1,'project_id':self.pid,'scope':'tracked_reservations','tracking_started_at':document['tracking_started_at'],
                'limits':limits,'calls':len(held),
                'images':sum(row['kind']=='image' for row in held),
                'text_calls':sum(row['kind']!='image' for row in held),
                'unknown_outcomes':sum(row['status']=='unknown' for row in rows),
                'reserved':sum(row['status']=='reserved' for row in rows),
                'known_committed_estimate_usd':str(amount),'unknown_estimates':unknown,
                'total_committed_usd':None if unknown else str(amount),
                'reported_actual_usd':str(sum((Decimal(value) for value in actuals),Decimal('0'))) if actuals else None,
                'records':rows}

    def snapshot(self):
        with self.store.connect() as db:return self._snapshot(db)

    def reserve(self, call_id, kind, estimate=None):
        if not isinstance(call_id,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}',call_id):raise ValueError('调用幂等编号无效。')
        if kind not in ('image','text','vision','search','planning','review','tool_decision'):raise ValueError('项目额度调用类型无效。')
        estimate=_money(estimate)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT document FROM production_budget_calls WHERE project_id=? AND call_id=?',(self.pid,call_id)).fetchone()
            if previous:
                row=json.loads(previous[0])
                if row['kind']!=kind or row['estimate_usd']!=estimate:raise ValueError('同一调用编号不能更换类型或预留金额。')
                return dict(row,dispatch_allowed=False)
            snapshot=self._snapshot(db);limits=snapshot['limits']
            if limits['max_calls'] is not None and snapshot['calls']>=limits['max_calls']:raise BudgetExceeded('项目总调用次数已到上限，请调整额度后再开始下一步。')
            group='images' if kind=='image' else 'text_calls';limit='max_images' if kind=='image' else 'max_text_calls'
            if limits[limit] is not None and snapshot[group]>=limits[limit]:raise BudgetExceeded('项目'+('图片' if kind=='image' else '文字/视觉/搜索')+'调用次数已到上限。')
            if limits['max_usd'] is not None:
                if estimate is None or snapshot['unknown_estimates']:raise BudgetExceeded('已启用项目金额上限，但存在未知调用估算；请先核对，不能当成零费用继续。')
                if Decimal(snapshot['known_committed_estimate_usd'])+Decimal(estimate)>Decimal(limits['max_usd']):raise BudgetExceeded('项目总费用预留将超过金额上限。')
            row={'call_id':call_id,'kind':kind,'status':'reserved','estimate_usd':estimate,'actual_usd':None,'usage':None,'created_at':time.time()}
            db.execute('INSERT INTO production_budget_calls VALUES (?,?,?)',(self.pid,call_id,json.dumps(row)))
            return dict(row,dispatch_allowed=True)

    def _update(self, call_id, operation):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            source=db.execute('SELECT document FROM production_budget_calls WHERE project_id=? AND call_id=?',(self.pid,call_id)).fetchone()
            if not source:raise ValueError('项目中不存在这个调用预留。')
            row=json.loads(source[0]);operation(row);row['updated_at']=time.time()
            db.execute('UPDATE production_budget_calls SET document=? WHERE project_id=? AND call_id=?',(json.dumps(row),self.pid,call_id))
            return row

    def finish(self, call_id, usage=None, actual=None):
        actual=_money(actual)
        if usage is not None and (not isinstance(usage,dict) or len(json.dumps(usage))>262144):raise ValueError('调用usage格式无效或过大。')
        def done(row):
            if row['status'] in ('released','rejected'):raise ValueError('已释放或拒绝的预留不能标为成功；请核对原调用。')
            if row.get('actual_usd') is not None and actual is not None and row['actual_usd']!=actual:raise ValueError('实际金额已记录，变更须明确核对账单。')
            row['status']='returned'
            if usage is not None:row['usage']=usage
            if actual is not None:row['actual_usd']=actual
        return self._update(call_id,done)

    def fail(self, call_id, outcome='unknown'):
        if outcome not in ('not_sent','rejected','unknown'):raise ValueError('调用失败结果分类无效。')
        def failed(row):
            if row['status']=='released' and outcome!='not_sent':raise ValueError('未发送而释放的调用不能重新占用额度，请创建新的尝试编号。')
            if row['status']=='rejected' and outcome!='rejected':raise ValueError('已明确拒绝的调用不能自动改判，请保留原记录。')
            if row['status']=='unknown' and outcome!='unknown':raise ValueError('未知请求不能自动释放或改判，请先明确核对。')
            if row['status']=='returned':raise ValueError('已有服务返回，不能自动释放为未发送。')
            row['status']={'not_sent':'released','rejected':'rejected','unknown':'unknown'}[outcome]
        return self._update(call_id,failed)

    def reconcile(self, call_id, *, outcome, evidence, actual=None):
        if outcome not in ('returned','not_sent','rejected') or not isinstance(evidence,str) or not evidence.strip() or len(evidence)>2000:raise ValueError('核对结果需要明确分类与证据说明。')
        actual=_money(actual)
        def resolved(row):
            if row['status']!='unknown':raise ValueError('仅结果未知的调用需要此核对入口。')
            row.update(status={'returned':'returned','not_sent':'released','rejected':'rejected'}[outcome],reconciliation={'evidence':evidence,'at':time.time(),'outcome':outcome})
            if actual is not None:row['actual_usd']=actual
        return self._update(call_id,resolved)
