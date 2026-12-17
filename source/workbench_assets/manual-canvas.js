'use strict';

window.YingzaoManualCanvas = (() => {
 const dialog=document.getElementById('manual-canvas-dialog');
 const root=new URL('.',location.href);
 const fonts={song:'"Noto Serif CJK SC", SimSun, serif',sans:'"Microsoft YaHei", sans-serif',kai:'KaiTi, serif'};

 function el(tag,text,cls){
  const node=document.createElement(tag);
  if(text)node.textContent=text;
  if(cls)node.className=cls;
  return node;
 }
 function action(text,fn){
  const node=el('button',text);
  node.type='button';node.onclick=fn;
  return node;
 }
 const request=async(path,opts)=>{
  const result=await fetch(new URL(path,root),{cache:'no-store',...opts});
  const data=await result.json();
  if(!result.ok)throw new Error(data.error||'画布操作失败');
  return data;
 };
 const defaults=name=>({name,x:0,y:0,opacity:1,visible:true,locked:false});

 async function open(state,item,artifact){
  if(dialog.open)return;
  dialog.oncancel=null;
  const path='api/plugin/manual-canvas/'+state.project.id+'/'+item.id;
  const header=el('header'),notice=el('p','正在读取草稿','manual-notice');
  header.append(el('strong',item.name+' · 画布合成'),action('关闭',()=>dialog.close()));
  dialog.replaceChildren(header,notice);
  dialog.showModal();
  try {
   const draft=await request(path);
   if(dialog.open&&notice.isConnected)edit(path,item,artifact,header,notice,draft);
  } catch(error){notice.textContent=error.message;}
 }

 function edit(path,item,artifact,header,notice,draft){
  let revision=draft.revision,layers=draft.layers,selected=-1,dirty=Boolean(draft.needs_save),busy=false,drag=null;
  const undo=[],redo=[],images=new Map();
  const stage=el('div',null,'manual-stage'),canvas=el('canvas');
  [canvas.width,canvas.height]=draft.canvas;
  canvas.setAttribute('aria-label','作品合成预览');
  const ctx=canvas.getContext('2d');
  stage.append(canvas);
  const sidebar=el('aside',null,'manual-layer-panel');
  const list=el('div',null,'manual-layer-list'),properties=el('div',null,'manual-layer-props');
  const toolbar=el('div',null,'manual-tools');
  const body=el('div',null,'manual-workspace');
  body.append(stage,sidebar);
  sidebar.append(toolbar,list,properties);
  dialog.replaceChildren(header,notice,body);
  notice.setAttribute('role','status');

  function imageFor(layer){
   const url=path+'/'+layer.source+'/'+encodeURIComponent(layer.asset);
   if(!images.has(url)){
    const image=new Image();
    const record={image,status:'loading'};
    images.set(url,record);
    image.onload=()=>{record.status='ready';paint();};
    image.onerror=()=>{record.status='error';notice.textContent='图层无法读取：'+layer.name;paint();};
    image.src=new URL(url,root).href;
   }
   return images.get(url);
  }
  function paint(){
   ctx.clearRect(0,0,canvas.width,canvas.height);
   for(const layer of layers){
    if(!layer.visible)continue;
    ctx.globalAlpha=layer.opacity;
    if(layer.type==='image'){
     const record=imageFor(layer);
     if(record.status==='ready')ctx.drawImage(record.image,layer.x,layer.y,layer.width,layer.height);
    } else {
     ctx.fillStyle=layer.color;ctx.font=layer.size+'px '+fonts[layer.font];ctx.textBaseline='top';ctx.textAlign=layer.align;
     for(const [i,line] of layer.text.split('\n').entries())ctx.fillText(line,layer.x,layer.y+layer.size*1.23*i);
    }
   }
   ctx.globalAlpha=1;
  }
  function remember(){
   undo.push(structuredClone(layers));if(undo.length>50)undo.shift();
   redo.length=0;dirty=true;
  }
  function restore(from,to){
   if(!from.length)return;
   to.push(structuredClone(layers));layers=from.pop();selected=Math.min(selected,layers.length-1);
   dirty=true;update();
  }
  function add(layer){
   if(layers.length>=32)throw new Error('每个作品最多 32 个图层。');
   remember();layers.push(layer);selected=layers.length-1;update();
  }
  const input=el('input');
  input.type='file';input.accept='image/png,image/jpeg,image/webp';input.hidden=true;
  input.onchange=()=>perform(async()=>{
   const picked=input.files[0];input.value='';
   if(!picked)return;
   const asset=await request(path+'/import',{method:'POST',body:picked,headers:{'Content-Type':'application/octet-stream'}});
   const ratio=Math.min(1,canvas.width/asset.width,canvas.height/asset.height);
   add({...defaults(picked.name.slice(0,96)),type:'image',source:'local',asset:asset.asset,
    width:Math.round(asset.width*ratio),height:Math.round(asset.height*ratio)});
  });
  toolbar.append(action('导入图片',()=>input.click()),input,action('新增文字',()=>{
   if(busy)return;
   try{add({...defaults('文字'),type:'text',text:'输入文字',size:Math.min(512,Math.max(24,Math.round(canvas.height/18))),
    color:'#f6e6cc',align:'left',font:'song',x:Math.round(canvas.width/12),y:Math.round(canvas.height*0.68)});}
   catch(error){notice.textContent=error.message;}
  }),action('撤销',()=>{if(!busy)restore(undo,redo);}),action('重做',()=>{if(!busy)restore(redo,undo);}));
  if(artifact?.source_step_id)toolbar.prepend(action('使用当前候选',()=>{
   if(busy)return;
   useCandidate();
  }));
  function useCandidate(){
   try{
    const src=artifact.source_step_id;
    const img=new Image();
    img.onload=()=>{
     if(!dialog.open||!canvas.isConnected||busy)return;
     const scale=Math.min(canvas.width/img.naturalWidth,canvas.height/img.naturalHeight);
     const width=Math.round(img.naturalWidth*scale),height=Math.round(img.naturalHeight*scale);
     try {add({...defaults('生图候选'),type:'image',source:'candidate',asset:src,width,height,
      x:Math.round((canvas.width-width)/2),y:Math.round((canvas.height-height)/2)});}
     catch(error){notice.textContent=error.message;}
    };
    img.onerror=()=>{notice.textContent='当前候选图片无法读取。';};
    img.src=new URL(path+'/candidate/'+encodeURIComponent(src),root).href;
   }catch(error){notice.textContent=error.message;}
  }
  async function perform(fn){
   if(busy)return;
   busy=true;dialog.setAttribute('aria-busy','true');
   try{await fn();}catch(error){notice.textContent=error.message;}
   finally{busy=false;dialog.setAttribute('aria-busy','false');}
  }
  async function saveDraft(){
   const payload=structuredClone(layers);
   const record=await request(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision,layers:payload})});
   revision=record.revision;dirty=JSON.stringify(payload)!==JSON.stringify(layers);
   notice.textContent='已保存草稿 · 第 '+revision+' 版';
   window.dispatchEvent(new CustomEvent('yingzao-composition-saved'));
  }
  const exportPicker=el('select');
  exportPicker.setAttribute('aria-label','已导出合成版本');
  const exports=new Map((draft.exports||[]).map(row=>[row.revision,row]));
  function updateExports(){
   const label=el('option','已导出版本');
   label.value='';
   exportPicker.replaceChildren(label);
   for(const row of [...exports.values()].sort((a,b)=>b.revision-a.revision)){
    const option=el('option','第 '+row.revision+' 版 PNG');
    option.value=row.revision;exportPicker.append(option);
   }
   exportPicker.hidden=!exports.size;
  }
  exportPicker.onchange=()=>{
   const row=exports.get(Number(exportPicker.value));
   if(row)window.open(new URL(path+'/export/'+row.sha256,root),'_blank','noopener');
   exportPicker.value='';
  };
  updateExports();
  const save=action('保存草稿',()=>perform(saveDraft));
  const download=action('下载 PNG',()=>perform(async()=>{
   paint();
   if(layers.some(layer=>layer.type==='image'&&layer.visible&&imageFor(layer).status!=='ready')){
    throw new Error('请等待可见图层加载完成。');
   }
   const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
   if(!blob)throw new Error('无法导出画布。');
   if(dirty||!revision)await saveDraft();
   const record=await request(path+'/export',{method:'POST',body:blob,headers:{
    'Content-Type':'image/png','X-Yingzao-Canvas-Revision':String(revision)
   }});
   exports.set(record.revision,record);updateExports();
   window.dispatchEvent(new CustomEvent('yingzao-composition-saved'));
   const link=el('a');
   link.href=URL.createObjectURL(blob);link.download=item.name+'.png';link.click();
   setTimeout(()=>URL.revokeObjectURL(link.href),1000);
   notice.textContent='已导出 '+canvas.width+' × '+canvas.height+' PNG';
  }));
  const close=header.querySelector('button');
  close.before(exportPicker,save,download);
  close.onclick=()=>{if(!dirty||window.confirm('关闭后会丢弃未保存的画布编辑。'))dialog.close();};
  dialog.oncancel=event=>{if(dirty&&!window.confirm('关闭后会丢弃未保存的画布编辑。'))event.preventDefault();};

  function field(container,title,control){
   const label=el('label');
   label.append(el('span',title),control);container.append(label);
  }
  function change(layer,key,value){
   if(busy)return;
   remember();layer[key]=value;paint();
  }
  function prop(layer,key,title,kind,values){
   const control=el(kind==='select'?'select':kind==='textarea'?'textarea':'input');
   if(kind==='select'){
    for(const [value,label] of values){
     const option=el('option',label);
     option.value=value;control.append(option);
    }
   }else if(kind!=='textarea'){
    control.type=kind;
    if(values)[control.min,control.max,control.step]=values;
   }
   control.value=layer[key];control.disabled=layer.locked;
   if(key==='text'){
    control.maxLength=600;
    let recorded=false;
    control.oninput=()=>{
     if(busy||layer.locked)return;
     if(!recorded){remember();recorded=true;}
     layer.text=control.value;paint();
    };
    control.onblur=()=>{recorded=false;};
    field(properties,title,control);
    return;
   }
   control.onchange=()=>{
    if(kind==='number'&&!control.reportValidity())return;
    const value=kind==='number'?control.valueAsNumber:control.value;
    if(kind==='number'&&!Number.isFinite(value))return;
    change(layer,key,value);
   };
   field(properties,title,control);
  }
  function moveLayer(delta){
   const next=selected+delta;
   if(busy||next<0||next>=layers.length)return;
   remember();[layers[next],layers[selected]]=[layers[selected],layers[next]];
   selected=next;update();
  }
  function update(){
   paint();list.replaceChildren();properties.replaceChildren();
   for(let i=layers.length-1;i>=0;i--){
    const index=i,layer=layers[i],row=el('div',null,'manual-layer');
    const pick=action(layer.name,()=>{selected=index;update();});pick.setAttribute('aria-pressed',String(selected===index));
    row.append(pick,action(layer.visible?'隐藏':'显示',()=>{change(layer,'visible',!layer.visible);update();}),
     action(layer.locked?'解锁':'锁定',()=>{change(layer,'locked',!layer.locked);update();}));
    list.append(row);
   }
   const layer=layers[selected];
   if(!layer)return;
   const order=el('div',null,'manual-tools');
   order.append(action('上移',()=>moveLayer(1)),action('下移',()=>moveLayer(-1)),action('移除',()=>{
    if(busy||layer.locked)return;
    remember();layers.splice(selected,1);selected=Math.min(selected,layers.length-1);update();
   }));
   properties.append(order);
   for(const [key,title] of [['x','横坐标'],['y','纵坐标']])prop(layer,key,title,'number',[-16384,16384,1]);
   prop(layer,'opacity','透明度','number',[0,1,0.05]);
   if(layer.type==='image'){
    prop(layer,'width','宽度','number',[1,16384,1]);prop(layer,'height','高度','number',[1,16384,1]);
   }else{
    prop(layer,'text','文字内容','textarea');prop(layer,'size','字号','number',[6,512,1]);
    prop(layer,'color','颜色','color');prop(layer,'font','字体','select',[['song','宋体'],['sans','黑体'],['kai','楷体']]);
    prop(layer,'align','对齐','select',[['left','左'],['center','居中'],['right','右']]);
   }
  }
  canvas.onpointerdown=event=>{
   const layer=layers[selected];
   if(busy||!layer||!layer.visible||layer.locked||event.button!==0)return;
   drag={layer,x:layer.x,y:layer.y,px:event.clientX,py:event.clientY,moved:false};
   canvas.setPointerCapture(event.pointerId);
  };
  canvas.onpointermove=event=>{
   if(!drag)return;
   const bounds=canvas.getBoundingClientRect();
   const x=Math.round(drag.x+(event.clientX-drag.px)*canvas.width/bounds.width);
   const y=Math.round(drag.y+(event.clientY-drag.py)*canvas.height/bounds.height);
   if(!drag.moved&&(x!==drag.x||y!==drag.y)){remember();drag.moved=true;}
   if(drag.moved){drag.layer.x=Math.min(16384,Math.max(-16384,x));drag.layer.y=Math.min(16384,Math.max(-16384,y));paint();}
  };
  canvas.onpointerup=canvas.onpointercancel=()=>{if(drag){drag=null;update();}};
  notice.textContent=draft.needs_save?'作品尺寸已更新，请核对图层位置后保存。':
   revision?'已读取第 '+revision+' 版草稿':'导入图片或添加文字即可开始';
  update();
 }
 return {open};
})();
