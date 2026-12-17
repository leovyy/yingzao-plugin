'use strict';

window.YingzaoWorkflowGraph = (() => {
 const titles = {
  host_research:'项目资料与参考',host_design:'设计与工序',host_artifact_preflight:'生图前检查',
  host_image:'模型生图',host_artifact_diagnose:'材质诊断',host_artifact_refine:'局部修整',
  host_review:'画面对照审核',host_export:'规格导出',host_compress:'无损压缩',
  host_animate:'序列帧制作',host_mask:'蒙版与透明边缘',
  canvas_inputs:'本地素材与文字',canvas_compose:'画布合成',canvas_export:'预览与导出',
  task_input:'已登记需求',reference_inputs:'参考观察',workflow_plan:'组合计划',
  history_step:'已记录执行',saved_output:'已保存产物'
 };
 const labels = {
  queued:'等待上游',awaiting_dispatch:'等待生图名额',awaiting_canvas:'等待本地编辑',awaiting_host:'等待执行',awaiting_references:'等待本作品参考观察',claimed:'已领取',running:'正在执行',completed:'已完成',
  awaiting_review:'等待审查',awaiting_diagnosis:'等待材质诊断',preparing:'准备中',
  needs_evidence:'待补证据',needs_reconciliation:'原请求待核对',
  superseded:'历史节点',budget_exhausted:'返工额度已用完',paused:'已暂停',cancelled:'已停止',failed:'失败'
 };
 const outputsByUnit = {
  task_input:['brief','需求'],host_research:['brief','资料回执'],reference_inputs:['reference','参考观察'],
  host_design:['brief','设计方案'],workflow_plan:['brief','作品计划'],host_artifact_preflight:['reference','制作规格'],
  host_image:['image','候选图'],host_artifact_diagnose:['review','诊断证据'],host_artifact_refine:['image','修整图'],
  host_mask:['image','蒙版结果'],host_review:['review','审查结论'],host_export:['file','规格文件'],
  host_compress:['file','无损母版'],host_animate:['motion','序列帧'],canvas_inputs:['reference','图层素材'],
  canvas_compose:['image','合成画布'],canvas_export:['file','导出图像'],saved_output:['file','已存文件'],
 };
 const priority = [
  ['running','正在执行'],['needs_reconciliation','待核对原请求'],['failed','执行失败'],
  ['needs_evidence','待补证据'],['awaiting_review','待审查'],['awaiting_diagnosis','待诊断'],
  ['awaiting_references','待补参考'],['awaiting_dispatch','等待名额'],['claimed','已领取'],
  ['awaiting_host','可执行'],['awaiting_canvas','待编辑'],['preparing','准备中'],['budget_exhausted','返工额度用完'],
 ];
 const $ = id => document.getElementById(id);
 const file = id => new URL('api/file/'+encodeURIComponent(id),new URL('.',location.href)).href;
 function element(tag,text,cls) {
  const node=document.createElement(tag);
  if(text)node.textContent=text;
  if(cls)node.className=cls;
  return node;
 }
 function button(text,click,cls) {
  const node=element('button',text,cls);
  node.type='button';
  node.onclick=click;
  return node;
 }
 function svg(tag,attributes) {
  const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(const [key,value] of Object.entries(attributes))node.setAttribute(key,value);
  return node;
 }

 let state,viewRun,project,viewId,selectedWork,selectedNode,signature='',resetScroll=true,movingNode=null,pendingSnapshot=null;
 let inspectorSignature='', pendingFocus=null, frame=null;
 function projectOverview(snapshot) {
  if(!snapshot?.project)return null;
  const task=snapshot.project, preparation=snapshot.image_preparation;
  const id='task', nodes=[], states={};
  const name=task.title&&!/^\d+$/.test(task.title)?task.title:(task.requirement||task.title);
  const add=(key,unit,status,fields={})=>{
   const previous=nodes.at(-1);
   nodes.push({id:key,unit,deliverable_id:id,depends_on:previous?[previous.id]:[]});
   states[key]={status,...fields};
  };
  add('input','task_input','completed',{detail:task.requirement||task.inputs?.requirement});
  if(preparation){
   add('research','host_research',preparation.search_at?'completed':'preparing',
       {detail:preparation.search_at?'已登记实际联网资料。':'等待 Agent 记录实际来源。'});
   add('references','reference_inputs',preparation.pending_references?'awaiting_references':preparation.design_at?'completed':'preparing',
       {detail:'已登记 '+preparation.reference_count+' 份，待绑定 '+preparation.pending_references+' 份。',
        references:preparation.references});
   nodes.at(-1).depends_on=['input'];
   add('design','host_design',preparation.design_at?'completed':'queued',
       {detail:preparation.design_at?'已保存设计取舍。':'等待参考和设计取舍回执。'});
   nodes.at(-1).depends_on=['research','references'];
   add('plan','workflow_plan','queued',{detail:'组合计划保存后，按每件作品显示真实节点和依赖。'});
  }else{
   const history=snapshot.external_process||[];
   for(const [index,row] of history.entries()){
    const name=row.prompt_prepared||row.host_image?'模型生图':'外部工序';
    add('history-'+index,'history_step',row.status==='returned'?'completed':row.status,
        {label:name,source_step:row.id,detail:row.events?.at(-1)?.event?.message});
    // Historical records are chronological observations. No dependencies were recorded.
    nodes.at(-1).depends_on=['input'];
   }
   const artifacts=(snapshot.images?.filter(row=>!/\/attachment\//.test(row.id)).length||0)
    +(snapshot.models?.filter(row=>row.preview_file||row.glb_file).length||0);
   if(artifacts){
    add('output','saved_output','completed',{detail:'已登记 '+artifacts+' 件产物。'});
    nodes.at(-1).depends_on=[];
   }
   if(nodes.length===1)add('plan','workflow_plan','queued',
       {detail:snapshot.production_status?.detail||'等待当前任务登记执行工序。'});
  }
  const layers=[['input']];
  for(const node of nodes.slice(1)){
   if(node.depends_on[0]==='input'){
    (layers[1]??=[]).push(node.id);
   }else layers.push([node.id]);
  }
  return {presentation_only:true,status:preparation?'preparing':snapshot.production_status?.status,
          plan:{sha256:'project-overview',deliverables:[{id,name}],nodes,layers},
          nodes:states,next_actions:[],selected_deliveries:{}};
 }
 function loadLayout(item) {
  try{
   return JSON.parse(localStorage.getItem('yingzao-node-layout:'+project+':'+item.id)||'{}')||{};
  }catch{
   return {};
  }
 }
 function saveLayout(item,layout) {
  try{
   localStorage.setItem('yingzao-node-layout:'+project+':'+item.id,JSON.stringify(layout));
  }catch{}
 }
 const canvasURL=(item,sha)=>new URL('api/plugin/manual-canvas/'+state.project.id+'/'+item.id+'/export/'+sha,new URL('.',location.href)).href;
 const statusFor=(step,external)=>{
  if(['superseded','paused','cancelled','budget_exhausted'].includes(step.status))return step.status;
  const dispatch=external?.configured_dispatch?.status;
  if(dispatch==='queued')return 'awaiting_dispatch';
  if(dispatch==='needs_reconciliation')return dispatch;
  return ['claimed','running','needs_reconciliation','failed'].includes(external?.status)?external.status:step.status;
 };
 function nodeStatus(node,external){
  const step=viewRun.nodes[node.id];
  const status=statusFor(step,external);
  if(viewRun.status==='paused'&&status!=='completed'&&status!=='superseded')return 'paused';
  if(status==='awaiting_host'&&node.depends_on.some(id=>viewRun.nodes[id]?.status==='awaiting_diagnosis'))return 'queued';
  return status;
 }
 const nodeTitle=(node,step=viewRun.nodes[node.id])=>
  step.label||(node.unit==='host_review'&&node.depends_on.some(id=>viewRun.plan.nodes.find(parent=>parent.id===id)?.unit==='host_compress')
    ?'最终交付审查':titles[node.unit]||node.unit);
 const portFor=node=>outputsByUnit[node.unit]||['file','工序回执'];
 const usesUpstreamPreview=node=>['host_artifact_diagnose','host_review'].includes(node.unit);
 const canvas=()=>$('workflow-graph-canvas');
 function moveToNode(node, {inspect=true}={}) {
  if(selectedWork!==node.deliverable_id){
   pendingFocus={id:node.id,inspect};
   openWork(node.deliverable_id);
   return;
  }
  const card=canvas().querySelector('[data-node-id="'+CSS.escape(node.id)+'"]');
  if(!card)return;
  const viewport=$('workflow-graph-viewport'), bounds=viewport.getBoundingClientRect(), target=card.getBoundingClientRect();
  viewport.scrollBy(target.left-bounds.left-(bounds.width-target.width)/2,target.top-bounds.top-(bounds.height-target.height)/2);
  card.focus({preventScroll:true});
  if(inspect)card.click();
 }
 const records=()=>new Map((state.external_process||[]).map(row=>[row.id,row]));
 const outputs=()=> (state.models||[]).filter(row=>row.kind==='external_preview'&&row.preview_file&&!row.error);
 const previewFor=item=>{
  const files=outputs().filter(row=>row.deliverable_id===item.id);
  const selected=viewRun.selected_deliveries?.[item.id]?.candidate_id;
  return files.find(row=>row.candidate_id===selected)||files.sort((a,b)=>(b.returned_at||0)-(a.returned_at||0))[0];
 };
 function preview(row,name) {
  const img=element('img');
  img.alt=name;img.src=file(row.preview_file);img.loading='lazy';img.draggable=false;
  return img;
 }
 function details(title,content) {
  const node=element('details');
  node.append(element('summary',title),content);
  return node;
 }
 function openWork(work) {
  selectedWork=work;clearSelection();signature='';resetScroll=true;render(state);
 }
 function setDetail(visible) {
  $('workflow-node-detail').hidden=!visible;
  $('workflow-panel').classList.toggle('show-workflow-detail',visible);
 }
 function selectNode(node,item,external,artifact) {
  selectedNode=node.id;
  const ancestors=new Set(), descendants=new Set();
  const edges=[...canvas().querySelectorAll('.workflow-edges path[data-from]')];
  function trace(origin, destination, seen) {
   const pending=[node.id];
   while(pending.length){
    const id=pending.pop();
    for(const edge of edges){
     const other=edge.dataset[destination];
     if(edge.dataset[origin]!==id||seen.has(other))continue;
     seen.add(other);pending.push(other);
    }
   }
  }
  trace('to','from',ancestors);trace('from','to',descendants);
  for(const card of canvas().querySelectorAll('[data-node-id]')){
   const id=card.dataset.nodeId;
   card.setAttribute('aria-pressed',String(id===node.id));
   card.classList.toggle('workflow-neighbor',ancestors.has(id)||descendants.has(id));
  }
  for(const edge of edges){
   const {from,to}=edge.dataset;
   edge.classList.toggle('workflow-link-selected',
    (ancestors.has(from)&&(ancestors.has(to)||to===node.id))||
    (descendants.has(to)&&(descendants.has(from)||from===node.id)));
  }
  canvas().classList.add('workflow-tracing');
  detail(node,item,external,artifact);
  setDetail(true);
 }
 function clearSelection() {
  selectedNode=null;
  inspectorSignature='';
  canvas().classList.remove('workflow-tracing');
  canvas().querySelector('[aria-pressed=true][data-node-id]')?.setAttribute('aria-pressed','false');
  setDetail(false);
 }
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
 function detail(node,item,external,artifact) {
  const output=$('workflow-node-detail');
  const step=viewRun.nodes[node.id];
  const prompt=(state.visual_prompts||[]).find(row=>row.step_id===step.source_step);
  const title=nodeTitle(node,step);
  const includeHistory=$('workflow-show-history').checked;
  const nextSignature=JSON.stringify([project,node.id,viewRun.status,step,external,artifact?.preview_file,
   prompt?.status,prompt?.prompt_sha256,includeHistory,node.depends_on.map(id=>viewRun.nodes[id]?.status)]);
  if(inspectorSignature===nextSignature)return;
  inspectorSignature=nextSignature;
  const previous=output.dataset.node===node.id?output.scrollTop:0;
  const sameNode=output.dataset.node===node.id;
  output.dataset.node=node.id;
  const expanded=new Set(sameNode?[...output.querySelectorAll('details[open]>summary')].map(row=>row.textContent):[]);
  output.replaceChildren();
  const heading=element('header');
  const close=button('关闭',()=>{clearSelection();canvas().querySelector('[data-node-id="'+CSS.escape(node.id)+'"]')?.focus();},'workflow-inspector-close');
  heading.append(element('strong',title),close);
  output.append(heading,element('div',item.name+' · '+(labels[nodeStatus(node,external)]||step.status),'workflow-inspector-meta'));
  if(step.detail)output.append(element('p',step.detail,'workflow-inspector-section'));
  if(step.references?.length){
   const list=element('ul');
   for(const ref of step.references)list.append(element('li',ref.purpose+' · '+(ref.bound_at?'已绑定':'待观察')));
   output.append(list);
  }
  const available=viewRun.plan.nodes.filter(row=>includeHistory||viewRun.nodes[row.id].status!=='superseded');
  const byId=new Map(available.map(row=>[row.id,row])), nodeRecords=records();
  const inputs=node.depends_on.map(id=>byId.get(id)).filter(Boolean);
  const downstream=available.filter(row=>row.depends_on.includes(node.id));
  const ports=element('section',null,'workflow-inspector-section workflow-inspector-io');
  const connected=(heading,rows)=>{
   const section=element('div');
   section.append(element('strong',heading));
   for(const other of rows){
    const [type,port]=portFor(other);
    const link=button('',()=>moveToNode(other),'workflow-inspector-link');
    link.dataset.type=type;
    const status=nodeStatus(other,nodeRecords.get(viewRun.nodes[other.id].source_step));
    link.append(element('span',nodeTitle(other)),element('small',labels[status]||status));
    link.title=port;
    section.append(link);
   }
   return section;
  };
  const [type,port]=portFor(node);
  if(inputs.length)ports.append(connected('上游输入',inputs));
  const published=element('div');
  published.append(element('strong','输出'),element('span',port,'workflow-type'));
  published.lastChild.dataset.type=type;
  ports.append(published);
  if(downstream.length)ports.append(connected('下游使用',downstream));
  if(node.unit.startsWith('canvas_'))ports.append(button('打开图层编辑器',()=>window.YingzaoManualCanvas.open(state,item,previewFor(item))));
  output.append(ports);
  showNodeEvidence(output,step,external,artifact,item,node);
  if(prompt) {
   const content=element('section',null,'workflow-inspector-section');
   const disclosure=details('送模提示词与参数',content);
   disclosure.addEventListener('toggle',()=>{
    if(!disclosure.open||content.dataset.requested)return;
    content.dataset.requested='true';
    content.textContent='正在读取提示词';
    loadPrompt(state.project.id,prompt).then(record=>{
     if(content.isConnected)renderPrompt(content,record,external);
    }).catch(error=>{content.textContent=error.message;});
   });
   output.append(disclosure);
  }
  for(const entry of output.querySelectorAll('details')){
   if(expanded.has(entry.querySelector('summary').textContent))entry.open=true;
  }
  output.scrollTop=previous;
 }
 function renderPrompt(output,prompt,external){
   output.replaceChildren();
   const sent=prompt.status==='tool_input_reported'||external?.events?.some(event=>event.event?.phase==='executing');
   const text=prompt.tool_arguments?.prompt??prompt.prompt;
   const block=element('section',null,'workflow-inspector-section');
   const menu=element('div',null,'workflow-inspector-row');
   const copy=button('复制',async()=>{
    try { await navigator.clipboard.writeText(text);copy.textContent='已复制'; }
    catch { copy.textContent='请选中文本复制'; }
   });
   menu.append(element('strong',sent?'送模提示词':'已准备的送模提示词'),copy);
   block.append(menu,element('pre',text,'workflow-prompt'));
   const {prompt:ignored,referenced_image_paths:paths,...parameters}=prompt.tool_arguments||{};
   const meta={工具:prompt.target_tool,...parameters};
   if(external?.model)meta.模型=external.model;
   if(prompt.request_id||external?.request_id)meta.请求编号=prompt.request_id||external.request_id;
   if(prompt.prompt_sha256)meta['SHA-256']=prompt.prompt_sha256;
   block.append(details('实际参数与回执',element('pre',JSON.stringify(meta,null,2))));
   for(const [index,ref] of (prompt.references||[]).entries()){
    const role={style:'风格',identity:'身份',layout:'布局',reference:'参考',target:'编辑底图',edit_target:'编辑底图'}[ref.role]||ref.role;
    const label='图 '+(index+1)+' · '+role;
    if(ref.preview_file){
     const image=element('img');image.src=file(ref.preview_file);image.alt=label;image.loading='lazy';
     block.append(details(label,image));
    }else{
     block.append(element('p',label));
    }
   }
   output.append(block);
 }
 function showNodeEvidence(output,step,external,artifact,item,node){
  const diagnosis=step.artifact_diagnosis;
  if(diagnosis?.observations?.length){
   const section=element('section',null,'workflow-inspector-section');
   section.append(element('strong','材质诊断'));
   for(const observation of diagnosis.observations){
    const copy=element('div');
    copy.append(element('p',observation.change),element('p',observation.preserve));
    section.append(details(observation.finding,copy));
   }
   output.append(section);
  }
  if(artifact?.preview_file){
   const previewScope=usesUpstreamPreview(node)?'上游候选图':'本节点候选图';
   const link=element('a');
   link.href=file(artifact.master_file||artifact.preview_file);link.target='_blank';link.rel='noopener';
   link.append(preview(artifact,item.name+' · '+previewScope));
   const figure=element('figure',null,'workflow-inspector-preview');
   figure.append(link,element('figcaption',previewScope));
   output.append(figure);
   if(artifact.source_step_id&&!item.sequence)output.append(button('用此候选合成',()=>{
    window.YingzaoManualCanvas.open(state,item,artifact);
   },'workflow-action'));
  }
  const dispatch=external?.configured_dispatch;
  if(dispatch){
   const timing={请求:dispatch.request_id};
   if(dispatch.queued_at)timing.排队=new Date(dispatch.queued_at*1000).toLocaleTimeString();
   if(dispatch.started_at)timing.开始=new Date(dispatch.started_at*1000).toLocaleTimeString();
   if(dispatch.finished_at)timing.完成=new Date(dispatch.finished_at*1000).toLocaleTimeString();
   if(dispatch.started_at&&dispatch.queued_at)timing.等待秒数=Math.max(0,dispatch.started_at-dispatch.queued_at).toFixed(2);
   output.append(details('配置 API 派发记录',element('pre',JSON.stringify(timing,null,2))));
  }
  const timing=usesUpstreamPreview(node)?null:external?.image_timing;
  if(timing){
   const measures=[
    ['提示词绑定到入队',timing.prompt_at,timing.queued_at],
    ['等待派发名额',timing.queued_at,timing.dispatched_at],
    ['工具执行与回传',timing.dispatched_at,timing.provider_returned_at||timing.host_tool_returned_at],
    ['工具返回到归档',timing.provider_returned_at||timing.host_tool_returned_at,timing.archived_at],
    ['归档到工作台显示',timing.archived_at,timing.browser_visible_at],
    ['归档到审查回执',timing.archived_at,timing.reviewed_at],
   ].filter(([,start,end])=>Number.isFinite(start)&&Number.isFinite(end)&&end>=start);
   if(measures.length){
    const list=element('dl',null,'workflow-node-timing');
    for(const [name,start,end]of measures)list.append(element('dt',name),element('dd',(end-start).toFixed(2)+' 秒'));
    output.append(details('各阶段耗时',list));
   }
  }
  const failure=external?.failure?.message||external?.failure?.error||dispatch?.error;
  if(failure||step.repair_feedback)output.append(element('p',failure||step.repair_feedback,'workflow-inspector-message'));
  if(external?.review?.outcome){
   const verdict={satisfied:'通过',not_satisfied:'未通过',uncertain:'待补证据'}[external.review.outcome];
   if(verdict)output.append(element('p','画面对照审查 · '+verdict,'workflow-inspector-section'));
  }
  const events=external?.events||[];
  if(events.length){
   const list=element('ol',null,'workflow-node-events');
   for(const entry of events.slice(-8)){
    const event=entry.event||{};
    const caption={waiting:'等待执行',executing:'开始执行',preview_saved:'已保存候选',saving:'正在保存',
     internal_review:'自审',paused:'暂停',failed:'执行失败'}[event.phase]||event.phase;
    const row=element('li');
    const at=event.observed_at||entry.received_at;
    if(at)row.append(element('time',new Date(at*1000).toLocaleTimeString()));
    row.append(element('span',event.message||event.detail||caption));
    list.append(row);
   }
   output.append(details('节点时间线',list));
  }
  output.append(details('依赖与执行记录',element('pre',JSON.stringify({
   节点:node.id,输入:node.depends_on,状态:step.status,事件:external?.events,审查:external?.review
  },null,2))));
 }

 function render(snapshot) {
  if(movingNode){
   pendingSnapshot=snapshot;
   return;
  }
  state=snapshot;
  const panel=$('workflow-panel');
  const run=viewRun=state?.workflow?.plan?.deliverables?.length?state.workflow:projectOverview(state);
  const enabled=Boolean(run);
  if(project!==state?.project?.id){
   document.body.classList.remove('workflow-show-output','workflow-tasks-open','workflow-extra-open');
   $('workflow-close-output').hidden=true;
   for(const id of ['workflow-task-picker','workflow-extra-picker'])$(id).setAttribute('aria-expanded','false');
  }
  panel.hidden=!enabled;
  document.body.classList.toggle('workflow-primary',enabled);
  if(!enabled){
   project=null;signature='';setDetail(false);toggleNavigator(false);
   return;
  }
  const currentView=run.id||run.plan.sha256;
  if(project!==state.project.id||viewId!==currentView) {
   project=state.project.id;
   viewId=currentView;
   selectedWork=run.plan.deliverables.length===1?run.plan.deliverables[0].id:null;
   clearSelection();resetScroll=true;
   $('workflow-search').value='';
  }
  const item=run.plan.deliverables.find(row=>row.id===selectedWork);
  if(!item)selectedWork=null;
  $('workflow-back').hidden=!item||run.presentation_only;
  $('workflow-breadcrumb').textContent=item?item.name:state.project.title;
  $('workflow-graph-status').textContent=run.presentation_only?(state.image_preparation?.label||state.production_status?.label||'查看任务记录'):
   run.status==='paused'?'已暂停':run.production_completed?'已生成交付版本':run.status==='local_exported'?'本地 PNG 已导出':
   run.status==='awaiting_canvas'?'等待本地画布操作':run.next_actions.length+' 个节点待处理';
  $('workflow-dock-status').textContent=run.presentation_only?'任务准备与记录':run.plan.deliverables.length+' 件作品';
  const viewport=$('workflow-graph-viewport');
  const nodeSignature=JSON.stringify([project,currentView,run.status,run.plan.sha256,run.nodes,state.external_process,state.canvas_versions,state.image_partials,
   outputs().map(row=>row.candidate_id),state.visual_prompts?.map(row=>[row.step_id,row.status,row.prompt_sha256]),
   selectedWork,$('workflow-show-history').checked,$('workflow-zoom').value,viewport.clientWidth,viewport.clientHeight]);
  if(nodeSignature===signature)return;
  signature=nodeSignature;
  const canvas=$('workflow-graph-canvas');
  const scroll=[viewport.scrollLeft,viewport.scrollTop];
  canvas.replaceChildren();
  const size=$('workflow-graph-sizing');
  if(item) drawWork(canvas,item,run);
  else drawOverview(canvas,run);
  const width=canvas.offsetWidth,height=canvas.offsetHeight;
  const setting=$('workflow-zoom').value;
  const scale=setting==='fit'?Math.min(1,viewport.clientWidth/Math.max(width,1),
    viewport.clientHeight/Math.max(height,1)):Number(setting);
  canvas.style.transform=scale===1?'':'scale('+scale+')';
  size.style.width=width*scale+'px';size.style.height=height*scale+'px';
  size.style.marginInline=setting==='fit'?'auto':'0';
  viewport.scrollLeft=resetScroll?0:scroll[0];viewport.scrollTop=resetScroll?0:scroll[1];resetScroll=false;
  if(!$('workflow-navigator').hidden)renderNavigator();
  $('workflow-minimap').hidden=!item;
  if(item)scheduleMinimap();
  if(pendingFocus){
   const next=pendingFocus;
   pendingFocus=null;
   const target=run.plan.nodes.find(node=>node.id===next.id);
   if(target)moveToNode(target,next);
  }
 }
 function drawOverview(canvas,run) {
  setDetail(false);
  canvas.className='workflow-overview-board';
  canvas.style.width=Math.max(340,$('workflow-graph-viewport').clientWidth)+'px';
  canvas.style.height='auto';
  const source=element('section',null,'workflow-overview-source');
  source.append(element('strong','任务输入'),element('span',run.plan.deliverables.length+' 件作品'));
  canvas.append(source);
  const grid=element('div',null,'workflow-overview-grid');
  const stepRecords=records();
  for(const item of run.plan.deliverables) {
   const artifact=previewFor(item);
   const active=run.plan.nodes.filter(node=>node.deliverable_id===item.id&&run.nodes[node.id]?.status!=='superseded');
   const progress=active.filter(node=>run.nodes[node.id]?.status==='completed').length;
   const work=button('',()=>openWork(item.id),'workflow-subgraph');
   work.setAttribute('aria-label','进入 '+item.name);
   const title=element('span',null,'workflow-subgraph-title');
   title.append(element('strong',item.name),element('span','打开子图 ›'));
   work.append(title);
   const local=state.canvas_versions?.[item.id];
   if(local){
    const image=element('img');image.src=canvasURL(item,local.sha256);image.alt=item.name+' · 本地合成';
    image.loading='lazy';image.draggable=false;work.append(image);
   }else if(artifact)work.append(preview(artifact,item.name));
   else work.append(element('span','等待候选图','workflow-subgraph-empty'));
   const stages=element('span',null,'workflow-subgraph-stages');
   const grouped=[
    ['准备',['host_research','host_design','host_artifact_preflight','canvas_inputs']],
    ['制作',['host_image','host_artifact_diagnose','host_artifact_refine','host_mask','host_animate','canvas_compose']],
    ['审查与导出',['host_review','host_export','host_compress','canvas_export']],
   ];
   for(const [name,units] of grouped){
    const entries=active.filter(node=>units.includes(node.unit));
    if(!entries.length)continue;
    const checks=entries.map(node=>nodeStatus(node,stepRecords.get(run.nodes[node.id].source_step)));
    const stage=element('span',name);
    stage.dataset.status=checks.every(status=>status==='completed')?'completed':
     checks.find(status=>['failed','awaiting_references','awaiting_diagnosis','needs_reconciliation','needs_evidence','awaiting_review','running'].includes(status))||'queued';
    stage.title=labels[stage.dataset.status]||stage.dataset.status;
    stages.append(stage);
   }
   work.append(stages);
   work.append(element('small',progress+' / '+active.length+' 个节点完成'));
   grid.append(work);
  }
  canvas.append(grid);
 }
 function drawWork(canvas,item,run) {
  canvas.className='workflow-work-board';
  const record=records(),art=outputs(),history=$('workflow-show-history').checked;
  const nodes=run.plan.nodes.filter(node=>node.deliverable_id===item.id&&(history||run.nodes[node.id]?.status!=='superseded'));
  const ids=new Set(nodes.map(node=>node.id));
  const depth=new Map(),byId=new Map(nodes.map(node=>[node.id,node]));
  for(const layer of run.plan.layers||[])for(const id of layer) {
   const node=byId.get(id);
   if(node)depth.set(id,Math.max(0,...node.depends_on.filter(dep=>ids.has(dep)).map(dep=>(depth.get(dep)||0)+1)));
  }
  const columns=new Map(),positions=new Map();
  const layout=loadLayout(item);
  const w=228,h=178,dx=268,dy=208;
  const viewport=$('workflow-graph-viewport'),viewportWidth=viewport.clientWidth;
  let capacity=Math.max(2,Math.min(6,Math.floor((viewportWidth-48)/dx)));
  if($('workflow-zoom').value==='fit'&&!Object.keys(layout).length){
   const levels=new Map();
   for(const layer of depth.values())levels.set(layer,(levels.get(layer)||0)+1);
   const total=Math.max(1,...levels.keys())+1;
   let best=0;
   for(let columns=2;columns<=Math.min(12,total);columns++){
    const rowsByBand=new Map();
    for(const [level,count] of levels){
     const band=Math.floor(level/columns);
     rowsByBand.set(band,Math.max(rowsByBand.get(band)||1,count));
    }
    const expectedHeight=82+[...rowsByBand.values()].reduce((height,rows)=>height+rows*dy+42,0);
    const expectedWidth=48+(columns-1)*dx+w;
    const scale=Math.min(1,viewportWidth/expectedWidth,viewport.clientHeight/expectedHeight);
    if(scale>best){best=scale;capacity=columns;}
   }
  }
  const bands=new Map();
  for(const node of nodes){
   const column=depth.get(node.id)||0, band=Math.floor(column/capacity);
   const lane=columns.get(column)||0;
   columns.set(column,lane+1);
   bands.set(band,Math.max(bands.get(band)||1,lane+1));
  }
  columns.clear();
  const top=new Map();
  let nextTop=82;
  for(const [band,rows] of [...bands].sort(([a],[b])=>a-b)){top.set(band,nextTop);nextTop+=rows*dy+42;}
  for(const node of nodes){
   const column=depth.get(node.id)||0, row=columns.get(column)||0;
   const saved=layout[node.id];
   const band=Math.floor(column/capacity), slot=column%capacity;
   const fromLeft=band%2===0?slot:capacity-1-slot;
   positions.set(node.id,Number.isFinite(saved?.x)&&Number.isFinite(saved?.y)
    ? saved : {x:24+dx*fromLeft,y:top.get(band)+dy*row});
   columns.set(column,row+1);
  }
  const current=previewFor(item);
  const width=Math.max(320, ...Array.from(positions.values(),point=>point.x+w+24));
  const height=Math.max(310,nextTop,...Array.from(positions.values(),point=>point.y+h+42));
  canvas.style.width=width+'px';canvas.style.height=height+'px';
  const edges=svg('svg',{width,height,class:'workflow-edges','aria-hidden':true});
  const links=[];
  function addLink(dep,node,type){
   const from=run.nodes[dep];
   const path=svg('path',{fill:'none','data-from':dep,'data-to':node,'data-type':type,
    'data-ready':String(from.status==='completed'),'stroke-width':2});
   const start=svg('circle',{r:4,'data-type':type,class:'workflow-edge-port'});
   const end=svg('circle',{r:4,'data-type':type,class:'workflow-edge-port'});
   links.push({dep,node,path,start,end});edges.append(path,start,end);
  }
  for(const node of nodes)for(const dep of node.depends_on){
   if(ids.has(dep))addLink(dep,node.id,portFor(byId.get(dep))[0]);
  }
  const input=nodes.find(node=>node.unit==='canvas_inputs');
  if(input)for(const candidate of run.nodes[input.id].candidate_steps||[]){
   const owner=record.get(candidate)?.target_profile?.workflow_binding?.node_id;
   const source=nodes.find(node=>node.id===owner)||nodes.find(node=>run.nodes[node.id].source_step===candidate);
   if(!source)continue;
   addLink(source.id,input.id,'image');
  }
  function drawLink(link){
   const from=positions.get(link.dep),to=positions.get(link.node);
   const movePorts=(x,y,end,ey)=>{
    link.start.setAttribute('cx',x);link.start.setAttribute('cy',y);
    link.end.setAttribute('cx',end);link.end.setAttribute('cy',ey);
   };
   if(Math.abs(to.x-from.x)<8&&to.y>from.y){
    const x=from.x+w/2,y=from.y+h,ey=to.y,mid=(y+ey)/2;
    link.path.setAttribute('d','M '+x+' '+y+' C '+x+' '+mid+', '+x+' '+mid+', '+x+' '+ey);
    movePorts(x,y,x,ey);
    return;
   }
   const forward=to.x>from.x?1:-1;
   const x=from.x+(forward>0?w:0),y=from.y+h/2,end=to.x+(forward>0?0:w),ey=to.y+h/2;
   const lead=Math.max(15,Math.min(90,Math.abs(end-x)*.4))*forward;
   link.path.setAttribute('d','M '+x+' '+y+' C '+(x+lead)+' '+y+', '+(end-lead)+' '+ey+', '+end+' '+ey);
   movePorts(x,y,end,ey);
  }
  links.forEach(drawLink);
  canvas.append(edges);
  const bar=element('div',null,'workflow-work-tools');
  if(Object.keys(layout).length)bar.append(button('重置节点位置',()=>{
   saveLayout(item,{});signature='';render(state);
  },'workflow-action'));
  if(current)bar.append(button('查看原图',()=>window.YingzaoCompositionCanvas.openStep(current.source_step_id),'workflow-action'));
  canvas.append(bar);
  if(current&&!item.sequence&&!nodes.some(node=>node.unit==='canvas_compose'))
   bar.append(button('图层编辑',()=>window.YingzaoManualCanvas.open(state,item,current),'workflow-action'));
  const heading=element('span',run.presentation_only?'准备与记录':'制作流程','workflow-band-title');
  heading.style.top='57px';canvas.append(heading);
  let selected;
  for(const node of nodes) {
   const step=run.nodes[node.id],external=record.get(step.source_step);
   const artifact=art.find(row=>row.source_step_id===step.source_step);
   const status=nodeStatus(node,external);
   const isCanvas=node.unit.startsWith('canvas_');
   const chosen=button('',event=>{
    if(event?.target.closest('.workflow-drag-handle'))return;
    selectNode(node,item,external,artifact);
   },'workflow-node');
   chosen.dataset.nodeId=node.id;chosen.dataset.status=status;
   chosen.dataset.depth=String(depth.get(node.id)||0);
   const [type,port]=portFor(node);
   chosen.dataset.type=type;
   chosen.setAttribute('aria-pressed',String(selectedNode===node.id));
   chosen.style.left=positions.get(node.id).x+'px';chosen.style.top=positions.get(node.id).y+'px';
   chosen.style.width=w+'px';chosen.style.height=h+'px';
   const handle=element('span','⠿','workflow-drag-handle');
   handle.title='拖动节点位置';handle.setAttribute('aria-hidden','true');
   handle.onpointerdown=event=>{
    if(event.button!==0)return;
    const start=positions.get(node.id);
    const scale=canvas.getBoundingClientRect().width/canvas.offsetWidth||1;
    movingNode={left:start.x,top:start.y,x:event.clientX,y:event.clientY,scale};
    handle.setPointerCapture(event.pointerId);
    event.preventDefault();
   };
   handle.onpointermove=event=>{
    if(!movingNode)return;
    const origin=movingNode;
    const x=Math.max(6,Math.min(width-w,origin.left+Math.round((event.clientX-origin.x)/origin.scale)));
    const y=Math.max(70,Math.min(height-h,origin.top+Math.round((event.clientY-origin.y)/origin.scale)));
    positions.set(node.id,{x,y});chosen.style.left=x+'px';chosen.style.top=y+'px';
    links.filter(link=>link.dep===node.id||link.node===node.id).forEach(drawLink);
   };
   handle.onlostpointercapture=()=>{
    if(!movingNode)return;
    const next=positions.get(node.id);
    if(next.x!==movingNode.left||next.y!==movingNode.top){
     layout[node.id]=next;saveLayout(item,layout);signature='';
    }
    movingNode=null;
    const snapshot=pendingSnapshot||state;
    pendingSnapshot=null;render(snapshot);
   };
   chosen.append(handle);
   const prompt=(state.visual_prompts||[]).find(row=>row.step_id===step.source_step);
   chosen.append(element('strong',nodeTitle(node,step)),element('small',labels[status]||status,'workflow-node-state'));
   const ports=element('span',null,'workflow-node-io');
   for(const inputType of new Set(node.depends_on.filter(id=>byId.has(id)).map(id=>portFor(byId.get(id))[0]))){
    const label={brief:'方案',reference:'参考',image:'图像',review:'审查',file:'文件',motion:'帧序列'}[inputType];
    const inputPort=element('span',label,'workflow-type');
    inputPort.dataset.type=inputType;
    ports.append(inputPort);
   }
   const outputPort=element('span',port,'workflow-type workflow-node-output');
   outputPort.dataset.type=type;
   ports.append(outputPort);
   chosen.append(ports);
   const partial=(state.image_partials||[]).find(row=>row.step_id===step.source_step);
   const timing=external?.image_timing;
   if(step.detail)chosen.append(element('span',step.detail,'workflow-node-hint'));
   else if(step.reference_ids?.length)chosen.append(element('span',step.reference_ids.length+' 份参考待观察','workflow-node-hint'));
   else if(artifact&&usesUpstreamPreview(node))
    chosen.append(element('span','使用上游候选图','workflow-node-hint'));
   else if(timing?.archived_at&&timing?.dispatched_at)
    chosen.append(element('span',((timing.archived_at-timing.dispatched_at).toFixed(1))+' 秒 · 已归档','workflow-node-hint'));
   else if(node.unit==='host_artifact_preflight'&&item.canvas)
    chosen.append(element('span',item.canvas.join(' × ')+' px','workflow-node-hint'));
   if(partial&&!artifact){
    const image=element('img');image.src=file(partial.file_id);image.alt=item.name+' · 生成中';
    chosen.append(image);chosen.append(element('span','过程预览','workflow-node-hint'));
   }
   if(prompt&&!artifact&&!partial)chosen.append(element('span',prompt.status==='tool_input_reported'?'查看送模回执':'查看提示词','workflow-node-hint'));
   if(isCanvas){
    const version=state.canvas_versions?.[item.id];
    if(node.unit==='canvas_export'&&version){
     const image=element('img');image.src=canvasURL(item,version.sha256);
     image.alt=item.name+' · 第 '+version.revision+' 版 PNG';image.draggable=false;chosen.append(image);
    }else{
     chosen.append(element('span',step.revision?'草稿第 '+step.revision+' 版':'打开图层编辑器','workflow-node-hint'));
    }
   }else if(artifact){
    const upstream=usesUpstreamPreview(node);
    const image=preview(artifact,item.name+(upstream?' · 上游候选图':' · 节点产物'));
    window.YingzaoObserveImage?.(image,state.selected,artifact.image_timing?artifact.candidate_id:null);
    chosen.append(image);
   }
   canvas.append(chosen);
   if(selectedNode===node.id)selected={node,external,artifact};
  }
  if(selected)selectNode(selected.node,item,selected.external,selected.artifact);
  else clearSelection();
 }
 function listNodes() {
  if(!viewRun)return [];
  const record=records(), works=new Map(viewRun.plan.deliverables.map(item=>[item.id,item.name]));
  return viewRun.plan.nodes.map(node=>{
   const step=viewRun.nodes[node.id];
   return {node,title:nodeTitle(node,step),work:works.get(node.deliverable_id),
    status:nodeStatus(node,record.get(step.source_step))};
  }).filter(row=>row.status!=='superseded'||$('workflow-show-history').checked);
 }
 function renderNavigator() {
  const result=$('workflow-nav-results');
  const query=$('workflow-search').value.trim().toLowerCase();
  const rows=listNodes().filter(row=>!query||[row.title,row.work,row.node.id,labels[row.status]].some(value=>value?.toLowerCase().includes(query)));
  const groups=new Map();
  const order=new Map(priority);
  for(const row of rows){
   const group=order.get(row.status)||({completed:'已完成',paused:'已暂停',queued:'等待上游',superseded:'返工历史'}[row.status]||'其他节点');
   if(!groups.has(group))groups.set(group,[]);
   groups.get(group).push(row);
  }
  const focused=document.activeElement?.dataset?.navNode;
  const scroll=result.scrollTop;
  result.replaceChildren();
  for(const name of [...order.values(),'已暂停','等待上游','其他节点','已完成','返工历史']){
   const group=groups.get(name);
   if(!group)continue;
   const section=element('section');
   section.append(element('h3',name+' · '+group.length));
   for(const row of group){
    const link=button('',()=>{
     if(matchMedia('(max-width: 780px)').matches)toggleNavigator(false);
     moveToNode(row.node);
    });
    link.dataset.navNode=row.node.id;
    link.dataset.status=row.status;
    link.append(element('strong',row.title),element('small',row.work));
    section.append(link);
   }
   result.append(section);
  }
  if(!rows.length)result.append(element('p',query?'没有匹配的节点':'暂无节点'));
  result.scrollTop=scroll;
  if(focused)result.querySelector('[data-nav-node="'+CSS.escape(focused)+'"]')?.focus({preventScroll:true});
 }
 function toggleNavigator(open) {
  $('workflow-navigator').hidden=!open;
  $('workflow-nav-toggle').setAttribute('aria-expanded',String(open));
  if(open)renderNavigator();
 }
 function scheduleMinimap() {
  if(frame!==null)return;
  frame=requestAnimationFrame(()=>{
   frame=null;
   const map=$('workflow-minimap'), viewport=$('workflow-graph-viewport');
   const width=map.clientWidth,height=map.clientHeight,sizing=$('workflow-graph-sizing');
   if(map.hidden||!width||!height||!sizing.offsetWidth)return;
   const bounds=sizing.getBoundingClientRect(), ratio=Math.min(width/bounds.width,height/bounds.height);
   const view=viewport.getBoundingClientRect();
   const left=(width-bounds.width*ratio)/2,top=(height-bounds.height*ratio)/2;
   const surface=map.firstElementChild, pixelRatio=Math.min(devicePixelRatio,2);
   surface.width=Math.round(width*pixelRatio);surface.height=Math.round(height*pixelRatio);
   const ctx=surface.getContext('2d');
   ctx.scale(pixelRatio,pixelRatio);
   const colors={completed:'#6aa992',running:'#9cb8f4',needs_reconciliation:'#ebae70',awaiting_references:'#ebae70'};
   for(const card of canvas().querySelectorAll('[data-node-id]')){
    const box=card.getBoundingClientRect();
    ctx.fillStyle=colors[card.dataset.status]||'#5c6f85';
    ctx.fillRect(left+(box.left-bounds.left)*ratio,top+(box.top-bounds.top)*ratio,
     box.width*ratio,box.height*ratio);
   }
   ctx.strokeStyle='#dbe9fa';
   ctx.strokeRect(left+Math.max(0,view.left-bounds.left)*ratio,top+Math.max(0,view.top-bounds.top)*ratio,
    Math.min(bounds.width,viewport.clientWidth)*ratio,Math.min(bounds.height,viewport.clientHeight)*ratio);
   map.onclick=event=>{
    if(event.detail===0){viewport.focus();return;}
    const box=map.getBoundingClientRect();
    viewport.scrollTo((event.clientX-box.left-left)/ratio-viewport.clientWidth/2,
     (event.clientY-box.top-top)/ratio-viewport.clientHeight/2);
   };
  });
 }
 function setup() {
  $('workflow-back').onclick=()=>openWork(null);
  $('workflow-show-preview').onclick=()=>{
   document.body.classList.add('workflow-show-output');
   $('workflow-close-output').hidden=false;
  };
  $('workflow-nav-toggle').onclick=()=>toggleNavigator($('workflow-navigator').hidden);
  $('workflow-search').oninput=renderNavigator;
  $('workflow-focus-step').onclick=()=>{
   const rows=listNodes();
   const active=priority.map(([status])=>rows.find(row=>row.status===status)).find(Boolean);
   if(active)moveToNode(active.node);
  };
  for(const id of ['workflow-show-history','workflow-zoom'])$(id).onchange=()=>{signature='';render(state);};
  const viewport=$('workflow-graph-viewport');
  viewport.addEventListener('scroll',scheduleMinimap,{passive:true});
  $('workflow-minimap').onkeydown=event=>{
   const delta={ArrowLeft:[-200,0],ArrowRight:[200,0],ArrowUp:[0,-200],ArrowDown:[0,200]}[event.key];
   if(delta){event.preventDefault();viewport.scrollBy(...delta);}
  };
  const panel=$('workflow-panel');
  panel.addEventListener('keydown',event=>{
   if(event.key==='Escape'){
    if(selectedNode)clearSelection();
    else if(!$('workflow-navigator').hidden){toggleNavigator(false);$('workflow-nav-toggle').focus();}
    else if(selectedWork&&!viewRun.presentation_only)openWork(null);
   }
   if(event.key==='Enter'&&event.target===$('workflow-search')){
    event.preventDefault();$('workflow-nav-results').querySelector('button')?.click();
   }
  });
  viewport.addEventListener('wheel',event=>{
   if(!event.ctrlKey&&!event.metaKey)return;
   event.preventDefault();
   const select=$('workflow-zoom'),levels=['0.5','0.7','0.85','1','1.2'];
   const graph=canvas(), box=viewport.getBoundingClientRect(), graphBox=graph.getBoundingClientRect();
   const oldScale=graphBox.width/graph.offsetWidth||1;
   const anchor=[event.clientX-box.left,event.clientY-box.top];
   const point=[(event.clientX-graphBox.left)/oldScale,(event.clientY-graphBox.top)/oldScale];
   const index=select.value==='fit'?levels.reduce((closest,level,k)=>
    Math.abs(level-oldScale)<Math.abs(levels[closest]-oldScale)?k:closest,0):
    levels.indexOf(select.value);
   select.value=levels[Math.max(0,Math.min(levels.length-1,index+(event.deltaY<0?1:-1)))];
   signature='';render(state);
   const newScale=Number(select.value);
   viewport.scrollTo(point[0]*newScale-anchor[0],point[1]*newScale-anchor[1]);
  },{passive:false});
  let pan;
  viewport.addEventListener('pointerdown',event=>{
   if(event.button!==1&&(event.button!==0||event.target.closest('button,a,input,select')))return;
   pan={x:event.clientX,y:event.clientY,left:viewport.scrollLeft,top:viewport.scrollTop};
   viewport.setPointerCapture(event.pointerId);event.preventDefault();
  });
  viewport.addEventListener('pointermove',event=>{
   if(pan){viewport.scrollLeft=pan.left+pan.x-event.clientX;viewport.scrollTop=pan.top+pan.y-event.clientY;}
  });
  for(const name of ['pointerup','pointercancel'])viewport.addEventListener(name,()=>pan=null);
  new ResizeObserver(()=>render(state)).observe(viewport);
 }
 return {render,setup,loadPrompt};
})();
