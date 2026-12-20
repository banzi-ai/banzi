'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');

const name = 'Banzi · Helper · abcdef987654';
const id = 7;
const read = {url:'https://reports.example.org/team', selector:'#orders'};
const entry = {id, name, ownership:'user'};
const request = {name, id, read};
const run = async (...args) => (await import('../ego.mjs')).run(...args);

function fixture(options={}) {
  let spaces = options.spaces || [entry];
  const frame = {url:read.url, id:'top', loaderId:'loader'};
  const finished = [];
  const calls = [];
  const page = {
    async url(){return options.url || read.url;},
    async cdp(method, params){
      calls.push(method);
      if (method==='Page.getFrameTree') return {frameTree:{frame:{...frame}}};
      if (method==='Page.createIsolatedWorld') return {executionContextId:1};
      if (method==='Runtime.evaluate'){
        assert.equal(params.contextId, 1);
        assert.equal(params.returnByValue, true);
        assert.match(params.expression, /checkVisibility/);
        assert.match(params.expression, /location\.href !== url/);
        assert.doesNotMatch(params.expression, /cookie|localStorage|\.click\(|\.goto\(/);
        if (options.navigate) frame.loaderId='new-loader';
        return {result:{value:options.value ?? '今日 42'}};
      }
      throw Error('Unexpected browser operation');
    }
  };
  const task = {
    spaceId:id,
    name,
    page(label){return label==='p1' && !options.missingPage;},
    tabs:async()=> options.duplicate ? [{page}, {page}] : [{page}],
    async finish(choice){finished.push(choice);}
  };
  const api = {
    async listTaskSpaces(){return spaces;},
    async createTaskSpace(requested){
      assert.equal(requested,name);
      spaces.push({...entry});
      return task;
    },
    async claimTaskSpace(requested){
      assert.equal(requested,id);
      calls.push('claim');
      return task;
    }
  };
  return {api,finished,calls};
}

test('verifies newly created space, retains every tab, and reuses exact persisted name', async()=>{
  const {api,finished} = fixture({spaces:[]});
  assert.equal(await run({name}, api),'BANZI_SPACE=7');
  assert.deepEqual(finished,[{keep:'all'}]);
  assert.equal(await run({name}, api),'BANZI_SPACE=7');
  assert.equal(await run({name,id}, api),'BANZI_SPACE=7');
  assert.equal(finished.length,1);
});
test('failed initial page check still hands back all tabs', async()=>{
  const {api,finished} = fixture({spaces:[],missingPage:true});
  await assert.rejects(run({name}, api));
  assert.deepEqual(finished,[{keep:'all'}]);
});
test('a wrong name, duplicate ID, duplicate name, or busy space cannot be claimed', async()=>{
  for (const spaces of [[{...entry,name:'other'}],[entry,{...entry,name:'other'}],
                         [entry,{...entry,id:10}],[{...entry,ownership:'agent'}]]) {
    const {api,calls} = fixture({spaces});
    await assert.rejects(run(request,api));
    assert.deepEqual(calls,[]);
  }
});
test('read-only page operation returns only the configured section and releases the space', async()=>{
  const {api,finished,calls} = fixture();
  const result = await run(request,api);
  assert.equal(result,'BANZI_PAGE='+Buffer.from('今日 42').toString('base64'));
  assert.deepEqual(calls,['claim','Page.getFrameTree','Page.createIsolatedWorld','Runtime.evaluate','Page.getFrameTree']);
  assert.deepEqual(finished,[{keep:'all'}]);
});
test('a reused cached ID cannot redirect a shared page read', async()=>{
  const {api,finished,calls} = fixture({spaces:[{...entry,id:0,name:'Other'},entry]});
  const result = await run({...request,id:0},api);
  assert.equal(result,'BANZI_PAGE='+Buffer.from('今日 42').toString('base64'));
  assert.equal(calls[0],'claim');
  assert.deepEqual(finished,[{keep:'all'}]);
});
test('a second ID change mid-read rejects the result and keeps every tab', async()=>{
  const {api,finished} = fixture();
  let count = 0;
  api.listTaskSpaces = async()=>[++count===1 ? entry : {...entry,id:9}];
  await assert.rejects(run({...request,id:0},api),/space mismatch/);
  assert.deepEqual(finished,[{keep:'all'}]);
});
test('duplicate tab, wrong address, redirect, absent or oversized result cannot leak page text', async()=>{
  for(const options of [{duplicate:true},{url:read.url+'?secret'},{navigate:true},{value:''},{value:'x'.repeat(16385)}]){
    const {api,finished} = fixture(options);
    await assert.rejects(run(request,api));
    assert.deepEqual(finished,[{keep:'all'}]);
  }
});
