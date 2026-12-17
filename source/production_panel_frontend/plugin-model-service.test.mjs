import assert from 'node:assert/strict';
import {mountModelService} from './plugin-model-service.js';

function fixture(local=true){
 const nodes=new Map(),calls=[];let pending;
 const $=id=>{if(!nodes.has(id))nodes.set(id,{value:'',checked:false,hidden:false,textContent:'',addEventListener(k,f){this[k]=f;},classList:{toggle(){}}});return nodes.get(id);};
 const saved={schema:1,provider:'meshy',enabled:false,ai_model:'meshy-7.1',geometry_resolution:'2k',texture_resolution:'4k',configured:false,last_check:null};
 globalThis.location={href:'http://127.0.0.1:12345/session/plugin.html'};
 globalThis.fetch=async(url,options)=>{calls.push({url:String(url),options});return {ok:true,json:async()=>String(url).endsWith('/check')?{ok:true,message:'鉴权通过',billable_task_started:false}:saved};};
 const controller=mountModelService({$,local,run(fn){pending=fn();return pending;},
  call:async(name,args)=>{calls.push({name,args});return {...saved,revision:'fixture-revision',credential_session:{id:'fixture-session'}};},
  sealCredentials:async(session,values)=>{assert.ok(values.api_key);return {id:session.id,key:'sealed-fixture'};}});
 return {$,calls,saved,controller,done:async()=>{await new Promise(resolve=>setImmediate(resolve));await pending;}};
}
let f=fixture();await f.done();
assert.equal(f.calls.length,1);assert.equal(f.calls[0].options.method,'GET');
assert.equal(f.$('model-geometry').value,'2k');assert.equal(f.$('model-texture').value,'4k');
assert.match(f.$('model-service-status').textContent,/尚未配置/);
f.$('model-service-form').input();f.$('model-service-check').onclick();await f.done();
assert.equal(f.calls.length,1,'unsaved 3D changes must not authenticate old settings');
f.$('model-service-enabled').checked=true;f.$('model-service-key').value='fixture-private-3d-key';
f.$('model-service-form').onsubmit({preventDefault(){}});await f.done();
const post=f.calls.find(call=>call.options.method==='POST');assert.ok(post);
assert.equal(post.url,'http://127.0.0.1:12345/session/api/model-service-settings');
assert.deepEqual(JSON.parse(post.options.body),{enabled:true,api_key:'fixture-private-3d-key',forget_key:false,geometry_resolution:'2k',texture_resolution:'4k'});
assert.equal(f.$('model-service-key').value,'','successful save clears the visible key');
assert.ok(![...f.calls].some(call=>/multi-image-to-3d/.test(call.url)),'settings must never submit a model job');
f.$('model-service-check').onclick();await f.done();
assert.equal(f.calls.at(-1).url,'http://127.0.0.1:12345/session/api/model-service-settings/check');
assert.match(f.$('model-service-status').textContent,/实际生成尚未测试/);
f=fixture(false);await f.done();assert.equal(f.calls.length,0);assert.equal(f.$('model-service').hidden,false);
await f.controller.load();f.$('model-service-key').value='fixture-native-3d-secret';
f.$('model-service-form').onsubmit({preventDefault(){}});await f.done();
const native=f.calls.find(c=>c.args.action==='save');assert.equal(native.name,'plugin_settings_connection');
assert.equal(native.args.service,'model');assert.ok(native.args.sealed_credentials);
assert.ok(!JSON.stringify(native).includes('fixture-native-3d-secret'));
assert.equal(f.$('model-service-key').value,'');
console.log('3D settings: local and native sealed forms, explicit save/check, dirty guard and no task creation passed.');
