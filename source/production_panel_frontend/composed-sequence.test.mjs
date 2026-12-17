import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

// Observable playback time, decoding readiness, controls and DOM identity.
// The clock deliberately misses a render deadline: cadence must not drift.
let draws=[],raf,visibility;
class Node {
 constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.attrs={};this.dataset={};this.dataset={};this.style={setProperty(){}};this.listeners={};this._text='';this.classList={add(){},remove(){},contains(){return false;},toggle(){}};}
 set textContent(v){this._text=v;} get textContent(){return this._text+this.children.map(c=>c.textContent||'').join('');}
 append(...nodes){this.children.push(...nodes);} prepend(...nodes){this.children.unshift(...nodes);} replaceChildren(...nodes){this.children=nodes;}
 setAttribute(k,v){this.attrs[k]=String(v);} addEventListener(k,f){this.listeners[k]=f;} dispatchEvent(e){this.listeners[e.type]?.();this['on'+e.type]?.();}
 getContext(){return {clearRect(){},drawImage(im){draws.push(im.src);}};}
 querySelector(selector){return this.all().find(n=>selector.startsWith('.')?(n.className||'').split(' ').includes(selector.slice(1)):selector.split(',').includes(n.tagName.toLowerCase()));}
 all(){return this.children.flatMap(n=>[n,...n.all()]);}
}
const roots=new Map(),node=id=>{if(!roots.has(id))roots.set(id,new Node());return roots.get(id);};
const document={hidden:false,body:new Node(),createElement:tag=>new Node(tag),getElementById:node,
 addEventListener(k,f){if(k==='visibilitychange')visibility=f;},removeEventListener(){},
 querySelector(s){if(s==='.output-footer'||s==='.production-rail'||s==='.evidence-shelf')return node(s);return [...roots.values()].flatMap(n=>[n,...n.all()]).find(n=>(n.className||'').split(' ').includes(s.slice(1)));},querySelectorAll(){return [];}};
// 模拟浏览器媒体查询，关闭背景动效以单独检查序列帧的计时和播放控件。
const context=vm.createContext({window:{addEventListener(){}},matchMedia(){return {matches:true,addEventListener(){}};},document,URL,Event:class{constructor(type){this.type=type;}},
 Image:class {constructor(){this.naturalWidth=1920;this.naturalHeight=832;}set src(v){this._src=v;queueMicrotask(()=>this.onload?.());}get src(){return this._src;}decode(){return Promise.resolve();}},
 performance:{now:()=>0},requestAnimationFrame(f){raf=f;return 1;},cancelAnimationFrame(){},console});
vm.runInContext(fs.readFileSync(new URL('../workbench_assets/animation-workbench.js',import.meta.url),'utf8'),context);
const canvas=new Node('canvas'),data={fps:10,canvas:[1920,832],display_size:[188,88],frames:Array.from({length:20},(_,i)=>({file_id:'n'+i,duration_ms:100})),display_frames:Array.from({length:20},(_,i)=>({file_id:'s'+i,duration_ms:100}))};
const player=context.window.YingzaoSequencePlayer(canvas,data,id=>id);
assert.equal(draws.length,0,'do not run a partly decoded sequence');
await new Promise(setImmediate);
const slider=player.controls.children.find(n=>n.attrs['aria-label']==='动画帧');
raf(0);raf(250);assert.equal(slider.value,2,'late callback uses elapsed clip time rather than advancing one frame');
raf(2000);assert.equal(slider.value,0,'loop stays anchored to real elapsed time');raf(2100);assert.equal(slider.value,1,'deadline remainder is preserved');
document.hidden=true;visibility();raf(5000);assert.equal(slider.value,1,'hidden tabs do not jump ahead');document.hidden=false;visibility();raf(9000);assert.equal(slider.value,1);
player.controls.children.find(n=>n.textContent==='下一帧').onclick();assert.equal(slider.value,2);
player.controls.children.find(n=>n.textContent==='上一帧').onclick();assert.equal(slider.value,1);
const sizing=player.controls.children.find(n=>n.attrs['aria-label']==='动画检查尺寸');sizing.value='display';sizing.onchange();await new Promise(setImmediate);assert.equal(canvas.style.width,'188px');assert.match(draws.at(-1),/^s/);
player.destroy();const old=draws.length;raf(10000);assert.equal(draws.length,old,'destroy cancels drawing');

let starts=0,destroys=0;
context.window.YingzaoSequencePlayer=()=>{starts++;return {controls:new Node(),destroy(){destroys++;}};};
context.location={href:'http://127.0.0.1:12345/workbench.html'};
vm.runInContext(fs.readFileSync(new URL('../workbench_assets/composition-canvas.js',import.meta.url),'utf8'),context);
const state={project:{id:'real-project',sequence_progress:{a:{completed:1,total:20},b:{completed:2,total:20}}},workflow:{production_completed:false,plan:{nodes:[],deliverables:[{id:'a',name:'A',sequence:{frames:20}},{id:'b',name:'B',sequence:{frames:20}}]}},models:[{kind:'external_preview',deliverable_id:'a',candidate_id:'a1',master_file:'a.png',returned_at:1,sequence:data},{kind:'external_preview',deliverable_id:'b',candidate_id:'b1',master_file:'b.png',returned_at:1,sequence:data}]};
const api=context.window.YingzaoCompositionCanvas;api.render(state);
node('live-preview').all().find(n=>n.tagName==='BUTTON'&&n.attrs['aria-label']?.startsWith('查看A')).onclick();
assert.equal(starts,1);const originalCanvas=node('live-preview').querySelector('canvas');
state.project.sequence_progress.b.completed=19;api.render(state);
assert.equal(starts,1,'another title progress refresh must not restart playback');assert.equal(destroys,0);assert.equal(node('live-preview').querySelector('canvas'),originalCanvas);
state.models[1].candidate_id='b2';api.render(state);assert.equal(starts,1,'another completed candidate must not replace the selected canvas');
assert.match(node('.output-footer').textContent,/20\/40/,'progress still updates without rebuilding the player');
console.log('Composed sequence: decoded canvas playback, elapsed cadence, hidden pause, seek, size switch and progress-preserving DOM passed.');
