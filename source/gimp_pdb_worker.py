# SPDX-License-Identifier: GPL-3.0-or-later
"""Executed only by GIMP's bundled Python. Allowlisted local PDB commands."""
import gi,json,os,time,traceback,hashlib,sys
from pathlib import Path
gi.require_version('Gimp','3.0')
gi.require_version('Gegl','0.4')
from gi.repository import Gimp,Gio,Gegl

root=Path(os.environ['XIAOYING_GIMP_ROOT']).resolve();documents={};assets={}
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(p,v):
    q=p.with_suffix('.'+str(os.getpid())+'.tmp');q.write_text(json.dumps(v,ensure_ascii=False),encoding='utf-8');q.replace(p)
def event(work,phase,**values):
    with (work/'events.jsonl').open('a',encoding='utf-8') as stream:stream.write(json.dumps(dict(phase=phase,at=time.time(),**values),ensure_ascii=False)+'\n')
def run(name,values):
    proc=Gimp.get_pdb().lookup_procedure(name)
    if proc is None:raise ValueError('GIMP 未提供原生过程 '+name)
    config=proc.create_config();known={p.name for p in config.list_properties()}
    for k,v in values.items():
        if k not in known:raise ValueError('未知原生参数 '+k)
        config.set_property(k,v)
    result=proc.run(config)
    if result.index(0)!=Gimp.PDBStatusType.SUCCESS:raise ValueError(name+' 执行未成功：'+str(result.index(0)))
def save(image,work):
    run('gimp-xcf-save',{'run-mode':Gimp.RunMode.NONINTERACTIVE,'image':image,'file':Gio.File.new_for_path(str(work/'document.xcf'))})
    event(work,'xcf_saved')
def export(image,work):
    run('file-png-export',{'run-mode':Gimp.RunMode.NONINTERACTIVE,'image':image,'file':Gio.File.new_for_path(str(work/'preview.png')),'options':Gimp.ExportOptions(),'compression':3,'interlaced':False,'save-transparent':True})
    event(work,'png_exported',size=[image.get_width(),image.get_height()])
    return dict(preview=str(work/'preview.png'),sha256=hashlib.sha256((work/'preview.png').read_bytes()).hexdigest(),size=[image.get_width(),image.get_height()])
def verify(path,work,expected=None):
    p=Path(path).resolve(strict=True)
    if not p.is_file() or not p.is_relative_to(work):raise ValueError('GIMP 输入不在当前副本中。')
    if expected and hashlib.sha256(p.read_bytes()).hexdigest()!=expected:raise ValueError('GIMP 输入副本指纹改变。')
    return Gio.File.new_for_path(str(p))
def process(work,request):
    inputs=read(work/'inputs.json');sid=request['session_id'];action=request['action'];ident=request.get('asset_id')
    if action=='open':
        # Reusing an identical open does not duplicate documents.
        key=(sid,tuple((r['id'],r['sha256']) for r in inputs['rows']))
        image=documents.get(key)
        if image is None or not image.is_valid():
            image=Gimp.file_load(Gimp.RunMode.NONINTERACTIVE,verify(inputs['source'],work));original=image.get_layers()[0]
            original.set_name('原设计备份 · 锁定');original.set_visible(False);original.set_lock_content(True)
            for row in inputs['rows']:
                layer=Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE,image,verify(row['path'],work,row['sha256']))
                image.insert_layer(layer,None,0);layer.set_name(row['name']);layer.set_offsets(row['box'][0],row['box'][1]);Gimp.displays_flush()
                event(work,'layer_added',layer_count=len(image.get_layers()),last_layer=row['name'],box=row['box'])
                write(work/'result.json',dict(status='running',phase='layer_added',layer_count=len(image.get_layers()),last_layer=row['name'],updated_at=time.time()))
            documents[key]=image
        save(image,work);Gimp.displays_flush()
        return dict(document_id=image.get_id(),layer_count=len(image.get_layers()),xcf=str(work/'document.xcf'),**export(image,work))
    if action not in ('select','mask','export'):raise ValueError('未支持的 GIMP 原生操作。')
    row=next(r for r in inputs['rows'] if r['id']==ident);key=(sid,ident,row['sha256']);pair=assets.get(key)
    if pair is None or not pair[0].is_valid():
        image=Gimp.file_load(Gimp.RunMode.NONINTERACTIVE,verify(row['path'],work,row['sha256']));layer=image.get_layers()[0]
        layer.set_name(row['name']+' · 工作副本');assets[key]=(image,layer)
    else:image,layer=pair
    if action in ('select','mask'):
        boxes=request['rects'];size=row['size']
        if not isinstance(boxes,list) or not 1<=len(boxes)<=64:raise ValueError('选区无效。')
        for box in boxes:
            if len(box)!=4 or any(type(v) is not int for v in box):raise ValueError('选区无效。')
            x,y,x1,y1=box
            if not 0<=x<x1<=size[0] or not 0<=y<y1<=size[1]:raise ValueError('选区越界。')
        Gimp.Selection.none(image)
        for x,y,x1,y1 in boxes:image.select_rectangle(Gimp.ChannelOps.ADD,x,y,x1-x,y1-y)
        event(work,'selection_applied',rects=boxes)
        if action=='mask':
            mask=layer.get_mask()
            if mask is None:mask=layer.create_mask(Gimp.AddMaskType.WHITE);layer.add_mask(mask)
            Gimp.context_push()
            try:Gimp.context_set_foreground(Gegl.Color.new('white' if request['keep'] else 'black'));mask.edit_fill(Gimp.FillType.FOREGROUND)
            finally:Gimp.context_pop()
            event(work,'mask_applied',rects=boxes,keep=request['keep'])
    Gimp.displays_flush();save(image,work)
    return dict(document_id=image.get_id(),layer_count=len(image.get_layers()),rects=request.get('rects'),xcf=str(work/'document.xcf'),**export(image,work))

pdb=Gimp.get_pdb();capabilities={name:pdb.procedure_exists(name) for name in ('file-png-export','gimp-xcf-save','gimp-heal','gimp-clone','plug-in-heal-selection','plug-in-resynthesizer')};last_work=time.monotonic()
while True:
    write(root/'ready.json',dict(heartbeat=time.time(),pid=os.getpid(),capabilities=capabilities,transport='GIMP 3 Python/PDB',python_executable=sys.executable,python_prefix=sys.prefix,installation_directory=Gimp.installation_directory() if hasattr(Gimp,'installation_directory') else None,desktop_input=False,artificial_step_delay=0))
    for jobfile in sorted((root/'jobs').glob('*/job.json'),key=lambda p:p.stat().st_mtime):
        work=jobfile.parent;result=work/'result.json'
        if result.exists():continue  # Never replay incomplete/unknown mutations after restart.
        started=time.time();last_work=time.monotonic();write(result,dict(status='running',started_at=started))
        try:
            request=read(work/'request.json');value=process(work,request)
            write(result,dict(value,status='completed',started_at=started,finished_at=time.time(),wall_seconds=time.time()-started,model_calls=0,desktop_input=False))
        except Exception as exc:
            write(result,dict(status='failed',error=str(exc),traceback=traceback.format_exc(),started_at=started,finished_at=time.time(),model_calls=0))
    if (root/'stop.request').exists() or time.monotonic()-last_work>300:break
    time.sleep(.15)  # Transport idle polling, never an animation/demo delay.
(root/'ready.json').unlink(missing_ok=True);(root/'launch.lock').unlink(missing_ok=True)
