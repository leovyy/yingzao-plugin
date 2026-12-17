"""Budgeted set-quality closure shared by configured and connected executors.

All checkpoints live with the original project. A model recommendation never
locks an asset or completes a human review. Unknown outcomes are never retried.
"""
import copy
import hashlib
import time

from acceptance import validate_assessment
from production_quality import candidate_evidence


def set_policy(store,pid,candidate_count):
    if type(candidate_count) is not int or not 1<=candidate_count<=4:raise ValueError('每件初选候选须为1～4张。')
    def save(doc):
        lease=store.execution_lease(pid)
        if lease and (lease['status']!='active' or lease['owner']!=getattr(store._execution_local,'owner',None)):
            raise ValueError('项目已有执行者，请先核对原步骤，再调整候选策略。')
        if candidate_count>1+doc['settings']['reworks']:raise ValueError('初选候选不能超过当前每件图片预算（1＋自动返工次数）。请先明确调整预算。')
        if any(row['status']=='running' for row in doc['runs']):raise ValueError('当前步骤执行中，请等待保存后再调整候选策略。')
        doc['quality_policy']={'schema':1,'candidate_count':candidate_count,'selection':'verified_non_regression'}
        store.event(doc,'每件初选候选设为'+str(candidate_count)+'张；共用已有图片预算，未增加额度。')
    store.change(pid,save)
    return {'project_id':pid,'candidate_count':candidate_count,'model_calls':0}


def generated_count(project, asset):
    runs = {row['id'] for row in project['runs'] if row['input_revision']==project['input_revision']}
    generated=len({row['artifact_id'] for row in asset['versions']
                   if row.get('artifact_id') and row.get('run_id') in runs})
    # An imported starting candidate consumes the initial slot too. Otherwise
    # each new rework would gain an unintended extra image on the next resume.
    imported=any(row.get('source')=='human' and not row.get('artifact_id') for row in asset['versions'])
    connected=sum(row['asset_id']==asset['id'] and row['input_revision']==project['input_revision']
        and row['status'] not in ('prepared','not_sent') for row in project.get('connected_image_jobs',[]))
    return generated+int(imported)+connected


def _evidence(version):
    return candidate_evidence({'visual_reviews':[dict(row,artifact_id=version['id'])
        for row in version.get('visual_reviews',[])]},dict(version,id=version['id']))


def _correction(review, aid):
    if review.get('kind')=='quality_closure':return review['corrections'].get(aid,'')
    if review.get('kind')=='set_review_batch':
        return '\n'.join(row['correction'] for row in review['suggested_corrections'] if aid in row['asset_ids'])
    parsed = validate_assessment(review['assessment'],review['expected_criteria'])
    return parsed.get('suggested_correction','')


def _checkpoint(store, pid, key, **values):
    def save(doc):
        doc.setdefault('quality_attempts',{}).setdefault(key,{}).update(values,updated_at=time.time())
    store.change(pid,save)


def _review_quality(runner,pid):
    from aesthetic_direction import digest
    project=runner.store.get(pid);records=[];corrections={};affected=set();missing=[]
    for asset in project['assets']:
        if asset['locked']:continue
        version=next((row for row in asset['versions'] if row['id']==asset['current_version']),{})
        if not project.get('quality_policy') and not version.get('quality_reviews'):continue
        if any(row.get('deferred_after_recovery') for row in version.get('quality_reviews',[])):
            missing.append('incomplete');continue
        if not runner.guard(pid):return
        record=runner.review_aesthetics(pid,asset['id'])
        if not record:
            missing.append('incomplete');continue
        records.append(record)
        if record['status']=='not_satisfied':
            affected.add(asset['id'])
            corrections[asset['id']]=validate_assessment(record['assessment'],record['expected_criteria']).get('suggested_correction','')
    set_review=runner.review_set(pid) if len(project['assets'])>=2 else None
    if set_review and set_review['quality_status']=='not_satisfied':
        for aid in set_review.get('affected_asset_ids',[]):
            affected.add(aid);corrections[aid]=corrections.get(aid,'')+'\n'+_correction(set_review,aid)
    statuses=missing+[row['status'] for row in records]+([set_review['quality_status']] if set_review else [])
    if len(project['assets'])>=2 and not set_review:statuses.append('incomplete')
    return {'kind':'quality_closure','quality_status':'not_satisfied' if affected else
                next((state for state in ('incomplete','uncertain') if state in statuses),'satisfied'),
            'snapshot_digest':digest({'set':(set_review or {}).get('snapshot_digest'),
                'aesthetics':[row['snapshot_digest'] for row in records]}),
            'affected_asset_ids':sorted(affected),'corrections':corrections,'advisory_only':True}


def _aesthetic_evidence(store,project,asset,version):
    from aesthetic_review import current_review
    record=current_review(store,project,asset)
    if not record:return None
    return candidate_evidence({'visual_reviews':[dict(record,artifact_id=version['id'])]},dict(version,id=version['id']))


def optimize_set(runner, pid):
    from production_engine import selected_version
    from delivery_validation import inspect_asset
    store=runner.store;project=store.get(pid)
    if project['settings']['mode']!='live' or not project['settings']['review']:return
    if any(not selected_version(a) or selected_version(a).get('demo') or
           selected_version(a).get('stale') or a['state'] in ('draft','uncertain') for a in project['assets']):return
    while runner.guard(pid):
        review=_review_quality(runner,pid)
        if not review or review['quality_status']!='not_satisfied':return review
        changed=False
        for aid in review.get('affected_asset_ids',[]):
            if not runner.guard(pid):return
            project=store.get(pid);asset=store.asset(project,aid);before=copy.deepcopy(selected_version(asset))
            if asset['locked']:continue
            remaining=1+project['settings']['reworks']-max(1,generated_count(project,asset))
            correction=_correction(review,aid).strip()
            if remaining<=0 or not correction:continue
            key=hashlib.sha256((review['snapshot_digest']+aid+before['id']).encode()).hexdigest()
            # A retained started/failed checkpoint needs reconciliation or an
            # explicit new request. Resume cannot replay a paid/unknown call.
            if key in project.get('quality_attempts',{}):continue
            inspected=inspect_asset(store,project,asset)
            protected={row['check_id'] for row in inspected['checks'] if row['status']=='satisfied'}
            old_evidence=_evidence(before)
            old_aesthetic=_aesthetic_evidence(store,project,asset,before)
            _checkpoint(store,pid,key,status='started',asset_id=aid,source_version_id=before['id'],
                        snapshot_digest=review['snapshot_digest'],correction=correction)
            try:
                if not runner._generate(pid,asset=asset,correction=correction,auto_reworks=remaining-1):
                    _checkpoint(store,pid,key,status='retained_failure');continue
                runner.process_asset(pid,aid)
                latest=store.get(pid);new_asset=store.asset(latest,aid)
                if latest.get('layout_preset',{}).get('enabled'):
                    from layout_contracts import enforce_binding
                    enforce_binding(store,pid,aid)
                new_asset=store.asset(store.get(pid),aid)
                if runner._needs_review(store.get(pid),new_asset,selected_version(new_asset)):
                    runner.review_existing(pid,aid)
                runner.review_aesthetics(pid,aid)
                latest=store.get(pid);new_asset=store.asset(latest,aid);after=selected_version(new_asset)
                new_evidence=_evidence(after);checked=inspect_asset(store,latest,new_asset)
                current_ok={row['check_id'] for row in checked['checks'] if row['status']=='satisfied'}
                regression=not protected <= current_ok or not new_evidence
                if old_evidence:
                    regression=regression or new_evidence is None or old_evidence['criteria']!=new_evidence['criteria'] or not old_evidence['satisfied']<=new_evidence['satisfied']
                new_aesthetic=_aesthetic_evidence(store,latest,new_asset,after)
                if old_aesthetic:
                    regression=regression or not new_aesthetic or old_aesthetic['criteria']!=new_aesthetic['criteria'] or not old_aesthetic['satisfied']<=new_aesthetic['satisfied']
                if regression:
                    def restore(doc):
                        row=store.asset(doc,aid)
                        if not row['locked'] and row['current_version']==after['id']:
                            row.update(current_version=before['id'],state=asset['state'])
                            store.event(doc,row['name']+'：返工未保留已有合格项，恢复原候选；新返回保留在版本历史。')
                    store.change(pid,restore)
                    _checkpoint(store,pid,key,status='regression_retained',candidate_version_id=after['id'])
                else:
                    changed=True
                    _checkpoint(store,pid,key,status='candidate_saved',candidate_version_id=after['id'])
            except Exception as exc:
                _checkpoint(store,pid,key,status='needs_attention',error=str(exc)[:1000])
                # Provider unknowns, exhausted budgets and local failures all
                # preserve their original run state and never trigger replay.
                raise
        if not changed:return review
    return None
