"""Bounded Image API SSE decoding, without retries or untrusted text logging.

Official generation/edit contracts checked 2026-10-30:
https://developers.openai.com/api/reference/resources/images/generation-streaming-events
https://developers.openai.com/api/reference/resources/images/edit-streaming-events
"""
import base64
import json
import time

from errors import ProviderError

MAX_IMAGE_BYTES = 24 * 1024 * 1024
MAX_EVENT_BYTES = 34 * 1024 * 1024
MAX_STREAM_BYTES = 140 * 1024 * 1024
MAX_EVENTS = 64
MAX_STREAM_SECONDS = 180
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def _invalid(stage):
    return ProviderError('图片流未返回完整可用的最终图片；过程预览不是成品，请先核对服务记录。',
                         code='invalid_response', stage=stage, outcome='unknown')


def _decode(value, stage):
    if not isinstance(value, str) or len(value) > MAX_EVENT_BYTES:
        raise _invalid(stage)
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        raise _invalid(stage) from None
    if not data.startswith(PNG_SIGNATURE) or len(data) > MAX_IMAGE_BYTES:
        raise _invalid(stage)
    return data


def read_image_response(response, on_partial=None, *, stage='image'):
    """Read one existing HTTP response; accept SSE or same-request JSON.

    A relay can ignore stream=true and return its normal JSON final result.
    This is parsed on the same response, never by a second charged request.
    Preview callbacks are best effort and cannot discard a paid final image.
    """
    deadline = time.monotonic() + MAX_STREAM_SECONDS
    first = response.readline(MAX_EVENT_BYTES + 1)
    if not isinstance(first, bytes) or len(first) > MAX_EVENT_BYTES:
        raise _invalid(stage)
    if first.lstrip().startswith(b'{'):
        raw = first + response.read(MAX_EVENT_BYTES + 1 - len(first))
        if len(raw) > MAX_EVENT_BYTES:
            raise _invalid(stage)
        try:
            result = json.loads(raw)
            data = _decode(result['data'][0]['b64_json'], stage)
        except (ValueError, TypeError, KeyError, IndexError):
            raise _invalid(stage) from None
        usage = result.get('usage', {})
        return data, usage if isinstance(usage, dict) else {}

    total = 0
    event_bytes = 0
    events = 0
    name = ''
    fields = []
    seen = set()
    prefix = 'image_edit' if stage == 'edit' else 'image_generation'

    def parse_event():
        nonlocal events
        if not fields:
            return None
        events += 1
        if events > MAX_EVENTS:
            raise _invalid(stage)
        raw = b'\n'.join(fields)
        if raw == b'[DONE]':
            raise _invalid(stage)
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            raise _invalid(stage) from None
        if not isinstance(value, dict):
            raise _invalid(stage)
        kind = value.get('type', name)
        if not isinstance(kind, str) or (name and value.get('type') and name != kind):
            raise _invalid(stage)
        if kind == prefix + '.completed':
            data = _decode(value.get('b64_json'), stage)
            usage = value.get('usage', {})
            return data, usage if isinstance(usage, dict) else {}
        if kind == 'error' or kind.endswith('.failed') or value.get('error'):
            raise _invalid(stage)
        if kind == prefix + '.partial_image':
            index = value.get('partial_image_index')
            if type(index) is int and 0 <= index < 3 and (not seen or index > max(seen)):
                seen.add(index)
                try:
                    image = _decode(value.get('b64_json'), stage)
                except ProviderError:
                    return None  # A damaged optional preview must not lose the final.
                if callable(on_partial):
                    try:
                        on_partial(image, index)
                    except Exception:
                        pass
        return None

    line = first
    while line:
        if time.monotonic() > deadline:
            raise _invalid(stage)
        total += len(line)
        event_bytes += len(line)
        if total > MAX_STREAM_BYTES or event_bytes > MAX_EVENT_BYTES:
            raise _invalid(stage)
        line = line.rstrip(b'\r\n')
        if not line:
            result = parse_event()
            if result is not None:
                return result
            fields = []
            name = ''
            event_bytes = 0
        elif line.startswith(b'data:'):
            fields.append(line[5:].lstrip(b' '))
        elif line.startswith(b'event:'):
            try:
                name = line[6:].strip().decode('ascii')
            except UnicodeError:
                raise _invalid(stage) from None
        line = response.readline(MAX_EVENT_BYTES + 1)
        if not isinstance(line, bytes) or len(line) > MAX_EVENT_BYTES:
            raise _invalid(stage)
    result = parse_event()
    if result is not None:
        return result
    raise _invalid(stage)
