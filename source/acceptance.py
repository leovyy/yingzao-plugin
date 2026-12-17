"""Version-bound advisory reviews. A review attempt is never human approval.

The checklist is owned by the caller, not invented by the reviewing model.
An applicable *incomplete* attempt suppresses automatic duplicate requests,
while its status remains incomplete and cannot satisfy a delivery gate.
"""
import hashlib
import io
import json
import time

CONTRACT_VERSION = 2
STATUSES = frozenset(('satisfied', 'not_satisfied', 'uncertain'))


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def build_criteria(prompt, requirements=None):
    """Build stable IDs from original intent and separately retained hard rules."""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000:
        raise ValueError('验收原始意图不能为空，且最多32000字。')
    if requirements is None:
        requirements = []
    if not isinstance(requirements, (list, tuple)) or len(requirements) > 24:
        raise ValueError('验收要求最多24条。')
    rows = [('intent', prompt.strip())]
    for item in requirements:
        if not isinstance(item, str) or not item.strip() or len(item) > 3200:
            raise ValueError('验收要求须为非空文字，且每条最多3200字。')
        rows.append(('user_requirement', item.strip()))
    return [{'criterion_id': 'c_' + _digest([source, index, value])[:20],
             'requirement': value, 'source': source}
            for index, (source, value) in enumerate(rows)]


def normalize_criteria(criteria):
    if not isinstance(criteria, (list, tuple)) or not 1 <= len(criteria) <= 32:
        raise ValueError('验收清单须包含1至32项。')
    rows = []
    seen = set()
    for item in criteria:
        if not isinstance(item, dict):
            raise ValueError('验收清单条目格式无效。')
        ident, rule = item.get('criterion_id'), item.get('requirement')
        if (not isinstance(ident, str) or not ident or len(ident) > 100 or ident in seen
                or not isinstance(rule, str) or not rule.strip() or len(rule) > 32000):
            raise ValueError('验收清单ID重复、要求为空或格式无效。')
        seen.add(ident)
        source = item.get('source', 'user_requirement')
        if not isinstance(source, str) or len(source) > 100:
            raise ValueError('验收清单来源无效。')
        rows.append({'criterion_id': ident, 'requirement': rule.strip(), 'source': source})
    return rows


def criteria_digest(criteria):
    return _digest(normalize_criteria(criteria))


def image_fingerprint(data):
    """File integrity and decoded RGBA content identities are separate.

    PNG re-encoding can change file SHA without changing any visible/alpha
    pixels. Decode failure has no content identity and never passes a gate.
    """
    if not isinstance(data, bytes):
        raise ValueError('图片指纹需要字节内容。')
    result = {'file_sha256': hashlib.sha256(data).hexdigest(), 'pixel_sha256': None,
              'size': None, 'decoded': False}
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            pixels = image.convert('RGBA')
            digest = hashlib.sha256()
            digest.update(str(pixels.size).encode('ascii'))
            digest.update(pixels.tobytes())
            # Colour interpretation can change without changing sample bytes.
            # Compression/text chunks do not affect this content identity.
            profile = image.info.get('icc_profile')
            rendering = {key: image.info.get(key) for key in ('gamma', 'srgb', 'chromaticity')}
            rendering['icc_profile_sha256'] = hashlib.sha256(profile).hexdigest() if isinstance(profile, bytes) else None
            rendering['orientation'] = image.getexif().get(274)
            digest.update(_digest(rendering).encode('ascii'))
            result.update(pixel_sha256=digest.hexdigest(), size=list(pixels.size), decoded=True)
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        pass
    return result


def _object(raw):
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        raise ValueError('审稿不是JSON对象。')
    value = raw.strip()
    if value.startswith('```') and value.endswith('```'):
        value = '\n'.join(value.splitlines()[1:-1])
    result = json.loads(value)
    if not isinstance(result, dict):
        raise ValueError('审稿不是JSON对象。')
    return result


def validate_assessment(raw, expected, *, truncated=False):
    """Validate coverage against trusted expected IDs; never trust model metadata."""
    expected = normalize_criteria(expected)
    errors = []
    try:
        value = _object(raw)
    except (ValueError, TypeError):
        value = {}
        errors.append('invalid_json')
    if truncated:
        errors.append('truncated_response')
    previous = value.get('validation')
    if value.get('contract_version') == CONTRACT_VERSION and isinstance(previous, dict) and previous.get('complete') is False:
        # Sanitising malformed rows must not erase the original failure. This
        # only downgrades a result; model-supplied metadata can never grant pass.
        errors.append('reported_incomplete')
        errors.extend(item for item in previous.get('errors', []) if isinstance(item, str))
    mapping = {row['criterion_id']: row for row in expected}
    supplied = value.get('criteria')
    if not isinstance(supplied, list) or len(supplied) > 64:
        supplied = []
        errors.append('invalid_criteria')
    rows = []
    seen = set()
    for item in supplied:
        if not isinstance(item, dict):
            errors.append('invalid_criterion')
            continue
        ident = item.get('criterion_id')
        if not isinstance(ident, str) or ident not in mapping:
            errors.append('unknown_criterion')
            continue
        if ident in seen:
            errors.append('duplicate_criterion:' + ident)
            continue
        seen.add(ident)
        status, evidence = item.get('status'), item.get('evidence')
        if not isinstance(status, str) or status not in STATUSES:
            errors.append('invalid_status:' + ident)
            status = 'uncertain'
        if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 2400:
            errors.append('invalid_evidence:' + ident)
            evidence = ''
        rows.append(dict(mapping[ident], status=status, evidence=evidence.strip()))
    missing = [row['criterion_id'] for row in expected if row['criterion_id'] not in seen]
    errors.extend('missing_criterion:' + ident for ident in missing)
    complete = not errors
    status = ('incomplete' if not complete else
              'not_satisfied' if any(row['status'] == 'not_satisfied' for row in rows) else
              'uncertain' if any(row['status'] == 'uncertain' for row in rows) else 'satisfied')
    summary = value.get('summary', '')
    correction = value.get('suggested_correction', '')
    issues = value.get('issues', [])
    result = {'contract_version': CONTRACT_VERSION, 'expected_criteria': expected,
              'criteria_digest': criteria_digest(expected),
              'summary': summary[:4000] if isinstance(summary, str) else '',
              'criteria': rows,
              'issues': [issue[:1500] for issue in issues[:32] if isinstance(issue, str)] if isinstance(issues, list) else [],
              'suggested_correction': correction[:1500] if isinstance(correction, str) else '',
              'validation': {'complete': complete, 'status': status,
                             'errors': list(dict.fromkeys(errors)), 'missing_ids': missing},
              'advisory_only': True}
    if not complete:
        # Preserve provider text for diagnosis, not an instruction to execute.
        raw_text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        result['raw_assessment'] = raw_text[:100000]
    return result


def make_review_record(assessment, candidate_bytes, reference_images=None, *, criteria=None,
                       context=None):
    """Bind an attempted review, including an incomplete one, to exact inputs."""
    references = list(reference_images or [])
    try:
        parsed = _object(assessment)
    except (ValueError, TypeError):
        parsed = {}
    expected = normalize_criteria(criteria if criteria is not None else parsed.get('expected_criteria'))
    validated = validate_assessment(assessment, expected)
    fingerprint = image_fingerprint(candidate_bytes)
    reference_fingerprints = [image_fingerprint(data) for data in references]
    return {'assessment': assessment if isinstance(assessment, str) else json.dumps(assessment, ensure_ascii=False),
            'review_contract_version': CONTRACT_VERSION, 'advisory_only': True,
            'candidate_sha256': fingerprint['file_sha256'],
            'candidate_pixel_sha256': fingerprint['pixel_sha256'],
            'candidate_size': fingerprint['size'],
            'reference_hashes': [row['file_sha256'] for row in reference_fingerprints],
            'reference_pixel_hashes': [row['pixel_sha256'] for row in reference_fingerprints],
            'expected_criteria': expected, 'criteria_digest': criteria_digest(expected),
            'validation': validated['validation'], 'context': dict(context or {}), 'reviewed_at': time.time()}


def review_applies(record, candidate_bytes, reference_images=None, *, criteria=None, context=None):
    """Whether this attempt belongs here, not whether its conclusion is passing."""
    if not isinstance(record, dict) or record.get('review_contract_version') != CONTRACT_VERSION:
        return False
    fingerprint = image_fingerprint(candidate_bytes)
    if not fingerprint['decoded'] or record.get('candidate_pixel_sha256') != fingerprint['pixel_sha256']:
        return False
    references = [image_fingerprint(data) for data in (reference_images or [])]
    if any(not row['decoded'] for row in references):
        return False
    if record.get('reference_pixel_hashes') != [row['pixel_sha256'] for row in references]:
        return False
    try:
        expected = criteria if criteria is not None else record.get('expected_criteria')
        if record.get('criteria_digest') != criteria_digest(expected):
            return False
    except (TypeError, ValueError):
        return False
    if context is not None and record.get('context') != dict(context):
        return False
    return isinstance(record.get('validation'), dict)


def needs_review(reviews, candidate_bytes, reference_images=None, *, criteria=None, context=None):
    return not any(review_applies(record, candidate_bytes, reference_images,
                                  criteria=criteria, context=context) for record in (reviews or []))


def review_status(record):
    """Only a complete current contract can ever report satisfied."""
    if (not isinstance(record, dict) or record.get('review_contract_version') != CONTRACT_VERSION
            or not isinstance(record.get('candidate_pixel_sha256'), str)):
        return 'incomplete'
    expected = record.get('expected_criteria')
    try:
        if record.get('criteria_digest') != criteria_digest(expected):
            return 'incomplete'
        return validate_assessment(record.get('assessment'), expected)['validation']['status']
    except (TypeError, ValueError):
        return 'incomplete'
