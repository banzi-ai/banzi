'use strict';

// Small DOM double for the UI protocol, without opening a browser or reaching a server.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const crypto = require('node:crypto').webcrypto;
const path = require('node:path');
const source = name => fs.readFileSync(path.join(__dirname,'..',name),'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));

class Node {
  constructor(tag) {
    this.tag=tag; this.attrs={}; this.children=[]; this.textContent='';
    this.className=''; this.hidden=false; this.disabled=false; this.value='';
    this.classList={add:className=>this.className+=' '+className,toggle:()=>{}};
  }
  append(...nodes){this.children.push(...nodes)}
  prepend(...nodes){this.children.unshift(...nodes)}
  replaceChildren(...nodes){this.children=nodes}
  setAttribute(name,value){this.attrs[name]=value}
  getAttribute(name){return this.attrs[name]}
  removeAttribute(name){delete this.attrs[name];if(name==='title')delete this.title}
  add(o){if(!this.children.length)this.value=o.value;this.append(o)}
  focus(){}
  showModal(){this.open=true}
  close(){this.open=false}
  addEventListener(){}
  querySelector(selector){return this.all().find(x=>x.className.split(' ').includes(selector.slice(1)))}
  all(){return [this,...this.children.flatMap(x=>x.all())]}
  button(text){return this.all().find(x=>x.tag==='button' && x.textContent===text)}
  async click(){assert.ok(!this.disabled);await this.onclick({currentTarget:this});await flush()}
}
const defaultAvatars=[
  {no:'01',name:'工帽老黄牛',nameEn:'Old Ox',file:'avatars/01.png',kind:'牛'},
  {no:'07',name:'珊瑚',nameEn:'Coral',file:'avatars/07.png',kind:'马'}
];
// Interleave the two types to catch any assumptions about catalog numbering.
const catalog=Array.from({length:64},(_,i)=>{
  const no=String(i+1).padStart(2,'0');
  return {no,kind:i%2?'马':'牛',name:'头像'+no,nameEn:'Portrait '+no,file:'avatars/'+no+'.png'}
});
async function fixture({demo=false,bound=true,guests=false,links={},language='zh',history,historyPage,conversations,summary,qr,skills={},skillHints={},avatars=defaultAvatars,models={local:['medium']},memory=new Map(),version,members,autoUpdate}={}) {
  const markup=source('index.html');
  const nodes={'nav':new Node('nav'),'output':new Node('output'),'.verify h2':new Node('h2'),'.verify p':new Node('p')};
  for(const [,id] of markup.matchAll(/\bid="([^"]+)"/g))nodes['#'+id]=new Node('div');
  for(const key of ['牛马会话','我的牛马','工作摘要']){
    const button=new Node('button');button.textContent=key;button.setAttribute('data-key','');nodes.nav.append(button)
  }
  const calls=[],events={},timers=new Map();
  let signedIn=false;
  const document={
    documentElement:{},createElement:tag=>new Node(tag),addEventListener:(name,fn)=>events[name]=fn,
    querySelector:selector=>nodes[selector],
    querySelectorAll:selector=>Object.values(nodes).flatMap(x=>x.all()).filter(x=>selector.slice(1,-1) in x.attrs)
  };
  const first={
    id:'deputy',name:'保存',role:'editor',duty:'Draft',kind:'牛',avatar:'01',business:[],permissions:'',
    management:['banzi-team-operations','banzi-skill-management'],
    model:'local',effort:'medium',feishu:{state:bound?'已连接':'未绑定',bound}
  };
  const rows=[first];
  const fetch=async (url,{body,headers,signal})=>{
    if(url==='/upload'){
      calls.push([url,{name:decodeURIComponent(headers['X-Name']),mid:headers['X-Member']}]);
      return {ok:true,json:async()=>({file:'demo/'+body.name})}
    }
    const args=JSON.parse(body);
    calls.push([url,args]);
    const role=signedIn?'owner':null;
    const result=(()=>{
      switch(url){
        case '/api/check':return {role,demo,links,language,version:typeof version==='function'?version():version};
        case '/api/login':signedIn=true;return {token:'fake-token'};
        case '/api/members':return {role,demo,links,rows,guests,skills,skillHints,models,avatars,...members?.()};
        case '/api/conversations':return typeof conversations==='function'?conversations(args,signal):{items:conversations||[{key:'',mine:true,name:'班长',state:''}]};
        case '/api/history':return historyPage?historyPage(args,signal):{items:history?history(args):[{mine:true,text:'保存',state:'排队',files:[]}]};
        case '/api/auto-update':return autoUpdate(args);
        case '/api/summary':return summary?summary(args):{users:[{name:'班长',key:'owner'}],items:[{date:'2026-01-01',kind:'任务',member:'deputy',text:'保存'}]};
        case '/api/bind':first.feishu=qr;return {};
        case '/api/disconnect':first.feishu={state:'未绑定',bound:false};return {};
        case '/api/post':return {status:'排队'};
        case '/api/hire':rows.push({...first,...args,business:args.skills||[],id:'new-agent'});return {mid:'new-agent'};
        case '/api/edit':Object.assign(rows.find(row=>row.id===args.mid),args);return {};
        default:throw Error('Unexpected call '+url);
      }
    })();
    return {ok:true,json:async()=>structuredClone(await result)};
  };
  const c=vm.createContext({
    navigator:{language:'zh-CN'},document,crypto,fetch,URL,AbortController,sessionStorage:{},
    setTimeout(fn,ms){timers.set(fn,ms);return fn},clearTimeout(fn){timers.delete(fn)},
    localStorage:{getItem:k=>memory.get(k),setItem:(k,v)=>memory.set(k,v)}
  });
  vm.runInContext(source('i18n.js'),c);
  vm.runInContext(source('ui.js'),c);
  await flush();
  const tick=async delay=>{
    const matching=[...timers].filter(([fn,ms])=>ms===delay);
    assert.ok(matching.length,'No timer for '+delay);
    for(const [fn] of matching){timers.delete(fn);await fn();await flush()}
  };
  return {nodes,calls,memory,c,events,rows,tick};
}

test('static headings have translations and template data remains literal',async()=>{
  const {c}=await fixture();
  const labels=[...source('index.html').matchAll(/data-key>([^<>]+)</g)].map(x=>x[1]);
  assert.ok(labels.includes('让每个打工人都能赶上这波 AI 红利。'));
  for(const [,key] of source('ui.js').matchAll(/msg\('([^']+)'/g))labels.push(key);
  for(const label of labels)assert.ok(vm.runInContext('Object.hasOwn(enText,'+JSON.stringify(label)+')',c),label);
  assert.equal(vm.runInContext("msg('给{0}发消息…','{1}$&')()",c),'给{1}$&发消息…');
});

test('only an owner with a valid update setting sees the switch, including after a background refresh',async()=>{
  let setting;
  const {nodes:n,tick,calls}=await fixture({
    members:()=>({autoUpdate:setting}),
    autoUpdate:({enabled})=>({autoUpdate:setting={enabled,locked:false}})
  });
  await n['#sign'].click();
  const actor=n['#actor'],dialog=n['#dialog'],draft=n['#work'].all().find(x=>x.tag==='textarea');
  draft.value='still here';
  assert.equal(actor.querySelector('.settings'),undefined);
  setting={enabled:true,locked:false};
  await tick(15000);
  const settings=actor.querySelector('.settings');
  await n['#language'].click();
  assert.equal(actor.querySelector('.settings'),settings);
  assert.equal(actor.textContent,'');
  assert.deepEqual(settings.children.map(x=>x.textContent),['Owner','Settings']);
  await n['#language'].click();
  await actor.querySelector('.settings').click();
  const toggle=dialog.all().find(x=>x.attrs.role==='switch');
  assert.ok(toggle.checked&&!toggle.disabled);
  await n['#language'].click();
  assert.ok(dialog.all().includes(toggle)&&dialog.all().some(x=>x.textContent==='Automatic updates'));
  await n['#language'].click();
  toggle.checked=false;await toggle.onchange();
  assert.deepEqual(calls.at(-1),['/api/auto-update',{enabled:false}]);
  assert.ok(!toggle.checked&&!toggle.disabled);
  await dialog.button('关闭').click();
  await actor.querySelector('.settings').click();
  assert.equal(dialog.all().find(x=>x.attrs.role==='switch').checked,false);
  assert.equal(n['#work'].all().find(x=>x.tag==='textarea'),draft);
  assert.equal(draft.value,'still here');
  for(const options of [{desktop:true,autoUpdate:undefined},{demo:true},{role:'management'},{autoUpdate:{enabled:true}}]){
    const f=await fixture({members:()=>({autoUpdate:setting,...options})});
    await f.nodes['#sign'].click();
    assert.equal(f.nodes['#actor'].querySelector('.settings'),undefined)
  }
});

test('a desktop owner can control updates only when supported by that installation',async()=>{
  const {nodes:n,calls}=await fixture({
    version:'0.2.0-alpha.24',
    members:()=>({desktop:true,autoUpdate:{enabled:true,locked:false}}),
    autoUpdate:({enabled})=>({autoUpdate:{enabled,locked:false}})
  });
  await n['#sign'].click();
  await n['#actor'].querySelector('.settings').click();
  const dialog=n['#dialog'],toggle=dialog.all().find(x=>x.attrs.role==='switch');
  assert.ok(dialog.all().some(x=>x.textContent==='当前运行版本 v0.2.0-alpha.24'));
  assert.ok(dialog.all().some(x=>x.textContent.includes('空闲时先备份')));
  assert.ok(!dialog.all().some(x=>x.textContent.includes('GitHub')));
  toggle.checked=false;await toggle.onchange();
  assert.deepEqual(calls.at(-1),['/api/auto-update',{enabled:false}]);
  assert.equal(n.output.textContent,'')
});

test('a locked switch is read-only, failed changes revert, and English labels explain the impact',async()=>{
  const {nodes:n,calls,tick}=await fixture({
    language:'en',members:()=>({autoUpdate:{enabled:false,locked:true}})
  });
  await n['#sign'].click();await n['#actor'].querySelector('.settings').click();
  const dialog=n['#dialog'],toggle=dialog.all().find(x=>x.attrs.role==='switch');
  assert.ok(toggle.disabled&&!toggle.checked);
  assert.ok(dialog.all().some(x=>!x.hidden&&x.textContent.includes('BANZI_AUTO_UPDATE=0')));
  assert.ok(dialog.all().some(x=>x.textContent.includes('every 6 hours')));
  await toggle.onchange();await tick(15000);
  assert.equal(calls.filter(([url])=>url==='/api/auto-update').length,0);
  const f=await fixture({members:()=>({autoUpdate:{enabled:false,locked:false}}),autoUpdate:()=>{throw Error('try again')}});
  await f.nodes['#sign'].click();await f.nodes['#actor'].querySelector('.settings').click();
  const control=f.nodes['#dialog'].all().find(x=>x.attrs.role==='switch');
  control.checked=true;await control.onchange();
  assert.ok(!control.checked&&!control.disabled);
  assert.ok(f.nodes['#dialog'].all().some(x=>x.textContent==='try again'))
});

test('legacy install and rollback receipts are ignored during login and polling',async()=>{
  const key='banzi.community.update',memory=new Map([[key,'installed:old']]);
  const update={state:'installed',version:'0.2.0-alpha.23',id:'first'};
  const {nodes:n,tick,calls}=await fixture({memory,members:()=>({update})});
  await n['#sign'].click();
  const checks=()=>calls.filter(([url])=>url==='/api/check').length,initial=checks();
  assert.equal(n.output.textContent,'');
  update.state='rollback';update.version='0.2.0-alpha.22';
  await tick(15000);
  assert.equal(n.output.textContent,'');
  assert.equal(memory.get(key),'installed:old');
  assert.equal(checks(),initial);
  assert.ok(!n['#dialog'].open);
});

test('settings display the running version on demand after a silent update or rollback',async()=>{
  let version='0.2.0-alpha.22';
  const {nodes:n}=await fixture({version:()=>version,members:()=>({autoUpdate:{enabled:true,locked:false}})});
  await n['#sign'].click();
  const open=n['#actor'].querySelector('.settings'),dialog=n['#dialog'];
  version='0.2.0-alpha.24';
  await open.click();
  assert.ok(dialog.all().some(x=>x.textContent==='当前运行版本 v0.2.0-alpha.24'));
  const toggle=dialog.all().find(x=>x.attrs.role==='switch');
  await n['#language'].click();
  assert.ok(dialog.all().includes(toggle)&&toggle.checked);
  assert.ok(dialog.all().some(x=>x.textContent==='Running version v0.2.0-alpha.24'));
  await dialog.button('Close').click();
  version='0.2.0-alpha.23';
  await open.click();
  assert.ok(dialog.all().some(x=>x.textContent==='Running version v0.2.0-alpha.23'));
  assert.equal(n.output.textContent,'')
});

test('polling resumes silently after a restart without replacing the chat or its draft',async()=>{
  let update,offline=false;
  const online=()=>{if(offline)throw new TypeError('network offline')};
  const history=[];
  const {nodes:n,tick,c,events}=await fixture({
    version:'0.2.0-alpha.22',
    members:()=>{online();return {update}},
    history:()=>{online();return history}
  });
  await n['#sign'].click();
  const work=n['#work'],area=work.all().find(x=>x.tag==='textarea');
  area.value='draft before restart';
  offline=true;
  await tick(15000);
  await tick(2800);
  assert.equal(n.output.textContent,'');
  offline=false;
  update={state:'installed',version:'0.2.0-alpha.23',id:'upgrade'};
  c.document.hidden=true;
  await tick(15000);
  assert.equal(n.output.textContent,'');
  c.document.hidden=false;
  history.push({mine:false,text:'After restart',files:[]});
  events.visibilitychange();await flush();
  assert.equal(n.output.textContent,'');
  assert.ok(work.all().some(x=>x.textContent==='After restart'));
  assert.equal(work.all().find(x=>x.tag==='textarea'),area);
  assert.equal(area.value,'draft before restart');
  await tick(15000);
  assert.equal(n.output.textContent,'');
});

test('a failed or unavailable version check leaves the settings and draft intact without a toast',async()=>{
  let offline=false;
  const {nodes:n}=await fixture({
    version:()=>{if(offline)throw Error('unavailable')},
    members:()=>({autoUpdate:{enabled:false,locked:false}})
  });
  await n['#sign'].click();
  const area=n['#work'].all().find(x=>x.tag==='textarea');
  area.value='unfinished';
  for(offline of [false,true]){
    await n['#actor'].querySelector('.settings').click();
    assert.ok(n['#dialog'].all().some(x=>x.attrs.role==='switch'&&!x.disabled&&!x.checked));
    assert.ok(!n['#dialog'].all().some(x=>x.textContent.includes('当前运行版本')));
    await n['#dialog'].button('关闭').click();
    assert.equal(n.output.textContent,'');
    assert.equal(n['#work'].all().find(x=>x.tag==='textarea'),area);
    assert.equal(area.value,'unfinished')
  }
});

test('language preference preserves drafts, server data and summary filters',async()=>{
  const {nodes:n,memory}=await fixture();
  await n['#sign'].click();
  const original=n['#work'].all().find(x=>x.tag==='textarea');
  original.value='draft 保留';
  assert.equal(n['#links'].hidden,true);
  await n['#language'].click();
  assert.equal(memory.get('banzi.community.language'),'en');
  assert.equal(n.nav.children[0].textContent,'Chats');
  assert.equal(original.placeholder,'Message 保存…');
  assert.equal(original.value,'draft 保留');
  assert.ok(n['#work'].all().some(x=>x.textContent==='Queued'));
  assert.ok(n['#work'].all().some(x=>x.textContent==='保存'));
  await n.nav.children[2].click();
  const filter=n['#work'].all().find(x=>x.attrs['aria-label']==='Type');
  filter.value='任务';
  assert.equal(filter.children[1].textContent,'Task');
  await n['#language'].click();
  assert.equal(filter.value,'任务');
  assert.equal(filter.children[1].textContent,'任务');
});

test('demo signs in with hidden code, disables external actions, creates a member',async()=>{
  const {nodes:n,calls}=await fixture({demo:true,language:'en'});
  assert.equal(n['#code'].hidden,true);
  assert.equal(n['#demo'].hidden,false);
  assert.equal(n['#sign'].textContent,'Explore demo');
  await n['#sign'].click();
  assert.match(calls.find(x=>x[0]==='/api/login')[1].digits,/^\d{6}$/);
  assert.equal(n['#work'].button('＋').disabled,true);
  await n['#people'].button('Hire an agent').click();
  assert.equal(n['#dialog'].children[0].textContent,'Hire an agent');
  const inputs=n['#dialog'].all().filter(x=>['input','textarea'].includes(x.tag));
  inputs.forEach((input,i)=>input.value=['Star','Writer','Review drafts'][i]);
  await n['#dialog'].button('Confirm hire').click();
  const payload=calls.find(x=>x[0]==='/api/hire')[1];
  assert.deepEqual(payload,{name:'Star',role:'Writer',duty:'Review drafts',model:'local',effort:'medium',kind:'牛',avatar:'01'});
  assert.equal(n['#work'].button('Import skill').disabled,true);
  assert.ok(!n['#work'].button('Disconnect'));
});

test('Community opens the official supporter page only on user action',async()=>{
  const sponsor='https://afdian.com/a/banziai';
  const {nodes:n,calls}=await fixture({links:{sponsor}});
  for(const label of ['支持班子 · 爱发电','Support Banzi on Afdian']){
    await n['#links'].click();
    const links=n['#dialog'].all().filter(x=>x.tag==='a');
    assert.equal(links.length,1);
    const [a]=links;
    assert.equal(a.textContent,label);
    assert.equal(a.href,sponsor);
    assert.equal(a.target,'_blank');
    assert.equal(a.rel,'noopener noreferrer');
    n['#dialog'].close();
    await n['#language'].click();
  }
  assert.ok(calls.every(([path])=>path.startsWith('/api/')));
});

test('an unlinked owner signs in locally, reads history, hires and chats without Feishu',async()=>{
  const {nodes:n,calls}=await fixture({bound:false,links:{sponsor:'https://example.test/a',feedback:'javascript:void(0)'}});
  await n['#links'].click();
  const anchors=n['#dialog'].all().filter(x=>x.tag==='a');
  assert.equal(anchors.length,1);assert.equal(anchors[0].rel,'noopener noreferrer');
  n['#dialog'].close();
  assert.equal(n['#code'].hidden,false);
  assert.ok(!calls.some(([url])=>url==='/api/members'));
  await n['#sign'].click();
  assert.match(calls.find(([url])=>url==='/api/login')[1].digits,/^\d{6}$/);
  const work=n['#work'];
  assert.equal(work.querySelector('.composer').hidden,false);
  assert.ok(calls.some(([url,x])=>url==='/api/history'&&x.mid==='deputy'));
  assert.ok(!n['#people'].querySelector('.needs-link'));
  await n['#people'].button('招聘牛马').click();
  const form=n['#dialog'];
  form.all().filter(x=>x.tag==='input'||x.tag==='textarea').forEach((x,i)=>x.value=['小禾','编辑','核对日报'][i]);
  await form.button('确认招聘').click();
  assert.equal(calls.filter(([url])=>url==='/api/hire').length,1);
  assert.ok(work.button('绑定飞书应用'));
  assert.ok(!work.querySelector('.sharing-note'));
  assert.ok(work.all().some(x=>x.textContent==='飞书（可选）'));
  assert.ok(work.all().some(x=>x.textContent.startsWith('网页可直接使用')));
  await work.button('开始对话').click();
  assert.equal(work.querySelector('.composer').hidden,false);
  work.all().find(x=>x.tag==='textarea').value='整理昨天的日报';
  await work.button('发送  ↑').click();
  assert.equal(calls.find(([url])=>url==='/api/post')[1].mid,'new-agent');
  assert.ok(!calls.some(([url])=>url==='/api/bind'));
});

test('optional Feishu settings disclose guest access only while enabled, and offer named avatars',async()=>{
  const {nodes:n}=await fixture({bound:false,guests:true});
  await n['#sign'].click();
  await n.nav.children[1].click();
  const work=n['#work'],notice=work.querySelector('.sharing-note');
  assert.equal(notice.hidden,false);
  assert.match(notice.textContent,/班长可查看/);
  await n['#language'].click();
  assert.match(notice.textContent,/owner can read/);
  assert.ok(work.all().some(x=>x.textContent==='Feishu (optional)'));
  assert.ok(work.all().some(x=>x.textContent.startsWith('You can use the web app now.')));
  assert.ok(work.button('Open chat'));
  assert.ok(work.button('Connect Feishu'));
  await work.all().find(x=>x.attrs['aria-label']==='Choose avatar').click();
  assert.ok(n['#dialog'].all().some(x=>x.textContent==='Old Ox'));
});

test('profile picker filters the catalog by kind, highlights the current choice and saves only on request',async()=>{
  const {nodes:n,calls}=await fixture({avatars:catalog});
  await n['#sign'].click();
  await n.nav.children[1].click();
  const pick=n['#work'].querySelector('.profile-avatar'),gallery=n['#dialog'];
  assert.equal(pick.querySelector('.portrait').title,'头像01');
  await n['#language'].click();
  assert.equal(pick.querySelector('.portrait').title,'Portrait 01');
  await pick.click();
  const options=()=>gallery.querySelector('.avatars').children;
  const selected=()=>options().filter(b=>b.attrs['aria-pressed']==='true');
  assert.deepEqual(options().map(b=>b.title),catalog.filter(a=>a.kind==='牛').map(a=>a.nameEn));
  assert.deepEqual(selected(),[options()[0]]);
  await options().at(-1).click();
  assert.equal(gallery.open,false);
  assert.equal(pick.querySelector('.portrait').src,'/avatars/63.png');
  assert.ok(!calls.some(([url])=>url==='/api/edit'));
  await pick.click();
  assert.deepEqual(selected(),[options().at(-1)]);
  assert.equal(selected()[0].autofocus,true);
  await gallery.button('Close').click();
  await n['#work'].button('Save changes').click();
  assert.deepEqual(calls.find(([url])=>url==='/api/edit')[1],{mid:'deputy',avatar:'63'});
});

test('profile type previews unused matching avatars and saves only the selected pair',async()=>{
  const {nodes:n,calls,rows}=await fixture({avatars:catalog});
  rows.push({...rows[0],id:'worker',name:'Alex',avatar:'03',duty:'  Draft  ',model:'retired',effort:'unavailable'},
            {...rows[0],id:'other',name:'Robin',kind:'马',avatar:'02'});
  await n['#sign'].click();
  await n.nav.children[1].click();
  await n['#people'].children[1].click();
  const work=n['#work'],kind=work.querySelector('.profile-kind'),pick=work.querySelector('.profile-avatar');
  const image=()=>pick.querySelector('.portrait').src;
  const switchTo=value=>{kind.value=value;kind.onchange()};
  assert.equal(kind.value,'牛');
  assert.deepEqual(kind.children.map(o=>o.textContent),['牛 · 稳定执行','马 · 主动策划']);
  switchTo('马');
  assert.equal(image(),'/avatars/04.png');
  await n['#language'].click();
  assert.deepEqual(kind.children.map(o=>o.textContent),['Ox · Execution','Horse · Planning']);
  assert.ok(work.all().some(x=>x.textContent==='Agent type'));
  assert.ok(work.all().some(x=>x.textContent==='Horse · editor'));
  await pick.click();
  const choices=n['#dialog'].querySelector('.avatars').children;
  assert.deepEqual(choices.map(b=>b.title),catalog.filter(a=>a.kind==='马').map(a=>a.nameEn));
  await choices.at(-1).click();
  assert.equal(image(),'/avatars/64.png');
  switchTo('牛');
  assert.equal(image(),'/avatars/03.png');
  switchTo('马');
  assert.equal(image(),'/avatars/64.png');
  assert.ok(!calls.some(([url])=>url==='/api/edit'));
  await work.button('Save changes').click();
  assert.deepEqual(calls.filter(([url])=>url==='/api/edit'),[
    ['/api/edit',{mid:'worker',kind:'马',avatar:'64'}]
  ]);
  assert.equal(work.querySelector('.profile-kind').value,'马');
  assert.equal(work.querySelector('.portrait').src,'/avatars/64.png');
  assert.equal(rows[1].model,'retired');
  assert.ok(!calls.some(([url])=>['/api/hire','/api/bind','/api/post'].includes(url)));
});

test('reverting a type restores the original avatar and does not submit a stale draft',async()=>{
  const {nodes:n,rows,calls}=await fixture({avatars:catalog});
  rows.push({...rows[0],id:'worker',name:'Alex',kind:'马',avatar:'42'});
  await n['#sign'].click();
  await n.nav.children[1].click();
  await n['#people'].children[1].click();
  const work=n['#work'],kind=work.querySelector('.profile-kind');
  kind.value='牛';kind.onchange();
  assert.equal(work.querySelector('.portrait').src,'/avatars/03.png');
  kind.value='马';kind.onchange();
  assert.equal(work.querySelector('.portrait').src,'/avatars/42.png');
  await work.button('保存修改').click();
  assert.ok(!calls.some(([url])=>url==='/api/edit'));
});

test('the existing management editor can switch type without gaining owner actions',async()=>{
  const {nodes:n,calls}=await fixture({members:()=>({role:'management',desktop:true})});
  await n['#sign'].click();
  await n.nav.children[1].click();
  const work=n['#work'],kind=work.querySelector('.profile-kind');
  assert.equal(n['#people'].button('招聘牛马'),undefined);
  assert.equal(work.button('开始对话'),undefined);
  kind.value='马';kind.onchange();
  await work.button('保存修改').click();
  assert.deepEqual(calls.filter(([url])=>url==='/api/edit'),[
    ['/api/edit',{mid:'deputy',kind:'马',avatar:'07'}]
  ]);
});

test('a missing avatar category keeps the valid type and does not save a mismatch',async()=>{
  const {nodes:n,calls}=await fixture({avatars:catalog.filter(a=>a.kind==='牛')});
  await n['#sign'].click();
  await n.nav.children[1].click();
  const work=n['#work'],kind=work.querySelector('.profile-kind');
  kind.value='马';kind.onchange();
  assert.equal(kind.value,'牛');
  assert.equal(work.querySelector('.portrait').src,'/avatars/01.png');
  assert.equal(n.output.textContent,'头像或类型不可用');
  await work.button('保存修改').click();
  assert.ok(!calls.some(([url])=>url==='/api/edit'));
});

test('new agent keeps its draft and its own selection for each kind across a full gallery',async()=>{
  const {nodes:n,calls}=await fixture({avatars:catalog});
  await n['#sign'].click();
  await n['#people'].button('招聘牛马').click();
  const form=n['#dialog'],preview=form.querySelector('.avatar-preview');
  assert.equal(form.children[0].textContent,'招聘牛马');
  const fields=form.all().filter(x=>x.tag==='input'||x.tag==='textarea');
  fields.forEach((input,i)=>input.value=['小禾','编辑','核对日报\r\n\t整理素材'][i]);
  const kind=form.all().find(x=>x.tag==='select');
  const picker=form.all().find(x=>x.tag==='dialog');
  const options=()=>picker.querySelector('.avatars').children;
  assert.equal(preview.title,'头像03');
  await preview.click();
  assert.equal(options().length,32);
  assert.equal(options()[1].attrs['aria-pressed'],'true');
  await options().at(-1).click();
  assert.equal(picker.open,false);
  assert.equal(form.open,true);
  assert.equal(preview.title,'头像63');
  kind.value='马';kind.onchange();
  assert.equal(preview.title,'头像02');
  await preview.click();
  assert.deepEqual(options().map(b=>b.title),catalog.filter(a=>a.kind==='马').map(a=>a.name));
  await options().at(-1).click();
  kind.value='牛';kind.onchange();
  assert.equal(preview.title,'头像63');
  kind.value='马';kind.onchange();
  assert.equal(preview.title,'头像64');
  await form.button('确认招聘').click();
  assert.deepEqual(calls.find(([url])=>url==='/api/hire')[1],{
    name:'小禾',role:'编辑',duty:'核对日报 整理素材',kind:'马',avatar:'64',model:'local',effort:'medium'
  });
  assert.match(n.output.textContent,/绑定业务 Skill 和飞书/);
  const duty=n['#work'].all().find(x=>x.tag==='textarea');
  duty.value='整理日报\n核实来源';
  await n['#work'].button('保存修改').click();
  assert.deepEqual(calls.find(([url])=>url==='/api/edit')[1],{mid:'new-agent',duty:'整理日报 核实来源'});
});

test('recommendation opens the owner deputy chat with an editable unsent template and preserves prior drafts',async()=>{
  const {nodes:n,rows,calls}=await fixture();
  rows[0].name='老黄牛';
  rows.push({...rows[0],id:'other',name:'Other'});
  await n['#sign'].click();
  await n['#people'].children[1].click();
  const field=()=>n['#work'].querySelector('.composer').all().find(x=>x.tag==='textarea');
  field().value='private draft';field().oninput();
  async function ask(){
    await n['#people'].button('招聘牛马').click();
    const recommend=n['#dialog'].querySelector('.hire-deputy');
    assert.ok(recommend.all().some(x=>x.textContent==='找老黄牛招'));
    await recommend.click();
    assert.equal(n['#dialog'].open,false);
    assert.equal(calls.filter(([url])=>url==='/api/history').at(-1)[1].mid,'deputy');
  }
  await ask();
  assert.match(field().value,/【业务】.*招一位.*【具体工作】.*【成果】/);
  const text=field().value;
  await ask();
  assert.equal(field().value,text);
  field().value='unfinished';field().oninput();
  await ask();
  assert.equal(field().value,'unfinished');
  await n['#work'].button('插入招聘模板').click();
  assert.equal(field().value,'unfinished\n'+text);
  await n['#people'].children[1].click();
  assert.equal(field().value,'private draft');
  assert.ok(!calls.some(([url])=>url==='/api/hire'||url==='/api/post'));
});

test('direct hiring keeps selections through search and validation, sends only chosen skill names once',async()=>{
  const skills=Object.fromEntries(['brief','content-planning','design','example','operations','review','team-data'].map(k=>['local/'+k,k]));
  const {nodes:n,calls}=await fixture({skills});
  await n['#sign'].click();
  await n['#people'].button('招聘牛马').click();
  const form=n['#dialog'],search=form.querySelector('.skill-search');
  const rows=form.querySelector('.skill-options').children;
  const tick=name=>{
    const check=rows.find(x=>x.children[0].value===name).children[0];
    check.checked=!check.checked;check.onchange()
  };
  tick('brief');tick('design');tick('design');
  search.value='DATA';search.oninput();
  assert.deepEqual(rows.filter(x=>!x.hidden).map(x=>x.children[0].value),['team-data']);
  tick('team-data');
  assert.equal(form.querySelector('.skill-count').textContent,'已选 2 项');
  await form.button('确认招聘').click();
  assert.equal(calls.filter(([url])=>url==='/api/hire').length,0);
  form.all().filter(x=>(x.tag==='input'&&!x.type)||x.tag==='textarea').forEach((x,i)=>x.value=['Rae','Editor','Review notes'][i]);
  await form.button('确认招聘').click();
  assert.deepEqual(calls.filter(([url])=>url==='/api/hire').map(x=>x[1].skills),[['brief','team-data']]);
  assert.ok(!calls.some(([url])=>url==='/api/local'));
  assert.match(n.output.textContent,/已绑定 2 项/);
});

test('skill hover text is optional, literal and specific to the selected local or assigned copy',async()=>{
  const skills={'local/a':'a','local/b':'b','local/c':'c'};
  const skillHints={a:'原有标题\n现有说明 <b>文本</b>',b:'只有标题'};
  const {nodes:n,rows,tick}=await fixture({skills,skillHints});
  rows[0].business=['a'];rows[0].businessHints={a:'原有绑定'};
  await n['#sign'].click();
  await n['#people'].button('招聘牛马').click();
  const dialog=n['#dialog'],work=n['#work'];
  const [a,b,c]=dialog.querySelector('.skill-options').children;
  assert.equal(a.title,skillHints.a);
  assert.equal(a.children[0].attrs['aria-description'],skillHints.a);
  assert.equal(a.children[1].textContent,'a');
  assert.equal(b.title,skillHints.b);
  assert.equal(c.title,undefined);
  await dialog.button('取消').click();
  await n.nav.children[1].click();
  const bound=()=>work.querySelector('.bound-skills').children[0].children[0];
  assert.equal(bound().title,'原有绑定');
  rows[0].businessHints={};await tick(15000);
  assert.equal(bound().title,undefined);
  await work.button('绑定本地 Skill').click();
  const field=dialog.all().find(x=>x.tag==='select');
  assert.equal(field.value,'local/b');
  assert.equal(field.title,skillHints.b);
  assert.equal(field.children[0].title,skillHints.b);
  assert.equal(field.children[1].title,'');
  field.value='local/c';field.onchange();
  assert.equal(field.title,undefined);
});

test('a failed response never implies a successful hire or automatically resubmits',async()=>{
  for(const accepted of [false,true]){
    const {nodes:n,c,calls}=await fixture();
    await n['#sign'].click();
    await n['#people'].button('招聘牛马').click();
    const form=n['#dialog'],fetch=c.fetch;
    form.all().filter(x=>['input','textarea'].includes(x.tag)).forEach((x,i)=>x.value=['小禾','编辑','核对日报'][i]);
    let attempts=0;
    c.fetch=async(url,opts)=>{
      if(url==='/api/hire'){
        attempts++;
        if(!accepted)throw Error('名字已使用');
      }
      if(url==='/api/members')throw Error('offline');
      return fetch(url,opts);
    };
    await form.button('确认招聘').click();
    assert.equal(attempts,1);
    assert.equal(calls.filter(([url])=>url==='/api/hire').length,Number(accepted));
    assert.equal(form.open,!accepted);
    if(accepted)assert.match(n.output.textContent,/名片加载失败/);
    else assert.match(form.querySelector('.form-error').textContent,/避免重复招聘/);
  }
});

test('a historical member keeps its original portrait until a compatible one is chosen',async()=>{
  const {nodes:n,rows,calls}=await fixture({avatars:catalog});
  rows[0].avatar='02';
  await n['#sign'].click();
  await n.nav.children[1].click();
  const pick=n['#work'].querySelector('.profile-avatar');
  assert.equal(pick.querySelector('.portrait').src,'/avatars/02.png');
  await pick.click();
  const gallery=n['#dialog'];
  assert.ok(!gallery.querySelector('.avatars').children.some(b=>b.attrs['aria-pressed']==='true'));
  await gallery.button('关闭').click();
  await n['#work'].button('保存修改').click();
  assert.ok(!calls.some(([url])=>url==='/api/edit'));
  assert.equal(n['#work'].querySelector('.portrait').src,'/avatars/02.png');
  assert.equal(n.output.textContent,'名片已保存');
});

test('editing a role preserves unseen model settings and other unchanged fields',async()=>{
  for(const model of ['retired','local']){
    const {nodes:n,rows,calls}=await fixture();
    Object.assign(rows[0],{model,effort:'unsupported',duty:'  Draft  '});
    await n['#sign'].click();
    await n.nav.children[1].click();
    const fields=n['#work'].querySelector('.config').all();
    const [chosen,effort]=fields.filter(x=>x.tag==='select');
    assert.equal(chosen.value,model==='retired'?'':model);
    assert.equal(effort.value,'');
    fields.find(x=>x.value==='editor').value='reviewer';
    await n['#work'].button('保存修改').click();
    assert.deepEqual(calls.find(([url])=>url==='/api/edit')[1],{mid:'deputy',role:'reviewer'});
    assert.equal(rows[0].model,model);
    assert.equal(rows[0].effort,'unsupported');
    assert.equal(n.output.textContent,'名片已保存');
    assert.ok(n['#work'].all().some(x=>x.value==='reviewer'));
  }
});

test('replacing a retired model keeps an already compatible effort',async()=>{
  const {nodes:n,calls,rows}=await fixture();
  rows[0].model='retired';
  await n['#sign'].click();
  await n.nav.children[1].click();
  const [model,effort]=n['#work'].querySelector('.config').all().filter(x=>x.tag==='select');
  model.value='local';
  model.onchange();
  assert.equal(effort.value,'medium');
  await n['#work'].button('保存修改').click();
  assert.deepEqual(calls.find(([url])=>url==='/api/edit')[1],{mid:'deputy',model:'local'});
});

test('a model without an effort selector can be the first agent and hire another',async()=>{
  const {nodes:n,rows,calls}=await fixture({models:{custom:[''],local:['medium']}});
  Object.assign(rows[0],{model:'custom',effort:''});
  await n['#sign'].click();
  await n['#people'].button('招聘牛马').click();
  const dialog=n['#dialog'];
  const [,model,effort]=dialog.all().filter(x=>x.tag==='select');
  assert.equal(model.value,'custom');
  assert.equal(effort.children[0].textContent,'跟随模型默认设置');
  await n['#language'].click();
  assert.equal(effort.children[0].textContent,'Use model default');
  const inputs=dialog.all().filter(x=>['input','textarea'].includes(x.tag));
  inputs.forEach((input,i)=>input.value=['Star','Writer','Review drafts'][i]);
  await dialog.button('Confirm hire').click();
  const hired=calls.find(([url])=>url==='/api/hire')[1];
  assert.equal(hired.effort,'');
  assert.equal(hired.model,'custom');
  const work=n['#work'];
  const selects=()=>work.querySelector('.config').all().filter(x=>x.tag==='select');
  assert.equal(selects()[1].children[0].textContent,'Use model default');
  await work.button('Save changes').click();
  assert.ok(!calls.some(([url])=>url==='/api/edit'));
  const [next,level]=selects();
  next.value='local';
  next.onchange();
  assert.equal(level.value,'medium');
  await work.button('Save changes').click();
  assert.deepEqual(calls.find(([url])=>url==='/api/edit')[1],
    {mid:'new-agent',model:'local',effort:'medium'});
});

test('switching a normal or retired model to model default clears its old effort',async()=>{
  for(const previous of ['local','retired']){
    const {nodes:n,rows,calls}=await fixture({models:{local:['medium'],custom:['']}});
    rows[0].model=previous;
    await n['#sign'].click();
    await n.nav.children[1].click();
    const [model,effort]=n['#work'].querySelector('.config').all().filter(x=>x.tag==='select');
    model.value='custom';
    model.onchange();
    assert.equal(effort.value,'');
    assert.equal(effort.children[0].textContent,'跟随模型默认设置');
    await n['#work'].button('保存修改').click();
    assert.deepEqual(calls.find(([url])=>url==='/api/edit')[1],
      {mid:'deputy',model:'custom',effort:''});
  }
});

test('member edits submit only deliberate changes, including dependent effort changes',async()=>{
  const {nodes:n,calls}=await fixture({models:{local:['medium','high'],other:['low']}});
  await n['#sign'].click();
  await n.nav.children[1].click();
  const work=n['#work'];
  const fields=()=>work.querySelector('.config').all();
  const selects=()=>fields().filter(x=>x.tag==='select');
  const save=async()=>{await work.button('保存修改').click()};
  const changeModel=value=>{const [model]=selects();model.value=value;model.onchange()};
  changeModel('other');
  changeModel('local');
  fields().find(x=>x.tag==='input').value='新名';
  await save();
  selects()[1].value='high';
  await save();
  changeModel('other');
  await save();
  assert.deepEqual(calls.filter(([url])=>url==='/api/edit').map(([,args])=>args),[
    {mid:'deputy',name:'新名'},
    {mid:'deputy',effort:'high'},
    {mid:'deputy',model:'other',effort:'low'}
  ]);
});

test('large videos use a direct upload and cancelling the picker preserves the draft',async()=>{
  const {nodes:n,calls}=await fixture();
  await n['#sign'].click();
  const work=n['#work'],picker=work.all().find(x=>x.type==='file');
  const area=work.all().find(x=>x.tag==='textarea');
  area.value='Review';area.oninput();
  picker.files=[{name:'clip.mp4',type:'video/mp4',size:128*1024*1024}];
  await picker.onchange();
  picker.files=[];await picker.onchange();
  picker.files=null;await picker.onchange();
  assert.equal(calls.filter(([url])=>url==='/upload').length,1);
  assert.equal(area.value,'Review');
  await work.button('发送  ↑').click();
  assert.deepEqual(calls.find(([url])=>url==='/api/post')[1].files,['demo/clip.mp4']);
});

test('deputy example, automatic hires, skill list and owner drafts survive navigation',async()=>{
  const history=[];
  const {nodes:n,calls,rows,tick}=await fixture({history:()=>history});
  await n['#sign'].click();
  const people=n['#people'],work=n['#work'];
  const area=()=>work.all().find(x=>x.tag==='textarea');
  const original=area();
  await work.querySelector('.example').click();
  assert.equal(original.value,'我是做跨境电商的，帮我组建一个运营团队');
  assert.equal(calls.some(([url])=>url==='/api/post'),false);
  await work.button('发送  ↑').click();
  assert.equal(calls.find(([url])=>url==='/api/post')[1].mid,'deputy');
  original.value='unsent';
  original.oninput();
  history.push({mine:false,text:'Team created',files:[]});
  rows.push({...rows[0],id:'new-agent',name:'Star',business:['brief'],management:[],feishu:{bound:false,state:'未绑定'}});
  await tick(2800);
  assert.equal(people.children.length,3);
  assert.ok(!people.querySelector('.needs-link'));
  assert.equal(area(),original);
  assert.equal(area().value,'unsent');
  await people.children[1].click();
  assert.equal(work.querySelector('.composer').hidden,false);
  assert.equal(area().value,'');
  rows[1].feishu={bound:true,state:'已连接'};
  await tick(15000);
  assert.equal(work.querySelector('.composer').hidden,false);
  area().value='draft for Star';
  await people.children[0].click();
  assert.equal(area().value,'unsent');
  await n.nav.children[1].click();
  assert.ok(work.all().some(x=>x.textContent==='banzi-skill-management'));
  assert.equal(work.button('移除绑定'),undefined);
  rows[0].business=['brief'];
  await tick(15000);
  assert.ok(work.button('移除绑定'));
  await work.button('开始对话').click();
  await people.children[1].click();
  assert.equal(area().value,'draft for Star');
});

const messages=(count,start=0)=>Array.from({length:count},(_,i)=>({
  key:'key-'+(start+i),mine:false,text:'row '+(start+i),files:[]
}));
test('slow requests coalesce across focus and timers without blocking a new conversation',async()=>{
  const conversations=[{key:'',mine:true,name:'班长'},{key:'a',name:'Taylor'}];
  const pending=[];
  const {nodes:n,tick,events,calls}=await fixture({conversations,historyPage:x=>{
    if(!x.conversation)return new Promise(resolve=>pending.push(resolve));
    return pageOf(messages(16,60),x)
  }});
  await n['#sign'].click();
  const work=n['#work'],log=work.querySelector('.log');
  events.visibilitychange();events.visibilitychange();await tick(2800);await tick(2800);
  assert.equal(pending.length,1);
  pending.shift()({items:messages(3),next:'',revision:'slow'});await flush();
  assert.equal(bubbles(log)[0].textContent,'row 0');
  await tick(2800);events.visibilitychange();await tick(2800);
  assert.equal(pending.length,1);
  await work.button('Taylor').click();
  assert.equal(bubbles(log)[0].textContent,'row 60');
  await tick(2800);
  assert.equal(calls.filter(([path,x])=>path==='/api/history'&&x.conversation==='a').length,2);
  pending.shift()({items:messages(3,30),next:'',revision:'late'});await flush();
  assert.equal(bubbles(log)[0].textContent,'row 60')
});
const bubbles=log=>log.all().filter(node=>node.className.split(' ').includes('msg'));
function pageOf(rows,{pageSize,before,known}){
  const end=before?Number(before.slice(1)):rows.length;
  const first=Math.max(0,end-pageSize),revision='r'+rows.length;
  if(known===revision)return {unchanged:true,revision};
  return {items:rows.slice(first,end),next:first?'p'+first:'',revision}
}
test('an initial history request paints immediately, independently of the picker and retries',async()=>{
  let tries=0,finish,menuCalls=0;
  const f=await fixture({
    conversations:()=>{menuCalls++;return new Promise(()=>{})},
    historyPage:x=>{
      if(!tries++)return new Promise((_,reject)=>{finish=reject});
      return pageOf(messages(1),x)
    }
  });
  await f.nodes['#sign'].click();
  const log=f.nodes['#work'].querySelector('.log');
  assert.ok(log.all().some(e=>e.attrs.role==='status'&&e.textContent==='正在加载会话…'));
  f.events.visibilitychange();await f.tick(2800);
  assert.equal(tries,1);assert.equal(menuCalls,1);
  finish(Error('Test offline'));await flush();
  await log.button('重试').click();
  assert.equal(bubbles(log)[0].textContent,'row 0');
  f.c.document.hidden=true;
  await f.tick(2800);await f.tick(15000);
  assert.equal(tries,2);assert.equal(menuCalls,1)
});

test('a stalled first request times out with a localized retry instead of an empty pane',async()=>{
  let stalled=true;
  const {nodes:n,tick}=await fixture({language:'en',historyPage:(x,signal)=>{
    if(stalled)return new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(signal.reason)));
    return pageOf(messages(2),x)
  }});
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log');
  await tick(30000);
  assert.ok(log.all().some(e=>e.textContent==='Chat loading timed out.'));
  stalled=false;await log.button('Retry').click();
  assert.equal(bubbles(log).length,2)
});

test('returning to a chat reuses only that member’s latest page and verifies its revision',async()=>{
  const deferred=[];
  const {nodes:n,rows,calls,memory,c}=await fixture({
    historyPage:(x,signal)=>x.mid!=='deputy'||x.known
      ?new Promise(resolve=>deferred.push({signal,resolve})):pageOf(messages(60),x)
  });
  rows[0].ownerChatKey='first';
  rows.push({...rows[0],name:'Second',id:'second',ownerChatKey:'second'});
  await n['#sign'].click();
  const people=n['#people'],log=()=>n['#work'].querySelector('.log');
  await log().button('加载更早消息').click();
  assert.equal(bubbles(log()).length,56);
  await log().button('加载更早消息').click();
  assert.equal(bubbles(log()).length,60);
  await people.children[1].click();assert.equal(bubbles(log()).length,0);
  await people.children[0].click();
  assert.ok(deferred[0].signal.aborted);
  assert.equal(bubbles(log()).length,16);
  assert.equal(bubbles(log())[0].textContent,'row 44');
  assert.equal(calls.filter(([url])=>url==='/api/history').at(-1)[1].known,'r60');
  assert.ok(!JSON.stringify([...memory,...Object.entries(c.sessionStorage)]).includes('row '));
  deferred[0].resolve({items:messages(1,999),next:'',revision:'other'});await flush();
  assert.equal(bubbles(log()).at(-1).textContent,'row 59');
  deferred[1].resolve({items:messages(1,61),next:'',revision:'new'});await flush();
  assert.equal(bubbles(log()).at(-1).textContent,'row 61')
});

test('same-named guests never share cached history, and their attachments stay read-only',async()=>{
  const conversations=[{key:'',mine:true,name:'班长'},{key:'a',name:'Taylor'},{key:'b',name:'Taylor'}];
  const {nodes:n,rows}=await fixture({conversations,historyPage:x=>{
    if(x.known||x.conversation==='b')return new Promise(()=>{});
    return {items:[{text:x.conversation||'owner',key:'row',files:['file/demo.pdf']}],next:'',revision:'rev'}
  }});
  rows[0].ownerChatKey='mine';
  await n['#sign'].click();
  const work=n['#work'],log=work.querySelector('.log');
  await work.button('Taylor · 1').click();
  await work.button('Taylor · 2').click();
  assert.equal(bubbles(log).length,0);
  await work.button('Taylor · 1').click();
  assert.equal(bubbles(log)[0].textContent,'a');
  assert.ok(!log.button('↓ demo.pdf'));
  assert.ok(work.querySelector('.composer').hidden);
  await work.button('回到我的会话').click();
  assert.equal(bubbles(log)[0].textContent,'owner');
  assert.ok(log.button('↓ demo.pdf'))
});

test('a changed owner thread invalidates the feed even without visible roster changes',async()=>{
  let ownerChatKey='thread-1',resolve;
  const {nodes:n,rows,tick,calls}=await fixture({
    historyPage:x=>ownerChatKey==='thread-1'?pageOf(messages(3),x):new Promise(r=>resolve=r),
    conversations:()=>({items:[{key:'',name:'班长',mine:true,ownerChatKey}]})
  });
  rows[0].ownerChatKey=ownerChatKey;
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log');
  assert.equal(bubbles(log).length,3);
  rows[0].ownerChatKey=ownerChatKey='thread-2';
  await tick(15000);
  assert.equal(bubbles(log).length,0);
  const queries=calls.filter(([url])=>url==='/api/history');
  assert.equal(queries.length,2);
  assert.equal(queries.at(-1)[1].known,undefined);
  resolve({items:messages(1,45),revision:'fresh',next:''});await flush();
  assert.equal(bubbles(log)[0].textContent,'row 45')
});
test('history replaces a rebound owner thread even with the same revision and drops cached pages on denial',async()=>{
  let ownerChatKey='first';
  const {nodes:n,tick,rows,c}=await fixture({historyPage:()=>({
    items:messages(1,ownerChatKey==='first'?1:2),next:'',revision:'same',ownerChatKey
  })});
  rows[0].ownerChatKey=ownerChatKey;
  await n['#sign'].click();
  const log=()=>n['#work'].querySelector('.log');
  assert.equal(bubbles(log())[0].textContent,'row 1');
  rows[0].ownerChatKey=ownerChatKey='second';
  await tick(2800);
  assert.equal(bubbles(log())[0].textContent,'row 2');
  const fetch=c.fetch;
  let denied=true;
  c.fetch=(url,args)=>url!=='/api/history'?fetch(url,args):denied
    ?{ok:false,status:403,json:async()=>({error:'Denied'})}:new Promise(()=>{});
  await tick(2800);
  assert.equal(bubbles(log()).length,0);
  denied=false;
  await n['#people'].children[0].click();
  assert.equal(bubbles(log()).length,0)
});

test('the Feishu connection warning is literal text and clears on the next roster update',async()=>{
  const {nodes:n,rows,tick}=await fixture();
  rows[0].feishu.mediaWarning=' <b>media</b> ';
  await n['#sign'].click();
  await n.nav.children[1].click();
  const warning=n['#work'].all().find(x=>x.className==='form-error'&&x.attrs.role==='status');
  assert.equal(warning.hidden,false);
  assert.equal(warning.textContent,'<b>media</b>');
  assert.equal(warning.children.length,0);
  delete rows[0].feishu.mediaWarning;
  await tick(15000);
  assert.ok(warning.hidden);
  assert.equal(warning.textContent,'')
});

test('history pages keep scroll position, rendered messages and drafts while polling only the newest page',async()=>{
  const rows=messages(102);
  const {nodes:n,calls,tick,c}=await fixture({historyPage:x=>pageOf(rows,x)});
  let renders=0;
  c.renderAnswer=(node,text)=>{renders++;node.textContent=text};
  await n['#sign'].click();
  const work=n['#work'],log=work.querySelector('.log'),area=work.all().find(x=>x.tag==='textarea');
  const requests=()=>calls.filter(([url])=>url==='/api/history').map(([,x])=>x);
  Object.defineProperty(log,'scrollHeight',{get:()=>bubbles(log).length*50});
  log.clientHeight=240;log.scrollTop=0;
  area.value='draft';area.oninput();
  assert.equal(renders,16);
  assert.deepEqual(requests(),[{mid:'deputy',conversation:'',pageSize:16}]);
  assert.equal(bubbles(log)[0].textContent,'row 86');
  const first=bubbles(log)[0],tail=log.querySelector('.history-latest');
  let redraws=0;const replace=tail.replaceChildren.bind(tail);
  tail.replaceChildren=(...nodes)=>{redraws++;replace(...nodes)};
  await tick(2800);
  assert.equal(redraws,0);
  assert.equal(requests().at(-1).known,'r102');
  assert.equal(requests().at(-1).pageSize,16);
  log.onscroll();log.onscroll();await flush();
  assert.equal(requests().filter(x=>x.before).length,1);
  assert.deepEqual(requests().at(-1),{mid:'deputy',conversation:'',pageSize:40,before:'p86'});
  assert.equal(log.scrollTop,2000);
  assert.equal(bubbles(log)[40],first);
  const earliest=bubbles(log)[0];
  rows.push(...messages(1,102));
  rows[101].state='已连接';
  await tick(2800);
  assert.equal(log.scrollTop,2000);
  assert.equal(bubbles(log)[0],earliest);
  assert.equal(bubbles(log)[40],first);
  assert.equal(renders,58);
  assert.equal(bubbles(log).at(-2).children[0].textContent,'已连接');
  assert.equal(bubbles(log).at(-1).textContent,'row 102');
  await log.button('加载更早消息').click();
  assert.equal(requests().at(-1).before,'p46');
  await log.button('加载更早消息').click();
  assert.equal(requests().at(-1).before,'p6');
  assert.deepEqual(bubbles(log).map(x=>x.textContent),rows.map(x=>x.text));
  assert.ok(log.button('加载更早消息').hidden);
  assert.equal(work.all().find(x=>x.tag==='textarea'),area);
  assert.equal(area.value,'draft');
  await tick(2800);
  assert.equal(requests().at(-1).known,'r103');
  assert.equal(redraws,1)
});

test('a late earlier page cannot leak to a different chat, and guest attachments remain read-only',async()=>{
  const conversations=[{key:'',mine:true,name:'班长'},{key:'a',name:'Taylor'}];
  let resolve;
  const {nodes:n,calls}=await fixture({conversations,historyPage:x=>{
    if(!x.conversation&&x.before)return new Promise(r=>resolve=r);
    const page=pageOf(messages(42,x.conversation?100:0),x);
    if(x.before)page.items[0].files=['a/demo.txt'];
    return page
  }});
  await n['#sign'].click();
  const work=n['#work'],log=work.querySelector('.log'),area=work.all().find(x=>x.tag==='textarea');
  area.value='private draft';area.oninput();
  const loading=log.button('加载更早消息').click();
  await work.button('Taylor').click();
  assert.deepEqual(calls.filter(([url])=>url==='/api/history').at(-1)[1],{mid:'deputy',conversation:'a',pageSize:16});
  resolve({items:messages(2),next:'',revision:'old'});await loading;
  assert.equal(bubbles(log)[0].textContent,'row 126');
  assert.ok(work.querySelector('.composer').hidden);
  await log.button('加载更早消息').click();
  assert.equal(bubbles(log)[0].textContent,'row 100');
  assert.ok(log.all().some(x=>x.textContent==='附件 · demo.txt'));
  assert.equal(log.button('↓ demo.txt'),undefined);
  await work.button('回到我的会话').click();
  assert.equal(bubbles(log)[0].textContent,'row 26');
  assert.equal(area.value,'private draft');
  assert.ok(!work.querySelector('.composer').hidden)
});

test('a suspended page can fill a gap without duplicating messages or losing older pages',async()=>{
  const rows=messages(100);
  const {nodes:n,tick}=await fixture({historyPage:x=>pageOf(rows,x)});
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log');
  await log.button('加载更早消息').click();
  rows.push(...messages(53,100));await tick(2800);
  const gaps=log.all().filter(x=>x.className==='history-more'&&!x.hidden);
  assert.equal(gaps.length,2);
  await gaps[1].click();
  assert.ok(gaps[1].hidden);
  await gaps[0].click();
  await gaps[0].click();
  assert.deepEqual(bubbles(log).map(x=>x.textContent),rows.map(x=>x.text))
});

test('removing a pending row does not display the page boundary twice or lose the earlier cursor',async()=>{
  const rows=messages(104);
  const {nodes:n,tick}=await fixture({historyPage:x=>pageOf(rows,x)});
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log');
  await log.button('加载更早消息').click();
  rows.pop();await tick(2800);
  assert.deepEqual(bubbles(log).map(x=>x.textContent),rows.slice(48).map(x=>x.text));
  rows.push(...messages(2,104));await tick(2800);
  await log.button('加载更早消息').click();
  await log.button('加载更早消息').click();
  assert.deepEqual(bubbles(log).map(x=>x.textContent),rows.map(x=>x.text))
});

test('a rollback during an older-page request never inserts an unpaginated response',async()=>{
  const rows=messages(124);
  let rollback=false;
  const {nodes:n,tick}=await fixture({historyPage:x=>rollback?{items:rows}:pageOf(rows,x)});
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log');
  rollback=true;
  await log.button('加载更早消息').click();
  assert.equal(bubbles(log).length,16);
  await tick(2800);
  assert.equal(bubbles(log).length,16);
  await log.button('加载更早消息').click();
  assert.equal(bubbles(log).length,56)
});

test('legacy responses render only the newest 16 rows and page locally without losing repeated texts',async()=>{
  const rows=messages(3000).map(()=>({text:'same text',mine:false,files:[]}));
  const {nodes:n,calls,tick,c}=await fixture({history:()=>rows});
  let renders=0;
  c.renderAnswer=(node,text)=>{node.textContent=text;renders++};
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log');
  assert.equal(renders,16);
  await log.button('加载更早消息').click();
  assert.equal(calls.filter(([url])=>url==='/api/history').length,1);
  await tick(2800);
  assert.equal(renders,56);
  rows.push(...messages(1,3000));await tick(2800);
  assert.equal(bubbles(log).length,57);
  assert.equal(renders,57);
  assert.equal(bubbles(log).at(-1).textContent,'row 3000')
});

test('an owner can paste or drop once per attachment and guest history stays read-only',async()=>{
  const conversations=[{key:'',mine:true,name:'班长'},{key:'a',name:'Taylor'},{key:'b',name:'Taylor'}];
  const history=({conversation})=>conversation?[{mine:false,text:conversation,files:['demo/file.txt'],state:'飞书已接受'}]:[];
  const {nodes:n,calls,events}=await fixture({conversations,history});
  await n['#sign'].click();
  const work=n['#work'],composer=work.querySelector('.composer');
  const area=work.all().find(x=>x.tag==='textarea');
  const item={type:'image/png',size:8,name:'screen.png'};
  const clipboardData={files:[item],items:[{kind:'file',getAsFile:()=>item}]};
  let pasted=0;
  const paste=()=>events.paste({target:area,clipboardData,preventDefault(){pasted++}});
  await paste();
  await composer.ondrop({dataTransfer:{types:['Files'],items:[{kind:'file',getAsFile:()=>({name:'my brief.pdf',size:12})}]},preventDefault(){}});
  assert.equal(pasted,1);
  assert.deepEqual(calls.filter(([url])=>url==='/upload').map(([,args])=>args.name),['screen.png','my brief.pdf']);
  await work.button('Taylor · 2').click();
  assert.equal(composer.hidden,true);
  assert.ok(work.all().some(x=>x.textContent==='b'));
  assert.ok(work.all().some(x=>x.textContent==='附件 · file.txt'));
  assert.equal(work.button('↓ file.txt'),undefined);
  await paste();
  assert.equal(pasted,1);
  await work.button('回到我的会话').click();
  assert.equal(composer.hidden,false);
  await work.button('发送  ↑').click();
  const post=calls.find(([url])=>url==='/api/post')[1];
  assert.deepEqual(post.files,['demo/screen.png','demo/my brief.pdf']);
  assert.equal(post.mid,'deputy');
  assert.equal(post.conversation,undefined);
});

test('Feishu polling reaches connected and disconnecting leaves the web chat available',async()=>{
  const qr={waiting:true,bound:false,state:'请扫码',qr:'data:image/png;base64,QQ==',qrExpiresAt:Date.now()+60000,avatarPreset:true};
  const {nodes:n,tick,rows,calls}=await fixture({bound:false,qr});
  await n['#sign'].click();
  await n.nav.children[1].click();
  const work=n['#work'],scan=work.querySelector('.pair-dialog');
  await work.button('绑定飞书应用').click();
  assert.ok(scan.open&&scan.querySelector('.qr-avatar').hidden);
  rows[0].feishu={state:'连接中',bound:true};
  await tick(2200);
  assert.ok(!scan.open&&work.all().some(x=>x.textContent==='连接中'));
  await tick(2200);
  rows[0].feishu={state:'已连接',bound:true};
  await tick(2200);
  assert.ok(work.all().some(x=>x.textContent==='已连接'));
  assert.equal(calls.filter(([path])=>path==='/api/bind').length,1);
  assert.ok(work.button('开始对话'));
  await work.button('解绑').click();
  await n['#dialog'].button('解绑').click();
  assert.equal(calls.filter(([path])=>path==='/api/disconnect').length,1);
  assert.ok(work.button('绑定飞书应用'));
  await work.button('开始对话').click();
  assert.equal(work.querySelector('.composer').hidden,false);
});

test('returning to a suspended page reloads Feishu history without replacing the draft',async()=>{
  const history=[];
  const {nodes:n,events}=await fixture({history:()=>history});
  await n['#sign'].click();
  const work=n['#work'],area=work.all().find(x=>x.tag==='textarea');
  area.value='draft kept';area.oninput();
  history.push({mine:true,text:'Feishu task',files:[]});
  events.visibilitychange();await flush();
  assert.ok(work.all().some(x=>x.textContent==='Feishu task'));
  assert.equal(area.value,'draft kept');
  assert.equal(work.all().find(x=>x.tag==='textarea'),area);
});

test('QR survives closing, expires without revealing a stale code, and can be renewed',async()=>{
  const qr={waiting:true,bound:false,state:'请扫码',qr:'data:image/png;base64,QQ==',qrExpiresAt:Date.now()+60000,avatarPreset:false};
  const {nodes:n,tick,rows}=await fixture({bound:false,qr});
  await n['#sign'].click();
  await n.nav.children[1].click();
  const work=n['#work'],scan=work.querySelector('.pair-dialog');
  await work.button('绑定飞书应用').click();
  assert.ok(scan.open);
  assert.equal(scan.querySelector('.qr').hidden,false);
  assert.equal(scan.querySelector('.qr-avatar').hidden,false);
  assert.match(scan.querySelector('.qr-time').textContent,/剩余 \d+ 秒/);
  await scan.button('关闭').click();
  await work.button('查看二维码').click();
  assert.ok(scan.open);
  assert.equal(scan.querySelector('.qr').hidden,false);
  rows[0].feishu={...qr,qrExpiresAt:Date.now()-1};
  await tick(2200);
  assert.ok(scan.querySelector('.qr').hidden);
  assert.ok(work.button('查看二维码').disabled);
  assert.ok(scan.all().some(x=>x.textContent==='二维码已过期，正在核验扫码结果'));
  rows[0].feishu={state:'二维码已过期，请重新绑定',bound:false};
  await tick(2200);
  assert.equal(scan.open,false);
  assert.ok(work.button('绑定飞书应用'));
});

test('teammate labels switch language without translating real names or aliases',async()=>{
  const {c,nodes:n}=await fixture();
  const label=name=>vm.runInContext('valueOfLabel(userLabel('+JSON.stringify(name)+'))',c);
  assert.equal(label('同事 1（姓名未同步）'),'班友 01（姓名未同步）');
  await n['#language'].click();
  assert.equal(label('同事 1（姓名未同步）'),'Teammate 01 (name unavailable)');
  assert.equal(label('班友 02（姓名未同步）'),'Teammate 02 (name unavailable)');
  assert.equal(label('小明（备注）'),'小明（备注）');
  assert.equal(label('老同事'),'老同事');
  assert.equal(label('班长'),'Owner');
  assert.equal(vm.runInContext("msg('所有人')()",c),'Everyone');
  assert.equal(vm.runInContext("msg('委托人')()",c),'Requested by');
});

const logRows=count=>Array.from({length:count},(_,i)=>({
  user:i<80?'owner':'guest',userName:i<80?'班长':'Alex',member:'deputy',text:'Log '+i,
  date:'2026-01-01',kind:i<80?'任务':'复盘',
  recordedAt:new Date(Date.UTC(2026,0,1,11,0,0)-i*1000).toISOString().slice(0,19).replace('T',' ')
}));
const logPage=(rows,{page,pageSize,user,kind,mid,day})=>{
  const users=[{key:'owner',name:'班长'},{key:'guest',name:'Alex'}];
  const all=rows.filter(x=>(!user||x.user===user)&&(!mid||x.member===mid)&&(!day||x.date===day)&&(!kind||x.kind===kind));
  page=Math.min(page,Math.max(1,Math.ceil(all.length/pageSize)));
  return {users,page,pageSize,total:all.length,items:all.slice((page-1)*pageSize,page*pageSize)}
};
test('the work log pages by 40, keeps global filters, and follows a shrinking last page',async()=>{
  const rows=logRows(85);
  const {nodes:n,calls,tick}=await fixture({summary:args=>logPage(rows,args)});
  await n['#sign'].click();await n.nav.children[2].click();
  const work=n['#work'],entries=work.querySelector('.entries'),pager=work.querySelector('.summary-pages');
  const previous=pager.button('上一页'),next=pager.button('下一页'),count=pager.children[0];
  const filter=work.querySelector('.filter'),user=filter.children[2];
  const times=()=>entries.all().filter(x=>x.tag==='time').map(x=>x.textContent);
  assert.deepEqual(calls.at(-1),['/api/summary',{mid:'',day:'',kind:'',user:'',page:1,pageSize:40}]);
  assert.equal(count.textContent,'共 85 条 · 第 1 / 3 页');
  assert.ok(previous.disabled&&!next.disabled);
  assert.deepEqual(times(),rows.slice(0,40).map(x=>x.recordedAt));
  assert.equal(user.children.at(-1).textContent,'Alex');
  entries.scrollTop=480;
  await next.click();
  assert.deepEqual(times(),rows.slice(40,80).map(x=>x.recordedAt));
  assert.equal(entries.scrollTop,0);
  assert.equal(work.querySelector('.filter'),filter);
  entries.scrollTop=180;
  const first=entries.children[0];
  await tick(15000);
  assert.equal(calls.at(-1)[1].page,2);
  assert.equal(entries.children[0],first);
  assert.equal(entries.scrollTop,180);
  await next.click();
  assert.ok(next.disabled&&!previous.disabled);
  assert.deepEqual(times(),rows.slice(80).map(x=>x.recordedAt));
  await n['#language'].click();
  assert.equal(count.textContent,'85 total · Page 3 of 3');
  assert.equal(previous.textContent,'Previous');
  assert.equal(next.textContent,'Next');
  rows.length=54;await tick(15000);
  assert.equal(count.textContent,'54 total · Page 2 of 2');
  assert.deepEqual(times(),rows.slice(40).map(x=>x.recordedAt));
  await previous.click();
  assert.equal(calls.at(-1)[1].page,1);
  assert.equal(entries.children.length,40);
  assert.ok(previous.disabled)
});

test('date, agent, requester and type filters reset the page while retaining the other choices',async()=>{
  const rows=logRows(90);
  const {nodes:n,calls}=await fixture({summary:args=>logPage(rows,args)});
  await n['#sign'].click();await n.nav.children[2].click();
  const work=n['#work'],[day,member,user,kind]=work.querySelector('.filter').children;
  for(const [control,value] of [[day,'2026-01-01'],[member,'deputy'],[user,'owner'],[kind,'任务']]){
    await work.button('下一页').click();
    assert.equal(calls.at(-1)[1].page,2);
    control.value=value;await control.onchange();
    assert.equal(calls.at(-1)[1].page,1);
    assert.ok(work.button('上一页').disabled)
  }
  assert.deepEqual(calls.at(-1)[1],{day:'2026-01-01',mid:'deputy',user:'owner',kind:'任务',page:1,pageSize:40});
  user.value='guest';await user.onchange();
  assert.ok(work.button('上一页').disabled&&work.button('下一页').disabled);
  assert.equal(work.querySelector('.summary-pages').children[0].textContent,'共 0 条 · 第 1 / 1 页');
  assert.equal(work.querySelector('.empty').textContent,'当前筛选条件下，这位委托人没有工作摘要。');
  assert.equal(user.children.length,3);
  kind.value='';await kind.onchange();
  assert.equal(work.querySelector('.entries').children.length,10);
  assert.equal(work.querySelector('.summary-user').textContent,'Alex')
});

test('a late work-log page cannot replace a newer filter or interrupt another view',async()=>{
  const rows=logRows(83);
  let resolve,reject;
  const {nodes:n,calls,tick}=await fixture({summary:args=>{
    if(args.page===2)return new Promise(done=>resolve=()=>done(logPage(rows,args)));
    if(args.kind==='复盘')return new Promise((_,fail)=>reject=fail);
    return logPage(rows,args)
  }});
  await n['#sign'].click();await n.nav.children[2].click();
  const work=n['#work'],[,,user,kind]=work.querySelector('.filter').children;
  const loading=work.button('下一页').click();
  await tick(15000);
  assert.equal(calls.filter(([url])=>url==='/api/summary').length,2);
  user.value='guest';await user.onchange();
  resolve();await loading;
  assert.equal(work.querySelector('.summary-content').textContent,'Log 80');
  assert.equal(work.querySelector('.entries').children.length,3);
  assert.ok(work.button('上一页').disabled&&work.button('下一页').disabled);
  kind.value='复盘';const stale=kind.onchange();
  await n.nav.children[0].click();
  reject(Error('expired request'));await stale;
  assert.equal(n.output.textContent,'');
  assert.ok(work.querySelector('.composer'))
});

test('a legacy unpaged log is sliced locally and the management view never gains a requester filter',async()=>{
  const rows=logRows(82);
  const {nodes:n}=await fixture({members:()=>({role:'management'}),summary:()=>({items:rows})});
  await n['#sign'].click();await n.nav.children[2].click();
  const work=n['#work'],entries=work.querySelector('.entries');
  assert.equal(work.querySelector('.filter').children.length,3);
  assert.equal(entries.children.length,40);
  await work.button('下一页').click();await work.button('下一页').click();
  assert.equal(entries.children.length,2);
  assert.equal(work.querySelector('.summary-content').textContent,'Log 80');
  assert.equal(work.querySelector('.summary-user'),undefined);
  assert.ok(work.button('下一页').disabled)
});

test('summary filters by user key while displaying names and second-precision timestamps',async()=>{
  const users=[{key:'owner',name:'班长'},{key:'a',name:'Taylor'}];
  const items=users.map(({key,name},i)=>({user:key,userName:name,member:'deputy',text:'Task '+i,date:'2026-01-01',recordedAt:'2026-01-01 10:12:2'+(8-i),kind:'任务'}));
  const {nodes:n,calls,tick}=await fixture({summary:({user})=>({users,items:items.filter(row=>!user||row.user===user)})});
  await n['#sign'].click();
  await n.nav.children[2].click();
  const work=n['#work'];
  assert.deepEqual(work.all().filter(x=>x.tag==='time').map(x=>x.textContent),items.map(x=>x.recordedAt));
  const filter=work.all().find(x=>x.attrs['aria-label']==='委托人');
  filter.value='a';await filter.onchange();
  assert.equal(calls.at(-1)[1].user,'a');
  assert.equal(work.querySelector('.summary-user').textContent,'Taylor');
  assert.equal(work.all().filter(x=>x.tag==='time').length,1);
  users[1].name=items[1].userName='Taylor Lee';
  await tick(15000);
  assert.equal(filter.value,'a');
  assert.equal(work.querySelector('.summary-user').textContent,'Taylor Lee');
});

test('answer formatting renders bold, lists and tables but keeps pasted HTML inert',()=>{
  const document={createElement:tag=>new Node(tag),createTextNode:text=>Object.assign(new Node('text'),{textContent:text})};
  const view=new Node('div');
  const render=vm.runInNewContext(source('chat_format.js')+'\nrenderAnswer',{document});
  render(view,'### **Results**\n\n| Name | Value |\n| --- | ---: |\n| <img src=x> | **100** |\n\n1. First');
  const elements=view.all();
  assert.deepEqual(elements.filter(x=>x.tag==='strong').map(x=>x.textContent),['Results','100']);
  assert.equal(elements.filter(x=>x.tag==='td').length,2);
  assert.ok(elements.some(x=>x.tag==='li'));
  assert.ok(elements.some(x=>x.tag==='text'&&x.textContent==='<img src=x>'));
  assert.ok(!elements.some(x=>x.tag==='img'));
});
