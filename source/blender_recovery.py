"""Explicit, fingerprinted continuation of a recovered owned scene."""
import hashlib
import json
from pathlib import Path


def recovery_file(root):
    path = Path(root) / 'recovery.json'
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding='utf-8'))
    if set(value) != {'schema', 'blend', 'sha256', 'scene', 'review_status'} or value['schema'] != 1:
        raise ValueError('Invalid recovery manifest')
    source = Path(value['blend']).resolve()
    if source.suffix.lower() != '.blend' or not source.is_file():
        raise ValueError('Recovery BLEND missing')
    if hashlib.sha256(source.read_bytes()).hexdigest() != value['sha256']:
        raise ValueError('Recovery BLEND fingerprint mismatch')
    if not isinstance(value['scene'], str) or not value['scene']:
        raise ValueError('Recovery scene required')
    if value['review_status'] not in ('rejected_recovery_startpoint', 'unreviewed_recovery_startpoint'):
        raise ValueError('Recovery is not acceptance')
    return value


def process_status(owned, active, queued, failed, reported):
    if isinstance(owned,dict) and owned.get('ownership')=='unknown':return 'needs_reconciliation'
    if active and not owned:
        return 'needs_reconciliation'
    if not owned:
        return 'closed'
    if reported in ('failed','needs_reconciliation'):
        return reported
    if active or queued:
        return 'executing'
    if reported in ('preparing', 'internal_review', 'failed'):
        return reported
    return 'failed' if failed else 'idle'
