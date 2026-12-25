"""Transactional project state. Images are immutable, executions are never replayed.

Worker updates and human edits share SQLite transactions. An output made from
an older revision is retained in history but cannot replace the current result.
"""
import copy
from contextlib import contextmanager
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
import threading
import uuid

IDENT = re.compile(r'[a-f0-9]{32}\Z')
ROLES = {'layout': '布局参考', 'style': '风格参考', 'identity': '主体参考', 'target': '待修改图片', 'reference': '参考图片'}
KINDS = {'icon': '图标', 'panel': '面板', 'button': '按钮', 'text': '文字', 'illustration': '插画'}
MAX_PROJECT_ASSETS = 256
MAX_PROJECT_REFERENCES = 64


def _process_state(pid):
    """Read process liveness/creation without sending any signal on Windows."""
    if not isinstance(pid,int) or pid<=0:return False,None
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:return (False,None) if ctypes.get_last_error()==87 else (None,None)
        try:
            code=wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)):return None,None
            if code.value!=259:return False,None
            values=[wintypes.FILETIME() for _ in range(4)]
            if kernel.GetProcessTimes(handle,*[ctypes.byref(v) for v in values]):
                return True,(values[0].dwHighDateTime<<32)|values[0].dwLowDateTime
            return True,None
        finally:kernel.CloseHandle(handle)
    try:
        os.kill(pid,0)
        start=None
        path=Path('/proc')/str(pid)/'stat'
        if path.is_file():start=path.read_text().rsplit(')',1)[1].split()[19]
        return True,start
    except ProcessLookupError:return False,None
    except (PermissionError,OSError):return None,None


def execution_owner_alive(lease):
    identity=lease.get('owner_identity') if lease else None
    if not isinstance(identity,dict):return None
    alive,started=_process_state(identity.get('pid'))
    if alive is True and identity.get('started') is not None and started is not None and identity['started']!=started:
        return False
    return alive


def identifier(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise ValueError('项目或素材编号无效。')
    return value


def text(value, limit, label):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\x00' in value:
        raise ValueError(label + '不能为空，且最多 ' + str(limit) + ' 字。')
    return value.strip()


def _target_size(value, label):
    """Exact delivery/design pixels, independent of model generation limits."""
    if value == 'auto':
        return value
    if not isinstance(value, str):
        raise ValueError(label + '尺寸格式无效。')
    dimensions = re.fullmatch(r'\s*(\d{1,5})\s*[xX×]\s*(\d{1,5})\s*', value)
    if not dimensions or any(not 1 <= int(n) <= 8192 for n in dimensions.groups()):
        raise ValueError(label + '宽高须为1～8192像素；生成尺寸另按服务能力设置。')
    return 'x'.join(str(int(n)) for n in dimensions.groups())


def asset_spec(value):
    from output_size import normalize_size
    if not isinstance(value, dict):
        raise ValueError('素材条目无效。')
    kind = value.get('kind', 'icon')
    if kind not in KINDS:
        raise ValueError('请选择有效的素材类型。')
    requirements = value.get('requirements', [])
    if not isinstance(requirements, list) or len(requirements) > 12:
        raise ValueError('每件素材最多 12 条要求。')
    refs = value.get('reference_ids', [])
    if not isinstance(refs, list) or len(refs) > 4 or any(not isinstance(ref, str) for ref in refs) or len(set(refs)) != len(refs):
        raise ValueError('每件素材最多指定 4 张不同参考图。')
    refs = [identifier(item) for item in refs]
    transparent = value.get('transparent', kind in ('icon', 'button'))
    if type(transparent) is not bool:
        raise ValueError('透明背景设置无效。')
    generation_size = normalize_size(value.get('size', value.get('generation_size', '1024x1024')))
    delivery_size = _target_size(value.get('delivery_size', generation_size), '交付')
    fit_policy = value.get('fit_policy', 'none')
    if fit_policy not in ('none', 'contain') or (fit_policy == 'contain' and
            (kind != 'illustration' or transparent or delivery_size == 'auto')):
        raise ValueError('等比适配只用于明确尺寸的不透明整页设计图。')
    output_scope=value.get('output_scope','auto')
    if output_scope not in ('auto','single_asset','whole_page_redesign','page_set','region_edit'):raise ValueError('本件交付范围无效。')
    animation={}
    if 'motion_sheet' in value:
        from creative_delivery import contract as motion_contract
        animation['motion_sheet']=motion_contract(value['motion_sheet'])
    if 'animation' in value:
        from sprite_animation import contract
        animation['animation']=contract(value['animation'])
    if 'particles' in value:
        from blender_particle_backend import contract as particle_contract
        animation['particles']=particle_contract(value['particles'])
    return {**animation, 'name': text(value.get('name'), 80, '素材名称'),
            'prompt': text(value.get('prompt'), 3200, '素材描述'),
            'size': generation_size, 'generation_size': generation_size, 'delivery_size': delivery_size,
            'kind': kind, 'transparent': transparent, 'output_scope':output_scope,
            'requirements': [text(item, 300, '素材要求') for item in requirements],
            'reference_ids': refs, 'fit_policy': fit_policy}


class ProductionStore:
    @staticmethod
    def upgrade_document(document):
        """Read compatibility; a normal transaction persists added aliases later."""
        document['settings'].setdefault('design_size', 'auto')
        document['settings'].setdefault('expected_asset_count', None)
        for key,value in (('image_backend','api'),('model_backend','blender'),('vfx_backend','sprite')):
            document['settings'].setdefault(key,value)
        document['settings'].setdefault('prompt_mode','compiled')
        document['settings'].setdefault('organize_prompt',True)
        if document['settings'].get('vfx_backend')=='blender_particles':
            from sprite_animation import contract
            for item in document.get('assets',[]):
                item.setdefault('animation',contract({'loop':False}))
        for asset in document.get('assets', []):
            asset.setdefault('generation_size', asset.get('size', '1024x1024'))
            asset.setdefault('delivery_size', asset.get('size', '1024x1024'))
            asset.setdefault('fit_policy', 'none')
        return document

    def __init__(self, data_root):
        self._execution_local=threading.local()
        self.root = Path(data_root).resolve() / 'projects'
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'projects.sqlite3'
        with self.connect() as connection:
            connection.execute('CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, updated REAL NOT NULL, document TEXT NOT NULL)')
            connection.execute('CREATE TABLE IF NOT EXISTS execution_leases (project_id TEXT PRIMARY KEY, '
                               'owner TEXT NOT NULL, backend TEXT NOT NULL, status TEXT NOT NULL, '
                               'sticky INTEGER NOT NULL, updated REAL NOT NULL)')
            connection.execute('BEGIN IMMEDIATE')
            if 'owner_identity' not in {row[1] for row in connection.execute('PRAGMA table_info(execution_leases)')}:
                connection.execute('ALTER TABLE execution_leases ADD COLUMN owner_identity TEXT')

    def execution_lease(self, pid):
        with self.connect() as connection:
            row=connection.execute('SELECT owner,backend,status,sticky,updated,owner_identity FROM execution_leases WHERE project_id=?',
                                   (identifier(pid),)).fetchone()
        if not row:return None
        result=dict(zip(('owner','backend','status','sticky','updated','owner_identity'),row))
        result['owner_identity']=json.loads(result['owner_identity']) if result['owner_identity'] else None
        return result

    @contextmanager
    def execution_scope(self, owner):
        previous=getattr(self._execution_local,'owner',None)
        self._execution_local.owner=owner
        try:yield
        finally:self._execution_local.owner=previous

    def acquire_execution(self, pid, owner, backend, *, sticky=False):
        if not isinstance(owner,str) or not 1<=len(owner)<=160 or backend not in ('host_session','configured_api'):
            raise ValueError('执行租约标识或来源无效。')
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT id FROM projects WHERE id=?',(identifier(pid),)).fetchone():
                raise ValueError('未找到素材项目。')
            row=connection.execute('SELECT owner,status,sticky,backend,owner_identity FROM execution_leases WHERE project_id=?',(pid,)).fetchone()
            if row and row[0]!=owner and row[1]=='active':
                identity=json.loads(row[4]) if row[4] else None
                if execution_owner_alive({'owner_identity':identity}) is False:
                    document=json.loads(connection.execute('SELECT document FROM projects WHERE id=?',(pid,)).fetchone()[0])
                    if not any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in document['runs']):
                        connection.execute('DELETE FROM execution_leases WHERE project_id=?',(pid,));row=None
            if row and (row[0]!=owner or row[1]!='active' or row[3]!=backend):
                raise ValueError('项目已有执行者或结果待核对；请先暂停并核对原执行，不能切换模型后端重复执行。')
            identity={'pid':os.getpid(),'started':_process_state(os.getpid())[1]}
            connection.execute('INSERT OR REPLACE INTO execution_leases (project_id,owner,backend,status,sticky,updated,owner_identity) VALUES (?,?,?,?,?,?,?)',
                (pid,owner,backend,'active',int(sticky or bool(row and row[2])),time.time(),json.dumps(identity)))
        return self.execution_lease(pid)

    def assert_execution_owner(self, pid, owner):
        lease=self.execution_lease(pid)
        if not lease or lease['owner']!=owner or lease['status']!='active':
            raise ValueError('当前执行权已失效，请先核对项目。')

    def release_execution(self, pid, owner, *, uncertain=False, force=False):
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row=connection.execute('SELECT owner,sticky FROM execution_leases WHERE project_id=?',(identifier(pid),)).fetchone()
            if not row or row[0]!=owner:return False
            if uncertain:
                connection.execute('UPDATE execution_leases SET status=?,sticky=1,updated=? WHERE project_id=?',
                                   ('needs_reconciliation',time.time(),pid))
            elif force or not row[1]:
                connection.execute('DELETE FROM execution_leases WHERE project_id=? AND owner=?',(pid,owner))
            return True

    def clear_resolved_execution(self, pid):
        lease=self.execution_lease(pid)
        if lease and lease['backend']=='host_session':
            jobs=self.root.parent/'host-jobs'/'jobs.sqlite3'
            if jobs.is_file():
                connection=sqlite3.connect(jobs.as_uri()+'?mode=ro',uri=True,timeout=5)
                try:
                    rows=connection.execute('SELECT document FROM jobs WHERE run_id=?',(lease['owner'],)).fetchall()
                finally:connection.close()
                records=[json.loads(row[0]) for row in rows]
                if any(row['status'] in ('pending','claimed','dispatched','uncertain') or
                       row['status']=='completed' and not row.get('materialized') for row in records):
                    raise ValueError('宿主仍有未核对或未回填的模型作业，请在原宿主桥恢复；未释放执行权。')
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row=connection.execute('SELECT document FROM projects WHERE id=?',(identifier(pid),)).fetchone()
            if not row:raise ValueError('未找到素材项目。')
            doc=json.loads(row[0])
            if any(r['status']=='running' or r['status']=='uncertain' and not r.get('resolved') for r in doc['runs']):
                raise ValueError('仍有执行中或未知请求，不能释放执行权。')
            connection.execute("DELETE FROM execution_leases WHERE project_id=? AND status='needs_reconciliation'",(pid,))

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.db, timeout=15)
        connection.execute('PRAGMA busy_timeout=15000')
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def directory(self, pid):
        return self.root / identifier(pid)

    def file(self, pid, relative):
        if not isinstance(relative, str) or '\\' in relative or ':' in relative:
            raise ValueError('项目文件记录无效。')
        parts = Path(relative)
        if parts.is_absolute() or any(part in ('.', '..') for part in parts.parts):
            raise ValueError('项目文件必须在项目目录中。')
        base = self.directory(pid).resolve()
        result = (base / parts).resolve()
        if result == base or base not in result.parents:
            raise ValueError('项目文件不在项目目录中。')
        return result

    def create(self, requirement='', title=None, *, project_id=None):
        if not isinstance(requirement, str) or len(requirement) > 12000:
            raise ValueError('系统需求最多 12000 字。')
        if title is None:
            with self.connect() as counter:
                counter.execute('BEGIN IMMEDIATE')
                counter.execute('CREATE TABLE IF NOT EXISTS project_counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL)')
                row=counter.execute("SELECT value FROM project_counters WHERE name='title'").fetchone()
                titles=[json.loads(r[0]).get('title','') for r in counter.execute('SELECT document FROM projects')]
                number=max(row[0] if row else 0,max((int(t) for t in titles if t.isdecimal()),default=0))+1
                counter.execute("INSERT OR REPLACE INTO project_counters VALUES ('title', ?)",(number,));title=str(number)
        pid = identifier(project_id) if project_id is not None else uuid.uuid4().hex
        document = {'schema': 1, 'id': pid, 'title': text(title, 80, '项目名称'),
                    'requirement': requirement, 'input_revision': 1, 'created_at': time.time(),
                    'updated_at': time.time(), 'phase': 'draft', 'pause_requested': False,
                    'attachments': [], 'assets': [], 'runs': [], 'research': [], 'review_policy':'agent',
                    'design_versions': [], 'design_version': None, 'style': '',
                    'settings': {'mode': 'demo', 'review': True, 'reworks': 1,'prompt_mode':'compiled','organize_prompt':False,
                                 'make_design': True, 'pause_after_design': False,
                                 'process_transparency': True, 'search_query': '', 'search_enabled':True, 'research_rounds': 2, 'auto_tools': True,'delivery':'auto',
                                 'design_size': 'auto', 'expected_asset_count': None,'image_backend':'api','model_backend':'blender','vfx_backend':'sprite'},
                    'events': []}
        with self.connect() as connection:
            connection.execute('INSERT INTO projects VALUES (?, ?, ?)', (pid, document['updated_at'], json.dumps(document, ensure_ascii=False)))
        return document

    def get(self, pid):
        with self.connect() as connection:
            row = connection.execute('SELECT document FROM projects WHERE id=?', (identifier(pid),)).fetchone()
        if not row:
            raise ValueError('未找到素材项目。')
        document=self.upgrade_document(json.loads(row[0]))
        document['settings'].setdefault('auto_tools',True)
        document['settings'].setdefault('search_enabled',True)
        document['settings'].setdefault('delivery','auto')
        return document

    def list(self,include_deleted=False):
        with self.connect() as connection:
            rows = connection.execute('SELECT document FROM projects ORDER BY updated DESC LIMIT 200').fetchall()
        documents=[self.upgrade_document(json.loads(row[0])) for row in rows]
        return documents if include_deleted else [row for row in documents if not row.get('deleted_at')]

    def delete_project(self,pid):
        def remove(doc):
            if any(run.get('status')=='running' or run.get('status')=='uncertain' and not run.get('resolved') for run in doc['runs']):raise ValueError('请先暂停并核对进行中或结果未知的请求，再删除项目。')
            doc['deleted_at']=time.time();self.event(doc,'项目已移入回收站；文件和账本保留。')
        return self.change(pid,remove)

    def restore_project(self,pid):return self.change(pid,lambda doc:doc.pop('deleted_at',None))

    def change(self, pid, operation):
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT document FROM projects WHERE id=?', (identifier(pid),)).fetchone()
            if not row:
                raise ValueError('未找到素材项目。')
            document = self.upgrade_document(json.loads(row[0]))
            # 同一时钟刻度内可连续收到多张回图。让每次提交都能使工作台的旧快照失效。
            previous=document.get('updated_at',0)
            operation(document)
            document['updated_at'] = max(time.time(), math.nextafter(previous, math.inf))
            connection.execute('UPDATE projects SET updated=?, document=? WHERE id=?',
                               (document['updated_at'], json.dumps(document, ensure_ascii=False), pid))
        return document

    @staticmethod
    def asset(document, aid):
        for asset in document['assets']:
            if asset['id'] == aid:
                return asset
        raise ValueError('未找到这件素材。')

    @staticmethod
    def event(document, message):
        document['events'].append({'at': time.time(), 'message': str(message)[:1000]})
        document['events'] = document['events'][-250:]

    def update_input(self, pid, *, requirement, title, style, settings):
        if not isinstance(requirement, str) or len(requirement) > 12000:
            raise ValueError('系统需求最多 12000 字。')
        if not isinstance(style, str) or len(style) > 1000:
            raise ValueError('统一风格最多 1000 字。')
        clean = self.settings(settings)
        def update(doc):
            changed = any((doc['requirement'] != requirement, doc['title'] != title,
                           doc['style'] != style, doc['settings'] != clean))
            if not changed:
                return
            content_changed = (doc['requirement'] != requirement or doc['style'] != style or
                               doc['settings']['mode'] != clean['mode'] or
                               doc['settings']['design_size'] != clean['design_size'] or any(doc['settings'].get(k)!=clean[k] for k in ('image_backend','model_backend','vfx_backend')))
            execution_changed = doc['settings'] != clean
            doc.update(requirement=requirement, title=text(title, 80, '项目名称'), style=style, settings=clean)
            if execution_changed and any(run['status'] == 'running' for run in doc['runs']):
                doc['pause_requested'] = True
            if not content_changed:
                self.event(doc, '执行设置已保存；调整暂停点或返工上限不重新生成已有设计图。')
                return
            from frozen_asset_source import verify
            for asset in doc['assets']:
                verify(self,doc,asset)
            if any(run['status'] == 'running' for run in doc['runs']):
                doc['pause_requested'] = True
            doc['input_revision'] += 1
            # Keep human-approved items, but mark other results stale explicitly.
            for asset in doc['assets']:
                if not asset['locked'] and not asset.get('frozen_source'):
                    asset['revision'] += 1
                    asset['state'] = 'draft'
            doc['design_version'] = None
            self.event(doc, '项目设置已修改；未锁定或未明确冻结来源的素材需要重新执行，原结果保留在版本中。')
        return self.change(pid, update)

    @staticmethod
    def settings(value):
        if not isinstance(value, dict):
            raise ValueError('项目设置无效。')
        clean = copy.deepcopy(value)
        # Older host tasks persisted a legacy route alias in their settings.
        legacy_route = clean.pop('route', None)
        if legacy_route is not None:
            aliases = {'host': 'host_session', 'host_session': 'host_session', 'configured_api': 'configured_api'}
            route = aliases.get(legacy_route) if isinstance(legacy_route, str) else None
            if route is None or clean.get('execution_backend', route) != route:
                raise ValueError('项目保存的执行路线不一致。')
            clean.setdefault('execution_backend', route)
        clean.setdefault('application_execution','legacy_internal_v1')
        clean.setdefault('target_profile',{})
        if clean['application_execution'] not in ('legacy_internal_v1','internal_api_v1','codex_external_v1'):raise ValueError('未知应用执行后端。')
        if not isinstance(clean['target_profile'],dict) or len(json.dumps(clean['target_profile']))>16000:raise ValueError('目标格式契约无效。')
        clean.setdefault('title_animation',None)
        if clean['title_animation'] is not None:
            from title_animation import contract
            clean['title_animation']=contract(clean['title_animation'])
        clean.setdefault('prompt_mode','compiled');clean.setdefault('organize_prompt',True)
        if clean['prompt_mode'] not in ('original','compiled') or type(clean['organize_prompt']) is not bool:raise ValueError('提示词方式无效。')
        clean.setdefault('design_only',False)
        clean.setdefault('design_only',False)
        clean.setdefault('design_only',False)
        clean.setdefault('auto_tools',True)
        clean.setdefault('search_enabled',True)
        clean.setdefault('delivery','auto')
        clean.setdefault('design_size','auto')
        clean.setdefault('expected_asset_count',None)
        for key,value in (('image_backend','api'),('model_backend','blender'),('vfx_backend','sprite')):
            clean.setdefault(key,value)
        from open_source_tools import IMAGE_BACKENDS,MODEL_BACKENDS,VFX_BACKENDS
        if clean['image_backend'] not in IMAGE_BACKENDS or clean['model_backend'] not in MODEL_BACKENDS or clean['vfx_backend'] not in VFX_BACKENDS:
            raise ValueError('开源工具后端选择无效。')
        if clean['delivery'] not in ('auto','images','model3d','vfx'):raise ValueError('交付类型无效。')
        expected = {'mode', 'review', 'reworks', 'make_design', 'pause_after_design', 'process_transparency', 'search_query', 'research_rounds', 'auto_tools','search_enabled','delivery', 'design_size', 'expected_asset_count','image_backend','model_backend','vfx_backend','design_only','prompt_mode','organize_prompt'}
        expected.update(('title_animation','application_execution','target_profile'))
        # Plugin routing metadata survives create/read/revise round trips.
        for key in ('execution_backend','requires_image_generation'):
            if key in clean:expected.add(key)
        if clean.get('execution_backend','host_session') not in ('host_session','configured_api'):
            raise ValueError('未知插件执行后端。')
        if 'requires_image_generation' in clean and type(clean['requires_image_generation']) is not bool:
            raise ValueError('requires_image_generation须为布尔值。')
        if set(clean) != expected or clean['mode'] not in ('demo', 'live'):
            raise ValueError('项目执行设置无效。')
        clean['design_size'] = _target_size(clean['design_size'], '设计图')
        count = clean['expected_asset_count']
        if count is not None and (type(count) is not int or not 1 <= count <= MAX_PROJECT_ASSETS):
            raise ValueError('预期素材总数须为1～' + str(MAX_PROJECT_ASSETS) + '件，或留空。')
        for key in ('review', 'make_design', 'pause_after_design', 'process_transparency', 'auto_tools','search_enabled','design_only'):
            if type(clean[key]) is not bool:
                raise ValueError('项目开关无效。')
        if type(clean['reworks']) is not int or not 0 <= clean['reworks'] <= 5:
            raise ValueError('每件素材最多自动返工 0～5 次。')
        if type(clean['research_rounds']) is not int or not 1 <= clean['research_rounds'] <= 5:
            raise ValueError('资料补充最多 1～5 轮。')
        if not isinstance(clean['search_query'], str) or len(clean['search_query']) > 300:
            raise ValueError('公开搜索词最多 300 字。')
        return clean

    def add_images(self, pid, images, role='reference', *, grounded_source_id=None):
        from PIL import Image,ImageOps
        if role not in ROLES:
            raise ValueError('图片用途无效。')
        images = list(images)
        if not images or len(images) > 12:
            raise ValueError('一次添加 1～12 张图片。')
        if grounded_source_id is not None and len(images) != 1:
            raise ValueError('参考观察须逐份绑定到原始附件。')
        pending = []
        total = 0
        for image in images:
            if not isinstance(image, Image.Image) or max(image.size) > 8192 or min(image.size) < 1:
                raise ValueError('图片边长须在 1～8192 像素。')
            image=ImageOps.exif_transpose(image)
            total += image.width * image.height
            if total > 48000000:
                raise ValueError('本次图片总计超过 4800 万像素。')
            output = io.BytesIO()
            image.convert('RGBA' if 'A' in image.getbands() or 'transparency' in image.info else 'RGB').save(output, format='PNG',**({'icc_profile':image.info['icc_profile']} if image.info.get('icc_profile') else {}))
            data = output.getvalue()
            if len(data) > 5 * 1024 * 1024:
                raise ValueError('参考图转为 PNG 后超过 5 MiB；请先压缩，未自动缩放原图。')
            digest = hashlib.sha256(data).hexdigest()
            name = 'references/' + digest + '.png'
            target = self.file(pid, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                # Same pixels have the same canonical encoded bytes. Unique tmp
                # avoids collision when an import and a paste arrive together.
                # Keep the atomic filename short: hash + UUID exceeded MAX_PATH
                # even when the final hash.png still fit a valid project path.
                tmp = target.with_name(uuid.uuid4().hex + '.tmp')
                tmp.write_bytes(data)
                tmp.replace(target)
            thumb_name = 'thumbnails/reference-' + digest + '.png'
            thumb_path = self.file(pid, thumb_name)
            if not thumb_path.is_file():
                thumb_path.parent.mkdir(parents=True, exist_ok=True)
                thumb = image.convert('RGBA')
                thumb.thumbnail((64, 48))
                thumb.save(thumb_path)
            pending.append({'id': uuid.uuid4().hex, 'file': name, 'role': role,
                            'sha256': digest, 'size': list(image.size), 'thumbnail': thumb_name})
        def add(doc):
            seen = {row['sha256'] for row in doc['attachments']}
            rows = [row for row in pending if row['sha256'] not in seen and not seen.add(row['sha256'])]
            if len(doc['attachments']) + len(rows) > MAX_PROJECT_REFERENCES:
                raise ValueError('一个项目最多保存 ' + str(MAX_PROJECT_REFERENCES) + ' 张需求图片。')
            if rows:
                doc['attachments'].extend(rows)
                doc['input_revision'] += 1
                if any(run['status'] == 'running' for run in doc['runs']):doc['pause_requested'] = True
                self.event(doc, '已添加需求图片；图片随项目保存。')
            if grounded_source_id is not None:
                attachment = next(row for row in doc['attachments'] if row['sha256'] == pending[0]['sha256'])
                links = doc.setdefault('grounded_reference_bindings', {})
                if grounded_source_id not in links:
                    doc.setdefault('grounded_reference_ids', []).append(grounded_source_id)
                    links[grounded_source_id] = attachment['id']
                if rows:
                    doc.setdefault('grounded_only_attachment_ids', []).append(attachment['id'])
        return self.change(pid, add)

    def attachment(self, pid, ref_id, *, role=None, remove=False):
        def update(doc):
            row = next((item for item in doc['attachments'] if item['id'] == ref_id), None)
            if row is None:
                raise ValueError('未找到参考图片。')
            if remove:
                doc['attachments'].remove(row)
                for asset in doc['assets']:
                    if ref_id in asset['reference_ids']:
                        asset['reference_ids'].remove(ref_id)
                        if not asset['locked']:
                            asset['revision'] += 1
                            asset['state'] = 'draft'
            else:
                if role not in ROLES:
                    raise ValueError('图片用途无效。')
                row['role'] = role
                row['role_source'] = 'human'
            doc['input_revision'] += 1
        return self.change(pid, update)

    def add_asset(self, pid, spec):
        clean = asset_spec(spec)
        def add(doc):
            if len(doc['assets']) >= MAX_PROJECT_ASSETS:
                raise ValueError('每个项目最多 ' + str(MAX_PROJECT_ASSETS) + ' 件素材。')
            known = {row['id'] for row in doc['attachments']}
            if not set(clean['reference_ids']) <= known:
                raise ValueError('素材引用的图片已不存在。')
            doc['assets'].append(dict(clean, id=uuid.uuid4().hex, revision=1, locked=False,
                                      state='draft', current_version=None, versions=[]))
        return self.change(pid, add)

    def edit_asset(self, pid, aid, spec, expected_revision):
        clean = asset_spec(spec)
        def edit(doc):
            row = self.asset(doc, aid)
            if row['locked']:
                raise ValueError('素材已锁定，请先解锁。')
            if row.get('frozen_source') and any(row.get(key)!=value for key,value in clean.items()):
                raise ValueError('该素材明确保留原来源；需先显式解除冻结再修改。')
            if row['revision'] != expected_revision:
                raise ValueError('这件素材已更新，请重新选中后编辑。')
            if not set(clean['reference_ids']) <= {r['id'] for r in doc['attachments']}:
                raise ValueError('素材引用的图片已不存在。')
            if any(row.get(key) != value for key, value in clean.items()):
                timing_only=all(key in ('animation','particles') or row.get(key)==value for key,value in clean.items())
                row.setdefault('spec_history', []).append({key: copy.deepcopy(row.get(key)) for key in clean})
                row['spec_history'] = row['spec_history'][-20:]
                row.update(clean, revision=row['revision'] + 1, state='review' if timing_only and row['current_version'] else 'draft')
                self.event(doc, row['name'] + '已修改；后续只更新此素材，原结果保留。')
        return self.change(pid, edit)

    def lock_asset(self, pid, aid, locked, *, expected_version=None, expected_sha256=None, accept_visible_differences=False):
        def update(doc):
            row = self.asset(doc, aid)
            if expected_version is not None and row['current_version']!=expected_version:
                raise ValueError('当前采用版本已变化，请刷新并查看新图后再接受。')
            from model_workflow import wants_model,current_model
            if locked and wants_model(doc) and not current_model(doc,row):raise ValueError('只有设计图尚未完成模型；请先确认设计图并执行Blender建模。')
            from model_workflow import delivery_check as check_model
            if locked and wants_model(doc):check_model(self,doc,row)
            from vfx_workflow import wants_vfx,delivery_check
            if locked and wants_vfx(doc):delivery_check(self,doc,row)
            if locked and not row['current_version']:
                raise ValueError('请先生成或导入素材，再验收锁定。')
            if locked and row['state'] == 'draft':
                raise ValueError('要求已更新，请先生成／导入结果，或明确切回要验收的旧版本。')
            if locked:
                from delivery_validation import validate_delivery, require_delivery
                report = validate_delivery(self, doc, [aid], allow_demo=True)
                inspected = report['assets'][0]
                if accept_visible_differences and inspected['blocking'] and all(c['overridable'] for c in inspected['blocking']):
                    self.record_delivery_deviations(row, inspected, '人工查看并接受了此版本的交付差异。')
                    report = validate_delivery(self, doc, [aid], allow_demo=True)
                checks = require_delivery(report)
                inspected = checks['assets'][0]
                if 'animation' in inspected:
                    row['human_animation_approval']={'manifest_sha256':inspected['animation']['manifest_sha256'],'at':time.time()}
                if expected_sha256 is not None and inspected['artifact_sha256']!=expected_sha256:
                    raise ValueError('当前图片内容已变化，请刷新并查看新图后再接受。')
                row['human_approval'] = {'version_id': row['current_version'],
                    'artifact_sha256': inspected['artifact_sha256'], 'at': time.time(),
                    'technical_status': inspected['technical_status'], 'review_status': inspected['visual']['status']}
            row['locked'] = bool(locked)
            row['revision'] += 1  # Invalidate any in-flight publication as well.
            row['state'] = 'approved' if locked else 'review'
            self.event(doc, row['name'] + ('：人工验收并锁定。' if locked else '：已解锁。'))
        return self.change(pid, update)

    def accept_delivery_deviations(self, pid, aids, reason):
        """Explicit acceptance of visible specification differences, not approval.

        A subsequent ordinary human approval is still required. Missing/corrupt
        or externally altered files are never eligible for an override.
        """
        reason = text(reason, 1000, '接受差异的说明')
        aids = list(dict.fromkeys(aids))
        if not aids:
            raise ValueError('请选择需要接受交付差异的素材。')
        def update(doc):
            if any(run['status'] == 'running' or run['status'] == 'uncertain' and not run.get('resolved') for run in doc['runs']):
                raise ValueError('请先等待当前步骤结束并核对未知结果，再接受交付差异。')
            from delivery_validation import validate_delivery
            report = validate_delivery(self, doc, aids, allow_demo=True)
            if any(not check['overridable'] for row in report['assets'] for check in row['blocking']):
                raise ValueError('文件缺失、损坏或外部修改不能通过接受交付差异跳过，请重新导入。')
            if not report['issues']:
                raise ValueError('这些素材没有待接受的交付规格差异。')
            for inspected in report['assets']:
                if not inspected['blocking']:
                    continue
                row = self.asset(doc, inspected['asset_id'])
                self.record_delivery_deviations(row, inspected, reason)
                self.event(doc, row['name'] + '：已明确接受当前文件的交付规格差异；尚需人工确认完成。')
        return self.change(pid, update)

    @staticmethod
    def record_delivery_deviations(row, inspected, reason):
        acceptance = {'version_id': inspected['version_id'], 'artifact_sha256': inspected['artifact_sha256'],
            'contract_digest': inspected['contract_digest'], 'check_ids': [c['check_id'] for c in inspected['blocking']],
            'differences': copy.deepcopy(inspected['blocking']), 'reason': reason, 'actor': 'human', 'at': time.time()}
        row.setdefault('delivery_deviation_history', []).append(copy.deepcopy(acceptance))
        row['delivery_deviation_acceptance'] = acceptance

    def complete_all(self, pid, completed=True):
        """Validate and mark the whole set atomically; never partially approve it."""
        def update(doc):
            if not doc['assets']:raise ValueError('还没有素材清单，请先开始任务。')
            if any(run['status']=='running' or run['status']=='uncertain' and not run.get('resolved') for run in doc['runs']):
                raise ValueError('请先暂停并等待当前步骤结束，核对结果未知的请求，再确认整套产出。')
            pending=[row['name'] for row in doc['assets'] if not row['current_version'] or row['state'] in ('draft','running','uncertain')]
            from model_workflow import wants_model,current_model
            if completed and wants_model(doc):pending=list(dict.fromkeys(pending+[row['name'] for row in doc['assets'] if not current_model(doc,row)]))
            from model_workflow import delivery_check as check_model
            if completed and wants_model(doc):
                for row in doc['assets']:check_model(self,doc,row)
            from vfx_workflow import wants_vfx,delivery_check
            if completed and wants_vfx(doc):
                for row in doc['assets']:delivery_check(self,doc,row)
            if completed and pending:raise ValueError('以下素材尚未完成，整套未确认：'+ '、'.join(pending))
            if completed:
                from delivery_validation import validate_delivery, require_delivery
                checks = require_delivery(validate_delivery(self, doc, allow_demo=True))
                for inspected in checks['assets']:
                    row = self.asset(doc, inspected['asset_id'])
                    if 'animation' in inspected:
                        row['human_animation_approval']={'manifest_sha256':inspected['animation']['manifest_sha256'],'at':time.time()}
                    row['human_approval'] = {'version_id': row['current_version'],
                        'artifact_sha256': inspected['artifact_sha256'], 'at': time.time(),
                        'technical_status': inspected['technical_status'], 'review_status': inspected['visual']['status']}
            for row in doc['assets']:
                if row['locked']==bool(completed):continue
                row['locked']=bool(completed);row['revision']+=1
                row['state']='approved' if completed else 'review'
            self.event(doc,'整套产出已人工确认完成；后续自动返工跳过。' if completed else '已取消整套完成标记。')
        return self.change(pid,update)

    def remove_asset(self, pid, aid):
        def remove(doc):
            row = self.asset(doc, aid)
            if row['locked']:
                raise ValueError('请先解锁，再从清单移除。')
            if any(run['status'] == 'running' for run in doc['runs']):
                raise ValueError('请先暂停并等待当前步骤完成。')
            doc['assets'].remove(row)
            # Historical runs/files are retained for audit and recovery.
            self.event(doc, '已从清单移除：' + row['name'] + '；历史文件仍保留在项目中。')
        return self.change(pid, remove)

    def pause(self, pid, paused=True):
        def update(doc):
            doc['pause_requested'] = bool(paused)
            running=any(run['status']=='running' for run in doc['runs'])
            if paused and not running:doc['phase']='paused'
            self.event(doc, ('已请求暂停；当前步骤继续，返回并保存结果后不启动下一步。' if running else '任务已暂停；已有产出保留，点击继续任务恢复。') if paused else '已恢复后续步骤。')
        return self.change(pid, update)

    def start(self, pid, stage, aid=None, *, input_revision=None, asset_revision=None):
        rid = uuid.uuid4().hex
        def update(doc):
            lease=self.execution_lease(pid)
            if lease and (lease['status']!='active' or lease['owner']!=getattr(self._execution_local,'owner',None)):
                raise ValueError('此项目由另一执行入口持有，不能重复派发模型或工具。')
            if doc['pause_requested']:
                raise ValueError('项目已暂停。')
            if any(run['status'] == 'running' for run in doc['runs']):
                raise ValueError('此项目已有步骤执行中。')
            if any(run['status'] == 'uncertain' and not run.get('resolved') for run in doc['runs']):
                raise ValueError('存在结果未知的步骤，请先核对中断结果。')
            if len(doc['runs']) >= 1500:
                raise ValueError('项目执行记录已满，请新建项目；旧记录仍完整保留。')
            row = self.asset(doc, aid) if aid else None
            if input_revision is not None and doc['input_revision'] != input_revision:
                raise ValueError('输入刚刚更新，未发送旧计划；请重新执行。')
            if row and asset_revision is not None and row['revision'] != asset_revision:
                raise ValueError('素材刚刚更新，未发送旧计划；请重新执行。')
            if row and row['locked']:
                raise ValueError('已锁定素材不会自动修改。')
            run = {'id': rid, 'stage': stage, 'asset_id': aid, 'input_revision': doc['input_revision'],
                   'asset_revision': row['revision'] if row else None, 'status': 'running',
                   'started_at': time.time(), 'task_id': None}
            doc['runs'].append(run)
            doc['phase'] = stage
            if row:
                row['state'] = 'running'
            self.event(doc, '开始：' + stage + (' · ' + row['name'] if row else ''))
        self.change(pid, update)
        return rid

    def link_task(self, pid, rid, tid):
        def update(doc):
            run = next(row for row in doc['runs'] if row['id'] == rid)
            run['task_id'] = identifier(tid)
        return self.change(pid, update)

    def finish(self, pid, rid, *, version=None, error=None, uncertain=False, extra=None, delivery_output=None):
        def update(doc):
            run = next(row for row in doc['runs'] if row['id'] == rid)
            if run['status'] != 'running':
                raise ValueError('此步骤已结束，不会重复发布结果。')
            row = self.asset(doc, run['asset_id']) if run['asset_id'] else None
            current = run['input_revision'] == doc['input_revision'] and (row is None or
                      (run['asset_revision'] == row['revision'] and not row['locked']))
            run.update(status='uncertain' if uncertain else ('failed' if error else 'completed'),
                       ended_at=time.time(), stale=not current)
            if error:
                run['error'] = str(error)[:1500]
            if extra:
                existing = run.get('result', {})
                run['result'] = dict(existing if isinstance(existing, dict) else {}, **copy.deepcopy(extra))
            if delivery_output is not None:
                if not row or version or error or delivery_output.get('kind') not in ('vfx','model3d'):
                    raise ValueError('制作产物必须绑定成功的当前素材步骤。')
                bucket={'vfx':'vfx_outputs','model3d':'model_outputs'}[delivery_output['kind']]
                produced=copy.deepcopy(delivery_output['output'])
                produced['stale']=not current
                row.setdefault(bucket,[]).append(produced)
            if version:
                output = copy.deepcopy(version)
                output.update(id=uuid.uuid4().hex, run_id=rid, at=time.time(), stale=not current)
                if row:
                    row['versions'].append(output)
                    if current:
                        row['current_version'] = output['id']
                        row['state'] = 'review' if not error else 'issue'
                else:
                    doc['design_versions'].append(output)
                    if current:
                        doc['design_version'] = output['id']
            elif row and current:
                row['state'] = 'uncertain' if uncertain else ('issue' if error else 'review' if delivery_output is not None else 'draft')
            if uncertain:
                doc['pause_requested'] = True
            doc['phase'] = 'paused' if doc['pause_requested'] else ('issue' if error else 'ready')
            from work_memory import summarize
            run['work_summary']=summarize('production_step',rid,pid,doc['requirement'],
                ('结果未知，须核对原调用。' if uncertain else '步骤失败，查看原记录。' if error else '步骤已保存：'+run['stage']+'；候选仍需验收。'),
                run['status'],evidence=dict(stage=run['stage'],stale=not current,asset_id=run.get('asset_id'),has_version=bool(version),has_delivery=bool(delivery_output)))
            self.event(doc, ('保留旧输入的返回结果，未覆盖新修改。' if not current else
                            ('步骤失败：' + str(error) if error else '完成：' + run['stage'])))
        return self.change(pid, update)

    def recover(self):
        """Application startup only; interrupted external work needs inspection."""
        for project in self.list():
            lease=self.execution_lease(project['id'])
            if lease and lease['status']=='active':
                alive=execution_owner_alive(lease)
                if alive is not False:
                    # Opening another view must never interrupt a living owner.
                    continue
                if not any(run['status']=='running' or run['status']=='uncertain' and not run.get('resolved') for run in project['runs']):
                    self.release_execution(project['id'],lease['owner'],force=True)
                    continue
                self.release_execution(project['id'],lease['owner'],uncertain=True)
            if not any(run['status'] == 'running' for run in project['runs']):
                continue
            def recover(doc):
                for run in doc['runs']:
                    if run['status'] == 'running':
                        run.update(status='uncertain', ended_at=time.time(), error='程序中断；请核对任务和服务记录，未自动重发。')
                        if run['asset_id']:
                            asset = self.asset(doc, run['asset_id'])
                            if not asset['locked']:
                                asset['state'] = 'uncertain'
                doc.update(pause_requested=True, phase='paused')
                self.event(doc, '检测到中断步骤，已暂停，不自动重放付费请求。')
            self.change(project['id'], recover)
