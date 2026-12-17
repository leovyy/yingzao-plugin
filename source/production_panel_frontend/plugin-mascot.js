export function mountMascot({$,run,local,openLibrary}){
 const button=$('yaya-feed'),status=$('yaya-status');
 button.onclick=openLibrary;
 button.addEventListener('dragover',e=>{e.preventDefault();button.classList.add('dragover');e.dataTransfer.dropEffect='copy';});
 button.addEventListener('dragleave',()=>button.classList.remove('dragover'));
 button.addEventListener('drop',e=>{e.preventDefault();button.classList.remove('dragover');const files=[...e.dataTransfer.files];run(async()=>{
  if(!local)throw Error('请在完整本机设置页拖入喂图，原图不会经过聊天。');
  if(!files.length)throw Error('请拖入图片文件。');
  let count=0;for(const file of files){const mime=file.type||({'png':'image/png','jpg':'image/jpeg','jpeg':'image/jpeg','webp':'image/webp'}[file.name.split('.').at(-1).toLowerCase()]);
   if(!['image/png','image/jpeg','image/webp'].includes(mime)||file.size>24*1024*1024)throw Error('仅支持不超过24MiB的 PNG、JPEG、WebP 图片；已保存的图片保留。');
   status.textContent=`正在保存 ${count+1} / ${files.length} 张原图…`;
   const response=await fetch(new URL('api/plugin/aesthetics/upload',new URL('.',location.href)),{method:'POST',headers:{'Content-Type':mime,'X-Image-Name':encodeURIComponent(file.name),'X-Collection':encodeURIComponent('我的参考')},body:file});
   const value=await response.json();if(!response.ok)throw Error(value.error||'喂图保存失败');count++;
  }status.textContent=`已保存 ${count} 张参考；分析和整图偏好尚未确认。`;openLibrary();
 });});
 if(new URLSearchParams(location.search).get('embedded')==='mozhou'){button.querySelector('img')?.remove();button.textContent='导入参考原图／打开审美库';button.setAttribute('aria-label','导入参考原图或打开审美库');const area=document.querySelector('.yaya-area');area?.classList.add('mozhou-reference-drop');if(area)area.hidden=false;}
 const image=$('yaya-image');if(image)image.onerror=()=>{image.hidden=true;$('yaya-placeholder').hidden=false;};
}
