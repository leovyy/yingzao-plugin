/** Independent local 3D service settings. Loading/saving never starts a task. */
export function mountModelService({$,local,run,call,sealCredentials}){
 const panel=$('model-service');let revision=0,dirty=false,savedRevision=null,session=null;
 const status=$('model-service-status'),feedback=$('model-service-feedback');
 const note=(text,error=false)=>{feedback.textContent=text;feedback.classList.toggle('error',error);};
 async function api(method='GET',body,suffix=''){
  if(!local){
   if(suffix==='/check')return call('plugin_settings_connection',{service:'model',action:'check'});
   let data;
   if(method==='GET')data=await call('plugin_settings_connection',{service:'model',action:'read'});
   else{const values={...body},secret=values.api_key;delete values.api_key;
    const sealed=secret?await sealCredentials(session,{api_key:secret}):null;$('model-service-key').value='';
    data=await call('plugin_settings_connection',{service:'model',action:'save',values,revision:savedRevision,...(sealed?{sealed_credentials:sealed}:{})});}
   savedRevision=data.revision;session=data.credential_session;return data;
  }
  const response=await fetch(new URL('api/model-service-settings'+suffix,new URL('.',location.href)),{
   method,cache:'no-store',signal:AbortSignal.timeout(30000),
   ...(body?{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})
  });
  const data=await response.json();if(!response.ok)throw Error(data.error||'3D 服务设置未完成');return data;
 }
 function changed(){revision++;dirty=true;status.textContent='有未保存更改 · 原验证已作废';note('保存后再验证；不会用旧配置代替当前表单。');}
 $('model-service-form').addEventListener('input',changed);
 async function load(){
  const before=revision,data=await api();if(before!==revision)return;
  $('model-service-enabled').checked=data.enabled;
  $('model-geometry').value=data.geometry_resolution;
  $('model-texture').value=data.texture_resolution;
  $('model-service-key').value='';$('model-service-forget').checked=false;dirty=false;
  status.textContent=data.configured?'独立密钥已保存 · 实际生成能力尚未测试':'尚未配置独立 3D 密钥';
  note(data.last_check?.message||'模型版本：'+data.ai_model+'；首次使用高精细设置，不会自动降级或切服务。');
 }
 $('model-service-form').onsubmit=event=>{event.preventDefault();run(async()=>{
  const before=revision;
  note('正在保存到本机；不会提交制作任务。');
  try{
   await api('POST',{enabled:$('model-service-enabled').checked,
    geometry_resolution:$('model-geometry').value,texture_resolution:$('model-texture').value,
    api_key:$('model-service-key').value.trim(),forget_key:$('model-service-forget').checked});
   if(before!==revision){note('发送时的配置已保存，但表单又有修改；请保存当前更改后再验证。');return;}
   await load();note('独立 3D 设置已保存到本机；没有调用生成服务。');
  }catch(error){note(error.message+'；未自动重试。',true);}
 });};
 $('model-service-reload').onclick=()=>run(async()=>{try{await load();}catch(error){note(error.message,true);}});
 $('model-service-check').onclick=()=>run(async()=>{
  if(dirty){note('请先保存当前 3D 配置，再验证。',true);return;}
  const before=revision;note('正在验证已保存密钥；不生成模型。');
  try{
   const data=await api('POST',{},'/check');if(before!==revision){note('表单已变化，此次回执只代表发送时的旧配置。');return;}
   status.textContent=data.ok?'鉴权通过 · 实际生成尚未测试':'鉴权未通过';
   note(data.message+(data.http_status?' · HTTP '+data.http_status:'')+'；没有开始计费制作任务。',!data.ok);
  }catch(error){note('验证未完成：'+error.message+'；不自动重试或借用图片密钥。',true);}
 });
 if(local)load().catch(error=>note('3D 设置暂不可读取：'+error.message,true));
 return {load};
}
