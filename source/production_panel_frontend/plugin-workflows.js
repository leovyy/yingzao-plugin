export function mountWorkflows({$,call,element}){
 let library=null,filter='all';
 const guides=new Map();
 const groups=[['all','全部'],['execute','工序目录'],['guide','领域指导'],['native','模型与动画'],['source','参考与来源']];
 const host=$('workflow-library-list'),nav=$('workflow-library-filters'),search=$('workflow-library-search');
 function section(title,rows){
  if(!rows.length)return;const group=element('section',undefined,'workflow-library-group');group.append(element('h3',title));
  for(const row of rows){const item=element('details',undefined,'workflow-library-entry'),summary=element('summary'),head=element('span',undefined,'workflow-library-title');
   head.append(element('strong',row.title||row.label||row.name||row.id),element('small',row.execution||row.kind||'参考资料'));
   summary.append(head);if(row.mandatory)summary.append(element('span','每个需求必经','workflow-required'));item.append(summary);
   item.append(element('p',row.description||row.condition||row.use||row.hint||''));
   if(row.inputs)item.append(element('p','输入：'+(row.inputs.join('、')||'当前需求')+'；输出：'+row.output,'muted'));
   if(row.steps){const flow=element('div',undefined,'workflow-mini-flow');for(const step of row.steps)flow.append(element('span',step.title));item.append(flow);}
   if(row.phases){const flow=element('ol',undefined,'workflow-refinement-phases');for(const step of row.phases)flow.append(element('li',step.title));item.append(flow);}
   if(row.acceptance)item.append(element('p',row.acceptance,'muted'));
   if(row.kind==='制作技能'){
    const read=element('button','查看完整步骤'),body=element('div');
    read.type='button';
    read.onclick=async()=>{
     read.disabled=true;
     try{
      if(!guides.has(row.sha256)){
       const guide=await call('plugin_workflow',{action:'catalog',query:row.id});
       if(guide.sha256!==row.sha256)throw Error('方法版本已改变，请刷新工作流库。');
       guides.set(row.sha256,guide.instructions);
      }
      body.replaceChildren(element('pre',guides.get(row.sha256),'workflow-guide'));
      read.remove();
     }catch(error){body.textContent=error.message;read.disabled=false;}
    };
    item.append(read,body);
   }
   const links=[...(row.sources||[]),...(row.url?[row.url]:[])];for(const url of links){try{const parsed=new URL(url);if(parsed.protocol!=='https:')continue;const a=element('a','查看原始资料');a.href=parsed.href;a.target='_blank';a.rel='noopener noreferrer';item.append(a);}catch{}}
   if(row.sha256){const proof=element('small','版本指纹 '+row.sha256.slice(0,16));proof.title=row.sha256;item.append(proof);}
   group.append(item);
  }host.append(group);
 }
 function render(){
  if(!library)return;const q=search.value.trim().toLocaleLowerCase();const match=row=>!q||JSON.stringify(row).toLocaleLowerCase().includes(q);host.replaceChildren();
  for(const b of nav.children)b.setAttribute('aria-pressed',String(b.dataset.filter===filter));
  if(filter==='all'||filter==='execute'){
   section('固定必经的完成度与交付检查',[library.refinement,...library.units.filter(u=>u.id==='host_compress')].filter(match));
   section('按需求选择与组合的工序',library.units.filter(u=>!u.mandatory&&match(u)));
   section('创作类型',library.families.filter(match));
   section('可复用编排模板',library.templates.map(t=>({...t,title:t.label,execution:t.automatic_dag_adapter===false?'专用适配器，游戏消费尚未验证':'原生模板，需当前作品与参数',description:t.description||t.label,steps:(t.units||t.stages||[]).map(id=>({title:library.units.find(u=>u.id===id)?.label||id}))})).filter(match));
  }
  if(filter==='all'||filter==='guide')section('领域指导与规则',library.guides.filter(match));
  if(filter==='all'||filter==='native'){section('模型与动画阶段',library.production_stages.filter(match));section('专用制作链路',library.features.filter(match));}
  if(filter==='all'||filter==='source')section('保留来源与设计参考',library.sources.filter(match));
  if(!host.children.length)host.append(element('p','没有匹配的工作流。试试“材质”“题字”或“压缩”。','muted'));
 }
 for(const [id,title]of groups){const b=element('button',title);b.dataset.filter=id;b.onclick=()=>{filter=id;render();};nav.append(b);}
 search.oninput=render;
 $('workflow-library-refresh').onclick=()=>refresh();
 async function refresh(){
  $('workflow-library-status').textContent='正在读取本机工作流库…';
  try{library=await call('plugin_workflow',{action:'catalog'});const c=library.counts;
   $('workflow-library-status').textContent=`${c.units} 个工序，${c.guides} 份领域指导，${c.production_stages} 个原生阶段。来源参考与执行能力分别标明。`;
   render();
  }catch(error){$('workflow-library-status').textContent='读取失败：'+error.message;}
 }
 return {refresh};
}
