import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

// Exercise the actual browser player with a controlled animation clock. No
// browser, media generation, model connection or installed test package.
const nodes=new Map();let draws=0;
class Node {
 constructor(){this.children=[];this.attrs={};this.dataset={};this.hidden=false;}
 setAttribute(k,v){this.attrs[k]=v;}
 append(...items){this.children.push(...items);}
 replaceChildren(...items){this.children=[...items];}
 removeAttribute(k){delete this.attrs[k];}
 getContext(){return {clearRect(){},drawImage(){draws++;}};}
}
const node=id=>{if(!nodes.has(id))nodes.set(id,new Node());return nodes.get(id);};
const context=vm.createContext({
 window:{},
 $:node,document:{hidden:false,createElement(){return new Node();}},
 requestAnimationFrame(){return 1;},cancelAnimationFrame(){},
 performance:{now(){return 0;}},matchMedia(){return {matches:false};},
 Image:class {constructor(){this.complete=true;this.naturalWidth=188;}},
 URL,root:new URL('http://127.0.0.1:12345/fixture/'),selected:'fixture',
 state:{animations:null},foldersView(){}
});
vm.runInContext(fs.readFileSync(new URL('../workbench_assets/animation-workbench.js',import.meta.url),'utf8'),context);
const run=source=>vm.runInContext(source,context);
const fixture={key:'fixture',frames:[0,1,2].map(index=>({index,duration_ms:100,url:`frame-${index}.png`})),fps:10,canvas:[188,88],duration_seconds:.3,loop:false,steps:[]};
context.state.animations={current:fixture,versions:[fixture],progress:null};
run('animationView()');
assert.match(node('animation-spec').textContent,/单次播放 · 末帧停留/);
assert.equal(run('animationPlayer.playing'),true);
run('animationTick(100);animationTick(200)');
assert.equal(run('animationPlayer.index'),2);
run('animationTick(300)');
assert.equal(run('animationPlayer.index'),2,'non-looping clip must hold its last saved frame');
assert.equal(run('animationPlayer.playing'),false);
assert.equal(node('animation-play').textContent,'重新播放');
run('playAnimation(true)');
assert.equal(run('animationPlayer.index'),0,'explicit replay restarts the actual clip');
run('seekAnimation(1)');
assert.equal(run('animationPlayer.playing'),false);
assert.equal(run('animationPlayer.index'),1);
assert.equal(node('animation-play').textContent,'播放动画','seek away from last frame updates replay label');
run('seekAnimation(2)');assert.equal(node('animation-play').textContent,'重新播放');
run('animationPlayer.data.loop=true;animationPlayer.index=2;playAnimation(true);animationTick(100)');
assert.equal(run('animationPlayer.index'),0,'looping animations retain their contract');
run('animationPlayer.index=1;document.hidden=true;animationTick(200)');
assert.equal(run('animationPlayer.index'),1,'hidden page must not advance the displayed frame');
context.state.animations={current:null,versions:[],progress:{...fixture,key:'partial',status:'running',total:20,completed:1,frames:[{index:19,duration_ms:100,url:'frame-20.png'}]}};
run('document.hidden=false;animationView()');draws=0;
run('animationPlayer.images[0].onload()');
assert.equal(draws,1,'a saved key pose must draw even when it is not frame zero');
assert.match(node('animation-frame').textContent,/第 20 \/ 20 帧/);
node('animation-frames').children[0].onclick();
assert.equal(run('animationPlayer.index'),0,'thumbnail position and original frame number remain distinct');
console.log('Animation player: non-loop hold, replay, manual seek, loop and hidden-page checks passed.');
