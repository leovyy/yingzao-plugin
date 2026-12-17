'use strict';
// Scoped adapter for composed artboards, reusing this player's real-frame timing.
window.YingzaoSequencePlayer=(image,data,url)=>{
 const controls=document.createElement('div');controls.className='sequence-controls';controls.style.cssText='display:flex;gap:8px;align-items:center;flex-wrap:wrap;width:100%;font-size:12px';
 const button=(text,fn)=>{const b=document.createElement('button');b.type='button';b.textContent=text;b.onclick=fn;controls.append(b);return b;};
 let frames=data.frames,index=0,playing=true,timer=0,last=null,position=0,dead=false,generation=0,ready=false,images=[],starts=[];
 const context=image.getContext('2d'),buttons=[];
 const play=button('暂停播放',()=>{playing=!playing;last=null;show();});buttons.push(play);
 buttons.push(button('上一帧',()=>seek(index-1)),button('下一帧',()=>seek(index+1)));
 const range=document.createElement('input');range.type='range';range.min=0;range.max=frames.length-1;range.value=0;range.setAttribute('aria-label','动画帧');range.style.width='110px';range.oninput=()=>seek(Number(range.value));controls.append(range);
 const size=document.createElement('select');size.setAttribute('aria-label','动画检查尺寸');for(const [v,t]of [['native','原生母版'],['display','实际188×88']]){const op=document.createElement('option');op.value=v;op.textContent=t;size.append(op);}controls.append(size);
 const label=document.createElement('span');controls.append(label);
 async function load(){
  const ticket=++generation;ready=false;last=null;frames=size.value==='display'?data.display_frames:data.frames;index=Math.min(index,frames.length-1);starts=[];let cursor=0;for(const f of frames){starts.push(cursor);cursor+=f.duration_ms;}position=starts[index];
  for(const b of buttons)b.disabled=true;range.disabled=true;label.textContent='正在准备动画…';
  try{
   const decoded=await Promise.all(frames.map(f=>new Promise((resolve,reject)=>{const im=new Image();im.onload=()=>resolve(im);im.onerror=reject;im.src=url(f.file_id);})));
   await Promise.all(decoded.map(im=>im.decode?im.decode():Promise.resolve()));
   if(dead||ticket!==generation)return;
   images=decoded;ready=true;last=null;image.width=images[0].naturalWidth;image.height=images[0].naturalHeight;
   image.style.width=size.value==='display'?data.display_size[0]+'px':'';image.style.height=size.value==='display'?data.display_size[1]+'px':'';
   image.dispatchEvent(new Event('load'));for(const b of buttons)b.disabled=false;range.disabled=false;show();
  }catch(error){if(dead||ticket!==generation)return;playing=false;label.textContent='动画无法读取，请查看执行记录。';}
 }
 function show(){if(!ready)return;context.clearRect(0,0,image.width,image.height);context.drawImage(images[index],0,0);range.value=index;label.textContent=`第 ${index+1} / ${frames.length} 帧 · ${data.fps} FPS`;play.textContent=playing?'暂停播放':'播放动画';play.setAttribute('aria-pressed',String(playing));}
 function seek(i){if(!ready)return;index=(i+frames.length)%frames.length;position=starts[index];playing=false;last=null;show();}
 function tick(now){if(dead)return;if(ready&&playing&&!document.hidden&&last!==null){const total=starts[starts.length-1]+frames[frames.length-1].duration_ms;position=(position+now-last)%total;let next=frames.length-1;while(next>0&&position<starts[next])next--;if(next!==index){index=next;show();}}last=now;timer=requestAnimationFrame(tick);}
 const visibility=()=>{last=null;};document.addEventListener('visibilitychange',visibility);
 size.onchange=load;load();timer=requestAnimationFrame(tick);
 return {controls,destroy(){dead=true;generation++;document.removeEventListener('visibilitychange',visibility);cancelAnimationFrame(timer);}};
};
let animationPlayer=null,animationChoice=null,animationSignature='';
const animationStages={joint_scene_refinement:'精修剑与文字共同场景',animation_prepare:'锁定真实素材与画布',animation_frames:'渲染并保存真实序列帧',animation_atlas:'拼装精灵图集',animation_compress:'无损压缩动画预览',animation_validate:'核对像素与播放时长',animation_package:'归档交付',animation_runtime:'适配并核验运行时尺寸',completed:'制作完成'};
function stopAnimationPlayer(){if(animationPlayer)cancelAnimationFrame(animationPlayer.timer);animationPlayer=null;}
function animationFolder(){return animationPlayer?.data.folder;}
function animationTick(now){
 const p=animationPlayer;if(!p||!p.playing||document.hidden)return;
 const duration=p.data.frames[p.index]?.duration_ms||125;
 if(now-p.since>=duration){
  if(p.index===p.data.frames.length-1&&p.data.loop===false){playAnimation(false);return;}
  p.index=(p.index+1)%p.data.frames.length;p.since=now;drawAnimationFrame();
 }
 p.timer=requestAnimationFrame(animationTick);
}
function playAnimation(on){const p=animationPlayer;if(!p)return;cancelAnimationFrame(p.timer);if(on&&p.data.loop===false&&p.index===p.data.frames.length-1){p.index=0;drawAnimationFrame();}p.playing=on;p.since=performance.now();$('animation-play').textContent=on?'暂停播放':p.data.loop===false&&p.index===p.data.frames.length-1?'重新播放':'播放动画';$('animation-play').setAttribute('aria-pressed',String(on));if(on)p.timer=requestAnimationFrame(animationTick);}
function drawAnimationFrame(){
 const p=animationPlayer;if(!p)return;const im=p.images[p.index],canvas=$('animation-canvas');
 if(im?.complete&&im.naturalWidth){const ctx=canvas.getContext('2d');ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(im,0,0);}
 $('animation-seek').value=p.index;$('animation-frame').textContent=`第 ${(p.data.frames[p.index]?.index??p.index)+1} / ${p.data.total||p.data.frames.length} 帧 · ${p.data.fps} FPS`;
 for(const b of $('animation-frames').children)b.setAttribute('aria-pressed',String(Number(b.dataset.index)===p.index));
}
function seekAnimation(index){if(!animationPlayer)return;animationPlayer.index=Math.max(0,Math.min(animationPlayer.data.frames.length-1,index));playAnimation(false);drawAnimationFrame();}
function animationView(){
 const a=state.animations,studio=$('animation-studio');if(!studio)return;
 const live=a?.progress?.status==='running'?a.progress:null;
 const chosen=a?.versions.find(v=>v.key===animationChoice),data=live?.frames.length?live:chosen||a?.current;
 const hasAnimation=Boolean(data||live);studio.hidden=!hasAnimation;$('live-preview').hidden=hasAnimation;
 if(!hasAnimation){stopAnimationPlayer();animationSignature='';return;}
 const liveData=Boolean(live&&data===live),key=JSON.stringify({pid:selected,key:data?.key,status:a?.progress?.status,n:data?.frames.length,loop:data?.loop,choice:animationChoice,unity:data?.unity_url,rework:data?.rework_status});
 const failed=a?.progress?.status==='failed';
 $('animation-progress').textContent=failed?'本次动画处理失败 · 保留原文件与历史交付，请查看制作记录':live?`${animationStages[live.stage]||live.stage} · 已保存 ${live.completed} / ${live.total} 帧`:'已保存的真实动画 · 可播放、逐帧查看或查看图集';
 if(data?.rework_status==='rejected_historical'&&!live)$('animation-progress').textContent='历史被拒候选 · 保留对照，等待本轮返工；不是当前交付';
 $('animation-steps').replaceChildren();const steps=live?.steps||(failed?a.progress.steps:null)||data?.steps||[];
 for(const step of steps){const label=document.createElement('span');label.textContent=animationStages[step.stage]||step.stage;$('animation-steps').append(label);}
 if(!steps.length)$('animation-steps').textContent='历史版本仅回看真实保存帧；没有当时进度记录，不补造制作过程。';
 if(key===animationSignature)return;animationSignature=key;stopAnimationPlayer();
 const version=$('animation-version');version.replaceChildren();
 for(const row of a?.versions||[]){const option=document.createElement('option');option.value=row.key;const variant=row.variant_id?`${row.variant_id} · ${row.variant_name||'设计方案'} · `:'';option.textContent=`${variant}${row.rework_status==='rejected_historical'?'历史被拒候选':row.current?'当前候选 · 尚需审查':'历史版本'} · ${row.frames.length} 帧 / ${row.fps} FPS`;version.append(option);}
 version.disabled=Boolean(live);version.value=data?.key||'';
 $('animation-downloads').replaceChildren();
 for(const [url,label]of [[data?.unity_url,'下载本游戏称号资源包'],[data?.runtime_url,'下载通用精灵图集'],[data?.full_url,'下载母版完整备份']])if(url){const link=document.createElement('a');link.href=new URL(url,root);link.textContent=label;$('animation-downloads').append(link);}
 $('animation-error').textContent=failed?(a.progress.error||'动画处理失败，未重发模型请求。'):'';$('animation-frames').replaceChildren();
 if(!data){$('animation-frame').textContent='等待首张真实帧保存';return;}
 const p={data,images:[],index:liveData?data.frames.length-1:0,playing:false,timer:0,since:0};animationPlayer=p;
 const canvas=$('animation-canvas');canvas.width=data.canvas[0];canvas.height=data.canvas[1];$('animation-seek').max=data.frames.length-1;
 const atlas=$('animation-atlas');atlas.hidden=true;atlas.removeAttribute('src');if(data.atlas_url)atlas.src=new URL(data.atlas_url,root);canvas.hidden=false;$('animation-mode').value='playback';
 for(const [position,frame]of data.frames.entries()){
  const im=new Image();im.onload=()=>{if(animationPlayer===p&&p.index===position)drawAnimationFrame();};im.onerror=()=>{if(animationPlayer===p){$('animation-error').textContent='某帧不可读取；已停止播放，请查看检查证据。';playAnimation(false);}};im.src=new URL(frame.url,root).href;p.images.push(im);
  const button=document.createElement('button');button.dataset.index=position;button.setAttribute('aria-label','查看第 '+(frame.index+1)+' 帧');const thumb=document.createElement('img');thumb.alt='';thumb.src=im.src;thumb.loading='lazy';const caption=document.createElement('span');caption.textContent=String(frame.index+1).padStart(2,'0');button.append(thumb,caption);button.onclick=()=>seekAnimation(position);$('animation-frames').append(button);
 }
 $('animation-spec').textContent=`${data.canvas[0]} × ${data.canvas[1]} px · ${data.frames.length} 帧${data.duration_seconds?' · '+data.duration_seconds+' 秒':''} · ${data.loop===false?'单次播放 · 末帧停留':data.loop===true?'循环播放':'播放方式待读取'} · ${data.adaptation?'显式运行时尺寸适配 · 母版保留':'原生尺寸'}`;
 drawAnimationFrame();playAnimation(!failed&&!liveData&&!matchMedia('(prefers-reduced-motion: reduce)').matches);
}
function initAnimationStudio(){
 $('animation-play').onclick=()=>playAnimation(!animationPlayer?.playing);
 $('animation-prev').onclick=()=>seekAnimation((animationPlayer?.index||0)-1);
 $('animation-next').onclick=()=>seekAnimation((animationPlayer?.index||0)+1);
 $('animation-seek').oninput=()=>seekAnimation(Number($('animation-seek').value));
 $('animation-version').onchange=()=>{animationChoice=$('animation-version').value;animationSignature='';animationView();foldersView();};
 $('animation-mode').onchange=()=>{const atlas=$('animation-mode').value==='atlas';$('animation-canvas').hidden=atlas;$('animation-atlas').hidden=!atlas;if(atlas)playAnimation(false);};
 $('animation-background').onchange=()=>$('animation-screen').dataset.background=$('animation-background').value;
 document.addEventListener('visibilitychange',()=>{if(document.hidden)playAnimation(false);});
}
