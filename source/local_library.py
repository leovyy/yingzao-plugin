"""Human-readable local library views. SQLite remains the transaction authority."""
import hashlib,json,os,re,uuid
from pathlib import Path

def atomic_text(path,text):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_symlink():raise ValueError('资料文件不能是链接。')
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x',encoding='utf-8',newline='\n') as out:
            out.write(text);out.flush();os.fsync(out.fileno())
        temp.replace(path)
    finally:temp.unlink(missing_ok=True)

def memory_view(root):
    from companion_memory import database
    with database(root) as db:
        rows=[json.loads(raw) for raw, in db.execute("SELECT document FROM memory_items ORDER BY scope,json_extract(document,'$.kind'),updated DESC")]
    lines=['# 映造本地记忆','','此文件是便于阅读的索引；请在插件中更正或忘记，SQLite保留来源与修订。','工作回执不会自动变成用户偏好；当前要求和后续更正优先。','']
    for row in rows:
        text=row['text'].replace('\r','').replace('\n','\n> ')
        lines.extend([f"## {row['scope']} · {row['kind']} · {row['id']}",f"> {text}",f"来源：{row['source_message_id']} · 修订 {row['revision']}"+(' · 置顶' if row['pinned'] else ''),''])
    path=Path(root)/'memory/记忆索引.md';atomic_text(path,'\n'.join(lines))
    return dict(file=str(path),items=len(rows),authoritative=False,cloud_uploads=0)

def distill(text,source_message_id):
    """Lossless clause candidates, never infer preferences or auto-save a guess."""
    from robot import safe_text
    text=safe_text(text,8000,'待提炼原文');safe_text(source_message_id,200,'原消息来源')
    candidates=[];seen=set()
    for clause in re.split(r'[\n。；;]+',text):
        clause=clause.strip()
        if not clause:continue
        from companion_memory import normalized
        key=normalized(clause)
        if key in seen:continue
        seen.add(key)
        if len(clause)>1000:raise ValueError('原文单条超过1000字，请按语义拆分；未截断否定或约束。')
        candidates.append(dict(text=clause,source_message_id=source_message_id,kind='fact',requires_confirmation=True,
            source_sha256=hashlib.sha256(text.encode()).hexdigest(),instruction='核对适用范围和类型后，用remember保存；观察、猜测、失败与未知不能写成用户偏好。'))
    return dict(candidates=candidates,stored=0,model_calls=0,cloud_uploads=0)

def overview(root):
    from aesthetic_catalog import folder,entries
    root=Path(root).resolve()
    return dict(root=str(root),memory=str(root/'memory/memory.sqlite3'),memory_index=str(root/'memory/记忆索引.md'),
        aesthetics=str(root/'memory/aesthetics'),bundled_aesthetics=str(folder()),bundled_cases=len(entries()),
        projects=str(root/'projects'),cloud_enabled=False,github_upload_available=False,
        policy='发行包审美库只读；个人审美、记忆和素材仅在此插件数据目录保存，升级只替换运行时。')

def open_local(root,section):
    locations={'root':Path(root),'memory':Path(root)/'memory','aesthetics':Path(root)/'memory/aesthetics','projects':Path(root)/'projects'}
    if section not in locations:raise ValueError('资料目录无效。')
    path=locations[section];path.mkdir(parents=True,exist_ok=True)
    if path.is_symlink() or not path.resolve().is_relative_to(Path(root).resolve()):raise ValueError('资料目录越界。')
    os.startfile(str(path))
    return dict(open_requested=True,path=str(path))
