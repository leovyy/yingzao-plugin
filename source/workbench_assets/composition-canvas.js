'use strict';
window.YingzaoCompositionCanvas=(()=>{
 const $=id=>document.getElementById(id),el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 const file=id=>new URL('api/file/'+encodeURIComponent(id),new URL('.',location.href)).href;
 let latest=null,project=null,selected='all',pinnedStep=null,background='paper',zoom='fit',signature='';
 let sequencePlayer=null;
 const styleOptions={
  layout:[['gallery','画册网格'],['film','横向灯箱'],['lead','首图大样']],
  effect:[['dots','点阵扫光'],['water','碧水金纹'],['firefly','月下流萤'],['silk','晚霞流绢']]
 };
 const style={layout:'gallery',effect:'dots'};
 const styleKey='yingzao.canvas.style.v1';
 try{
  const saved=JSON.parse(localStorage.getItem(styleKey));
  for(const key of Object.keys(style))if(styleOptions[key].some(([id])=>id===saved?.[key]))style[key]=saved[key];
 }catch{/* Preferences are optional when browser storage is unavailable. */}
 const backgrounds=[['paper','画纸'],['midnight','墨蓝展台'],['charcoal','炭灰绒面'],['pearl','珍珠晨光'],['celadon','雾青瓷'],['sand','浅砂'],['checker','透明棋盘']];
 try{
  const saved=localStorage.getItem('yingzao.canvas.background.v1');
  if(backgrounds.some(([id])=>id===saved))background=saved;
 }catch{}
 const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
 let motionFrame=0,lastPaint=-100;
 function paintMotion(canvas,time){
  const rect=canvas.getBoundingClientRect(),w=rect.width,h=rect.height;
  if(w<1||h<1)return false;
  const scale=Math.min(devicePixelRatio||1,1.5,980/Math.max(w,h));
  const width=Math.max(1,Math.round(w*scale)),height=Math.max(1,Math.round(h*scale));
  if(canvas.width!==width||canvas.height!==height){canvas.width=width;canvas.height=height;}
  const g=canvas.getContext('2d');if(!g)return false;
  g.setTransform(width/w,0,0,height/h,0,0);
  const kind=canvas.parentElement.dataset.effect;
  const colors=kind==='water'?['#102f3c','#216466','#71a9a0']:kind==='silk'?['#382539','#815366','#d89575']:['#131b37','#334865','#536b78'];
  const ground=g.createLinearGradient(0,h,w,0);
  colors.forEach((color,i)=>ground.addColorStop(i/2,color));
  g.fillStyle=ground;g.fillRect(0,0,w,h);
  const t=time*.0004,s=Math.min(w,h),tau=2*Math.PI;
  if(kind==='water'){
   // Groups of fine current lines curve around an off-centre pool.
   for(let j=0;j<28;j++){
    g.beginPath();
    for(let i=0;i<=54;i++){
     const x=i/54,level=j/27;
     const y=.06+.9*level+.13*Math.sin(x*6.1+t+level*4)+.064*Math.sin(x*10.2-t*.65+level*3);
     if(i)g.lineTo(x*w,y*h);else g.moveTo(0,y*h);
    }
    g.lineWidth=Math.max(.55,s*(j%7===0?.003:.0012));
    g.strokeStyle=j%7===0?'#f2d599ad':'#9ed9c84d';g.stroke();
   }
   for(let i=0;i<13;i++){
    const x=((i*.38197+t*.025)%1)*w,y=(.5+.36*Math.sin(i*1.9+t*.44))*h;
    g.fillStyle='#ffe2a9';g.beginPath();g.arc(x,y,Math.max(.65,s*.0035),0,tau);g.fill();
   }
  }else if(kind==='firefly'){
   const mx=.72*w,my=.25*h,r=s*.082,halo=g.createRadialGradient(mx,my,r*.6,mx,my,r*3.8);
   halo.addColorStop(0,'#f3e1b47a');halo.addColorStop(1,'#f3e1b400');
   g.fillStyle=halo;g.fillRect(mx-r*4,my-r*4,r*8,r*8);
   g.fillStyle='#f4e8cc';g.beginPath();g.arc(mx,my,r,0,tau);g.fill();
   for(let i=0;i<10;i++){
    const x=w*(i*.121-.04),reach=h*(.13+.28*(.5+.5*Math.sin(i*5))),bend=w*.022*Math.sin(i+t*.7);
    g.strokeStyle=i%2?'#243d48':'#182e3a';g.lineWidth=Math.max(1,s*.005);
    g.beginPath();g.moveTo(x,h);g.quadraticCurveTo(x+bend,h-reach*.5,x+bend+s*.035,h-reach);g.stroke();
    g.fillStyle=g.strokeStyle;g.beginPath();g.ellipse(x+bend+s*.033,h-reach,s*.008,s*.042,.25,0,tau);g.fill();
   }
   for(let i=0;i<14;i++){
    const x=(.07+.86*((i*.38197)%1)+.03*Math.sin(t+i))*w,y=(.38+.47*((i*.618)%1)+.055*Math.cos(t*.8+i*2))*h;
    const r=Math.max(1,s*(.006+.003*Math.sin(t+i))),glow=g.createRadialGradient(x,y,0,x,y,r*4);
    glow.addColorStop(0,'#ffedb7');glow.addColorStop(.23,'#efd88be6');glow.addColorStop(1,'#f4d88c00');g.fillStyle=glow;g.fillRect(x-r*4,y-r*4,r*8,r*8);
   }
  }else{
   const inks=['#b17785','#e7b1a2','#ad627a','#f0c698','#8e697e'];
   for(let j=0;j<inks.length;j++){
    const ridge=x=>h*(.27+j*.1+.20*Math.sin(x*4.4+t*.65+j*.64)+.07*Math.sin(x*8.2-t*.38+j*.36));
    const band=x=>h*(.034+.066*(1+Math.cos(x*5+t*.7+j)));
    g.beginPath();
    for(let i=0;i<=60;i++){const x=i/60;if(i)g.lineTo(x*w,ridge(x));else g.moveTo(0,ridge(0));}
    for(let i=60;i>=0;i--){const x=i/60;g.lineTo(x*w,ridge(x)+band(x));}
    g.closePath();const dye=g.createLinearGradient(0,0,w,0);dye.addColorStop(0,inks[j]+'28');dye.addColorStop(.43,inks[j]+'ed');dye.addColorStop(1,inks[j]+'69');g.fillStyle=dye;g.fill();
    g.strokeStyle='#ffd8b863';g.lineWidth=Math.max(.5,s*.0018);g.beginPath();
    for(let i=0;i<=60;i++){const x=i/60;if(i)g.lineTo(x*w,ridge(x));else g.moveTo(0,ridge(0));}g.stroke();
   }
  }
  return true;
 }
 function wakeMotion(){if(!motionFrame&&!document.hidden)motionFrame=requestAnimationFrame(drawMotion);}
 function drawMotion(now){
  motionFrame=0;if(document.hidden)return;
  const sampled=now-lastPaint>=40||reducedMotion.matches;
  let visible=false;
  for(const canvas of document.querySelectorAll('.canvas-motion-art')){
   if(canvas.closest('details:not([open])'))continue;
   const bounds=canvas.getBoundingClientRect();
   if(!bounds.width||!bounds.height||bounds.bottom<0||bounds.top>innerHeight||bounds.right<0||bounds.left>innerWidth)continue;
   visible=true;if(sampled)paintMotion(canvas,reducedMotion.matches?1300:now);
  }
  if(sampled)lastPaint=now;
  if(visible&&!reducedMotion.matches)wakeMotion();
 }
 function attachMotion(card,id){
  card.dataset.effect=id;card.querySelector('.canvas-motion-art')?.remove();
  if(id==='dots')return;
  const canvas=el('canvas',undefined,'canvas-motion-art');canvas.setAttribute('aria-hidden','true');card.prepend(canvas);wakeMotion();
 }
 window.addEventListener('resize',wakeMotion);document.addEventListener('visibilitychange',wakeMotion);
 reducedMotion.addEventListener('change',wakeMotion);
 document.addEventListener('scroll',wakeMotion,{capture:true,passive:true});
 let stylesOpen=false;
 function stylePicker(surface,items){
  const picker=el('details',undefined,'canvas-styles');picker.open=stylesOpen;
  const toggle=el('summary','画布样式'),panel=el('div',undefined,'canvas-style-panel');
  picker.append(toggle,panel);picker.ontoggle=()=>{if(picker.isConnected){stylesOpen=picker.open;wakeMotion();}};
  for(const [key,choices] of Object.entries(styleOptions)){
   const group=el('fieldset'),options=el('div',undefined,'canvas-style-options');
   group.append(el('legend',key==='layout'?'画布布局':'生图动效'),options);panel.append(group);
   for(const [id,name] of choices){
    const btn=el('button');btn.type='button';btn.setAttribute('aria-pressed',String(style[key]===id));
    const sample=el('span',undefined,key==='layout'?'layout-sample':'effect-sample generation-card');
    sample.setAttribute('aria-hidden','true');
    if(key==='layout'){
     sample.dataset.layout=id;
     for(let n=0;n<4;n++)sample.append(el('i'));
    }else attachMotion(sample,id);
    btn.append(sample,el('span',name));options.append(btn);
    btn.onclick=()=>{
     style[key]=id;
     try{localStorage.setItem(styleKey,JSON.stringify(style));}catch{}
     for(const other of options.children)other.setAttribute('aria-pressed',String(other===btn));
     if(key==='layout'&&selected!=='all'&&items.length>1){
      selected='all';pinnedStep=null;zoom='fit';stylesOpen=true;render(latest);
     }else{
      surface.dataset[key]=id;
      if(key==='effect')for(const card of surface.querySelectorAll('.generation-card[role=status]'))attachMotion(card,id);
     }
    };
   }
  }
  return picker;
 }
 function backdropPicker(surface){
  const menu=el('details',undefined,'canvas-styles backdrop-picker'),summary=el('summary');
  const panel=el('div',undefined,'canvas-style-panel backdrop-options');
  function caption(){
   const chip=el('i',undefined,'backdrop-chip');chip.dataset.background=background;
   summary.replaceChildren(chip,el('span',backgrounds.find(([id])=>id===background)[1]));
  }
  caption();summary.setAttribute('aria-label','画布背景');menu.append(summary,panel);
  for(const [id,name] of backgrounds){
   const btn=el('button');btn.type='button';btn.setAttribute('aria-pressed',String(id===background));
   const chip=el('span',undefined,'backdrop-chip');chip.dataset.background=id;btn.append(chip,el('span',name));
   btn.onclick=()=>{background=id;surface.dataset.background=id;caption();for(const other of panel.children)other.setAttribute('aria-pressed',String(other===btn));menu.open=false;summary.focus();try{localStorage.setItem('yingzao.canvas.background.v1',id);}catch{}};
   panel.append(btn);
  }
  return menu;
 }
 document.addEventListener('pointerdown',event=>{
  const open=document.querySelector('.canvas-styles[open]');
  if(open&&!open.contains(event.target))open.open=false;
 });
 document.addEventListener('keydown',event=>{
  const open=document.querySelector('.canvas-styles[open]');
  if(event.key==='Escape'&&open){open.open=false;open.querySelector('summary').focus();}
 });
 function imageActivity(state){
  const active=new Map(),run=state.workflow;
  if(state.project.pause_requested)return active;
  const steps=new Map((state.external_process||[]).map(step=>[step.id,step]));
  for(const action of run.next_actions||[]){
   if(!['host_image','host_artifact_refine'].includes(action.unit))continue;
   const step=steps.get(action.step_id);
   if(!step?.prompt_prepared)continue;
   const receipt=step.events?.at(-1),phase=receipt?.event?.phase;
   if(step.status==='needs_reconciliation'||(['claimed','running'].includes(step.status)&&step.lease_until*1000<=Date.now())||
      (step.status==='running'&&phase==='waiting'&&receipt.event.batch_id&&step.sequence>1)){
    active.set(action.deliverable_id,'原请求待核对');continue;
   }
   if(!['claimed','running'].includes(step.status))continue;
   if(!phase)active.set(action.deliverable_id,'准备生图');
   if(phase==='waiting'&&step.sequence===1&&step.events.at(-1).event.batch_id)active.set(action.deliverable_id,'正在提交');
   if(phase==='executing')active.set(action.deliverable_id,receipt.event.batch_id?'已提交 · 等待回图':'生成中');
   if(phase==='saving')active.set(action.deliverable_id,'保存中');
  }
  return active;
 }
 function progressCard(label,overlay){
  const card=el('span',undefined,'generation-card');
  if(label!=='原请求待核对')attachMotion(card,style.effect);
  card.dataset.overlay=String(overlay);
  card.setAttribute('role','status');
  card.append(el('span',label,'generation-badge'));
  return card;
 }
 function closeDrawers(){document.body.classList.remove('details-open','records-open');for(const b of document.querySelectorAll('[data-workspace-drawer]'))b.setAttribute('aria-expanded','false');}
 function drawer(kind){const on=!document.body.classList.contains(kind+'-open');closeDrawers();if(on)document.body.classList.add(kind+'-open');for(const b of document.querySelectorAll('[data-workspace-drawer]'))b.setAttribute('aria-expanded',String(document.body.classList.contains(b.dataset.workspaceDrawer+'-open')));}
 function setupDrawers(){for(const [selector,label]of [['.production-rail','制作详情'],['.evidence-shelf','执行记录']]){const panel=document.querySelector(selector);if(panel.querySelector('.drawer-heading'))continue;const heading=el('div',undefined,'drawer-heading'),close=el('button','关闭');close.type='button';close.setAttribute('aria-label','关闭'+label);close.onclick=closeDrawers;heading.append(el('strong',label),close);panel.prepend(heading);}}
 document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDrawers();});
 function render(state){
  latest=state;const run=state?.workflow,root=$('live-preview'),enabled=Boolean(Array.isArray(run?.plan?.deliverables)&&!state.project?.layout_design),wasComposed=document.body.classList.contains('composed-canvas');document.body.classList.toggle('composed-canvas',enabled);if(!enabled){if(sequencePlayer){sequencePlayer.destroy();sequencePlayer=null;}signature='';if(wasComposed){closeDrawers();document.querySelector('.output-footer').textContent='原始产物与历史版本保存在「产物版本」中';}return false;}
  const items=run.plan.deliverables;if(!items.length)return false;
  if(project!==state.project.id){project=state.project.id;selected=items.length>1?'all':items[0].id;pinnedStep=null;zoom='fit';signature='';}
  if(selected!=='all'&&!items.some(i=>i.id===selected))selected=items[0].id;
  const media=(state.models||[]).filter(m=>m.kind==='external_preview'&&m.master_file&&!m.error);
  const current=item=>{const chosen=run.selected_deliveries?.[item.id]?.candidate_id;return media.find(m=>m.source_step_id===pinnedStep&&m.deliverable_id===item.id)||media.find(m=>m.candidate_id===chosen)||media.filter(m=>m.deliverable_id===item.id).sort((a,b)=>b.returned_at-a.returned_at)[0];};
  const selectedItem=items.find(i=>i.id===selected),selectedModel=selectedItem&&current(selectedItem),isHistorical=Boolean(pinnedStep&&selectedModel&&selectedModel.candidate_id!==run.selected_deliveries?.[selected]?.candidate_id);
  const statusText=()=>isHistorical?(selectedModel.review_outcome==='not_satisfied'?'历史候选 · 自审未通过':'历史候选 · 非当前交付'):run.production_completed?'制作已完成 · 待最终人工验收':items.some(i=>i.sequence)?`序列制作中 · 已保存 ${items.reduce((n,i)=>n+(state.project.sequence_progress?.[i.id]?.completed||0),0)}/${items.reduce((n,i)=>n+(i.sequence?.frames||0),0)} 帧`:'制作中 · 以真实回执为准';
  const visible=selected==='all'?items:[selectedItem];
  const activity=imageActivity(state);
  for(const node of run.plan.nodes){
   if(run.nodes[node.id]?.status==='awaiting_references')activity.set(node.deliverable_id,'等待本作品参考观察');
  }
  const partials=new Map((state.image_partials||[]).map(row=>[row.deliverable_id,row]));
  function partialImage(item){
   const row=partials.get(item.id),img=el('img');
   img.src=file(row.file_id);
   img.alt=item.name+' · 生成中的过程图';
   return img;
  }
  const sig=JSON.stringify([project,visible.map(i=>[i.id,current(i)?.candidate_id,current(i)?.review_outcome,activity.get(i.id),partials.get(i.id)?.file_id]),selected,background,zoom,run.production_completed]);if(sig===signature&&root.querySelector('.composition-stage')){const status=document.querySelector('.canvas-delivery-state');if(status)status.textContent=statusText();return true;}signature=sig;
  if(sequencePlayer){sequencePlayer.destroy();sequencePlayer=null;}setupDrawers();root.replaceChildren();const surface=el('div',undefined,'composition-stage');surface.dataset.background=background;surface.dataset.view=selected==='all'?'overview':'single';
  surface.dataset.layout=style.layout;surface.dataset.effect=style.effect;
  const tools=el('div',undefined,'composition-canvas-tools'),identity=el('div',undefined,'canvas-identity');identity.append(el('strong',selected==='all'?'作品总览':items.find(i=>i.id===selected).name),el('span',isHistorical?'历史候选':selected==='all'?`${items.length} 个画板`:'单件画板',isHistorical?'canvas-history-tag':''));tools.append(identity);
  const controls=el('div',undefined,'canvas-tool-actions'),mode=backdropPicker(surface);
  const scale=el('select');scale.setAttribute('aria-label','作品缩放');for(const [id,label]of [['fit','适合窗口'],['1','原始尺寸'],['0.5','50%'],['2','200%']]){const op=el('option',label);op.value=id;scale.append(op);}scale.value=zoom;scale.disabled=selected==='all';scale.title=selected==='all'?'选中单件作品后可查看原始尺寸':'可拖拽平移原始尺寸画布';scale.onchange=()=>{zoom=scale.value;render(latest);};controls.append(mode);if(selected!=='all')controls.append(scale);
  controls.prepend(stylePicker(surface,items));
  for(const [kind,label]of [['details','详情'],['records','记录']]){const b=el('button',label);b.type='button';b.dataset.workspaceDrawer=kind;b.setAttribute('aria-expanded',String(document.body.classList.contains(kind+'-open')));b.onclick=()=>drawer(kind);controls.append(b);}tools.append(controls);surface.append(tools);
  const viewport=el('div',undefined,'composition-art-viewport');viewport.dataset.zoom=selected==='all'?'fit':zoom;viewport.dataset.view=selected==='all'?'overview':'single';viewport.tabIndex=0;viewport.setAttribute('aria-label','作品画布，可滚动或拖拽查看原始尺寸');
  viewport.addEventListener('wheel',event=>{
   if(selected!=='all'||style.layout!=='film'||event.ctrlKey||event.metaKey||event.shiftKey||Math.abs(event.deltaX)>=Math.abs(event.deltaY))return;
   const unit=event.deltaMode===1?16:event.deltaMode===2?viewport.clientWidth:1;
   const left=Math.max(0,Math.min(viewport.scrollWidth-viewport.clientWidth,viewport.scrollLeft+event.deltaY*unit));
   if(left===viewport.scrollLeft)return;
   event.preventDefault();viewport.scrollLeft=left;
  },{passive:false});
  function image(item,m){const animated=Boolean(m.sequence&&selected!=='all'&&window.YingzaoSequencePlayer),img=el(animated?'canvas':'img'),name=item.name+(m.sequence?' · 真实序列帧':' · 真实完整画面');if(animated){img.setAttribute('role','img');img.setAttribute('aria-label',name);img.width=m.sequence.canvas?.[0]||1920;img.height=m.sequence.canvas?.[1]||832;sequencePlayer=window.YingzaoSequencePlayer(img,m.sequence,file);tools.append(sequencePlayer.controls);tools.style.flexWrap='wrap';}else{img.alt=name;img.src=file(m.sequence?.preview_file||(selected==='all'||zoom==='fit'?m.preview_file||m.master_file:m.master_file));window.YingzaoObserveImage?.(img,state.selected,m.image_timing?m.candidate_id:null);}img.draggable=false;img.dataset.zoom=selected==='all'?'fit':zoom;return img;}
  if(selected==='all'){
   const boards=el('div',undefined,'composition-artboards');
   for(const [index,item] of items.entries()){
    const m=current(item),busy=activity.get(item.id),board=el('button',undefined,'composition-artboard');
    board.type='button';board.setAttribute('aria-label',['查看'+item.name,busy].filter(Boolean).join(' · '));
    const label=el('span',undefined,'artboard-label');
    const title=el('span',undefined,'artboard-title');title.append(el('span',String(index+1).padStart(2,'0'),'artboard-number'),el('strong',item.name));label.append(title);
    if(!busy)label.append(el('small',m?.review_outcome==='satisfied'?'自审通过':m?.review_outcome==='not_satisfied'?'自审未通过':m?'待审候选':'等待产物'));
    const art=el('span',undefined,'artboard-image');
    const [width,height]=item.canvas||[1,1];art.dataset.orientation=width>height?'landscape':'portrait';
    if(m)art.append(image(item,m));
    else if(partials.has(item.id))art.append(partialImage(item));
    if(busy)art.append(progressCard(partials.has(item.id)&&!m?'生成中 · 过程预览':busy,Boolean(m||partials.has(item.id))));
    else if(!m)art.append(el('span','等待出图','muted'));
    board.append(art,label);
    board.onclick=()=>{selected=item.id;pinnedStep=null;zoom='fit';render(latest);};
    boards.append(board);
   }
   viewport.append(boards);
  }else{
   const item=items.find(i=>i.id===selected),m=current(item),busy=!pinnedStep&&activity.get(item.id);
   if(m){const img=image(item,m);if(zoom!=='fit')img.onload=()=>{img.style.width=(img.naturalWidth||img.width)*Number(zoom)+'px';img.style.height='auto';img.style.maxWidth='none';img.style.maxHeight='none';};viewport.append(img);}
   if(!m&&partials.has(item.id))viewport.append(partialImage(item));
   if(busy)viewport.append(progressCard(partials.has(item.id)&&!m?'生成中 · 过程预览':busy,Boolean(m||partials.has(item.id))));
   else if(!m)viewport.append(el('p','等待本款工具保存真实产物。','muted'));
   if(zoom!=='fit'){let pan=null;viewport.onpointerdown=e=>{if(e.button!==0)return;pan={x:e.clientX,y:e.clientY,left:viewport.scrollLeft,top:viewport.scrollTop};viewport.setPointerCapture(e.pointerId);viewport.classList.add('panning');e.preventDefault();};viewport.onpointermove=e=>{if(pan){viewport.scrollLeft=pan.left+pan.x-e.clientX;viewport.scrollTop=pan.top+pan.y-e.clientY;}};viewport.onpointerup=viewport.onpointercancel=()=>{pan=null;viewport.classList.remove('panning');};}
  }
  surface.append(viewport);const strip=el('div',undefined,'composition-art-strip');strip.setAttribute('aria-label','作品切换');const switchTo=id=>{selected=id;pinnedStep=null;zoom='fit';render(latest);};
  if(items.length>1){const all=el('button','总览','art-overview-button');all.type='button';all.setAttribute('aria-pressed',String(selected==='all'));all.onclick=()=>switchTo('all');strip.append(all);}
  for(const item of items){const b=el('button');b.type='button';b.setAttribute('aria-pressed',String(item.id===selected));const m=current(item);if(m){const img=el('img');img.alt='';img.src=file(m.preview_file||m.master_file);b.append(img);}b.append(el('span',item.name));b.onclick=()=>switchTo(item.id);strip.append(b);}if(selected!=='all')surface.append(strip);root.append(surface);
  const footer=document.querySelector('.output-footer');footer.replaceChildren();const status=el('span',statusText(),'canvas-delivery-state');status.dataset.tone=isHistorical?'history':run.production_completed?'done':'pending';footer.append(status);
  if(selected!=='all'){const item=items.find(i=>i.id===selected),m=current(item);if(m){const spec=el('span','读取尺寸…','canvas-file-spec');footer.append(spec);const img=viewport.querySelector('img,canvas'),dimensions=()=>{spec.textContent=m.sequence?`${m.sequence.frames.length} 帧 · ${m.sequence.fps} FPS`:`${(m.master_size||[img.naturalWidth])[0]} × ${(m.master_size||[null,img.naturalHeight])[1]} px`;};if(m.sequence||img.complete)dimensions();else img.addEventListener('load',dimensions,{once:true});const download=el('a',m.sequence?'下载完整序列帧':'下载母版');download.href=file(m.sequence?.archive_file||m.master_file);download.download=item.name+(m.sequence?'-序列帧.zip':'.png');footer.append(download);}}
  const folder=el('button','保存位置');folder.type='button';folder.onclick=()=>{if(!document.body.classList.contains('details-open'))drawer('details');document.querySelector('#current-folder')?.scrollIntoView({block:'nearest'});};footer.append(folder);return true;
 }
 function selectStep(id){const m=(latest?.models||[]).find(m=>m.source_step_id===id);if(m){selected=m.deliverable_id;pinnedStep=id;zoom='fit';signature='';render(latest);}}
 function openStep(id){selectStep(id);document.body.classList.add('workflow-show-output');$('workflow-close-output').hidden=false;$('workflow-close-output').focus();}
 return {render,selectStep,openStep};
})();
