'use strict';
// node tools/check_scene_browser.cjs <工作台地址文件> [截图目录]
// 指向本机有既存视觉关系（含光影、空间和视线路径）的演示版本。拒绝写操作和任何模型请求。
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
async function test(){
 const u=new URL(fs.readFileSync(process.argv[2],'utf8').trim());
 assert.equal(u.protocol,'http:');assert.equal(u.hostname,'127.0.0.1');
 assert(!u.username&&!u.password&&/^\/[\w-]+\/workbench\.html$/.test(u.pathname));
 const part=new URLSearchParams(u.hash.slice(1)),pid=u.searchParams.get('project'),version=part.get('edit');
 assert.equal(part.get('view'),'scene');assert(!part.has('shot'));
 assert([pid,version].every(v=>/^[a-f0-9]{32}$/.test(v)));
 const folder=process.argv[3];if(folder)fs.mkdirSync(folder,{recursive:true});
 const browser=await chromium.launch({headless:true,...(process.env.EDGE_PATH?{executablePath:process.env.EDGE_PATH}:{})});
 try{
  const p=await browser.newPage({viewport:{width:1420,height:920},serviceWorkers:'block'});
  const errors=[],blocked=[];
  p.setDefaultTimeout(12000);
  p.on('pageerror',e=>errors.push(e.name));
  await p.route('**/*',route=>{
   const req=route.request(),dest=new URL(req.url());
   if(dest.origin===u.origin&&dest.pathname.startsWith(new URL('.',u).pathname)){
    if(req.method()==='GET'||req.method()==='HEAD')return route.continue();
    if(req.method()==='POST'){
     try{
      const op=dest.pathname.split('/').pop(),body=req.postDataJSON();
      if(op==='presence'||body.pid===pid&&(op==='director'&&body.action==='watch'&&body.base===version||
        op==='genesis'&&body.studio?.op==='directions'))return route.continue();
     }catch{}
    }
   }
   blocked.push(req.method());return route.abort();
  });
  const at=id=>p.locator('#at-'+id);
  const shot=async(name,wait=680)=>{
   await p.waitForTimeout(wait);
   if(folder)await p.screenshot({path:path.join(folder,name+'.png')});
  };
  await p.goto(u.href);
  await p.locator('#at-objects button').first().waitFor();
  assert.equal(await at('history').inputValue(),version);
  assert.equal(await p.locator('#atelier').getAttribute('data-atelier-tab'),'map');
  const size=await p.locator('#at-objects button').count();
  assert(size>1);
  await shot('map');
  // 观察范围与已选关系独立，筛选不改版本，不将未提交的范围传给宿主。
  for(const key of ['空间','光影']){
   const filter=p.locator('[data-spectrum="'+key+'"]');
   await filter.click();
   assert.equal(await filter.getAttribute('aria-pressed'),'true');
   assert(await p.locator('#at-objects button:visible').count()>=2);
   assert.equal(await p.locator('.sc-link[data-active=true] .sc-type').innerText(),key);
  }
  const active=p.locator('#at-objects button[aria-pressed=true]');
  const from=await active.getAttribute('data-object');
  if(await at('areas').isVisible()){
   await at('areas').selectOption({index:1});
   await p.locator('#at-chart .sc-extent').waitFor();
   await shot('local');
   await at('areas').selectOption('');
   assert.equal(await active.getAttribute('data-object'),from);
   assert.equal(await p.locator('[data-spectrum="光影"]').getAttribute('aria-pressed'),'true');
  }
  await at('trace').click();
  await at('cinema').waitFor();
  await shot('sequence',2100);
  const seek=at('seek');
  await seek.focus();await seek.press('End');
  assert.equal(await seek.inputValue(),'1000');
  assert.equal(await at('cinema').getAttribute('data-play'),'false');
  await seek.press('Home');await seek.press('PageUp');
  assert(+await seek.inputValue()>0&&+await seek.inputValue()<1000);
  await seek.press('End');
  // 暂停、按住原图、放开、换镜头和 Esc 均不得触发编辑器快捷键或丢失当前工程。
  await at('raw-view').hover();await p.mouse.down();
  assert.equal(await at('cinema').getAttribute('data-clean'),'true');
  await p.mouse.up();
  assert.equal(await at('cinema').getAttribute('data-clean'),'false');
  await at('by-route').click();await p.keyboard.press('Delete');
  await p.keyboard.press('Escape');
  assert(!await at('cinema').isVisible());
  assert.equal(await at('history').inputValue(),version);
  assert.equal(await active.getAttribute('data-object'),from);
  await at('node-zoom').click();await shot('detail');
  await at('zoom').click();await p.waitForTimeout(650);
  assert.equal(await at('zoom').textContent(),'100%');
  await p.emulateMedia({reducedMotion:'reduce'});
  await p.setViewportSize({width:390,height:844});
  await at('immerse').click();await shot('narrow',380);
  assert.equal(await at('cinema').getAttribute('data-play'),'false');
  assert(await at('cinema').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await at('land').click();
  assert(!await at('cinema').isVisible());
  await p.setViewportSize({width:1420,height:920});
  await at('link-edit').click();
  assert.equal(await p.locator('#atelier').getAttribute('data-atelier-tab'),'paint');
  assert.match(await at('brief').inputValue(),/同时调整/);
  await shot('paint-preview');
  await at('undo').click();
  assert(await at('submit').isDisabled());
  assert.equal(await at('history').inputValue(),version);
  assert.deepEqual(errors,[]);assert.deepEqual(blocked,[]);
  console.log('PASS · 关系筛选、沉浸巡游、按住原图、弱动态、定位、预填与撤销 · 无模型和写请求');
 }finally{await browser.close()}
}
test().catch(e=>{
 // 出错时也不能把端口令牌或用户内容打印到构建输出。
 console.error(e.name,String(e.message).split('\n')[0].replace(/https?:\/\/\S+/g,'[本机地址]'),e.stack?.match(/check_scene_browser\.cjs:\d+:\d+/)?.[0]);process.exitCode=1;
});
