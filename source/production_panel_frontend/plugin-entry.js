import {mountMascot} from './plugin-mascot.js';
import {mountAesthetics} from './plugin-aesthetics.js';
import {mountModelService} from './plugin-model-service.js';
import {mountWorkflows} from './plugin-workflows.js';
const $=id=>document.getElementById(id);
let snapshot=null,offset=0,workOffset=0,pendingSave=null,busy=false,formRevision=0,pendingTest=null;
const params=new URLSearchParams(location.search);
const embedded=params.get('embedded')==='mozhou';
const local=location.hostname==='127.0.0.1'&&(parent===window||embedded);
const initialProject=params.get('project')||'*';
const modelChoices={image:[],text:[],vision:[]};
let pickerRole=null,pickerReturn=null;
try{pendingTest=JSON.parse(sessionStorage.getItem('yingzao-api-test:'+location.pathname)||'null');}catch{}
function rememberTest(){try{if(pendingTest)sessionStorage.setItem('yingzao-api-test:'+location.pathname,JSON.stringify(pendingTest));else sessionStorage.removeItem('yingzao-api-test:'+location.pathname);}catch{}}
async function call(name,args={}){
 const root=new URL('.',location.href);let route,method='POST',body=args;
 if(name==='plugin_status'){route='api/plugin';method='GET';}
 else if(name==='plugin_settings_read'){route='api/plugin/settings';method='GET';}
 else if(name==='plugin_settings_update')route='api/plugin/settings';
 else if(name==='plugin_use_internal_api')route='api/plugin/internal-api';
 else if(name==='plugin_configure')route='api/plugin';
 else if(name==='plugin_desktop')route='api/plugin/desktop';
 else if(name==='plugin_storage')route='api/plugin/storage';
 else if(name==='plugin_update')route='api/plugin/update';
 else if(name==='plugin_memory')route='api/plugin/memory';
 else if(name==='plugin_aesthetics')route='api/plugin/aesthetics';
 else if(name==='plugin_workflow'&&args.action==='catalog'){route='api/plugin/workflows';method='GET';if(args.query)route+='?query='+encodeURIComponent(args.query);}
 else throw new Error('未知插件操作');
 const response=await fetch(new URL(route,root),{method,cache:'no-store',headers:method==='POST'?{'Content-Type':'application/json'}:{},...(method==='POST'?{body:JSON.stringify(body)}:{})});
 const value=await response.json();if(!response.ok)throw new Error(value.error||'本机插件连接失败');return value;
}
function message(text,error=false){$('status').textContent=text;$('status').classList.toggle('error',error);}
async function run(fn){
 if(busy)return;
 busy=true;
 const controls=[...document.querySelectorAll('button:not([data-settings-tab]):not([data-managed-disabled]), #general-controls input, #desktop-controls input, #desktop-controls select, #project')].filter(control=>!control.disabled);
 for(const control of controls)control.disabled=true;
 try{await fn();}catch(error){message(error.message,true);}finally{
  busy=false;
  for(const control of controls)control.disabled=false;
 }
}
function element(tag,text,className){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(className)node.className=className;return node;}
function details(title,value){const box=element('details');box.append(element('summary',title),element('pre',JSON.stringify(value,null,2)));return box;}
function inlineConfirm(button, container, prompt, label, action){
 const previous=container.querySelector('.inline-confirm');
 if(previous)previous.remove();
 const notice=element('div',undefined,'notice inline-confirm'),confirm=element('button',label,'primary'),cancel=element('button','取消');
 confirm.type=cancel.type='button';
 cancel.onclick=()=>{notice.remove();button.focus();};
 confirm.onclick=()=>run(async()=>{notice.remove();await action();});
 notice.append(element('p',prompt),confirm,cancel);
 container.append(notice);confirm.focus();
}
function selectedScope(){return $('project').value;}
function scopeArgs(selection=selectedScope()){
 return selection==='*'?{all_projects:true}:selection?{project_id:selection}:{};
}
function recordScope(row){return row.scope==='global'?{}:{project_id:row.scope};}
let tabRevision=0;
function settingsTab(name){
 const target=['api','desktop','storage'].includes(name)?name:null;
 if(target)name='settings';
 if(!['settings','memory','aesthetics','workflows'].includes(name))name='settings';
 const revision=++tabRevision;
 for(const b of document.querySelectorAll('[data-settings-tab]'))b.setAttribute('aria-current',b.dataset.settingsTab===name?'page':'false');
 for(const pane of document.querySelectorAll('.settings-pane'))pane.hidden=pane.id!=='settings-'+name;
 history.replaceState(null,'','#'+(target||name));
 if(target){
  const section=$('settings-'+target);section.closest('details').open=true;
  queueMicrotask(()=>section.scrollIntoView({block:'start'}));
 }else{window.scrollTo(0,0);}
 const load=()=>{
  if(revision!==tabRevision)return;
  if(busy){setTimeout(load,40);return;}
  run(async()=>{
   if(name==='settings'){
    await loadDesktop();
    if(target==='api'||$('settings-api').closest('details').open)await loadConnections();
    if(target==='storage'||$('settings-storage').closest('details').open)await loadStorage();
   }else if(name==='workflows')await workflows.refresh();
   else if(name==='aesthetics')await aesthetics.refresh();
   else await refreshMemory();
  });
 };
 queueMicrotask(load);
}

const aesthetics=mountAesthetics({$,call,run,isBusy:()=>busy,element,local,inlineConfirm});
const workflows=mountWorkflows({$,call,run,element,local});
mountMascot({$,run,local,openLibrary:()=>settingsTab('aesthetics')});
const modelService=mountModelService({$,run,element,local,call});
for(const b of document.querySelectorAll('[data-settings-tab]'))b.onclick=()=>settingsTab(b.dataset.settingsTab);
window.addEventListener('hashchange',()=>settingsTab(location.hash.slice(1)));
function render(data,selected){
 snapshot=data;
 const titles=new Map((data.projects||[]).map(project=>[project.id,project.title]));
 for(const id of [...data.memories.map(row=>row.scope==='global'?null:row.scope),...data.work_memories.map(row=>row.project_id),...(selected&&selected!=='*'?[selected]:[])]){
  if(id&&!titles.has(id))titles.set(id,id);
 }
 $('project').replaceChildren(new Option('全部项目与通用','*'),new Option('仅通用记忆',''),...[...titles].map(([id,title])=>new Option(title,id)));
 $('project').value=selected;
 $('summary').textContent='任务工作记录 '+data.work_total+' 条 · 长期记忆 '+data.memory_status.total+' 条'+($('query').value.trim()?' · 本页长期记忆 '+data.memories.length+' 条':'')+(data.memory_status.expired?' · 已过期 '+data.memory_status.expired+' 条':'');
 $('work-items').replaceChildren();
 for(const row of data.work_memories){
  const item=element('article'),title=titles.get(row.project_id)||row.project_id||'通用';
  item.append(element('span',title+' · '+(workStatuses[row.status]||row.status),'badge'),element('p',row.objective),element('p',row.outcome),element('small',(workSources[row.source.type]||row.source.type)+' · '+new Date(row.at*1000).toLocaleString()),details('来源记录',{id:row.source.id,...row.evidence}));$('work-items').append(item);
 }
 if(!data.work_memories.length)$('work-items').textContent='当前范围没有匹配的工作记录。';
 $('work-page').textContent=data.work_total?String(workOffset+1)+'–'+(workOffset+data.work_memories.length)+' / '+data.work_total:'';
 $('work-prev').disabled=workOffset===0;
 $('work-next').disabled=workOffset+data.work_memories.length>=data.work_total;
 $('memory-items').replaceChildren();
 for(const row of data.memories){
  const item=element('article'),expired=row.expires_at&&row.expires_at*1000<=Date.now(),project=recordScope(row);
  const title=project.project_id?(titles.get(project.project_id)||project.project_id):'通用';
  item.append(element('span',title+' · '+(memoryKinds[row.kind]||row.kind)+(expired?' · 已过期':'')+(row.pinned?' · 已置顶':''),'badge'),element('p',row.text),element('small','版本 '+row.revision+' · 来源 '+row.source_message_id+' · '+new Date(row.updated_at*1000).toLocaleString()));
  const actions=element('div',undefined,'toolbar');
  const edit=element('button','编辑');edit.onclick=()=>{edit.disabled=true;const form=element('form'),field=element('textarea');field.value=row.text;field.maxLength=1000;field.setAttribute('aria-label','更正记忆');const save=element('button','保存更正','primary');save.type='submit';const cancel=element('button','取消');cancel.type='button';cancel.onclick=()=>{form.remove();edit.disabled=false;};form.append(field,save,cancel);form.onsubmit=e=>{e.preventDefault();run(async()=>{await call('plugin_memory',{action:'update',...project,ident:row.id,text:field.value,kind:row.kind,pinned:row.pinned,expected_revision:row.revision,source_message_id:'plugin-ui:'+crypto.randomUUID()});await refreshMemory();});};item.append(form);field.focus();};
  const pin=element('button',row.pinned?'取消置顶':'置顶');pin.onclick=()=>run(async()=>{await call('plugin_memory',{action:'update',...project,ident:row.id,text:row.text,kind:row.kind,pinned:!row.pinned,expected_revision:row.revision,source_message_id:'plugin-ui:'+crypto.randomUUID()});await refreshMemory();});
  const forget=element('button','忘记');forget.onclick=()=>inlineConfirm(forget,item,'忘记这条长期记忆？原任务记录仍会保留。','确认忘记',async()=>{await call('plugin_memory',{action:'forget',...project,ident:row.id,expected_revision:row.revision});await refreshMemory();});
  const history=element('button','版本来源');history.onclick=()=>run(async()=>{const data=await call('plugin_memory',{action:'history',...project,ident:row.id});item.append(details('修改历史',data.history));});
  actions.append(edit,pin,history,forget);item.append(actions);$('memory-items').append(item);
 }
 if(!data.memories.length)$('memory-items').textContent='当前范围没有匹配的长期记忆。';
 $('prev').disabled=offset===0;
 $('next').disabled=!data.has_more_memories;
 $('remember-form').hidden=selected==='*';
 $('remember-hint').hidden=selected!=='*';
}
const workSources={production_step:'制作步骤回执',workflow_run:'工作流状态',conversation:'任务对话'};
const memoryKinds={fact:'事实',procedure:'流程',project:'项目约定',preference:'明确偏好'};
const workStatuses={completed:'已完成',production_complete:'制作完成',failed:'失败',uncertain:'结果未知',replied:'已回复',paused:'已暂停',stale:'已过期',awaiting_host:'等待宿主',needs_reconciliation:'待核对',needs_attention:'需要处理',running:'进行中',awaiting_review:'待审查'};
async function refreshMemory(){
 let selected=snapshot?selectedScope():initialProject;
 const read=()=>call('plugin_memory',{action:'browse',...scopeArgs(selected),query:$('query').value.trim(),offset,work_offset:workOffset});
 let data;
 try{data=await read();}catch(error){
  if(snapshot||initialProject==='*'||!error.message.includes('未找到素材项目'))throw error;
  selected='*';data=await read();
 }
 if((offset&&!data.memories.length)||(workOffset&&!data.work_memories.length)){
  if(!data.memories.length)offset=Math.max(0,offset-20);
  if(!data.work_memories.length)workOffset=Math.max(0,Math.ceil(data.work_total/20)*20-20);
  data=await read();
 }
 render(data,selected);
}
function resetSearch(){offset=workOffset=0;return refreshMemory();}
$('search').onclick=()=>run(resetSearch);$('refresh').onclick=()=>run(refreshMemory);
$('query').onkeydown=event=>{if(event.key==='Enter')run(resetSearch);};
$('project').onchange=()=>run(resetSearch);
$('prev').onclick=()=>run(async()=>{offset-=20;await refreshMemory();});
$('next').onclick=()=>run(async()=>{offset+=20;await refreshMemory();});
$('work-prev').onclick=()=>run(async()=>{workOffset-=20;await refreshMemory();});
$('work-next').onclick=()=>run(async()=>{workOffset+=20;await refreshMemory();});
$('remember').onsubmit=e=>{e.preventDefault();run(async()=>{const value={text:$('text').value,kind:$('kind').value,...scopeArgs()},fingerprint=JSON.stringify(value);if(pendingSave&&pendingSave.fingerprint!==fingerprint)throw new Error('上次保存结果尚未知，请先刷新核对原内容，再开始新保存。');pendingSave??={fingerprint,id:crypto.randomUUID()};await call('plugin_memory',{action:'remember',...value,source_message_id:'plugin-ui:'+pendingSave.id,operation_id:pendingSave.id});pendingSave=null;$('text').value='';await refreshMemory();});};
$('export').onclick=()=>run(async()=>{const data=await call('plugin_memory',{action:'export',...scopeArgs()}),url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'})),a=element('a','下载记忆');a.href=url;a.download='yingzao-plugin-memory.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});

async function localAPI(method='GET',values,suffix=''){
 const response=await fetch(new URL('api/model-settings'+suffix,new URL('.',location.href)),{method,cache:'no-store',signal:AbortSignal.timeout(suffix==='/check'?600000:75000),...(values?{headers:{'Content-Type':'application/json'},body:JSON.stringify(values)}:{})});
 const data=await response.json();if(!response.ok)throw new Error(data.error||'API 设置操作失败');return data;
}
async function loadAPI(){
 const data=await localAPI();const defaults=data.defaults;
 $('assistant-protocol').value=data.values.IMAGE_ROBOT_ASSISTANT_PROTOCOL||defaults.IMAGE_ROBOT_ASSISTANT_PROTOCOL||'responses';
 for(const [id,key]of [['api-base','IMAGE_ROBOT_BASE_URL'],['api-text','OPENAI_TEXT_MODEL'],['api-image','OPENAI_IMAGE_MODEL'],['api-vision','OPENAI_VISION_MODEL'],['assistant-base','IMAGE_ROBOT_ASSISTANT_BASE_URL']])$(id).value=data.values[key]||defaults[key]||'';
 for(const [id,key]of [['api-relay','IMAGE_ROBOT_ALLOW_RELAY'],['assistant-enabled','IMAGE_ROBOT_ASSISTANT_ENABLED'],['assistant-relay','IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY']])$(id).checked=data.values[key]==='1';
 $('api-key').value='';$('assistant-key').value='';$('api-state').textContent=data.image_key_saved?'已有加密密钥 · 尚未发起模型验证':'尚未保存生图服务密钥';
 apiDirty(false);
}
function formValues(){
 const values={IMAGE_ROBOT_ASSISTANT_PROTOCOL:$('assistant-protocol').value};for(const [id,key]of [['api-base','IMAGE_ROBOT_BASE_URL'],['api-text','OPENAI_TEXT_MODEL'],['api-image','OPENAI_IMAGE_MODEL'],['api-vision','OPENAI_VISION_MODEL'],['assistant-base','IMAGE_ROBOT_ASSISTANT_BASE_URL']])values[key]=$(id).value.trim();
 for(const [id,key]of [['api-relay','IMAGE_ROBOT_ALLOW_RELAY'],['assistant-enabled','IMAGE_ROBOT_ASSISTANT_ENABLED'],['assistant-relay','IMAGE_ROBOT_ASSISTANT_ALLOW_RELAY']])values[key]=$(id).checked?'1':'0';
 return values;
}
function apiDirty(changed=true,clearCatalog=true){
 formRevision++;if(clearCatalog)catalogs={};for(const id of ['image','text','vision']){if(clearCatalog)modelChoices[id]=[];modelButton(id);$('state-'+id).textContent=changed?'配置已变更 · 能力未验证':'能力未验证';}
 $('catalog-result').replaceChildren();$('capability-result').replaceChildren();
 $('api-unsaved').hidden=!changed;$('api-diagnostics').dataset.dirty=changed?'true':'false';
 if(changed)$('api-state').textContent='配置有未保存更改 · 原验证已作废';
 $('fetch-assistant-models').hidden=!$('assistant-enabled').checked;
}
$('api-form').addEventListener('input',event=>apiDirty(true,!['api-text','api-image','api-vision'].includes(event.target.id)));
function requireSaved(){if($('api-diagnostics').dataset.dirty==='true')throw Error('当前表单有未保存更改。请先保存，再验证这份配置；不会用旧配置冒充新结果。');}
function reportDetails(row){const code=row.error||{};return [row.message,code.http_status?'HTTP '+code.http_status:null,code.code?'错误类别：'+code.code:null,code.request_id?'请求编号：'+code.request_id:null].filter(Boolean).join(' · ');}
function diagnostic(text,error=false){const p=element('p',text,error?'error':'');p.tabIndex=-1;$('catalog-result').replaceChildren(p);p.focus();}
function modelButton(role){$('browse-'+role).textContent=modelChoices[role].length?`查看全部 ${modelChoices[role].length} 个`:'浏览型号';}
function closePicker(){$('model-picker').hidden=true;pickerReturn?.setAttribute('aria-expanded','false');pickerReturn?.focus();}
function renderPicker(){
 const all=modelChoices[pickerRole],query=$('model-search').value.trim().toLowerCase(),matches=all.filter(id=>id.toLowerCase().includes(query));
 $('model-match-count').textContent=`显示 ${matches.length} / 全部 ${all.length} 个型号`;
 $('model-options').replaceChildren(...matches.map(id=>{const li=element('li'),button=element('button',id);button.type='button';button.dataset.model=id;
  if($('api-'+pickerRole).value===id){button.setAttribute('aria-current','true');button.append(element('span','当前填写','model-current'));}
  button.onclick=()=>{const input=$('api-'+pickerRole);if(input.value!==id){input.value=id;input.dispatchEvent(new Event('input',{bubbles:true}));}closePicker();};li.append(button);return li;}));
 $('model-empty').hidden=matches.length>0;$('model-empty').textContent=all.length?'没有匹配型号。可清空搜索查看全部，或关闭后手动填写。':'尚未读取这项服务的目录。请先保存配置并读取对应目录，或关闭后手动填写。';
}
for(const role of ['image','text','vision'])$('browse-'+role).onclick=()=>{
 if(pickerReturn)pickerReturn.setAttribute('aria-expanded','false');
 pickerRole=role;pickerReturn=$('browse-'+role);pickerReturn.setAttribute('aria-expanded','true');$('model-picker-title').textContent=({image:'选择生图模型',text:'选择文字整理模型',vision:'选择看图复核模型'})[role];
 $('model-search').value='';renderPicker();$('model-picker').hidden=false;$('model-search').focus();
};
$('model-search').oninput=renderPicker;
$('model-clear').onclick=()=>{$('model-search').value='';renderPicker();$('model-search').focus();};
$('model-close').onclick=closePicker;
$('model-picker').addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();closePicker();}});
$('model-search').onkeydown=event=>{if(event.key==='ArrowDown'){event.preventDefault();$('model-options').querySelector('button')?.focus();}};
$('model-options').onkeydown=event=>{const buttons=[...$('model-options').querySelectorAll('button')],index=buttons.indexOf(document.activeElement);let next;
 if(event.key==='ArrowDown')next=buttons[Math.min(index+1,buttons.length-1)];else if(event.key==='ArrowUp')next=index>0?buttons[index-1]:$('model-search');else if(event.key==='Home')next=buttons[0];else if(event.key==='End')next=buttons.at(-1);
 if(next){event.preventDefault();next.focus();}
};
async function fetchCatalog(target){
 requireSaved();const revision=formRevision;diagnostic('正在验证已保存服务并读取模型目录…');
 try{
  const data=await localAPI('POST',{target},'/catalog');if(revision!==formRevision){diagnostic('表单已变化，原目录结果已作废；请保存后重新验证。',true);return;}
  if(!data.ok){$('api-state').textContent='目录验证未通过 · 本机配置保留';diagnostic(reportDetails(data)+'；不自动重试或切换服务。',true);return;}
  catalogs[target]=data;const independent=$('assistant-enabled').checked;
  for(const role of target==='assistant'?['text','vision']:independent?['image']:['image','text','vision']){
   modelChoices[role]=[...data.models];modelButton(role);
   const selected=data.selected.find(r=>r.role===role);$('state-'+role).textContent=(selected?.listed?'目录已列出':'目录未列出，仍可手填')+' · 能力未验证';
  }
  $('api-state').textContent='目录连接与鉴权通过 · 生图、文字和看图能力尚未实测';
  diagnostic(`目录验证通过：${data.base_url}，返回 ${data.models.length} 个型号。${data.message} 点击“查看全部”浏览或搜索完整目录，也可手填。`);
 }catch(error){diagnostic('目录读取未完成：'+error.message+'；没有自动重试。',true);}
}
$('fetch-models').onclick=()=>run(()=>fetchCatalog('image'));
$('fetch-assistant-models').onclick=()=>run(()=>fetchCatalog('assistant'));
for(const role of ['text','vision','image']){
 const button=$('test-'+role);
 button.onclick=()=>{
  if(pendingTest){run(()=>testRole(role));return;}
  inlineConfirm(button,$('capability-result'),'将向已保存服务发送一次'+({image:'生图',text:'文字',vision:'看图'})[role]+'测试，可能计费。','确认发送测试',()=>testRole(role));
 };
}
async function testRole(role){
 requireSaved();
 if(pendingTest&&pendingTest.role!==role)throw Error('上一项测试结果未确认。请先核对原测试，再执行其他测试。');
 pendingTest??={role,id:crypto.randomUUID()};
 rememberTest();
 const revision=formRevision;$('capability-result').textContent='测试正在进行；请等待原结果，不重复提交。';
 try{const data=await localAPI('POST',{confirm_paid:true,roles:[role],request_id:pendingTest.id},'/check');if(data.status!=='unknown')pendingTest=null;rememberTest();if(revision!==formRevision){$('capability-result').textContent='配置已变化，此次测试仅代表发送时的旧配置。';return;}
  const row=data.results[0];$('state-'+role).textContent=data.status==='unknown'?'测试结果未知':row.status==='passed'?'真实测试通过':row.status==='not_sent'?'测试未发送':'测试未通过';
  $('capability-result').textContent=reportDetails(row)+'；仅代表本次测试。';
 }catch(error){$('capability-result').textContent='测试结果尚未确认：'+error.message+'。请先核对服务端记录；未自动重试。';}
}
$('api-form').onsubmit=e=>{e.preventDefault();run(async()=>{
 const values=formValues();
 for(const [id,key,url]of [['api-key','OPENAI_API_KEY','IMAGE_ROBOT_BASE_URL'],['assistant-key','OPENAI_ASSISTANT_API_KEY','IMAGE_ROBOT_ASSISTANT_BASE_URL']]){
  if($(id).value)values[key]=$(id).value;
  else if(apiValues&&values[url]!==apiValues[url]&&apiValues[url])throw new Error('切换服务地址时须为该服务重新填写密钥；原配置尚未改变。');
 }
 await localAPI('POST',values);$('api-key').value='';$('assistant-key').value='';await loadAPI();message('API 设置已保存到本机；连接、型号权限尚未验证。请点击“验证连接并读取模型”。');
 });};
$('reload-api').onclick=()=>run(loadAPI);
let connectionsLoaded=false,storageLoaded=false;
async function loadConnections(){
 if(connectionsLoaded)return;
 await Promise.all([loadAPI(),modelService.load()]);
 connectionsLoaded=true;
}
$('settings-api').closest('details').addEventListener('toggle',event=>{
 if(event.currentTarget.open&&!connectionsLoaded&&!busy)run(loadConnections);
});
$('settings-storage').closest('details').addEventListener('toggle',event=>{
 if(event.currentTarget.open&&!storageLoaded&&!busy)run(loadStorage);
});
setInterval(async()=>{if(document.hidden||busy||$('settings-settings').hidden||$('settings-storage').closest('details').hidden||!$('settings-storage').closest('details').open)return;try{const result=await call('plugin_update',{action:'status'});$('update-status').textContent=(result.message||result.state)+' · 运行时 '+result.current_version;}catch{}},2500);
let imageSaving=false;
function renderImageLimit(settings){
 if(imageSaving)return;
 const limit=settings.image_concurrency,select=$('image-limit');
 if(limit){
  select.replaceChildren(new Option('自动推荐','0'));
  for(let n=1;n<=64;n++)select.add(new Option(n+' 张',String(n)));
  select.value=String(limit.selection);select.disabled=false;
  $('image-limit-info').textContent='本机 '+(limit.logical_cpus??'未知')+' 个逻辑处理器 · '+(limit.memory_gib??'未知')+' GiB 内存。推荐 '+limit.recommended+' 张，当前上限 '+limit.effective+' 张，所有任务共用，任务数不限。';
  select.onchange=async()=>{
   if(imageSaving)return;
   imageSaving=true;select.disabled=true;
   try{
    await call('plugin_settings_update',{set:{image_concurrency:Number(select.value)}});
    const confirmed=await call('plugin_settings_read');
    imageSaving=false;renderImageLimit(confirmed);
   }catch(error){
    select.value=String(limit.selection);
    $('image-limit-info').textContent=error.message;
   }finally{imageSaving=false;select.disabled=false;}
  };
 }
}
async function loadDesktop(){
 const settings=await call('plugin_settings_read');
 renderImageLimit(settings);
 const makeControl=([key,spec])=>{
  const label=element('label',undefined,spec.type==='boolean'?'desktop-toggle':'desktop-range');
  const input=element(spec.enum?'select':'input');
  label.append(element('span',spec.title),input);
  if(spec.description)label.append(element('small',spec.description));
  if(spec.enum){for(const value of spec.enum)input.add(new Option(value,value));input.value=settings.values[key];}
  else if(spec.type==='boolean'){input.type='checkbox';input.checked=settings.values[key];}
  else{
   input.type=spec.type==='integer'?'number':'text';input.value=settings.values[key];
   if(spec.minimum!==undefined)input.min=spec.minimum;
   if(spec.maximum!==undefined)input.max=spec.maximum;
  }
  input.onchange=()=>run(async()=>{
   const value=spec.type==='boolean'?input.checked:spec.type==='integer'?input.valueAsNumber:input.value;
   try{await call('plugin_settings_update',{set:{[key]:value}});}finally{await loadDesktop();}
  });
  return label;
 };
 const fields=Object.entries(settings.schema.properties);
 $('general-controls').replaceChildren(...fields.filter(([k])=>['enabled','use_internal_api','api_image_stream'].includes(k)).map(makeControl));
 $('desktop-controls').replaceChildren(...fields.filter(([k])=>k.startsWith('desktop_')&&(!embedded||!['desktop_visible','desktop_size','desktop_opacity','desktop_topmost','desktop_locked'].includes(k))).map(makeControl));
 message(settings.values.enabled?'映造已开启 · 内部 API '+(settings.values.use_internal_api?'已允许':'已关闭'):'映造已关闭 · 工作记忆和本地资料仍可查看');
}
async function loadStorage(){const [info,state]=await Promise.all([call('plugin_storage'),call('plugin_status')]);$('update-status').textContent='当前运行版本：'+(state.runtime_version||'未返回');storageLoaded=true;$('local-storage-paths').textContent=info.policy+'\n数据目录：'+info.root+'\n记忆：'+info.memory+'\n可读索引：'+info.memory_index+'\n包体审美案例：'+info.bundled_cases+' 条';}
$('desktop-refresh').onclick=()=>run(loadDesktop);
$('desktop-reset').onclick=()=>run(async()=>{await call('plugin_desktop',{action:'reset_position'});$('desktop-feedback').textContent='丫鸭将回到主屏右下角。';await loadDesktop();});
for(const button of document.querySelectorAll('[data-local-folder]'))button.onclick=()=>run(async()=>{await call('plugin_storage',{section:button.dataset.localFolder});});
for(const [id,action]of [['update-check','check'],['update-install','install'],['update-rollback','rollback']])$(id).onclick=()=>run(async()=>{const result=await call('plugin_update',{action});$('update-status').textContent=result.message||JSON.stringify(result);});

if(embedded)document.documentElement.dataset.embedded='mozhou';

// Older desktop shells also get the control on their tools landing page.
if(embedded && !new URLSearchParams(location.search).has('hostImageLimit')){
 const group=$('image-limit').closest('details');
 document.querySelector('.settings-tabs').before(group);
 void call('plugin_settings_read').then(renderImageLimit).catch(error=>{$('image-limit-info').textContent=error.message;});
}

settingsTab(location.hash==='#keys'?'api':params.get('library')==='1'?'aesthetics':location.hash.slice(1));
