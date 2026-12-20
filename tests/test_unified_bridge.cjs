'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const name = 'Helper · a1b2c3';
const entry = {name, id: 7, ownership: 'user'};
const run = async (...args) => (await import('../ego.mjs')).run(...args);

test('desktop spaces follow the unique full binding, never allow a community read', async () => {
  let spaces = [entry];
  const api = {listTaskSpaces: async () => spaces};
  const check = {name, id: 7, desktop: true};
  assert.equal(await run(check, api), 'BANZI_SPACE=7');
  await assert.rejects(run({...check, desktop: false}, api), /invalid space name/);
  await assert.rejects(run({...check, read: {}}, api), /desktop read unavailable/);
  await assert.rejects(run({...check, id: undefined}, api), /name conflict/);
  assert.equal(await run({...check, id: 8}, api), 'BANZI_SPACE=7');
  spaces = [{...entry, name:'Other · ffffff'}, {...entry, id:0}];
  assert.equal(await run(check, api), 'BANZI_SPACE=0');
  assert.equal(await run({...check,id:0}, api), 'BANZI_SPACE=0');
  spaces = [{...entry, name:'Other · a1b2c3'}, {...entry, name:'Helper · ffffff',id:0}];
  await assert.rejects(run(check, api), /space mismatch/);
  for (const id of [-1, '7', false, 0.5, 2 ** 53]) {
    spaces = [{...entry, id}];
    await assert.rejects(run(check, api), /space mismatch/);
    spaces = [entry];
    await assert.rejects(run({...check,id}, api), /space mismatch/);
  }
  for (const dup of [{...entry, name:'Other'}, {...entry, id: 9}]) {
    spaces = [entry, dup];
    await assert.rejects(run(check, api), /space mismatch/);
  }
});

test('management claims live ID 0 and never inspects tabs when the binding changed during claim', async () => {
  const source = fs.readFileSync(path.join(__dirname,'..', 'manager.mjs'), 'utf8');
  const runManager = vm.compileFunction('return (async()=>{' + source + '})()', ['info','listTaskSpaces','claimTaskSpace']);
  const info = [name,0,'test',1234];
  const returned = [];
  const claims = [];
  const api = async id => {
    claims.push(id);
    return {spaceId:0,name:'Other · ffffff',finish:async opts=>returned.push(opts)};
  };
  const actual = {...entry,id:0};
  await assert.rejects(runManager(info, async()=>[actual,entry], api),/not available/);
  await assert.rejects(runManager(info, async()=>[actual], api),/wrong space/);
  assert.deepEqual(claims,[0]);
  assert.deepEqual(returned,[{keep:'all'}]);
});

test('new desktop space is checked before and after returning every tab', async () => {
  for (const returnedId of [7, 8]) {
    const spaces = [], finished = [];
    const api = {
      listTaskSpaces: async () => spaces,
      async createTaskSpace(requested) {
        assert.equal(requested, name);
        spaces.push(entry);
        return {
          name, spaceId:returnedId, page: label => label === 'p1',
          async finish(opts) { finished.push(opts); }
        };
      }
    };
    const task = run({name, desktop:true}, api);
    if (returnedId === 7) assert.equal(await task, 'BANZI_SPACE=7');
    else await assert.rejects(task, /unable to verify/);
    assert.deepEqual(finished, [{keep:'all'}]);
  }
});

test('both registration modes keep create-only and SDK expiry', async () => {
  const source = fs.readFileSync(path.join(__dirname,'..', 'register.cjs'), 'utf8');
  const load = vm.compileFunction(source + '\nreturn register;', ['module','process']);
  for (const [desktop, expected] of [['0', 'banzi'], ['1', 'studio-dm']]) {
    const register = load({}, {env:{BANZI_DESKTOP:desktop}});
    const events = [];
    await register({name:'Helper'}, x => events.push(x), {
      render: async () => 'data:image/png;base64,AA==',
      registerApp: async options => {
        assert.equal(options.source, expected);
        assert.equal(options.createOnly, true);
        options.onQRCodeReady({url:'https://open.feishu.cn/mock', expireIn:3600});
        return {};
      }
    });
    assert.equal(events[0].seconds, 3600);
    assert.ok(events[0].expiresAt > Date.now() + 3500000);
  }
});
