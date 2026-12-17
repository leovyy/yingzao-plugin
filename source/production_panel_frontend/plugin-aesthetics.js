export function mountAesthetics({$,call,run,isBusy,element,local,inlineConfirm}){
 const pageSize=24;
 const shortDate=new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
 const fullDate=new Intl.DateTimeFormat('zh-CN',{dateStyle:'medium',timeStyle:'short'});
 let offset=0,query='',snapshot=null,returnFocus=null,currentDetail=null,renderKey='',feedKey='';
 let refreshRevision=0,polling=false;
 function setText(id,value){const node=$(id);if(node.textContent!==String(value))node.textContent=value;}
 function dateOf(stamp){return Number.isFinite(stamp)&&stamp>0?new Date(stamp*1000):null;}
 
 function readable(row){return row.analysis?.tags?.slice(0,3).join(" · ")||(/^[a-f0-9]{32,}\./i.test(row.name)?"参考图片 · "+(row.size||[]).join("×"):row.name);}
 function analysisLabel(row){
  if(row.analysis)return '已提炼';
  if(['uncertain','needs_attention'].includes(row.status))return '待核对';
  if(['pending','analyzing'].includes(row.status))return '提炼中';
  return ({configuration_required:'需配置看图服务',internal_api_disabled:'等待启用内部 API',host_unavailable:'等待 Codex Agent',paused:'提炼已暂停'})[snapshot?.automatic_analysis?.state]||'待提炼';
 }
 const preview=element('section',undefined,'panel aesthetic-detail-inline');preview.hidden=true;preview.setAttribute('aria-labelledby','aesthetic-detail-title');
 const heading=element('div',undefined,'picker-heading'),title=element('h2','参考详情');title.id='aesthetic-detail-title';
 const close=element('button','返回列表');close.type='button';close.onclick=closeDetail;heading.append(title,close);
 const content=element('div');preview.append(heading,content);$('aesthetic-items').before(preview);
 function closeDetail(){
  preview.hidden=true;currentDetail=null;content.replaceChildren();
  if(returnFocus?.isConnected)returnFocus.focus();else $('aesthetic-query').focus();
 }
 function imageURL(value){return new URL(value,new URL('.',location.href)).href;}
 function deleteAction(row){
  const button=element('button',row.read_only?'隐藏案例':'删除案例','danger-action');
  button.type='button';
  button.onclick=()=>{
   const message=row.read_only?'仅在本机隐藏这条包体案例？包体原图保留。':'删除这条本地案例及库内原图？此操作不会删除项目的独立参考。';
   inlineConfirm(button,content,message,button.textContent,async()=>{
   await call('plugin_aesthetics',{action:'delete',ident:row.id,project_id:row.scope==='global'?null:row.scope,expected_revision:row.revision});
   closeDetail();
   offset=0;
   await refresh();
   });
  };
  return button;
 }
 function detail(row){
  currentDetail=row;title.textContent=readable(row);content.replaceChildren();
  const layout=element('div',undefined,'aesthetic-detail-layout'),visual=element('div'),img=element('img');
  if(local||row.embedded_preview){img.src=local?imageURL(row.original_url):row.embedded_preview;img.alt='审美参考：'+readable(row);img.style.width='auto';img.style.maxWidth='100%';visual.append(img);if(local){const link=element('a','查看原图（原始尺寸）');link.href=imageURL(row.original_url);link.target='_blank';link.rel='noopener';visual.append(link);}}
  else visual.append(element('p','原图与完整资料请使用完整本机设置页查看。'));
  const info=element('div'),dl=element('dl');
  const fields=[['原图尺寸',(row.size||[]).join('×')+' px'],['来源',row.library_source==='bundled'?'包体只读审美库 · 个人选择仅本地保存':row.provenance?.source_url||row.provenance?.original_path||'插件本地审美库'],['原始指纹',row.sha256],['提炼状态',analysisLabel(row)]];
  const analyzedAt=dateOf(row.analyzed_at);if(analyzedAt)fields.push(['提炼完成',fullDate.format(analyzedAt)]);
  for(const [name,value]of fields)dl.append(element('dt',name),element('dd',value));info.append(dl);
  if(row.provenance?.metadata_status==='missing')info.append(element('p','历史案例编号、分析和反馈未找到；原图已按本轮授权恢复。','notice'));
  if(row.analysis){const analysis=element('dl');for(const [key,value]of Object.entries(row.analysis.observations||{}))analysis.append(element('dt',({palette:'配色',composition:'构图',lighting:'光照',materials:'材质',typography:'字体',motifs:'纹样',density:'细节密度'})[key]||key),element('dd',value));info.append(element('h3','可见设计观察'),analysis,element('h3','设计原则与适用场景'));for(const value of row.analysis.applications||[])info.append(element('p',value));if(row.analysis.tags?.length)info.append(element('p',row.analysis.tags.join(' · '),'muted'));info.append(element('p','模型观察与候选特征不自动成为你的逐项偏好。','field-help'));}
  if(!row.analysis&&!row.read_only){const help=element('div',undefined,'notice');help.append(element('p','保存后默认由 Codex Agent 自动看图提炼。只有宿主没有看图能力，或你明确选择内部 API 时，才使用已允许且已配置的内部服务；失败或超时不自动换服务，分析不推定喜欢。'),element('code',row.id));info.append(help);}
  if(row.analysis_job?.error)info.append(element('p',row.analysis_job.error,'notice'));
  if(row.preference_options?.length){const detailChoices=element('div');info.append(element('h3','细节偏好确认'),detailChoices);
   const all=element('div',undefined,'preference-actions');
   for(const [choice,label]of [['liked','全部细节喜欢'],['disliked','全部细节不喜欢']]){const b=element('button',label);b.type='button';b.onclick=()=>run(async()=>{const data=await call('plugin_aesthetics',{action:'all_features',ident:row.id,project_id:row.scope==='global'?null:row.scope,choice,expected_revision:row.revision});detail(data.case);await refresh();});all.append(b);}detailChoices.append(all);
   for(const option of row.preference_options){const line=element('div',undefined,'preference-actions');line.append(element('span',option.label||option.text||option.id));
    for(const [choice,title]of [['liked','喜欢'],['disliked','不喜欢'],[null,'未确定']]){const button=element('button',title);button.type='button';button.setAttribute('aria-pressed',String(option.choice===choice));button.onclick=()=>run(async()=>{const data=await call('plugin_aesthetics',{action:'feature_choice',ident:row.id,project_id:row.scope==='global'?null:row.scope,option_id:option.id,choice,expected_choice:option.choice??null});detail(data.case);await refresh();});line.append(button);}detailChoices.append(line);
   }
  }
  info.append(element('h3','你的明确反馈'));
  for(const feedback of row.feedback||[])info.append(element('p',feedback.text));
  const form=element('form'),label=element('label','补充或纠正这张参考的使用方式'),field=element('textarea');field.maxLength=2000;field.required=true;field.setAttribute('aria-label','这张参考的明确反馈');label.append(field);const save=element('button','保存明确反馈','primary');save.type='submit';form.append(label,save);
  form.onsubmit=e=>{e.preventDefault();run(async()=>{const data=await call('plugin_aesthetics',{action:'feedback',ident:row.id,project_id:row.scope==='global'?null:row.scope,text:field.value,expected_revision:row.revision});detail(data.case);await refresh();});};if(!row.read_only)info.append(form);layout.append(visual,info);const actions=element('div',undefined,'aesthetic-detail-actions');actions.append(deleteAction(row));content.append(layout,actions);
 }
 function showFeed(feed){
  const node=$('aesthetic-feed');
  const nextKey=JSON.stringify(feed||null);
  if(nextKey===feedKey)return;
  feedKey=nextKey;
  const warning=feed?.state==='failed'||feed?.state==='partial';
  node.hidden=!warning&&feed?.state!=='receiving';
  node.toggleAttribute('data-warning',warning);
  node.replaceChildren();
  if(node.hidden)return;
  const time=dateOf(feed.at);
  const source=feed.source_kind==='web'?'网页喂图':'桌面喂图';
  const heading=warning
   ? `最近一次${source}：${feed.failed} 张未保存${feed.saved?`，已保存 ${feed.saved} 张`:''}`
   : `正在导入${feed.source_kind==='web'?'网页':'本机'}参考${feed.total?` ${feed.current||0}/${feed.total}`:''}`;
  node.append(element('strong',heading));
  if(warning&&feed.message)node.append(element('div',feed.message));
  if(time)node.title=fullDate.format(time);else node.removeAttribute('title');
 }
 function renderCard(row){
  const card=element('article',undefined,'aesthetic-card'),button=element('button',undefined,'aesthetic-open');
  const text=readable(row),img=element('img'),preview=element('span',undefined,'aesthetic-preview');
  button.type='button';button.dataset.caseId=row.id;button.setAttribute('aria-label','查看参考：'+text);
  img.loading='lazy';img.alt='';
  if(local)img.src=imageURL(row.image_url);else if(row.embedded_preview)img.src=row.embedded_preview;
  preview.append(img);
  const caption=element('span',undefined,'aesthetic-caption'),meta=element('span',undefined,'aesthetic-card-meta');
  const badge=element('span',analysisLabel(row),'badge');
  badge.toggleAttribute('data-analyzed',Boolean(row.analysis));
  const analyzedAt=dateOf(row.analyzed_at);
  if(analyzedAt){
   const time=element('time',shortDate.format(analyzedAt));
   time.dateTime=analyzedAt.toISOString();time.title='提炼完成于 '+fullDate.format(analyzedAt);meta.append(time);
  }
  meta.append(badge);caption.append(element('span',text,'aesthetic-card-title'),meta);
  button.append(preview,caption);
  button.onclick=()=>run(async()=>{
   returnFocus=button;
   const data=await call('plugin_aesthetics',{action:'detail',ident:row.id,project_id:row.scope==='global'?null:row.scope,include_images:!local});
   detail(data.case);preview.hidden=false;preview.scrollIntoView({block:'start'});close.focus();
  });
  card.append(button);return card;
 }
 async function refresh({passive=false}={}){
  const revision=++refreshRevision;
  const isCurrent=()=>revision===refreshRevision&&(!passive||!isBusy());
  const collection=$('aesthetic-collection').value,status=$('aesthetic-filter').value;
  const requested={action:'list',query,collection,status,offset,limit:pageSize,include_images:!local};
  let data=await call('plugin_aesthetics',requested);
  if(!isCurrent())return;
  const lastOffset=Math.max(0,Math.ceil(data.matched/pageSize)-1)*pageSize;
  if(requested.offset>lastOffset){
   data=await call('plugin_aesthetics',{...requested,offset:lastOffset});
   if(!isCurrent())return;
   offset=lastOffset;
  }
  snapshot=data;
  setText('aesthetic-analyzed',data.analyzed);
  setText('aesthetic-pending',data.pending);
  const automatic=data.automatic_analysis||{},re=data.reanalysis||{},rc=re.counts||{};
  const active=(automatic.analyzing||0)+(rc.running||0);
  const issues=(automatic.problems||0)+(re.open_issues||0);
  const waiting=['configuration_required','internal_api_disabled','host_unavailable','paused'].includes(automatic.state);
  setText('aesthetic-progress',[
   active?`提炼中 ${active}`:'',
   issues?`待核对 ${issues}`:'',
   waiting&&data.pending?automatic.message:''
  ].filter(Boolean).join(' · '));
  showFeed(data.desktop_feed);
  $('aesthetic-reanalyze').disabled=Boolean(rc.queued||rc.running);
  const collections=new Set(data.collections);
  if(collection)collections.add(collection);
  const select=$('aesthetic-collection');
  const options=['',...collections];
  if(JSON.stringify([...select.options].map(option=>option.value))!==JSON.stringify(options)){
   select.replaceChildren(new Option('全部案例集',''),...[...collections].map(value=>new Option(value,value)));
   select.value=collection;
  }
  setText('aesthetic-list-title',status==='not_analyzed'?'待提炼与待核对':'最新提炼');
  setText('aesthetic-count',`${data.matched} 张参考`);
  setText('aesthetic-page',`${offset/pageSize+1} / ${Math.max(1,Math.ceil(data.matched/pageSize))}`);
  const nextKey=JSON.stringify(data.cases.map(row=>[row.id,row.revision,row.analyzed_at,analysisLabel(row)]));
  if(nextKey!==renderKey){
   renderKey=nextKey;
   const items=$('aesthetic-items'),focused=document.activeElement?.dataset.caseId;
   const opener=!preview.hidden?returnFocus?.dataset.caseId:null;
   const cards=data.cases.map(renderCard);
   items.replaceChildren(...cards);
   if(!cards.length)items.append(element('p','没有匹配的参考。可以清空搜索或调整筛选。','empty-note'));
   for(const card of cards){
    const button=card.firstElementChild;
    if(button.dataset.caseId===focused)button.focus({preventScroll:true});
    if(button.dataset.caseId===opener)returnFocus=button;
   }
  }
  $('aesthetic-prev').disabled=offset===0;
  $('aesthetic-next').disabled=offset+pageSize>=data.matched;
  $('aesthetic-storage').textContent='本地库：'+data.storage.database+'\n本地素材：'+data.storage.media;
  if(!preview.hidden&&currentDetail&&!currentDetail.analysis&&!preview.querySelector('textarea')?.value){
   const original=currentDetail;
   const latest=await call('plugin_aesthetics',{action:'detail',ident:original.id,project_id:original.scope==='global'?null:original.scope,include_images:!local});
   if(isCurrent()&&!preview.hidden&&currentDetail===original&&!preview.querySelector('textarea')?.value&&latest.case.analysis)detail(latest.case);
  }
  if(!isCurrent())return;
  $('aesthetic-source').textContent=data.sources.map(row=>`${row.path}\n${row.files} 个原始图片文件`+(row.retained_videos?.length?'\n另有 '+row.retained_videos.length+' 个视频保留原位置，本轮未分析：\n'+row.retained_videos.map(v=>v.path).join('\n'):'' )).join('\n')||'未发现安装目录旁的遗留媒体。';
 }
 const libraryFeedback=$('aesthetic-library-feedback');
 function showLibraryFeedback(message,state){
  libraryFeedback.dataset.state=state;
  libraryFeedback.textContent=message;
 }
 for(const [id,choice,label]of [['aesthetic-like-library','liked','喜欢'],['aesthetic-dislike-library','disliked','不喜欢']]){
  $(id).onclick=()=>run(async()=>{
   showLibraryFeedback('正在保存全图库偏好…','saving');
   let result;
   try{
    result=await call('plugin_aesthetics',{action:'all_library',choice,source_id:'explicit-library-click:'+crypto.randomUUID()});
   }catch(error){
    showLibraryFeedback('保存未确认。'+error.message,'error');
    return;
   }
   const saved=result.affected_cases===0?'图库中暂无可设置偏好的细节。'
    :Number.isInteger(result.affected_cases)&&Number.isInteger(result.affected_details)
     ?`已保存 ${result.affected_cases} 张参考的 ${result.affected_details} 项细节偏好为「${label}」。`
     :`已保存全图库细节偏好为「${label}」。`;
   showLibraryFeedback(saved,'saved');
   try{await refresh();}catch{showLibraryFeedback(saved+' 列表刷新失败，请重新打开审美库。','error');}
  });
 }
 $('aesthetic-reanalyze').onclick=()=>run(async()=>{await call('plugin_aesthetics',{action:'reanalyze',source_id:'explicit-ui-reanalysis:'+crypto.randomUUID()});await refresh();});
 $('aesthetic-refresh').onclick=()=>run(refresh);
 $('aesthetic-search').onsubmit=e=>{
  e.preventDefault();
  run(async()=>{query=$('aesthetic-query').value;offset=0;await refresh();});
 };
 $('aesthetic-collection').onchange=$('aesthetic-filter').onchange=()=>run(async()=>{offset=0;await refresh();});
 async function changePage(nextOffset){
  offset=nextOffset;
  await refresh();
  $('aesthetic-list-title').scrollIntoView({block:'nearest'});
 }
 $('aesthetic-prev').onclick=()=>run(()=>changePage(Math.max(0,offset-pageSize)));
 $('aesthetic-next').onclick=()=>run(async()=>{
  if(snapshot&&offset+pageSize<snapshot.matched)await changePage(offset+pageSize);
 });
 $('aesthetic-recover').onclick=()=>run(async()=>{await call('plugin_aesthetics',{action:'recover'});offset=0;await refresh();});
 $('aesthetic-upload').onsubmit=e=>{e.preventDefault();run(async()=>{if(!local)throw Error('请在完整本机设置页保存参考图片。');const file=$('aesthetic-file').files[0];if(!file)throw Error('请选择参考图片。');const response=await fetch(new URL('api/plugin/aesthetics/upload',new URL('.',location.href)),{method:'POST',headers:{'Content-Type':file.type,'X-Image-Name':encodeURIComponent(file.name),'X-Collection':encodeURIComponent($('aesthetic-upload-collection').value)},body:file});const data=await response.json();if(!response.ok)throw Error(data.error||'参考保存失败');$('aesthetic-file').value='';offset=0;await refresh();});};
 setInterval(async()=>{
  if(polling||isBusy()||document.hidden||$('settings-aesthetics').hidden)return;
  polling=true;
  try{await refresh({passive:true});}catch{/* Keep the last loaded view until refresh succeeds. */}
  finally{polling=false;}
 },5000);
 return {refresh};
}
