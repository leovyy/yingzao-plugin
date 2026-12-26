'use strict';
// 画廊只负责看图与项目内选择。生成、验收和任务调度仍由宿主及原有工作台负责。
window.YingzaoGallery=(()=>{
 const by=id=>document.getElementById('gy-'+id);
 const dialog=document.getElementById('gy'),launch=document.getElementById('gs-launch');
 const frame=by('frame'),desk=by('desk'),art=by('art'),guide=by('guide');
 const old=by('old'),before=old.querySelector('img'),line=by('line'),slide=by('slide'),press=by('press');
 const modes=[...dialog.querySelectorAll('[data-mode]')],list=by('list'),other=by('other');
 const value='只借所选细节，其他部分自由发挥。';
 let pid,work,write,key,part='',mode='art',series=true,clean=false,held=false,stamp='',timer;
 let editing=false,drag=null,region=null,keys=[],order=[],shown=[],busy=false,rack=false;
 const version=k=>work.versions[k],number=k=>'V'+String(keys.indexOf(k)+1).padStart(2,'0');
 const label=k=>version(k).label|| (version(k).layer?'字层':version(k).parameters?.target?'局部合成':version(k).parent?'局部修改':'底稿');
 const url=k=>new URL('api/file/'+encodeURIComponent(version(k).preview),location.href).href;
 // 看图建议不覆盖用户标记，隐藏后仍能单独浏览手工标记。
 let eye=true;
 const sight=k=>version(k)?.observations?.find(n=>n.id===version(k).sight_note);
 function marks(k){
  const suggestions=eye?Object.entries(sight(k)?.sights||{}).map(([name,r])=>[name,r.box]):[];
  return {...Object.fromEntries(suggestions),...version(k).focus};
 }
 const rect=k=>Object.hasOwn(marks(k),part)?marks(k)[part]:null;
 by('eye').onclick=()=>{eye=!eye;part='';editing=false;render()};
 const source=k=>version(k).revision_of||version(k).parent||version(k).derived_from;
 const groups=()=>Object.keys(work.ideas||{}).map(id=>[id,keys.filter(k=>version(k).idea===id&&version(k).preview)]).filter(([,v])=>v.length);
 let results=false,motif='';
 const takes=new Map();
 // 每次盲看独立洗牌。只在本地暂存偏好，绝不据此切换项目当前稿。
 let duel=null;
 function beginDuel(id,items){
  const pool=[...items];
  for(let i=pool.length-1;i>0;i--){
   const j=Math.floor(Math.random()*(i+1));
   [pool[i],pool[j]]=[pool[j],pool[i]];
  }
  duel={id,pool,pick:null,reveal:false};
  exhibit();by('exhibit').scrollTop=0;
 }
 function exhibit(){
  const deck=by('exhibit'),rows=groups(),scroll=deck.scrollTop;
  const screening=work.screening;
  // 项目明确指定的素材优先陈列。与审片结论、人工验收、当前编辑版本各自独立。
  const preferredArt=new Map();
  for(const c of Object.values(work.choices||{})){
   const row=version(c.base);
   if(c.attribute==='项目首选画面'&&row?.preview&&row.idea)preferredArt.set(row.idea,c.base);
  }
  deck.classList.toggle('directed',!!screening);
  deck.replaceChildren();deck.style.setProperty('--count',Math.min(3,rows.length));
  function make(tag,cls,text){
   const el=document.createElement(tag);el.className=cls;if(text)el.textContent=text;return el;
  }
  const group=duel&&rows.find(([id])=>id===duel.id);
  // 刷新时如果候选发生变化，退回全览，避免字母所指的图被换掉。
  if(!group||group[1].length!==duel.pool.length||!duel.pool.every(k=>group[1].includes(k)))duel=null;
  if(duel){
   const {id,pool,pick,reveal}=duel;
   deck.style.setProperty('--count',Math.min(5,pool.length));
   const bar=make('nav','gy-memory gy-duelbar');
   const back=make('button','gy-return','← 全部作品'),toggle=make('button','gy-reason',reveal?'收起选片理由':'揭晓选片理由');
   back.onclick=()=>{duel=null;exhibit();deck.scrollTop=0};
   toggle.onclick=()=>{duel.reveal=!reveal;exhibit();deck.querySelector('.gy-reason').focus({preventScroll:true})};
   toggle.setAttribute('aria-pressed',reveal);
   bar.append(back,make('span','',work.ideas[id].title),toggle);
   deck.append(bar);
   for(const [i,k] of pool.entries()){
    const tag=i<26?String.fromCharCode(65+i):String(i+1);
    const card=make('article','gy-print gy-blind'),head=make('div','gy-printhead');
    const image=new Image(),b=make('button','gy-poster portrait');
    image.src=url(k);image.alt='候选 '+tag;b.append(image);
    head.append(make('span','',tag));
    const mark=make('button','gy-mark',pick===k?'★ 我的选择':'暂选这张');
    mark.setAttribute('aria-pressed',pick===k);
    mark.onclick=()=>{
     duel.pick=pick===k?null:k;exhibit();
     deck.querySelectorAll('.gy-mark')[i].focus({preventScroll:true});
    };
    head.append(mark);card.append(head,b);deck.append(card);
    // 揭晓前看大图仍隐去版本、来源和评价，避免通过悬停或读屏提前泄露。
    b.setAttribute('aria-expanded','false');
    b.onclick=()=>{
     const zoom=card.classList.toggle('gy-zoom');
     b.setAttribute('aria-expanded',zoom);
     // 跨行放大后保持点击的原图在视口内，收起时返回同一张。
     b.scrollIntoView({block:'nearest',inline:'nearest'});
    };
    if(reveal){
     const decision=screening?.latest?.[k];
     const result=screening?.recheck?.includes(k)?'待复查':screening?.picks?.[id]===k?'导演推荐':({keep:'保留',pass_over:'暂不采用',explore:'再试一版'})[decision?.verdict]||'未评审';
     const note=make('div','gy-reading');
     note.append(make('b','',number(k)+' · '+result),make('div','',screening?.blocked?.[k]?.join('，')||decision?.reason||sight(k)?.finding||'暂无看图记录'));
     card.append(note);
    }
   }
   deck.scrollTop=scroll;return;
  }
  // 同一线索在不同作品里有各自的取景。只对照可见分支，不从其他稿件推断坐标。
  const names=new Map();
  for(const [,items] of rows){
   const seen=new Set(items.flatMap(k=>Object.keys(sight(k)?.sights||{})));
   for(const name of seen)names.set(name,(names.get(name)||0)+1);
  }
  const common=[...names].filter(([,n])=>n>1).sort((a,b)=>b[1]-a[1]);
  if(!eye||!common.some(([name])=>name===motif))motif='';
  if(eye&&common.length){
   const bar=make('nav','gy-memory');
   bar.setAttribute('aria-label','世界记忆');
   bar.append(make('span','','世界记忆'));
   for(const name of ['',...common.map(([n])=>n)]){
    const b=make('button','',name||'整幅');
    b.setAttribute('aria-pressed',name===motif);
    b.onclick=()=>{motif=name;exhibit();deck.querySelector('.gy-memory [aria-pressed=true]')?.focus({preventScroll:true})};
    bar.append(b);
   }
   deck.append(bar);
  }
  for(const [i,[id,items]] of rows.entries()){
   const idea=work.ideas[id],entry=make('article','gy-print'),head=make('div','gy-printhead');
   const poster=make('button','gy-poster'),image=new Image(),note=make('div','gy-reading');
   const rail=make('div','gy-takes'),refs=make('div','gy-originals'),take=make('div','gy-take');
   const compare=make('button','gy-reveal','划动看修改 ↗'),choice=make('details','gy-cut');
   head.append(make('span','',String(i+1).padStart(2,'0')),make('b','',idea.title));
   if(items.length>1){
    const enter=make('button','gy-duel','同题盲看');
    enter.onclick=()=>beginDuel(id,items);
    head.append(enter);
   }
   poster.append(image);take.append(rail,compare);
   function visit(k,view){
    results=true;series=false;rack=false;part=view==='art'?motif:'';mode=view;slide.value=50;choose(k);
   }
   function display(k){
    const row=version(k);
    image.alt=label(k);image.src=url(k);poster.onclick=()=>visit(k,'art');
    const seen=sight(k)?.sights,area=motif&&seen&&Object.hasOwn(seen,motif)?seen[motif]:null;
    const latest=row.observations?.at(-1);
    // 按实际比例展示竖构图。看局部时仍回到统一的对照视口。
    poster.classList.toggle('portrait',!area&&row.size[1]>row.size[0]);
    const decision=screening?.latest?.[k];
    const featured=preferredArt.get(id)===k;
    choice.hidden=!decision||!eye||!!motif;
    choice.open=false;choice.replaceChildren();
    if(!choice.hidden){
     const verdict=screening.recheck.includes(k)?'待复查':({keep:'导演推荐',explore:'再试一版',pass_over:'暂不采用'})[decision.verdict];
     // 旧推荐失效时先展示待查项，避免历史理由被误当作本次结论。
     choice.append(make('summary','',verdict+' · '+decision.composition));
     if(screening.blocked?.[k])choice.append(make('p','',screening.blocked[k].join('，')));
     choice.append(make('p','',(screening.recheck.includes(k)?'原记录 · ':'')+decision.reason));
     if(decision.discovery)choice.append(make('p','',decision.discovery));
    }
    if(featured&&!choice.hidden){
     const summary=choice.querySelector('summary');
     summary.textContent='项目首选 · 查看此前审片记录';
    }
    note.textContent=featured&&!motif?'项目首选画面 · '+label(k):motif?(area?.reason||'这版没有标记「'+motif+'」，显示整幅。'):(eye&&latest?.finding||idea.direction);
    poster.classList.toggle('gy-detail',!!area);
    image.style.cssText='';
    if(area){
     // 同比例缩放并将视口限制在原图内，不拉伸人脸或用空白补边。
     const [W,H]=row.size,[x,y,r,b]=area.box;
     // 小胸针不强行放满画幅，最多放大到原整幅视角的五倍。
     const full=Math.min(W,H*1.5);
     const width=Math.min(full,Math.max(full/5,Math.max(r-x,(b-y)*1.5)*1.22)),height=width/1.5;
     const left=Math.max(0,Math.min(W-width,(x+r-width)/2)),top=Math.max(0,Math.min(H-height,(y+b-height)/2));
     Object.assign(image.style,{width:W/width*100+'%',height:H/height*100+'%',left:-left/width*100+'%',top:-top/height*100+'%'});
    }
    const changes=latest?.changes;
    if(eye&&!motif&&latest&&!featured){
     const details=[...(screening?.blocked?.[k]||[]),...(screening?.blocked?.[k]?[]:changes?.resolved||[]).map(s=>'已改善 · '+s),
       ...(latest.checks||[]).filter(c=>c.status==='issue').map(c=>'待调整 · '+c.trait),
       ...new Set([...(changes?.pending||[]),...(latest.checks||[]).filter(c=>c.status==='unknown').map(c=>c.trait)].map(s=>'待复查 · '+s))];
     if(details.length){
      const summary=make('details','gy-progress');
      summary.append(make('summary','',details.join('　')),make('p','',latest.next_step));
      const parent=version(row.derived_from)?.observations?.find(n=>n.id===row.feedback_observation);
      if(parent)summary.append(make('p','','上次观察 · '+parent.finding));
      note.append(summary);
     }
    }
    compare.hidden=!version(source(k))?.preview;compare.onclick=()=>visit(k,'wipe');
    refs.replaceChildren();
    // 只展示实际送出且未撤回的参考，不根据灵感连线猜测输入。
    for(const card of row.references||[]){
     const pin=work.pins?.[card.id];
     if(!pin?.preview)continue;
     const b=make('button','gy-ref'),thumb=new Image();
     thumb.src=new URL('api/file/'+encodeURIComponent(pin.preview),location.href);thumb.alt=pin.attribute;
     b.append(thumb,make('span','',pin.attribute));b.title='查看来源 · '+pin.attribute;
     b.disabled=!version(pin.base)?.preview;
     b.onclick=()=>{results=false;series=order.includes(pin.base);mode='art';part='';rack=false;choose(pin.base)};
     refs.append(b);
    }
    if(refs.childElementCount)refs.prepend(make('small','','取自'));
    for(const [n,b] of [...rail.children].entries())b.setAttribute('aria-pressed',items[n]===k);
   }
   for(const k of items){
    const btn=make('button','',number(k));btn.title=label(k);btn.onclick=()=>{takes.set(id,k);display(k)};rail.append(btn);
   }
   // 手动浏览临时优先，其次展示项目首选，最后才采用导演推荐。
   const preferred=preferredArt.get(id)||screening?.picks?.[id];
   const selected=items.includes(takes.get(id))?takes.get(id):items.includes(preferred)?preferred:items.at(-1);
   const has=k=>Object.hasOwn(sight(k)?.sights||{},motif);
   display(motif&&!has(selected)?items.findLast(has)||selected:selected);
   entry.append(head,poster,take,choice,note,refs);deck.append(entry);
  }
  deck.scrollTop=scroll;
 }
 const delivery=by('delivery'),grid=by('dl-grid'),retry=by('dl-retry'),dlSave=by('dl-save');
 let batch=new Set(),packing=false,available=[];
 function updateDelivery(){
  const n=batch.size;
  by('dl-count').textContent='已选 '+n+' / '+available.length+' 幅';
  by('dl-all').textContent=n===available.length?'清空':'全选';
  for(const card of grid.children)card.setAttribute('aria-pressed',batch.has(card.dataset.key));
  for(const el of delivery.querySelectorAll('button:not(#gy-dl-close), input'))el.disabled=packing;
  dlSave.disabled=packing||!n;dlSave.textContent=packing?'正在压缩并验证…':n>1?'下载 '+n+' 幅 · ZIP':'下载原尺寸作品';
  retry.hidden=true;
  by('dl-status').textContent=packing?'逐张核对尺寸、颜色和透明度，请稍候。':'保留原稿。多张按选择顺序打包，仅含已勾选的图片。';
 }
 function downloadPanel(id){
  if(!version(id)?.preview)return;
  if(packing){if(batch.size&&!delivery.open)delivery.showModal();else notice('正在处理上一次下载，请稍候。');return}
  // 锁定本次看到的版本列表。等待期间的新回图不能自动加入交付。
  available=keys.filter(k=>version(k).preview);
  batch=new Set([id]);grid.replaceChildren();
  for(const k of available){
   const card=document.createElement('button'),img=new Image(),caption=document.createElement('span');
   card.dataset.key=k;img.alt='';img.loading='lazy';img.src=url(k);
   caption.textContent=number(k)+' · '+label(k);card.title=caption.textContent+'  '+version(k).size.join(' × ');
   card.onclick=()=>{if(!packing){if(batch.has(k))batch.delete(k);else batch.add(k);updateDelivery()}};
   card.append(img,caption);grid.append(card);
  }
  by('dl-series').hidden=!order.length;
  updateDelivery();delivery.showModal();
  grid.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest'});
 }
 by('get').onclick=()=>downloadPanel(key);
 by('dl-close').onclick=()=>delivery.close();
 by('dl-all').onclick=()=>{batch=new Set(batch.size===available.length?[]:available);updateDelivery()};
 by('dl-series').onclick=()=>{batch=new Set(order.filter(k=>available.includes(k)));updateDelivery()};
 for(const el of delivery.querySelectorAll('input'))el.onchange=updateDelivery;
 dlSave.onclick=async()=>{
  if(packing||!batch.size)return;
  const project=pid,ids=[...batch],encoding=delivery.querySelector('input:checked').value;
  packing=true;updateDelivery();
  let result;
  try{result=await write('export',{encoding,...(ids.length===1?{base:ids[0]}:{versions:ids})})}
  catch(error){if(pid===project)notice(error.message)}
  finally{packing=false}
  if(pid!==project)return;
  updateDelivery();
  const info=result?.delivery,status=by('dl-status');
  if(!info?.verified||!result.link){status.textContent='未取得下载回执，请核对项目状态。';return}
  const size=n=>n>=1048576?(n/1048576).toFixed(2)+' MiB':Math.ceil(n/1024)+' KiB';
  const formats=[...new Set(info.items.map(i=>i.format.toUpperCase()))].join(' / ');
  status.textContent='已校验 '+info.items.length+' 幅 · '+formats+'　工作稿 '+size(info.original_bytes)+' → '+size(info.bytes)+(info.format==='zip'?'（含 ZIP 封装）':'');
  retry.href=result.link.href;retry.download=result.link.name;retry.hidden=false;
  if(!delivery.open)notice(status.textContent);
 };
 function notice(message){
  if(dialog.hidden)return;
  clearTimeout(timer);by('toast').textContent=message;by('toast').hidden=false;
  timer=setTimeout(()=>by('toast').hidden=true,3400);
 }
 function fit(){
  if(dialog.hidden||mode==='wall'||!work||!key)return;
  const [w,h]=version(key).size,scale=Math.min(desk.clientWidth/w,desk.clientHeight/h);
  frame.style.width=w*scale+'px';frame.style.height=h*scale+'px';
 }
 new ResizeObserver(fit).observe(desk);
 // 对照栏只按每张原图自己的焦点缩放。未标记时明确显示整图，不能拿别稿坐标猜。
 const crops=new ResizeObserver(entries=>{
  for(const {target:card,contentRect:{width:w,height:h}} of entries){
   if(!card.isConnected||!w||!h)continue;
   const {box,size}=card.crop,[W,H]=size,[x,y,r,b]=box;
   const scale=Math.min(w/(r-x),h/(b-y))*.82;
   const img=card.querySelector('img');
   img.style.width=W*scale+'px';img.style.height=H*scale+'px';
   img.style.left=(w-(x+r)*scale)/2+'px';img.style.top=(h-(y+b)*scale)/2+'px';
  }
 });
 function focusBox(){
  const box=editing?region:rect(key);
  guide.hidden=!box||clean||held||mode!=='art';
  if(guide.hidden)return;
  const [w,h]=version(key).size,[x,y,r,b]=box;
  Object.assign(guide.style,{left:x/w*100+'%',top:y/h*100+'%',width:(r-x)/w*100+'%',height:(b-y)/h*100+'%'});
 }
 function reveal(){
  const wipe=mode==='wipe'&&!clean;
  const percent=held?100:Number(slide.value);
  old.hidden=!held&&!wipe;line.hidden=slide.hidden=!wipe||held;
  line.style.left=percent+'%';old.style.clipPath='inset(0 '+(100-percent)+'% 0 0)';
  if(!old.hidden&&other.value){
   const src=url(other.value);
   if(before.src!==src)before.src=src;
   before.alt='对比稿 '+label(other.value);
  }
  by('info').textContent=held?'对比稿  '+number(other.value):wipe?'左  '+number(other.value)+'     /     右  '+number(key):editing?'拖动画框，标记想看的细节':'';
  focusBox();
 }
 const release=()=>{if(held){held=false;reveal()}};
 function hold(){
  if(dialog.hidden||!other.value||editing||clean||mode==='wall')return;
  held=true;reveal();
 }
 press.onpointerdown=e=>{if(e.button===0){press.setPointerCapture(e.pointerId);hold()}};
 press.oncontextmenu=e=>e.preventDefault();
 press.onpointerup=press.onpointercancel=press.onlostpointercapture=release;
 press.onkeydown=e=>{if([' ','Enter'].includes(e.key)){e.preventDefault();hold()}};
 press.onkeyup=release;window.addEventListener('blur',release);
 document.addEventListener('visibilitychange',release);
 slide.oninput=reveal;other.onchange=reveal;
 function choose(k){
  if(!version(k)?.preview)return;
  // 左右翻图只改变本地视线。只有“选为当前稿”调用 select。
  key=k;mode=mode==='wall'?'art':mode;editing=false;region=null;drag=null;
  other.replaceChildren();render();
  list.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
 }
 // 只展示从本画廊明确借用的局部。依据已保存裁片展示，重画标记不会偷换参考。
 function clips(){
  const pins=Object.entries(work.pins||{}).filter(([,pin])=>pin.value===value);
  if(!pins.length||mode==='wall')rack=false;
  const board=by('board'),tray=by('clips');
  board.hidden=!pins.length||mode==='wall';board.textContent=rack?'返回系列':'灵感夹 · '+pins.length;
  board.setAttribute('aria-pressed',rack);
  tray.hidden=!rack;tray.replaceChildren();list.hidden=rack;
  if(!rack)return;
  by('parts').hidden=by('scope').hidden=true;
  by('count').textContent='灵感夹 / '+pins.length;
  for(const [id,pin] of pins.reverse()){
   const item=document.createElement('div'),view=document.createElement('button'),image=new Image(),remove=document.createElement('button');
   if(pin.preview)image.src=new URL('api/file/'+encodeURIComponent(pin.preview),location.href);
   image.alt=pin.preview?'':'裁片缺失';
   view.append(image,number(pin.base)+'　'+pin.attribute);view.title=pin.attribute+' · 查看来源';
   view.disabled=!version(pin.base)?.preview;
   view.onclick=()=>{part=pin.attribute;choose(pin.base)};
   remove.textContent='撤回';remove.setAttribute('aria-label','撤回 '+pin.attribute);
   remove.onclick=()=>commit('unpin',{choice:id},'已撤回该参考。');
   item.append(view,remove);tray.append(item);
  }
 }
 by('board').onclick=()=>{rack=!rack;render()};
 function cards(){
  const wall=mode==='wall';
  shown=results?groups().flatMap(([,items])=>items):series&&order.length?order:keys;
  by('scope').hidden=!order.length&&!results;
  by('scope').textContent=series?'看全部 '+keys.length+' 张':'看系列 '+order.length+' 张';
  by('count').textContent=(series&&order.length?'系列':'全部')+'  /  '+String(shown.length).padStart(2,'0');
  if(results){by('count').textContent='成图 / '+shown.length;by('scope').textContent='看全部 '+keys.length+' 张'}
  const names=new Set([key,...shown].flatMap(k=>Object.keys(marks(k))));
  if(!names.has(part))part='';
  const parts=by('parts');parts.replaceChildren();parts.hidden=!names.size;
  for(const name of ['',...names]){
   const b=document.createElement('button');b.textContent=name||'整图';
   b.setAttribute('aria-pressed',name===part);b.onclick=()=>{part=name;editing=false;region=null;render()};
   parts.append(b);
  }
  const previous=list.scrollTop,offset=list.scrollLeft;
  crops.disconnect();list.replaceChildren();
  list.style.setProperty('--rows',Math.min(shown.length,3));
  for(const k of shown){
   const card=document.createElement('button'),img=new Image(),caption=document.createElement('span'),box=rect(k);
   card.disabled=!version(k).preview;card.setAttribute('aria-pressed',k===key);card.dataset.key=k;
   card.className='gy-card';img.loading='lazy';img.alt='';img.draggable=false;
   if(!card.disabled)img.src=url(k);
   const suffix=card.disabled?'缺少原图':part&&!box?'未标记':label(k);
   caption.textContent=number(k)+'　'+suffix;card.title=caption.textContent;
   card.append(img,caption);card.onclick=()=>choose(k);
   if(box){card.classList.add('crop');card.crop={box,size:version(k).size};crops.observe(card)}
   if(k===work.current)card.dataset.current='yes';
   list.append(card);
  }
  list.scrollTop=previous;list.scrollLeft=offset;
  if(wall)by('count').textContent+='  张';
 }
 function reference(){
  return Object.entries(work.pins||{}).find(([,p])=>p.base===key&&p.attribute===part&&p.value===value&&JSON.stringify(p.box)===JSON.stringify(rect(key)));
 }
 // 灵感场只使用项目登记过的版本。首屏尊重项目首选，浏览和放大永远不替用户验收。
 const flight=by('flight'),motion=matchMedia('(prefers-reduced-motion: reduce)');
 let spot='',spread=false,lastCount=0,flightStamp='';
 const framed=(k,cls)=>{
  const img=new Image();img.src=url(k);img.alt=label(k);img.className=cls;img.draggable=false;return img;
 };
 function fly(k,wide=false){
  spot=k;key=k;spread=wide;part='';flightStamp='';render();
 }
 // 原图只预览。显式进入编辑才登记底稿；重复查看同一原图复用已有版本。
 let inbox=false,chosenOutput='';
 by('inbox').onclick=()=>{
  inbox=!inbox;clean=spread=false;mode='flight';flightStamp='';render();
 };
 function arrivalView(make,btn,art,info){
  const {items,outputs,active,message,enabled}=work.session;
  const output=outputs.find(o=>o.source===chosenOutput)||outputs.at(-1);
  const title=o=>items.find(i=>i.id===o.deliverable_id)?.name||'原图';
  info.append(make('small','',active?'创作中  /  '+active+' 项执行中':output?'原图  /  '+outputs.length+' 张':'创世纪  /  灵感场'),
   make('h1','',by('title').textContent),make('p','',message||'已连接工作台'));
  const list=make('div','gf-queue');
  for(const [i,item] of items.entries()){
   const count=outputs.filter(o=>o.deliverable_id===item.id||(!o.deliverable_id&&items.length===1)).length;
   const line=make('div','');
   const ref=item.refs?(item.review?'仅审阅 ':'已选参考 ')+item.refs+' 张':'';
   // 钩子可能比流程回执先到，已经可见的原图不能仍写成等待生成。
   const step=count&&item.stage==='等待生成'?'待登记回执':item.stage;
   line.append(make('small','',String(i+1).padStart(2,'0')),make('span','',item.name),
    make('span','',[ref,step,count?count+' 张原图':item.local?'本地制作':step?'':'暂无原图'].filter(Boolean).join(' · ')));
   list.append(line);
  }
  if(items.length)info.append(list);
  if(!output)return;
  const image=make('img','gf-original');image.alt=title(output);
  image.src=new URL('api/file/'+encodeURIComponent(output.preview),location.href);
  image.onerror=()=>{image.alt='无法读取原图，请核对文件';enter.disabled=true};
  const strip=make('div','gf-originals');
  for(const [i,o] of outputs.entries()){
   const tab=btn('',title(o)+' / '+(i+1),()=>{
    chosenOutput=o.source;flightStamp='';premiere();
    flight.querySelector('.gf-originals [aria-pressed=true]')?.focus();
   });
   tab.setAttribute('aria-pressed',o===output);strip.append(tab);
  }
  art.append(image);
  if(outputs.length>1)art.append(strip);
  const existing=keys.find(k=>version(k).source===output.source&&version(k).preview);
  const enter=btn('gf-action',existing?'打开已有底稿':'进入编辑',async()=>{
   const project=pid;enter.disabled=true;
   try{
    const id=existing||(await write('record',{source:output.source}))?.version;
    if(pid!==project||!work||!id||!version(id)?.preview)return;
    inbox=false;window.YingzaoGallery.showVersion(id);
    window.dispatchEvent(new CustomEvent('studio-edit',{detail:id}));
   }finally{enter.disabled=false}
  });
  enter.disabled=!enabled||!output.editable;
  const controls=make('div','gf-controls'),link=make('a','','下载原图');
  link.href=image.src;link.download='';
  controls.append(enter,link);info.append(controls);
  if(!output.editable)info.append(make('p','','此格式仅供预览和下载，精确编辑需要 RGB 或 RGBA 的 PNG 原图。'));
 }
 function premiere(){
  const pool=keys.filter(k=>version(k).preview),rows=groups(),fresh=pool.length>lastCount&&lastCount>0;
  const preferred=Object.values(work.choices||{}).filter(v=>v.attribute==='项目首选画面').map(v=>v.base);
  const picks=rows.map(([id,items])=>items.findLast(k=>preferred.includes(k))||items.find(k=>k===work.screening?.picks?.[id])||items.at(-1));
  if(!pool.includes(spot))spot=preferred.find(k=>pool.includes(k))||key||picks[0]||pool.at(-1);
  if(!spot&&pool.length)spot=pool[0];
  if(fresh&&!flight.querySelector('.gf-picking')&&!spread&&!document.querySelector('dialog[open]')&&work.current===pool.at(-1)){spot=pool.at(-1)}
  key=spot;lastCount=pool.length;
  const sig=JSON.stringify([stamp,spot,spread,inbox]);if(sig===flightStamp)return;flightStamp=sig;
  const make=(tag,cls,text)=>{const el=document.createElement(tag);el.className=cls;if(text)el.textContent=text;return el};
  const btn=(cls,txt,fn)=>{const b=make('button',cls,txt);b.type='button';b.onclick=fn;return b};
  const art=make('div','gf-view'),info=make('section','gf-info'),nav=make('div','gf-scenes');
  const wasOpen=flight.classList.contains('gf-open');
  const glyph=i=>{const el=make('i','pl pl'+i);el.setAttribute('aria-hidden','true');return el};
  flight.replaceChildren(art,info);
  const row=version(spot),idea=work.ideas?.[row?.idea],pending=work.session?.pending||0;
  const receiving=work.session?.managed&&(!row||inbox);
  flight.classList.toggle('gf-managed',!!receiving);
  if(receiving){
   flight.classList.toggle('gf-empty',!work.session.outputs.length);
   flight.classList.remove('gf-open','gf-dream','wide-art');
   arrivalView(make,btn,art,info);return;
  }
  const versionTitle=idea?.title||row?.label||by('title').textContent;
  flight.classList.toggle('gf-empty',!row);flight.classList.toggle('gf-open',!!row&&spread);
  flight.classList.toggle('gf-dream',!row&&!!(pending||work.session?.receiving));
  if(!row){
   const activity=glyph(pending||work.session?.receiving?11:0);
   activity.classList.add('gf-status-icon');info.append(activity);
   info.append(make('small','',pending?'等候回图':'新项目'),make('h1','',by('title').textContent),
    make('p','',work.session?.receiving?'正在接收原图':pending?pending+' 个构思已准备，等待宿主回图':'工作台已连接，等待第一张作品'));
   if(Object.keys(work.ideas||{}).length)info.append(btn('gf-action','浏览创意 ↗',()=>{mode='space';render()}));
   return;
  }
  const family=rows.find(([id])=>row.idea===id)?.[1]||pool;
  const branch=family.length>1?family:pool;
  const collection=spread?branch:pool;
  flight.advance=null;
  const index=collection.indexOf(spot),count=collection.length;
  flight.classList.toggle('wide-art',row.size[0]/row.size[1]>=1.48);
  const openDetail=()=>{
   // 精看始终还原完整画幅，只移动界面中的图层，不改动作品文件。
   const from=flight.querySelector('.gf-original')?.getBoundingClientRect();
   mode='art';series=false;choose(spot);fit();
   if(!motion.matches&&from?.width&&frame.clientWidth){
    const end=frame.getBoundingClientRect();
    const dx=from.left+from.width/2-end.left-end.width/2,dy=from.top+from.height/2-end.top-end.height/2;
    const scale=Math.min(from.width/end.width,from.height/end.height);
    frame.animate([{transform:'translate('+dx+'px,'+dy+'px) scale('+scale+')'},{transform:'none'}],{duration:530,easing:'cubic-bezier(.16,.85,.23,1)'});
   }
  };
  const hero=btn('gf-hero','',openDetail);
  hero.setAttribute('aria-label','精看完整画面');
  hero.append(framed(spot,'gf-original'));art.append(hero);
  const controls=make('div','gf-controls');
  const numberLine=make('small','gf-id',number(spot)+'   /   '+String(pool.length).padStart(2,'0')+'     ·     '+row.size.join(' × '));
  const title=make('h1','',versionTitle);
  const finding=sight(spot)?.finding;
  const line=make('p','gf-copy',preferred.includes(spot)?'项目首选':fresh?'最新回图':finding||'');
  const fan=btn('gf-action',spread?'收起选片':'展开选片',()=>fly(spot,!spread));
  fan.prepend(glyph(10));
  if(count>1)controls.append(fan);
  controls.append(btn('gf-detail','精看原图',openDetail));
  controls.append(btn('gf-detail gf-download','下载素材',()=>downloadPanel(spot)));
  info.append(numberLine,title);
  if(line.textContent){line.title=line.textContent;info.append(line)}
  info.append(controls);
  const cue=make('div','gf-film');
  const next=(at)=>((at%count)+count)%count;
  const moveBy=delta=>{
   const target=collection[next(index+delta)];
   if(!spread||motion.matches||!art.slide){fly(target,spread);return}
   // 松手后沿拖动方向吸附，换图前保留最后一帧，避免重复播放展开动画。
   art.slide(delta);
   clearTimeout(art.settle);
   art.settle=setTimeout(()=>{if(art.isConnected&&mode==='flight'&&spot===collection[index])fly(target,true)},250);
  };
  const rail=make('div','gf-rail');
  const navBtn=(n,title,glyph)=>{
   const b=btn('gf-arrow',glyph,()=>moveBy(n));
   b.title=title;b.setAttribute('aria-label',title);return b;
  };
  if(count>1){
   for(const [i,k] of collection.entries()){
    const c=btn('gf-scene','',()=>fly(k,spread));
    c.setAttribute('aria-pressed',String(spot===k));c.title=label(k);
    const image=framed(k,'');image.loading='lazy';
    c.append(image,make('span','',number(k)));nav.append(c);
   }
   nav.setAttribute('aria-label','底片栏');nav.setAttribute('role','group');
   rail.append(navBtn(-1,'上一张','‹'),nav,navBtn(1,'下一张','›'));
   cue.append(rail);flight.append(cue);
   const chosen=nav.querySelector('[aria-pressed=true]');
   if(chosen)nav.scrollLeft=chosen.offsetLeft-(nav.clientWidth-chosen.offsetWidth)/2;
   flight.advance=moveBy;
   nav.onwheel=e=>{
    if(nav.scrollWidth>nav.clientWidth&&Math.abs(e.deltaY)>Math.abs(e.deltaX)){e.preventDefault();nav.scrollLeft+=e.deltaY}
   };
  }
  if(pending){
   const wait=make('small','gf-pending',pending+' 项待回图'),wheel=glyph(11);
   wait.prepend(wheel);info.append(wait);
  }
  if(spread&&count>1){
   // 连续选片只挂载画面附近的卡片。拖动时沿同一条弧线计算偏移、遮挡和透视。
   const cards=[{card:hero,d:0}];
   const limit=Math.min((count-1)*2,14);
   for(let n=0;n<limit;n++){
    const d=(n%2===0?1:-1)*(1+Math.floor(n/2)),id=collection[next(index+d)];
    const card=btn('gf-reel','',()=>moveBy(d));
    card.title=label(id);card.append(framed(id,''),make('span','',number(id)));
    cards.push({card,d});art.append(card);
   }
   const place=offset=>{
    for(const {card,d} of cards){
     const x=d-offset,a=Math.abs(x),rate=Math.min(a,1);
     const shown=a<count/2||x===count/2;
     card.style.visibility=shown?'visible':'hidden';card.inert=!shown;
     const gap=flight.clientWidth<760?36:30;
     const pos=Math.sign(x)*(gap*rate+Math.max(a-1,0)*10);
     card.style.setProperty('--pos',pos+'cqw');
     card.style.setProperty('--depth',(-rate*16-Math.max(0,a-1)*7)+'cqw');
     card.style.setProperty('--turn',(-Math.sign(x)*rate*48)+'deg');
     card.style.setProperty('--lift',(Math.min(a,4)*1.1)+'cqh');
     card.style.zIndex=String(50-Math.round(a*10));
     card.style.opacity=String(Math.max(0,1-a*.215));
    }
   };
   place(0);art.classList.add('gf-stage');
   const hint=make('span','gf-drag-tip','左右拖动选片　·　轻点中央画面精看');art.append(hint);
   if(!motion.matches&&!wasOpen){
    for(const {card,d} of cards){
     if(!d)continue;
     card.animate([{transform:'translate3d(0,0,-28cqw) rotateY(0deg)',opacity:0},{}],{duration:590,delay:Math.abs(d)*36,fill:'backwards',easing:'cubic-bezier(.2,.78,.16,1)'});
    }
   }
   art.slide=place;
  }
  let dragStart=null,skipClick=false;
  art.onpointerdown=e=>{
   if(e.button||!e.isPrimary||hero.classList.contains('gf-picking')||e.target.closest('.gf-point'))return;
   dragStart={id:e.pointerId,x:e.clientX,y:e.clientY,t:e.timeStamp,moved:false};
  };
  art.onpointermove=e=>{
   if(!dragStart||e.pointerId!==dragStart.id)return;
   const dx=e.clientX-dragStart.x,dy=e.clientY-dragStart.y;
   if(!dragStart.moved){
    if(Math.abs(dx)<8||Math.abs(dx)<Math.abs(dy))return;
    dragStart.moved=true;art.setPointerCapture(e.pointerId);
    art.classList.add('scrubbing');art.getAnimations({subtree:true}).forEach(a=>a.cancel());
   }
   const offset=Math.max(-Math.min(count-1,3),Math.min(Math.min(count-1,3),-dx/Math.max(115,art.clientWidth*.22)));
   if(art.slide)art.slide(offset);
   else if(!motion.matches)hero.style.translate=dx*.48+'px 0';
  };
  art.onpointerup=e=>{
   if(!dragStart||e.pointerId!==dragStart.id)return;
   const {x,t,moved}=dragStart;dragStart=null;
   if(!moved)return;
   skipClick=true;setTimeout(()=>skipClick=false,200);
   const dx=x-e.clientX,v=dx/Math.max(20,e.timeStamp-t);
   art.classList.remove('scrubbing');
   const n=Math.round(dx/Math.max(115,art.clientWidth*.22)+Math.min(.5,Math.max(-.5,v*.28)));
   if(count>1&&(Math.abs(dx)>32||Math.abs(v)>.42))moveBy(spread?Math.sign(dx)*Math.min(count-1,3,Math.max(1,Math.abs(n))):Math.sign(dx));
   else{art.slide?.(0);hero.style.translate=''}
  };
  art.onpointercancel=art.onlostpointercapture=()=>{if(!dragStart)return;dragStart=null;art.classList.remove('scrubbing');art.slide?.(0);hero.style.translate=''};
  art.addEventListener('click',e=>{if(skipClick){e.stopImmediatePropagation();skipClick=false}},true);
  hero.ondragstart=()=>false;
  if(!spread&&!motion.matches)hero.animate([{opacity:.25,scale:'1.018'},{}],{duration:600,easing:'cubic-bezier(.17,.76,.17,1)'});
  
  // 进入选点后完整显示原图，手势不能更改选区的坐标系。

  // 点选原图坐标建立记忆。居中限制在原图范围，选区预览确认后才保存。
  const mark=btn('gf-point','点选一处',()=>{
   const on=!hero.classList.toggle('gf-picking');mark.textContent=on?'点选一处':'取消点选';
   if(on){renderFlight();return}
   hero.onclick=e=>{
    const r=hero.firstChild.getBoundingClientRect(),[w,h]=row.size;
    const ratio=Math.min(r.width/w,r.height/h),x=(e.clientX-r.left-r.width/2)/ratio+w/2,y=(e.clientY-r.top-r.height/2)/ratio+h/2;
    if(x<0||y<0||x>=w||y>=h)return;
    const size=Math.max(1,Math.round(Math.min(w,h)*.34)),l=Math.min(w-size,Math.max(0,Math.round(x-size/2))),t=Math.min(h-size,Math.max(0,Math.round(y-size/2)));
    by('library').click();target(spot,[l,t,l+size,t+size],'');renderFlight();
   };
  });
  function renderFlight(){flightStamp='';premiere()}
  controls.append(mark);
 }

 function render(){
  if(dialog.hidden)return;
  held=false;
  // 模式改变才执行转场，轮询和回执刷新不重播动画。
  const changing=dialog.dataset.view!==mode;dialog.dataset.view=mode;
  if(changing&&!motion.matches){
   const pane=by(({flight:'flight',space:'space',exhibit:'exhibit'})[mode]||'area');
   pane?.animate([{opacity:.22,transform:'translateY(11px) scale(.984)'},{opacity:1,transform:'none'}],{duration:410,easing:'cubic-bezier(.18,.85,.21,1)'});
  }
  const available=groups().length>0;
  if(!available){results=false;if(mode==='exhibit')mode=key?'art':'space'}
  const show=mode==='exhibit';
  modes.find(b=>b.dataset.mode==='exhibit').hidden=!available;
  by('exhibit').hidden=!show;dialog.classList.toggle('exhibit',show);
  const row=version(key),wall=mode==='wall',space=mode==='space';
  dialog.classList.toggle('space',space);by('space').hidden=!space;
  dialog.classList.toggle('wall',wall);dialog.classList.toggle('clean',clean);
  by('back').hidden=!clean;by('revise').hidden=!clean;by('clean').hidden=wall||space||show||!row;
  const others=keys.filter(k=>k!==key&&version(k).preview);
  if(!others.length&&mode==='wipe')mode='art';
  for(const b of modes){b.setAttribute('aria-pressed',b.dataset.mode===mode);b.disabled=!['space','flight'].includes(b.dataset.mode)&&(!row||b.dataset.mode==='wipe'&&!others.length)}
  const on=mode==='flight';
  if(!on)inbox=false;
  // 返回原图时清掉作品试映的视角，避免旧稿控件遮住任务预览。
  if(inbox)by('clean').hidden=true;
  const count=work.session?.outputs?.length||0;
  by('inbox').hidden=!key||!count;
  by('inbox').textContent=inbox?'返回作品':'原图 · '+count;
  by('tune').disabled=inbox||(!key&&(work.session?.managed||!Object.keys(work.sources||{}).length));
  by('library').disabled=inbox||!key;
  flight.hidden=!on;dialog.classList.toggle('flight',on);
  if(on){premiere();return}
  if(show){exhibit();return}
  if(space){universe.show();return}
  cards();clips();
  const note=sight(key),vision=by('vision');
  vision.hidden=wall||rack||!note;
  by('eye').setAttribute('aria-pressed',eye);
  vision.querySelector('span').textContent=eye?(part&&!Object.hasOwn(row.focus||{},part)&&Object.hasOwn(note?.sights||{},part)?note.sights[part].reason:note?.finding||''):'已隐藏建议';
  if(wall)return;
  const selected=other.value;
  other.replaceChildren(...others.map(k=>new Option(number(k)+' · '+label(k),k)));
  other.value=others.includes(selected)?selected:others.includes(source(key))?source(key):others.at(-1)||'';
  other.parentElement.hidden=!others.length;
  if(art.src!==url(key))art.src=url(key);
  art.alt=label(key);by('label').textContent=label(key);by('label').title=label(key);
  by('n').textContent=number(key);by('size').textContent=row.size.join(' × ');
  by('edit').hidden=!editing;
  by('remove').hidden=!Object.hasOwn(row.focus||{},part);by('bottom').hidden=editing;
  by('use').disabled=key===work.current;by('use').textContent=key===work.current?'✓ 当前稿':'选为当前稿';
  by('pin').hidden=!rect(key)||mode!=='art';
  by('pin').textContent=reference()?'撤回参考':'借这处 · '+part;
  by('mark').hidden=mode!=='art';
  frame.classList.toggle('marking',editing);
  fit();reveal();
 }
 function open(){
  duel=null;
  dialog.hidden=false;document.body.classList.add('studio');
  clean=false;rack=false;mode='art';series=order.includes(key);part='';by('toast').hidden=true;
  results=false;
  if(key||work.session){mode='flight';render()}
  else if(!key||Object.keys(work.ideas||{}).length){mode='space';render()}else choose(key);
 }
 launch.onclick=open;
 function leaveStudio(){
  for(const item of document.querySelectorAll('.studio-panel[open],#gy-story[open]'))item.close();
  dialog.hidden=true;document.body.classList.remove('studio');
 }
 by('close').onclick=()=>document.getElementById('studio-log').showModal();
 by('revise').onclick=by('tune').onclick=()=>window.dispatchEvent(new CustomEvent('studio-edit',{detail:key}));
 by('back').onclick=by('clean').onclick=()=>{
  if(mode==='flight'){if(!key)return;mode='art';series=false}
  clean=!clean;editing=false;render()};
 by('scope').onclick=()=>{series=results?false:!series;results=false;render()};
 for(const b of modes)b.onclick=()=>{
  if(['space','exhibit'].includes(b.dataset.mode))results=false;
  if(b.dataset.mode==='flight'&&key&&mode==='art'){spot=key;spread=false;flightStamp=''}
  duel=null;mode=b.dataset.mode;editing=false;render();
 };
 // Escape 逐层返回，永远不退出当前项目。原生对话框先自行处理。
 document.addEventListener('keydown',e=>{
  if(dialog.hidden||document.querySelector('dialog[open]')||e.defaultPrevented)return;
  if(e.key==='Escape'){
   e.preventDefault();
   if(clean||editing||rack){clean=editing=rack=false;render();return}
   if(duel){duel=null;exhibit();return}
   if(mode==='flight'){if(spread||flight.querySelector('.gf-picking'))fly(spot,false);return}
   mode='flight';spread=false;spot=key;flightStamp='';render();return;
  }
  if(mode!=='flight'||!key||e.altKey||e.ctrlKey||e.metaKey||e.target.matches('input,textarea,select'))return;
  if(e.key.toLowerCase()==='f'){e.preventDefault();by('clean').click();return}
  if(['ArrowLeft','ArrowRight'].includes(e.key)){
   e.preventDefault();step(e.key==='ArrowLeft'?-1:1);
  }
 });
 function step(delta){
  if(flight.advance)return flight.advance(delta);
  const items=keys.filter(k=>version(k).preview);
  if(items.length>1)fly(items[(items.indexOf(spot)+delta+items.length)%items.length],spread);
 }
 // 切换焦点会重建缩略图按钮，键盘焦点可能暂时回到文档。
 document.addEventListener('keydown',e=>{
  // 灵感场按 F 已切到看图模式。同一键盘事件不能再次反向切换。
  if(e.defaultPrevented||document.querySelector('dialog[open]')||dialog.hidden||mode==='flight'||mode==='space'||mode==='exhibit'||e.target.matches('input,select')||editing||e.altKey||e.ctrlKey||e.metaKey)return;
  if(e.key.toLowerCase()==='f'&&mode!=='wall'){e.preventDefault();by('clean').click()}
  if(['ArrowRight','ArrowLeft'].includes(e.key)&&mode!=='wall'){
   e.preventDefault();
   const candidates=shown.filter(k=>version(k).preview),n=candidates.length;
   if(n)choose(candidates[(candidates.indexOf(key)+(e.key==='ArrowRight'?1:-1)+n)%n]);
  }
 });
 function point(e){
  const a=frame.getBoundingClientRect(),[w,h]=version(key).size;
  return [Math.max(0,Math.min(w,Math.round((e.clientX-a.left)*w/a.width))),Math.max(0,Math.min(h,Math.round((e.clientY-a.top)*h/a.height)))];
 }
 frame.onpointerdown=e=>{
  if(mode!=='art'||clean||held||e.button!==0||!e.isPrimary)return;
  const [x,y]=point(e);
  if(editing){drag=[x,y];frame.setPointerCapture(e.pointerId);return}
  const hit=Object.entries(marks(key)).filter(([,b])=>x>=b[0]&&x<b[2]&&y>=b[1]&&y<b[3]);
  // 嵌套区域优先选更小的细节，空白处恢复全景。
  const area=([,[l,t,r,b]])=>(r-l)*(b-t);
  part=hit.sort((a,b)=>area(a)-area(b))[0]?.[0]||'';render();
 };
 frame.onpointermove=e=>{
  if(!drag||!editing||!e.isPrimary)return;
  const [x,y]=point(e),[a,b]=drag;
  region=[Math.min(a,x),Math.min(b,y),Math.max(a,x),Math.max(b,y)];focusBox();
 };
 frame.onpointerup=e=>{frame.onpointermove(e);drag=null};
 frame.onpointercancel=()=>{drag=null;region=null;focusBox()};
 by('mark').onclick=()=>{editing=true;region=rect(key);by('field').value=part;render()};
 by('cancel').onclick=()=>{editing=false;region=null;render()};
 async function commit(op,data,message,next){
  if(busy)return;
  const target=pid,base=key;
  busy=true;
  try{
   const result=await write(op,data);
   if(!result||target!==pid||dialog.hidden)return;
   if(key===base&&next!==undefined){part=next;editing=false;region=null}
   render();notice(message);
  }finally{busy=false}
 }
 by('save').onclick=()=>{
  const name=by('field').value.trim();
  if(!name||!region||region[2]<=region[0]||region[3]<=region[1])return notice('请在图上框选细节，并填写名称。');
  commit('focus',{base:key,box:region,attribute:name},'已保存同名焦点，仅用于对照。',name);
 };
 by('remove').onclick=()=>commit('unfocus',{base:key,attribute:part},'已移除本稿标记，独立参考不受影响。','');
 by('use').onclick=()=>commit('select',{base:key},'已切换当前稿，未标记为验收通过。');
 by('pin').onclick=()=>{
  const pinned=reference();
  if(pinned)return commit('unpin',{choice:pinned[0]},'已撤回这处参考。');
  if(rect(key))commit('pin',{base:key,box:rect(key),attribute:part,value,exclude:'不沿用未选区域。'},'已保存到本项目，Agent 可读取。未发送图片。');
 };
 art.onerror=before.onerror=()=>notice('图片读取失败，请核对原稿。');
 // 画面、局部和取舍始终绑定同一版本。浏览和检索不改变选稿，也不触发生图。
 const gt=id=>document.getElementById('gt-'+id),taste=by('taste');
 const lanes={keep:'想保留',avoid:'要避开',explore:'想试试'};
 let aim='keep',origin=null,area=null,lookup=null,nonce=0;
 const elem=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e};
 function picture(k,box){
  const img=elem('img');img.src=url(k);img.alt=number(k);
  if(!box)return img;
  const canvas=elem('canvas'),[x,y,r,b]=box,scale=Math.min(1,1280/Math.max(r-x,b-y));
  canvas.width=Math.max(1,Math.round((r-x)*scale));canvas.height=Math.max(1,Math.round((b-y)*scale));
  img.onload=()=>canvas.getContext('2d').drawImage(img,x,y,r-x,b-y,0,0,canvas.width,canvas.height);
  img.onerror=()=>gt('state').textContent='无法读取选区原稿';
  return canvas;
 }
 function aimAt(name){
  aim=name;
  for(const b of gt('lanes').children)b.setAttribute('aria-pressed',String(b.dataset.taste===aim));
  gt('text').placeholder={keep:'想留下什么？比如火光映进眼睛的那一瞬。',avoid:'具体哪里不对？比如翅根落在腰部。',explore:'下次想怎么变？比如从龙眼倒影里看见远征队。'}[name];
 }
 function target(k,box,topic){
  nonce++;origin=k;area=box?box.slice():null;
  gt('image').replaceChildren(picture(k,area));
  gt('target').textContent=number(k)+'   /   '+label(k)+'   ·   '+(area?'局部 '+(area[2]-area[0])+' × '+(area[3]-area[1]):'完整画面');
  gt('state').textContent='';gt('subject').value=topic;gt('text').value='';
  gt('library').replaceChildren();
  const strip=gt('strip');strip.replaceChildren();
  for(const id of keys.filter(v=>version(v).preview)){
   const b=elem('button');b.append(picture(id,null));b.title=number(id);b.setAttribute('aria-pressed',String(id===k));
   b.onclick=()=>{if(gt('text').value.trim())return gt('state').textContent='请先保存或清空当前文字';target(id,null,'')};
   strip.append(b);
  }
  strip.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'center'});
 }
 async function noteChange(op,args){
  if(busy||!taste.open)return;
  const project=pid,session=nonce;
  busy=true;gt('save').disabled=true;
  try{
   const reply=await write(op,args);
   if(!taste.open||project!==pid||session!==nonce)return;
   if(!reply){gt('state').textContent='未保存，请检查内容是否重复或已变更';return}
   if(op==='remember')gt('text').value='';
   gt('state').textContent=op==='forget'?'已撤回':'已记住，原文直出不受影响';
   notes();
  }finally{busy=false;gt('save').disabled=false}
 }
 function notes(){
  const panel=gt('notes');panel.replaceChildren();
  gt('more').querySelector('summary').textContent='项目记录（'+Object.keys(work.choices||{}).length+'）与参考库';
  const rows=Object.entries(work.choices||{}).reverse();
  if(!rows.length)panel.append(elem('p','选一张图，记下一个具体取舍。也可以先在画廊标记局部。'));
  for(const [id,row] of rows){
   const card=elem('article'),go=elem('button'),content=elem('div'),remove=elem('button','撤回');
   card.dataset.kind=row.intent||'keep';
   const ready=version(row.base)?.preview;
   if(ready)go.append(picture(row.base,row.box));
   go.disabled=!ready;go.setAttribute('aria-label','查看'+row.attribute);
   go.onclick=()=>{if(gt('text').value.trim())return gt('state').textContent='请先保存或清空当前文字';target(row.base,row.box,row.attribute);aimAt(row.intent||'keep')};
   const opposite=rows.some(([,other])=>other.attribute.trim()===row.attribute.trim()&&other.intent&&row.intent&&new Set([row.intent,other.intent]).has('avoid')&&new Set([row.intent,other.intent]).has('keep'));
   content.append(elem('small',(lanes[row.intent]||'已有选择')+'  /  '+number(row.base)+(opposite?'  ·  另有相反取舍':'')),elem('b',row.attribute),elem('p',row.value));
   if(row.exclude)content.append(elem('p','排除 · '+row.exclude));
   remove.onclick=()=>noteChange('forget',{choice:id});
   card.append(go,content,remove);panel.append(card);
  }
 }
 by('library').onclick=()=>{
  if(!version(key)?.preview)return;
  gt('more').open=false;taste.showModal();aimAt('keep');target(key,mode==='art'?rect(key):null,mode==='art'?part:'');notes();
 };
 gt('close').onclick=()=>taste.close();
 taste.addEventListener('close',()=>{nonce++;gt('form').reset();for(const id of ['image','strip','notes','library'])gt(id).replaceChildren()});
 taste.addEventListener('keydown',e=>e.stopPropagation());
 for(const b of gt('lanes').children)b.onclick=()=>aimAt(b.dataset.taste);
 gt('form').onsubmit=e=>{
  e.preventDefault();
  const attribute=gt('subject').value.trim(),value=gt('text').value.trim();
  if(!value)return gt('state').textContent='写一句想法就好';
  noteChange('remember',{base:origin,attribute:attribute||'画面印象',value,intent:aim,...(area?{box:area}:{})});
 };
 gt('find').onclick=async()=>{
  const token=++nonce,panel=gt('library'),attribute=gt('subject').value.trim();
  panel.replaceChildren(elem('p','正在查找相关案例…'));
  try{
   const data=await lookup(attribute);
   if(token!==nonce||!taste.open)return;
   panel.replaceChildren(elem('p',data.related.length?'案例中的取舍 · 不自动应用':'没有匹配的已确认细节'));
   for(const item of data.related){
    for(const kind of ['keep','avoid'])if(item[kind].length)panel.append(elem('p',item.source+' · '+lanes[kind]+'　'+item[kind].join(' / ')));
   }
  }catch{if(token===nonce)panel.replaceChildren(elem('p','检索未完成，请重试'))}
 };

 function sync(project,data,title,send,readTaste){
  lookup=readTaste;
  const changed=pid!==project;
  const hasIdeas=!!Object.keys(data?.ideas||{}).length;
  if(changed||(!data?.current&&!hasIdeas&&!data?.session)){
   if(delivery.open)delivery.close();
   grid.replaceChildren();retry.removeAttribute('href');retry.hidden=true;batch.clear();available=[];
   inbox=false;chosenOutput='';spot='';spread=false;lastCount=0;flightStamp='';flight.replaceChildren();
   if(taste.open)taste.close();
   universe.clear();duel=null;eye=true;results=false;motif='';takes.clear();by('exhibit').replaceChildren();
   leaveStudio();
   // 项目切换时立刻释放旧图与选择，避免比较时闪现另一个项目的画面。
   crops.disconnect();list.replaceChildren();by('clips').replaceChildren();
   art.removeAttribute('src');before.removeAttribute('src');other.replaceChildren();
   work=null;held=editing=clean=rack=false;drag=region=null;
   pid=project;stamp='';key=null;launch.hidden=true;
  }
  if(!data?.current&&!hasIdeas&&!data?.session)return;
  work=data;write=send;keys=Object.keys(work.versions);order=work.lineup||[];
  by('title').textContent=title||'未命名作品';
  const next=JSON.stringify([work.revision,work.session,keys.map(k=>!!version(k).preview)]);
  if(next===stamp)return;
  const first=!stamp;stamp=next;
  if(!version(key)?.preview){
   key=version(work.current)?.preview?work.current:keys.find(k=>version(k).preview);
   editing=false;drag=region=null;
  }
  by('library').disabled=!key;by('tune').disabled=!key&&!Object.keys(work.sources||{}).length;
  if(taste.open)notes();
  launch.hidden=!key&&!hasIdeas&&!work.session;
  if(launch.hidden){leaveStudio();return}
  if(!key&&mode!=='space')mode=work.session?'flight':'space';
  // 首次有稿才自动进入。用户切回制作记录后，轮询不会抢回工作台。
  if(first||dialog.hidden)open();
  else render();
 }
 // 图和灵感共用世界坐标。平移和缩放只操作视窗，不把无限画布栅格化。
 const universe=(()=>{
  const plane=by('viewport'),world=by('world'),nodes=by('nodes'),edges=by('edges');
  const picked=new Set(),dirty=new Map(),pointers=new Map();
  let x=0,y=0,z=1,all=false,first=true,points=new Map(),gesture=null,links=[],isSaving=false;
  const W=382,H=276,gap=56;
  const visible=()=>!dialog.hidden&&mode==='space';
  function clear(){
   first=true;all=false;gesture=null;dirty.clear();picked.clear();pointers.clear();
   points.clear();nodes.replaceChildren();edges.replaceChildren();
  }
  function transform(){
   world.style.transform='translate('+x+'px,'+y+'px) scale('+z+')';
   plane.style.backgroundPosition=x+'px '+y+'px';
   plane.style.backgroundSize=24*Math.pow(2,Math.log2(z)%1)+'px '+24*Math.pow(2,Math.log2(z)%1)+'px';
   by('scale').textContent=Math.round(z*100)+'%';
  }
  function zoom(level,cx=plane.clientWidth/2,cy=plane.clientHeight/2){
   const next=Math.min(6,Math.max(.015,level));
   x=cx-(cx-x)*next/z;y=cy-(cy-y)*next/z;z=next;transform();
  }
  function fitAll(overview=false){
   if(!visible()||!points.size)return;
   const xs=[],ys=[];
   for(const p of points.values()){xs.push(p.x);ys.push(p.y)}
   const l=Math.min(...xs),t=Math.min(...ys),w=Math.max(...xs)+W-l,h=Math.max(...ys)+H-t;
   const narrow=plane.clientWidth<750;
   // 窄屏默认从第一张可读的原稿开始，主动点全览才缩到总图。
   if(narrow&&overview!==true){
    const p=points.values().next().value;
    const column=[...points.values()].filter(a=>Math.abs(a.x-p.x)<W/3);
    const left=Math.min(...column.map(a=>a.x)),right=Math.max(...column.map(a=>a.x))+W;
    z=Math.max(.25,Math.min(1,(plane.clientWidth-36)/(right-left),(plane.clientHeight-158)/H));
    x=(plane.clientWidth-(right-left)*z)/2-left*z;y=64-p.y*z;transform();return;
   }
   z=Math.max(.001,Math.min(1.35,(plane.clientWidth-48)/w,Math.max(80,plane.clientHeight-(narrow?180:122))/h));
   x=(plane.clientWidth-w*z)/2-l*z;y=(plane.clientHeight-h*z)/2-t*z-(narrow?30:6);transform();
  }
  function connect(){
   for(const [a,b,line] of links){
    const left=points.get(a),right=points.get(b);
    const sx=left.x+W/2,sy=left.y+H/2,tx=right.x+W/2,ty=right.y+H/2;
    line.setAttribute('d','M'+sx+' '+sy+' C'+sx+' '+(sy+ty)/2+' '+tx+' '+(sy+ty)/2+' '+tx+' '+ty);
   }
  }
  function place(p){
   p.el.style.transform='translate('+p.x+'px,'+p.y+'px)';
  }
  function buttons(){
   by('savepos').disabled=!dirty.size||isSaving;
   by('clear').hidden=!picked.size;
   by('burst').textContent='✳ 灵感爆发'+(picked.size?' · '+picked.size:'');
   by('burst').disabled=!!work.spark;
   for(const [id,p] of points){
    p.el.classList.toggle('selected',picked.has(id));
    p.el.querySelector('.gy-toggle').setAttribute('aria-pressed',picked.has(id));
   }
  }
  function toggle(id){
   if(picked.has(id))picked.delete(id);else picked.add(id);
   buttons();
  }
  function make(tag,cls,text){
   const el=document.createElement(tag);el.className=cls;if(text)el.textContent=text;return el;
  }
  function show(){
   const ideas=work.ideas||{},ids=Object.keys(ideas);
   // 默认围绕系列展开，同时带出分支所需来源和已回图。可随时切到全部历史。
   const inputs=new Set([...(work.spark?.parents||[]),...ids.flatMap(i=>ideas[i].parents)]);
   const photos=all||!order.length?keys:[...new Set([...order,...keys.filter(k=>version(k).idea||inputs.has(k))])];
   by('range').hidden=!order.length;
   by('range').textContent=all?'回到系列':'展开全部版本';
   by('total').textContent=photos.length+' 幅作品　/　'+ids.length+' 个灵感';
   const waiting=by('wait');waiting.hidden=!work.spark;
   if(work.spark)waiting.querySelector('span').textContent='已留好 '+work.spark.parents.length+' 个起点，回到聊天说「继续发散」';
   links=[];points.clear();nodes.replaceChildren();edges.replaceChildren();
   const cols=Math.max(1,Math.ceil(Math.sqrt(Math.max(3,photos.length+ids.length)*1.35)));
   const columns=photos.length===3&&ids.length<=4?3:Math.min(cols,Math.max(photos.length,ids.length,1));
   const parents=id=>ideas[id]?.parents||[version(id)?.revision_of||version(id)?.idea||source(id)].filter(Boolean);
   const data=[...photos,...ids];
   // 自动排布让每条创意与后续回图形成一列，已保存的手动位置优先。
   const lanes=new Map(),starts=photos.filter(k=>!version(k).idea);
   if(!all&&photos.some(k=>version(k).idea)){
    const stride=Math.max(3,Math.ceil(Math.sqrt(Math.max(starts.length,ids.length)*1.45)));
    starts.forEach((k,i)=>lanes.set(k,[i%stride,Math.floor(i/stride)]));
    let laneRow=Math.ceil(starts.length/stride);
    for(let i=0;i<ids.length;i+=stride){
     let depth=1;
     ids.slice(i,i+stride).forEach((id,j)=>{
      lanes.set(id,[j,laneRow]);
      const returns=photos.filter(k=>version(k).idea===id);
      returns.forEach((k,n)=>lanes.set(k,[j,laneRow+n+1]));
      depth=Math.max(depth,returns.length+1);
     });
     laneRow+=depth;
    }
   }
   for(const [i,id] of data.entries()){
    const thought=ideas[id],j=thought?i-photos.length:i;
    const el=make('article',thought?'gy-note':'gy-photo');
    el.dataset.id=id;
    // 刷新后仍标出已保存的探索起点，避免与尚未提交的多选混淆。
    if(work.spark?.parents.includes(id))el.classList.add('seeded');
    const [col,row]=lanes.get(id)||[j%columns,Math.floor(j/columns)+(thought?Math.ceil(photos.length/columns):0)];
    const pos=dirty.get(id)||work.positions?.[id]||[col*(W+gap),row*(H+gap)];
    const p={el,x:pos[0],y:pos[1]};points.set(id,p);place(p);
    const toggleBtn=make('button','gy-toggle','＋');
    toggleBtn.setAttribute('aria-label','选择起点 '+(thought?.title||number(id)));toggleBtn.onclick=()=>toggle(id);
    if(thought){
     el.dataset.tone=j%4;
     const badge=make('small','gy-kicker','✳　灵感  '+String(j+1).padStart(2,'0'));
     const title=make('b','gy-idea-title',thought.title),copy=make('p','gy-thought',thought.direction);
     const star=make('button','gy-star',thought.chosen?'★ 已收藏':'☆ 收藏');
     star.setAttribute('aria-pressed',thought.chosen);
     star.onclick=()=>commit('pick',{idea:id,chosen:!thought.chosen},thought.chosen?'已取消收藏':'已收藏 · 未触发生图');
     const expand=make('button','gy-read','读全文 ↗');
     expand.onclick=()=>{by('story').querySelector('h2').textContent=thought.title;by('story').querySelector('p').textContent=thought.direction;by('story').showModal()};
     el.append(badge,title,copy,star,expand);
    }else{
     const pic=new Image();pic.draggable=false;pic.alt=label(id);
     if(version(id).preview)pic.src=url(id);
     const caption=make('div','gy-under',number(id)+'　'+label(id));
     const view=make('button','gy-visit','看图 ↗');
     view.disabled=!version(id).preview;
     view.onclick=()=>{mode='art';series=order.includes(id);part='';rack=false;choose(id)};
     el.append(pic,caption,view);
     if(sight(id))el.append(make('small','gy-glint','✧  '+Object.keys(sight(id).sights).length+' 处观察'));
    }
    el.append(toggleBtn);nodes.append(el);
   }
   for(const id of data)for(const parent of parents(id)){
    if(!points.has(parent))continue;
    const path=document.createElementNS('http://www.w3.org/2000/svg','path');
    path.setAttribute('class',ideas[id]?'gy-trail':'gy-lineage');
    links.push([parent,id,path]);edges.append(path);
   }
   connect();buttons();
   if(first){first=false;fitAll()}else transform();
  }
  function arrange(){
   // 同一动作可重排可见节点，直到显式保存前不会影响其他会话。
   const n=Math.max(1,Math.ceil(Math.sqrt(points.size*1.35)));
   let i=0;
   for(const [id,p] of points){
    p.x=i%n*(W+gap);p.y=Math.floor(i/n)*(H+gap);i++;
    dirty.set(id,[p.x,p.y]);place(p);
   }
   connect();fitAll();buttons();
  }
  by('range').onclick=()=>{all=!all;first=true;show()};
  by('fit').onclick=()=>fitAll(true);by('reset').onclick=arrange;
  by('more').onclick=()=>zoom(z*1.25);by('less').onclick=()=>zoom(z/1.25);by('scale').onclick=()=>zoom(1);
  by('clear').onclick=()=>{picked.clear();buttons()};
  by('story-close').onclick=()=>by('story').close();
  by('savepos').onclick=async()=>{
   if(isSaving||!dirty.size)return;
   const save=new Map(dirty),project=pid;
   isSaving=true;buttons();
   try{
    const result=await write('arrange',{positions:[...save].map(([id,[x,y]])=>({id,x,y}))});
    if(result&&pid===project){
     // 保存等待期间的拖动属于下一次编辑，不清掉更新的坐标。
     for(const [id,pt] of save)if(dirty.get(id)===pt)dirty.delete(id);
     notice('布局已保存到本项目');
    }
   }finally{isSaving=false;if(visible())buttons()}
  };
  by('burst').onclick=()=>{
   if(!picked.size)return notice('点作品或灵感上的 ＋ 选择起点，可以多选。');
   commit('spark',{parents:[...picked]},'已记录探索意向，未派发请求。');
  };
  by('withdraw').onclick=()=>commit('spark',{parents:[]},'已撤回探索意向');
  plane.onwheel=e=>{
   e.preventDefault();const r=plane.getBoundingClientRect();
   zoom(z*Math.exp(-e.deltaY*(e.deltaMode===1 ? .035 : .0015)),e.clientX-r.left,e.clientY-r.top);
  };
  const distance=()=>{const [a,b]=pointers.values();return Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))};
  plane.onpointerdown=e=>{
   if(e.button!==0||e.target.closest('button'))return;
   plane.setPointerCapture(e.pointerId);
   pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
   if(pointers.size===2){gesture={pinch:distance(),scale:z};return}
   const id=e.target.closest('article')?.dataset.id;
   const moving=id?(picked.has(id)?[...picked]:[id]):[];
   gesture={id,startX:e.clientX,startY:e.clientY,x,y,moving:moving.filter(k=>points.has(k)).map(k=>[k,points.get(k).x,points.get(k).y])};
  };
  plane.onpointermove=e=>{
   if(!gesture||!pointers.has(e.pointerId))return;
   pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
   if(gesture.pinch){
    if(pointers.size!==2)return;
    const [a,b]=pointers.values(),r=plane.getBoundingClientRect();
    zoom(gesture.scale*distance()/gesture.pinch,(a.x+b.x)/2-r.left,(a.y+b.y)/2-r.top);return;
   }
   const dx=e.clientX-gesture.startX,dy=e.clientY-gesture.startY;
   if(!gesture.moved&&Math.hypot(dx,dy)<4)return;
   gesture.moved=true;
   if(!gesture.id){x=gesture.x+dx;y=gesture.y+dy;transform();return}
   for(const [id,u,v] of gesture.moving){
    const p=points.get(id);if(!p)continue;
    p.x=u+dx/z;p.y=v+dy/z;dirty.set(id,[p.x,p.y]);place(p);
   }
   connect();buttons();
  };
  plane.onpointerup=e=>{
   if(gesture?.id&&!gesture.moved&&pointers.has(e.pointerId))toggle(gesture.id);
   pointers.delete(e.pointerId);gesture=null;
  };
  plane.onpointercancel=()=>{gesture=null;pointers.clear()};
  new ResizeObserver(()=>{if(visible())fitAll()}).observe(plane);
  return {show,clear};
 })();
 return {sync,notice,showVersion(k){
  if(!version(k)?.preview)return;
  inbox=false;clean=false;editing=false;mode='flight';fly(k,false);
 }};
})();
