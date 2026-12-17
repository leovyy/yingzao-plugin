"""Local aesthetic attachments and media used in private release builds."""
import hashlib,re,tempfile
from pathlib import Path

LIMIT=500_000_000
IMAGE={'.png','.jpg','.jpeg','.webp','.gif'}
VIDEO={'.mp4','.mov','.m4v','.webm','.mkv','.avi'}
MODEL={'.glb','.gltf','.obj','.fbx','.blend'}
EFFECT={'.zip','.json','.atlas','.anim'}


def _kind(name):
    suffix=Path(name).suffix.lower()
    for label,extensions in (('image',IMAGE),('video',VIDEO),('model',MODEL),('effect',EFFECT)):
        if suffix in extensions:return label
    raise ValueError('请选择图片、视频、模型或特效文件。')


def _directory(root,ident,scope=None):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('审美案例编号无效。')
    from aesthetic_library import _media_directory
    directory=_media_directory(root,'attachments',scope)/ident
    if directory.is_symlink():raise ValueError('案例附件目录无效。')
    if not directory.is_relative_to(Path(root).resolve()):raise ValueError('案例附件路径无效。')
    return directory


def _hash(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def attach(root,ident,project_id,name,size,source):
    from aesthetic_library import database,get,_save
    from robot import safe_text
    name=safe_text(Path(name).name,120,'附件名称');kind=_kind(name)
    if not 0<size<=LIMIT:raise ValueError('单个附件最多 500 MB。')
    directory=_directory(root,ident,get(root,ident,project_id).get('storage_scope'));directory.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory,delete=False) as stream:
        staging=Path(stream.name)
        try:
            digest=hashlib.sha256();left=size
            while left:
                block=source.read(min(left,1024*1024))
                if not block:raise ValueError('附件上传未完成。')
                stream.write(block);digest.update(block);left-=len(block)
            stream.close();checksum=digest.hexdigest();target=directory/(checksum+Path(name).suffix.lower())
            with database(root) as db:
                db.execute('BEGIN IMMEDIATE')
                row=db.execute("SELECT document FROM cases WHERE id=? AND scope IN ('global',?)",(ident,project_id or 'global')).fetchone()
                if not row:
                    raise ValueError('案例已删除或不属于当前项目。')
                count=db.execute('SELECT COUNT(*) FROM case_attachments WHERE case_id=?',(ident,)).fetchone()[0]
                if count>=16:raise ValueError('每个案例最多可附带 16 个文件。')
                if not db.execute('SELECT 1 FROM case_attachments WHERE case_id=? AND sha=?',(ident,checksum)).fetchone():
                    if target.exists() and (target.is_symlink() or _hash(target)!=checksum):raise ValueError('现有附件未通过校验。')
                    if not target.exists():staging.replace(target)
                    db.execute('INSERT INTO case_attachments VALUES (?,?,?,?,?,?)',(ident,checksum,name,kind,size,target.name))
                    import json
                    case=json.loads(row[0]);case['revision']+=1;_save(db,case)
            return dict(attached=True,name=name)
        finally:staging.unlink(missing_ok=True)


def attachments(root,ident):
    from aesthetic_library import database
    with database(root) as db:
        return [dict(name=name,kind=kind,bytes=size) for name,kind,size in db.execute(
            'SELECT name,kind,bytes FROM case_attachments WHERE case_id=? ORDER BY rowid',(ident,))]


def remove_local(db,root,ident,scope=None):
    paths=db.execute('SELECT file FROM case_attachments WHERE case_id=?',(ident,)).fetchall()
    if not paths:return
    folder=_directory(root,ident,scope)
    for file, in paths:
        if Path(file).name==file:(folder/file).unlink(missing_ok=True)
    db.execute('DELETE FROM case_attachments WHERE case_id=?',(ident,))


def _files(root,row):
    from aesthetic_library import database,image_path,_video_path
    ident=row['id'];source=image_path(root,row,False)
    if row.get('video'):
        yield '抽帧预览'+source.suffix,'image',source
        yield Path(row['name']).stem+'.mp4','video',_video_path(root,row['video']['source_sha256'],row.get('storage_scope'))
    else:
        yield Path(row['name']).stem+source.suffix,'image',source
    with database(root) as db:
        rows=db.execute('SELECT name,kind,file,sha FROM case_attachments WHERE case_id=? ORDER BY rowid',(ident,)).fetchall()
    if rows:
        folder=_directory(root,ident,row.get('storage_scope'))
        for name,kind,file,sha in rows:
            path=folder/Path(file).name
            if path.is_symlink() or _hash(path)!=sha:raise ValueError('案例附件已修改，无法打包。')
            yield name,kind,path
