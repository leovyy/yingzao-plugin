'use strict';
// 只读回归。传入本机工作台地址文件，指向已存导演评审且有重绘上版的测试项目。
// node tools/check_editor_browser.cjs <地址文件> [截图目录]，通过 NODE_PATH 提供 playwright。
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');

async function run(){
 const url=new URL(fs.readFileSync(process.argv[2],'utf8').trim());
 assert.equal(url.protocol,'http:');assert.equal(url.hostname,'127.0.0.1');
 assert(!url.username&&!url.password&&/^\/[\w-]+\/workbench\.html$/.test(url.pathname));
 const version=new URLSearchParams(url.hash.slice(1)).get('edit');
 assert(/^[a-f0-9]{32}$/.test(version)&&/^[a-f0-9]{32}$/.test(url.searchParams.get('project')));
 const browser=await chromium.launch({headless:true,...(process.env.EDGE_PATH?{executablePath:process.env.EDGE_PATH}:{})});
 try{
  const p=await browser.newPage({viewport:{width:1440,height:920},serviceWorkers:'block'});
  const errors=[],blocked=[];
  // 模拟恢复不访问模型，不写项目。只对演示项目这一条本机路径拦截精确操作。
  let fixture;
  const actions=[];
  async function respond(route,data){
   const {ticket,intent,stage,base,done}=fixture;
   if(data.pid!==url.searchParams.get('project')){blocked.push('project');return route.abort()}
   if(data.action!=='watch'){
    if(data.base!==base||data.ticket!==ticket||!['locate','paint'].includes(data.action)){
     blocked.push('unexpected draft');return route.abort();
    }
    actions.push(data);fixture.sent=true;
   }
   const job=stage==='locate'?{retry_locate:{intent,feather:8}}:{draft_intent:intent,located_feather:8};
   const info=!fixture.sent?{...job,state:'not_sent',message:'连接超时，未发送。'}:
    fixture.finish?{state:'done',result:{version:done,outside:0}}:{state:'reconnecting'};
   return route.fulfill({json:{auto:false,waiting:false,review:null,paints:data.base===base?{[ticket]:info}:{}}});
  }
  p.on('pageerror',e=>errors.push(e.name));
  // 未知写操作、审阅和绘图都在浏览器侧拦截。只允许原站读取和本机预览。
  await p.route('**/*',route=>{
   const req=route.request(),target=new URL(req.url());
   if(target.origin===url.origin&&target.pathname.startsWith(new URL('.',url).pathname)){
    if(['GET','HEAD'].includes(req.method()))return route.continue();
    if(req.method()==='POST'){
     const api=target.pathname.split('/').pop();
     try{
      const data=req.postDataJSON();
      // 工作台会在首屏和轮询时报告本页在线状态。它不写作品、改设置或触发模型。
      if(target.pathname!==new URL('api/plugin/'+api,url).pathname)throw Error('unexpected endpoint');
      if(fixture&&api==='director')return respond(route,data);
      if(api==='presence'&&data.project_id===url.searchParams.get('project')&&typeof data.client_id==='string'||
         api==='director'&&data.action==='watch'||api==='genesis'&&['directions','isolate'].includes(data.studio?.op))
       return route.continue();
     }catch{}
    }
   }
   blocked.push(req.method());return route.abort();
  });
  const get=id=>p.locator('#at-'+id);
  const shot=async name=>{
   if(!process.argv[3])return;
   fs.mkdirSync(process.argv[3],{recursive:true});
   await p.screenshot({path:path.join(process.argv[3],name+'.png')});
  };
  await p.goto(url.href);
  await get('history').waitFor();
  await p.waitForFunction(v=>document.getElementById('at-history').value===v&&document.getElementById('at-busy').hidden,version);
  await get('eye').click();
  await get('cuts').locator('button').first().waitFor();
  assert.equal(await get('cuts').locator('button').count(),3);
  if(process.env.YINGZAO_TEST_LIFT==='1'){
   // 需要指定带成片观察框的回执。只预览，不写入版本，不触发模型。
   await get('lift-observed').click();
   await p.locator('#at-split:enabled').waitFor();
   assert.equal(await get('part').getAttribute('aria-pressed'),'true');
   await get('estimate').click();await p.locator('#at-split:enabled').waitFor();
   assert.match(await get('model').innerText(),/无底片精抠/);
   assert.equal(await get('noise').inputValue(),'7');
   assert.equal(await get('plate').inputValue(),'');
   assert.equal(await get('fine').getAttribute('aria-pressed'),'false');
   await get('ground').click();await shot('estimated');
   await get('estimate').click();await p.locator('#at-split:enabled').waitFor();
   assert.equal(await get('soft').inputValue(),'1');
   await get('empty').click();
   assert.equal(await get('split').isDisabled(),true);
   await get('zoom').click();await get('eye').click();
   await get('cuts').locator('button').first().waitFor();
   assert.equal(await get('history').inputValue(),version);
   console.log('PASS · 导演框转本机分离、无底片精抠、退出并复原');
  }
  await get('cuts').locator('button').first().hover();await get('framing').waitFor();
  await shot('review');
  await get('cuts').locator('button').first().click();
  assert((await get('brief').inputValue()).length>0);
  assert.equal(await get('rect').getAttribute('aria-pressed'),'true');
  // 侧栏内在本版取景间切换，用户编辑过的句子不能被下一次点卡覆盖。
  const shots=get('cuts').locator('button'),draft=await get('brief').inputValue();
  assert(await shots.first().isVisible());
  await shots.nth(1).hover();await get('framing').waitFor();
  await shots.nth(1).click();assert.notEqual(await get('brief').inputValue(),draft);
  await get('brief').fill('保留我的局部修改');await shots.first().click();
  assert.equal(await get('brief').inputValue(),'保留我的局部修改');
  await p.setViewportSize({width:460,height:850});await p.waitForTimeout(350);
  const send=await get('submit').boundingBox();assert(send&&send.y+send.height<=850&&send.x+send.width<=460);
  await p.setViewportSize({width:1440,height:920});
  await get('brief').fill('');await get('smart').click();
  assert.equal(await get('screen').getAttribute('data-mode'),'smart');
  assert.equal(await get('submit').isDisabled(),true);
  assert.equal(await get('smart').getAttribute('aria-pressed'),'true');
  await p.locator('button[data-tab="layers"]').click();
  await get('check').waitFor();await get('wipe').fill('80');await get('fit-change').click();
  assert.equal(await get('fit-change').textContent(),'回到全景');
  await get('fit-change').click();
  await p.locator('button[data-tab="cut"]').click();
  await get('fine').click();await p.locator('#at-split:enabled').waitFor();
  assert.match(await get('model').innerText(),/底片精抠/);
  await get('ground').click();await get('inspect-cut').click();
  await shot('matte');
  await get('inspect-cut').click();await get('fine').click();
  assert.equal(await get('plate').inputValue(),'');
  await get('busy').waitFor({state:'hidden'});
  // 在已做完只读核验的相同编辑器内注入连接错误。回图引用现有另一版，仅测跳转和保留输入。
  if(process.env.YINGZAO_TEST_RECOVERY==='1'){
   const done=await get('history').evaluate(el=>[...el.options].find(o=>o.value!==el.value)?.value);
   assert(done);
   for(const stage of ['locate','paint','button']){
    const ticket='b1d8f139-33e5-492a-8bfd-800597874fab',intent='只改变倒影的末端';
    actions.length=0;
    fixture={ticket,intent,stage,base:version,done};
    await p.reload();
    await p.waitForFunction(v=>document.getElementById('at-history').value===v&&document.getElementById('at-busy').hidden,version);
    await p.locator('button[data-tab="paint"]').click();
    const draft=get('jobs').locator('.at-unsent');
    await draft.waitFor();assert.equal(await draft.locator('.at-draft').textContent(),intent);
    if(stage==='button'){
     await draft.getByRole('button',{name:'重新连接并重绘'}).click();
    }else{
     await get('smart').click();await get('brief').fill(intent);
     await get('brief').press('Enter');await get('brief').press('Enter');
    }
    await get('jobs').getByText(/正在重新检查/).waitFor();
    assert.equal(actions.length,1);
    assert.equal(actions[0].action,stage==='locate'?'locate':'paint');
    if(stage==='locate'){assert.equal(actions[0].intent,intent);assert.equal(actions[0].feather,8)}
    if(stage==='paint')await get('brief').fill('保留我正在写的新句子');
    fixture.finish=true;
    if(stage==='paint'){
     await get('jobs').getByText('查看回图').waitFor();
     assert.equal(await get('history').inputValue(),version);
     assert.equal(await get('brief').inputValue(),'保留我正在写的新句子');
    }else{
     await p.waitForFunction(v=>document.getElementById('at-history').value===v&&document.getElementById('at-busy').hidden,done);
    }
    assert.equal(actions.length,1);
   }
   console.log('PASS · 模拟连接恢复 · 待处理原句、原票号、重复回车、保留新输入、自动预览');
  }
  assert.equal(errors.length,0,'浏览器脚本异常');assert.equal(blocked.length,0,'遇到白名单之外的请求，已经拦截');
  console.log('PASS · 版本直达、导演取景、手动与自动定位、上版对照、精抠和退出复原');
 }finally{await browser.close()}
}
// 网址包含本机一次性能力凭证，失败时也不输出完整链接或浏览器请求日志。
run().catch(e=>{
 console.error(e.name,String(e.message).split('\n')[0].replace(/https?:\/\/\S+/g,'[本机地址]'));
 process.exitCode=1;
});
