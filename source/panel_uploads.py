"""Resumable, bounded local panel uploads. No model execution or selection.

Public methods accept identifiers and small base64 chunks, never client paths.
Finished reports and failed import receipts are retained for reconnect/replay.
"""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import time
import unicodedata
import uuid

from design_inputs import IMAGE_EXTENSIONS, MAX_SOURCE_BYTES, import_design_images
from production_store import _process_state, execution_owner_alive

CHUNK_BYTES = 65536
MAX_PENDING = 48
MAX_PROJECT_UPLOADS = 256
MAX_PENDING_BYTES = 256 * 1024 * 1024
MAX_PROJECT_BYTES = 1024 * 1024 * 1024
_ID = re.compile(r'[a-f0-9]{32}\Z')
_BAD_NAME = re.compile(r'[<>:"/\\|?*]')
_DEVICES = re.compile(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|\Z)', re.I)


def _filename(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 180:
        raise ValueError('图片文件名须为1～180字，不含路径。')
    name = unicodedata.normalize('NFC', value)
    if (name != name.strip() or name.endswith('.') or name.startswith('.') or
            _BAD_NAME.search(name) or _DEVICES.match(name) or
            any(unicodedata.category(c).startswith('C') for c in name)):
        raise ValueError('图片文件名包含路径、控制符或不支持的特殊名称。')
    if Path(name).suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError('只能上传支持的位图文件。')
    return name


def _hash(path):
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


class PanelUploads:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS panel_uploads ('
                'id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL, '
                'declared_bytes INTEGER NOT NULL, document TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS panel_upload_chunks ('
                'upload_id TEXT NOT NULL, offset INTEGER NOT NULL, byte_count INTEGER NOT NULL, '
                'sha256 TEXT NOT NULL, PRIMARY KEY(upload_id, offset))')

    def _row(self, db, pid, upload_id):
        if not isinstance(upload_id, str) or not _ID.fullmatch(upload_id):
            raise ValueError('上传编号无效。')
        value = db.execute('SELECT document FROM panel_uploads WHERE id=? AND project_id=?', (upload_id, pid)).fetchone()
        if not value:
            raise ValueError('未找到属于此项目的上传。')
        return json.loads(value[0])

    @staticmethod
    def _save(db, row):
        row['updated_at'] = time.time()
        db.execute('UPDATE panel_uploads SET status=?,document=? WHERE id=? AND project_id=?',
            (row['status'], json.dumps(row, ensure_ascii=False), row['upload_id'], row['project_id']))

    def _path(self, pid, upload_id, leaf):
        if not _ID.fullmatch(upload_id) or leaf != Path(leaf).name:
            raise ValueError('上传暂存路径无效。')
        root = self.store.directory(pid)
        relative = Path('panel-uploads') / upload_id / leaf
        current = root
        for piece in relative.parts:
            current = current / piece
            if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
                raise ValueError('上传暂存路径不能使用符号链接或目录联接。')
        return self.store.file(pid, relative.as_posix())

    def begin(self, pid, filename, size):
        self.store.get(pid)
        name = _filename(filename)
        if type(size) is not int or not 1 <= size <= MAX_SOURCE_BYTES:
            raise ValueError('单张上传须为1字节～40 MiB。')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute('SELECT status,declared_bytes FROM panel_uploads WHERE project_id=?', (pid,)).fetchall()
            if len(rows) >= MAX_PROJECT_UPLOADS:
                raise ValueError('项目已保留256次上传记录；不会自动删除原输入，请另建项目。')
            pending = [row for row in rows if row[0] in ('pending', 'finishing')]
            if len(pending) >= MAX_PENDING:
                raise ValueError('项目最多保留48个待上传；请先完成现有上传。')
            if sum(row[1] for row in pending) + size > MAX_PENDING_BYTES:
                raise ValueError('项目待上传总量超过256 MiB，请分批完成。')
            if sum(row[1] for row in rows) + size > MAX_PROJECT_BYTES:
                raise ValueError('项目保留上传总量超过1 GiB；原文件不会自动清理，请另建项目。')
            ident = uuid.uuid4().hex
            path = self._path(pid, ident, 'payload.part')
            path.parent.mkdir(parents=True, exist_ok=False)
            row = {'upload_id': ident, 'project_id': pid, 'filename': name, 'size': size,
                'offset': 0, 'status': 'pending', 'created_at': time.time()}
            db.execute('INSERT INTO panel_uploads VALUES (?,?,?,?,?)',
                (ident, pid, 'pending', size, json.dumps(row, ensure_ascii=False)))
        return {'upload_id': ident, 'chunk_bytes': CHUNK_BYTES, 'offset': 0}

    def chunk(self, pid, upload_id, offset, data_b64):
        self.store.get(pid)
        if type(offset) is not int or offset < 0:
            raise ValueError('上传偏移须为非负整数。')
        if not isinstance(data_b64, str) or not data_b64 or len(data_b64) > ((CHUNK_BYTES + 2) // 3) * 4:
            raise ValueError('每块须为非空base64，解码后最多64 KiB。')
        try:
            data = base64.b64decode(data_b64, validate=True)
        except (ValueError, TypeError):
            raise ValueError('上传块base64无效。') from None
        if not data or len(data) > CHUNK_BYTES:
            raise ValueError('每块须为1字节～64 KiB。')
        sha = hashlib.sha256(data).hexdigest()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._row(db, pid, upload_id)
            if offset + len(data) > row['size']:
                raise ValueError('上传块超过声明的文件长度。')
            path = self._path(pid, upload_id, 'payload.part')
            prior = db.execute('SELECT byte_count,sha256 FROM panel_upload_chunks WHERE upload_id=? AND offset=?', (upload_id, offset)).fetchone()
            if prior:
                if tuple(prior) != (len(data), sha):
                    raise ValueError('此偏移已有不同内容，不能覆盖原上传块。')
                if not path.is_file():
                    raise ValueError('已记录的上传块文件缺失，请核对暂存文件。')
                with path.open('rb') as stream:
                    stream.seek(offset)
                    if stream.read(len(data)) != data:
                        raise ValueError('已记录的上传块被外部修改，不能覆盖。')
                return {'offset': row['offset']}
            if row['status'] != 'pending' or offset != row['offset']:
                raise ValueError('上传偏移或状态不一致；请从返回的offset继续。')
            length = path.stat().st_size if path.exists() else 0
            if length < offset or length > offset + len(data):
                raise ValueError('上传暂存长度与记录不符，请核对原文件。')
            mode = 'r+b' if path.exists() else 'xb'
            with path.open(mode) as stream:
                stream.seek(offset)
                existing = stream.read(len(data)) if mode == 'r+b' else b''
                if existing != data[:len(existing)]:
                    raise ValueError('中断前暂存块与重试内容不同，不能覆盖。')
                stream.seek(offset + len(existing))
                stream.write(data[len(existing):])
                stream.flush()
                os.fsync(stream.fileno())
            row['offset'] = offset + len(data)
            db.execute('INSERT INTO panel_upload_chunks VALUES (?,?,?,?)', (upload_id, offset, len(data), sha))
            self._save(db, row)
        return {'offset': row['offset']}

    def finish(self, pid, upload_id):
        self.store.get(pid)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._row(db, pid, upload_id)
            if row['status'] in ('finished', 'failed'):
                return copy.deepcopy(row['report'])
            if row['offset'] != row['size']:
                raise ValueError('上传尚未达到声明长度，请继续上传；未导入候选。')
            if row['status'] == 'finishing' and execution_owner_alive({'owner_identity': row.get('owner_identity')}) is not False:
                raise ValueError('此上传正在解析，请稍后重试；不会重复创建候选。')
            path = self._path(pid, upload_id, 'payload.part')
            if not path.is_file() or path.stat().st_size != row['size']:
                raise ValueError('上传暂存文件缺失或长度改变，请核对；未导入候选。')
            # Verify every durable chunk before importing, not only file size.
            with path.open('rb') as stream:
                for position, count, expected in db.execute('SELECT offset,byte_count,sha256 FROM panel_upload_chunks WHERE upload_id=? ORDER BY offset', (upload_id,)):
                    stream.seek(position)
                    if hashlib.sha256(stream.read(count)).hexdigest() != expected:
                        raise ValueError('上传暂存块被外部修改，未导入候选。')
            sha = _hash(path)
            if row.get('source_sha256') and row['source_sha256'] != sha:
                raise ValueError('原上传内容与已保留回执不一致，不能覆盖。')
            retained = self._path(pid, upload_id, 'original' + Path(row['filename']).suffix.lower())
            if retained.exists():
                if retained.stat().st_size != row['size'] or _hash(retained) != sha:
                    raise ValueError('已保留的原上传文件被修改，不能覆盖。')
            else:
                temporary = self._path(pid, upload_id, 'retain-' + uuid.uuid4().hex + '.tmp')
                with path.open('rb') as source, temporary.open('xb') as target:
                    for chunk in iter(lambda: source.read(1024 * 1024), b''):
                        target.write(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                temporary.rename(retained)
            row.update(status='finishing', source_sha256=sha,
                retained_file=retained.relative_to(self.store.directory(pid)).as_posix(),
                owner_identity={'pid': os.getpid(), 'started': _process_state(os.getpid())[1]})
            self._save(db, row)
        try:
            report = import_design_images(self.store, pid, [retained])
            # Client filename is display metadata only; it never reaches a path.
            if report['added']:
                by_id = {item['id']: item for item in report['added']}
                def names(doc):
                    for candidate in doc.get('design_inputs', []):
                        if candidate['id'] in by_id:
                            candidate.update(name=row['filename'], panel_upload_id=upload_id)
                            by_id[candidate['id']].update(name=row['filename'], panel_upload_id=upload_id)
                self.store.change(pid, names)
            ok = bool(report['added'] or report['duplicates']) and not report['errors']
            report.update(upload_id=upload_id, filename=row['filename'], ok=ok,
                status='finished' if ok else 'failed', source_sha256=row['source_sha256'])
        except Exception as exc:
            report = {'added': [], 'duplicates': [], 'skipped': [],
                'errors': [{'path': row['filename'], 'reason': str(exc)[:1500]}],
                'upload_id': upload_id, 'filename': row['filename'], 'ok': False,
                'status': 'failed', 'source_sha256': row['source_sha256']}
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = self._row(db, pid, upload_id)
            if current['status'] in ('finished', 'failed'):
                return copy.deepcopy(current['report'])
            current.update(status=report['status'], report=copy.deepcopy(report))
            self._save(db, current)
        return report
