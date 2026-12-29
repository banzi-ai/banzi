'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');

const name = 'Banzi · Helper · abcdef987654';
const id = 7;
const entry = {id, name, ownership:'user'};
const run = async (...args) => (await import('../ego.mjs')).run(...args);

function fixture(options={}) {
  let spaces = options.spaces || [entry];
  const finished = [];
  const task = {
    spaceId:id,
    name,
    page(label){return label==='p1' && !options.missingPage;},
    async finish(choice){finished.push(choice);}
  };
  const api = {
    async listTaskSpaces(){return spaces;},
    async createTaskSpace(requested){
      assert.equal(requested,name);
      spaces.push({...entry});
      return task;
    },
  };
  return {api,finished};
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
test('a wrong name, duplicate ID or duplicate name fails verification', async()=>{
  for (const spaces of [[{...entry,name:'other'}],[entry,{...entry,name:'other'}],
                         [entry,{...entry,id:10}]]) {
    const {api} = fixture({spaces});
    await assert.rejects(run({name,id},api), /space mismatch/);
  }
});
test('an old ID never selects another space or requires a tab', async()=>{
  const {api,finished} = fixture({spaces:[{...entry,id:0,name:'Other'},entry]});
  assert.equal(await run({name,id:0},api),'BANZI_SPACE=7');
  assert.deepEqual(finished,[]);
});
test('legacy read requests cannot claim a space, read a tab or create a space', async()=>{
  for (const request of [{name,id,read:{}},{name,read:{}},{name,id,url:'https://example.org'}]) {
    await assert.rejects(run(request,{}), /invalid space request/);
  }
});
test('an occupied space can be verified by name without claiming it', async()=>{
  const api = {listTaskSpaces: async()=>[{...entry,ownership:'agent'}]};
  assert.equal(await run({name,id},api),'BANZI_SPACE=7');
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

const closeHelp = async (...args) => (await import('../space_guard.mjs')).closeHelpSpace(...args);
const helpName = 'Banzi · Help-0123456789abcdef · 001122334455';
const helpRequest = {name:helpName,id:9};
function cleanupFixture(opts={}) {
  const target = {name:helpName,id:opts.id ?? 9,ownership:'user'};
  const spaces = [{...entry},target], claims = [], finished = [];
  const task = {
    name:target.name,spaceId:target.id,ownership:'agent',
    async tabs(){
      opts.change?.(spaces,target,task);
      return opts.tabs ?? [{openedBy:'agent'},{openedBy:'agent'}];
    },
    async finish(options){
      finished.push(options);
      if(opts.lost) throw Error('secret URL');
      if(Array.isArray(options.keep) && !opts.stays) spaces.splice(spaces.indexOf(target),1);
      else target.ownership='user';
    }
  };
  const api = {
    listTaskSpaces:async()=>structuredClone(spaces),
    async claimTaskSpace(value){
      claims.push(value);
      target.ownership='agent';
      return task;
    }
  };
  return {target,spaces,claims,finished,task,api};
}

test('help cleanup closes only one temporary space and rechecks disappearance, including ID zero', async()=>{
  for(const id of [0,9]){
    const {spaces,api,claims,finished}=cleanupFixture({id});
    const other = {...helpRequest,id:12,name:helpName.replace('abcdef','abcdee').replace('55','56')};
    spaces.push(other);
    assert.deepEqual(await closeHelp({name:helpName,id},api),{state:'closed'});
    assert.deepEqual(await closeHelp({name:helpName,id},api),{state:'absent'});
    assert.deepEqual(spaces,[entry,other]);
    assert.deepEqual(claims,[id]);
    assert.deepEqual(finished,[{keep:[]}]);
  }
});

test('help cleanup refuses fixed spaces, conflicting names, malformed inventories and changed IDs',async()=>{
  for(const request of [null,{name,id},{name:desktopName,id}, {...helpRequest,force:true},
    {...helpRequest,name:helpName.toLowerCase()}, {...helpRequest,name:helpName+' '},
    ...['9',-1,0.5,null,2**53].map(id=>({name:helpName,id}))]){
    const {api,claims} = cleanupFixture();
    assert.deepEqual(await closeHelp(request,api),{state:'unverified'});
    assert.deepEqual(claims,[]);
  }
  for(const change of [
    (rows,t)=>rows.push({...t,id:12}),(rows,t)=>rows.push({...t,name:'Other'}),
    (rows,t)=>rows.push({...t,id:12,name:helpName.toLowerCase()}),
    (rows,t)=>{t.id=12},(rows,t)=>{t.name='Fixed'},
    (rows,t)=>{t.id=12;rows.push({...helpRequest,name:'Fixed'})},rows=>rows.splice(0)
  ]){
    const {spaces,target,api,claims}=cleanupFixture();
    change(spaces,target);
    assert.deepEqual(await closeHelp(helpRequest,api),{state:'unverified'});
    assert.deepEqual(claims,[]);
  }
});

test('help cleanup stops on an existing owner, a handoff or identity drift during a claim',async()=>{
  for(const ownership of ['agent','agentDelegatedToUser','user_control',undefined]){
    const f=cleanupFixture();
    f.target.ownership=ownership;
    assert.deepEqual(await closeHelp(helpRequest,f.api),{state:'busy'});
    assert.deepEqual(f.claims,[]);
  }
  for(const change of [
    (_,t)=>{t.ownership='agentDelegatedToUser'},(_,t,task)=>{task.ownership='user'}
  ]){
    const f=cleanupFixture({change});
    assert.deepEqual(await closeHelp(helpRequest,f.api),{state:'busy'});
    assert.deepEqual(f.finished,[]);
  }
  for(const change of [
    (_,t)=>{t.name='Moved'}, (_,t)=>{t.id=99}, (_,t,task)=>{task.spaceId=99}
  ]){
    const f=cleanupFixture({change});
    assert.deepEqual(await closeHelp(helpRequest,f.api),{state:'unverified'});
    assert.deepEqual(f.finished,[{keep:'all'}]);
  }
  const wrong=cleanupFixture();
  wrong.task.name='Different';
  wrong.task.tabs=()=>assert.fail('wrong page');
  assert.deepEqual(await closeHelp(helpRequest,wrong.api),{state:'unverified'});
  assert.deepEqual(wrong.finished,[{keep:'all'}]);
});

test('user or uncertain tabs remain intact, and a missing finish receipt never triggers a retry',async()=>{
  for(const tabs of [[],[{}],[{openedBy:'agent'},{openedBy:'unknown'}],[{openedBy:'user'}],
    [{openedBy:'agent',page:{openedBy:'unknown'}}]]){
    const f=cleanupFixture({tabs});
    assert.deepEqual(await closeHelp(helpRequest,f.api),{state:'retained'});
    assert.deepEqual(f.finished,[{keep:'all'}]);
    assert.equal(f.spaces.length,2);
  }
  for(const opts of [{lost:true},{stays:true}]){
    const f=cleanupFixture(opts);
    assert.deepEqual(await closeHelp(helpRequest,f.api),{state:opts.lost?'unverified':'retained'});
    assert.deepEqual(f.finished,[{keep:[]}]);
    assert.deepEqual(f.claims,[9]);
  }
});

test('help cleanup emits a single redacted CLI marker, with no operation on mixed requests',()=>{
  const {spawnSync}=require('node:child_process');
  const uri=require('node:url').pathToFileURL(require.resolve('../space_guard.mjs')).href;
  for(const mixed of [false,true]){
    const input=[
      'globalThis.banziHelpClose='+JSON.stringify(helpRequest)+';',
      mixed?'globalThis.banziSpaceCheck={};':'',
      'globalThis.listTaskSpaces=async()=>[{id:0,name:""}];',
      'await import('+JSON.stringify(uri)+');'
    ].join('\n');
    const p=spawnSync(process.execPath,['--input-type=module'],{input,encoding:'utf8'});
    assert.equal(p.status,0);
    assert.equal(p.stderr,'');
    assert.equal(p.stdout.trim(),'BANZI_HELP_CLOSE='+JSON.stringify({state:mixed?'unverified':'absent'}));
  }
});
