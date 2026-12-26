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

const probe = async (...args) => (await import('../space_guard.mjs')).probe(...args);
const desktopName = 'Writer · B (1) · 0db00c';
const recover = async (...args) => (await import('../ego_recovery.mjs')).recover(...args);
function guard(options={}) {
  const rows = structuredClone(options.rows ?? [{id:0,name:''}]);
  const created = [], finished = [];
  const api = {
    listTaskSpaces: async()=>rows,
    async createTaskSpace(label) {
      created.push(label);
      if (options.fail) throw Error('private data');
      const newId = options.id ?? 8;
      rows.push({name:label,id:newId});
      options.change?.(rows);
      return {
        name:label, spaceId:newId,
        tabs:async()=>[{url:'chrome://newtab/',page:{url:async()=>'chrome://new-tab-page/'}}],
        finish:async choice=>{finished.push(choice); options.finish?.(rows);},
        ...options.handle
      };
    }
  };
  return {api,rows,created,finished};
}

test('restart and on-demand checks agree about bindings and creation in both formats', async()=>{
  for (const names of [[desktopName,'Other · a10c23'],[name,'Banzi · Other · 0123456789ab']]) {
    const {api,created,finished,rows} = guard();
    const before = await recover({names},api);
    assert.deepEqual(Object.keys(before).sort(),['fingerprint','states']);
    assert.deepEqual(before.states,['missing','missing']);
    assert.equal((await probe({name:names[0]},api)).fingerprint,before.fingerprint);
    const create = {names,index:0,expected:before.fingerprint};
    const after = await recover(create,api);
    assert.deepEqual(after.states,['present','missing']);
    assert.equal((await probe({name:names[0]},api)).fingerprint,after.fingerprint);
    await assert.rejects(recover(create,api));
    assert.deepEqual(created,[names[0]]);
    assert.deepEqual(finished,[{keep:'all'}]);
    assert.deepEqual(rows[0],{id:0,name:''});
  }
});

test('duplicate roster suffixes and similar names can never trigger batch creation',async()=>{
  for (const names of [[name,name],[name,name.replace('Helper','Other')],
    [desktopName,'Other · 0db00c'],['Writer · 0db00c','WRITER · fb1234']]) {
    const {api,created} = guard();
    const before = await recover({names},api);
    assert.deepEqual(before.states,['conflict','conflict']);
    await assert.rejects(recover({names,index:1,expected:before.fingerprint},api));
    assert.deepEqual(created,[]);
  }
});

test('one verified blank space in either naming scheme keeps the unnamed default', async()=>{
  for (const label of [name,desktopName,'Banzi · A/B & C · abcd12345678']) {
    const {api,rows,created,finished} = guard();
    const req = {name:label};
    const before = await probe(req,api);
    assert.deepEqual(before,{state:'missing',fingerprint:before.fingerprint,id:null});
    assert.match(before.fingerprint,/^[a-f0-9]{64}$/);
    assert.deepEqual(created,[]);
    const action = {...req,expected:before.fingerprint};
    const after = await probe(action,api);
    assert.deepEqual(after,{state:'present',fingerprint:after.fingerprint,id:8});
    assert.notEqual(after.fingerprint,before.fingerprint);
    assert.deepEqual(rows,[{id:0,name:''},{id:8,name:label}]);
    assert.deepEqual(await probe(req,api),after);
    await assert.rejects(probe(action,api));
    await assert.rejects(probe({...req,expected:after.fingerprint},api));
    assert.deepEqual(created,[label]);
    assert.deepEqual(finished,[{keep:'all'}]);
  }
});

test('live zero ID and a reused ID are resolved by full name without claiming', async()=>{
  const {api,rows,created} = guard({rows:[{name,id:0},{name:'Other',id:7}]});
  const before = await probe({name},api);
  assert.equal(before.id,0);
  rows[0].ownership = 'agent';
  rows.reverse();
  assert.deepEqual(await probe({name},api),before);
  rows[1].id = 3;
  assert.equal((await probe({name},api)).id,3);
  assert.deepEqual(created,[]);
});

test('unrelated full member names may share prefixes but ambiguous labels block recovery', async()=>{
  for (const other of ['Banzi · Helper Two · 123456abcdef','Banzi · Home · 123456abcdef',
    'Help · 010101']) {
    const {api} = guard({rows:[{id:0,name:other}]});
    assert.equal((await probe({name},api)).state,'missing');
  }
  for (const labels of [[name,name],['Banzi · Helper · 123456abcdef'],['Helper · 000000'],
    ['Banzi · Another · ABCDEF987654'],['HＥlper'],['Banzi · Help'],['Helper Old'],
    ['abcdef987654'],['Banzi · Helper · a1'],['H\u200belper']]) {
    const {api,created} = guard({rows:labels.map((label,id)=>({id,name:label}))});
    const before = await probe({name},api);
    assert.equal(before.state,'conflict');
    assert.equal(before.id,null);
    await assert.rejects(probe({name,expected:before.fingerprint},api));
    assert.deepEqual(created,[]);
  }
});

test('invalid inventory or binding and an outdated snapshot never create a space', async()=>{
  for (const rows of [[],[null],[{id:1,name:''}],[{id:0,name:' '}],[{id:-1,name}],
    [{id:'1',name}],[{id:1.5,name}],[{id:0,name:''},{id:0,name}]]) {
    const {api,created} = guard({rows});
    await assert.rejects(probe({name},api));
    assert.deepEqual(created,[]);
  }
  const {api,rows,created} = guard();
  const {fingerprint:expected} = await probe({name},api);
  for (const label of [null,'','X','Y · 000000000000','Y\n · abc123',' · 012345']) {
    await assert.rejects(probe({name:label,expected},api));
  }
  for (const value of [null,'',undefined,'bad',false]) {
    await assert.rejects(probe({name,expected:value},api));
  }
  rows[0].name = 'Unrelated';
  await assert.rejects(probe({name,expected},api));
  rows.push({name,id:42});
  await assert.rejects(probe({name,expected},api));
  assert.deepEqual(created,[]);
});

test('unverified creation, unexpected pages and inventory drift are never retried', async()=>{
  for (const options of [
    {fail:true}, {handle:{spaceId:0}}, {handle:{name:'Other'}},
    {change:rows=>rows.pop()}, {change:rows=>rows[0].name='Changed'},
    {change:rows=>rows.push({id:99,name:'Extra'})}, {finish:rows=>rows[0].id=17},
    {handle:{tabs:async()=>[]}}, {handle:{tabs:async()=>[{}]}},
    {handle:{tabs:async()=>[{url:'about:blank'},{url:'about:blank'}]}},
    {handle:{tabs:async()=>[{url:'https://example.invalid/'}]}},
    {handle:{tabs:async()=>[{url:'about:blank',page:{url:async()=>'https://example.invalid/'}}]}}
  ]) {
    const {api,created,finished} = guard(options);
    const {fingerprint:expected} = await probe({name},api);
    await assert.rejects(probe({name,expected},api),/^Error: unverified$/);
    assert.deepEqual(created,[name]);
    assert.deepEqual(finished,options.fail ? [] : [{keep:'all'}]);
  }
});

test('new ID zero and a page-only handle are verified after refresh and release', async()=>{
  const {api,finished} = guard({rows:[{id:7,name:'Other'}],id:0,
    handle:{spaceId:undefined,tabs:undefined,page:key=>key==='p1' && {url:async()=>'about:blank'}}});
  const {fingerprint:expected} = await probe({name},api);
  assert.equal((await probe({name,expected},api)).id,0);
  assert.deepEqual(finished,[{keep:'all'}]);
});

test('guard CLI emits one redacted receipt through a synthetic browser', ()=>{
  const {spawnSync} = require('node:child_process');
  const moduleURL = require('node:url').pathToFileURL(require.resolve('../space_guard.mjs')).href;
  for (const fail of [true,false]) {
    const code = [
      'globalThis.banziSpaceCheck='+JSON.stringify({name})+';',
      'globalThis.listTaskSpaces=async()=>{if('+fail+')throw Error("private data");'+
        'return [{id:0,name:"Other"}]};',
      'await import('+JSON.stringify(moduleURL)+');'
    ].join('\n');
    const p = spawnSync(process.execPath,['--input-type=module'],{input:code,encoding:'utf8'});
    assert.equal(p.status,0);
    assert.equal(p.stderr,'');
    assert.match(p.stdout,/^BANZI_CHECK=\{[^\r\n]+\}\r?\n$/);
    assert.doesNotMatch(p.stdout,/Helper|Other|private data/u);
    const receipt = JSON.parse(p.stdout.slice('BANZI_CHECK='.length));
    if (fail) assert.deepEqual(receipt,{error:'unverified'});
    else assert.equal(receipt.state,'missing');
  }
});
