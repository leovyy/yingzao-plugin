'use strict';
// 仅以本次读图的原图、标记和文字放映。两块画布分开放照片和辅助线，按住时隐去整组指示。
window.createSceneCinema=function({$,bind,on,btn,pressed,reduced,signal,tones,crop,state,land}){
 const dialog=$('cinema'),stage=$('stage'),film=$('film'),overlay=$('glow'),rail=$('chapters'),seek=$('seek');
 const g=overlay.getContext('2d'),still=film.getContext('2d');
 let photo=null,model=null,objects,links=[],route=[],shots=[],byLink=false,index=0,entry,pose,progress=0;
 let playing=false,auto=false,last=0,clock=0,drag=null,hold=false,scrubbing=false,returnTo=null;
 let w,h,W,H,d,visible,resize,target,side='';
 const length=5300,clamp=(v,l=0,h=1)=>Math.max(l,Math.min(h,v));
 const set=(id,text)=>$(id).textContent=text;
 const pad=n=>String(n).padStart(2,'0');
 const ease=t=>{const u=clamp(t);return u*u*(3-2*u)};
 const mix=(a,b,t)=>a+(b-a)*t;
 const active=()=>shots[index];
 const frame=()=>({cx:W*.5,cy:H*.5,scale:Math.min(w/W,h/H)});
 // 一条关系可以有独立于物体总览的焦点。只复制镜头用的标记，绝不改动原图对象与分析记录。
 const optics=$('optics'),plates=['a','b'].map(k=>$('focus-'+k));
 const pixel=document.createElement('canvas');pixel.width=pixel.height=1;
 const sampler=pixel.getContext('2d',{willReadFrequently:true});
 let opticsShot=null,points=null,zoom=1,baseZoom=1,panning=null,focusTick=0,viewer;
 const focused=(node,at)=>at?{...node,pin:at.slice()}:node;
 function linkShot(link){
  const a=focused(objects.get(link.a),link.focus?.[0]),b=focused(objects.get(link.b),link.focus?.[1]);
  return {a,b,link,tone:tones[link.kind],initial:[a.pin,b.pin]};
 }
 function scaleText(v){return Math.round(v*10)/10+'×'}
 function paintPlates(){
  focusTick=0;if(!optics.open||!points)return;
  const size=Math.min(2,window.devicePixelRatio||1);
  const values=plates.map((plate,i)=>{
   const canvas=plate.querySelector('canvas'),pw=plate.clientWidth,ph=plate.clientHeight;
   const cw=Math.max(1,Math.round(pw*size)),ch=Math.max(1,Math.round(ph*size));
   if(canvas.width!==cw||canvas.height!==ch){canvas.width=cw;canvas.height=ch}
   const [x,y]=points[i],ctx=canvas.getContext('2d');
   // 左右共用同一倍率。使用原始像素中心定位，边缘空白不能拉伸或镜像补齐。
   ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,cw,ch);
   ctx.imageSmoothingEnabled=zoom<10;
   const sw=cw/(zoom*size),sh=ch/(zoom*size);
   ctx.drawImage(photo,x+.5-sw/2,y+.5-sh/2,sw,sh,0,0,cw,ch);
   // 读数取自单个原始像素，避开遮罩、光晕和屏幕插值。完全透明时不提供虚假黑色。
   sampler.clearRect(0,0,1,1);sampler.drawImage(photo,x,y,1,1,0,0,1,1);
   const [r,g,b,alpha]=sampler.getImageData(0,0,1,1).data;
   const hex='#'+[r,g,b].map(v=>v.toString(16).padStart(2,'0')).join('').toUpperCase();
   const gray=alpha?Math.round(r*.299+g*.587+b*.114):null;
   const info=plate.querySelector('.op-info');
   info.querySelector('span').textContent=alpha?hex+'　灰度 '+gray+(alpha<255?'　α '+alpha:''):'透明像素';
   info.querySelector('small').textContent=x+' , '+y;
   info.querySelector('i').style.backgroundColor=alpha?hex:'transparent';
   return gray;
  });
  const delta=values[1]-values[0],dist=Math.hypot(points[0][0]-points[1][0],points[0][1]-points[1][1]);
  set('focus-metric','两点相距 '+Math.round(dist*10)/10+' px　·　'+(values.includes(null)?'灰度不可比':'灰度差 '+(delta>0?'+':'')+delta));
  set('focus-scale',scaleText(zoom));
  $('focus-out').disabled=zoom<=.5;$('focus-in').disabled=zoom>=32;
  $('focus-apply').disabled=values.includes(null)||dist===0;
  $('focus-apply').title=values.includes(null)?'请将两处焦点放在可见像素上':!dist?'请分开两处焦点':'只带入放映，不改分析记录';
 }
 function repaint(){
  if(!focusTick&&optics.open)focusTick=requestAnimationFrame(paintPlates);
 }
 function scaleBy(by){
  if(!optics.open||panning)return;
  zoom=clamp(zoom*by,.5,32);repaint();
 }
 function moveFocus(i,x,y){
  if(!points)return;
  const [l,t,r,b]=(i?opticsShot.b:opticsShot.a).box;
  points[i]=[clamp(Math.round(x),l,r-1),clamp(Math.round(y),t,b-1)];
  repaint();
 }
 function openOptics(){
  if(!dialog.open||optics.open||hold||!active()?.link)return;
  pause();progress=1;render();
  opticsShot=active();
  const {a,b,link}=opticsShot;
  points=[a.pin.slice(),b.pin.slice()];
  set('focus-label',link.label);
  optics.showModal();
  const extent=n=>Math.max(n.box[2]-n.box[0],n.box[3]-n.box[1]);
  const span=clamp(Math.min(extent(a),extent(b))*1.45,74,410);
  const size=Math.min(plates[0].clientWidth,plates[0].clientHeight);
  baseZoom=zoom=clamp(Math.round(size/span*10)/10,.5,9);
  plates.forEach((plate,i)=>{
   const n=i?b:a;plate.querySelector('b').textContent=n.name;
   plate.setAttribute('aria-label',(i?'终点 ':'起点 ')+n.name+'，方向键微调焦点');
  });
  paintPlates();
  viewer=new ResizeObserver(repaint);viewer.observe(plates[0]);
  plates[0].focus({preventScroll:true});
 }
 function stopPan(){
  const p=panning;panning=null;
  if(p&&p.node.hasPointerCapture(p.pid))p.node.releasePointerCapture(p.pid);
 }
 function closeOptics(apply=false){
  if(!optics.open)return;
  stopPan();viewer?.disconnect();cancelAnimationFrame(focusTick);focusTick=0;
  if(apply&&opticsShot===active()){
   // 提交前同步核验最后一次微调，避免用户在下一帧绘制前确认透明点。
   paintPlates();if($('focus-apply').disabled)return;
   const s=opticsShot;
   s.a=focused(s.a,points[0]);s.b=focused(s.b,points[1]);target=null;
   s.adjusted=points.some((p,i)=>p.some((v,k)=>v!==s.initial[i][k]));
  }
  optics.close();
  for(const el of plates){const c=el.querySelector('canvas');c.width=c.height=1}
  opticsShot=points=null;
  if(apply){progress=1;labelFocus();render()}
 }
 function labelFocus(){
  $('optic').hidden=!active()?.link;
  set('optic',active()?.adjusted?'已调焦':'双点对焦');
 }
 on('optic',openOptics);
 on('focus-leave',()=>closeOptics());
 on('focus-apply',()=>closeOptics(true));
 on('focus-reset',()=>{
  if(!opticsShot)return;
  stopPan();points=opticsShot.initial.map(p=>p.slice());zoom=baseZoom;paintPlates();
 });
 on('focus-in',()=>scaleBy(1.35));on('focus-out',()=>scaleBy(1/1.35));
 bind(optics,'cancel',e=>{e.preventDefault();e.stopPropagation();closeOptics()});
 bind(optics,'keydown',e=>{e.stopPropagation()});
 bind(window,'blur',stopPan);
 plates.forEach((node,i)=>{
  bind(node,'pointerdown',e=>{
   if(!points||panning||e.button!==0||!e.isPrimary)return;
   node.focus({preventScroll:true});node.setPointerCapture(e.pointerId);
   panning={node,pid:e.pointerId,x:e.clientX,y:e.clientY,origin:points[i]};
  });
  bind(node,'pointermove',e=>{
   const p=panning;if(!p||p.node!==node||p.pid!==e.pointerId)return;
   moveFocus(i,p.origin[0]+(p.x-e.clientX)/zoom,p.origin[1]+(p.y-e.clientY)/zoom);
  });
  for(const name of ['pointerup','pointercancel','lostpointercapture'])bind(node,name,e=>{
   if(panning?.node===node&&panning.pid===e.pointerId)stopPan();
  });
  bind(node,'wheel',e=>{if(e.ctrlKey||e.metaKey)return;e.preventDefault();scaleBy(Math.exp(-clamp(e.deltaY,-110,110)*.0025))});
  bind(node,'keydown',e=>{
   if(!points||panning||e.ctrlKey||e.metaKey||e.altKey)return;
   const dir={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
   if(!dir)return;
   e.preventDefault();const n=e.shiftKey?10:1;
   moveFocus(i,points[i][0]+dir[0]*n,points[i][1]+dir[1]*n);
  });
 });
 function scenePose(a,b){
  // 以原图坐标中的取景中心和光学倍率为插值量，不允许单轴伸缩或过度放大小物件。
  const short=w<680,wide=w/h>1.24;
  const all=[a,...(b?[b]:[])];
  const [x,y]=a.pin,[r,t]=b?b.pin:a.pin;
  const bw=Math.max(...all.map(n=>n.box[2]-n.box[0])),bh=Math.max(...all.map(n=>n.box[3]-n.box[1]));
  const dw=Math.max(Math.abs(x-r),.53*bw),dh=Math.max(Math.abs(y-t),.53*bh);
  const min=frame().scale,max=Math.max(min,Math.min(min*5.5,3.6));
  const scale=clamp(Math.min(w*(short?.59:.58)/Math.max(1,dw),h*(short?.31:.49)/Math.max(1,dh)),min,max);
  const middle=(start,end,total,gap,ideal,limit)=>{
   const l=Math.min(start,end),r=Math.max(start,end);
   const low=r-(limit-.5)*total/scale,high=l+(.5-gap)*total/scale;
   return low>high?(l+r)/2:clamp(ideal,low,high);
  };
  // 大屏将注记和标题错开，竖屏在下方留出字幕空间。靠边的小物件不会被裁到画外。
  const cx=middle(x,r,w,.11,(x+r)*.5-(wide?.092:0)*w/scale,.91);
  const cy=middle(y,t,h,short?.135:.12,(y+t)*.5+(short?.135:.082)*h/scale,short?.58:.69);
  const fit=(side,n,k)=>side*scale>=n?clamp(k,n/(2*scale),side-n/(2*scale)):side/2;
  const ax=fit(W,w,cx),ay=fit(H,h,cy);
  return {cx:middle(x,r,w,.09,ax,.91),cy:middle(y,t,h,.115,ay,short?.58:.69),scale};
 }
 function camera(from,to,t){
  const v=ease(t);
  // 远距离切换先略微拉远再落向下一点。倍率按对数变化，弱动态偏好直接到位。
  const pull=Math.min(.35,Math.hypot((to.cx-from.cx)/W,(to.cy-from.cy)/H)*.4);
  const scale=Math.exp(mix(Math.log(from.scale),Math.log(to.scale),v)-Math.sin(Math.PI*v)*pull);
  return {cx:mix(from.cx,to.cx,v),cy:mix(from.cy,to.cy,v),scale};
 }
 function measure(){
  if(!dialog.open||!photo)return;
  w=Math.max(stage.clientWidth,1);h=Math.max(stage.clientHeight,1);
  d=Math.min(2,window.devicePixelRatio||1,Math.sqrt(5600000/(w*h)));
  for(const c of [film,overlay]){
   c.width=Math.max(1,Math.round(w*d));c.height=Math.max(1,Math.round(h*d));
   c.getContext('2d').setTransform(d,0,0,d,0,0);
  }
  entry=frame();target=null;render();
 }
 const screen=([x,y])=>[w*.5+(x-pose.cx)*pose.scale,h*.5+(y-pose.cy)*pose.scale];
 function light(p,r,tone,amount){
  const fade=g.createRadialGradient(...p,0,...p,r);
  fade.addColorStop(0,tone+'e0');fade.addColorStop(.22,tone+'73');fade.addColorStop(1,tone+'00');
  g.save();g.globalAlpha*=amount;g.fillStyle=fade;g.fillRect(p[0]-r,p[1]-r,r*2,r*2);g.restore();
 }
 function marker(p,tone,t,radius=7){
  if(t<=0)return;
  g.save();g.globalAlpha*=ease(t*4);g.lineWidth=1.3;g.strokeStyle=tone;
  g.beginPath();g.arc(...p,radius,0,Math.PI*2);g.stroke();
  g.fillStyle='#fffcef';g.beginPath();g.arc(...p,Math.min(2.4,radius*.35),0,Math.PI*2);g.fill();
  if(t<1&&!reduced.matches){
   g.globalAlpha*=1-t;g.beginPath();g.arc(...p,8+33*t,0,Math.PI*2);g.stroke();
  }
  g.restore();
 }
 function trace(a,b,link,amount,tone){
  const [x,y]=a,[r,v]=b,span=Math.hypot(x-r,y-v);
  if(span<12)return;
  const bend=Math.min(155,span*.23),sign=(x+r<w?1:-1)*(y<v?1:-1);
  const c=(x+r)*.5+(y-v)/span*bend*sign,cy=(y+v)*.5+(r-x)/span*bend*sign;
  const point=f=>[mix(mix(x,c,f),mix(c,r,f),f),mix(mix(y,cy,f),mix(cy,v,f),f)];
  g.save();g.lineCap='round';
  if(!link.seen)g.setLineDash([4,7]);
  g.beginPath();g.moveTo(x,y);g.quadraticCurveTo(mix(x,c,amount),mix(y,cy,amount),...point(amount));
  g.strokeStyle='#07111a75';g.lineWidth=3;g.stroke();g.strokeStyle=tone+'cd';g.lineWidth=1.2;g.stroke();
  if(amount>.02&&amount<1){
   g.setLineDash([]);g.globalCompositeOperation='lighter';
   for(let k=0;k<20;k++){
    const t=amount-k*.007;if(t<.007)break;
    g.lineWidth=2.8-k*.1;g.globalAlpha=(1-k/20)*.8;
    g.beginPath();g.moveTo(...point(t-.007));g.lineTo(...point(t));g.stroke();
   }
   g.globalAlpha=1;light(point(amount),26,tone,.85);
   g.fillStyle='#fffff1';g.beginPath();g.arc(...point(amount),2.8,0,Math.PI*2);g.fill();
  }
  g.restore();
 }
 // 字幕按终点构图避让两处焦点。读者拖动播放头时保持一侧，不逐帧左右跳动。
 function compose(a,b){
  const next=scenePose(a,b),nodes=b?[a,b]:[a];
  const pins=nodes.map(n=>[(n.pin[0]-next.cx)*next.scale+w/2,(n.pin[1]-next.cy)*next.scale+h/2]);
  const weigh=flip=>pins.reduce((sum,p)=>{
   const x=flip?w-p[0]:p[0],y=p[1];
   return sum+clamp((w*.57-x)/(.32*w))*clamp((y-h*.36)/(.26*h));
  },0);
  side=w>670&&weigh(false)>weigh(true)+.01?'right':'left';
  dialog.dataset.caption=side;
  return next;
 }
 function feather(x,y,pw,ph){
  if(hold)return;
  // 竖幅放在横屏或反过来时，原画软过渡至自身取色的背景；按住查看原画立即还原。
  still.save();still.globalCompositeOperation='destination-in';
  const smooth=(x0,y0,x1,y1)=>{
   const grad=still.createLinearGradient(x0,y0,x1,y1);
   grad.addColorStop(0,'#0000');grad.addColorStop(.48,'#0009');grad.addColorStop(1,'#000');
   still.fillStyle=grad;still.fillRect(0,0,w,h);
  };
  const ew=Math.min(pw*.12,w*.09),eh=Math.min(ph*.15,h*.105);
  if(x>-ew)smooth(x,0,x+ew,0);
  if(x+pw<w+ew)smooth(x+pw,0,x+pw-ew,0);
  if(y>-eh)smooth(0,y,0,y+eh);
  if(y+ph<h+eh)smooth(0,y+ph,0,y+ph-eh);
  still.restore();
 }
 function render(){
  if(!dialog.open||!active()||!photo||!w)return;
  const {a,b,link,tone}=active();
  const time=reduced.matches?1:progress;
  const arrive=target||=(compose(a,b));
  pose=camera(entry||frame(),arrive,time/(byLink?.32:.38));
  if(!reduced.matches)pose.scale*=1+.032*ease((time-.35)/.65);
  const [x,y]=screen([0,0]);
  still.clearRect(0,0,w,h);
  still.drawImage(photo,x,y,W*pose.scale,H*pose.scale);
  feather(x,y,W*pose.scale,H*pose.scale);
  g.clearRect(0,0,w,h);
  const from=screen(a.pin);let radius=7;
  if(link){
   const pass=ease((time-.25)/.44),to=screen(b.pin);
   trace(from,to,link,pass,tone);
   radius=clamp(Math.hypot(to[0]-from[0],to[1]-from[1])*.31,1.7,7);
   marker(to,tone,(time-.62)/.31,radius);
  }
  marker(from,tone,(time-.11)/.32,radius);
  seek.value=Math.round(progress*1000);seek.style.setProperty('--amount',progress*100+'%');
  seek.setAttribute('aria-valuetext',Math.round(progress*100)+'%');
 }
 function reflect(){
  pressed($('run'),playing);
  $('run').setAttribute('aria-label',playing?'暂停':progress>=1?'重播':'播放');
  $('cut-prev').disabled=index===0;
  $('cut-next').disabled=index===shots.length-1;
  dialog.dataset.play=String(playing);
 }
 function pause(){
  playing=false;cancelAnimationFrame(clock);clock=0;reflect();
 }
 function tick(now){
  clock=0;if(!dialog.open||!playing)return;
  // 切到后台不跨镜，页面回来后继续由用户决定节奏。
  const delta=clamp(now-last,0,150);last=now;
  progress=clamp(progress+delta/length);render();
  if(progress>=1){
   if(auto&&index+1<shots.length){jump(index+1,true);return}
   pause();return;
  }
  clock=requestAnimationFrame(tick);
 }
 function run(){
  if(!dialog.open||playing)return;
  if(progress>=1){jump(auto&&index===shots.length-1?0:index,true,true);return}
  playing=true;last=performance.now();reflect();clock=requestAnimationFrame(tick);
 }
 function jump(i,play=false,fromWide=false){
  if(!shots.length)return;
  pause();entry=fromWide||!pose?frame():{...pose};index=clamp(i,0,shots.length-1);
  target=null;progress=reduced.matches&&!play?1:0;
  const {a,b,link,tone}=active(),type=link?link.kind+'　/　'+(link.seen?'可见':'推测'):a.depth;
  labelFocus();dialog.style.setProperty('--light',tone);
  const typeNode=$('shot-type');typeNode.textContent=type;
  if(link){
   const detail=document.createElement('span');
   detail.textContent=a.name+'   →   '+b.name;typeNode.append(detail);
  }
  set('shot-count',pad(index+1)+'　/　'+pad(shots.length));
  set('shot-name',link?link.label:a.name);
  set('shot-text',link?link.clue:a.detail);
  set('format',link?'关系放映':'视线巡游');
  $('film').setAttribute('aria-label',link?a.name+'　'+link.label+'　'+b.name:a.name);
  for(const [j,button] of Array.from(rail.children).entries())pressed(button,j===index);
  const chosen=rail.children[index];
  rail.scrollTo({left:chosen.offsetLeft+chosen.offsetWidth/2-rail.clientWidth/2,behavior:reduced.matches?'instant':'smooth'});
  // 文字与下一个画面错开半拍，停止时也可以直接查看结论。
  if(!reduced.matches){
   const node=dialog.querySelector('.ci-story');
   node.getAnimations().forEach(a=>a.cancel());
   node.animate([{opacity:0,transform:'translateY(13px)'},{opacity:1,transform:'none'}],{duration:580,easing:'cubic-bezier(.16,1,.3,1)'});
  }
  reflect();render();
  if(play)run();
  else if(!reduced.matches){progress=1;reflect();render()}
 }
 function select(linkMode,at,init=false){
  byLink=linkMode;auto=!byLink&&!reduced.matches;
  shots=byLink?links:route;
  if(!shots.length)return;
  pressed($('by-route'),!byLink);pressed($('by-link'),byLink);
  $('by-link').disabled=!links.length;$('by-route').disabled=!route.length;
  rail.replaceChildren();
  rail.classList.toggle('ci-few',byLink&&shots.length<=6);
  for(const [i,s] of shots.entries()){
   const title=s.link?s.a.name+' · '+s.link.label+' · '+s.b.name:s.a.name;
   const thumb=btn('',()=>jump(i,!reduced.matches),title);
   thumb.setAttribute('aria-label',pad(i+1)+'　'+title);
   thumb.style.setProperty('--ink',s.tone);thumb.append(crop(s.a));
   const num=document.createElement('span');num.textContent=pad(i+1);thumb.append(num);
   if(byLink&&shots.length<=6){
    const word=document.createElement('b');word.textContent=s.link.label;thumb.append(word);
   }
   rail.append(thumb);
  }
  jump(Math.max(0,at),!reduced.matches,init);
 }
 function open({data,node,edge,matches,relation}){
  if(dialog.open||!data?.objects.length||!state().ready)return;
  const active=state();photo=active.original;model=data;W=active.W;H=active.H;
  objects=new Map(model.objects.map(n=>[n.id,n]));
  links=model.links.filter(matches).map(linkShot);
  // 创意路径完全沿用这份观察。没有连线或没有路线时也能单独查看片段，不补造关联。
  const ids=model.trail?.length?model.trail:[node.id];
  route=ids.map(id=>({a:objects.get(id),tone:'#d0e9fc'})).filter(s=>s.a);
  if(!links.length&&!route.length){photo=null;return}
  returnTo=document.activeElement;
  const canvas=$('atmosphere');
  canvas.width=96;canvas.height=64;canvas.getContext('2d').drawImage(photo,0,0,96,64);
  dialog.showModal();dialog.dataset.clean='false';
  measure();
  resize=new ResizeObserver(()=>{if(dialog.open&&(w!==stage.clientWidth||h!==stage.clientHeight))measure()});
  resize.observe(stage);
  const use=relation&&links.length>0||!route.length;
  select(use,use?links.findIndex(s=>s.link===edge):0,true);
 }
 function hide(){
  if(!photo&&!dialog.open)return;
  closeOptics();pause();resize?.disconnect();drag=null;hold=scrubbing=false;
  if(dialog.open)dialog.close();
  photo=model=entry=pose=objects=null;shots=[];links=[];route=[];
  for(const c of [film,overlay,$('atmosphere')])c.width=c.height=1;
  rail.replaceChildren();
  if(returnTo?.isConnected&&state().live)returnTo.focus({preventScroll:true});
  returnTo=null;
 }
 function clean(on){
  if(on===hold)return;
  hold=on;dialog.dataset.clean=String(on);
  render();
  if(on){visible=playing;pause()}else if(visible&&!document.hidden)run();
 }
 function step(delta){
  if(index+delta>=0&&index+delta<shots.length)jump(index+delta,!reduced.matches);
 }
 on('curtain',hide);
 on('land',()=>{
  const {a,link}=active();hide();land(a,link);
 });
 on('by-link',()=>{
  const id=active().a.id;
  if(!byLink)select(true,links.findIndex(s=>s.a.id===id||s.b.id===id));
 });
 on('by-route',()=>{
  if(byLink)select(false,route.findIndex(s=>s.a.id===active().a.id));
 });
 on('cut-next',()=>step(1));on('cut-prev',()=>step(-1));on('run',()=>playing?pause():run());
 bind(seek,'input',()=>{scrubbing=true;pause();progress=+seek.value/1000;reflect();render()});
 bind(seek,'change',()=>{scrubbing=false});
 bind(dialog,'cancel',e=>{e.preventDefault();e.stopPropagation();hide()});
 bind(dialog,'keydown',e=>{
  e.stopPropagation();
  if(optics.open||e.altKey||e.metaKey||e.ctrlKey)return;
  if(e.key==='f'||e.key==='F'){e.preventDefault();openOptics();return}
  if(e.target===seek||e.target===$('optic')&&e.key===' ')return;
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();step(e.key==='ArrowLeft'?-1:1)}
  if(e.key===' '&&e.target!==$('raw-view')){
   e.preventDefault();if(!e.repeat)playing?pause():run();
  }
 });
 bind(rail,'wheel',e=>{
  if(Math.abs(e.deltaY)>Math.abs(e.deltaX)&&rail.scrollWidth>rail.clientWidth){e.preventDefault();rail.scrollLeft+=e.deltaY}
 });
 for(const target of [stage,$('raw-view')]){
  bind(target,'pointerdown',e=>{
   if(e.button!==0||!e.isPrimary||drag||scrubbing)return;
   drag=[e.clientX,e.clientY,target];target.setPointerCapture(e.pointerId);clean(true);
  });
  bind(target,'pointerup',e=>{
   if(!drag)return;
   const [x,y,node]=drag;drag=null;clean(false);
   if(node===stage&&Math.abs(e.clientX-x)>Math.max(43,Math.abs(e.clientY-y)*1.3))step(e.clientX<x?1:-1);
  });
  bind(target,'lostpointercapture',()=>{drag=null;clean(false)});
 }
 bind($('raw-view'),'keydown',e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();clean(true)}});
 bind($('raw-view'),'keyup',()=>clean(false));
 bind($('raw-view'),'blur',()=>{if(!drag)clean(false)});
 const suspend=()=>{if(dialog.open){visible=false;drag=null;scrubbing=false;clean(false);pause()}};
 bind(window,'blur',suspend);bind(document,'visibilitychange',()=>{if(document.hidden)suspend()});
 bind(reduced,'change',()=>{if(dialog.open){auto=false;pause();render()}});
 signal.addEventListener('abort',hide,{once:true});
 return {open,close:hide};
};
