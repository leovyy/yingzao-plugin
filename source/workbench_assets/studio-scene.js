'use strict';
// 画面上的注记与影片条都取自本版原图，始终使用原图坐标。局部观察单独保存，不悄悄拼接不同观察的身份。
window.createSceneReader=function({$,on,bind,btn,panel,signal,pressed,reduced,paint,msg,lens,brake,act,read,state}){
 let full=null,details=[],key='',model=null,chosen='',edge=null,filter='全部',watching=false,reviewBusy=false;
 let region=null,drawing=false,tour=0,position=0,pulse=0,hot='',stamp='',lastDraw='',step=0;
 let loupes=[],windowArea=null;
 // 当前选中或悬停的关系拥有自己的局部端点，普通对象标记保持不变，读到旧数据也能照常查看。
 const focusPoint=(n,l)=>l?.focus?.[l.a===n.id?0:l.b===n.id?1:-1]||n.pin;
 let drawnEdge=null;
 // 记忆只在当前已核验的版本中有效，不把局部分析里同名的 id 当作全图里的同一个物件。
 const selections=new Map();
 let opening=null;
 function initial(shot){opening=shot}
 function openStored(){
  if(!opening||!model||!state().live||key)return;
  const token=opening;opening=null;
  const mark=model.links.find(l=>l.a===token.a&&l.b===token.b);
  if(!mark)return;
  filter=mark.kind;chosen=mark.a;edge=mark;
  step++;render(false,true);immerse(true);
 }
 const live=new Set(['reading','connecting','reconnecting']),chart=$('chart'),rail=$('objects');
 const inspector=$('scene-focus'),side=panel.querySelector('.at-side');
 const tones={空间:'#7de0dc',光影:'#ffca80',叙事:'#cdb0ff',全部:'#b2dafe'};
 const areaKey=box=>box?.join(',')||'';
 const data=()=>key?details.find(o=>areaKey(o.region)===key):full;
 const current=()=>model?.objects.find(o=>o.id===chosen);
 const find=id=>model?.objects.find(o=>o.id===id);
 const related=link=>link.a===chosen||link.b===chosen;
 const peer=link=>find(link.a===chosen?link.b:link.a);
 const matches=link=>filter==='全部'||link.kind===filter;
 const available=()=>filter==='全部'?model?.objects||[]:model?.objects.filter(n=>model.links.some(l=>matches(l)&&(l.a===n.id||l.b===n.id)))||[];
 const path=()=>model?.trail?.length>1?model.trail:[];
 const tiny=()=>window.matchMedia('(max-width: 800px)').matches;
 const clamp=(n,l,r)=>Math.max(l,Math.min(r,n));
 const el=(tag,cls='',text='')=>{
  const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;
 };
 function motion(n,frames,duration=270){
  if(!reduced.matches)n.animate(frames,{duration,easing:'cubic-bezier(.2,.75,.25,1)'});
 }
 function dismissTour(){
  if(tour){brake();paint()}
  clearInterval(tour);tour=0;pressed($('chart-tour'),false);
  $('chart-tour').textContent='跟随视线';
 }
 function leave(){
  dismissTour();cancelBox();hot='';lastDraw='';
  chart.hidden=true;loupes=[];drawnEdge=null;windowArea=null;chart.replaceChildren();
  $('chart-tour').hidden=$('chart-area').hidden=$('immerse').hidden=true;cinema.close();
 }
 function reset(){
  leave();opening=null;selections.clear();full=null;details=[];key='';chosen='';edge=null;model=null;stamp='';filter='全部';watching=reviewBusy=false;
  for(const f of ['objects','scene-status','scene-note','scene-focus','areas'])$(f).replaceChildren();
  $('explore').hidden=true;
 }
 function enter(){
  $('chart-area').hidden=$('chart-tour').hidden=false;
  show(true);paint();
 }
 function running(){return live.has(full?.state)||details.some(d=>live.has(d.state))}
 function sync(result){
  const sha=state().scene;
  // 不接受其它底稿的注记。重复轮询不能打断当前选中的关系、键盘焦点或镜头。
  full=result.scene?.source===sha?result.scene:null;
  details=(result.details||[]).filter(d=>d.source===sha);
  watching=false;reviewBusy=live.has(result.review?.state);
  const count=full?.result?.objects.length;
  $('explore').hidden=false;
  $('explore').textContent=count?'探索 '+count+' 个对象 · '+full.result.links.length+' 条关系　→':'查看空间、光影与叙事　→';
  if(state().live)show();
 }
 function failed(action){
  if(!state().live)return;
  if(['scene','detail','watch'].includes(action)){
   watching=false;stamp='';show();
   $('scene-status').textContent='暂时无法读取状态。请检查连接，未自动重发。';
  }
 }
 function request(op,extra={}){
  if(!state().ready||watching||running()||reviewBusy)return;
  watching=true;show(true);read(op,extra);
 }
 function show(always=false){
  if(!state().live)return;
  const r=data(),next=r?.result||null;
  const identity=JSON.stringify([state().scene,key,full?.state,r?.state,details.map(d=>[d.region,d.state]),reviewBusy,watching]);
  if(!always&&stamp===identity)return;
  stamp=identity;
  const different=next!==model&&(!model||!next||areaKey(next.region)!==areaKey(model.region));
  if(different){
   dismissTour();hot='';
   const saved=selections.get(key);
   if(saved&&next?.objects.some(n=>n.id===saved.chosen)){
    chosen=saved.chosen;filter=saved.filter;edge=next.links[saved.edge];
   }else{chosen=next?.trail[0]||next?.objects[0]?.id||'';edge=null;filter='全部'}
  }
  model=next;
  const choices=$('areas'),button=$('understand'),status=$('scene-status');
  choices.replaceChildren(new Option('全图',''));
  for(const [i,d] of details.entries()){
   const value=areaKey(d.region);
   choices.add(new Option('局部 '+String(details.length-i).padStart(2,'0')+' · '+(d.region[2]-d.region[0])+' × '+(d.region[3]-d.region[1]),value));
  }
  choices.value=key;choices.hidden=!details.length;
  const busy=watching||running()||reviewBusy;
  button.hidden=!!next||!!key&&!r||r&&r.state!=='not_sent'&&!live.has(r?.state)||!!region;
  button.disabled=!!busy;
  button.textContent=busy?'正在读图':r?.state==='not_sent'?'重试分析':'读懂画面';
  $('zone-send').disabled=busy;
  $('chart-tour').disabled=path().length<2||drawing;
  $('immerse').hidden=!next;$('immerse').disabled=drawing;
  $('chart-area').disabled=busy;
  $('filters').hidden=!next;rail.hidden=!next;
  status.classList.toggle('analyzing',!!busy&&!next);
  status.hidden=!!next&&!busy;
  status.textContent=busy?(reviewBusy?'导演正在看这张作品，完成后会显示可用的对象。':'正在观察画面，核对对象与关系…'):
   r?.message||(!next?'让 Codex 查看当前原图，标出对象、光线与故事线索。也可以框选一处，只看这块。':'');
  $('scene-note').replaceChildren();
  if(!next){
   inspector.replaceChildren();rail.replaceChildren();
   const note=el('div','sc-empty','分析只读取画面，不生成新图。已保存的分析可直接回看。');
   inspector.append(note);paint();return;
  }
  const summary=el('details','sc-interpret');
  summary.append(el('summary','',r.origin==='review'?'导演审阅 · 查看片段依据':'本次观察与不确定处'));
  if(model.caption)summary.append(el('p','',model.caption));
  if(model.uncertain)summary.append(el('p','sc-muted','尚不确定　'+model.uncertain));
  summary.append(el('p','sc-muted','定位与景深是视觉估计。明暗为标记点附近可见像素的平均灰度。虚线表示推测。'+
   (model.omitted?'有 '+model.omitted+' 条定位或关系未通过核验，已略过。':'')));
  $('scene-note').append(summary);
  if(different||always||!rail.children.length)render(true);
  const single=$('node-detail');if(single)single.disabled=busy||drawing;
  openStored();
 }
 function choose(id,manual=true,moveTop=true){
  if(!find(id))return;
  if(manual){dismissTour();if(drawing){cancelBox();show(true)}}
  if(!available().some(n=>n.id===id))filter='全部';
  // 放大后切换到视野之外的对象，镜头跟随新对象，避免只换文字不见目标。
  const p=find(id).pin;
  if(windowArea&&(p[0]<windowArea[0]||p[1]<windowArea[1]||p[0]>windowArea[2]||p[1]>windowArea[3]))
   lens(frame(find(id),.22));
  chosen=id;hot='';edge=null;step++;render(false,moveTop);
 }
 function next(by){
  const nodes=available();if(!nodes.length)return;
  choose(nodes[(nodes.findIndex(o=>o.id===chosen)+by+nodes.length)%nodes.length].id);
 }
 function setFilter(name){
  if(!model)return;
  dismissTour();if(drawing){cancelBox();show(true)}filter=name;edge=null;hot='';
  const pool=available();
  if(pool.length&&!pool.some(n=>n.id===chosen))chosen=pool[0].id;
  step++;render(true,true);
 }
 function frame(node,extra=.08){
  const [x,y,r,b]=node.box,{W,H}=state();
  const pad=v=>Math.max(5,Math.ceil(v*extra));
  return [Math.max(0,x-pad(r-x)),Math.max(0,y-pad(b-y)),Math.min(W,r+pad(r-x)),Math.min(H,b+pad(b-y))];
 }
 function cover(one,two){
  return [Math.min(one[0],two[0]),Math.min(one[1],two[1]),Math.max(one[2],two[2]),Math.max(one[3],two[3])];
 }
 function crop(node){
  const {original,W,H}=state(),[x,y,r,b]=node.box;
  const c=el('canvas');c.width=240;c.height=144;
  // 取景围绕真实像素，微小部件留出环境，过长的矩形允许居中裁边。
  const sw=Math.min(W,H*5/3,Math.max(Math.min(W,30),Math.min(Math.max(r-x,(b-y)*5/3)*1.17,Math.max(44,Math.min(r-x,(b-y)*5/3)*2.2))));
  const sh=sw*3/5;
  const sx=clamp((x+r)/2-sw/2,0,W-sw),sy=clamp((y+b)/2-sh/2,0,H-sh);
  c.getContext('2d').drawImage(original,sx,sy,sw,sh,0,0,c.width,c.height);
  return c;
 }
 function redrawStrip(){
  rail.replaceChildren();
  for(const n of model.objects){
   const b=btn('',()=>choose(n.id),n.name);b.dataset.object=n.id;
   b.setAttribute('aria-label',n.name);
   b.append(crop(n),el('span','',n.name));
   b.onpointerenter=b.onfocus=()=>{hot=n.id;paint()};
   b.onpointerleave=b.onblur=()=>{if(hot===n.id){hot='';paint()}};
   rail.append(b);
  }
 }
 function render(rebuild=false,moveTop=false){
  if(!model||!state().live)return;
  const n=current();if(!n)return;
  if(rebuild&&!rail.childElementCount||rebuild&&rail.dataset.stamp!==stamp){redrawStrip();rail.dataset.stamp=stamp}
  const pool=available();
  const count=model.links.filter(matches).length;
  for(const b of $('filters').querySelectorAll('[data-spectrum]')){
   pressed(b,b.dataset.spectrum===filter);b.disabled=b.dataset.spectrum!=='全部'&&!model.links.some(l=>l.kind===b.dataset.spectrum);
  }
  $('filter-info').textContent=pool.length+' 个对象 · '+count+' 条关系';
  for(const d of ['back-node','next-node'])$(d).disabled=pool.length<2;
  for(const b of rail.children){
   b.hidden=!pool.some(o=>o.id===b.dataset.object);
   const selected=b.dataset.object===chosen;
   pressed(b,selected);
   if(selected){
    const x=b.offsetLeft-rail.offsetLeft;
    if(x<rail.scrollLeft||x+b.offsetWidth>rail.scrollLeft+rail.clientWidth)
     rail.scrollTo({left:x+b.offsetWidth/2-rail.clientWidth/2,behavior:reduced.matches?'instant':'smooth'});
   }
  }
  inspector.replaceChildren();paint();
  const head=el('div','sc-head');
  const title=el('div','sc-title'),meta=el('div','sc-meta');
  const dot=el('i','sc-swatch');dot.style.backgroundColor=n.sample.rgb;
  meta.append(dot,el('span','',n.depth+'   ·   灰度 '+n.sample.gray+'   ·   '+n.sample.rgb.toUpperCase()));
  meta.title='原图坐标 ('+n.pin.join(', ')+') 周围 '+n.sample.pixels+' 个可见像素';
  title.append(el('h3','',n.name),meta);
  const magnify=btn('聚焦',()=>{dismissTour();lens(frame(n))},'放大这个对象，点击画布底部的百分比复位');
  magnify.id='at-node-zoom';head.append(title,magnify);
  const extract=btn('提取对象',()=>act('extract',n,null,'',frame(n,.12)),'用估计位置和前景点预览分离');
  const edit=btn('局部重绘',()=>act('single',n,null,'',frame(n,.13)),'只带入这处选区，保留创意自由');
  extract.id='at-node-extract';edit.id='at-node-edit';
  // 一键先预览，只有再次点击“只看选区”才交给视觉模型。小物件至少带入一小圈环境。
  const inspect=btn('细看此处',()=>examine(n),'预览取景框，确认后单独分析其中的细节');
  inspect.id='at-node-detail';inspect.disabled=drawing||running()||watching||reviewBusy;
  const actions=el('div','sc-actions');actions.append(inspect,extract,edit);
  inspector.append(head,el('p','sc-detail',n.detail),actions);
  if(n.keep)inspector.append(el('p','sc-preserve','保留　'+n.keep));
  const links=model.links.filter(l=>related(l)&&matches(l));
  if(!edge||!links.includes(edge))edge=links[0];
  const list=el('div','sc-links');
  if(links.length){
   list.append(el('div','sc-row-head','相连之处　'+String(links.length).padStart(2,'0')));
   for(const link of links)list.append(connection(link));
  }else list.append(el('p','sc-muted','暂无可确认的连线。可以框选附近再细看。'));
  inspector.append(list);
  if(moveTop)side.scrollTop=0;
  motion(head,[{opacity:.4,transform:'translateX(6px)'},{opacity:1,transform:'translateX(0)'}]);
  paint();
 }
 function connection(link){
  const n=current(),o=peer(link),active=link===edge;
  const block=el('div','sc-link'),colors=tones[link.kind];
  block.style.setProperty('--tone',colors);
  block.dataset.active=String(active);
  const title=btn('',()=>{
   dismissTour();edge=link;hot='';step++;render();
   const b=inspector.querySelector('[aria-expanded="true"]');b?.focus({preventScroll:true});
   const box=b?.getBoundingClientRect(),ref=side.getBoundingClientRect();
   if(box&&(box.y<ref.y+60||box.y>ref.bottom-154))side.scrollTop+=box.y-ref.y-64;
  });
  const caption=find(link.a).name+' → '+find(link.b).name;
  title.className='sc-link-head';title.dataset.to=o.id;
  title.dataset.label=link.label;
  title.setAttribute('aria-expanded',String(active));
  title.onpointerenter=()=>{hot=o.id;paint()};title.onpointerleave=()=>{hot='';paint()};
  title.append(el('span','sc-type',link.kind),el('b','',link.a===chosen?'→ '+o.name:'← '+o.name),el('span','sc-seen',link.seen?'可见':'推测'));
  title.title=caption+' · '+link.label;block.append(title);
  if(!active)return block;
  const info=el('div','sc-edge');
  // 放映从实拍的两端起步。原片直接取自当前版本，文字仍能在下方独立阅读。
  const play=btn('',()=>immerse(true),'放映这一条关系，按住可看原画');
  play.id='at-trace';play.setAttribute('aria-label','入画 · '+caption);
  play.append(crop(find(link.a)),crop(find(link.b)),el('span','',link.label));
  info.append(play);
  info.append(el('p','',link.clue),el('p','sc-risk','单改风险　'+link.impact));
  const stat=el('div','sc-meta',(link.focus?'焦点间距 ':'标记间距 ')+link.distance+' px　·　灰度差 '+(link.delta>0?'+':'')+link.delta);
  stat.title=(link.focus?'取自这条关系的两个原图像素。':'取自物体标记附近的均色。')+'这是两点直线距离，灰度差为终点减去起点，不证明因果关系。';
  const more=btn('看另一端',()=>{choose(o.id);edge=link;render()});
  const one=find(link.a),two=find(link.b),regions=[frame(one,.065),frame(two,.065)],outer=cover(...regions);
  // 眼睛与面庞等包含关系没有两个独立保护区。明确标成同框，按一个完整外框预览与提交。
  const inside=regions.findIndex(b=>areaKey(b)===areaKey(outer));
  const joint=btn(inside<0?'联动重绘':'同框重绘',()=>{
   const words='同时调整'+one.name+'和'+two.name+'。'+(link.move||'保留两者之间的「'+link.label+'」关系。');
   if(inside>=0)return act('shared',inside?two:one,null,words,outer);
   act('pair',one,two,words,outer,regions);
  },inside<0?'预填两处。发送共同外接矩形，回图只修改两个亮框。':'两处有包含关系。预填一个选区，框内均可变化。');
  joint.id='at-link-edit';
  const actions=el('div','sc-actions');actions.append(more,joint);
  info.append(stat,actions);
  block.append(info);return block;
 }
 function cancelBox(){
  if(drawing)msg('');
  region=null;drawing=false;$('chosen-zone').hidden=true;
  pressed($('chart-area'),false);$('chart-area').textContent='框选细看';paint();
 }
 function examine(n){
  if(!state().ready||watching||running()||reviewBusy)return;
  const {W,H}=state(),[x,y,r,b]=frame(n,.16);
  const expand=(a,b,edge)=>{
   const size=Math.min(edge,Math.max(b-a,90)),start=clamp(Math.floor((a+b-size)/2),0,edge-size);
   return [start,start+size];
  };
  const [l,right]=expand(x,r,W),[t,bottom]=expand(y,b,H);
  if((right-l)*(bottom-t)>=W*H*.9||Math.min(right-l,bottom-t)<24)return msg('此对象占满画面，请点击框选细看，取其中一部分');
  dismissTour();drawing=true;hot='';
  pressed($('chart-area'),true);$('chart-area').textContent='取消框选';
  zone([l,t],[right-1,bottom-1]);zoneEnd();lens(region);
  msg('可以重新拖框，确认范围后再分析');
 }
 function zone(a,b){
  region=[Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0])+1,Math.max(a[1],b[1])+1];paint();
 }
 function zoneEnd(){
  if(!region||!state().live)return;
  const w=region[2]-region[0],h=region[3]-region[1];
  if(w<24||h<24||w*h>=state().W*state().H*.9){
   $('chosen-zone').hidden=true;
   msg('请框出至少 24 × 24 像素且小于整图 90% 的区域');
   region=null;paint();return;
  }
  const cached=details.some(d=>areaKey(d.region)===areaKey(region));
  $('zone-note').textContent=w+' × '+h+' px · '+(cached?'已记录，可直接查看':'只把此处裁片交给 Codex，不改图');
  $('zone-send').textContent=cached?'查看记录':'只看选区';
  $('chosen-zone').hidden=false;side.scrollTop=0;show(true);paint();
 }
 function changeScope(area){
  if(model)selections.set(key,{chosen,filter,edge:model.links.indexOf(edge)});
  dismissTour();cancelBox();msg('');key=areaKey(area);model=null;chosen='';stamp='';side.scrollTop=0;
  lens(area);show(true);paint();
 }
 function toggleTour(){
  if(tour){dismissTour();paint();return}
  if(!path().length)return;
  filter='全部';position=0;hot='';dismissTour();
  // 仅播放模型实际返回的视线路径，单次播放，到末端自动停。用户操作随时接管。
  const advance=()=>{
   if(!state().live||position>=path().length){dismissTour();return}
   choose(path()[position++],false,true);
   if(!reduced.matches)lens(frame(current(),.32),true);
   pressed($('chart-tour'),true);$('chart-tour').textContent='暂停 '+position+'/'+path().length;
   paint();
  };
  advance();tour=setInterval(advance,2800);
 }
 on('chart-tour',toggleTour);
 on('chart-area',()=>{
  dismissTour();
  if(drawing){cancelBox();show(true);msg('');return}
  drawing=true;pressed($('chart-area'),true);$('chart-area').textContent='取消框选';
  msg('在图上拖出想细看的位置');show(true);paint();
 });
 on('cancel-zone',()=>{cancelBox();show(true);msg('')});
 on('zone-send',()=>{
  if(!region||!state().ready)return;
  const saved=region;
  const cached=details.some(d=>areaKey(d.region)===areaKey(saved));
  changeScope(saved);if(!cached)request('detail',{box:saved});
 });
 on('understand',()=>{
  if(!key)request('scene');else if(data()?.state==='not_sent')request('detail',{box:data().region});
 });
 bind($('areas'),'change',()=>{const val=$('areas').value;changeScope(details.find(d=>areaKey(d.region)===val)?.region||null)});
 bind($('filters'),'click',e=>{const target=e.target.closest('[data-spectrum]');if(target)setFilter(target.dataset.spectrum)});
 on('back-node',()=>next(-1));on('next-node',()=>next(1));
 bind(rail,'wheel',e=>{if(Math.abs(e.deltaY)>Math.abs(e.deltaX)&&rail.scrollWidth>rail.clientWidth){e.preventDefault();rail.scrollLeft+=e.deltaY}});
 bind(document,'visibilitychange',()=>{if(document.hidden)dismissTour()});
 function hit(p,ratio){
  if(!model||drawing)return;
  const [x,y]=p;
  for(const slot of loupes){
   const [l,t,r,b]=slot.range;
   if(x>=l&&x<=r&&y>=t&&y<=b)return slot.node;
  }
  const nodes=available();
  let nearest=null,dist=12;
  for(const n of nodes){
   const anchor=focusPoint(n,drawnEdge);
   const distance=Math.hypot(anchor[0]-x,anchor[1]-y)*ratio;
   if(distance<dist){dist=distance;nearest=n}
  }
  if(nearest)return nearest;
  // 重叠时先给面积更小的部件机会，例如框住整个头部时仍能直接点选眼睛。
  const area=n=>(n.box[2]-n.box[0])*(n.box[3]-n.box[1]);
  return nodes.filter(n=>{const [l,t,r,b]=n.box;return x>=l&&y>=t&&x<r&&y<b}).sort((a,b)=>area(a)-area(b))[0];
 }
 function pick(p,ratio){const n=hit(p,ratio);if(n)choose(n.id)}
 function cursor(p,ratio){return drawing?'crosshair':hit(p,ratio)?'pointer':'grab'}
 // 绘制使用与原图同一组变换。只在视窗或选择发生变化时更新，读图轮询不会持续重播。
 const svg=(kind,props)=>{
  const s=document.createElementNS('http://www.w3.org/2000/svg',kind);
  for(const [k,v] of Object.entries(props))s.setAttribute(k,v);
  return s;
 };
 function draw({ratio,dx,dy,w,h,holding,flying}){
  const id=[stamp,step,filter,chosen,edge?.a,edge?.b,edge?.kind,hot,areaKey(region),drawing,holding,flying,position,!!tour,ratio,dx,dy,w,h].join('|');
  if(lastDraw===id)return;
  lastDraw=id;loupes=[];windowArea=[-dx/ratio,-dy/ratio,(w-dx)/ratio,(h-48-dy)/ratio];
  chart.hidden=!!holding||!model&&!region;
  if(chart.hidden)return;
  const paths=svg('svg',{width:w,height:h,viewBox:'0 0 '+w+' '+h}),frag=document.createDocumentFragment();
  frag.append(paths);
  const pt=p=>[dx+p[0]*ratio,dy+p[1]*ratio];
  const xy=node=>pt(focusPoint(node,drawnEdge));
  function ring(p,r,color,width=1,fill='none',cls=''){
   paths.append(svg('circle',{cx:p[0],cy:p[1],r,fill,stroke:color,'stroke-width':width,class:cls}));
  }
  if(drawing||!model){
   if(region){
    const [x,y]=pt(region),rw=(region[2]-region[0])*ratio,rh=(region[3]-region[1])*ratio;
    const area=el('div','sc-rect');Object.assign(area.style,{left:x+'px',top:y+'px',width:rw+'px',height:rh+'px'});frag.append(area);
   }
   chart.replaceChildren(frag);return;
  }
  // 保留实际送读的边界，放大和复位后都能分清哪些像素被观察过。
  if(model.region){
   const [x,y]=pt(model.region),rw=(model.region[2]-model.region[0])*ratio,rh=(model.region[3]-model.region[1])*ratio;
   const area=el('div','sc-rect sc-extent');
   Object.assign(area.style,{left:x+'px',top:y+'px',width:rw+'px',height:rh+'px'});frag.prepend(area);
  }
  const focus=current();if(!focus)return;
  const neighbors=new Map(),nodes=available();
  const active=model.links.filter(l=>matches(l)&&related(l));
  const onStage=p=>p[0]>0&&p[0]<w&&p[1]>0&&p[1]<h;
  function linkLine(from,to,color,inferred,emphasis){
   const [x,y]=from,[r,b]=to,d=Math.hypot(r-x,b-y);
   if(d<11)return;
   const f=Math.min(44,d*.11),cx=(r+x)/2-(b-y)/d*f,cy=(b+y)/2+(r-x)/d*f;
   const p='M '+x+' '+y+' Q '+cx+' '+cy+' '+r+' '+b;
   const line=svg('path',{d:p,fill:'none',stroke:color,'stroke-width':emphasis?1.65:1.05,
    'stroke-dasharray':inferred?'5 5':'none','stroke-linecap':'round',opacity:emphasis?.98:.62});
   paths.append(svg('path',{d:p,fill:'none',stroke:'#030912','stroke-width':3.6,opacity:.44}),line);
   if(emphasis&&d>36){
    const ax=.25*x+.5*cx+.25*r,ay=.25*y+.5*cy+.25*b;
    paths.append(svg('path',{d:'M -4 -4 L 1 0 L -4 4',fill:'none',stroke:color,'stroke-width':1.65,transform:'translate('+ax+','+ay+') rotate('+Math.atan2(b-y,r-x)*180/Math.PI+')'}));
    if(!flying&&!reduced.matches&&pulse!==step){
     const light=svg('circle',{r:2.4,fill:'#fff9e7'});
     light.append(svg('animateMotion',{path:p,dur:'.78s',repeatCount:1,fill:'freeze'}));paths.append(light);
    }
   }
  }
  // 多条关系可能指向同一个物件，优先保留当前关系，避免悬停把光影误切成叙事。
  const marked=hot&&edge&&peer(edge).id!==hot?active.find(l=>peer(l).id===hot)||edge:edge;
  drawnEdge=marked&&active.includes(marked)?marked:null;
  for(const l of active){
   const n=peer(l);
   if(!neighbors.has(n.id)||l===marked)neighbors.set(n.id,l);
  }
  if(tour&&position>1){
   const prev=find(path()[position-2]);if(prev)linkLine(xy(prev),xy(focus),'#fff0c6',false,true);
  }
  for(const l of neighbors.values()){
   if(l!==marked)linkLine(xy(find(l.a)),xy(find(l.b)),tones[l.kind],!l.seen,false);
  }
  if(marked&&active.includes(marked))linkLine(xy(find(marked.a)),xy(find(marked.b)),tones[marked.kind],!marked.seen,true);
  const color=marked?tones[marked.kind]:tones[filter];
  const main=xy(focus),other=marked&&active.includes(marked)?peer(marked):null;
  const split=other&&marked.focus?Math.hypot(...xy(other).map((v,i)=>v-main[i])):Infinity;
  const small=split<25;
  for(const n of nodes){
   const p=xy(n);if(!onStage(p))continue;
   const link=neighbors.get(n.id),lit=n===focus||n.id===hot||link===marked&&!!link;
   const ink=n===focus?color:link?tones[link.kind]:'#dbecff';
   if(small&&(n===focus||n===other)){
    ring(p,clamp(split*.31,2,5),ink,1.4,'none');continue;
   }
   ring(p,lit?7:link?4.5:3,lit?ink:link?ink:'#e1f0ff88',lit?1.6:1.15,'#041322b5');
   if(lit||link)ring(p,lit?2.5:1.65,ink,0,ink);
  }
  if(!small&&onStage(main)){
   ring(main,12,color+'70');
   if(!flying&&step!==pulse&&!reduced.matches)ring(main,12,color,.95,'none','sc-pulse');
  }
  // 移动中只投影坐标与关系。停稳后再取样和排字，避免连续重建放大镜。
  if(flying){chart.replaceChildren(frag);return}
  pulse=step;
  // 按优先级摆放标题，冲突时减去低优先级标题，不挪动原始标记。缩窄侧栏自动收敛为两个。
  const captions=[],used=new Set();
  const ctx=el('canvas').getContext('2d');ctx.font='12px "Microsoft YaHei UI",sans-serif';
  const points=nodes.map(xy);
  const mobile=tiny()||w<600;
  const {W,H,original}=state();
  // 竖图两侧有足够空位时展示原图双端细节。局部放大，保留整图，焦点坐标由同一标记换算。
  function inset(n,align,ink){
   const gap=align==='left'?dx:w-dx-W*ratio;
   const width=Math.min(mobile?115:215,Math.floor(gap)-(mobile?15:44),Math.floor((h-72)*.8));
   const limits=mobile?71:112;
   if(width<limits||!n||!onStage(xy(n)))return;
   const overlap=align==='left'?dx:dx+W*ratio;
   const height=Math.round(width*(mobile?.85:.78)),extra=mobile?27:53;
   const [x,y]=xy(n),ux=align==='left'?Math.round((gap-width)/2):Math.round(overlap+(gap-width)/2);
   const uy=clamp(Math.round(y-height*.5),14,h-height-extra-(mobile?48:72));
   if(uy<2)return;
   const tile=el('div','sc-loupe');tile.style.setProperty('--tone',ink);
   Object.assign(tile.style,{left:ux+'px',top:uy+'px',width:width+'px'});
   const c=el('canvas');c.width=width*2;c.height=height*2;
   const [a,b,r,t]=n.box,[px,py]=focusPoint(n,drawnEdge);
   const sample=drawnEdge?.focus_samples?.[n.id===drawnEdge.a?0:1]||n.sample;
   const sw=Math.min(W,H*width/height,Math.max(26,Math.min(320,Math.max(r-a,(t-b)*width/height)*1.54))),sh=sw*height/width;
   const sx=clamp(px-sw/2,0,W-sw),sy=clamp(py-sh/2,0,H-sh);
   c.getContext('2d').drawImage(original,sx,sy,sw,sh,0,0,c.width,c.height);
   tile.append(c,el('b','',n.name),el('span','',n.depth+'　·　灰度 '+sample.gray+'　'+sample.rgb.toUpperCase()));
   frag.append(tile);used.add(n.id);
   const ex=align==='left'?ux+width:ux,ey=uy+height*.5;
   paths.prepend(svg('path',{d:'M '+x+' '+y+' H '+overlap+' L '+ex+' '+ey,fill:'none',stroke:ink,opacity:.66,'stroke-width':1,'stroke-dasharray':'2 4'}));
   captions.push([ux,uy,ux+width,uy+height+extra]);
   loupes.push({node:n,range:[(ux-dx)/ratio,(uy-dy)/ratio,(ux+width-dx)/ratio,(uy+height+extra-dy)/ratio]});
  }
  const side=other&&xy(focus)[0]>xy(other)[0]?'right':'left';
  inset(focus,side,color);inset(other,side==='left'?'right':'left',color);
  function tag(n,main=false){
   if(!n||used.has(n.id)||captions.length>=(mobile?2:5))return;
   const p=xy(n);if(!onStage(p))return;
   let title=n.name;
   const max=mobile?104:153;
   while(ctx.measureText(title).width>max-24&&title.length>3)title=title.slice(0,-1);
   if(title!==n.name)title+='…';
   const tw=Math.ceil(ctx.measureText(title).width)+21,th=25;
   const link=neighbors.get(n.id),ink=main?color:link?tones[link.kind]:'#dcefff';
   const place=[[17,-34],[-tw-17,-34],[17,10],[-tw-17,10],[17,-13],[-tw-17,-13],[-tw/2,-49],[-tw/2,24]];
   const fits=(x,y)=>{
    if(x<5||x+tw>w-5||y<4||y+th>h-(mobile?44:61))return false;
    if(captions.some(a=>x<a[2]+6&&y<a[3]+5&&x+tw>a[0]-6&&y+th>a[1]-5))return false;
    return !points.some(q=>q[0]>=x-6&&q[0]<=x+tw+6&&q[1]>=y-5&&q[1]<=y+th+5);
   };
   for(const [a,b] of place){
    const x=Math.round(p[0]+a),y=Math.round(p[1]+b);
    if(!fits(x,y))continue;
    captions.push([x,y,x+tw,y+th]);used.add(n.id);
    const t=el('span','sc-tag',title);Object.assign(t.style,{left:x+'px',top:y+'px',maxWidth:tw+'px'});
    t.style.setProperty('--tone',ink);if(main)t.classList.add('sc-current');
    paths.prepend(svg('line',{x1:p[0],y1:p[1],x2:clamp(p[0],x+3,x+tw-3),y2:y+12,stroke:ink,opacity:.6,'stroke-width':1}));
    frag.append(t);return;
   }
  }
  tag(focus,true);tag(find(hot));if(marked&&active.includes(marked))tag(peer(marked));
  for(const id of neighbors.keys())tag(find(id));
  chart.replaceChildren(frag);
 }
 // 放映和编辑使用同一个版本，不为镜头另开工程。定位后才改变工作台的取景。
 const cinema=window.createSceneCinema({$,bind,on,btn,pressed,reduced,signal,tones,crop,state,
  land:(n,l)=>{
   if(!state().live||!find(n.id))return;
   if(!l||!matches(l))filter='全部';
   hot='';chosen=n.id;edge=l||null;step++;
   render(false,true);
   lens(l?cover(frame(find(l.a),.12),frame(find(l.b),.12)):frame(n,.24));
  }});
 function immerse(relation){
  if(!model||drawing)return;
  dismissTour();brake();hot='';paint();
  cinema.open({data:model,node:current(),edge,matches,relation});
 }
 on('immerse',()=>immerse(!!edge));
 return {enter,leave,reset,initial,draw,running,sync,failed,pick,cursor,zone,zoneEnd,next,pause:dismissTour,boxing:()=>drawing};
};
