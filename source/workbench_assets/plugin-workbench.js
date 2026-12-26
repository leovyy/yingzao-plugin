'use strict';
const $=id=>document.getElementById(id),root=new URL('.',location.href);
let state=null,selected=new URL(location.href).searchParams.get('project'),pending=false,activeRead=null,lastRender='';
let switchTimer=null;
let pinned=Boolean(selected)&&new URL(location.href).searchParams.get('follow')!=='1';
const client=crypto.randomUUID().replaceAll('-','');
let parallelSignature='';
let canvasView='assembly',canvasState='normal',canvasSignature='',selectedNode=null;
const localColors={local:'原生绘制',ready:'已回填',generating:'正在制作',reviewing:'正在检查',uncertain:'结果未知',waiting:'待生成',size_mismatch:'尺寸不符',alpha_missing:'缺少透明',fingerprint_mismatch:'指纹不符',mapping_missing:'素材关联丢失'};
const previousTaskStates=new Map();
let processConnected=true;
let connectionFailures=0,nextReadAt=0;
const reportedCandidates=new Set();
const observedImages=new Set();
const imageVisibility=new IntersectionObserver(entries=>{
 for(const entry of entries){
  const img=entry.target;
  if(!entry.isIntersecting||!img.complete||!img.naturalWidth||document.hidden)continue;
  imageVisibility.unobserve(img);
  observedImages.delete(img);
  const {projectId,candidateId}=img.dataset;
  const key=projectId+'/'+candidateId;
  if(reportedCandidates.has(key))continue;
  reportedCandidates.add(key);
  api('api/plugin/image-visible',{pid:projectId,candidate_id:candidateId,visible_at:Date.now()/1000})
   .catch(()=>reportedCandidates.delete(key));
 }
});
window.YingzaoObserveImage=function(img,projectId,candidateId){
 if(!candidateId||!projectId)return;
 img.dataset.projectId=projectId;
 img.dataset.candidateId=candidateId;
 const observe=()=>{
  if(img.isConnected&&img.naturalWidth){observedImages.add(img);imageVisibility.observe(img);}
 };
 if(img.complete)queueMicrotask(observe);else img.addEventListener('load',observe,{once:true});
};
const workPointers=new Map();
let vfxPreviewTimer=null;
function vfxPreview(item){
 const fig=el('figure'),im=el('img'),caption=el('figcaption',item.kind==='vfx'?'实际特效序列预览':item.name),v=item.playback,frames=v?.frame_files||[];
 if(!frames.length){im.src=new URL('api/file/'+encodeURIComponent(item.preview_file),root).href;fig.append(im,caption);return fig;}
 let index=0,playing=true;const status=el('span'),buttons=el('div',undefined,'folder-actions');
 const show=()=>{im.src=new URL('api/file/'+encodeURIComponent(frames[index].file),root).href;status.textContent=`第 ${index+1} / ${frames.length} 帧 · ${playing?'预览循环播放':'已暂停'}`;};
 const tick=()=>{if(!playing)return;vfxPreviewTimer=setTimeout(()=>{index=(index+1)%frames.length;show();tick();},frames[index].duration_ms);};
 const pause=el('button','暂停'),replay=el('button','从头播放'),previous=el('button','上一帧'),next=el('button','下一帧');
 pause.onclick=()=>{playing=!playing;pause.textContent=playing?'暂停':'继续';clearTimeout(vfxPreviewTimer);show();tick();};
 replay.onclick=()=>{clearTimeout(vfxPreviewTimer);index=0;playing=true;pause.textContent='暂停';show();tick();};
 const step=offset=>{clearTimeout(vfxPreviewTimer);playing=false;pause.textContent='继续';index=(index+offset+frames.length)%frames.length;show();};
 previous.onclick=()=>step(-1);next.onclick=()=>step(1);buttons.append(pause,replay,previous,next);
 im.alt='实际保存帧组成的特效预览';caption.append(el('small',`${v.frames} 帧 / ${v.fps} FPS · 交付${v.loop?'循环':'单次播放'}；此处仅循环预览，不改变产物时序。`),el('small',item.delivery_note||'离线特效素材；目标游戏技能接入未验证。'),el('small',v.blend_mode==='additive'?'加法RGB：黑色代表不发光，不是透明通道失败。':v.blend_mode+'混合'),status,buttons);fig.append(im,caption);show();tick();return fig;
}
function cursorSvg(){const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(svg.namespaceURI,'path');svg.setAttribute('viewBox','0 0 20 20');svg.setAttribute('aria-hidden','true');path.setAttribute('d','M3 2 16 11 10 12 7 18Z');svg.append(path);return svg;}
// Independent visualization of recorded steps, not host mouse events or an upstream replay engine.
function workSwarm(){
 const overlay=$('work-cursors'),list=$('work-agents');if(!overlay||!state)return;
 const p=state.project,layout=p?.layout_design,unconfirmed=['unknown','uncertain','needs_reconciliation','reconciliation_required'];
 const runs=(p?.runs||[]).filter(r=>!r.stale&&!r.resolved&&(r.status==='running'||unconfirmed.includes(r.status)));
 const stopped=!processConnected||state.production_status?.orphaned_run||p?.pause_requested||unconfirmed.includes(state.job?.status)||p?.activity?.status==='needs_reconciliation';
 const live=new Set();list.replaceChildren();
 for(const run of runs){
  const matching=layout?.nodes.filter(n=>n.asset_id===run.asset_id)||[];const node=matching.find(n=>n.state===canvasState)||matching.find(n=>n.state==='normal');
  const visible=node&&document.querySelector('#layout-canvas [data-node="'+CSS.escape(node.id)+'"]');
  const status=!processConnected?'连接中断':stopped?'等待核对 / 已请求暂停':unconfirmed.includes(run.status)?'结果未知':stepName(run);
  const badge=el('span',undefined,'work-agent');badge.dataset.tone=stopped||unconfirmed.includes(run.status)?'attention':'active';badge.append(cursorSvg(),el('span',`${node?.name||stepName(run)} · ${status}${visible?'':' · 未提供当前画布位置'}`));list.append(badge);
  if(!visible)continue;
  const key=p.id+'/'+run.id;live.add(key);let mark=workPointers.get(key);
  if(!mark){mark=el('div',undefined,'work-cursor');mark.append(cursorSvg(),el('span'));overlay.append(mark);workPointers.set(key,mark);}
  const vb=$('canvas-viewport').getBoundingClientRect(),nb=visible.getBoundingClientRect();
  mark.style.left=Math.max(0,Math.min(vb.width-24,nb.left-vb.left+Math.min(12,nb.width/4)))+'px';
  mark.style.top=Math.max(0,nb.top-vb.top+Math.min(12,nb.height/4))+'px';
  mark.dataset.node=node.id;mark.dataset.run=run.id;mark.dataset.tone=badge.dataset.tone;
  mark.querySelector('span').textContent=node.name+' · '+status;
 }
 for(const [key,mark]of workPointers)if(!live.has(key)){mark.remove();workPointers.delete(key);}
 $('work-swarm').hidden=!p;
 $('work-swarm-status').textContent=!processConnected?'连接中断 · 展示上次记录':runs.length?`${runs.length} 个步骤 · 指针对应真实素材位置，不是系统鼠标`:(state.external_process?.length?'外部工序 '+state.external_process.length+' 项 · 详细回执见下方执行时间线':'当前没有执行中的步骤 · 不播放模拟制作');
}
// Original drawing choreography. Only saved DOM/layout data are read; no model calls.
let drawingReplay=null,lastShownLayout=null;
function savedNodeReveal(layout){
 const next=new Map(layout.nodes.map(n=>[n.id,[n.version_id,n.geometry_ready,n.kind,n.text,n.color].join('|')]));
 const old=lastShownLayout;lastShownLayout={pid:selected,nodes:next};
 if(!old||old.pid!==selected||matchMedia('(prefers-reduced-motion: reduce)').matches||document.hidden)return;
 for(const node of layout.nodes){
  if(old.nodes.get(node.id)===next.get(node.id)||node.kind==='image'&&!node.geometry_ready)continue;
  const target=document.querySelector('#layout-canvas [data-node="'+CSS.escape(node.id)+'"]');if(!target)continue;
  target.animate([{clipPath:'inset(0 100% 0 0)'},{clipPath:'inset(0 0 0 0)'}],{duration:700,easing:'ease-out'});
  const cursor=el('div',undefined,'draw-cursor saved-reveal-cursor');cursor.style.color='#218678';cursor.style.left=node.rect[0]+'px';cursor.style.top=node.rect[1]+'px';cursor.append(cursorSvg(),el('span','已保存 · '+node.name+'回填展示'));$('layout-canvas').append(cursor);
  cursor.animate([{transform:'translate(0,0)'},{transform:'translate('+node.rect[2]+'px,'+node.rect[3]+'px)'}],{duration:700,easing:'ease-out'}).finished.then(()=>cursor.remove(),()=>cursor.remove());
 }
}

function stopDrawingReplay(message='回放已停止 · 实际任务状态未改变'){
 if(!drawingReplay)return;cancelAnimationFrame(drawingReplay.frame);drawingReplay.layer.remove();
 $('layout-canvas').classList.remove('swarm-playing');drawingReplay=null;
 $('replay-layout').textContent='绘制回放';$('replay-layout').setAttribute('aria-pressed','false');
 $('swarm-replay-note').textContent=message;$('work-cursors').hidden=false;
}
function startDrawingReplay(){
 if(drawingReplay){stopDrawingReplay();return;}
 const layout=state?.project?.layout_design;if(!layout||!processConnected)return;
 const canvas=$('layout-canvas'),nodes=[...canvas.querySelectorAll(':scope > .layout-node')];if(!nodes.length)return;
 const layer=el('div',undefined,'swarm-replay-layer');layer.setAttribute('aria-hidden','true');canvas.append(layer);canvas.classList.add('swarm-playing');
 const count=Math.min(6,Math.max(2,Math.ceil(Math.sqrt(nodes.length)))),colors=['#2469c7','#a44e9a','#218678','#ba642c','#7859c0','#3a7892'];
 const lanes=Array.from({length:count},(_,i)=>{
  const cursor=el('div',undefined,'draw-cursor');cursor.style.color=colors[i];cursor.append(cursorSvg(),el('span','回放指针 '+(i+1)));layer.append(cursor);
  return {cursor,queue:[],duration:0,previous:[24+i*35,24]};
 });
 const cloneIds=node=>{node.removeAttribute('id');for(const c of node.querySelectorAll('[id]'))c.removeAttribute('id');};
 nodes.forEach((node,i)=>{
  const lane=lanes[i%count],model=layout.nodes.find(n=>n.id===node.dataset.node),[x,y,w,h]=model.rect;
  const piece=node.cloneNode(true);cloneIds(piece);const computed=getComputedStyle(node);piece.className='swarm-piece';for(const prop of ['display','flex-direction','align-items','justify-content','padding','gap','font-family','line-height','border','background','border-radius'])piece.style.setProperty(prop,computed.getPropertyValue(prop));piece.removeAttribute('role');piece.removeAttribute('tabindex');piece.style.opacity='0';piece.style.pointerEvents='none';layer.append(piece);
  const frame=el('div',undefined,'draw-selection');frame.style.color=colors[i%count];frame.style.left=x+'px';frame.style.top=y+'px';frame.hidden=true;const measure=el('span');frame.append(measure);layer.append(frame);
  const duration=model.kind==='text'?1350:1150;
  lane.queue.push({start:lane.duration,duration,from:lane.previous,to:[x,y],w,h,piece,frame,measure,text:piece.textContent,kind:model.kind,name:model.name});
  lane.duration+=duration+160;lane.previous=[x+w,y+h];
 });
 const replay={layer,frame:0,signature:canvasSignature,pid:selected,lanes,started:performance.now()};drawingReplay=replay;
 $('work-cursors').hidden=true;$('replay-layout').textContent='停止回放';$('replay-layout').setAttribute('aria-pressed','true');
 $('swarm-replay-note').textContent=`布局绘制回放 · ${count} 个演示指针 · 不执行制作，不改变产物`;
 const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
 if(reduce){for(const lane of lanes)for(const task of lane.queue)task.piece.style.opacity='1';stopDrawingReplay('已按减少动态效果设置展示完整布局 · 未执行制作');return;}
 function tick(now){
  if(drawingReplay!==replay)return;
  if(!processConnected||document.hidden||selected!==replay.pid||canvasSignature!==replay.signature){stopDrawingReplay('回放已停止 · 页面或任务记录发生变化');return;}
  const elapsed=now-replay.started;let working=false;
  for(const lane of lanes){
   const task=lane.queue.find(t=>elapsed>=t.start&&elapsed<t.start+t.duration+160);
   if(!task){lane.cursor.hidden=true;continue;}working=true;lane.cursor.hidden=false;
   const t=Math.min(1,(elapsed-task.start)/task.duration),ease=v=>v*v*(3-2*v),move=Math.min(1,t/.22),draw=Math.max(0,Math.min(1,(t-.22)/.58));
   let x=task.from[0]+(task.to[0]-task.from[0])*ease(move),y=task.from[1]+(task.to[1]-task.from[1])*ease(move);
   if(t>=.22){x=task.to[0]+task.w*draw;y=task.to[1]+task.h*draw;task.frame.hidden=false;task.frame.style.width=task.w*draw+'px';task.frame.style.height=task.h*draw+'px';task.measure.textContent=Math.round(task.w*draw)+' × '+Math.round(task.h*draw);}
   lane.cursor.style.left=x+'px';lane.cursor.style.top=y+'px';lane.cursor.dataset.drawing=String(t>=.22&&t<.8);lane.cursor.querySelector('span').textContent='回放 · '+task.name;
   if(t>=.22){task.piece.style.opacity='1';const reveal=Math.max(0,Math.min(1,(t-.22)/.7));task.piece.style.clipPath=`inset(0 ${100*(1-reveal)}% 0 0)`;if(task.kind==='text'&&canvasView!=='blueprint')task.piece.textContent=task.text.slice(0,Math.ceil(task.text.length*reveal));}
   if(t>=1){task.piece.style.clipPath='none';task.frame.hidden=true;}
  }
  // Completed nodes remain visible while the other cursors finish their queues.
  for(const lane of lanes)for(const task of lane.queue)if(elapsed>=task.start+task.duration){task.piece.style.opacity='1';task.piece.style.clipPath='none';if(task.kind==='text'&&canvasView!=='blueprint')task.piece.textContent=task.text;task.frame.hidden=true;}
  if(!working&&elapsed>Math.max(...lanes.map(l=>l.duration))){stopDrawingReplay('布局绘制回放结束 · 实际任务状态未改变');return;}
  replay.frame=requestAnimationFrame(tick);
 }
 replay.frame=requestAnimationFrame(tick);
}
const names={awaiting_host:'等待本轮工序',needs_evidence:'待补审查证据',review_invalidated:'审查已失效',budget_exhausted:'返工预算耗尽',cancelled:'已停止',issue:'需要处理',auto:'自动',configured_api:'内部 API',host_session:'宿主服务',images:'图片',models:'模型',vfx:'特效',needs_review:'等待检查',agent_completed:'智能体评审完成',draft:'等待制作',planned:'清单就绪',planning:'整理清单',design:'制作设计图',generating:'制作素材',reviewing:'检查中',review:'等待交付检查',ready:'本步已完成',completed:'已完成',failed:'失败',running:'执行中',queued:'排队中',needs_reconciliation:'结果未知，待核对',uncertain:'结果未知',unknown:'无法确认',not_started:'尚未开始',satisfied:'满足',unsatisfied:'不满足',unreviewed:'未检查',agent_reviewed:'智能体评审已记录',paused:'已暂停'};
Object.assign(names,{production_complete:'制作完成，待聊天审查',design_ready_for_host:'设计已就绪，待聊天审查',needs_attention:'需要处理',not_satisfied:'不满足',not_declared:'未声明',pending:'待检查',image:'图片',web_ui:'网页',game_ui:'游戏 UI',layout_ready:'布局已就绪'});
Object.assign(names,{rework_preparing:'返工准备下一批 · 视口暂未执行',stage_pending_review:'阶段候选 · 智能体内部审查中',stage_review_failed:'阶段审查不通过 · 继续返工',stage_ready:'阶段已制作 · 继续后续工作',rework_required:'需返工 · 尚未执行',rework_running:'返工制作中',candidate_pending_review:'返工新候选 · 待智能体审查',review_failed:'审查不通过 · 需继续返工',integration_pending:'需返工 · 游戏接入待处理'});
Object.assign(names,{model3d:'模型',modeling:'模型制作',preparing:'准备下一批 · 视口待命'});
function label(value){return names[value]||value||'未记录';}
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node;}
function time(value){return value?new Date(value*1000).toLocaleString():'未记录';}
async function api(route,body,controller=new AbortController()){const timer=body?null:setTimeout(()=>controller.abort(),route.startsWith('api/plugin/state')?20000:8000);let response;try{response=await fetch(new URL(route,root),{cache:'no-store',signal:controller.signal,...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});}catch(cause){const e=new Error(body?'操作的连接已中断，请先核对原任务状态；不会自动重复提交。':'无法连接本机工作台。服务可能已退出；若已更新插件，请从插件重新打开。已保存文件仍保留。');e.kind='connection';throw e;}finally{if(timer!==null)clearTimeout(timer);}let data;try{data=await response.json();}catch(cause){const e=new Error('本机服务返回了无法识别的数据，请从插件重新打开工作台。');e.kind='invalid_response';throw e;}if(!response.ok){const e=new Error(response.status===403?'此页面地址已过期或不属于当前本机服务，请从插件重新打开工作台。':data.error||'本机任务读取失败');e.kind=response.status===403?'expired_address':'service_error';throw e;}return data;}
function pairs(node,data){node.replaceChildren();for(const [key,value]of data)node.append(el('dt',key),el('dd',value??'未记录'));}
function error(message){$('error').hidden=!message;$('error').textContent=message||'';}
function folderControl(row,caption){const box=el('div',undefined,'folder-location');if(!row){box.append(el('p','保存位置尚未提供，请在聊天中核对原任务。','muted'));return box;}box.append(el('strong',caption||row.label||'保存文件夹'));const path=el('code',row.path);path.title=row.path;box.append(path);const actions=el('div',undefined,'folder-actions'),copy=el('button','复制路径'),open=el('button','打开文件夹');copy.onclick=()=>action(async()=>{await navigator.clipboard.writeText(row.path);copy.textContent='已复制';});open.onclick=()=>action(async()=>{await api('api/plugin/open-folder',{project_id:selected,folder_id:row.id});open.textContent='已请求打开';});actions.append(copy,open);box.append(actions);return box;}
function currentUnknown(){return (state.production_status?.blocking_unknown_runs?.length||0)>0||['unknown','uncertain','needs_reconciliation'].includes(state.production_status?.status||state.job?.status);}
function foldersView(){const locations=state.artifact_locations,area=$('artifact-folders');area.replaceChildren();for(const row of locations?.folders||[])area.append(folderControl(row));if(!locations?.folders?.length)area.append(el('p','尚无可读取的保存位置。','muted'));const node=state.project?.layout_design?.nodes.find(n=>n.id===selectedNode),artifact=locations?.artifacts.find(a=>a.id===node?.version_id)||(state.project?.layout_design?null:locations?.artifacts.find(a=>a.kind==='design'));const af=locations?.folders.find(r=>r.path===animationFolder());$('current-folder').replaceChildren(folderControl(af|| (artifact?{id:artifact.folder_id,path:artifact.folder_path}:locations?.project_folder),af?(state.animations?.progress?.status==='running'?'正在制作的动画文件夹':'最终动画与图集文件夹'):artifact?'当前产物文件夹':'任务文件夹'));}
const promptCache=new Map();
 async function loadPrompt(projectId,summary) {
  if(summary.tool_arguments)return summary;
  const key=JSON.stringify([projectId,summary.step_id,summary.prompt_sha256,summary.status]);
  if(!promptCache.has(key)){
   const url=new URL('api/plugin/prompt/'+projectId+'/'+encodeURIComponent(summary.step_id),new URL('.',location.href));
   const pending=fetch(url).then(async response=>{
    const record=await response.json();
    if(!response.ok)throw new Error(record.error||'提示词读取失败');
    return record;
   });
   promptCache.set(key,pending);
   if(promptCache.size>48)promptCache.delete(promptCache.keys().next().value);
   pending.catch(()=>promptCache.delete(key));
  }
  return promptCache.get(key);
 }

function workflowOverview(){const box=$('workflow-overview');box.replaceChildren();const p=state.project;if(!p)return;const runs=(p.runs||[]).filter(r=>!r.stale),layout=p.layout_design,job=state.job||{},review=state.task_review||{};const productionDone=state.production_status?.status==='production_complete';const animation=state.animations?.current,progress=state.animations?.progress,vfx=state.models?.find(m=>m.kind==='vfx'&&m.playback);const rows=vfx? [['纹理','原返与版本已绑定','done'],['序列',`${vfx.playback.frames} 帧 / ${vfx.playback.fps} FPS`,'done'],['验证','像素 / 图集 / 时长',productionDone?'done':'waiting'],['交付',productionDone?'离线素材已导出 · 游戏接入未验':'等待核验',productionDone?'done':'waiting']]:animation||progress?[['底图','已保存 · 字形固定','done'],['序列',progress?.status==='running'?`${progress.completed} / ${progress.total} 帧`:`${animation?.frames.length||0} 帧已归档`,progress?.status==='running'?'active':'done'],['验证','像素 / alpha / 时长',productionDone?'done':'waiting'],['交付',productionDone?'图集与动画已导出':'制作中',productionDone?'done':'waiting']]:[['布局',layout?'已绑定':'本任务无结构化布局',layout?'done':'waiting'],['素材',layout?`${layout.ready_slots} / ${layout.image_slots} 已回填`:`${p.design_versions?.length||0} 张已保存`,runs.some(r=>r.status==='running')?'active':productionDone?'done':'waiting'],['拼装',layout?(layout.geometry_complete?'几何齐备':'等待素材'):'单图交付',layout?.geometry_complete?'done':'waiting'],['交付',review.status==='agent_completed'?'审查已归档':productionDone?'已导出，待聊天审查':'等待导出',productionDone||review.status==='agent_completed'?'done':'waiting']];if(state.production_status?.rework_request?.id)rows[rows.length-1]=['本轮返工',state.production_status.label||label(state.production_status.status),tone(state.production_status.status)];for(const [title,detail,status]of rows){const row=el('div',undefined,'workflow-phase');row.dataset.tone=status;row.append(el('i'),el('strong',title),el('span',detail));box.append(row);}}
function selectTask(id){
 if(pinned&&selected===id&&state?.selected===id&&!document.querySelector('main').hasAttribute('aria-busy'))return;
 pinned=true;selected=id;
 history.replaceState(null,'','?project='+encodeURIComponent(id));
 const task=state?.projects.find(p=>p.id===id);
 for(const button of $('tasks').children)button.setAttribute('aria-current',String(button.dataset.project===id));
 $('title').textContent=task?.title||'正在切换任务';
 $('stage').textContent='正在读取制作现场…';
 document.querySelector('main').setAttribute('aria-busy','true');
 lastRender='';
 activeRead?.abort();activeRead=null;
 clearTimeout(switchTimer);
 switchTimer=setTimeout(()=>{switchTimer=null;refresh();},50);
}
function tasks(){const q=$('search').value.trim().toLocaleLowerCase();$('tasks').replaceChildren();const rows=(state?.projects||[]).filter(p=>!q||p.title.toLocaleLowerCase().includes(q)||p.id.includes(q));for(const p of rows){const b=el('button',undefined,'task-item'),job=(state.jobs||[]).find(j=>j.project_id===p.id),status=p.pause_requested?'paused':p.production_status?.status||job?.status||p.phase;const images=hostImages(p);b.dataset.tone=images?'active':tone(status);b.setAttribute('aria-current',String(p.id===selected));b.append(el('strong',p.title),el('small',`${p.pause_requested?'已请求暂停':images?'生图中 · '+images+' 张':label(status)} · ${p.plugin_task?'插件任务':'已有项目'}`));b.dataset.project=p.id;b.onclick=()=>selectTask(p.id);$('tasks').append(b);}if(!rows.length)$('tasks').append(el('p',q?'没有匹配任务':'尚无制作任务','muted'));$('task-count').textContent=String(state?.projects.length||0);}
const stages={research:'检索参考',planning:'整理制作清单',plan:'整理制作清单',generate:'生成素材',design:'生成设计图',generating:'生成素材',processing:'处理素材',saving:'保存产物',reviewing:'视觉检查',visual_review:'视觉检查',aesthetic_review:'审美检查',set_review:'成套检查',modeling:'制作模型',model_planning:'准备模型',tool_processing:'本机处理',title_animation:'称号动画渲染与压缩',title_unity_export:'导出称号资源包',export:'导出交付'};
function stepName(row){const name=row.local_progress?.stage||animationStages[row.activity_stage]||stages[row.activity_stage]||stages[row.stage]||label(row.activity_stage||row.stage),asset=state?.project?.assets?.find(a=>a.id===row.asset_id);return asset?`${name} · ${asset.name}`:name;}
function hostStepName(row){if(row.host_image)return '宿主生图';const run=state?.workflow,node=run?.plan?.nodes.find(n=>run.nodes[n.id]?.source_step===row.id),item=run?.plan?.deliverables.find(i=>i.id===node?.deliverable_id),names={host_research:'资料与参考',host_design:'设计与工序选择',host_image:'画面制作',host_artifact_refine:'去AI完成度处理',host_mask:'选区表面修整',host_export:'规格导出',host_compress:'无损压缩',host_review:'对照自审'};return node?`${item?.name||'作品'} / ${names[node.unit]||node.unit}`:'宿主工序';}
function tone(status){return ['uncertain','unknown','needs_reconciliation','reconciliation_required','failed','issue','needs_attention','rework_required','review_failed','integration_pending'].includes(status)?'attention':['running','rework_running','generating','design','reviewing','dispatched'].includes(status)?'active':['completed','ready','satisfied','agent_completed','production_complete','design_ready_for_host','layout_ready'].includes(status)?'done':'waiting';}
function hostImages(project){
 const count=project.production_status?.host_images_active;
 if(Number.isInteger(count))return count;
 if(project.id!==selected)return 0;
 return (state.external_process||[]).filter(step=>step.prompt_prepared&&step.status==='running'&&step.lease_until*1000>Date.now()&&step.events?.at(-1)?.event?.phase==='executing').length;
}
function parallelView(){
 const jobs=new Map((state.jobs||[]).map(j=>[j.project_id,j]));
 if(state.job&&selected)jobs.set(selected,state.job);
 const rows=(state.projects||[]).filter(p=>p.plugin_task||jobs.has(p.id)||p.id===selected).map(p=>{
  const job=jobs.get(p.id);let status=p.production_status?.status||job?.status||'not_started';
  if(p.id===selected)status=state.production_status?.status||status;
  const group=['unknown','uncertain','needs_reconciliation','reconciliation_required','failed','needs_attention'].includes(status)?'attention':
   hostImages(p)||['running','rework_running','dispatched'].includes(status)?'active':['completed','cancelled','production_complete','design_ready_for_host','layout_ready'].includes(status)?'done':'waiting';
  return {id:p.id,title:p.title,status,group,pause:p.pause_requested,tracked:Boolean(job)||status!=='not_started'};
 });
 const signature=JSON.stringify({rows,selected});if(signature===parallelSignature)return;parallelSignature=signature;
 const map=$('parallel-map');map.replaceChildren();
 for(const [group,title]of [['waiting','待执行'],['active','执行中'],['attention','需处理'],['done','执行已结束']]){
  const lane=el('section',undefined,'parallel-lane'),members=rows.filter(r=>r.group===group);lane.dataset.tone=group;
  const heading=el('h3',title);heading.append(el('span',String(members.length)));lane.append(heading);
  const list=el('div',undefined,'parallel-items');
  for(const row of members){
   const button=el('button',undefined,'flow-task');button.dataset.tone=group;button.dataset.project=row.id;button.dataset.status=row.status;
   button.setAttribute('aria-current',String(row.id===selected));
   const cursor=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(cursor.namespaceURI,'path');
   cursor.setAttribute('viewBox','0 0 20 20');cursor.setAttribute('aria-hidden','true');path.setAttribute('d','M3 2 16 11 10 12 7 18Z');cursor.append(path);
   const text=el('span',undefined,'flow-task-text');text.append(el('strong',row.title),el('small',(row.tracked?label(row.status):'尚无执行回执')+(row.pause?' · 已请求暂停':'')));
   button.append(cursor,text);button.title=row.id;button.setAttribute('aria-label',`${row.title}，${text.lastChild.textContent}`);
   if(previousTaskStates.has(row.id)&&previousTaskStates.get(row.id)!==row.status)button.classList.add('state-changed');
   previousTaskStates.set(row.id,row.status);
   button.onclick=()=>selectTask(row.id);list.append(button);
  }
  if(!members.length)list.append(el('p','暂无任务','muted'));lane.append(list);map.append(lane);
 }
 const currentIds=new Set(rows.map(r=>r.id));for(const id of previousTaskStates.keys())if(!currentIds.has(id))previousTaskStates.delete(id);
}
function canvasViewRender(){
 const layout=state.project?.layout_design,studio=$('layout-studio');studio.hidden=!layout;$('node-inspector').hidden=!layout;
 document.body.classList.toggle('has-layout',Boolean(layout));
 if(!layout){canvasSignature='';return;}
 const signature=JSON.stringify({layout,canvasView,canvasState,selectedNode,pid:selected});
 if(signature===canvasSignature){sizeCanvas();return;}stopDrawingReplay('回放已停止 · 布局或视图已更新');canvasSignature=signature;
 const [w,h]=layout.canvas,canvas=$('layout-canvas');canvas.replaceChildren();canvas.style.width=w+'px';canvas.style.height=h+'px';canvas.style.background=canvasView==='blueprint'?'#f2f5fa':layout.background;
 document.body.classList.toggle('compare-layout',canvasView==='compare');$('blueprint-mini').hidden=canvasView!=='compare';
 canvas.dataset.view=canvasView;$('canvas-spec').textContent=`${w} × ${h} px`;
 const bySlot=new Map();for(const node of layout.nodes){if(!bySlot.has(node.slot_id))bySlot.set(node.slot_id,new Map());bySlot.get(node.slot_id).set(node.state,node);}
 const visible=[...bySlot.values()].map(group=>group.get(canvasState)||group.get('normal')).sort((a,b)=>a.z-b.z);
 const mini=$('mini-canvas');mini.replaceChildren();Object.assign(mini.style,{width:w+'px',height:h+'px'});for(const node of visible){const wire=el('div',undefined,'mini-node');wire.dataset.node=node.id;Object.assign(wire.style,{left:node.rect[0]+'px',top:node.rect[1]+'px',width:node.rect[2]+'px',height:node.rect[3]+'px',zIndex:node.z});wire.classList.toggle('selected',node.id===selectedNode);wire.append(el('span',node.name));wire.onclick=()=>{selectedNode=node.id;canvasSignature='';canvasViewRender();};mini.append(wire);}
 const strip=$('slot-strip');strip.replaceChildren();
 for(const node of visible){
  const [x,y,nw,nh]=node.rect,box=el('div',undefined,'layout-node');box.dataset.kind=node.kind;box.dataset.status=node.status;box.dataset.node=node.id;
  Object.assign(box.style,{left:x+'px',top:y+'px',width:nw+'px',height:nh+'px',zIndex:node.z});
  box.tabIndex=0;box.setAttribute('role','button');box.setAttribute('aria-label',`${node.name}，${nw}×${nh}，${localColors[node.status]||label(node.status)}`);
  box.classList.toggle('selected',node.id===selectedNode);
  const inspect=()=>{selectedNode=node.id;canvasSignature='';canvasViewRender();};box.onclick=inspect;box.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();inspect();}};
  if(canvasView==='blueprint'){
   box.append(el('span',node.name,'wire-name'),el('small',`${x}, ${y} · ${nw} × ${nh}`,'wire-dimensions'));
  }else if(node.kind==='box')box.style.background=node.color;
  else if(node.kind==='text'){box.textContent=node.text;Object.assign(box.style,{fontSize:node.font_size+'px',color:node.color,whiteSpace:'pre-wrap'});}
  else if(node.geometry_ready){const img=el('img');img.src=new URL('api/project-image/'+[selected,'asset',node.version_id].map(encodeURIComponent).join('/'),root).href;img.alt=node.name;img.draggable=false;box.append(img);}
  else {box.classList.add('missing-slot');box.append(el('span',node.name),el('small',`${nw} × ${nh} · ${localColors[node.status]||label(node.status)}`));}
  canvas.append(box);
  if(node.kind==='image'){
   const b=el('button',undefined,'slot-card');b.dataset.tone=['generating','reviewing'].includes(node.status)?'active':node.geometry_ready?'done':node.status==='waiting'?'waiting':'attention';b.setAttribute('aria-pressed',String(node.id===selectedNode));
   const thumb=el('span',node.geometry_ready?undefined:'—','slot-thumb');
   if(node.geometry_ready){const img=el('img');img.src=new URL('api/project-image/'+[selected,'asset',node.version_id].map(encodeURIComponent).join('/'),root).href;img.alt='';img.loading='lazy';thumb.append(img);}
   b.append(thumb,el('strong',node.name),el('small',`${nw} × ${nh} · ${localColors[node.status]||label(node.status)}`));b.onclick=inspect;strip.append(b);
  }
 }
 const node=layout.nodes.find(n=>n.id===selectedNode);$('node-inspector').replaceChildren();
 if(node){$('node-inspector').append(el('strong',node.name),el('span',`坐标 ${node.rect[0]}, ${node.rect[1]} · 原生尺寸 ${node.rect[2]} × ${node.rect[3]} · 层级 ${node.z} · 状态 ${node.state}`),el('span',node.kind==='image'?`${localColors[node.status]||label(node.status)} · 技术检查 ${label(node.technical_status)} · 视觉检查 ${label(node.review_status)}`:'文字与色块由布局本地绘制，不消耗生图调用'));}
 else $('node-inspector').append(el('strong','选择画布中的节点'),el('span','布局坐标是拼装与交付的共同依据；预览适合窗口，不改变下载文件的原生尺寸。'));
 $('assembly-status').textContent=`${layout.ready_slots} / ${layout.image_slots} 个素材已回填${layout.geometry_complete?'，几何拼装齐备':'，缺失项保留占位'}。字体与游戏内渲染另行核验。`;
 $('layout-download').href=new URL('api/plugin/layout/'+selected,root).href;
 foldersView();
 savedNodeReveal(layout);sizeCanvas();
}
function sizeCanvas(){const layout=state?.project?.layout_design;if(!layout)return;const viewport=$('canvas-viewport'),canvas=$('layout-canvas'),available=Math.max(1,viewport.clientWidth-(innerWidth>650?56:24)),maxHeight=innerWidth>650?Math.max(260,innerHeight-540):Infinity,scale=Math.min(1,available/layout.canvas[0],maxHeight/layout.canvas[1]);canvas.style.transform=`scale(${scale})`;viewport.style.height=Math.max(innerWidth>650?300:230,layout.canvas[1]*scale+64)+'px';canvas.style.left=(viewport.clientWidth-layout.canvas[0]*scale)/2+'px';if(canvasView==='compare'){const mv=$('mini-viewport'),mc=$('mini-canvas'),ms=Math.min(1,Math.max(1,mv.clientWidth-24)/layout.canvas[0]);mc.style.transform=`scale(${ms})`;mc.style.left=(mv.clientWidth-layout.canvas[0]*ms)/2+'px';mv.style.height=Math.max(120,layout.canvas[1]*ms+30)+'px';}workSwarm();}
function processView(p,j,b,count){
 clearTimeout(vfxPreviewTimer);vfxPreviewTimer=null;
 const runs=p?.runs||[],done=state.production_status?.status==='production_complete',relevant=runs.filter(r=>!r.stale&&(!done||!r.resolved&&r.status!=='failed')),active=[...relevant].reverse().find(r=>r.status==='running'),activity=p?.activity||{};
 const unknown=currentUnknown();
 let status=activity.status||j?.status||p?.phase||'not_started',title=activity.label||label(status),detail=activity.detail||'等待记录当前步骤。';
 const live=state.production_status?.live_model?.status?state.production_status.live_model:null;
 if(!p){status='not_started';title='尚无制作任务';detail='在 Agent 中发起制作后，这里显示实际执行过程。';}
 else if(unknown){status='needs_reconciliation';title='结果未知 · 等待核对';detail='保留已有产物和原请求，不自动重发。请在 Agent 中核对后继续。';}
 else if(j?.status==='failed'){status='failed';title='当前步骤失败';detail=j.error||'查看失败回执，已有产物保留。';}
 else if(j?.status==='queued'){status='queued';title='任务已排队';detail='等待执行名额，尚未开始本次模型请求。';}
 else if(j?.status==='production_complete'){status=j.status;const offline=state.production_status?.delivery_kind==='offline_vfx_assets'||state.models?.some(m=>m.kind==='vfx');title=offline?'本机特效素材已导出':'制作已完成';detail=offline?'离线素材与动画预览已保存；目标游戏技能接入尚未验证。审查在对应 Agent 聊天中进行。':'产物已保存并导出。审查在对应 Agent 聊天中进行。';}
 else if(j?.status==='design_ready_for_host'){status=j.status;title='设计已就绪';detail='设计已保存；在对应聊天审查后继续制作，尚未交付模型或动画。';}
 else if(j?.status==='needs_attention'){status=j.status;title='需要处理';detail=j.error||'已有产物保留，请在对应聊天核对检查证据。';}
 else if(j?.status==='running'&& !active){status='running';title='正在推进任务';detail='等待下一条实际步骤记录，不据此推断模型正在生成。';}
 if(!unknown&&active){status='running';title=animationStages[active.local_progress?.stage]||active.local_progress?.stage||animationStages[active.activity_stage]||stages[active.stage]||'正在推进任务';detail=active.local_progress?`${active.local_progress.source==='local sprite renderer'?'本机序列帧':'Blender 本机'}执行回执 · ${new Date(active.local_progress.at*1000).toLocaleTimeString()}${active.local_progress.total?` · 实际已保存 ${active.local_progress.completed} / ${active.local_progress.total} 帧`:''}`:state.animations?.progress?.status==='running'?`真实帧已保存 ${state.animations.progress.completed} / ${state.animations.progress.total}，继续制作与压缩。`:'当前本机步骤正在执行；没有估算模型完成比例。';}
 if(!unknown&&live){status=state.production_status.status;title=state.production_status.label||(status==='running'?'本机制作正在执行':label(status));const counts=Number.isInteger(live.completed_commands)&&Number.isInteger(live.queued_commands);detail=state.production_status.detail||(counts?`实际回执 ${live.completed_commands} 步完成 · ${live.queued_commands} 步待执行；最近渲染为未审查候选。`:state.animations?.progress?.status==='running'?`真实帧已保存 ${state.animations.progress.completed} / ${state.animations.progress.total}；后续处理以实际保存记录为准。`:'当前步骤已登记，尚无完整命令计数；不推测进度。');}
 if(!unknown&&state.production_status?.status==='agent_completed'){status='agent_completed';title='智能体审查已结束';detail=`审查结果：${label(state.task_review.outcome)}。判断与版本证据已归档。`;}
 if(p&&state.production_status?.rework_request?.id){status=state.production_status.status;title=state.production_status.label||label(status);detail=state.production_status.detail||detail;}
 if(p?.pause_requested)detail+=' 已请求暂停；已派发请求仍可能返回。';

 if(state.image_preparation&&!active&&!unknown&&!p?.pause_requested){
   const preparation=state.image_preparation;
   status='preparing';title=preparation.label;
   detail=preparation.detail+(preparation.last_progress_at?' · 最近记录 '+time(preparation.last_progress_at):'');
 }
 const external=state.external_process||[],hostActive=[...external].reverse().find(r=>['claimed','running','needs_reconciliation'].includes(r.status));
 if(hostActive&&!p?.pause_requested){const last=hostActive.events.at(-1)?.event,expired=hostActive.lease_until*1000<Date.now();status=expired||hostActive.status==='needs_reconciliation'?'needs_reconciliation':last?.phase==='failed'?'failed':last?.phase==='paused'?'paused':'running';title=status==='needs_reconciliation'?'外部工序等待核对':last?.phase==='failed'?'外部工序失败':({executing:'宿主工具正在执行',internal_review:'Agent正在自审',saving:'正在保存产物',preview_saved:'候选已保存',paused:'外部工序已暂停'})[last?.phase]||'外部工序已领取';detail=last?.message||last?.detail||'等待宿主工具的实际阶段回执；尚无已保存图像时画布保持为空。';}
 const observed=external.find(row=>row.host_image);
 if(observed&&!hostActive&&!active&&!p?.pause_requested){
   status=observed.status;
   title=status==='returned'?'宿主原图已保存':status==='failed'?'宿主生图失败':'等待生图回执';
   detail=observed.events.at(-1)?.event?.message||detail;
 }
 $('stage').textContent=p?`${state.animations?.current||state.animations?.progress?'称号动画':label(p.inputs.delivery)} · ${title}`:title;
 const current=$('current-step');current.dataset.tone=tone(status);current.setAttribute('role','status');current.setAttribute('aria-atomic','true');current.replaceChildren(el('span',label(status),'status-pill'),el('h2',title),el('p',detail));
 $('step-count').textContent=`${relevant.filter(r=>r.status==='completed').length+external.filter(r=>r.status==='returned').length} / ${relevant.length+external.length}`;
 $('saved-count').textContent=String(count);$('unknown-count').textContent=b?.unknown_outcomes?String(b.unknown_outcomes):unknown?'待核对':'0';
 $('step-flow').replaceChildren();for(const [index,row]of relevant.entries()){const item=el('li');item.dataset.tone=tone(row.status);item.title=`${time(row.started_at)}${row.ended_at?' → '+time(row.ended_at):''}`;item.append(el('span',String(index+1),'step-number'),el('strong',stepName(row)),el('small',row.resolved?'历史异常 · 已授权继续':label(row.status)));$('step-flow').append(item);}
 for(const row of external){const item=el('li');item.dataset.tone=tone(row.status);item.append(el('strong',hostStepName(row)),el('small',row.status==='returned'?'工具已返回 · 验收另行核对':row.events.at(-1)?.event?.phase==='paused'?'已暂停':label(row.status)));$('step-flow').append(item);}
 if(!relevant.length&&!external.length)$('step-flow').append(el('li','尚无执行步骤记录','muted'));
 $('runs').replaceChildren();for(const row of state.external_process||[]){const record=el('article',undefined,'record');record.append(el('strong',hostStepName(row)),el('span',row.status,'badge'),el('p',row.prompt_prepared?'绘图提示词已绑定 · 已保存文件 '+row.files_count+' 个':'尚未登记绘图提示词 · 非生图工序不要求提示词'));for(const entry of row.events||[]){const e=entry.event;record.append(el('small',time(e.observed_at||entry.received_at)),el('p',({waiting:'等待执行',executing:'执行中',internal_review:'Agent自审',saving:'保存中',preview_saved:'候选已保存',paused:'已暂停',failed:'失败'})[e.phase]+' · '+(e.message||e.detail||'真实阶段回执')));}$('runs').append(record);}
 for(const row of [...runs].reverse()){const record=el('article',undefined,'record');record.dataset.tone=row.stale||row.resolved?'waiting':tone(row.status);record.append(el('span',`${label(row.status)}${row.resolved?' · 历史请求，已授权继续，远端结果仍未知':row.stale?' · 历史输入版本':''}`,'badge'),el('strong',stepName(row)));
  record.append(el('p',row.error||(row.status==='running'?'等待当前步骤实际返回；服务未报告完成比例。':row.status==='uncertain'?'结果未知，不能当作失败后自动重发。':row.status==='completed'?'本步已完成；要求是否满足以检查结果为准。':'')));
  record.append(el('small',`${time(row.started_at)} → ${row.ended_at?time(row.ended_at):row.status==='running'?'等待结束记录':'未记录结束时间'}`));$('runs').append(record);}
 if(!runs.length&&!(state.external_process||[]).length)$('runs').append(el('p','暂无已记录步骤','muted'));
 if(window.YingzaoCompositionCanvas?.render(state))return;
 $('live-preview').replaceChildren();const previews=[];
 for(const row of p?.design_versions||[])if(!row.demo)previews.push({...row,kind:'design',name:'设计图'});
 for(const asset of p?.assets||[])for(const row of asset.versions||[])if(!row.demo)previews.push({...row,kind:'asset',name:asset.name});
 animationView();const mediaPriority=v=>v.kind==='model_progress'?3:v.kind==='vfx_progress'?2:v.kind==='external_preview'?(v.selected?1.5:1):0;const actual=[...(state.models||[])].sort((a,b)=>mediaPriority(b)-mediaPriority(a)).find(v=>v.preview_file&&!v.error);
 if(actual){if(actual.kind==='vfx')$('live-preview').append(vfxPreview(actual));else{const fig=el('figure'),im=el('img'),caption=el('figcaption',actual.name);im.src=new URL('api/file/'+encodeURIComponent(actual.preview_file),root);window.YingzaoObserveImage(im,state.selected,actual.image_timing?actual.candidate_id:null);im.alt=actual.kind==='vfx_progress'?'实际保存中的序列帧':actual.name||'真实产物预览';fig.append(im,caption);if(actual.kind==='vfx_progress')caption.append(el('small',`真实已保存 ${actual.completed} / ${actual.total} 帧`));if(actual.kind==='model_progress'){const live=actual.live_model;caption.append(el('small',`${live.status==='executing'?'正在执行真实命令':'本阶段已保存候选'} · ${live.stage} · ${live.objects} 对象 / ${live.mesh_vertices} 顶点 · ${live.completed_commands} 步完成`));caption.append(el('small','最近实际渲染；尚未审查通过，不是游戏内效果'));}$('live-preview').append(fig);}}
 else{previews.sort((a,b)=>(b.at||0)-(a.at||0));for(const item of previews.slice(0,1))$('live-preview').append(figure(item,p.id));if(!previews.length)$('live-preview').append(el('p',count?'模型或特效文件见“产物与版本”。':'尚无保存产物，等待真实返回。','preview-placeholder'));}
}
function figure(item,pid){const fig=el('figure'),link=el('a',undefined,'preview'),img=el('img'),caption=el('figcaption',item.name||'候选产物');const url=new URL('api/project-image/'+[pid,item.kind,item.id].map(encodeURIComponent).join('/'),root);img.src=url.href;img.alt=item.name||'产物预览';img.loading='lazy';link.href=url.href;link.target='_blank';link.rel='noopener';link.append(img);img.onerror=()=>{img.hidden=true;link.append(el('span','预览不可读，请核对原始产物'));};caption.append(el('small',`${item.current?'当前版本 · ':''}${item.id}`));if(item.sha256)caption.append(el('small','SHA-256 '+item.sha256));const download=el('a','下载原文件');download.href=new URL('api/plugin/artifact/'+[pid,item.kind,item.id].map(encodeURIComponent).join('/'),root).href;caption.append(download);const location=state?.artifact_locations?.artifacts.find(a=>a.id===item.id&&a.kind===item.kind);if(location){caption.append(el('span',location.file_name,'saved-file-name'),folderControl({id:location.folder_id,path:location.folder_path},'保存文件夹'));}fig.append(link,caption);return fig;}
// 版本保存在独立索引中。只向同源插件请求已登记的项目文件。
const genesisView=(()=>{
 const panel=$('genesis'),canvas=$('gs-canvas'),message=$('gs-status'),ctx=canvas.getContext('2d',{willReadFrequently:true});
 const fields=['gs-x','gs-y','gs-r','gs-b'].map($);
 let pid=null,work=null,active=null,origin=null,drag=null,view='now',serial=0,writing=false,painted=null;
 let statusTimer;
 const status=(s,bad=false)=>{
  clearTimeout(statusTimer);
  if(s&&!bad)statusTimer=setTimeout(()=>{message.textContent=''},3200);
  message.textContent=s;if(s)message.parentElement.hidden=false;message.dataset.error=bad?'yes':'no';};
 const box=()=>fields.map(i=>i.valueAsNumber);
 const setBox=values=>fields.forEach((i,k)=>i.value=values[k]??'');
 const addOption=(select,id,title)=>{const option=el('option',title);option.value=id;select.append(option);};
 let galleryStamp='';
 $('gs-keep').onclick=()=>{
  const order=work.lineup||[],key=work.current;
  write('lineup',{versions:order.includes(key)?order.filter(k=>k!==key):[...order,key]});
 };
 const gallery=$('gs-gallery'),observation=$('gs-observation');
 function evidence(row,note){
  if(!note)return;
  const strip=el('div','');strip.className='gs-checks';
  for(const check of note.checks||[]){
   const tag=el('span',({pass:'✓ ',issue:'需改 · ',unknown:'待看 · '})[check.status]+check.trait);
   tag.dataset.result=check.status;tag.title=check.evidence+(check.adjust?'　'+check.adjust:'');strip.append(tag);
  }
  if(strip.childElementCount)observation.append(strip);
  if(row.derived_from){
   const source=work.versions[row.derived_from];
   if(source){
    const back=el('button','查看返工前 · '+source.label);
    back.onclick=()=>write('select',{base:row.derived_from});observation.append(back);
   }
  }
  const follow=Object.entries(work.versions).filter(([,v])=>v.derived_from===work.current);
  for(const [key,version] of follow){
   const next=el('button','查看修订 · '+version.label);
   next.onclick=()=>write('select',{base:key});observation.append(next);
  }
  if(row.references?.length){
   const group=el('div','');group.className='gs-refgroup';
   group.append(el('strong','本稿参考'));
   for(const [i,card] of row.references.entries()){
    const cell=el('div',''),pin=work.pins?.[card.id];
    // 只展示仍在项目内的区域，不根据历史记录恢复已撤回的图片。
    if(pin?.preview){
     const thumb=el('img','');thumb.src=new URL('api/file/'+encodeURIComponent(pin.preview),root);thumb.alt=card.attribute;
     cell.append(thumb);
    }
    cell.append(el('span',(i+1)+' · '+card.attribute+(pin?'':'（已撤回）')));
    cell.title=card.value+'　排除 '+card.exclude;group.append(cell);
   }
   observation.append(group);
  }
 }
 function renderPins(){
  const list=$('gs-pins');list.replaceChildren();
  for(const [id,pin] of Object.entries(work.pins||{})){
   const row=el('div',''),desc=el('div',''),thumb=el('img',''),remove=el('button','撤回');
   if(pin.preview)thumb.src=new URL('api/file/'+encodeURIComponent(pin.preview),root);
   thumb.alt=pin.attribute;
   desc.append(el('strong',pin.attribute),el('p',pin.value),el('p','排除 '+pin.exclude));
   remove.onclick=()=>write('unpin',{choice:id});row.append(thumb,desc,remove);list.append(row);
  }
 }
 $('gs-pin').onclick=()=>{
  if(painted!==work.current||view!=='now'||!box().every(Number.isInteger))return status('请先在当前画面上选取参考区域。',true);
  write('pin',{base:work.current,box:box(),attribute:$('gs-attr').value,value:$('gs-value').value,exclude:$('gs-exclude').value});
 };
 function galleryView(){
  const stamp=JSON.stringify([pid,work.revision,work.current]);
  if(stamp===galleryStamp)return;
  galleryStamp=stamp;
  $('gs-keep').textContent=(work.lineup||[]).includes(work.current)?'从系列移出':'加入系列';
  const row=work.versions[work.current],note=row.observations?.at(-1);
  gallery.hidden=!note;
  observation.replaceChildren();observation.hidden=!note;
  if(note)observation.append(el('strong','AI 看图记录 · '+(row.label||'局部合成')),el('p',note.finding),el('p','下一步建议　'+note.next_step));
  evidence(row,note);
 }
 function paint(){
  if(!active){$('ed-context').hidden=true;return}
  ctx.clearRect(0,0,canvas.width,canvas.height);
  if(view==='diff'&&origin){
   // 这里只显示可见差异。最终保护验证在服务端对包括透明 RGB 的四通道执行。
   ctx.drawImage(origin,0,0);ctx.globalCompositeOperation='difference';ctx.drawImage(active,0,0);ctx.globalCompositeOperation='source-over';
  }else{
   ctx.drawImage(active,0,0);
   if(view==='before'&&origin){
    // 分界线跟随缩放后的图像，左右直接对照同一像素位置。
    const split=Math.round(canvas.width*$('ed-split').valueAsNumber/100);
    ctx.save();ctx.beginPath();ctx.rect(0,0,split,canvas.height);ctx.clip();
    ctx.clearRect(0,0,split,canvas.height);ctx.drawImage(origin,0,0);ctx.restore();
    ctx.fillStyle='#deefff';ctx.fillRect(split,0,2*canvas.width/Math.max(1,canvas.getBoundingClientRect().width),canvas.height);
   }
  }
  const [x,y,r,b]=box();
  updateActions();
  if(view==='now'&&valid()){
   if(toolIndex===0&&!sampling)previewColor(x,y,r-x,b-y);
   const w=canvas.width/Math.max(1,canvas.getBoundingClientRect().width);
   ctx.lineWidth=w*3;ctx.strokeStyle='#093a56';ctx.strokeRect(x,y,r-x,b-y);
   ctx.lineWidth=w*1.5;ctx.strokeStyle='#ecfaff';ctx.strokeRect(x,y,r-x,b-y);
   if(toolIndex===0&&oval){
    ctx.beginPath();ctx.ellipse((x+r)/2,(y+b)/2,(r-x)/2,(b-y)/2,0,0,Math.PI*2);
    ctx.setLineDash([5*w,5*w]);ctx.stroke();ctx.setLineDash([]);
   }
   ctx.fillStyle='#fff';
   for(const u of [x,r])for(const v of [y,b])ctx.fillRect(u-w*4,v-w*4,w*8,w*8);
  }
  $('gs-compare').setAttribute('aria-pressed',view==='before');$('gs-diff').setAttribute('aria-pressed',view==='diff');
 }
 for(const f of fields)f.oninput=()=>{view='now';paint();};
 for(const [id,mode] of [['gs-compare','before'],['gs-diff','diff']])$(id).onclick=()=>{view=view===mode?'now':mode;paint();};
 const read=async key=>{
  if(!key)return null;
  const row=work.versions[key];if(!row?.preview)throw Error('文件缺失或被替换，请核对原稿。');
  const im=new Image();im.src=new URL('api/file/'+encodeURIComponent(row.preview),root);await im.decode();return im;
 };
 async function show(){
  if(!panel.open||!work?.current||painted===work.current)return;
  const turn=++serial,key=work.current,row=work.versions[key];
  active=null;origin=null;painted=null;drag=null;canvas.width=1;canvas.height=1;
  try{
   const [a,b]=await Promise.all([read(key),read(row.parent)]);
   if(turn!==serial)return;
   active=a;origin=b;painted=key;canvas.width=a.naturalWidth;canvas.height=a.naturalHeight;
   $('gs-text').value=row.layer?.value??'';
   $('gs-width').value=$('gs-height').value='';
   $('gs-type-settings').hidden=!!row.layer;
   $('gs-letter').textContent=row.layer?'仅替换文字':'创建字层';
   $('gs-text-hint').textContent=row.layer?'沿用底图、字号、颜色和原位置。':'在画面上框选文字位置。';
   view='now';setBox([]);panX=panY=0;zoom=1;transform();paint();
   if(!reduced.matches)canvas.animate([{opacity:0,scale:'.966'},{opacity:1,scale:'1'}],{duration:430,easing:'cubic-bezier(.2,.8,.2,1)'});
  }catch(e){if(turn===serial)status(e.message,true);}
 }
 panel.ontoggle=show;
 const editor=$('studio-editor'),journal=$('studio-log');
 let branch=null;
 // 内置工作台可以仅预览指定分支。只认首屏项目内的实际版本，网址片段不能指定文件、提交操作或改变选稿。
 const entryProject=new URL(location.href).searchParams.get('project');
 let entryVersion=new URLSearchParams(location.hash.slice(1)).get('edit');
 // 已有编辑窗口自行判断草稿和任务是否允许跳转。画廊页也可接收同一作品的新锚点。
 window.addEventListener('hashchange',()=>{
  if(!work||editor.open||$('atelier').open||pid!==entryProject||new URL(location.href).searchParams.get('project')!==pid)return;
  const candidate=new URLSearchParams(location.hash.slice(1)).get('edit');
  if(candidate&&/^[a-f0-9]{32}$/.test(candidate)&&work.versions[candidate]?.preview){
   entryVersion=candidate;genesisView();
  }
 });
 const tabs=[...$('studio-tools').children],sections=[...panel.querySelectorAll('fieldset')];
 function tool(n){
  toolIndex=n;sampling=false;requestPaint();
  if(n>=0&&!reduced.matches)sections[n].animate([{opacity:0,transform:'translateX(20px)'},{opacity:1,transform:'none'}],{duration:340,easing:'cubic-bezier(.16,.9,.23,1)'});
  tabs.forEach((el,i)=>el.setAttribute('aria-pressed',String(i===n)));
  sections.forEach((el,i)=>el.hidden=i!==n);
 }
 tabs.forEach((el,i)=>el.onclick=()=>tool(i));

 $('studio-tools').after($('gs-keep'));$('studio-tools').parentElement.append(gallery);
 // 编辑窗口浏览分支只影响本地预览，实际提交带明确底稿和版本号。
 window.addEventListener('studio-edit',e=>{
  if(!work||writing)return;
  branch=e.detail||work.current;
  hand=spaceHeld=sampling=false;status('');tape='';painted=null;
  editor.showModal();panel.open=true;tool(0);tune();
  if(work.versions[branch]?.preview)openAtelier(branch,e.inspectReview===true,e.inspectScene===true);
  genesisView();show();
 });
 // 对象编辑沿用同一分支和版本事务，切换稿件时不向项目写入预览状态。
 function openAtelier(id,inspectReview=false,inspectScene=false){
  const project=pid;
  window.openAtelier({
   id,project,root,inspectReview,inspectScene,box:painted===id&&valid()?box():null,
   snapshot:()=>project===selected?work:null,
   // 只对打开的项目发起看图和局部重绘，图像由服务端按版本解析。
   director:payload=>api('api/plugin/director',{pid:project,...payload}),
   refresh:()=>project===selected?refresh():null,
   read:spec=>api('api/plugin/genesis',{pid:project,studio:spec}),
   save:async(op,payload,revision)=>{
    if(pid!==project||work.revision!==revision)throw Error('项目已更新，请重新打开当前版本。');
    const result=await write(op,payload);
    if(!result)throw Error(message.textContent||'本次操作没有完成，请核对项目状态。');
    return result;
   },
   view:k=>{if(project===selected)browse(k)},
   close:()=>editor.close()
  });
 }
 $('objects-open').onclick=()=>{if(work?.current)openAtelier(work.current)};
 $('edit-return').onclick=()=>editor.close();$('log-return').onclick=()=>journal.close();
 editor.onclose=()=>{
  const viewed=branch;branch=null;panel.open=false;serial++;drag=null;spaceHeld=false;
  if(viewed&&pid===selected&&work?.versions[viewed])window.YingzaoGallery.showVersion(viewed);
 };
 $('log-project').onchange=e=>{journal.close();selectTask(e.target.value)};
 let logStamp='';
 function showLog(){
  if(!journal.open)return;
  const events=state.project?.events||[],rows=Object.entries(state.genesis?.versions||{});
  const note=$('job-notice');
  const signature=JSON.stringify([pid,work?.revision,work?.session,events.length,events.at(-1),state.projects.map(p=>[p.id,p.title]),note.hidden?'':note.textContent]);
  if(signature===logStamp)return;logStamp=signature;
  $('log-name').textContent=state.project?.title||'当前项目';
  $('log-project').replaceChildren(...state.projects.map(p=>new Option(p.title,p.id,false,p.id===pid)));
  $('log-state').textContent=(work.session?.managed?work.session.outputs.length+' 张原图　·　'+(work.session.message||'')+'　·　':'')+rows.length+' 张作品'+(work.session?.pending?'　·　'+work.session.pending+' 项待回图':'')+(note.hidden?'':'　'+note.textContent);
  const box=$('log-items');box.replaceChildren();
  for(const [i,[id,v]] of [...rows.entries()].reverse()){
   const btn=el('button',''),img=new Image();img.alt='';img.loading='lazy';
   if(v.preview)img.src=new URL('api/file/'+encodeURIComponent(v.preview),root);
   btn.disabled=!v.preview;
   btn.append(img,el('strong',v.label||'作品 '+(i+1)),el('small',v.size.join(' × ')+(id===state.genesis.current?'　·　当前稿':'')));
   btn.onclick=()=>{journal.close();window.YingzaoGallery.showVersion(id)};
   box.append(btn);
  }
  for(const e of [...events].reverse()){
   const item=el('article','');item.append(el('small',time(e.at)),el('p',e.message));box.append(item);
  }
  if(!box.children.length)box.append(el('p','等待第一条制作记录'));
 }
 $('gy-close').onclick=()=>{journal.showModal();logStamp='';showLog()};

 async function write(op,values={}){
  if(writing||!work||pid!==selected)return;
  const original=pid;
  writing=true;updateActions();
  if(op==='export')status('正在本地无损压缩并逐像素核对…');
  try{
   const data=await api('api/plugin/genesis',{pid,studio:{op,expected_revision:work.revision,request_id:crypto.randomUUID(),...values}});
   if(original!==selected)return;
   if(editor.open&&op==='select')branch=values.base;
   if(editor.open&&data.version&&['apply','record','letter','retype','stack','separate','grade'].includes(op)){
    redo.clear();branch=data.version;
   }
   if(op==='export'){
    // 保留可再次点击的链接。浏览器不允许异步下载时无需重复编码。
    const a=el('a');a.href=new URL('api/file/'+encodeURIComponent(data.download),root);
    const key=data.base?.slice(0,8)||data.versions.length+'-images';
    a.download='yingzao-'+key+'.'+(data.delivery?.format||'png');
    data.link={href:a.href,name:a.download};a.click();
   }
   status(['apply','letter','retype'].includes(op)?'已改 '+data.changed+' 像素，保护区变化 '+data.outside_changed:op==='export'?'已请求下载 · '+data.link.name+' · 未改变定稿选择':'已保存至本项目');
   return data;
  }catch(e){if(original===selected){status(e.message,true);window.YingzaoGallery.notice(e.message);}}
  finally{
   // 放弃旧轮询的提交权，允许其连接正常结束，避免覆盖最新版本。
   if(original===selected)activeRead=null;
   try{await refresh()}finally{writing=false;if(editor.open)updateActions()}
  }
 }
 $('gs-import').onclick=()=>write('record',{source:$('gs-source').value});
 // 编辑轨迹只沿真实底稿关系切换。浏览不改项目，撤销和重做使用版本校验后的 select。
 const stage=$('ed-stage'),reel=$('ed-reel'),reduced=matchMedia('(prefers-reduced-motion: reduce)');
 const redo=new Map();
 let sampling=false,oval=true,blend='tint',zoom=1,panX=0,panY=0,hand=false,spaceHeld=false,toolIndex=0,tape='',raf=0;
 const clamp=(x,min,max)=>Math.min(max,Math.max(min,x));
 const valid=()=>{const [x,y,r,b]=box();return box().every(Number.isInteger)&&x>=0&&y>=0&&r>x&&b>y&&r<=canvas.width&&b<=canvas.height};
 const hasBox=()=>fields.some(f=>f.value!=='');
 const rgb=()=>$('gs-color').value.match(/[a-f0-9]{2}/gi).map(x=>parseInt(x,16));
 const press=(id,yes)=>$(id).setAttribute('aria-pressed',String(yes));
 function updateActions(){
  if(!work?.current)return;
  $('ed-split').hidden=view!=='before';
  const key=work.current,row=work.versions[key],parent=row?.parent;
  const pending=writing||painted!==key;
  $('gs-export').disabled=pending;
  $('gs-undo').disabled=pending||(!parent&&!hasBox());
  $('gs-redo').disabled=pending||!redo.has(key)||hasBox();
  $('gs-remove').disabled=pending||(!hasBox()&&!parent);
  $('gs-remove').lastElementChild.textContent=hasBox()?'删除选区':row.layer?'删除字层':'删除修改';
  $('gs-apply').disabled=pending||!valid()||view!=='now';
  $('ed-clear').disabled=!hasBox();
  $('ed-choose').hidden=key===state.genesis?.current;
  $('ed-choose').disabled=pending;
  const hud=$('ed-context');
  hud.hidden=!valid()||view!=='now'||toolIndex!==0;
  if(hud.hidden)sampling=false;
  press('ed-pick',sampling);
  if(!hud.hidden){
   const r=canvas.getBoundingClientRect(),bounds=stage.getBoundingClientRect();
   const [x,y,u,v]=box(),sx=r.width/canvas.width,sy=r.height/canvas.height;
   const left=r.left-bounds.left+(x+u)*sx/2-hud.offsetWidth/2;
   const below=r.top-bounds.top+v*sy+10;
   const above=r.top-bounds.top+y*sy-hud.offsetHeight-10;
   // 放在选区旁，优先露出四个缩放角。画布平移、缩放后重新定位。
   hud.style.left=clamp(left,4,bounds.width-hud.offsetWidth-4)+'px';
   hud.style.top=clamp(below+hud.offsetHeight<bounds.height?below:above,4,bounds.height-hud.offsetHeight-4)+'px';
   $('ed-readout').textContent=sampling?'点选底图颜色':(u-x)+' × '+(v-y);
   $('ed-save').disabled=pending||sampling;
  }

  press('ed-hand',hand||spaceHeld);press('ed-select',!hand&&!spaceHeld);
  canvas.style.cursor=sampling?'copy':hand||spaceHeld?'grab':'crosshair';
 }
 function clearSelection(){
  drag=null;sampling=false;setBox([]);view='now';paint();updateActions();
 }
 function browse(k){
  if(writing||!work?.versions[k]?.preview)return;
  branch=k;status('');genesisView();
 }
 function track(){
  const id=work.current,all=work.versions;
  if(!id)return;
  const sig=JSON.stringify([pid,work.revision,id,branch,state.genesis.current]);
  if(tape===sig)return;
  tape=sig;
  const base=k=>{const seen=new Set();while(all[k]?.parent&&!seen.has(k)){seen.add(k);k=all[k].parent}return k};
  const rootKey=base(id),keys=Object.keys(all),version=k=>'V'+String(keys.indexOf(k)+1).padStart(2,'0');
  const title=k=>all[k].label||(all[k].layer?'字层':all[k].parameters?.blend==='tint'?'局部调色':all[k].parent?'局部修改':'原图');
  $('ed-title').textContent=title(rootKey)+'　 /　'+version(id);
  $('ed-size').textContent=all[id].size.join(' × ')+' px';
  $('ed-hint').textContent=id===state.genesis.current?'当前稿':'预览分支';
  reel.replaceChildren();
  for(const k of keys){
   if(base(k)!==rootKey)continue;
   const b=el('button',''),img=new Image(),txt=el('span',version(k)+'  '+title(k));
   if(all[k].preview)img.src=new URL('api/file/'+encodeURIComponent(all[k].preview),root);
   img.alt='';img.loading='lazy';b.disabled=!all[k].preview;
   b.setAttribute('aria-pressed',String(k===id));b.title=txt.textContent;
   if(all[k].parent)b.title+=' · 来自 '+version(all[k].parent);
   b.append(img,txt);b.onclick=()=>browse(k);reel.append(b);
  }
  const pick=reel.querySelector('[aria-pressed=true]');
  if(pick)reel.scrollLeft=pick.offsetLeft-(reel.clientWidth-pick.offsetWidth)/2;
  updateActions();
 }
 async function selectStep(action){
  if(writing||!editor.open||!work?.current||painted!==work.current)return;
  if(hasBox()&&action!=='choose'){clearSelection();return}
  const from=work.current,row=work.versions[from],project=pid;
  const target=action==='redo'?redo.get(from):action==='choose'?from:row.parent;
  if(!target||!work.versions[target]?.preview)return;
  // 分支跳转与删除都只改变当前版本指针，不擦除源图、派生稿或保护记录。
  const result=await write('select',{base:target});
  if(!result||pid!==project||state.genesis?.current!==target)return;
  if(action==='undo'||action==='remove')redo.set(target,from);
  else if(action==='redo')redo.delete(from);
  if(editor.open){
   updateActions();
   status(action==='remove'?'已移除这一步，可重做':action==='redo'?'已重做':action==='undo'?'已撤销，原版本保留在轨迹中':'已设为当前稿');
  }
 }
 $('gs-undo').onclick=()=>selectStep('undo');$('gs-redo').onclick=()=>selectStep('redo');
 $('gs-remove').onclick=()=>selectStep('remove');$('ed-choose').onclick=()=>selectStep('choose');
 canvas.tabIndex=0;
 $('ed-clear').onclick=$('ed-cancel').onclick=clearSelection;
 $('ed-save').onclick=()=>$('gs-apply').click();
 $('ed-pick').onclick=()=>{sampling=!sampling;hand=false;updateActions()};
 $('gs-history').onchange=e=>browse(e.target.value);
 function transform(){
  const boundX=Math.max(0,(canvas.clientWidth*zoom-stage.clientWidth)/2+40);
  const boundY=Math.max(0,(canvas.clientHeight*zoom-stage.clientHeight)/2+40);
  panX=clamp(panX,-boundX,boundX);panY=clamp(panY,-boundY,boundY);
  canvas.style.transform='translate('+panX+'px,'+panY+'px) scale('+zoom+')';
  $('ed-fit').textContent=zoom===1?'适应':Math.round(zoom*100)+'%';
  $('ed-less').disabled=zoom<=.5;$('ed-more').disabled=zoom>=8;
 }
 function magnify(next,e){
  const old=zoom;zoom=clamp(next,.5,8);
  const r=stage.getBoundingClientRect(),x=e?e.clientX-r.left-r.width/2:0,y=e?e.clientY-r.top-r.height/2:0;
  panX=x-(x-panX)*zoom/old;panY=y-(y-panY)*zoom/old;
  transform();requestPaint();
 }
 $('ed-hand').onclick=()=>{hand=true;updateActions()};
 $('ed-select').onclick=()=>{hand=false;updateActions()};
 $('ed-fit').onclick=()=>{panX=panY=0;magnify(1)};
 $('ed-more').onclick=()=>magnify(zoom*1.3);$('ed-less').onclick=()=>magnify(zoom/1.3);
 stage.onwheel=e=>{e.preventDefault();magnify(zoom*Math.exp(-clamp(e.deltaY,-200,200)*.002),e)};
 new ResizeObserver(()=>{if(editor.open){transform();requestPaint()}}).observe(stage);
 // 画布坐标始终基于缩放后的实际矩形。平移和选区编辑互斥。
 function point(e){
  const a=canvas.getBoundingClientRect();
  return [Math.floor(clamp((e.clientX-a.left)/a.width,0,1)*canvas.width),Math.floor(clamp((e.clientY-a.top)/a.height,0,1)*canvas.height)];
 }
 function move(e){
  if(!drag||drag.pointer!==e.pointerId)return;
  if(drag.pan){panX=drag.pan[0]+e.clientX-drag.x;panY=drag.pan[1]+e.clientY-drag.y;transform();updateActions();return}
  const [x,y]=point(e),[a,b,r,d]=drag.orig;
  if(drag.translate){
   const dx=clamp(x-drag.x,-a,canvas.width-r),dy=clamp(y-drag.y,-b,canvas.height-d);
   setBox([a+dx,b+dy,r+dx,d+dy]);
  }else setBox([Math.min(x,drag.x),Math.min(y,drag.y),Math.max(x,drag.x),Math.max(y,drag.y)]);
  requestPaint();
 }
 stage.onpointerdown=e=>{
  if(e.target.closest('#ed-context')||e.target===$('ed-split')||!active||writing||drag||!e.isPrimary||e.button>1)return;
  const pan=hand||spaceHeld||e.button===1;
  if(!pan&&e.target!==canvas)return;
  if(sampling&&e.target===canvas){
   // 从未着色的底图取样，选框和调色预览绝不能混入像素。
   const [x,y]=point(e),pixel=document.createElement('canvas');
   pixel.width=pixel.height=1;
   const source=pixel.getContext('2d');
   source.drawImage(active,Math.min(x,canvas.width-1),Math.min(y,canvas.height-1),1,1,0,0,1,1);
   const sample=source.getImageData(0,0,1,1).data;
   $('gs-color').value='#'+Array.from(sample.slice(0,3),v=>v.toString(16).padStart(2,'0')).join('');
   sampling=false;tune();return;
  }
  canvas.focus({preventScroll:true});stage.setPointerCapture(e.pointerId);
  const [x,y]=point(e),orig=box(),[a,b,r,d]=orig;
  drag={x,y,orig,pointer:e.pointerId};
  if(pan){Object.assign(drag,{x:e.clientX,y:e.clientY,pan:[panX,panY]});return}
  view='now';
  if(valid()){
   const tol=10*canvas.width/canvas.getBoundingClientRect().width;
   for(const [u,v] of [[a,b],[r,b],[a,d],[r,d]])if(Math.hypot(u-x,v-y)<tol){
    drag.x=u===a?r:a;drag.y=v===b?d:b;return;
   }
   drag.translate=x>=a&&x<r&&y>=b&&y<d;
  }
  move(e);
 };
 stage.onpointermove=move;
 stage.onpointerup=e=>{if(drag?.pointer!==e.pointerId)return;move(e);if(!drag.pan&&!valid())setBox([]);drag=null;requestPaint()};
 stage.onpointercancel=stage.onlostpointercapture=e=>{if(drag?.pointer===e.pointerId){if(!drag.pan)setBox(drag.orig);drag=null;requestPaint()}};
 function requestPaint(){if(!raf)raf=requestAnimationFrame(()=>{raf=0;if(editor.open)paint()})}
 function tune(){
  press('ed-oval',oval);press('ed-rect',!oval);$('ed-softrow').hidden=oval;
  press('ed-tint',blend==='tint');press('ed-flat',blend==='solid');
  $('ed-opacity').textContent=$('ed-strength').value+'%';$('ed-soft').textContent=$('ed-feather').value+' px';
  view='now';requestPaint();
 }
 $('ed-split').oninput=requestPaint;
 $('ed-oval').onclick=()=>{oval=true;tune()};$('ed-rect').onclick=()=>{oval=false;tune()};
 $('ed-tint').onclick=()=>{blend='tint';tune()};$('ed-flat').onclick=()=>{blend='solid';tune()};
 for(const id of ['ed-strength','ed-feather','gs-color'])$(id).oninput=tune;
 for(const color of ['#d4e9ff','#7493ff','#33cac3','#ebbf82','#ef755e','#cb84df']){
  const b=el('button','');b.style.backgroundColor=color;b.title=color;b.setAttribute('aria-label',color);
  b.onclick=()=>{$('gs-color').value=color;tune()};$('ed-colors').append(b);
 }
 // 预览只写屏幕画布。服务端以原始 RGBA 母版计算并核对选区之外的像素。
 function previewColor(x,y,w,h){
  const f=$('ed-feather').valueAsNumber,mix=$('ed-strength').valueAsNumber/100;
  const patch=ctx.getImageData(x,y,w,h),data=patch.data,c=rgb();
  const l=(299*c[0]+587*c[1]+114*c[2])/1000,d=c.map(n=>n-l);
  const lo=Math.max(.000001,-Math.min(...d)),hi=Math.max(.000001,Math.max(...d));
  const lut=Array.from({length:256},(_,v)=>blend==='solid'?c:d.map(n=>Math.round(v+n*Math.min(1,v/lo,(255-v)/hi))));
  for(let j=0,i=0;j<h;j++)for(let k=0;k<w;k++,i+=4){
   let a=f?mix*Math.min(1,Math.min(j+.5,k+.5,w-k-.5,h-j-.5)/(1.45*f)):mix;
   if(oval){
    const u=2*(k+.5)/w-1,v=2*(j+.5)/h-1,t=clamp((Math.sqrt(u*u+v*v)-.32)/.68,0,1);
    a=mix*(1-t*t*(3-2*t));
   }
   const tint=lut[Math.round((data[i]*299+data[i+1]*587+data[i+2]*114)/1000)];
   for(let q=0;q<3;q++)data[i+q]+=a*(tint[q]-data[i+q]);
  }
  ctx.putImageData(patch,x,y);
 }
 // 删除后原按钮会失焦，快捷键改由文档接收，并严格限定在本编辑窗口。
 document.addEventListener('keydown',e=>{
  if(!editor.open||$('atelier').open||e.defaultPrevented)return;
  if(e.target.closest('input:not([type=range]):not([type=color]),select,textarea,[contenteditable=true]')||e.altKey||e.isComposing)return;
  const k=e.key.toLowerCase(),cmd=e.ctrlKey||e.metaKey;
  if(cmd&&(k==='z'||k==='y')){e.preventDefault();if(!e.repeat)selectStep(k==='y'||e.shiftKey?'redo':'undo');return}
  if(cmd)return;
  if(k==='delete'||k==='backspace'){e.preventDefault();if(!e.repeat)selectStep('remove')}
  if(k==='i'&&valid()&&toolIndex===0){e.preventDefault();$('ed-pick').click();return}
  if(k==='escape'&&sampling){e.preventDefault();sampling=false;updateActions();return}
  if(k==='escape'&&hasBox()){e.preventDefault();clearSelection()}
  if(k===' '&&!e.target.closest('button,input')){e.preventDefault();spaceHeld=true;updateActions()}
  if(k==='h'||k==='m'){hand=k==='h';updateActions()}
  if(k==='0')$('ed-fit').click();
 });
 const lift=()=>{spaceHeld=false;if(editor.open)updateActions()};
 window.addEventListener('keyup',e=>{if(e.key===' ')lift()});window.addEventListener('blur',lift);
 
 $('gs-export').onclick=()=>{
  const width=$('gs-width'),height=$('gs-height');
  const size=[width.valueAsNumber,height.valueAsNumber];
  if(width.validity.badInput||height.validity.badInput)return status('请输入整数尺寸。',true);
  if(!width.value&&!height.value)return write('export',{base:work.current});
  if(!size.every(n=>Number.isInteger(n)&&n>0))return status('请同时填写有效的宽度与高度。',true);
  write('export',{base:work.current,size});
 };
 $('gs-letter').onclick=()=>{
  if(painted!==work.current||view!=='now')return status('请先回到当前版本。',true);
  const value=$('gs-text').value,base=work.current;
  // 重排只能改内容，不能另附坐标覆盖原字层或意外更换字体。
  if(work.versions[base].layer)return write('retype',{base,value});
  if(!box().every(Number.isInteger))return status('请先在底稿上框选排字范围。',true);
  write('letter',{base,value,box:box(),font:$('gs-font').value,px:$('gs-px').valueAsNumber,rgb:$('gs-ink').value.match(/[a-f0-9]{2}/gi).map(v=>parseInt(v,16))});
 };
 $('gs-apply').onclick=()=>{
  if(painted!==work.current||view!=='now'||!box().every(Number.isInteger))return status('请在当前版本上框选完整的修改范围。',true);
  write('apply',{base:work.current,box:box(),rgb:rgb(),blend,strength:$('ed-strength').valueAsNumber,shape:oval?'radial':'rect',feather:oval?0:$('ed-feather').valueAsNumber});
 };
 $('gs-remember').onclick=()=>write('remember',{base:work.current,attribute:$('gs-attr').value,value:$('gs-value').value,exclude:$('gs-exclude').value});
 return ()=>{
  if(pid!==selected){
   if($('atelier').open)$('atelier').close();
   galleryStamp='';serial++;redo.clear();tape='';branch=null;pid=selected;painted=null;active=null;origin=null;panel.open=false;status('');
   for(const i of ['gs-value','gs-attr','gs-exclude','gs-text','gs-width','gs-height'])$(i).value='';
  }
  work=state.genesis;
  if(work?.session?.managed){
   // 计划、工具执行和原件返回是三个不同事实。选择了参考不代表已经发送。
   const stages={host_research:'资料核对',host_design:'构图设计',host_artifact_preflight:'画前检查',
    host_image:'等待生成',host_artifact_diagnose:'原图检查',host_artifact_refine:'局部精修',
    host_review:'作品审查',host_export:'导出',host_compress:'压缩'};
   const phase=d=>{
    const a=state.workflow?.next_actions?.find(a=>a.deliverable_id===d.id);
    if(!a)return '';
    return ({needs_reconciliation:'待核对',failed:'执行失败',needs_evidence:'待补证据',awaiting_review:'待审查'})[a.status]||stages[a.unit]||'';
   };
   const plan=state.workflow?.plan,active=state.production_status?.host_images_active||0;
   work.session={...work.session,enabled:state.plugin.enabled,active,
    message:!state.plugin.enabled?'插件已暂停':state.job?.error||(currentUnknown()?'原请求待核对，未自动重发':state.project?.activity?.label||state.production_status?.label),
    items:(plan?.deliverables||[]).map(d=>({id:d.id,name:d.name||d.id,refs:d.reference_sha256?.length||0,
     stage:phase(d),local:d.local_only,review:d.style_review_only}))};
  }
  if($('atelier').open)$('atelier').dispatchEvent(new Event('atelier-refresh'));
  panel.hidden=!work||(!state.plugin.enabled&&!work.session);
  // 浏览稿独立于当前编辑版本，只有明确选择才写回项目。
  window.YingzaoGallery.sync(selected,panel.hidden?null:work,state.project?.title,write,
   // 查询不创建写入回执，当前项目在切换时会关闭审美窗口。
   attribute=>api('api/plugin/genesis',{pid:selected,studio:{op:'taste',...(attribute?{attribute}:{})}}));
  if(panel.hidden)return;
  if(entryVersion){
   const id=entryVersion;entryVersion=null;
   if(pid===entryProject&&/^[a-f0-9]{32}$/.test(id)&&work.versions[id]?.preview){
    requestAnimationFrame(()=>{
     if(selected===entryProject&&pid===selected&&!writing&&!editor.open&&!$('atelier').open&&work?.versions[id]?.preview){
      const event=new CustomEvent('studio-edit',{detail:id});
      // 直达关系页只读本版已有记录，不因链接或切换页签提交分析。
      const view=new URLSearchParams(location.hash.slice(1)).get('view');
      event.inspectReview=view==='director';event.inspectScene=view==='scene';
      window.dispatchEvent(event);
     }
    });
   }
  }
  if(editor.open&&branch&&work.versions[branch])work={...work,current:branch};
  showLog();
  const sources=$('gs-source'),chosen=sources.value;sources.replaceChildren();
  Object.keys(work.sources).forEach((id,i)=>addOption(sources,id,(id.startsWith('input:')?'项目附件 ':'宿主原图 ')+(i+1)+' · '+work.sources[id].slice(0,7)));
  if(Object.hasOwn(work.sources,chosen))sources.value=chosen;
  $('gs-import').disabled=!sources.value;
  $('gs-import').hidden=sources.parentElement.hidden=!sources.value;
  message.parentElement.hidden=!sources.value&&!message.textContent;
  $('gs-body').hidden=!work.current;
  if(!work.current)return;
  galleryView();
  const history=$('gs-history');history.replaceChildren();
  Object.entries(work.versions).forEach(([key,r],i)=>addOption(history,key,'V'+(i+1)+(r.label?' · '+r.label:r.layer?' · 字层':r.parameters?.blend==='tint'?' · 局部调色':r.parent?' · 局部修改':' · 底稿')));
  history.value=work.current;
  const row=work.versions[work.current];
  $('gs-size').textContent=row.size.join(' × ');
  for(const id of ['gs-undo','gs-compare','gs-diff'])$(id).disabled=!row.parent;
  const choices=$('gs-choices');choices.replaceChildren();
  for(const [key,r] of Object.entries(work.choices)){
   const label=el('p',r.attribute+' · '+r.value+'，排除 '+r.exclude+' '),remove=el('button','撤回');
   remove.onclick=()=>write('forget',{choice:key});label.append(remove);choices.append(label);
  }
  renderPins();if(editor.open)track();show();
 };
})();

// 首次打开、空项目和失效链接都留在同一工作台，未拿到快照前不展示旧制作面板。
function arrival(title,info,retry=false){
 document.body.classList.add('opening');
 $('arrival-title').textContent=title;$('arrival-info').textContent=info;
 $('arrival-retry').hidden=!retry;
 $('arrival-projects').hidden=!retry&&!state?.projects?.length;
}
$('arrival-retry').onclick=()=>{nextReadAt=0;lastRender='';refresh()};
$('arrival-projects').onclick=()=>{
 if(state?.projects?.length){$('gy-close').click();return}
 pinned=false;selected=null;history.replaceState(null,'',location.pathname);
 lastRender='';nextReadAt=0;refresh();
};
function render(){
 genesisView();
 for(const img of observedImages){
  if(!img.isConnected){imageVisibility.unobserve(img);observedImages.delete(img);}
 }
 // 任务记录与作品在同一项目上下文，创世纪不再驱动隐藏的旧流程渲染。
 if(!state.project&&!document.body.classList.contains('studio')){
  arrival('灵感场','在 Codex 中描述画面，新作品会在这里展开。');
  return;
 }
 document.body.classList.remove('opening');
 if(document.body.classList.contains('studio')){
  document.body.classList.remove('composed-canvas');
  const error=state.job?.error;
  if(error||currentUnknown())window.YingzaoGallery.notice(error||'有待核对的请求，不会自动重发。');
  return;
 }
 $('workflow-overview').hidden=false;
 const p=state.project,j=state.job,b=state.budget,s=state.plugin.scheduler;
 $('connection').textContent=(state.plugin.enabled?'插件已开启':'插件已关闭')+' · 本机状态已同步';
 const totals=state.host_image_counts;
 $('capacity').textContent=totals?`${totals.tasks} 个任务`:'待同步';
 $('queue').textContent=totals?`${totals.images} 张等待回图`:'正在读取全局生图计数';
 $('queue').title=`API 调度占用 ${s.active} / ${s.max_active??'不限'} · 排队 ${state.jobs.filter(v=>v.status==='queued').length}`;
 tasks();$('title').textContent=p?.title||'等待制作任务';$('stage').textContent=p?(p.pause_requested?'已请求暂停 · 已派发请求仍可能返回':p.activity?.label||label(j?.status||p.phase)):'在宿主 Agent 中描述需求，制作过程会显示在这里。';
 $('copy-task').disabled=!p;
 $('gallery').replaceChildren();$('references').replaceChildren();let count=0;
 for(const animation of state.animations?.versions||[]){const card=el('figure'),im=el('img'),caption=el('figcaption',`${animation.current?'当前交付':animation.input_current?'当前修订候选 · 待选择':'历史动画'} · ${animation.frames.length} 帧 / ${animation.fps} FPS`);im.src=new URL(animation.preview_url,root);im.alt='已保存的称号动画';im.loading='lazy';for(const [route,text]of [[animation.unity_url,'本游戏称号资源'],[animation.runtime_url,'通用图集'],[animation.full_url,'母版备份']])if(route){const a=el('a',text);a.href=new URL(route,root);caption.append(a);}card.append(im,caption);$('gallery').append(card);count++;}
 if(p){
  for(const row of p.design_versions||[]){if(row.demo)continue;$('gallery').append(figure({...row,kind:'design',name:'设计图'},p.id));count++;}
  for(const asset of p.assets||[])for(const row of asset.versions||[]){if(row.demo)continue;$('gallery').append(figure({...row,kind:'asset',name:asset.name},p.id));count++;}
  for(const model of state.models||[]){const card=el('figure'),caption=el('figcaption',model.name+(model.kind==='external_preview'?` · ${model.input_current?'当前修订':'历史修订'} · ${model.selected?'已选择，仍须审查有效':'待选择'} · 审查：${label(model.review_outcome||'pending')}`:' · '+model.kind));if(model.error)caption.append(el('p',model.error));if(model.preview_file){const im=el('img');im.src=new URL('api/file/'+encodeURIComponent(model.preview_file),root).href;im.alt=model.kind==='vfx'?'真实特效动画预览':model.name||'真实产物预览';im.loading='lazy';card.append(im);}for(const [key,title]of [['glb_file','下载模型'],['preview_file','查看预览']])if(model[key]){const a=el('a',title);a.href=new URL('api/file/'+encodeURIComponent(model[key]),root).href;a.target='_blank';a.rel='noopener';caption.append(a,el('br'));}for(const f of model.files||[]){const a=el('a','下载 '+f.format);a.href=new URL('api/file/'+encodeURIComponent(f.file_id),root).href;caption.append(a,el('br'));}card.append(caption);$('gallery').append(card);count++;}
  for(const image of state.images||[]){if(!image.id.includes('/attachment/')&&!image.id.includes('/design_input/'))continue;const [,,kind,id]=image.id.split('/');$('references').append(figure({...image,kind,id},p.id));}
 }
 $('artifact-count').textContent=count;$('empty').hidden=count>0;if(p&&!count){$('empty').querySelector('h2').textContent='等待实际产物';$('empty').querySelector('p').textContent='已有任务，尚无可展示产物。请查看制作过程与失败回执。';}else if(!p){$('empty').querySelector('h2').textContent='让需求进入制作';$('empty').querySelector('p').textContent='在宿主 Agent 中描述或修改需求。这里展示真实任务、制作过程和返回产物。';}
 canvasViewRender();parallelView();processView(p,j,b,count);foldersView();workflowOverview();workSwarm();
 $('job-notice').hidden=true;const unknown=currentUnknown();
 $('job-notice').dataset.history='false';if(unknown||j?.error||p?.pause_requested){$('job-notice').hidden=false;$('job-notice').textContent=unknown?(state.production_status?.orphaned_run?'原执行进程已退出；保留在途记录，须核对原请求，不自动重发。':'当前有未核对的制作请求，不自动重发。已有产物仍可查看。'):j?.error||'已请求暂停；正在执行的请求可能仍返回。';}else if(b?.unknown_outcomes){$('job-notice').hidden=false;$('job-notice').dataset.history='true';$('job-notice').textContent=`当前制作${state.production_status?.status==='running'?'正在进行':'已结束'}；另有 ${b.unknown_outcomes} 条历史请求的结果与费用仍未知，记录保留，不自动重发。`; }
 pairs($('context'),p?[['任务编号',p.id],['制作来源',label(state.route?.route||p.execution.backend)],['阶段',label(j?.status||p.phase)],['交付类型',label(p.inputs.delivery)],['更新时间',time(p.updated_at)]]:[['状态','等待任务']]);
 pairs($('budget'),b?[['总调用',`${b.calls} / ${b.limits.max_calls??'未设上限'}`],['图片调用',`${b.images} / ${b.limits.max_images??'未设上限'}`],['文字与复核',b.text_calls],['结果未知',b.unknown_outcomes],['服务报告费用',b.reported_actual_usd==null?'无法确认':`$${b.reported_actual_usd}`],['额度口径','已记录预留，不含未跟踪历史']]:[['调用','尚无当前任务记录']]);
 $('requirement').textContent=p?.delivery_scope?.finding?`当前交付补充要求\n${p.delivery_scope.finding}\n\n原关键画面阶段记录\n${p.requirement}`:p?.requirement||'尚未选择任务';pairs($('inputs'),p?Object.entries(p.inputs).filter(([k])=>k!=='attachments').map(([k,v])=>[({task_type:'任务类型',delivery:'交付目标',design_size:'画布',design_only:'仅制作设计图',expected_asset_count:'预期素材数'})[k]||k,v==null?'未指定':typeof v==='boolean'?(v?'是':'否'):label(String(v))]):[]);
 $('visual-prompts').replaceChildren();
 for(const row of state.visual_prompts||[]){
  const projectId=state.project.id,item=el('details');
  const heading=el('summary',`第 ${row.input_revision} 版 · ${row.target_tool} · ${row.status==='tool_input_reported'?'工具回执已登记':'已准备，待实际调用'}`);
  const body=el('div','正在读取提示词');
  item.append(heading,body);
  item.addEventListener('toggle',async()=>{
   if(!item.open)return;
   try{
    const prompt=await loadPrompt(projectId,row);
    body.replaceChildren(el('p','Agent 整理的绘图说明'),el('pre',prompt.optimized),el('p','实际送模提示词'),el('pre',prompt.prompt));
   }catch(e){body.textContent=e.message;}
  });
  $('visual-prompts').append(item);
 }
 if(!(state.visual_prompts||[]).length)$('visual-prompts').append(el('p','尚无生图提示词；普通代码或本地工序无需生图。','muted'));
 $('events').replaceChildren();for(const row of [...(p?.events||[])].reverse()){const record=el('article',undefined,'record');record.append(el('small',time(row.at)),el('p',row.message));$('events').append(record);}
 $('check-list').replaceChildren();for(const issue of state.animations?.issues||[])$('check-list').append(el('p',issue,'notice error'));const ai=state.animations?.current;if(ai){const check=el('article',undefined,'record');check.append(el('h2','当前称号动画交付'),el('p',`${ai.frames.length} 帧 / ${ai.fps} FPS / ${ai.duration_seconds} 秒；真实文件与指纹绑定。`));if(ai.compression?.before_bytes)check.append(el('p',`无损压缩：${(ai.compression.before_bytes/1e6).toFixed(2)} MB → ${(ai.compression.after_bytes/1e6).toFixed(2)} MB；最终视觉判断以聊天审查记录为准。`));$('check-list').append(check);}for(const asset of p?.assets||[]){const article=el('article',undefined,'record');article.append(el('h2',asset.name));for(const [key,title]of [['technical','技术检查'],['visual','视觉复核'],['aesthetic','审美复核']]){const data=asset[key]||{};article.append(el('p',`${title}：${label(data.status)}${data.stale?'（已过期）':''}`));if(data.summary)article.append(el('p',data.summary,'muted'));const details=el('details');details.append(el('summary','查看'+title+'证据'),el('pre',JSON.stringify(data,null,2)));article.append(details);}$('check-list').append(article);}
 if(!p?.assets.length&&!ai)$('check-list').append(el('p','尚无逐项产物检查；不能将步骤完成当成要求满足。','muted'));
 const current=state.production_status?.facts;
 if(current){const box=el('article',undefined,'record');box.append(el('h2','当前修订的四层事实'),el('p',`执行：${current.execution} · 候选：${current.candidate} · 审查：${current.review.status} / ${current.review.outcome||'待判断'} · 交付：${current.delivery.status}`));$('check-list').prepend(box);}
 const quality=current?.quality;
 if(quality){const box=el('article',undefined,'record');box.append(el('h2','技术与美术分别审查'),el('p',`技术：${label(quality.technical_outcome||'pending')} · 美术：${label(quality.visual_outcome||'pending')}`),el('p','文件和播放元数据可校验；美术结论由Agent看图报告，不等于独立审美验证或人工验收。','muted'));$('check-list').prepend(box);}
 for(const row of current?.external_steps||[]){if(!row.review?.outcome)continue;const box=el('article',undefined,'record');box.append(el('h2',row.id),el('p',`本次审查：${label(row.review.outcome)} · 历史审查：${row.review_history?.length||0}次`));const details=el('details');details.append(el('summary','对照、播放与复审证据'),el('pre',JSON.stringify({contract:row.quality_contract,review:row.review,history:row.review_history},null,2)));box.append(details);$('check-list').append(box);}
 const review=state.task_review;$('review-summary').textContent=review&&Object.keys(review).length?'任务审查主体与状态见原回执；智能体判断不表示人工批准。':'技术与视觉检查随原始记录显示；未知项不计为满足。';
 $('receipt').textContent=JSON.stringify({route:state.route,job:j,task_review:review,budget:b},null,2);
}
async function refresh(probe=false){
 if(activeRead||switchTimer!==null)return;
 const read=new AbortController(),requested=pinned?selected:null;
 activeRead=read;
 try{
  if(probe&&selected&&state?.project_updated_at){
   const change=await api('api/plugin/project-update?project='+encodeURIComponent(selected),null,read);
   if(activeRead!==read||change.updated_at===state.project_updated_at)return;
  }
  const snapshot=await api('api/plugin/state?compact_prompts=1'+(requested?'&project='+encodeURIComponent(requested):''),null,read);
  if(activeRead!==read)return;
  state=snapshot;selected=state.selected;processConnected=true;connectionFailures=0;nextReadAt=0;
  document.querySelector('main').removeAttribute('aria-busy');workSwarm();error('');
  const signature=JSON.stringify(state);
  if(signature!==lastRender||document.body.classList.contains('opening')&&snapshot.project){render();lastRender=signature;}
  else $('connection').textContent=(state.plugin.enabled?'插件已开启':'插件已关闭')+' · 本机状态已同步';
  await api('api/plugin/presence',{client_id:client,project_id:selected||null});
 }catch(e){
  if(activeRead!==read)return;
  processConnected=false;connectionFailures++;nextReadAt=Date.now()+Math.min(30000,2500*2**Math.min(connectionFailures,4));
  if(!state||document.body.classList.contains('opening')){
   arrival(e.kind==='expired_address'?'工作台地址已失效':'无法打开当前项目',e.message||'请检查本机服务或选择其他项目。',true);
   return;
  }
  window.YingzaoGallery.notice('本机连接中断，正在显示上次读取的作品。');
  stopDrawingReplay('连接中断 · 回放已停止');workSwarm();
  if(document.querySelector('main').hasAttribute('aria-busy'))$('stage').textContent='任务读取失败，正在等待重新连接';
  $('connection').textContent=e.kind==='expired_address'?'页面地址已失效 · 显示上次状态':'本机连接中断 · 显示上次状态';error(e.message);
  if(e.kind==='connection'){const retry=el('button','重新连接');retry.onclick=()=>{nextReadAt=0;refresh();};$('error').append(document.createTextNode(' '),retry);}
 }finally{if(activeRead===read)activeRead=null;}
}
window.addEventListener('yingzao-composition-saved',()=>refresh().catch(e=>error(e.message)));
async function action(fn){if(pending)return;pending=true;try{await fn();await refresh();}catch(e){error(e.message);}finally{pending=false;}}
$('search').oninput=tasks;
$('replay-layout').onclick=startDrawingReplay;
$('layout-state').onchange=()=>{canvasState=$('layout-state').value;canvasViewRender();};
for(const b of document.querySelectorAll('[data-canvas-view]'))b.onclick=()=>{canvasView=b.dataset.canvasView;for(const other of document.querySelectorAll('[data-canvas-view]'))other.setAttribute('aria-pressed',String(b===other));canvasViewRender();};
new ResizeObserver(()=>sizeCanvas()).observe($('canvas-viewport'));
$('focus-canvas').onclick=()=>{const enabled=document.body.classList.toggle('canvas-focus');$('focus-canvas').setAttribute('aria-pressed',String(enabled));$('focus-canvas').querySelector('span').textContent=enabled?'恢复布局':'聚焦画布';sizeCanvas();};
$('copy-task').onclick=()=>action(async()=>{await navigator.clipboard.writeText(selected);$('copy-task').textContent='已复制任务编号';});
for(const button of document.querySelectorAll('[data-tab]'))button.onclick=()=>{for(const b of document.querySelectorAll('[data-tab]'))b.setAttribute('aria-pressed',String(b===button));for(const pane of document.querySelectorAll('.pane'))pane.hidden=pane.id!==button.dataset.tab;};
initAnimationStudio();refresh();
let lastFullPoll=Date.now();
setInterval(()=>{
 if(document.hidden||Date.now()<nextReadAt)return;
 const now=Date.now();
 if(now-lastFullPoll>=2500){lastFullPoll=now;refresh();return;}
 const activeImage=state?.external_process?.some(row=>row.image_timing&&['claimed','running'].includes(row.status));
 if(activeImage||state?.image_preparation)refresh(true);
},625);document.addEventListener('visibilitychange',()=>{if(document.hidden)stopDrawingReplay('页面已隐藏 · 回放已停止');else{nextReadAt=0;refresh();}});
