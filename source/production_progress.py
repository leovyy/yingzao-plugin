"""Observable workflow milestones and native, resolution-independent rails.

Fractions describe locally saved output counts only. A running remote request
uses a moving segment, never an invented server completion percentage.
"""
import time

LABELS=('分析需求','查找资料','素材清单','整体设计','逐件生成','检查返工','透明处理','整套确认')
PHASES={'draft':0,'research':1,'planning':2,'planned':2,'design':3,'generating':4,'reviewing':5,'processing':6,'tool_planning':6,'tool_processing':6,'review':7}
PHASES.update(model_design_review=4,model_planning=5,modeling=5,modeling_ai=5,animation_design_review=4,animating=5)
PURPLE='#7754cb';MINT='#38aa88';INK='#29334b';MUTED='#77839a';TRACK='#e8e8f0'


def version(asset):
    return next((v for v in asset.get('versions',[]) if v['id']==asset.get('current_version')),None)


def snapshot(project):
    assets=project['assets'];total=len(assets);generated=sum(bool(a['current_version']) for a in assets)
    approved=sum(bool(a['locked']) for a in assets);settings=project['settings']
    runs=project['runs'];running=next((r for r in reversed(runs) if r['status']=='running'),None)
    completed={r['stage'] for r in runs if r['status']=='completed' and not r.get('stale') and r['input_revision']==project['input_revision']}
    live=settings['mode']=='live'
    off={1:not (live and settings.get('search_enabled',True)),3:not settings['make_design'],5:not(live and settings['review']),6:not(live and settings['process_transparency'] and any(a['transparent'] for a in assets))}
    done=(bool(project['requirement'].strip()),'research' in completed,bool(total),bool(project['design_version']),
          bool(total and generated==total),bool(total and all(a['locked'] or bool(version(a) and version(a).get('visual_reviews')) for a in assets)),
          bool(total and all(not a['transparent'] or a['locked'] or bool(version(a) and version(a).get('processed')) for a in assets)),bool(total and approved==total))
    phase=(running or {}).get('activity_stage',(running or {}).get('stage',project['phase']))
    if phase in ('ready','paused','issue') and runs:phase=runs[-1]['stage']
    current=PHASES.get(phase,0)
    states=['off' if off.get(i) else 'done' if done[i] else 'current' if i==current else 'pending' for i in range(8)]
    if running:states[current]='current'
    return dict(total=total,generated=generated,approved=approved,states=states,current=current,running=running)


def asset_state(project,asset):
    running=next((r for r in reversed(project['runs']) if r['status']=='running' and r.get('asset_id')==asset['id']),None)
    if running:
        stage=running.get('activity_stage',running['stage'])
        label={'generating':'正在生成','reviewing':'正在检查','saving':'正在保存','processing':'透明处理中','tool_planning':'选择绘图工具','tool_processing':'绘图工具处理中','model_planning':'准备建模结构','modeling':'Blender建模中','modeling_ai':'TripoSR生成3D中','animating':'序列帧制作中'}.get(stage,'正在处理')
        return 'active',label+' · '+str(max(0,int(time.time()-running['started_at'])))+' 秒'
    if asset['locked']:return 'done','已确认完成'
    from vfx_workflow import wants_vfx,current_output
    if wants_vfx(project) and asset['current_version'] and asset['state'] not in ('issue','uncertain'):
        return ('returned','动画候选 · 请播放检查') if current_output(project,asset) else ('pending','设计已出 · 待确认时序制作动画')
    from model_workflow import wants_model,current_model
    if wants_model(project) and asset['current_version']:
        return ('returned','模型初稿 · 待检查') if current_model(project,asset) else ('returned','设计图已出 · 待确认建模')
    if asset['state']=='uncertain':return 'issue','结果待核对'
    if asset['state']=='issue':return 'issue','需要处理 · 查看检查结果'
    if asset['state']=='draft' or not asset['current_version']:return 'pending','等待执行'
    return 'returned','已产出 · 待确认'


def pill(canvas,x,y,width,height,colour,tag):
    if width<=0:return
    radius=min(height/2,width/2)
    canvas.create_line(x+radius,y+height/2,x+width-radius,y+height/2,fill=colour,width=height,capstyle='round',tags=tag)
    # Coincident line endpoints are invisible on some Tk builds.
    if width<=height:canvas.create_oval(x,y,x+width,y+height,fill=colour,outline='',tags=tag)


def rail(canvas,x,y,width,height,*,fraction=0,active=False,colour=PURPLE,tag='progress',pulse=None):
    pill(canvas,x,y,width,height,TRACK,tag)
    fill=max(0,min(1,fraction))*width
    if fill:pill(canvas,x,y,fill,height,colour,tag)
    if active:
        offset=(time.monotonic() if pulse is None else pulse)%2.4/2.4
        segment=min(54,width*.24);start=offset*max(0,width-segment)
        pill(canvas,x+start,y,segment,height,colour,tag)
        pill(canvas,x+start+segment*.55,y+1,max(2,segment*.4),max(2,height-2),'#b59aef',tag)


def draw_workflow(canvas,project,busy=False):
    canvas.delete('all');width=max(320,canvas.winfo_width());data=snapshot(project)
    cols=8 if width>=840 else 4;rows=8//cols;cell=width/cols;top=18
    canvas.configure(height=rows*46+62)
    from model_workflow import wants_model,current_model
    modeling=wants_model(project);labels=('分析需求','查找资料','素材清单','建模视图','人工确认','Blender建模','模型预览','整套确认') if modeling else LABELS
    if modeling:
        phase=project['phase'];models=sum(bool(current_model(project,a)) for a in project['assets'])
        data['states'][0]='done' if project['requirement'].strip() else 'pending'
        data['states'][3]='current' if phase=='generating' else 'done' if data['generated']==data['total'] and data['total'] else 'pending'
        data['states'][4]='current' if phase=='model_design_review' else 'pending'
        data['states'][5]='current' if phase in ('model_planning','modeling') else 'done' if models==data['total'] and models else 'pending'
        data['states'][6]='done' if models else 'pending'
    from vfx_workflow import wants_vfx,current_output
    animating=wants_vfx(project)
    if animating:
        labels=('分析需求','查找资料','特效清单','透明设计','确认时序','序列帧制作','播放检查','整套确认')
        animations=sum(current_output(project,a) is not None for a in project['assets'])
        phase=project['phase']
        data['states'][3]='done' if data['generated']==data['total'] and data['total'] else 'current' if phase in ('generating','processing') else 'pending'
        data['states'][4]='current' if phase=='animation_design_review' else 'done' if animations else 'pending'
        data['states'][5]='current' if phase=='animating' else 'done' if animations==data['total'] and animations else 'pending'
        data['states'][6]='done' if data['approved']==data['total'] and data['total'] else 'current' if animations else 'pending'
    for i,label in enumerate(labels):
        column=i%cols;row=i//cols;x=(column+.5)*cell;y=top+row*46
        state=data['states'][i];colour=MINT if state=='done' else PURPLE if state=='current' else '#bac0d0'
        if column<cols-1:canvas.create_line(x+12,y,x+cell-12,y,fill=MINT if state=='done' else TRACK,width=5)
        if state=='current':canvas.create_oval(x-14,y-14,x+14,y+14,fill='#eee7fc',outline='')
        canvas.create_oval(x-9,y-9,x+9,y+9,fill=colour,outline='')
        canvas.create_text(x,y,text='✓' if state=='done' else '−' if state=='off' else str(i+1),fill='white',font=('Microsoft YaHei UI',8,'bold'))
        canvas.create_text(x,y+22,text=label+(' · 跳过' if state=='off' else ''),fill=colour if state!='pending' else MUTED,font=('Microsoft YaHei UI',9,'bold' if state=='current' else 'normal'))
    y=rows*46+12
    produced=animations if animating else models if modeling else data['generated']
    rail(canvas,14,y,width-28,10,fraction=produced/data['total'] if data['total'] else 0,active=bool(busy and data['running']),colour=MINT if data['total'] and data['approved']==data['total'] else PURPLE)
    label=(f"模型初稿 {models}/{data['total']} · 设计图 {data['generated']}/{data['total']} · 已确认 {data['approved']}" if modeling else f"实际已产出 {data['generated']} / {data['total']} 件 · 已确认 {data['approved']} 件") if data['total'] else '开始任务后自动建立素材清单'
    if animating and data['total']:
        label=f"动画候选 {animations}/{data['total']} · 设计图 {data['generated']}/{data['total']} · 已确认 {data['approved']}"
    canvas.create_text(14,y+27,text=label,anchor='w',fill=INK,font=('Microsoft YaHei UI',9))
    if width>=560:canvas.create_text(width-14,y+27,text='处理中 · 等待实际返回' if busy else '可随时选图修改或确认',anchor='e',fill=MUTED,font=('Microsoft YaHei UI',9))


def draw_asset_rail(canvas,project,asset,x,y,width,tag):
    state,label=asset_state(project,asset)
    colour=MINT if state in ('done','returned') else '#d08c46' if state=='issue' else PURPLE
    rail(canvas,x,y,width,7,fraction=1 if state in ('done','returned') else 0,active=state=='active',colour=colour,tag=(tag,'asset_progress'))
    return label
