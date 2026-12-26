'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');

const guest = import('../guest_browser.mjs');
const origin = 'https://portal.example.org';
const url = origin + '/start';
const name = 'Banzi · Sample · 123456789abc';
const policy = {sites:[url], business:[url], rules:{[origin]:{}}};

test('report paths accept only registered numeric filters, without edit access', async () => {
  const {permitted, controls}=await guest;
  const page=origin+'/summary', rules={[origin]:{reportPaths:{'/summary':['refid']}}};
  const ok=(url)=>permitted(url,[page],[],rules);
  assert.ok(ok(page));
  assert.ok(ok(page+'?refid=1234567890123456789'));
  for (const suffix of ['/edit','?refid=-2','?refid=1&refid=2','?q=1','#edit','?redirect=1']) {
    assert.equal(ok(page+suffix),false);
  }
  assert.equal(permitted(page,[page],[page],rules),false);
  assert.deepEqual(controls({url:page,controls:[{name:'Delete'},{name:'Save'},{name:'Publish'},
    {name:'Details'}, {name:'Search',field:true}, {name:'Next',href:page+'?refid=2'}]},[page],[],rules),[]);
});

test('registered origins are exact, require rules and exclude account or payment controls', async () => {
  const { permitted, controls, landing } = await guest;
  const allowed = raw => permitted(raw,policy.sites,policy.business,policy.rules);
  assert.equal(allowed(url),true);
  assert.equal(permitted(url,[url],[url],{}),false);
  for (const bad of ['http://portal.example.org/', 'https://portal.example.org@outside.example.org/',
                     'https://portal.example.org.evil.example.org/', 'https://portal.example.org:45/',
                     origin + '/login', origin + '/payment', url+'?url=//outside.example.org',
                     url+'?token=sample', url+'%2fsecret']) {
    assert.equal(allowed(bad), false);
  }
  const view={url,controls:[{name:'Confirm'}, {name:'登录'}, {name:'Wallet'},
      {name:'Other',href:'https://outside.example.org/'}]};
  assert.deepEqual(controls(view,[url],[url],policy.rules), [{name:'Confirm'}]);
  assert.deepEqual(controls(view,[url],[],{}),[]);
  assert.equal(landing(origin+'/',{[origin]:{landing:'/start'}}),url);
});

const publicOrigin='https://articles.example.org';
const article=publicOrigin+'/条目/文档?category=技术&language=zh-CN';
const temporary={...policy,sites:[url,publicOrigin+'/'],browseOrigin:publicOrigin};

test('temporary access is for one exact public origin, not a registration', async () => {
  const {permitted}=await guest;
  const ok=(raw,grant=temporary)=>permitted(raw,grant.sites,grant.business,grant.rules,grant.browseOrigin);
  assert.ok(ok(article));
  assert.ok(ok(new URL(article).href));
  assert.ok(ok('https://Articles.Example.org/path'));
  assert.ok(ok(publicOrigin+'/search?term=hello%20world&filter_by=time&page=2#results'));
  assert.ok(ok(publicOrigin+'/post/1234567?author_id=7'));
  assert.ok(ok(publicOrigin+'/user/profile/abcdefabcdef'));
  assert.ok(ok(publicOrigin+'/search?q=API%20文档'));
  assert.equal(ok(article,{...temporary,sites:[url]}),false);
  assert.equal(ok(url,{...temporary,browseOrigin:origin}),false);
  assert.equal(ok(article,{...temporary,rules:{[publicOrigin]:{}}}),false);
  for(const forbidden of [url, 'https://articles.example.org.other.org/', 'http://articles.example.org/',
    'https://user:pass@articles.example.org/',publicOrigin+':443/',publicOrigin+':1234/']) {
    assert.equal(ok(forbidden),false);
  }
  for(const host of ['localhost','private.local','app.lan','192.168.1.1','[::1]','0177.0.0.1']) {
    const hostOrigin='https://'+host;
    assert.equal(ok(hostOrigin+'/',{...temporary,browseOrigin:hostOrigin,sites:[hostOrigin]}),false);
  }
  for(const suffix of ['/oauth/start','/登录','/publish','/upload','/delete','/admin','/购买',
    '/%64ownload','/x%2fsecret','/x%5csecret','/export.csv','/file.zip?view=1',
    '/?token=abc','/?api_key=abc','/?pass%77ord=abc','/?action=edit','/?q=javascript%3Aexample',
    '/?redirect=https://other.example.org','/?continue=//other.example.org','/#access_token=abc',
    '/#code=abc','/#/results?%61uth=abc']) {
    assert.equal(ok(publicOrigin+suffix),false,suffix);
  }
});

// Use only synthetic tabs, including a pre-existing user page and a standby
// tab that a public task must leave untouched.
function publicFixture(work) {
  const calls=[], tabs=[
    {label:'user',openedBy:'user',targetId:'user',url:article},
    {label:'spare',openedBy:'agent',targetId:'spare',url:'about:blank#banzi-web'}
  ];
  const task={
    async tabs(){return tabs;},
    async newPage(){
      const n=tabs.length;
      const tab={label:'p'+n,openedBy:'agent',targetId:'id'+n,url:'about:blank',stamp:n};
      const page={label:tab.label,targetId:tab.targetId,openedBy:'agent',
        async url(){return tab.url;},
        async cdp(method,{urls}){calls.push([method,urls]);},
        async goto(path){
          calls.push(['goto',path]);
          tab.url=task.redirect||new URL(path).href;
          tab.stamp++;
        },
        async waitForFunction(){calls.push(['wait']);},
        async evaluate(fn,args){
          if(!args) return tab.stamp;
          if(args.direction){calls.push(['scroll',args.direction]);return true;}
          calls.push(['read',tab.url]);
          return {url:task.race||tab.url,stamp:tab.stamp,text:'Article test@example.org',more:false,
            controls:[
              {name:'Next',action:'click',href:task.link||publicOrigin+'/next'},
              {name:'Submit',action:'click'},
              {name:'Upload',action:'upload',href:publicOrigin+'/files'},
              {name:'Edit',action:'click',href:publicOrigin+'/edit'},
              {name:'Outside',action:'click',href:url},
              {name:'Other',action:'click',href:'https://other.example.org/'},
              {name:'Query',action:'fill',field:true},
            ]};
        }
      };
      tab.page=page;
      tabs.push(tab);
      return page;
    }
  };
  const state={};
  const perform=(args,grant=temporary)=>work(task,{...grant,tab:state.tab,args},state);
  return {task,calls,tabs,state,perform};
}

test('public pages use fresh scoped tabs and navigate only by verified href', async () => {
  const {work}=await guest;
  const {task,calls,tabs,state,perform}=publicFixture(work);
  const initial=await perform({action:'open',url:article});
  assert.equal(tabs.length,3);
  assert.equal(state.tab.browseOrigin,publicOrigin);
  assert.equal(state.tab.label,'p2');
  assert.doesNotMatch(initial.text,/test@example/);
  assert.deepEqual(initial.controls,[['@1','click','Next']]);
  assert.deepEqual((await perform({action:'read'})).controls,initial.controls);
  await perform({action:'scroll',direction:'down'});
  for(const action of ['fill','upload','press','hover','select','back']){
    assert.equal((await perform({action,ref:'@1'})).unavailable,true);
  }
  task.link=publicOrigin+'/changed';
  assert.equal((await perform({action:'click',ref:'@1'})).unavailable,true);
  task.link=null;
  await perform({action:'click',ref:'@1'});
  assert.equal(tabs.length,3);
  assert.deepEqual(calls.filter(([k])=>k==='goto'||k==='scroll'),
    [['goto',article],['scroll','down'],['goto',publicOrigin+'/next']]);
  assert.equal((await perform({action:'read'},policy)).unavailable,true);
  await perform({action:'open',url},policy);
  assert.equal(tabs.length,4);
  assert.equal(state.tab.browseOrigin,undefined);
  assert.equal((await perform({action:'read'})).unavailable,true);
  await perform({action:'open',url:article});
  assert.equal(tabs.length,5);
  assert.equal(tabs[2].url,publicOrigin+'/next');
  assert.equal(tabs[3].url,url);
});

test('public tab proof must survive every access', async () => {
  const {work}=await guest;
  for(const changed of [{openedBy:'user'},{targetId:'replacement'},{stamp:101},
                         {url:publicOrigin+'/other'},{url:'https://other.example.org/'}]){
    const {tabs,calls,perform}=publicFixture(work);
    await perform({action:'open',url:article});
    Object.assign(tabs[2],changed);
    calls.length=0;
    assert.equal((await perform({action:'read'})).unavailable,true);
    assert.equal((await perform({action:'scroll',direction:'up'})).unavailable,true);
    assert.deepEqual(calls,[]);
  }
});

test('public navigation stops before reading outside pages and drops raced results', async () => {
  const {work}=await guest;
  for(const jump of [url,'https://192.168.1.1/','http://articles.example.org/',publicOrigin+'/signin']){
    const {task,calls,perform,state}=publicFixture(work);
    task.redirect=jump;
    const result=await perform({action:'open',url:article});
    assert.equal(result.unavailable,true);
    assert.equal(state.tab,null);
    assert.equal(calls.some(([k])=>k==='read'||k==='wait'),false);
    assert.equal(calls[0][0],'Network.setBlockedURLs');
    assert.ok(calls[0][1].includes('*://127.*/*'));
    assert.deepEqual(calls.at(-1),['Network.setBlockedURLs',[]]);
  }
  const {task,perform}=publicFixture(work);
  task.race='https://outside.example.org/';
  const raced=await perform({action:'open',url:article});
  assert.equal(raced.unavailable,true);
  assert.equal(raced.text,undefined);
});

test('public navigation rejects changed tabs and releases temporary filters on failure', async () => {
  const {work}=await guest;
  const {task,perform,calls,tabs}=publicFixture(work);
  const open=()=>perform({action:'open',url:article});
  const create=task.newPage;
  task.newPage=async()=>({...tabs[0],openedBy:'agent'});
  assert.equal((await open()).unavailable,true);
  assert.deepEqual(calls,[]);
  task.newPage=async()=>{
    const page=await create();
    page.goto=async()=>{throw Error('navigation failed');};
    return page;
  };
  await assert.rejects(open,/navigation failed/);
  assert.deepEqual(calls.at(-1),['Network.setBlockedURLs',[]]);
});

test('native controls exclude private, duplicate, unavailable and embedded buttons', async () => {
  const {nativeButtons} = await guest;
  const snap = [
    'button "Open" [ref=1]', 'button "Open" [ref=2]', 'button "New" [ref=3]',
    'button "Settings" [ref=4]', 'button "Disabled" [ref=5 disabled]',
    'iframe "test" [ref=6]', '    button "Frame" [ref=7]', 'button "Next" [ref=8]'
  ].join('\n');
  const view={url,controls:[{name:'Next'}]};
  assert.deepEqual(nativeButtons(snap,view,[url]),[{name:'New',action:'click',native:true,css:'@3'}]);
  assert.deepEqual(nativeButtons(snap,view,[]),[]);
});

function sample() {
  const calls=[];
  const details = {url, stamp:10, controls:[
    {name:'Next', action:'click', css:'#next'},
    {name:'Upload file', action:'upload', css:'input'},
    {name:'Caption', action:'fill', field:true, css:'textarea'},
  ], text:'Content test@example.org', more:false};
  const page = {
    label:'work',openedBy:'agent',targetId:'target',
    async url() {return details.url;},
    async goto(path) {calls.push(['goto',path]);},
    async waitForFunction(){},
    async evaluate(fn, args) {return args ? {...details} : details.stamp;},
    async click(ref){calls.push(['click',ref]);},
    async fill(ref,text){calls.push(['fill',ref,text]);},
    async setInputFiles(ref,files){calls.push(['upload',ref,files]);}
  };
  const tab = {label:page.label, targetId:page.targetId, openedBy:'agent', url, page};
  const task = {
    async tabs(){return [tab];},
    async newPage(){return page;}
  };
  return {calls,details,page,tab,task};
}

test('report pages remain read-only alongside an editable site and allow explicit navigation', async () => {
  const {work}=await guest;
  const {task,tab,page,details,calls}=sample();
  const report='https://reports.example.org', summary=report+'/summary';
  const mixed={...policy,sites:[url,summary],rules:{...policy.rules,[report]:{reportPaths:{'/summary':['refid']}}}};
  const state={};
  const perform = args => work(task,{...mixed,tab:state.tab,args},state);
  page.goto=async path=>{calls.push(['goto',path]); tab.url=details.url=path;};
  const evaluate=page.evaluate;
  page.evaluate=async (fn,args)=>{
    if (typeof args==='string') calls.push(['scroll',args]);
    if (String(fn).includes('history.back')) calls.push(['back']);
    return evaluate(fn,args);
  };
  assert.ok((await perform({action:'open',url})).controls.length);
  const oldRefs=state.tab.refs;
  assert.deepEqual((await perform({action:'open',url:summary})).controls,[]);
  for (const action of ['click','fill','upload','select','press','hover','back']) {
    state.tab.refs=oldRefs;
    const args=action==='back'?{action}:{action,ref:'@1',text:'Example'};
    assert.equal((await perform(args)).unavailable,true);
  }
  assert.deepEqual((await perform({action:'read'})).controls,[]);
  assert.deepEqual((await perform({action:'scroll',direction:'down'})).controls,[]);
  assert.deepEqual((await perform({action:'open',url:summary+'?refid=2'})).controls,[]);
  assert.ok((await perform({action:'open',url})).controls.length);
  await perform({action:'click',ref:'@1'});
  assert.deepEqual(calls,[['goto',url],['goto',summary],['scroll','down'],
    ['goto',summary+'?refid=2'],['goto',url],['click','#next']]);
});

test('actions use only current controls on the guest’s verified work tab', async () => {
  const {work} = await guest;
  const {task,calls,details} = sample();
  const state={};
  const perform = args => work(task,{...policy,tab:state.tab,args},state);
  assert.equal((await perform({action:'click',ref:'@1'})).unavailable,true);
  const result=await perform({action:'open',url});
  assert.doesNotMatch(result.text,/test@example.org/);
  assert.deepEqual(result.controls.map(c=>c.slice(0,2)),[['@1','click'],['@2','upload'],['@3','fill']]);
  await perform({action:'click',ref:'@1'});
  await perform({action:'upload',ref:'@2',files:['example.png']});
  await perform({action:'fill',ref:'@3',text:'Example'});
  details.controls[0].name='Different';
  assert.equal((await perform({action:'click',ref:'@1'})).unavailable,true);
  assert.equal((await perform({action:'press',ref:'@123',text:'Enter'})).unavailable,true);
  assert.deepEqual(calls,[['goto',url],['click','#next'],['upload','input',['example.png']],['fill','textarea','Example']]);
  await perform({action:'finish'});
  assert.equal(state.tab,null);
});

test('do not interact with a changed target, private tab or redirected page', async () => {
  const {work} = await guest;
  for (const change of [{openedBy:'user'},{targetId:'swapped'},{url:'https://other.example.org/'}]){
    const {task,calls,tab} = sample();
    const state={};
    await work(task,{...policy,args:{action:'open',url}},state);
    Object.assign(tab,change);
    const result=await work(task,{...policy,tab:state.tab,args:{action:'click',ref:'@1'}},state);
    assert.equal(result.unavailable,true);
    assert.deepEqual(calls,[['goto',url]]);
  }
});

test('renumbered space resolves by full name and releases only that agent-owned space', async t => {
  const {run} = await guest;
  const {task} = sample();
  const req={...policy,id:9,name,args:{action:'open',url}};
  const mine={id:0,name,ownership:'user'};
  const other={id:9,name:'Other',ownership:'user'};
  let spaces=[other];
  const calls=[];
  Object.assign(task,{spaceId:0,name,async finish(choice){calls.push(choice);}});
  const api={
    async listTaskSpaces(){return spaces;},
    async claimTaskSpace(id){calls.push(['claim',id]);return task;},
    async useTaskSpace(id){calls.push(['use',id]);return task;}
  };
  Object.assign(globalThis,api);
  t.after(()=>{for(const k of Object.keys(api))delete globalThis[k];});
  const missing={};
  await run(req,missing);
  assert.equal(missing.missingSpace,true);
  spaces.push(mine,{...mine,id:2});
  const conflict={};
  await run(req,conflict);
  assert.equal(conflict.missingSpace,undefined);
  assert.deepEqual(calls,[]);
  spaces=[mine,other];
  const out={};
  await run(req,out);
  assert.equal(out.claimedId,0);
  mine.ownership='agent';
  await run({...req,id:0,release:true},out);
  assert.equal(out.finished,true);
  assert.deepEqual(calls,[['claim',0],['use',0],{keep:'all'}]);
});

test('generic chart rules expose only labelled aggregates from a matching document', async () => {
  const {dailyRows,chartRows}=await guest;
  const chart={
    page:'/summary',resource:'/totals',ok:'ok',data:'series',groups:['week'],columns:['units','returns'],
    required:['valid'],timestamp:'time',value:'quantity',offset:0,limit:3,metrics:[['Net',0,1]]
  };
  const record=(time,quantity)=>({valid:true,time,quantity});
  const result={ok:true,series:{week:{
    units:[record(1704067200,20),record(1704153600,5),record(1704153600,5)],
    returns:[record(1704067200,3),record(1704153600,2)],
  }}};
  assert.deepEqual(dailyRows(result,chart),['2024-01-01 Net 17']);
  const page = {events:async()=>[{method:'Network.responseReceived',params:{
    frameId:'main',loaderId:'old',response:{status:200,url:origin+'/totals'}
  }}],cdp:async()=>{throw Error('must not read stale response');}};
  const frame={url:origin+'/summary',id:'main',loaderId:'new'};
  assert.deepEqual(await chartRows(page,frame,origin,chart),[]);
});
