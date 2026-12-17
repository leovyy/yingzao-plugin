from code_assets import code_asset
"""Fixed-schema geometry jobs; no model-generated Python is executed."""
import hashlib,json,math,os,subprocess,uuid
from pathlib import Path

def vector(value,length,label,minimum=-100,maximum=100):
    if not isinstance(value,list) or len(value)!=length or any(type(n) not in (int,float) or not math.isfinite(n) or not minimum<=n<=maximum for n in value):raise ValueError('建模参数无效：'+label)
    return value

def validate_scene(value):
    if not isinstance(value,dict) or set(value)-{'objects','notes'}:raise ValueError('建模结构须为objects与notes。')
    objects=value.get('objects');notes=value.get('notes',[])
    if not isinstance(objects,list) or not 1<=len(objects)<=64:raise ValueError('模型需要1～64个明确部件。')
    if not isinstance(notes,list) or len(notes)>16 or any(not isinstance(s,str) or len(s)>500 for s in notes):raise ValueError('建模备注格式无效。')
    clean=[];vertices_total=0
    for index,row in enumerate(objects):
        if not isinstance(row,dict) or set(row)-{'name','type','location','rotation','scale','color','metallic','roughness','vertices','faces'}:raise ValueError('部件存在未支持参数。')
        name=row.get('name',f'部件{index+1}');kind=row.get('type')
        if not isinstance(name,str) or not 1<=len(name)<=80 or kind not in ('cube','sphere','cylinder','cone','torus','mesh'):raise ValueError('模型部件名称或类型无效。')
        part=dict(name=name,type=kind,location=vector(row.get('location',[0,0,0]),3,'位置'),rotation=vector(row.get('rotation',[0,0,0]),3,'旋转',-360,360),scale=vector(row.get('scale',[1,1,1]),3,'尺寸',.0001,100),color=vector(row.get('color',[.65,.55,.85,1]),4,'颜色',0,1))
        for key,default in (('metallic',0),('roughness',.5)):
            n=row.get(key,default)
            if type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=1:raise ValueError('材质参数无效。')
            part[key]=n
        if kind=='mesh':
            vertices=row.get('vertices');faces=row.get('faces')
            if not isinstance(vertices,list) or not 3<=len(vertices)<=2000 or not isinstance(faces,list) or not 1<=len(faces)<=4000:raise ValueError('网格顶点或面数超出单件范围。')
            part['vertices']=[vector(v,3,'顶点') for v in vertices]
            for face in faces:
                if not isinstance(face,list) or not 3<=len(face)<=32 or any(type(i) is not int or not 0<=i<len(vertices) for i in face):raise ValueError('网格面索引无效。')
            part['faces']=faces;vertices_total+=len(vertices)
        clean.append(part)
    if vertices_total>12000:raise ValueError('单次模型初稿最多12000个显式网格顶点。')
    return {'objects':clean,'notes':notes}

def execute(blender,workspace,job,allowed_roots,*,visible=True,on_stage=None):
    if type(visible) is not bool:raise ValueError('visible须为布尔值。')
    workspace=Path(workspace).resolve(strict=True);job=Path(job).resolve(strict=True)
    if not any(workspace.is_relative_to(Path(r).resolve()) for r in allowed_roots) or not job.is_relative_to(workspace/'model-jobs') or job.suffix!='.json':raise ValueError('建模任务不在已授权项目内。')
    if job.stat().st_size>2*1024*1024:raise ValueError('建模任务过大。')
    data=json.loads(job.read_text(encoding='utf-8'));source=Path(data.get('source','')).resolve(strict=True)
    if not source.is_relative_to(workspace) or source.suffix!='.png' or not data.get('approved_at'):raise ValueError('缺少已确认的项目设计图。')
    if hashlib.sha256(source.read_bytes()).hexdigest()!=data.get('source_sha256'):raise ValueError('已确认设计图发生改变，未启动Blender。')
    from blender_live_session import ensure_available,launch
    if visible:ensure_available(workspace)
    scene=validate_scene(data['scene'])
    output=workspace/'models'/uuid.uuid4().hex;output.mkdir(parents=True,exist_ok=False)
    fixed=output/'job.json';fixed.write_text(json.dumps(dict(scene=scene,output=str(output)),ensure_ascii=False),encoding='utf-8')
    script=code_asset('blender_model_script.py')
    command=[str(blender)]+([] if visible else ['--background'])+['--factory-startup','--python',str(script),'--',str(fixed)]+(['--live'] if visible else [])
    import time
    started=time.monotonic();seen=0
    with (output/'Blender.log').open('wb') as log:
        process=launch(command,workspace,output,visible=visible,stdout=log,cwd=output,scene_file=str(output/'model.blend'))
        while True:
            state=output/'live-state.json';value={}
            if state.exists():
                value=json.loads(state.read_text(encoding='utf-8'))
                for event in value['events'][seen:]:
                    if on_stage:on_stage(event['message'])
                seen=len(value['events'])
                if value.get('done'):break
                if value.get('stage','').startswith('制作失败'):raise ValueError(value['stage'])
            code=process.poll()
            if code is not None:
                if code or not value.get('done'):raise ValueError('Blender制作未完成，请查看：'+str(output/'Blender.log'))
                break
            if time.monotonic()-started>180 or 'EXCEPTION_ACCESS_VIOLATION' in (output/'Blender.log').read_text(encoding='utf-8',errors='replace'):
                return dict(ok=False,outcome='unknown',error='Blender未确认完成，原进程和产物保留，不重复启动。',directory=str(output),pid=process.pid)
            time.sleep(.1)
    files={key:str(output/name) for key,name in (('blend','model.blend'),('glb','model.glb'),('preview','preview.png'))}
    if not all(Path(p).is_file() and Path(p).stat().st_size for p in files.values()):raise ValueError('Blender未完整产出模型和预览，请查看：'+str(output/'Blender.log'))
    return dict(ok=True,**files,notes=scene['notes'],draft=True,visible=visible,process_log=str(output/'live-state.json'),pid=process.pid)
