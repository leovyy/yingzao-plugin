'use strict';
// 对话框只持有可丢弃的草图，写入时提交来源编号和变换，绝不接受任意文件路径。
window.openAtelier=function(bridge){
 const $=id=>document.getElementById('at-'+id),panel=document.getElementById('atelier');
 if(panel.open)return;
 const controller=new AbortController(),signal=controller.signal;
 const bind=(e,k,fn)=>e.addEventListener(k,fn,{signal});
 const on=(id,fn)=>bind($(id),'click',fn);
 const set=(id,value)=>$(id).textContent=value;
 const msg=s=>set('msg',s);
 const clamp=(v,l,h)=>Math.min(h,Math.max(l,v));
 const canvas=$('screen'),ctx=canvas.getContext('2d'),field=$('field');
 const pressed=(b,v)=>b.setAttribute('aria-pressed',String(v));
 const btn=(label,fn,title=label)=>{
  const b=document.createElement('button');b.textContent=label;b.title=title;b.onclick=fn;return b;
 };
 const url=id=>new URL('api/file/'+encodeURIComponent(id),bridge.root).href;
 const img=async src=>{const im=new Image();im.src=src;await im.decode();return im};
 const versions=()=>bridge.snapshot()?.versions||{};
 let base,revision,W,H,ratio=1,zoom=1,tx=0,ty=0,dx=0,dy=0,scene,original,tab='layers',mode='move';
 let seq=0,serial=0,pending=false,preview=null,proof=null,matte=null,hover=null,target='box',box=bridge.box;
 let history=[],future=[],stack=[],pick=0,dirty=false,drag=null,holding=false,space=false,raf=0,nav=new Map();
 let points=[],strokes=[],marks=[],lastJobs='',armed=false;
 const reduced=matchMedia('(prefers-reduced-motion: reduce)');
 const item=()=>stack[pick],ready=()=>!!original&&!pending;
 const editable=()=>ready()&&item()&&!item().locked;
 const notice=(txt)=>{set('busy',txt);$('busy').hidden=!txt;panel.toggleAttribute('aria-busy',!!txt)};
 const tell=(e)=>msg(e?.message||'请核对当前版本');
 const at=(e)=>{const r=canvas.getBoundingClientRect();return [(e.clientX-r.left-dx)/ratio,(e.clientY-r.top-dy)/ratio]};
 const limit=([x,y])=>[clamp(Math.round(x),0,W-1),clamp(Math.round(y),0,H-1)];
 const rangeFields=[['scale','缩放',1,400,'%'],['angle','旋转',-180,180,'°'],['opacity','透明度',0,100,'%'],['tint','染色强度',0,100,'%']];
 const actionText={map:'点选标记看联系 · 拖动画面平移 · 按住原稿隐藏连线',smart:'输入一句话，按 Enter 开始 · 也可拖动画面改成手动框选',review:'悬停建议查看取景 · 点击预填重绘指令，确认后才生图',move:'拖动对象移动 · 四角缩放 · 滚轮放大 · 空格平移',pick:'点选主体，也可先框选再补点',exclude:'点选要排除的背景',brush:'涂抹补回边缘',erase:'涂抹擦除边缘',area:'拖动绘制矩形选区'};
 // 选区提示只覆盖预览，不写入画布像素。导演建议和自动定位共用原图坐标。
 // 联动选区与当前框绑定。改画、换版本、回退都会解除旧的保护范围。
 let linked=null,lastOfferBox=null;
 const activePair=()=>linked&&box===linked.outer&&target==='box'?linked.regions:null;
 let focusIndex=-1,jobFrame=null,borrowedIdea='',localCue='',scaleMode='whole',backdrop=0;
 let parentImage=null,comparison=null,zoomHome=null,fine=false,proposedPlate='',plateAuto=false,normalSoft=1;
 function frame(){
  const r0=director.review?.result;
  // 金框标示视觉模型实际观察的部位。与可执行建议框、蒙版和真实像素测量分开。
  const observe=focusIndex===-2||focusIndex===-1&&$('observe')?.getAttribute('aria-pressed')==='true';
  const card=observe?{title:'成片观察 · 估计位置',box:r0?.observed_box}:r0?.ideas?.[focusIndex];
  // 已提交的定位框优先，浏览方案只预览位置，不替换正在执行的请求。
  const working=tab==='paint'&&target==='smart'&&!!jobFrame;
  const previewIdea=tab==='director'||(tab==='paint'&&!sending&&focusIndex>=0);
  const rect=working?jobFrame:previewIdea?card?.box:null;
  const element=$('framing');
  element.hidden=!(rect&&original&&!preview&&!holding&&!dirty);
  if(element.hidden)return;
  const [x,y,r,b]=rect;
  element.style.left=(dx+x*ratio)+'px';element.style.top=(dy+y*ratio)+'px';
  element.style.width=((r-x)*ratio)+'px';element.style.height=((b-y)*ratio)+'px';
  element.firstElementChild.textContent=!working?card.title:'已定位 · '+(r-x)+' × '+(b-y);
  element.classList.toggle('inside',dy+y*ratio<30);element.classList.toggle('working',working);
 }
 function focusIdea(i){
  focusIndex=i;paint();
  for(const list of [$('notes').querySelectorAll('.at-idea'),$('cuts').children])
   Array.from(list).forEach((el,j)=>el.classList.toggle('at-in-view',i===j));
 }
 function deck(){
  // 重绘接续本版的真实取景。未审阅时让画面占满可用空间，不混入通用调色方案。
  const writing=tab==='paint',mapping=tab==='map',show=!!((tab==='director'||writing)&&$('cuts').childElementCount);
  panel.querySelector('.at-caption').hidden=mapping;
  $('reel').hidden=!mapping;
  $('options').hidden=show||writing||mapping||tab==='director';$('cuts').hidden=!show;
  // 全幅构思与局部描述互不覆盖，重开后在导演和重绘页仍可读到。
  const fullOnly=writing||tab==='director';
  for(const item of $('stories').children)item.hidden=fullOnly&&!item.hasAttribute('data-full');
  $('stories').hidden=!$('stories').querySelector('button:not([hidden])');
  set('focus',show?'原图取景　·　点选尝试方向':tab==='director'?'以原作为准，保留也是一种选择':writing?'描述一处变化，或在画面上框选':localCue);
  panel.dataset.atelierTab=tab;
 }
 function wireIdea(node,i){
  // 鼠标和键盘都能预看，悬停既不改选区也不发模型请求。
  node.onpointerenter=node.onfocus=()=>focusIdea(i);
  node.onpointerleave=node.onblur=()=>{if(focusIndex===i)focusIdea(-1)};
 }
 function ideaCard(idea,i,act){
  const b=btn('',act,idea.prompt),label=document.createElement('span'),crop=document.createElement('canvas');
  b.className='at-shot';
  const [x,y,r,bottom]=idea.box||[0,0,W,H],cx=(x+r)/2,cy=(y+bottom)/2;
  // 缩略图只取当前已验证图像，扩一点环境，避免局部取景切掉承接关系。
  const width=Math.min(W,Math.max((r-x)*1.25,(bottom-y)*2.15));
  const height=Math.min(H,Math.max(width/2.65,(bottom-y)*1.16));
  crop.width=Math.min(840,Math.round(width));crop.height=Math.max(1,Math.round(crop.width*height/width));
  crop.getContext('2d').drawImage(original,clamp(cx-width/2,0,W-width),clamp(cy-height/2,0,H-height),
     width,height,0,0,crop.width,crop.height);
  label.textContent=String(i+1).padStart(2,'0')+'　'+ideaLabel(idea);
  b.append(crop,label);wireIdea(b,i);$('cuts').append(b);
 }
 // 回图只和它自己的父版比较；异步图像到达时再次检查版本，防止串图。
 let zoneView=null;
 async function prepareDuel(row,turn){
  const parent=versions()[row.parent];
  $('check').querySelector('.ac-target')?.remove();
  parentImage=comparison=zoneView=zoomHome=null;$('zones').replaceChildren();$('zones').hidden=true;$('check').hidden=true;set('fit-change','放大这一处');
  if(!row.paint_box||!parent?.preview||parent.size.join()!==row.size.join())return;
  try{
   const older=await img(url(parent.preview));
   if(turn!==seq||signal.aborted)return;
   parentImage=older;comparison=row.paint_box.slice();$('wipe').value=43;
   const impact=row.impact||inspectEarlier(older,original,comparison);
   $('check').hidden=false;
   const facts=row.outside_changed===0?'选区外 0 像素变化':'此版未记录保护区';
   set('impact',impact?.subtle?'变化偏轻，建议放大核对　·　'+facts:facts+'　·　拖动对比');
   $('impact').classList.toggle('subtle',!!impact?.subtle);
   if(row.review_target){
    // 保护区零变化只证明选区边界。艺术目标仍要在回图和原稿之间重新检查。
    const goal=row.review_target,area=textNode('div','','ac-target');
    area.append(textNode('strong',goal.rewritten?'回图复核 · 已改写描述':'回图复核'),
     textNode('p',goal.test),textNode('p','保留　'+goal.protect));
    $('impact').after(area);
   }
   // 单独查看一端时只切换比对窗口，不改变导演审阅的原始范围或编辑选区。
   if(row.paint_regions?.length===2&&row.region_changes?.length===2){
    const bar=$('zones'),counts=row.region_changes,boxes=[comparison,...row.paint_regions];
    bar.hidden=false;
    const select=i=>{
     zoneView=i===0?null:boxes[i];
     for(const [k,b] of Array.from(bar.children).entries())pressed(b,k===i);
     const detail=i===0?counts.join(' / ')+' 像素变化':counts[i-1]+' 像素变化';
     set('impact',detail+'　·　'+facts);
     if(zoomHome){
      const last=zoomHome;
      chartLens(boxes[i]);zoomHome=last;set('fit-change','回到全景');
     }
     drawDuel();
    };
    for(const [i,label] of ['联动全景','第一处','第二处'].entries()){
     const b=btn(label,()=>select(i),'查看'+label+'的回图与上版');bar.append(b);
    }
    select(0);
   }
   drawDuel();drawReviewPair();update();paint();
  }catch(e){if(turn===seq)msg('上版预览暂不可用，原图仍保留')}
 }
 function inspectEarlier(before,after,rect){
  // 旧版本没有可见度记录。仅在本地按小条带读取差值，避免复制整张大图。
  const [x,y,r,b]=rect,w=r-x,threshold=Math.max(4,w*(b-y)*.001);
  const temp=document.createElement('canvas');temp.width=w;temp.height=Math.min(64,b-y);
  const g=temp.getContext('2d',{willReadFrequently:true});let hits=0;
  for(let top=y;top<b;top+=temp.height){
   const h=Math.min(temp.height,b-top);
   const slice=im=>{g.clearRect(0,0,w,h);g.drawImage(im,x,top,w,h,0,0,w,h);return g.getImageData(0,0,w,h).data};
   const a=slice(before),c=slice(after);
   for(let q=0;q<a.length;q+=4){
    if(Math.max(Math.abs(a[q]-c[q]),Math.abs(a[q+1]-c[q+1]),Math.abs(a[q+2]-c[q+2]),Math.abs(a[q+3]-c[q+3]))>20&&++hits>=threshold)
     return {subtle:false};
   }
  }
  return {subtle:true};
 }
 function drawDuel(){
  if(!comparison||!parentImage||!original)return;
  const [x,y,r,b]=zoneView||comparison;
  const surface=$('duel'),g=surface.getContext('2d'),sw=r-x,sh=b-y;
  const width=640,height=300,fraction=Number($('wipe').value)/100;
  const z=Math.min(width/sw,height/sh),w=sw*z,h=sh*z,l=(width-w)/2,t=(height-h)/2;
  surface.width=width;surface.height=height;
  g.drawImage(original,x,y,sw,sh,l,t,w,h);
  g.save();g.beginPath();g.rect(0,0,width*fraction,height);g.clip();
  g.drawImage(parentImage,x,y,sw,sh,l,t,w,h);g.restore();
  g.fillStyle='#ffe3af';g.fillRect(Math.round(width*fraction)-1,0,2,height);
 }
 bind($('wipe'),'input',drawDuel);
 on('fit-change',()=>fitRegion(zoneView||comparison,'fit-change'));
 on('inspect-cut',()=>fitRegion(matte?.box,'inspect-cut'));
 function fitRegion(region,key){
  if(!ready()||!region)return;
  brake();
  if(zoomHome){[zoom,tx,ty]=zoomHome;zoomHome=null;set('fit-change','放大这一处');set('inspect-cut','放大主体')}
  else{
   const w=field.clientWidth,h=field.clientHeight,[x,y,r,b]=region;
   const factor=Math.min((w-36)/W,(h-94)/H);
   if(factor<=0)return;
   zoomHome=[zoom,tx,ty];zoom=clamp(Math.min(w*.68/(r-x),h*.58/(b-y))/factor,1,8);
   tx=(W-x-r)*.5*factor*zoom;ty=(H-y-b)*.5*factor*zoom;set(key,'回到全景');
  }
  paint();
 }
 function selectLevel(next){
  if(!ready())return;
  scaleMode=next;
  pressed($('whole'),next==='whole');pressed($('part'),next==='part');
  set('level-tip',next==='whole'?'点选或框住主体，自动检查容易遗漏的细节。':'在要保留的细节上点一下，或框选，范围不会向框外扩展。');
  if(box||points.length||fine)analyze();
  else if(next==='part'){clearMatte();changeMode('pick');render();msg('在画面上点选想单独拆出的部分')}
 }
 on('part',()=>selectLevel('part'));on('whole',()=>selectLevel('whole'));
 on('ground',()=>{
  backdrop=(backdrop+1)%3;
  $('mask').parentElement.dataset.base=String(backdrop);
  set('ground',['换底检查','白底','黑底'][backdrop]);paint();
 });
 function changeMode(m){
  mode=m;canvas.dataset.mode=m;
  panel.querySelectorAll('[data-mode]:is(button)').forEach(b=>pressed(b,b.dataset.mode===m));
  set('tip',actionText[m]);paint();
 }
 function section(name){
  brake();
  // 联动外框在两处之外还包含保护像素，不可把它当作单个抠图选区。
  if(name==='cut'&&activePair()){box=null;linked=null;msg('已保留描述，切换主体分离后请重新选择对象')}
  if(tab==='map'&&name!=='map')chart.leave();
  tab=name;focusIdea(-1);deck();
  panel.querySelector('.at-side').scrollTop=0;
  if(name==='paint'&&!box&&target==='box')target='smart';
  for(const key of ['layers','cut','paint','director','map'])$(key).hidden=key!==name;
  panel.querySelectorAll('[data-tab]').forEach(b=>pressed(b,b.dataset.tab===name));
  if(!reduced.matches)$(name).animate([{opacity:0,transform:'translateY(8px)'},{opacity:1,transform:'none'}],{duration:250});
  for(const control of panel.querySelectorAll('#at-modes button[data-mode]'))control.hidden=name==='map';
  if(tab==='map'){changeMode('map');chart.enter()}
  else if(tab==='paint')scope(target);
  else changeMode(tab==='cut'?'pick':tab==='director'?'review':'move');
  update();
 }
 function scope(m){
  // 离开联动选区时不能遗留外接矩形，否则切回框选会误改中间的保护区域。
  if(linked&&m!=='box'&&box===linked.outer)box=null;
  if(m!=='box'||box!==linked?.outer)linked=null;
  target=m;pressed($('smart'),m==='smart');pressed($('obj'),m==='obj');pressed($('rect'),m==='box');
  set('target',m==='smart'?'Codex 先看整张图定位，再只重绘目标区域。':m==='obj'?'使用「'+(item()?.name||'')+'」的可见轮廓':box?'选区 '+(box[2]-box[0])+' × '+(box[3]-box[1])+' px':'请在画面上框出要改变的区域。');
  if(activePair())set('target','双区联动 · 仅改亮框内两处，中间区域只作参考');
  changeMode(m==='obj'?'move':m==='smart'?'smart':'area');update();
 }
 function snapshot(){return {stack:stack.map(x=>({...x})),pick,dirty}}
 function remember(){
  history.push(snapshot());if(history.length>45)history.shift();
  future=[];dirty=true;preview=null;proof=null;armed=false;
 }
 function restore(from,to){
  to.push(snapshot());const old=from.pop();stack=old.stack;dirty=old.dirty;pick=old.pick;
  preview=proof=null;render();msg('已回到上一步');
 }
 function clearMatte(){matte=null;points=[];strokes=[];marks=[];serial++;$('mask').hidden=true;$('split').disabled=true;set('model','')}
 const discard=()=>{
  if(!dirty&&!$('brief').value.trim()&&!marks.length)return true;
  if(armed)return true;
  armed=true;msg('还有未保存的操作。再次点击将放弃草稿。');return false;
 };
 function update(){
  const row=versions()[base];
  $('save').disabled=!dirty||pending;
  $('focus-layer').disabled=!ready()||!item()?.visible;
  $('undo').disabled=pending||!(marks.length||history.length||box||row?.parent);
  $('redo').disabled=pending||!(future.length||nav.has(base));
  $('remove').disabled=tab==='map'||pending||!(marks.length||dirty||box||row?.parent||editable()&&stack.length>1);
  set('remove',marks.length||box?'清除选区':editable()&&stack.length>1?'删除图层':'删除修改');
  $('submit').disabled=sending||pending||dirty||!$('brief').value.trim()||target==='box'&&!box;
  $('split').disabled=pending||!matte||dirty;
  $('last').disabled=!marks.length||pending;
  for(const k of ['history','soft','radius','label','plate','empty'])$(k).disabled=pending;
  $('save').title=dirty?'保存当前图层':'移动、调色或调整图层后可以保存';
  $('auto').disabled=$('find').disabled=pending||dirty;
  $('brief').readOnly=pending;
  $('auto-read').disabled=$('paired').disabled=pending;
  $('part').disabled=$('whole').disabled=pending||dirty;
  $('ground').disabled=$('inspect-cut').disabled=!matte;
  $('estimate').disabled=$('fine').disabled=$('noise').disabled=pending||dirty;
  $('plate').disabled=pending||dirty;
  $('check').hidden=dirty||!parentImage;
  const showingParent=parentImage&&!dirty&&!preview&&(tab==='layers'||tab==='director');
  $('compare').title=showingParent?'按住查看重绘前的上版':'按住查看当前版本的原稿';
  $('compare').lastChild.textContent=showingParent?'上版':'原稿';
 }
 async function step(redo){
  if(!ready())return;
  if(!redo&&marks.length){backMark();return}
  if(!redo&&box){box=null;clearMatte();if(tab==='paint')scope('box');render();return}
  if(redo?future.length:history.length){restore(redo?future:history,redo?history:future);return}
  const id=redo?nav.get(base):versions()[base]?.parent;
  if(id&&discard()){if(!redo)nav.set(id,base);await commit('select',{base:id})}
 }
 function dismiss(more){
  if(pending&&panel.dataset.saving==='yes')return msg('正在保存，请稍候');
  if(!discard())return;
  panel.close();if(!more)bridge.close();
 }
 // 变换按原始图层像素等比换算，避免滑块的整数百分比误差累积到精确尺寸。
 function showExtent(l){
  for(const [id,n] of [['width',l.im.naturalWidth],['height',l.im.naturalHeight]]){
   const input=$(id);
   input.disabled=!editable();input.value=+(n*l.scale/100).toFixed(2);
   input.min=n/100;input.max=4*n;
  }
 }
 for(const id of ['width','height']){
  const input=$(id);
  bind(input,'keydown',e=>{
   if(e.isComposing)return;
   if(e.key==='Enter'){e.preventDefault();input.blur()}
   else if(e.key==='Escape'){e.preventDefault();showExtent(item());input.blur()}
  });
  bind(input,'change',()=>{
   if(!editable())return;
   const l=item(),n=id==='width'?l.im.naturalWidth:l.im.naturalHeight;
   if(!input.value||!input.validity.valid){
    showExtent(l);return msg('等比尺寸范围为 '+n/100+' 至 '+4*n+' px');
   }
   if(input.valueAsNumber===+(n*l.scale/100).toFixed(2))return;
   remember();l.scale=clamp(input.valueAsNumber*100/n,1,400);render();
   msg('已等比缩放到 '+$('width').value+' × '+$('height').value+' px');
  });
 }
 function render(){
  const list=$('list');list.replaceChildren();
  stack.forEach((l,i)=>{
   const row=document.createElement('div');row.className='at-layer';row.classList.toggle('chosen',i===pick);
   const icon=new Image();icon.src=l.im.src;icon.alt='';
   const name=btn(l.name,()=>{pick=i;render()});name.prepend(icon);name.className='at-select';
   const toggle=(k)=>{if(!ready())return;remember();l[k]=!l[k];render()};
   const eye=btn(l.visible?'◉':'○',()=>toggle('visible'),l.visible?'隐藏':'显示');
   const lock=btn(l.locked?'锁定':'自由',()=>toggle('locked'),l.locked?'解锁':'锁定');lock.className='at-lock';
   row.append(eye,name,lock);list.prepend(row);
  });
  set('count',stack.length+' 层');$('count').title='从上到下叠放';
  const it=item();
  if(!it)return;
  showExtent(it);
  for(const id of ['name','x','y','color',...rangeFields.map(x=>x[0])]){
   $(id).value=(id==='x'||id==='y')?Math.round(it[id]*10)/10:it[id];
   $(id).disabled=!editable();
   if($(id).type==='range')$(id).nextElementSibling.value=(+it[id].toFixed(2))+rangeFields.find(x=>x[0]===id)[4];
  }
  for(const id of ['up','down','mirror','drop','clear'])$(id).disabled=!editable();
  $('copy').disabled=pending||stack.length>=24;
  $('up').disabled||=pick===stack.length-1;$('down').disabled||=pick===0;$('drop').disabled||=stack.length<=1;
  $('add').disabled=pending||stack.length>=24;
  update();paint();
 }
 function backing(frame){
  // 与服务端采用相同的原位判断。离开原位时展示干净底片，防止旧光晕留在原处。
  const t=frame.cover;
  if(!t)return frame.im;
  const fg=stack.find(x=>x.id===t.id);
  if(!fg?.visible||fg.x!==t.x||fg.y!==t.y||fg.opacity<100||fg.scale!==100||fg.angle||fg.flip)return frame.im;
  if(frame.im.backing?.owner===fg.im)return frame.im.backing.canvas;
  const sheet=document.createElement('canvas'),g=sheet.getContext('2d');
  sheet.width=frame.im.naturalWidth;sheet.height=frame.im.naturalHeight;
  g.drawImage(fg.im,...t.offset);
  const mask=g.getImageData(0,0,sheet.width,sheet.height);
  for(let j=3;j<mask.data.length;j+=4)if(mask.data[j])mask.data[j]=255;
  g.putImageData(mask,0,0);g.globalCompositeOperation='source-in';g.drawImage(frame.im,0,0);
  frame.im.backing={owner:fg.im,canvas:sheet};return sheet;
 }
 function source(frame){
  const picture=backing(frame);
  if(!frame.tint)return picture;
  // 染色查表与服务端中间色一致，缓存单个对象避免拖动时反复读像素。
  const key=frame.color+':'+frame.tint;
  if(picture.dyed?.key===key)return picture.dyed.sheet;
  const sheet=document.createElement('canvas'),c=sheet.getContext('2d');
  sheet.width=frame.im.naturalWidth;sheet.height=frame.im.naturalHeight;
  c.drawImage(picture,0,0);
  const data=c.getImageData(0,0,sheet.width,sheet.height),a=data.data;
  const rgb=frame.color.slice(1).match(/../g).map(s=>parseInt(s,16));
  for(let j=0;j<a.length;j+=4){
   const y=Math.round(.299*a[j]+.587*a[j+1]+.114*a[j+2]);
   for(let c=0;c<3;c++){
    const v=y<=127?rgb[c]*y/127:rgb[c]+(255-rgb[c])*(y-127)/128;
    a[j+c]+=(v-a[j+c])*frame.tint/100;
   }
  }
  c.putImageData(data,0,0);picture.dyed={key,sheet};return sheet;
 }
 function paint(){if(!raf)raf=requestAnimationFrame(draw)}
 function draw(){
  raf=0;if(!original||!panel.open)return;
  glide();
  const w=field.clientWidth,h=field.clientHeight,d=Math.min(2,window.devicePixelRatio||1);
  if(canvas.width!==Math.round(w*d)||canvas.height!==Math.round(h*d)){canvas.width=Math.round(w*d);canvas.height=Math.round(h*d)}
  ratio=Math.min((w-36)/W,(h-94)/H)*zoom;if(ratio<=0)return;
  dx=(w-W*ratio)/2+tx;dy=(h-H*ratio-40)/2+ty;
  ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);
  if(matte&&tab==='cut'&&backdrop&&!holding&&!preview){
   ctx.fillStyle=backdrop===1?'#fcfcfa':'#030508';ctx.fillRect(0,0,w,h);
  }
  ctx.save();ctx.translate(dx,dy);ctx.scale(ratio,ratio);
  ctx.beginPath();ctx.rect(0,0,W,H);ctx.clip();
  if(tab==='map'&&!dirty)ctx.drawImage(original,0,0,W,H);
  else if(holding||preview)ctx.drawImage(holding?(parentImage&&!dirty&&!preview&&(tab==='layers'||tab==='director')?parentImage:original):preview,0,0,W,H);
  else for(const l of stack){
   if(!l.visible)continue;
   ctx.save();ctx.globalAlpha=l.opacity/100;ctx.translate(l.x,l.y);ctx.rotate(l.angle*Math.PI/180);
   ctx.scale((l.flip?-1:1)*l.scale/100,l.scale/100);
   ctx.drawImage(source(l),-l.im.naturalWidth/2,-l.im.naturalHeight/2);ctx.restore();
  }
  if(!holding&&!preview){
   if(matte&&tab==='cut'){
    const [x,y,r,b]=matte.box;
    // 换底时画布也展示真实透明度，不让原图或发光描边掩盖残色。
    ctx.fillStyle=['rgba(4,9,20,.76)','#fcfcfa','#030508'][backdrop];ctx.fillRect(0,0,W,H);
    ctx.drawImage(matte.im,x,y,r-x,b-y);
   }
   if(box&&(tab==='cut'||tab==='paint'&&target==='box')){
    // 奇偶填充时把交集额外计一次，重叠部分也只显示原图。只在显示层压暗保护区。
    const boxes=tab==='paint'&&activePair()||[box];
    const shade=new Path2D();shade.rect(0,0,W,H);
    if(boxes.length===2){
     const [[a,b,c,d],[e,f,g,h]]=boxes,l=Math.max(a,e),t=Math.max(b,f),r=Math.min(c,g),v=Math.min(d,h);
     if(r>l&&v>t)shade.rect(l,t,r-l,v-t);
    }
    for(const [x,y,r,b] of boxes)shade.rect(x,y,r-x,b-y);
    ctx.fillStyle='rgba(2,8,16,.50)';ctx.fill(shade,'evenodd');
    ctx.lineWidth=1.4/ratio;ctx.strokeStyle='#aff7ff';
    for(const [x,y,r,b] of boxes)ctx.strokeRect(x,y,r-x,b-y);
   }
   if(tab==='cut'){
    for(const [x,y,on] of points){
     ctx.beginPath();ctx.arc(x,y,6/ratio,0,Math.PI*2);
     ctx.fillStyle=on?'#7cf3cf':'#ff726b';ctx.fill();ctx.strokeStyle='#fff';ctx.lineWidth=1.5/ratio;ctx.stroke();
    }
    if(drag?.stroke){
     const st=drag.stroke;ctx.beginPath();st.path.forEach(p=>ctx.lineTo(...p));ctx.strokeStyle=st.keep?'#8bffcea8':'#ff766aa8';ctx.lineWidth=st.radius*2;ctx.lineCap='round';ctx.stroke();
    }
    if(hover&&['erase','brush'].includes(mode)){ctx.beginPath();ctx.arc(...hover,+$('radius').value,0,2*Math.PI);ctx.strokeStyle='white';ctx.lineWidth=1.5/ratio;ctx.stroke()}
   }
  }
  ctx.restore();
  const l=item();
  if(l?.visible&&!holding&&!preview&&(mode==='move'&&(!l.locked||target==='obj'&&tab==='paint'))){
   ctx.save();ctx.translate(dx+l.x*ratio,dy+l.y*ratio);ctx.rotate(l.angle*Math.PI/180);
   const u=l.im.naturalWidth*l.scale/200*ratio,v=l.im.naturalHeight*l.scale/200*ratio;
   ctx.shadowColor='#070d16';ctx.shadowBlur=3;ctx.lineWidth=1.3;ctx.strokeStyle='#b5f1ff';ctx.fillStyle='#effdff';
   ctx.strokeRect(-u,-v,u*2,v*2);
   for(const x of [-u,u])for(const y of [-v,v])ctx.fillRect(x-3.5,y-3.5,7,7);
   ctx.restore();
  }
  if(tab==='map')chart.draw({ratio,dx,dy,w,h,flying:!!travel,holding:holding||!!preview});
  frame();set('zoom',Math.round(zoom*100)+'%');
 }
 function local(l,[x,y]){
  const a=l.angle*Math.PI/180,b=100/l.scale;
  return [((x-l.x)*Math.cos(a)+(y-l.y)*Math.sin(a))*b*(l.flip?-1:1)+l.im.naturalWidth/2,
          ((y-l.y)*Math.cos(a)-(x-l.x)*Math.sin(a))*b+l.im.naturalHeight/2];
 }
 const probe=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
 function hit(p){
  for(let i=stack.length-1;i>=0;i--){
   const l=stack[i];if(!l.visible||l.locked||!l.opacity)continue;
   const [x,y]=local(l,p);
   if(x>=0&&y>=0&&x<l.im.naturalWidth&&y<l.im.naturalHeight){
    probe.clearRect(0,0,1,1);probe.drawImage(l.im,Math.floor(x),Math.floor(y),1,1,0,0,1,1);
    if(probe.getImageData(0,0,1,1).data[3]>16)return i;
   }
  }
  return -1;
 }
 function grips(l,p){
  if(!l||l.locked||!l.visible)return false;
  const [x,y]=local(l,p),h=1200/ratio/l.scale;
  return Math.min(Math.abs(x),Math.abs(l.im.naturalWidth-x))<h&&Math.min(Math.abs(y),Math.abs(l.im.naturalHeight-y))<h;
 }


 // 预览只读，响应只允许更新发起时的图像；切换版本后旧结果作废。
 async function analyze(){
  if(!ready()||dirty)return;
  const stamp=++serial;matte=null;pending=true;update();notice('正在本机识别轮廓…');
  const spec={base,scope:scaleMode,points,strokes,feather:+$('soft').value,...(box?{box}:{})};
  // 无底片时不发空版本号。预览与提交使用同一组模式、范围和阈值。
  if(fine)Object.assign(spec,{fine:true,...($('plate').value?{target:$('plate').value}:{}),matte_floor:+$('noise').value});
  try{
   const data=await bridge.read({op:'isolate',...spec});
   const im=await img('data:image/png;base64,'+data.cutout);
   if(stamp!==serial||signal.aborted)return;
   matte={...data,im,spec};$('mask').src=im.src;$('mask').hidden=false;
   const [x,y,r,b]=matte.box;
   set('model',(!fine&&!box&&!points.length?'多尺度校验 · ':'')+matte.engine+'　'+(r-x)+' × '+(b-y)+' px');
   msg(fine?spec.target?'已提取底片差异，可换底检查细丝':'已估算底色，换底检查细丝与杂边':'检查轮廓后，可用画笔修边');
  }catch(e){tell(e);$('mask').hidden=true;set('model','可换一处前景点重试')}
  finally{if(!signal.aborted){pending=false;notice('');render()}}
 }
 async function auto(){
  if(!ready()||dirty)return;
  if(fine)enableFine(false);
  box=null;clearMatte();section('cut');selectLevel('whole');await analyze();
 }
 function backMark(){
  if(!ready())return;
  if(marks.pop()==='point')points.pop();else strokes.pop();
  analyze();
 }
 // 每张作品使用独立的读取序号。回包过期、切换版本或关闭编辑器均不会改动新画面。
 const liveStates={reconnecting:'网络波动，正在重新检查 Codex 连接…',locating:'正在画面中寻找目标…',connecting:'检查 Codex 连接…',reading:'正在看原图，分析构图和光线…',painting:'正在重绘选区…',saving:'正在核对保护区…'};
 let smartText='',director={},tick=0,checking=0,seenReview='',autoBase='',sending=false,follow='',footprint='';
 // 重连只沿用原稿与原票号。输入新句子、切换选区后不能让晚到的回图覆盖当前操作。
 function continueDraft(key,info){
  if(sending||!ready())return;
  if(dirty||marks.length)return msg('先保存对象变动或清空选区标记，再继续这份草案');
  const retry=info.retry_locate;
  const text=$('brief').value;
  smartText=text.trim()&&text.trim()===(retry?.intent||info.draft_intent||'').trim()?text:'';
  return retry?checkDirector('locate',{ticket:key,intent:retry.intent,feather:retry.feather})
              :checkDirector('paint',{ticket:key});
 }
 function showJobs(){
  const data=bridge.snapshot();if(!data)return;
  const rows=new Map(Object.entries(data.redraws||{}).filter(([,r])=>r.base===base));
  for(const [key,info] of Object.entries(director.paints||{})){
   if(!rows.has(key))rows.set(key,{box:info.box});
  }
  const stamp=JSON.stringify([Array.from(rows),director.paints,follow]);if(lastJobs===stamp)return;lastJobs=stamp;
  $('jobs').replaceChildren();$('older').replaceChildren();
  let older=0;
  for(const [key,r] of Array.from(rows).reverse()){
   const info=director.paints?.[key]||{},result=info.result;
   const done=result?.version||r.version,live=liveStates[info.state];
   // 刷新页面后，待处理草案继续出现在主面板。历史折叠区只容纳无需立即处理的项目。
   // 自动定位生成的草案可能比项目快照先返回，服务端已核对的原句也能识别待发送状态。
   const offerPaint=typeof info.draft_intent==='string'||!info.state&&r.status==='awaiting_handoff';
   const pendingText=info.retry_locate?.intent||info.draft_intent;
   const current=live||key===follow||!!info.offer||!done&&(offerPaint||info.retry_locate)||info.resumable;
   const group=document.createElement('div'),text=document.createElement('p');
   group.className='at-receipt';
   const number=done?Object.keys(versions()).indexOf(done)+1:0;
   const name=number?'V'+String(number).padStart(2,'0')+'　':'';
   text.className=live?'at-working':'';
   text.textContent=done?name+(result?.region_changes?.length===2?result.region_changes.join(' / ')+' 像素变化 · ':'')+(result?.outside===0?'选区外 0 像素变化':'已保存回图'):
    live||info.message||({awaiting_handoff:'草案已保留',prepared:'已交给宿主',receiving:'正在接收',received:'待归档'}[r.status]||'正在读取');
   if(pendingText&&!done&&!live){
    const subject=document.createElement('p');
    subject.className='at-draft';subject.textContent=pendingText;subject.title=pendingText;
    group.classList.add('at-unsent');group.append(subject);
   }
   group.append(text);
   if(live){
    const track=document.createElement('div');
    track.className='at-progress';
    const step=({locating:0,connecting:info.box?1:0,painting:1,saving:2})[info.state]??0;
    ['定位','重绘','核验'].forEach((title,i)=>{
     const node=document.createElement('span');node.textContent=title;
     node.className=i<step?'passed':i===step?'now':'';track.append(node);
    });group.append(track);
   }
   if(info.offer){
    const suggestion=info.offer;
    // 推测出的第二处不能直接扩大修改权限。两种选择均先在原图上预览，不消耗生图额度。
    const why=document.createElement('p');why.textContent=suggestion.reason;group.append(why);
    const use=pair=>{
     if(!ready()||sending||dirty||marks.length||matte)return msg('请先完成当前编辑');
     const field=$('brief');
     if(field.value.trim()&&field.value!==suggestion.intent&&field.value!==borrowedIdea)return msg('已保留新描述，请先清空再切换范围');
     if(box&&box!==suggestion.box&&box!==suggestion.regions[0]&&box!==lastOfferBox)return msg('请先清除手动选区');
     resetLook();target='box';
     box=lastOfferBox=(pair?suggestion.box:suggestion.regions[0]).slice();
     linked=pair?{outer:box,regions:suggestion.regions}:null;
     field.value=suggestion.intent;borrowedIdea='';
     $('edge').value=suggestion.feather;$('edge').nextElementSibling.value=suggestion.feather;
     section('paint');render();chartLens(box);
     msg(pair?'两个亮框内允许改动，确认后再重绘':'只改第一处，确认后再重绘');
    };
    group.append(btn('只改主目标',()=>use(false)),btn('预览两处联动',()=>use(true)));
   }else if(done){
    group.append(btn('查看回图',async()=>{
     if(!ready()||!discard())return;
     if(!versions()[done])await bridge.refresh();
     if(versions()[done])load(done);else msg('正在同步版本，请稍候');
    }));
   }else if(info.resumable){
    group.append(btn('仅在本地保存',()=>checkDirector('resume',{ticket:key})));
   }else if(offerPaint||info.retry_locate){
    const label=info.retry_locate?'继续定位并重绘':info.state?'重新连接并重绘':'继续重绘';
    group.append(btn(label,()=>continueDraft(key,info)));
   }
   if(!current)older++;
   (current?$('jobs'):$('older')).append(group);
  }
  $('log').hidden=!older;$('log').querySelector('summary').textContent='本版重绘记录　'+older;
 }
 // 预览直接使用本次贴回区域的两张原稿。窄长局部上下排列，保持两图相同比例，便于看清细线。
 function drawReviewPair(){
  const strip=$('pair-strip');
  if(!strip||!comparison||!original||!parentImage)return;
  const [x,y,r,b]=comparison,w=r-x,h=b-y;
  strip.replaceChildren();strip.classList.toggle('wide',w>2.5*h);
  for(const [picture,name] of [[parentImage,'上版'],[original,'本版']]){
   const part=document.createElement('div'),caption=document.createElement('span');
   const frame=document.createElement('canvas'),scale=Math.min(1,680/w,360/h);
   frame.width=Math.max(1,Math.round(w*scale));frame.height=Math.max(1,Math.round(h*scale));
   frame.getContext('2d').drawImage(picture,x,y,w,h,0,0,frame.width,frame.height);
   caption.textContent=name;part.append(frame,caption);strip.append(part);
  }
 }
 const ideaLabel=idea=>idea.kind==='rethink'?'另开构图 · '+idea.title:idea.kind==='pair'?'两处联动 · '+idea.title:idea.title;
 async function keepDirection(button,op,values,done){
  if(!ready()||dirty||sending||marks.length||button.disabled)return msg('请先完成当前编辑');
  const turn=seq;
  pending=true;button.disabled=true;update();
  try{
   // 创意单独保存为灵感分支，审美取舍由创作者明示后写入。两者都不进行生图或切换当前稿。
   const result=await bridge.save(op,values,revision);
   if(signal.aborted||turn!==seq)return;
   revision=result.revision;button.textContent=done;stories();msg(done+'，未改动原画');
  }catch(e){button.disabled=false;tell(e)}
  finally{pending=false;update()}
 }
 function displayReview(review){
  const stamp=JSON.stringify(review||null);if(seenReview===stamp)return;seenReview=stamp;
  const area=$('notes'),running=liveStates[review?.state],r=review?.result;
  area.replaceChildren();$('cuts').replaceChildren();focusIndex=-1;deck();
  set('byline',r?(review.origin==='host'?'宿主看图记录　·　已保存':'Codex 视觉分析　·　已保存'):running?'Codex 正在审阅':'');
  $('read').hidden=!!running||!!r;$('read').textContent=review?.state==='not_sent'?'重新连接':'看图提案';
  $('read').disabled=review?.state==='unknown';
  set('eye',running?'看图中…':r?.ideas?.length?'AI 导演 · '+r.ideas.length:'AI 导演');
  if(!r){
   const tip=document.createElement('p');tip.className=running?'at-working':'';
   tip.textContent=running||review?.message||'把这张画交给 Codex，找出最值得保留和调整的细节。';area.append(tip);return;
  }
  if(r.decision){
   const verdict=document.createElement('strong');verdict.className='at-verdict';
   verdict.textContent=({keep:'建议保留这一版',revise:'值得再试',rethink:'建议另开构图'})[r.decision]||'';
   area.append(verdict);
  }
  if(r.change){
   const card=document.createElement('section'),heading=document.createElement('strong'),detail=document.createElement('p');
   const strip=btn('',()=>fitRegion(comparison,'fit-change'),'放大或还原此处，按住下方「上版」对比');
   strip.id='at-pair-strip';strip.setAttribute('aria-label','放大或还原重绘前后细节');
   card.className='at-decision';heading.textContent=({上版:'建议保留上版',本版:'建议采用本版'})[r.prefer]||r.prefer||'前后变化';
   detail.textContent=r.change;card.append(heading,strip,detail);area.append(card);drawReviewPair();
  }
  if(r.match){
   const note=document.createElement('section'),label=document.createElement('b');
   note.className='at-match';label.textContent='对照原意';note.append(label,document.createTextNode(r.match));
   if(r.observed_box){
    const [x,y,x1,y1]=r.observed_box;
    const pct=n=>(100*n).toFixed(1).replace(/\.0$/,'')+'%';
    const locate=btn('看观察框　宽约 '+pct((x1-x)/W)+' · 高约 '+pct((y1-y)/H),()=>{
     pressed(locate,locate.getAttribute('aria-pressed')!=='true');focusIdea(-1);
    },'按全图宽高估算。点击固定或收起，不会改变重绘区域。');
    locate.id='at-observe';pressed(locate,false);wireIdea(locate,-2);
    const actions=document.createElement('div');actions.className='at-observation-tools';
    const lift=btn('提取此处',()=>{
     // 观察框是视觉估计，给模型留少量上下文。仅在本机预览，不自动保存、生成或覆盖旧选区。
     if(!ready()||dirty||marks.length||box||matte||$('brief').value.trim())
      return msg('请先保存当前修改，或清除已有选区与描述');
     const margin=n=>clamp(Math.ceil(n*.12),3,48);
     const a=margin(x1-x),b=margin(y1-y);
     resetLook();clearMatte();if(fine)enableFine(false);
     $('plate').value='';plateAuto=false;updateFine();
     section('cut');selectLevel('part');
     box=[Math.max(0,x-a),Math.max(0,y-b),Math.min(W,x1+a),Math.min(H,y1+b)];
     const old=zoomHome;zoomHome=null;fitRegion(box,'inspect-cut');if(old)zoomHome=old;
     analyze();
    },'用导演观察到的位置预览本机主体分离，不会自动改图');
    lift.id='at-lift-observed';wireIdea(lift,-2);
    actions.append(locate,lift);note.append(actions);
   }
   area.append(note);
  }
  for(const [name,line] of [['视线',r.reading],['保留',r.keep],['取舍',r.risk]]){
   const p=document.createElement('p'),label=document.createElement('b');label.textContent=name;p.append(label,line.startsWith(name)?line.slice(name.length):line);area.append(p);
  }
  if(r.omitted){
   const note=document.createElement('p');note.textContent=r.omitted+' 条建议重复或无法安全执行，已略过。';area.append(note);
  }
  const transfer=r.transfer;
  if(transfer){
   const card=document.createElement('section');card.className='at-transfer';
   const title=document.createElement('strong'),meaning=document.createElement('p'),exclude=document.createElement('small');
   title.textContent=transfer.attribute;meaning.textContent=transfer.value;exclude.textContent=/^(不照搬|不沿用|不复制|避免|不要|不借)/.test(transfer.exclude)?transfer.exclude:'不沿用　'+transfer.exclude;
   const save=btn('只借这个关系',()=>keepDirection(save,'remember',{base,...transfer,intent:'keep'},'已存入项目选择'),'仅记录这条关系和排除项，不自动引用原图');
   card.append(title,meaning,exclude,save);area.append(card);
  }
  const count=r.ideas.length;
  $('cuts').style.setProperty('--take',String(Math.max(1,Math.min(3,count))));
  for(const [i,idea] of r.ideas.entries()){
   const act=()=>{
    if(!ready()||dirty||marks.length)return msg('请先保存或清除当前编辑');
    if(sending)return msg('当前重绘正在进行，完成后可切换方案');
    if(idea.kind==='rethink'){
     // 全幅创意没有局部框，先把方向完整展开，禁止用整张图伪装成局部重绘。
     const card=b.nextElementSibling;card.hidden=!card.hidden;b.setAttribute('aria-expanded',String(!card.hidden));
     if(!card.hidden)card.scrollIntoView({block:'nearest'});return;
    }
    // 只有取景卡自动带入且未经修改的文案可以直接互换，手写草稿应始终保留。
    const field=$('brief');
    if(field.value.trim()&&field.value!==borrowedIdea)return msg('已保留你的描述，清空后可带入新方案');
    resetLook();clearMatte();box=idea.box.slice();linked=idea.regions?{outer:box,regions:idea.regions}:null;target='box';field.value=idea.prompt;borrowedIdea=field.value;
    section('paint');render();field.focus({preventScroll:true});field.setSelectionRange(0,0);field.scrollTop=0;
    msg(idea.regions?'已联动两处，确认后再重绘':'已框出建议区域，可以调整后再重绘');
   };
   const b=btn('',act,idea.prompt);b.className='at-idea';
   const title=document.createElement('strong'),detail=document.createElement('span');
   title.textContent=String(i+1).padStart(2,'0')+'　'+ideaLabel(idea);detail.textContent=idea.why;
   b.append(title,detail);wireIdea(b,i);area.append(b);ideaCard(idea,i,act);
   if(idea.kind==='rethink'){
    const branch=document.createElement('section');branch.className='at-transfer';branch.hidden=true;
    b.setAttribute('aria-expanded','false');
    const direction=document.createElement('p');direction.textContent=idea.prompt;
    const pin=btn('存为新灵感',()=>keepDirection(pin,'burst',{ideas:[{kind:'rethink',title:idea.title,parents:[base],direction:idea.prompt}]},'已保存为灵感分支'),'现在只保存构思，随后可交给 Codex 创作');
    branch.append(direction,pin);area.append(branch);
   }
   if(!reduced.matches)b.animate([{opacity:0,transform:'translateY(12px)'},{opacity:1,transform:'none'}],{duration:360,delay:Math.min(i,4)*70,fill:'backwards'});
  }
  deck();paint();
 }
 async function checkDirector(action='watch',extras={}){
  if(signal.aborted||!base)return;
  const turn=seq,nonce=++checking;clearTimeout(tick);
  if(action==='paint'||action==='locate'||action==='resume'){
   // 手动续接与首次提交同样记录操作现场，保证回图可以就地预览，版本始终另存。
   footprint=JSON.stringify([target,box,pick]);follow=extras.ticket;sending=true;update();
  }
  try{
   const result=await bridge.director({action,base,...extras});
   if(signal.aborted||turn!==seq||nonce!==checking)return;
   director=result;$('auto-read').checked=result.auto;
   $('paired').checked=result.paired===true;$('paired-tip').hidden=!$('paired').checked||!!result.review?.result;
   displayReview(result.review);showJobs();chart.sync(result);
   const framing=Object.values(result.paints||{}).find(v=>liveStates[v.state]&&v.box);
   jobFrame=framing?.box||null;paint();
   const active=Object.values(result.paints||{}).some(v=>liveStates[v.state]);
   sending=active;update();
   const status=result.paints?.[follow];
   if(status?.message)msg(status.message);
   else if(status?.state in liveStates)msg(liveStates[status.state]);
   if(status?.state==='done'&&smartText&&$('brief').value===smartText)$('brief').value='';
   if(!active)smartText='';
   if(follow&&result.paints?.[follow]?.state==='done'){
    const next=result.paints[follow].result.version;
    if(!versions()[next])await bridge.refresh();
    if(turn!==seq||signal.aborted)return;
    // 回图只在用户还停在原选区且未继续编辑时自动预览。原始项目的选稿仍然保留。
    if(versions()[next]&&tab==='paint'&&ready()&&!dirty&&!marks.length&&!$('brief').value.trim()&&footprint===JSON.stringify([target,box,pick])){
     follow='';await load(next);return;
    }
    msg('重绘已保存，可在版本列表查看');follow='';
   }
   if(liveStates[result.review?.state]||active||result.waiting||chart.running())tick=setTimeout(()=>checkDirector(),1200);
   else if(result.auto&&!result.review&&autoBase!==scene){
    // 延迟期若切换到其他画面或别的窗口关闭自动审阅，不能替用户重新发起手动看图。
    tick=setTimeout(()=>{
     if(!dirty&&turn===seq&&!signal.aborted&&$('auto-read').checked){
      autoBase=scene;checkDirector('auto_read');
     }
    },900);
   }
  }catch(e){
   if(turn!==seq||signal.aborted||nonce!==checking)return;
   sending=false;update();chart.failed(action);tell(e);
   // 连接错误只重查持久回执，不能重发已提交的绘图或审阅任务。
   if(action==='auto')$('auto-read').checked=!!director.auto;
   if(action!=='watch'||follow||liveStates[director.review?.state])tick=setTimeout(()=>checkDirector(),2500);
  }
 }
 on('eye',()=>{if(ready()&&!dirty){resetLook();section('director')}else msg('请先保存调整')});
 on('read',()=>{if(ready()&&!dirty)checkDirector('read');else msg('请先保存当前版本')});
 bind($('auto-read'),'change',()=>checkDirector('auto',{enabled:$('auto-read').checked}));
 bind($('paired'),'change',()=>checkDirector('paired',{enabled:$('paired').checked}));
 bind($('brief'),'keydown',e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!e.repeat)$('submit').click()}
 });
 bind(panel,'close',()=>{clearTimeout(tick);$('notes').replaceChildren()});
 // 只显示与当前分支有明确父子关系的构思，不能自动使用其他作品的私有指令。
 // 同一组缩略图只负责选择，评审使用后端复核过的完整原件。暂放不会删除版本。
 const room=$('room');
 let beforeVeto=null;
 let viewing=0,interval=0,round=null,selection=new Map(),focus='',frozen=false,repairDraft=null;
 const textNode=(tag,text,cls='')=>{const n=document.createElement(tag);n.textContent=text;n.className=cls;return n};
 const num=k=>'V'+String(Object.keys(versions()).indexOf(k)+1).padStart(2,'0');
 const frameName=f=>f.rejected?'已否决':({keep:'导演推荐',explore:'继续探索',pass_over:'本轮暂放'})[f.verdict];
 const moveLabels={stop:'建议停笔',repair:'只修一处',rethink:'换构图',inspect:'待复核'};
 const movePanel=textNode('section','','ac-move');
 movePanel.hidden=true;movePanel.setAttribute('aria-live','polite');$('summary').before(movePanel);
 async function prepareRepair(frame,warning){
  const draft=$('brief'),id=frame.id,move=frame.move;
  const group=round.source;
  // 试映里的选择不一定是编辑器当前稿。先保护未保存的输入和选区，再切换到审片所指的原件。
  const occupied=()=>!ready()||dirty||marks.length||box||matte||drag||sending||draft.value.trim()||fine;
  if(occupied()){warning.textContent='请先处理已有草稿或选区，当前内容已保留。';return}
  if(versions()[id]?.sha256!==frame.sha256||!versions()[id].preview){
   warning.textContent='审片原图已变化，请重新核对。';return
  }
  room.close();
  const turn=seq+(id===base?0:1);
  if(id!==base)await load(id,false,null,'director');
  if(turn!==seq||signal.aborted||!panel.open||room.open)return;
  if(occupied()||base!==id||scene!==frame.sha256||versions()[id]?.sha256!==frame.sha256){
   msg('请核对原稿和编辑状态，未带入建议。');return
  }
  // 只预填可修改的草案。沿用手动框选的提交、保护区和回图逻辑。
  resetLook();clearMatte();linked=null;box=move.box.slice();target='box';armed=false;
  repairDraft={group,box,id};
  draft.value=move.prompt;borrowedIdea=draft.value;
  section('paint');render();draft.focus({preventScroll:true});draft.setSelectionRange(0,0);draft.scrollTop=0;
  msg('已带入 '+num(id)+' 的局部建议，核对选区和文字后再重绘。');
 }
 function showMove(frame){
  movePanel.replaceChildren();movePanel.hidden=true;
  const move=frame?.move;
  if(!move||frame.rejected||!moveLabels[move.action])return;
  movePanel.hidden=false;movePanel.dataset.action=move.action;
  movePanel.append(textNode('strong',num(frame.id)+'　'+moveLabels[move.action]),textNode('p',move.protect),
   textNode('small',move.action==='stop'?'停在这里的理由':'复看时留意'),textNode('p',move.test));
  if(move.action==='repair'){
   const warning=textNode('span','','ac-warning'),[x,y,r,b]=move.box;
   movePanel.append(btn('带入局部重绘',()=>prepareRepair(frame,warning),'仅预填选区与描述，不会直接生成'),
    textNode('span',(r-x)+' × '+(b-y)+' px','ac-extent'),warning);
  }else if(move.action==='rethink'&&round?.result?.ideas?.length){
   movePanel.append(btn('看新构图',()=>{
    const first=$('routes').querySelector('details');
    if(first){first.open=true;first.querySelector('summary').focus();first.scrollIntoView({block:'nearest'})}
   }));
  }
  if(!reduced.matches)movePanel.animate([{opacity:.4,transform:'translateY(5px)'},{opacity:1,transform:'none'}],{duration:190});
 }
 // 只读同看的两张原件。回执过期或缺图时不能用别的版本补位。
 const validPair=pair=>pair.samples.every(s=>{
  const v=versions()[s.id];
  return v?.preview&&v.sha256===s.sha256;
 });
 const axes={space:'构图',light:'光影',story:'叙事'};
 // 整幅并排观察重复与例外。证据图只从核过指纹的项目原件读取。
 function showPattern(p,button){
  const all=p.samples.concat(p.exceptions);
  if(!validPair({samples:all})){showRoom(round);return}
  showMove(null);
  const duo=$('duo'),detail=$('critique');
  $('still').hidden=true;$('spot').hidden=true;duo.hidden=false;duo.replaceChildren();
  duo.classList.add('ac-grid');duo.style.setProperty('--cols',all.length<=4?2:3);
  for(const b of $('pairs').querySelectorAll('button'))pressed(b,b===button);
  set('frame-name',axes[p.axis]+'　·　点击看全幅');
  detail.replaceChildren(textNode('strong',p.title),textNode('p',p.effect));
  for(const [i,s] of all.entries()){
   const alt=i>=p.samples.length;
   const name=num(s.id)+'　'+(alt?'例外':p.kind==='habit'?'重复':'呼应');
   const tile=btn('',()=>chooseFrame(s.id),s.detail),im=new Image();
   im.src=url(versions()[s.id].preview);im.alt=s.detail;
   if(alt)tile.className='ac-exception';
   tile.append(im,textNode('span',name));duo.append(tile);
   detail.append(textNode('small',name),textNode('p',s.detail));
   if(!reduced.matches)tile.animate([{opacity:.3,transform:'translateY(8px)'},{opacity:1,transform:'none'}],{duration:280,delay:40*i,fill:'backwards'});
  }
  for(const card of $('strips').children)pressed(card.firstChild,all.some(s=>s.id===card.dataset.id));
  detail.append(textNode('small','下一幅怎样验证'),textNode('p',p.test));
  const route=round.result.ideas.findIndex(i=>i.probe?.title===p.title&&i.probe.axis===p.axis);
  if(route>=0)detail.prepend(btn('看相关构思 · '+round.result.ideas[route].title,()=>{
   const block=$('routes').children[route];block.open=true;block.scrollIntoView({block:'nearest'});
  }));
  button.scrollIntoView({block:'nearest'});
 }
 function pairList(result){
  const list=$('pairs');list.replaceChildren();
  const pairs=(result?.pairs||[]).filter(validPair);
  const patterns=result?.patterns||[];
  list.hidden=!pairs.length&&!patterns.length&&!round?.readback?.length;
  for(const read of round?.readback||[]){
   const title=num(read.id)+' · '+(read.prompt_matches_proposal?'原提案':'改写稿');
   const info=textNode('div','','ac-readback');
   info.append(textNode('strong',title+' · 回看旧判断'),textNode('p',read.test));
   if(!read.matches.length)info.append(textNode('small','本轮没有足够的同维度证据，暂不下结论。'));
   for(const m of read.matches){
    const p=patterns[m.index];
    info.append(textNode('small',(m.role==='exception'?'本轮观察到差异 · ':'本轮仍有共同点 · ')+p.title));
   }
   list.append(info);
  }
  for(const p of patterns){
   if(!validPair({samples:p.samples.concat(p.exceptions)}))continue;
   const b=btn('',()=>showPattern(p,b),p.title);b.className='ac-pattern';
   b.append(textNode('span',axes[p.axis]+'　·　'+(p.kind==='habit'?'惯性':'呼应')+'　'+p.samples.length+' 幅'+(p.exceptions.length?'　/　例外 '+p.exceptions.length+' 幅':'')),textNode('strong',p.title));list.append(b);
  }
  for(const pair of pairs){
   const button=btn('',()=>showPair(pair,button),pair.title);
   button.append(textNode('span',(pair.kind==='habit'?'重复惯性':'视觉呼应')+'　'+pair.samples.map(s=>num(s.id)).join(' / ')),
                 textNode('strong',pair.title));
   list.append(button);
  }
 }
 function showPair(pair,button){
  $('duo').classList.remove('ac-grid');
  if(!validPair(pair)){showRoom(round);return}
  showMove(null);
  const duo=$('duo'),detail=$('critique');
  $('still').hidden=true;$('spot').hidden=true;duo.hidden=false;duo.replaceChildren();
  for(const b of $('pairs').querySelectorAll('button'))pressed(b,b===button);
  set('frame-name','局部对照　·　点击画面看全幅');
  for(const item of pair.samples){
   const v=versions()[item.id],[w,h]=v.size,[x,y,r,b]=item.box;
   const tile=btn('',()=>chooseFrame(item.id),'看全幅 '+num(item.id));
   // 以证据框为视口，原图等比缩放。画幅不同也不拉伸或裁掉框内内容。
   const viewport=textNode('span','','ac-crop'),clip=textNode('span','','');
   clip.style.setProperty('--aspect',String((r-x)/(b-y)));
   // 小证据框最多放大一倍，保留真实精度提示，防止插值模糊被看成画面问题。
   clip.style.maxWidth=(r-x)*2+'px';
   const im=new Image();im.alt=item.detail;
   Object.assign(im.style,{width:100*w/(r-x)+'%',left:-100*x/(r-x)+'%',top:-100*y/(b-y)+'%'});
   im.onerror=()=>{clip.replaceChildren(textNode('span','原图读取失败'))};
   im.src=url(v.preview);clip.append(im);viewport.append(clip);
   const frame=round.result.frames.find(f=>f.id===item.id);
   tile.append(viewport,textNode('span',num(item.id)+'　·　'+frameName(frame)+'　·　'+(r-x)+' × '+(b-y)+' px'));
   duo.append(tile);
  }
  detail.replaceChildren(textNode('strong',pair.title));
  for(const sample of pair.samples)detail.append(textNode('small',num(sample.id)),textNode('p',sample.detail));
  detail.append(textNode('small','对画面的影响'),textNode('p',pair.effect),textNode('small','下一稿验证'),textNode('p',pair.experiment));
  for(const card of $('strips').children)pressed(card.firstChild,pair.samples.some(s=>s.id===card.dataset.id));
  if(!reduced.matches)duo.animate([{opacity:.3,transform:'translateY(6px)'},{opacity:1,transform:'none'}],{duration:280});
 }
 function chooseFrame(id,zoom=false){
  $('duo').classList.remove('ac-grid');
  $('duo').hidden=true;$('duo').replaceChildren();$('still').hidden=false;
  for(const b of $('pairs').querySelectorAll('button'))pressed(b,false);
  focus=id;
  const result=round?.result,frame=result?.frames.find(x=>x.id===id),spot=frame?.discovery;
  const im=$('still'),v=versions()[id];
  // 缩放坐标用原图比例，避免把竖幅两侧的留白算进发现位置。
  im.style.setProperty('--still-ratio',String(v.size[0]/v.size[1]));
  im.src=url(v.preview);im.alt=num(id);im.style.transformOrigin='center';im.style.transform='';
  const crop=$('spot');
  crop.hidden=!spot;crop.textContent=zoom?'看全幅':'看发现处';pressed(crop,zoom);
  if(spot&&zoom){
   const [l,t,r,b]=spot.box,[w,h]=v.size;
   // 在原图坐标中计算观察中心，用同一个缩放比例保留细节形状。
   const scale=clamp(.73/Math.max((r-l)/w,(b-t)/h),1.4,5);
   const offset=p=>clamp((.5-p)*scale,-(scale-1)/2,(scale-1)/2)*100;
   im.style.transform='translate('+offset((l+r)/2/w)+'%,'+offset((t+b)/2/h)+'%) scale('+scale+')';
  }
  if(!reduced.matches&&!zoom)im.animate([{opacity:.38},{opacity:1}],{duration:260});
  set('frame-name',num(id)+'　'+v.size.join(' × '));
  const detail=$('critique');detail.replaceChildren();
  if(frame){
   detail.append(textNode('strong',frameName(frame)),textNode('p',frame.reason));
   if(spot)detail.append(textNode('small','意外发现'),textNode('p',spot.detail));
   detail.append(textNode('small','画面结构'),textNode('p',frame.composition));
  }else detail.append(textNode('p','选择候选一起看。已否决的画面只作反例，不参与推荐。'));
  showMove(frame);
  // 只移动胶片条，避免切换到靠后的推荐稿时把整个编辑器滚走。
  revealFrame();
 }
 function revealFrame(){
  const rail=$('strips');
  for(const card of rail.children){
   const active=card.dataset.id===focus;
   pressed(card.firstChild,active);
   if(!active)continue;
   const item=card.getBoundingClientRect(),view=rail.getBoundingClientRect();
   if(item.right>view.right-8)rail.scrollLeft+=item.right-view.right+8;
   else if(item.left<view.left+8)rail.scrollLeft+=item.left-view.left-8;
  }
 }
 function strips(){
  const el=$('strips'),cur=el.scrollLeft;el.replaceChildren();
  const ids=round?round.sources.map(f=>f.id):[base,...Object.keys(versions()).reverse().filter(k=>k!==base&&versions()[k].preview)];
  for(const [index,id] of ids.entries()){
   const entry=textNode('div','');entry.dataset.id=id;
   const image=new Image();image.alt=num(id);image.loading='lazy';image.src=url(versions()[id].preview);
   // 模型看到的是本组序号，编辑器显示项目版本。选片非连续时保留两者，避免把第 2 幅当作 V02。
   const caption=round?'第 '+(index+1)+' 幅 · '+num(id):num(id);
   const open=btn('',()=>{chooseFrame(id);if(!movePanel.hidden)$('report').scrollTop=0},'查看 '+caption);
   open.append(image,textNode('span',caption));entry.append(open);
   const active=selection.get(id);
   if(round){
    const f=round.result?.frames.find(x=>x.id===id);
    const label=f&&!f.rejected&&moveLabels[f.move?.action];
    entry.append(textNode('span',label||(f?frameName(f):active==='no'?'已否决':'候选'),f?.verdict==='keep'?'ac-pick':''));
   }else{
    const state=active==='no'?'已否决':active?'候选':'加入';
    const swap=btn(state,()=>{
     if(!active&&selection.size>=6){set('summary','单次最多并看六张，先移除一张再加入。');return}
     beforeVeto=null;
     if(active==='yes')selection.set(id,'no');else if(active==='no'&&id!==base)selection.delete(id);else selection.set(id,'yes');
     strips();chooseFrame(id);set('summary','点击下方状态切换候选、已否决或移出。当前画面始终参与。');
    },num(id)+' · 切换参评状态');
    swap.disabled=frozen;entry.append(swap);
   }
   entry.dataset.choice=active||'';el.append(entry);
  }
  el.scrollLeft=cur;
  $('veto-set').disabled=frozen||(!beforeVeto&&![...selection.values()].includes('yes'));
  set('veto-set',beforeVeto?'撤回整组否决':'这组都不要');
  $('send-set').disabled=frozen||selection.size<2;
  set('send-set','同看 '+selection.size+' 幅');
 }
 function showRoom(row){
  round=row;frozen=false;beforeVeto=null;
  $('prompt-set').hidden=!!row;$('reselect').hidden=!row;
  $('routes').replaceChildren();
  $('reselect').disabled=!!row&&!!liveStates[row.state];
  if(row){
   selection=new Map(row.sources.map(v=>[v.id,v.rejected?'no':'yes']));
   $('goal').value=row.intent;
  }
  const result=row?.result;
  // 历史回执可能写着完成却没有下一稿，保留可用判断并明确缺项。
  const missing=result?.decision==='rethink'&&!result.ideas?.length;
  const picks=result?.frames.filter(f=>f.verdict==='keep').map(f=>num(f.id)).join(' / ');
  set('decision',missing?'本组暂放 · 缺少新构图':result?({keep:'本组推荐　'+picks,explore:'本组还可再试',rethink:'本组建议重构'})[result.decision]:row?'导演审片':'选择画面');
  const summary=result?.comparison||row?.message||(row?'正在一起看原图…':'点击缩略图下的状态切换候选、已否决或移出。当前画面始终参与。');
  set('summary',missing?'已保留取舍和原图。可重新选片，修改创作目标后再同看。'+summary:summary);
  const first=result?.frames.find(f=>f.verdict==='keep')?.id;
  // 从新稿回看旧组时，新稿不在旧组里，不能用它冒充当时参评的原画。
  pairList(result);strips();chooseFrame(first||(selection.has(base)?base:selection.keys().next().value));
  $('report').scrollTop=0;
  for(const idea of result?.ideas||[]){
   const block=document.createElement('details');
   block.append(textNode('summary',idea.title),textNode('p',idea.why),textNode('p',idea.prompt,'ac-prompt'));
   if(idea.probe)block.append(textNode('small','复看'+axes[idea.probe.axis]+' · '+idea.probe.test));
   const saved=idea.proposal&&Object.values(bridge.snapshot()?.ideas||{}).some(v=>v.review?.proposal===idea.proposal);
   const pin=btn(saved?'已存为独立灵感':'存为独立灵感',async()=>{
    await keepDirection(pin,'adopt',{group:row.source,proposal:idea.proposal},'已存为独立灵感');
    if(round===row&&pin.textContent==='已存为独立灵感')set('summary','新构图已保存，可随时回看原图与取舍。尚未生图。');
   });
   pin.disabled=!!saved||!idea.proposal;block.append(pin);$('routes').append(block);
  }
  $('next-title').hidden=!result?.ideas?.length;
 }
 async function screenGroup(send=false,group=''){
  const turn=++viewing;clearTimeout(interval);
  frozen=true;$('send-set').disabled=true;$('goal').disabled=true;
  if(!round)strips();
  if(send){set('summary','正在核对所选原件…')}
  const args=send?{action:'screen',versions:[...selection.keys()],rejected:[...selection].filter(([,v])=>v==='no').map(([k])=>k),intent:$('goal').value.trim()}:{action:'screen_watch',group};
  try{
   const response=await bridge.director({base,...args});
   if(turn!==viewing||!room.open)return;
   // 本地无记录时服务端可能返回空对象。只对有任务编号的回执轮询。
   const row=response?.source?response:null;
   if(!group||row?.state!==round?.state)showRoom(row);
   if(row&&liveStates[row.state])interval=setTimeout(()=>screenGroup(false,row.source),1600);
  }catch(e){
   if(turn===viewing&&room.open){
    frozen=false;if(!round)strips();$('reselect').disabled=false;set('summary',e.message||'连接中断，关闭后可重新查询记录。');
   }
  }finally{if(turn===viewing)$('goal').disabled=false}
 }
 on('group',()=>{
  if(!ready()||dirty||marks.length||sending)return msg('请先完成当前编辑');
  const ids=Object.keys(versions()).filter(k=>versions()[k].preview);
  if(ids.length<2)return msg('请先在本项目中保存至少两幅不同画面');
  const second=ids.reverse().find(k=>versions()[k].sha256!==versions()[base].sha256);
  selection=new Map([[base,'yes']]);if(second)selection.set(second,'yes');
  $('goal').value='';room.showModal();showRoom(null);screenGroup();
 });
 // 否决整组只改本轮选择。撤回时恢复原有的单张否决，不能重置成全选。
 on('veto-set',()=>{
  if(frozen||round)return;
  if(beforeVeto){selection=beforeVeto;beforeVeto=null}
  else{beforeVeto=new Map(selection);for(const id of selection.keys())selection.set(id,'no')}
  strips();set('summary',beforeVeto?'本组只作反例。同看时请导演重新构思，保留全部原件。':'已恢复之前的选择。');
 });
 on('send-set',()=>{
  if(!$('goal').value.trim()){set('summary','请写下这组画想表达什么。');$('goal').focus();return}
  screenGroup(true);
 });
 on('reselect',()=>{
  ++viewing;clearTimeout(interval);
  // 比较新稿时只带上正在看的那幅旧图，不把旧组的局部否决或全部原件带入下一轮。
  if(!selection.has(base)){
   const other=selection.has(focus)?focus:selection.keys().next().value;
   selection=new Map([[base,'yes'],[other,'yes']]);
   $('goal').value='';
  }
  showRoom(null);
 });
 on('spot',()=>chooseFrame(focus,$('spot').getAttribute('aria-pressed')!=='true'));
 on('leave-room',()=>room.close());
 bind(window,'resize',()=>{if(room.open&&$('duo').hidden)revealFrame()});
 bind(room,'keydown',e=>e.stopPropagation());
 bind(room,'cancel',e=>e.stopPropagation());
 bind(room,'close',()=>{++viewing;clearTimeout(interval);$('duo').replaceChildren()});
 bind(panel,'close',()=>{if(room.open)room.close();clearTimeout(interval);movePanel.remove()});

 async function revisit(v){
  if(!ready()||dirty||sending||marks.length)return msg('请先完成当前编辑');
  const turn=++viewing;
  try{
   const row=await bridge.read({op:'proposals',base:v.parents[0],group:v.review.group});
   if(signal.aborted||turn!==viewing||!panel.open||!ready()||dirty||marks.length||sending)return;
   if(!row.result?.ideas?.some(i=>i.proposal===v.review.proposal)||row.sources.some(s=>!versions()[s.id]?.preview||versions()[s.id].sha256!==s.sha256))return msg('原审片不可用，已保留新构图和取舍说明');
   room.showModal();showRoom(row);
  }catch(e){if(!signal.aborted&&turn===viewing)tell(e)}
 }
 function originCard(card,v,body){
  const prompt=document.createElement('details'),grid=textNode('div','','at-origins');
  prompt.append(textNode('summary','查看原提案'),body);
  const isReturn=!v.parents.includes(base);
  for(const id of v.parents){
   const version=versions()[id];
   if(!version?.preview)continue;
   const test=btn('',()=>{
    if(!ready()||dirty||sending||marks.length)return msg('请先完成当前编辑');
    // 对照只预选这两张。让评审先看像素，不给它原先的结论或提示词。
    ++viewing;clearTimeout(interval);
    selection=new Map([[base,'yes'],[id,v.review.rejected.includes(id)?'no':'yes']]);
    $('goal').value='只看这两幅画。哪个地方让你相信事情真的发生过？哪处仍像刻意摆拍？指出画面里的依据，两张都可以放弃。';
    room.showModal();showRoom(null);
   },'与 '+num(id)+' 对照，确认后再同看');
   const img=new Image();img.alt='';img.src=url(version.preview);
   const veto=v.review.rejected.includes(id);
   test.append(img,textNode('span',num(id)+(veto?' · 反例':'')));
   test.disabled=version.sha256===versions()[base].sha256;
   grid.append(test);
  }
  card.append(textNode('p',v.review.why));
  if(isReturn&&grid.children.length)card.append(textNode('small','选一张与当前稿对照'),grid);
  if(isReturn&&v.review.probe&&versions()[base]?.blind_comparison){
   // 只带入原始创作意图和证据图。初审判断不送给复审者，也不自动发送。
   const id=base;
   card.append(textNode('small','复看'+axes[v.review.probe.axis]),textNode('p',v.review.probe.test),
    btn('与原稿盲比',()=>{
     if(!ready()||dirty||sending||marks.length||base!==id)return msg('请先确认当前稿和编辑状态');
      const plan=versions()[id]?.blind_comparison;
      if(!plan||plan.versions.some(k=>!versions()[k]?.preview))return msg('原件不足，暂不能盲比');
      ++viewing;clearTimeout(interval);
      selection=new Map(plan.versions.map(k=>[k,plan.rejected.includes(k)?'no':'yes']));
      $('goal').value=plan.intent;room.showModal();showRoom(null);
      set('summary','仅预选原稿与新稿。不会传入先前的判断。'+(plan.omitted.length?'本次未加入 '+plan.omitted.map(num).join('、'):''));
    }));
  }
  card.append(btn('回看原审片',()=>revisit(v)),prompt);
 }
 function stories(){
  const work=bridge.snapshot();if(!work)return;
  const branch=new Set();let id=base;
  while(id&&!branch.has(id)){branch.add(id);id=work.versions[id]?.parent}
  // 新构图的回图独立成稿，没有像素父图；优先展示它自己的审片出处。
  const origin=[...branch].map(k=>work.ideas?.[work.versions[k]?.idea]).find(v=>v?.review);
  const related=Object.values(work.ideas||{}).filter(v=>v!==origin&&v.parents?.some(k=>branch.has(k))).slice(origin?-5:-6);
  if(origin)related.unshift(origin);
  $('stories').replaceChildren();
  for(const v of related){
   // 从历史或衍生作品打开全幅方向时，只展开原始构思，保留手写局部草稿。
   if(v.kind==='rethink'){
    const b=btn((origin===v?'构图来源 · ':'另开构图 · ')+v.title,()=>{
     if(!ready()||dirty||sending||marks.length)return msg('请先完成当前编辑');
     section('director');
     const area=$('notes'),card=document.createElement('section');
     area.querySelector('[data-saved-branch]')?.remove();
     card.dataset.savedBranch='';card.className='at-transfer';
     const title=document.createElement('strong'),body=document.createElement('p');
     title.textContent=(origin===v?'构图来源 · ':'新构图 · ')+v.title;body.textContent=v.direction;
     card.append(title);
     if(v.review)originCard(card,v,body);else card.append(body);
     card.append(btn('收起',()=>card.remove()));area.prepend(card);
     card.scrollIntoView({block:'nearest'});
    },v.direction);
    b.dataset.full='';$('stories').append(b);continue;
   }
   const b=btn(v.title,()=>{
    if(!ready()||dirty)return msg('请先保存当前调整');
    if($('brief').value.trim()&&$('brief').value!==v.direction)return msg('已有重绘草稿，请先保存或清空');
    if(v.direction.length>2400)return msg('长构思请在灵感画布中查看');
    resetLook();$('brief').value=v.direction;section('paint');$('brief').focus();
   },v.direction);
   $('stories').append(b);
  }
  deck();
 }
 async function ideas(turn){
  stories();
  $('options').replaceChildren();localCue='本机试色　·　正在分析…';deck();$('reset').hidden=true;
  try{
   const a=await bridge.read({op:'directions',base});
   if(seq!==turn||signal.aborted)return;
   localCue='本机试色　·　'+a.suggestion;deck();
   for(const v of a.options){
    const group=document.createElement('div'),thumb=new Image(),txt=document.createElement('span');
    group.className='at-look';thumb.src='data:image/png;base64,'+v.preview;thumb.alt='';
    const title=document.createElement('b'),sub=document.createElement('small');title.textContent=v.title;sub.textContent=v.why;txt.append(title,sub);
    const select=btn('',()=>{
     if(!ready()||dirty)return msg('请先保存图层调整');
     preview=thumb;proof=v.choice;$('reset').hidden=false;
     for(const node of $('options').children)node.classList.toggle('chosen',node===group);
     msg('预览中 · 点击采用创建独立试色层');paint();
    },v.why);
    select.append(thumb,txt);
    const use=btn('采用',()=>{if(ready()&&!dirty)commit('grade',{choice:v.choice});else msg('先保存当前操作')});
    const prompt=btn('重绘灵感',()=>{if(!ready())return;if(!$('brief').value)$('brief').value=v.direction;preview=proof=null;section('paint');$('brief').focus()});
    group.append(select,use,prompt);$('options').append(group);
   }
  }catch(e){if(turn===seq)set('focus',e.message)}
 }
 function defaults(row){
  return row.layers||[{id:'original',name:'原始画面',x:W/2,y:H/2,scale:100,angle:0,opacity:100,
   visible:true,locked:true,color:'#ff9561',tint:0,flip:false,preview:row.preview}];
 }
 async function load(k,keepBox=false,view=null,openTab=null){
  const turn=++seq,row=versions()[k];
  if(!row?.preview)return msg('找不到这张作品的原件');
  brake();pending=true;original=null;chart.reset();
  // 深链仅可选择已经存在、两端匹配的观察。不能把网址当作图像指令或分析请求。
  if(turn===1&&bridge.inspectScene||openTab==='map'){
   const args=new URLSearchParams(location.hash.slice(1)),pair=args.get('shot')?.split('.');
   if(args.get('edit')===k&&pair?.length===2&&pair.every(id=>/^[\w-]{1,32}$/.test(id)))chart.initial({a:pair[0],b:pair[1]});
  }
  linked=lastOfferBox=repairDraft=null;notice('正在展开图层…');
  try{
   if(fine)enableFine(false);
   $('plate').value='';proposedPlate='';backdrop=0;$('mask').parentElement.dataset.base='0';set('ground','换底检查');
   set('inspect-cut','放大主体');$('noise').value=16;$('noise').nextElementSibling.value=16;
   parentImage=comparison=jobFrame=zoomHome=null;focusIndex=-1;$('check').hidden=true;
   $('cuts').replaceChildren();$('log').open=false;scaleMode='whole';
   pressed($('whole'),true);pressed($('part'),false);set('level-tip','点选或框住主体，自动检查容易遗漏的细节。');
   base=k;scene=row.sha256;revision=bridge.snapshot().revision;[W,H]=row.size;armed=false;
   const cache=new Map(),get=id=>{if(!id)throw Error('图层文件缺失，请检查原件');if(!cache.has(id))cache.set(id,img(url(id)));return cache.get(id)};
   const loaded=await Promise.all(defaults(row).map(async l=>({...l,source:l.id,im:await get(l.preview)})));
   const im=await get(row.preview);
   if(turn!==seq||signal.aborted)return;
   original=im;stack=loaded;pick=loaded.length-1;history=[];future=[];dirty=false;tx=ty=0;zoom=1;target='box';
   // 同画布拆层与变换后保留观察位置。切换作品、尺寸或查看不同候选时仍还原全景。
   if(view&&view.width===W&&view.height===H)[zoom,tx,ty]=view.camera;
   preview=proof=null;clearMatte();if(!keepBox)box=null;
   set('size',W+' × '+H+' px');msg(row.outside_changed===0?'保护区变化 0 像素':'');
   $('label').value='主体';$('brief').value='';borrowedIdea='';
   clearTimeout(tick);director={};seenReview='';sending=false;follow='';smartText='';autoBase='';
   bridge.view(k);lastJobs='';showJobs();populate();displayReview(null);checkDirector();
   // 版本链接只在首次载入时定位面板，后续切换、撤销仍按编辑器的正常流程走。
   pending=false;section(box?'cut':openTab?openTab:turn===1&&bridge.inspectScene?'map':turn===1&&bridge.inspectReview?'director':'layers');render();ideas(turn);prepareDuel(row,turn);
   if(!reduced.matches)canvas.animate([{opacity:.15,transform:'scale(.975)'},{opacity:1,transform:'none'}],{duration:480,easing:'cubic-bezier(.16,1,.3,1)'});
  }catch(e){tell(e)}
  finally{if(turn===seq){pending=false;notice('');update()}}
 }
 // 仅沿本分支追溯连续且相交的重绘，遇到下一件作品或不同位置就停。只建议，点击后才启用。
 function beforePaint(){
  const first=versions()[base]?.paint_box;
  if(!first)return '';
  const [x,y,r,b]=first,seen=new Set();
  let k=base;
  while(!seen.has(k)){
   seen.add(k);
   const v=versions()[k],p=versions()[v?.parent];
   if(!v?.paint_box||v.outside_changed!==0||!p?.preview||p.size.join()!==[W,H].join())break;
   const [a,c,u,d]=v.paint_box;
   const common=Math.max(0,Math.min(u,r)-Math.max(x,a))*Math.max(0,Math.min(d,b)-Math.max(y,c));
   if(common<.38*Math.min((r-x)*(b-y),(u-a)*(d-c)))break;
   k=v.parent;
  }
  return k===base||versions()[k]?.sha256===scene?'':k;
 }
 function updateFine(){
  const plate=$('plate'),i=Object.keys(versions()).indexOf(proposedPlate);
  const estimated=fine&&!plate.value;
  if(plate.options[0])plate.options[0].text=estimated?'周围底色估算':'本机快速修复';
  // 在没有其他版本的单图项目里，也能只用本机估算底色。
  $('fine').hidden=plate.options.length<=1;
  pressed($('estimate'),estimated);set('estimate',estimated?'无底片精抠 · 开启':'无底片精抠');
  pressed($('fine'),fine&&!estimated);$('threshold').hidden=!fine;
  set('fine',fine&&!estimated?'底片精抠 · 已开启':!plate.value&&i>=0?'用 V'+String(i+1).padStart(2,'0')+' 底片精抠':'底片精抠');
  set('fine-tip',estimated?'从轮廓附近估算底色。降低去杂色可找回细丝，复杂背景建议用原底片。':
   fine?'提取两稿间的变化。用框选限定范围，降低去杂色可找回淡笔。':
   $('fine').hidden?'从物体周围估算背景，适合底色简单的细丝与烟雾。':'分离细丝、烟雾或轻纱。可用原底片，或从周围估算背景。');
 }
 function enableFine(enabled){
  if(enabled===fine)return;
  if(enabled)normalSoft=+$('soft').value;
  // 退出自动选底后恢复快速修复，防止普通拆层意外换成前稿。
  if(!enabled&&plateAuto){$('plate').value='';plateAuto=false}
  fine=enabled;
  // 默认不模糊半透明细线。恢复普通分割时，还原原来的羽化强度。
  $('soft').value=fine?0:normalSoft;$('soft').nextElementSibling.value=$('soft').value;updateFine();
 }
 function setNoise(v){$('noise').value=v;$('noise').nextElementSibling.value=v}
 on('estimate',()=>{
  if(!ready()||dirty)return;
  if(fine&&!$('plate').value)enableFine(false);
  else{
   plateAuto=false;$('plate').value='';
   enableFine(true);setNoise(7);
  }
  updateFine();analyze();
 });
 on('fine',()=>{
  if(!ready()||dirty)return;
  const active=fine&&!!$('plate').value;
  if(!$('plate').value){
   if(!proposedPlate){$('plate').focus();return msg('先从补底来源选择没有主体的版本')}
   $('plate').value=proposedPlate;plateAuto=true;
  }
  enableFine(!active);if(!active)setNoise(16);
  updateFine();analyze();
 });
 bind($('plate'),'change',()=>{
  plateAuto=false;
  if(fine&&!$('plate').value)enableFine(false);
  else if(fine&&!matte?.spec.target)setNoise(16);
  updateFine();
  if(fine||matte?.spec.fine)analyze();
 });
 bind($('noise'),'input',()=>{$('noise').nextElementSibling.value=$('noise').value});
 bind($('noise'),'change',()=>{if(fine)analyze()});
 function populate(){
  const plate=$('plate').value;
  $('plate').replaceChildren(new Option('本机快速修复',''));
  $('history').replaceChildren();$('add').replaceChildren(new Option('＋ 添加作品',''));
  Object.entries(versions()).forEach(([k,row],i)=>{
   if(!row.preview)return;
   const title='V'+String(i+1).padStart(2,'0')+'　'+(row.label||'局部修改');
   if(k!==base&&row.size[0]===W&&row.size[1]===H&&row.sha256!==scene)$('plate').add(new Option(title,k,false,k===plate));
   $('history').add(new Option(title,k,false,k===base));$('add').add(new Option(title,k));
  });
  proposedPlate=beforePaint();updateFine();
 }
 async function commit(op,values){
  if(!ready())return;
  pending=true;panel.dataset.saving='yes';update();notice(op==='separate'?'正在修复底图、保存对象…':'正在核验并保存…');
  try{
   const result=await bridge.save(op,{base,...values},revision);
   if(signal.aborted)return;
   revision=result.revision;
   if(op==='redraw'){
    $('brief').value='';armed=false;repairDraft=null;lastJobs='';showJobs();
    msg('草案已保存，正在连接 Codex');
    await checkDirector('paint',{ticket:result.request_id});
   }else{
    if(op!=='select')nav.clear();
    const view=op==='stack'||op==='separate'?{width:W,height:H,camera:[zoom,tx,ty]}:null;
    await load(result.version||values.base,false,view);
   }
  }catch(e){tell(e)}
  finally{panel.dataset.saving='';pending=false;notice('');render()}
 }
 function save(){
  if(!ready()||!dirty)return;
  const fields=['name','source','x','y','angle','scale','opacity','tint','color','flip','locked','visible'];
  commit('stack',{layers:stack.map(l=>Object.fromEntries(fields.map(k=>[k,l[k]])))});
 }
 function remove(){
  if(!ready())return;
  if(marks.length||box){clearMatte();box=null;render();if(tab==='paint')scope('box');return}
  if(editable()&&stack.length>1){remember();stack.splice(pick,1);pick=Math.min(pick,stack.length-1);render();return}
  step(false);
 }
 function resetLook(){
  preview=proof=null;$('reset').hidden=true;for(const b of $('options').children)b.classList.remove('chosen');msg('');paint();
 }
 function moveLayer(n){
  if(!editable()||!stack[pick+n])return;
  remember();const l=stack.splice(pick,1)[0];pick+=n;stack.splice(pick,0,l);render();
 }
 bind($('history'),'change',()=>{const k=$('history').value;if(discard())load(k);else $('history').value=base});
 bind($('add'),'change',async()=>{
  const k=$('add').value;if(!k||!ready()||stack.length>=24)return;
  $('add').value='';pending=true;update();
  try{
   const im=await img(url(versions()[k].preview));
   remember();stack.push({...defaults({preview:versions()[k].preview})[0],source:k,im,locked:false,
    name:(versions()[k].label||'导入作品').slice(0,48),scale:Math.max(1,Math.round(75*Math.min(W/im.naturalWidth,H/im.naturalHeight,1)))});
   pick=stack.length-1;
  }catch(e){tell(e)}finally{pending=false;render()}
 });
 $('ranges').replaceChildren();
 for(const [id,title,min,max,unit] of rangeFields){
  const label=document.createElement('label'),input=document.createElement('input');
  label.className='at-range';input.id='at-'+id;input.type='range';input.min=min;input.max=max;
  label.append(title,input,document.createElement('output'));$('ranges').append(label);
 }
 for(const k of ['x','y','name','color',...rangeFields.map(x=>x[0])]){
  const input=$(k);let old=null;
  bind(input,'input',()=>{
   if(!editable()||!input.value.trim())return;
   if(old!==item()){remember();old=item()}
   const l=item();
   if(k==='name'||k==='color')l[k]=input.value;
   else if(k==='x'||k==='y'){const max=k==='x'?W:H;l[k]=clamp(input.valueAsNumber,-max,max*2)}
   else {l[k]=input.valueAsNumber;if(k==='scale')showExtent(l);input.nextElementSibling.value=l[k]+rangeFields.find(x=>x[0]===k)[4]}
   if(k==='color'&&!l.tint)l.tint=55;
   update();paint();
  });
  bind(input,'change',()=>{old=null;render()});
 }
 for(const k of ['soft','edge','radius']){
  const input=$(k);input.value={soft:1,edge:8,radius:24}[k];input.nextElementSibling.value=input.value;
  bind(input,'input',()=>{input.nextElementSibling.value=input.value});
 }
 bind($('soft'),'change',analyze);
 bind($('brief'),'input',()=>{borrowedIdea='';armed=false;update()});
 on('submit',()=>{
  if(!ready()||$('submit').disabled)return;
  if(target==='smart'){
   // 同一版本反复按回车时复用明确未发送的原请求。更换文字或羽化值才作为新草案。
   const intent=$('brief').value,feather=+$('edge').value;
   if(Object.values(director.paints||{}).some(info=>info.offer?.intent===intent)){
    $('jobs').scrollIntoView({block:'nearest'});return msg('已找到关联，请选择下方的修改范围');
   }
   const missed=Object.entries(director.paints||{}).find(([,info])=>
    (info.retry_locate?.intent===intent.trim()&&info.retry_locate.feather===feather)||
    (info.draft_intent===intent.trim()&&info.located_feather===feather));
   if(missed)return continueDraft(...missed);
   smartText=intent;checkDirector('locate',{ticket:crypto.randomUUID(),feather,intent});
  }else commit('redraw',{value:$('brief').value,feather:+$('edge').value,...(target==='obj'?{subject:item().id}:{box}),
   // 手绘新框、换作品、切到对象或双区后都不借用原框的审片结论。
   ...(target==='box'&&repairDraft?.id===base&&repairDraft.box===box&&!activePair()?{group:repairDraft.group}:{}),
   ...(activePair()?{regions:activePair()}:{})});
 });
 // 拆层与历史快捷操作独立于重绘目标，切换模式不改变原有事件。
 on('auto',auto);on('find',auto);on('empty',()=>{if(!ready())return;clearMatte();box=null;render()});
 on('split',()=>{if(matte)commit('separate',{...matte.spec,...($('plate').value?{target:$('plate').value}:{}),sha256:matte.sha256,label:$('label').value.trim()||'主体'})});
 on('last',backMark);on('save',save);on('undo',()=>step(false));on('redo',()=>step(true));on('remove',remove);
 on('close',()=>dismiss(false));on('more',()=>dismiss(true));on('reset',resetLook);
 on('smart',()=>{box=null;scope('smart');if(!sending)msg('')});
 on('rect',()=>scope('box'));on('obj',()=>scope('obj'));
 on('focus-layer',()=>{
  const l=item();if(!ready()||!l?.visible)return;
  // 围绕图层中心计算旋转后的外接矩形，不将画布平移或缩放写入图层。
  const a=l.angle*Math.PI/180,c=Math.abs(Math.cos(a)),s=Math.abs(Math.sin(a));
  const half=l.scale/200,w=l.im.naturalWidth,h=l.im.naturalHeight;
  const u=(c*w+s*h)*half,v=(s*w+c*h)*half;
  zoomHome=null;fitRegion([l.x-u,l.y-v,l.x+u,l.y+v],'inspect-cut');
  msg('已聚焦图层，点击缩放百分比回到全景');
 });
 on('zoom',()=>{chart.pause();zoomHome=null;set('fit-change','放大这一处');set('inspect-cut','放大主体');if(tab==='map')panTo(1,0,0);else{brake();zoom=1;tx=ty=0;paint()}});
 on('copy',()=>{if(!ready()||stack.length>=24)return;remember();stack.splice(pick+1,0,{...item(),locked:false,x:Math.min(item().x+20,2*W),name:item().name.slice(0,43)+' 副本'});pick++;render()});
 on('up',()=>moveLayer(1));on('down',()=>moveLayer(-1));on('drop',remove);
 on('mirror',()=>{if(editable()){remember();item().flip=!item().flip;render()}});
 on('clear',()=>{if(!editable())return;remember();
  const l=item(),src=defaults(versions()[base]).find(x=>x.id===l.source);
  Object.assign(l,src||{x:W/2,y:H/2,scale:100,angle:0,flip:false,tint:0,opacity:100});render()});
 panel.querySelectorAll('[data-tab]').forEach(b=>bind(b,'click',()=>{
  if(!ready())return;
  if(dirty&&b.dataset.tab!=='layers')return msg('请先保存图层，再按新坐标继续');
  resetLook();section(b.dataset.tab);
 }));
 panel.querySelectorAll('button[data-mode]').forEach(b=>bind(b,'click',()=>{
  if(!ready())return;
  const m=b.dataset.mode;
  if(m!=='move'&&dirty)return msg('请先保存当前调整');
  resetLook();
  if(m==='move'){section('layers');return}
  if(m==='area'&&tab==='paint'){scope('box');return}
  section('cut');changeMode(m);
 }));
 bind($('compare'),'pointerdown',e=>{holding=true;$('compare').setPointerCapture(e.pointerId);paint()});
 bind($('compare'),'lostpointercapture',()=>{holding=false;paint()});


 bind(canvas,'wheel',e=>{
  e.preventDefault();if(!ready())return;
  brake();chart.pause();
  const [x,y]=at(e),next=clamp(zoom*Math.exp(-e.deltaY*.0015),.5,8);
  tx+=(x-W/2)*ratio*(1-next/zoom);ty+=(y-H/2)*ratio*(1-next/zoom);zoom=next;paint();
 });
 bind(canvas,'pointerdown',e=>{
  if(!ready()||drag||e.button>1||!e.isPrimary)return;
  brake();chart.pause();
  const p=at(e),q=limit(p);canvas.focus();canvas.setPointerCapture(e.pointerId);
  // 关系页的框选独立于修图草稿。单击和拖拽以屏幕距离分开，避免平移时换错对象。
  if(mode==='map'&&!space&&e.button===0){
   if(chart.boxing()){
    if(p[0]>=0&&p[1]>=0&&p[0]<W&&p[1]<H){drag={area:q};chart.zone(q,q)}
   }else drag={pan:true,tx,ty,chartPoint:p,x:e.clientX,y:e.clientY,start:[e.clientX,e.clientY]};
   return;
  }
  if(space||e.button===1||mode==='review'){drag={pan:true,x:e.clientX,y:e.clientY,tx,ty};return}
  if(preview){resetLook();return}
  if(mode==='move'){
   const resize=grips(item(),p),i=resize?pick:hit(p);
   if(i<0){if(!editable())msg('请先分离主体，或点右侧锁定按钮解锁图层');return}
   pick=i;render();drag={p,resize,x:item().x,y:item().y,scale:item().scale};return;
  }
  if(p[0]<0||p[1]<0||p[0]>=W||p[1]>=H)return;
  if(mode==='area'||mode==='smart'){drag={from:q};clearMatte();box=null;paint();return}
  if(mode==='brush'||mode==='erase'){
   if(strokes.length>=96)return msg('笔迹已满，请先分离');
   drag={stroke:{keep:mode==='brush',radius:+$('radius').value,path:[q]}};paint();return;
  }
  if(points.length>=(box?4:6))return msg('提示点已满，可以直接用画笔修边');
  if(mode==='exclude'&&!points.length&&!box)return msg('请先点选主体，或用擦除画笔修边');
  points.push([...q,mode==='pick'?1:0]);marks.push('point');analyze();
 });
 bind(canvas,'pointermove',e=>{
  if(!ready())return;
  const p=at(e),q=limit(p);hover=q;
  if(!drag){
   if(mode==='map')canvas.style.cursor=chart.cursor(p,ratio);
   else if(mode==='review')canvas.style.cursor='grab';
   else if(mode==='move')canvas.style.cursor=grips(item(),p)?'nwse-resize':'move';
   else canvas.style.cursor='crosshair';
   if(['brush','erase'].includes(mode))paint();
   return;
  }
  if(drag.area){chart.zone(drag.area,q);return}
  if(drag.pan){
   if(drag.chartPoint&&Math.hypot(e.clientX-drag.start[0],e.clientY-drag.start[1])<4)return;
   drag.chartPoint=null;tx=drag.tx+e.clientX-drag.x;ty=drag.ty+e.clientY-drag.y}
  else if(drag.from){
   const [x,y]=drag.from;
   box=[Math.min(x,q[0]),Math.min(y,q[1]),Math.max(x,q[0])+1,Math.max(y,q[1])+1];
  }else if(drag.stroke){
   if(drag.stroke.path.length<1024)drag.stroke.path.push(q);
  }else if(editable()){
   const l=item();
   if(!drag.moved){remember();msg('');drag.moved=true}
   if(drag.resize){
    const dist=([x,y])=>Math.hypot(x-l.x,y-l.y);
    l.scale=clamp(Math.round(drag.scale*dist(p)/Math.max(.01,dist(drag.p))),1,400);showExtent(l);
   }else{
    l.x=clamp(drag.x+Math.round(p[0]-drag.p[0]),-W,2*W);
    l.y=clamp(drag.y+Math.round(p[1]-drag.p[1]),-H,2*H);
   }
   $('x').value=l.x;$('y').value=l.y;
  }
  paint();
 });
 bind(canvas,'pointerup',()=>{
  const d=drag;drag=null;if(!d)return;
  if(d.chartPoint){chart.pick(d.chartPoint,ratio);return}
  if(d.area){chart.zoneEnd();return}
  if(d.stroke){strokes.push(d.stroke);marks.push('stroke');analyze()}
  else if(d.from){
   if(!box||box[2]-box[0]<4||box[3]-box[1]<4){box=null;msg('框选范围太小')}
   if(tab==='paint')scope(!box&&mode==='smart'?'smart':'box');else if(box)analyze();
  }
  render();
 });
 bind(canvas,'lostpointercapture',()=>{drag=null;paint()});
 bind(canvas,'pointerleave',()=>{hover=null;paint()});
 bind(panel,'keydown',e=>{
  // 沉浸模式只接收放映键，防止用户看图时误改正在编辑的版本。
  if($('cinema').open||room.open)return;
  if(e.isComposing||e.target.closest('input,select,textarea,[contenteditable=true]'))return;
  const cmd=e.ctrlKey||e.metaKey,k=e.key.toLowerCase();
  if(cmd&&['z','y','s'].includes(k)){
   e.preventDefault();if(!e.repeat)k==='s'?save():step(e.shiftKey||k==='y');return;
  }
  if(cmd||e.altKey||!ready())return;
  if(k===' '&&e.target===canvas){e.preventDefault();space=true}
  if(tab==='map'&&e.target===canvas&&['arrowleft','arrowright'].includes(k)){e.preventDefault();chart.next(k==='arrowleft'?-1:1);return}
  if(tab==='map'&&['delete','backspace'].includes(k)){e.preventDefault();return}
  if(k==='delete'||k==='backspace'){e.preventDefault();if(!e.repeat)remove()}
  if(k==='v'||k==='s'||k==='m')panel.querySelector('button[data-mode="'+({v:'move',s:'pick',m:'area'}[k])+'"]').click();
  if(k.startsWith('arrow')&&editable()&&mode==='move'){
   e.preventDefault();if(!e.repeat)remember();const n=e.shiftKey?10:1;
   const l=item();l.x=clamp(l.x+(k==='arrowright'?n:k==='arrowleft'?-n:0),-W,2*W);
   l.y=clamp(l.y+(k==='arrowdown'?n:k==='arrowup'?-n:0),-H,2*H);render();
  }
 });
 bind(window,'keyup',()=>{space=false});bind(window,'blur',()=>{holding=space=false;paint()});
 bind(panel,'cancel',e=>{e.preventDefault();dismiss(false)});
 const resize=new ResizeObserver(paint);resize.observe(field);
 // Codex 可能在同一标签内更新锚点。只切换有预览的本项目版本，不丢弃正在进行的编辑。
 bind(window,'hashchange',()=>{
  const p=new URLSearchParams(location.hash.slice(1)),id=p.get('edit');
  if(!panel.open||new URL(location.href).searchParams.get('project')!==bridge.project||!id||!/^[a-f0-9]{32}$/.test(id)||!versions()[id]?.preview)return;
  if(!ready()||dirty||marks.length||box||matte||drag||sending||$('brief').value.trim()||$('cinema').open||room.open)
   return msg('已保留当前操作。结束编辑后可在版本列表查看新画面');
  const name=p.get('view')==='scene'?'map':p.get('view')==='director'?'director':'layers';
  if(id!==base)load(id,false,null,name);
  else {resetLook();section(name)}
 });
 bind(panel,'atelier-refresh',()=>{
  if(!panel.open||!base||pending)return;
  const work=bridge.snapshot();if(!work||work.revision===revision)return;
  // 迟到的重绘只增加可选版本，绝不覆盖未保存的摆放。
  if(work.versions[base]?.sha256===scene){
   revision=work.revision;populate();showJobs();stories();
   if(!sending)msg('项目已更新，可在版本列表查看');
  }
 });
 bind(panel,'close',()=>{
  chart.reset();controller.abort();resize.disconnect();seq++;serial++;cancelAnimationFrame(raf);
  for(const k of ['list','options','jobs','older','cuts','ranges','history','add'])$(k).replaceChildren();
  $('mask').removeAttribute('src');$('brief').value='';canvas.width=1;canvas.height=1;
 });
 // 关系图只读当前底稿。选区从这里交给现有分离和重绘通道，绝不绕过原保存和撤销流程。
 // 取景动画只写入观察倍率与平移，不触碰图层变换。直接操作优先，立即停在当前帧。
 let travel=null;
 function brake(){
  if(!travel)return;
  travel=null;paint();
 }
 function panTo(z,x,y,duration=520){
  if(reduced.matches||!original||!panel.open||Math.abs(zoom-z)+Math.abs(tx-x)+Math.abs(ty-y)<.01){
   travel=null;zoom=z;tx=x;ty=y;paint();return;
  }
  travel={from:[zoom,tx/zoom,ty/zoom],to:[z,x/z,y/z],start:performance.now(),duration};
  paint();
 }
 function glide(){
  if(!travel)return;
  const {from,to,start,duration}=travel,u=clamp((performance.now()-start)/duration,0,1);
  const t=1-(1-u)**4*(1+4*u),mix=(a,b)=>a+(b-a)*t;
  zoom=Math.exp(mix(Math.log(from[0]),Math.log(to[0])));
  tx=zoom*mix(from[1],to[1]);ty=zoom*mix(from[2],to[2]);
  if(u===1){zoom=to[0];tx=to[1]*zoom;ty=to[2]*zoom;travel=null}
  else paint();
 }
 function chartLens(region,touring=false){
  if(!ready())return;
  zoomHome=null;set('inspect-cut','放大主体');set('fit-change','放大这一处');
  if(!region){panTo(1,0,0);return}
  const [x,y,r,b]=region,w=field.clientWidth,h=field.clientHeight,baseRatio=Math.min((w-36)/W,(h-94)/H);
  if(baseRatio<=0)return;
  const targetZoom=clamp(Math.min(w*.72/(r-x),h*.61/(b-y))/baseRatio,1,touring?3.2:8);
  panTo(targetZoom,(W-x-r)*.5*baseRatio*targetZoom,(H-y-b)*.5*baseRatio*targetZoom,touring?1050:550);
 }
 function objectAction(kind,node,other,words,region,regions){
  if(!ready()||dirty||sending||marks.length||matte||box||$('brief').value.trim())
   return msg('已保留当前草稿。请先保存或清除选区与描述');
  resetLook();clearMatte();if(fine)enableFine(false);
  $('plate').value='';plateAuto=false;updateFine();linked=null;
  if(kind==='extract'){
   section('cut');selectLevel('part');box=region;
   points=[node.pin.concat(1)];marks.push('point');$('label').value=node.name.slice(0,40);
   chartLens(box);analyze();return;
  }
  box=region;target='box';
  if(other)linked={outer:box,regions};
  const field=$('brief');field.value=words;borrowedIdea='';
  section('paint');render();chartLens(box);
  field.focus({preventScroll:true});field.setSelectionRange(0,0);field.scrollTop=0;
  msg(kind==='shared'?'两处共用一个选区，整个框内均可变化':other?'已联动两处，确认后才重绘':'已定位 '+node.name+'，请写下想改的地方');
 }
 const chart=window.createSceneReader({$,on,bind,btn,panel,signal,pressed,reduced,paint,msg,
  lens:chartLens,brake,act:objectAction,read:(op,extra)=>checkDirector(op,extra),
  state:()=>({live:tab==='map',original,W,H,scene,ready:ready()})});
 on('explore',()=>{if(ready()&&!dirty){resetLook();section('map')}});
 panel.showModal();load(bridge.id,true);
};


