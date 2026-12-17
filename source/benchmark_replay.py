from code_assets import code_asset
"""Offline selector diagnostics; never changes historical experimental endpoints."""
import hashlib,json
from pathlib import Path
from acceptance import validate_assessment,image_fingerprint,criteria_digest,CONTRACT_VERSION
from production_quality import choose_candidate,rework_stop_reason


def replay(root):
    root=Path(root);manifest=json.loads((root/'manifest.json').read_text('utf-8'));rows=[]
    for entry in manifest['entries']:
        pid=entry['project_id'];path=root/'data'/pid/'task.json';raw=path.read_bytes();work=json.loads(raw)
        task={'artifacts':[],'visual_reviews':[]};warnings=[];stops=[]
        for artifact in work['artifacts']:
            data=(root/'data/projects'/pid/artifact['file']).read_bytes()
            if hashlib.sha256(data).hexdigest()!=artifact['sha256']:raise ValueError('历史候选指纹不符：'+pid)
            ident=str(artifact['index']);task['artifacts'].append(dict(id=ident,sha256=artifact['sha256'],pixel_sha256=image_fingerprint(data)['pixel_sha256']))
            record=next((r['assessment'] for r in work['reviews'] if r['index']==artifact['index']),None)
            if record:
                expected=record.get('expected_criteria');fingerprint=record.get('candidate_fingerprint',{})
                if expected and fingerprint.get('file_sha256')==artifact['sha256']:
                    parsed=validate_assessment(record,expected)
                    task['visual_reviews'].append(dict(artifact_id=ident,candidate_sha256=artifact['sha256'],candidate_pixel_sha256=fingerprint.get('pixel_sha256'),assessment=json.dumps(record),expected_criteria=expected,criteria_digest=criteria_digest(expected),review_contract_version=CONTRACT_VERSION,validation=parsed['validation']))
                else:warnings.append('review_binding_unverified:'+ident)
            if reason:=rework_stop_reason(task):stops.append(dict(after_candidate=ident,reason=reason))
        selected=choose_candidate(task)
        final=json.loads((root/'results'/f'{pid}.json').read_text('utf-8'))['final']
        rows.append(dict(**entry,source_task_sha256=hashlib.sha256(raw).hexdigest(),historical_final=final['index'],
            selector=selected,selection_differs=bool(selected and selected['artifact_id']!=str(final['index'])),
            observed_prefix_stop_signals=stops,warnings=warnings))
    return dict(schema=1,kind='supplemental_offline_diagnostic',historical_root=str(root.resolve()),
        historical_manifest_sha256=hashlib.sha256((root/'manifest.json').read_bytes()).hexdigest(),
        selector_source_sha256=hashlib.sha256(code_asset('production_quality.py').read_bytes()).hexdigest(),
        original_endpoints_unchanged=True,model_calls=0,quality_thresholds_approved=False,rows=rows,
        limits=['仅重放当时记录，不使用后续盲评判断','没有重现生产的真实调用顺序或编辑底图','不得回扣实际调用、耗时、费用或改写原实验结论'])
