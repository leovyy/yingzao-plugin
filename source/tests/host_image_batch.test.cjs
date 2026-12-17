const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const dispatch = eval(fs.readFileSync(path.join(__dirname, '../workflow_guides/image/host-image-batch.js'), 'utf8'));

test('single image uses the installed adapter with no host-written save callback',async()=>{
  const claim={id:'art',project_id:'p',claim_token:'original',owner:'host',session_id:'s',scene_id:'scene'};
  const prompt={target_tool:'image_gen.imagegen',status:'prepared_not_dispatched',prompt_sha256:'digest',tool_arguments:{prompt:'fixture'}};
  const phases=[],chunks=[];
  const data=Buffer.alloc(720000,3).toString('base64');
  const tools={
    mcp__yingzao_api__plugin_external_step:async args=>{
      if(args.action==='progress')phases.push(args.event.phase);
      return {structuredContent:{...claim,status:'claimed',sequence:0,lease_state:'active',prompt_execution:prompt}};
    },
    image_gen__imagegen:async args=>{
      assert.deepEqual(args,prompt.tool_arguments);
      assert.deepEqual(phases,['waiting','executing']);
      return {image_url:'data:image/png;base64,'+data};
    },
    mcp__yingzao_api__plugin_image_output:async args=>{
      assert.equal(args.offset,chunks.join('').length);
      assert.equal(args.claim_token,claim.claim_token);
      chunks.push(args.data);
      return {structuredContent:{status:args.final?'returned':'receiving'}};
    }
  };
  const run=eval(fs.readFileSync(path.join(__dirname,'../workflow_guides/image/host-image-batch.js'),'utf8'));
  const outcome=await run([{claim,prompt}]);
  assert.equal(outcome[0].status,'returned');
  assert.equal(chunks.join(''),data);
  assert.equal(chunks.length,2);
});

test('two projects launch every independent image before any return, isolating an uncertain result', async () => {
  const rows = new Map(), pending = [], submitted = [], notices = [];
  const items = ['a','a','a','b','b'].map((project_id,i) => {
    const claim = {project_id,id:String(i%3),owner:'host',scene_id:String(i),session_id:'s'};
    const prompt = {target_tool:'image_gen.imagegen',status:'prepared_not_dispatched',prompt_sha256:String(i),tool_arguments:{i}};
    rows.set(project_id+claim.id,{...claim,status:'claimed',lease_state:'active',sequence:0,prompt_execution:prompt});
    return {claim,prompt};
  });
  const adapter = {
    attempt:'test', externalStep: async args => {
      const row=rows.get(args.project_id+args.step_id);
      if(args.action==='get')return {...row};
      assert.equal(args.sequence,row.sequence+1);
      Object.assign(row,{sequence:args.sequence,status:'running'});
      if (args.sequence===2) notices.push(args.step_id);
    }, generate: ({i}) => {
      assert.equal(notices.length,5);
      return new Promise((resolve,reject)=>pending.push({i,resolve,reject}));
    },
    save: async (item,value) => async () => {
      assert.equal(value,String(item.prompt.tool_arguments.i));
      submitted.push(value);
    }, observe: ()=>{throw Error('observer unavailable');}
  };
  const first = dispatch(items,adapter);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(pending.length,5);
  const retry=await dispatch(items,adapter);
  assert.ok(retry.every(row=>row.status==='not_launched'));
  for(const job of pending.reverse()) {
    if(job.i===2)job.reject(Error('lost receipt'));
    else job.resolve(String(job.i));
  }
  const result=await first;
  assert.equal(result[2].status,'needs_reconciliation');
  assert.equal(result.filter(row=>row.status==='returned').length,4);
  assert.equal(new Set(submitted).size,4);
});

test('a late checkpoint recognizes only the original archived image return', async () => {
  const claim={project_id:'p',id:'s',operation_id:'op',owner:'host',session_id:'session',scene_id:'scene'};
  const prompt={prompt_sha256:'digest',status:'prepared_not_dispatched',target_tool:'image_gen.imagegen',tool_arguments:{}};
  for(const archived of ['exec-abcd','exec-0000']) {
    let reads=0;
    const result=await dispatch([{claim,prompt}],{attempt:'x',
      externalStep:async args=>{
        if(args.action!=='get')return;
        if(!reads++)return {...claim,sequence:0,status:'claimed',lease_state:'active',prompt_execution:prompt};
        return {status:'returned',tool_receipt:{request_id:archived,operation_id:'op',prompt_sha256:'digest'},files:[{sha256:'stored'}]};
      },
      generate:()=>({output_hint:'Saved as /output/exec-abcd.png by default.'}),
      save:()=>{throw Error('late checkpoint');}
    });
    assert.equal(result[0].status,archived==='exec-abcd'?'returned':'needs_reconciliation');
  }
});

test('a refused slot waits for capacity and invokes each image exactly once',async()=>{
  const rows=['book-a','book-b'].map(project_id=>({
    claim:{project_id,id:'art',scene_id:project_id,owner:'host',session_id:'s'},
    prompt:{target_tool:'image_gen.imagegen',status:'prepared_not_dispatched',prompt_sha256:project_id,tool_arguments:{project_id}}
  }));
  let slot=null,refusals=0;
  const calls=[];
  const results=await dispatch(rows,{attempt:'limited',
    externalStep:async args=>{
      const item=rows.find(x=>x.claim.project_id===args.project_id);
      if(args.action==='get')return {...item.claim,status:'claimed',sequence:0,lease_state:'active',prompt_execution:item.prompt};
      if(args.sequence===1){
        if(slot!==null){refusals++;return {image_admission:'waiting'};}
        slot=args.project_id;
      }
    },
    generate:async({project_id})=>{assert.equal(slot,project_id);calls.push(project_id);return project_id;},
    save:async(item,result)=>async()=>{assert.equal(result,slot);slot=null;}
  });
  assert.ok(refusals>0);
  assert.deepEqual(calls,['book-a','book-b']);
  assert.deepEqual(results.map(x=>x.status),['returned','returned']);
});
