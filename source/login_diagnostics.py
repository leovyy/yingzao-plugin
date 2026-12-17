"""Persist only finite, credential-free login diagnostics for local support.

Messages and arbitrary upstream content are deliberately excluded. Saving is
best effort: a filesystem problem must never replace the actual login error.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import uuid

from chatgpt_auth import (
    AUTH_CODES, AUTH_STAGES, AUTH_OPERATIONS, OAUTH_CODES, RESPONSE_SHAPES, _safe_auth_request_id,
)

MAX_BYTES = 16 * 1024
FILENAME = 'chatgpt-login-diagnostic.json'
MODES = frozenset(('normal', 'standard_reconnect'))


def _reparse_or_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0)
        & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
    )


def _directory(path):
    info = path.lstat()
    if _reparse_or_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError('Diagnostic directory must be a local directory.')


def _paths(root, create_logs=False):
    # abspath normalizes spelling without following a symlink, unlike resolve.
    base = Path(os.path.abspath(os.fspath(root)))
    for parent in reversed((base, *base.parents)):
        _directory(parent)
    folder = base / 'logs'
    if create_logs:
        try:
            folder.mkdir()
        except FileExistsError:
            pass
    _directory(folder)
    target = folder / FILENAME
    try:
        info = target.lstat()
    except FileNotFoundError:
        pass
    else:
        if _reparse_or_link(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError('Diagnostic file must be a regular file.')
    return base, folder, target


def _known(value, choices, default=None):
    return value if isinstance(value, str) and value in choices else default


def _fields(value):
    if not isinstance(value, dict):
        raise ValueError('Diagnostic must be a structured mapping.')
    status = value.get('http_status')
    if type(status) is not int or not 100 <= status <= 599:
        status = None
    return {
        'stage': _known(value.get('stage'), AUTH_STAGES, 'oauth'),
        'code': _known(value.get('code'), AUTH_CODES, 'authentication'),
        'http_status': status,
        'oauth_code': _known(value.get('oauth_code'), OAUTH_CODES),
        'request_id': _safe_auth_request_id(value.get('request_id')),
        'response_shape': _known(value.get('response_shape'), RESPONSE_SHAPES),
        'retryable': value.get('retryable') is True and status is not None and 500 <= status <= 599,
        'operation': _known(value.get('operation'), AUTH_OPERATIONS),
    }


def _timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value
    ):
        raise ValueError('Diagnostic timestamp is invalid.')
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(timezone.utc).isoformat(timespec='seconds')


def make_login_diagnostic(diagnostic, mode='normal'):
    """Create the same finite record for the live UI and persistent storage."""
    value = _fields(diagnostic)
    value['mode'] = _known(mode, MODES, 'normal')
    value['recorded_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
    return value


def save_login_diagnostic(root, diagnostic, mode='normal'):
    """Atomically replace the last safe diagnostic; never save raw messages."""
    temporary = None
    base = None
    try:
        value = make_login_diagnostic(diagnostic, mode)
        if diagnostic.get('recorded_at') is not None:
            value['recorded_at'] = _timestamp(diagnostic['recorded_at'])
        payload = (json.dumps(value, ensure_ascii=True, indent=2) + '\n').encode('utf-8')
        if len(payload) > MAX_BYTES:
            return False
        base, folder, target = _paths(root, create_logs=True)
        temporary = folder / ('.chatgpt-login-diagnostic-' + uuid.uuid4().hex + '.tmp')
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
        descriptor = os.open(temporary, flags, 0o600)
        with os.fdopen(descriptor, 'wb') as output:
            output.write(payload)
            output.flush()
        # Recheck both directories and the destination before replacement.
        _paths(base)
        os.replace(temporary, target)
        return True
    except Exception:
        return False
    finally:
        if temporary is not None:
            try:
                _paths(base)
                temporary.unlink(missing_ok=True)
            except Exception:
                pass


def load_login_diagnostic(root):
    """Read a bounded file and re-filter every field before returning it."""
    try:
        _, _, target = _paths(root)
        info = target.lstat()
        if info.st_size > MAX_BYTES:
            return None
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
        descriptor = os.open(target, flags)
        with os.fdopen(descriptor, 'rb') as source:
            opened = os.fstat(source.fileno())
            if _reparse_or_link(opened) or not stat.S_ISREG(opened.st_mode) or opened.st_size > MAX_BYTES:
                return None
            raw = source.read(MAX_BYTES)
            if os.fstat(source.fileno()).st_size > MAX_BYTES:
                return None
        value = json.loads(raw)
        result = _fields(value)
        result['mode'] = _known(value.get('mode'), MODES, 'normal')
        result['recorded_at'] = _timestamp(value.get('recorded_at'))
        return result
    except Exception:
        return None
