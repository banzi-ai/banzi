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
  contains(x){return this.all().includes(x)}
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
async function fixture({demo=false,bound=true,guests=false,links={},language='zh',history,historyPage,conversations,summary,activity,qr,skills={},skillHints={},avatars=defaultAvatars,models={local:['medium']},memory=new Map(),version,members,autoUpdate}={}) {
  const markup=source('index.html');
  const nodes={'nav':new Node('nav'),'output':new Node('output'),'.verify h2':new Node('h2'),'.verify p':new Node('p')};
  for(const [,id] of markup.matchAll(/\bid="([^"]+)"/g))nodes['#'+id]=new Node('div');
  for(const [,key] of markup.match(/<nav[^>]*>([\s\S]*?)<\/nav>/)[1].matchAll(/data-key>([^<]+)<\/button>/g)){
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
        case '/api/view-name':conversations.find(x=>x.key===args.conversation).alias=args.name;return {};
        case '/api/history':return historyPage?historyPage(args,signal):{items:history?history(args):[{mine:true,text:'保存',state:'排队',files:[]}]};
        case '/api/room-settings':case '/api/room-grants':case '/api/room-check':
          return {bound:true,enabled:args.enabled||[],revision:'v',logs:[],scopes:url.endsWith('check')?{send:true}:null};
        case '/api/auto-update':return autoUpdate(args);
        case '/api/activity':return activity(args,signal);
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
  return {nodes,calls,memory,c,events,rows,tick,timers};
}

test('group controls are opt-in, scoped to a member, with a read-only grant check',async()=>{
  const {nodes:n,rows,calls}=await fixture();
  rows[0].ownerChatKey='original';
  await n['#sign'].click();await n.nav.children[1].click();
  const work=n['#work'];
  await work.button('飞书群协作权限').click();
  const inputs=()=>work.querySelector('.room-options').all().filter(x=>x.type==='checkbox');
  assert.deepEqual(inputs().map(i=>i.checked),[false,false,false,false]);
  await work.button('核对飞书授权').click();
  assert.equal(work.all().filter(x=>x.textContent==='已授权').length,1);
  inputs()[2].checked=true;
  await work.button('保存群权限').click();
  assert.deepEqual(calls.filter(([url])=>url==='/api/room-grants'),[
    ['/api/room-grants',{mid:'deputy',ownerChatKey:'original',revision:'v',enabled:['send']}]
  ]);
  assert.deepEqual(inputs().map(i=>i.checked),[false,false,true,false]);
});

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
  assert.equal(n['#work'].querySelector('.composer').button('＋').disabled,true);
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

test('the deputy cannot be referred after renaming or switching cards and languages',async()=>{
  const {nodes:n,c,calls,rows}=await fixture();
  rows[0].name='Coordinator';
  rows.push({...rows[0],id:'writer',kind:'马',avatar:'07',name:'Writer',management:[]});
  await n['#sign'].click();await n.nav.children[1].click();
  assert.equal(n['#work'].button('内推给班友'),undefined);
  assert.ok(n['#work'].button('保存修改'));
  await n['#people'].children[1].click();
  assert.ok(n['#work'].button('内推给班友'));
  await n['#language'].click();
  assert.ok(n['#work'].button('Refer to a teammate'));
  await n['#people'].children[0].click();
  assert.equal(n['#work'].button('Refer to a teammate'),undefined);
  await c.refer(rows[0]);
  assert.ok(!n['#dialog'].open);
  assert.ok(!calls.some(([url])=>url.startsWith('/api/referral-')));
});

test('management cannot refer an ordinary agent',async()=>{
  const {nodes:n,c,calls,rows}=await fixture({members:()=>({role:'management',desktop:true})});
  rows.push({...rows[0],id:'writer',name:'Writer',management:[]});
  await n['#sign'].click();await n.nav.children[1].click();
  await n['#people'].children[1].click();
  assert.equal(n['#work'].button('内推给班友'),undefined);
  await c.refer(rows[1]);
  assert.ok(!n['#dialog'].open);
  assert.ok(!calls.some(([url])=>url.startsWith('/api/referral-')));
});

test('the owner can review distilled experience, omit a skill and download only the approved referral',async()=>{
  const {nodes:n,c,calls,rows}=await fixture();
  const fetch=c.fetch,requests=[],downloads=[];
  const skillRevision={charts:'a'.repeat(64),spelling:'b'.repeat(64),syntax:'c'.repeat(64)};
  const sample={name:'Delta',role:'Editor',kind:'牛',avatar:'01',duty:'Edit copy',skills:['charts','spelling','syntax'],
    bundled:['charts','spelling'],filtered:['charts'],localOnly:['syntax'],skillRevision,
    experience:'Check units.',notice:'Review the details.'};
  rows.push({...rows[0],id:'editor',name:sample.name,role:sample.role,duty:sample.duty,business:sample.skills,management:[]});
  const original=structuredClone(rows[1]);
  c.fetch=async(url,opts)=>{
    if(!url.startsWith('/api/referral-'))return fetch(url,opts);
    requests.push([url,JSON.parse(opts.body)]);
    return {ok:true,json:async()=>url.endsWith('preview')?sample:{name:'sample.banzi.zip',data:'UEs='}}
  };
  c.atob=atob;c.Blob=Blob;
  const element=c.document.createElement;
  c.document.createElement=tag=>{
    const node=element(tag);
    if(tag==='a')node.click=()=>downloads.push(node.download);
    return node
  };
  await n['#sign'].click();await n.nav.children[1].click();
  await n['#people'].children[1].click();
  await n['#work'].button('内推给班友').click();
  const form=n['#dialog'],experience=form.querySelector('.practices');
  assert.deepEqual(requests,[['/api/referral-preview',{mid:'editor'}]]);
  assert.equal(experience.value,'Check units.');
  assert.ok(form.open&&form.all().some(el=>el.textContent==='Review the details.'));
  const details=form.all().map(x=>x.textContent).join(' ');
  for(const label of ['头像','工作经验','勾选的技能名称','可以直接修改下面的信息，只影响这次内推。',
    'SKILL.md 正文和参考文档','脚本或本机配置','分享前请核对']){
    assert.ok(details.includes(label),label)
  }
  const labels=form.querySelector('.skill-options').children;
  assert.deepEqual(labels.map(row=>row.children[1].children[1].textContent),
    ['随包文档有删减或需本机工具','随包文档','仅名称']);
  assert.match(details,/不含[^。]*聊天记录[^。]*附件[^。]*登录/);
  assert.doesNotMatch(details,/下载前请删除|请检查并删除私密信息|客户名|报价|副班长/);
  const [name,role,duty]=form.querySelector('.config').all().filter(x=>x.tag==='input'||x.tag==='textarea');
  assert.deepEqual([name.value,role.value,duty.value],['Delta','Editor','Edit copy']);
  name.value=' Delta II ';role.value='Reviewer';duty.value='Check copy\nVerify sources';
  experience.value='  Check totals. ';
  const tick=form.querySelector('.skill-options').children[0].children[0];
  assert.ok(tick.checked);tick.checked=false;tick.onchange();
  await n['#language'].click();
  const english=form.all().map(x=>x.textContent).join(' ');
  assert.match(english,/selected skills/);
  assert.match(english,/SKILL\.md content and reference documents/);
  assert.match(english,/Name only/);
  assert.match(english,/local tools/);
  assert.match(english,/attachments[^.]*sign-in/i);
  assert.match(english,/below/i);
  assert.match(english,/only[^.]*referral|referral only/i);
  assert.doesNotMatch(english,/Remove private and business data|client names|prices|deputy/i);
  await form.button('Download referral').click();
  assert.equal(requests.length,2);
  assert.deepEqual(requests[1],['/api/referral-export',{mid:'editor',name:'Delta II',role:'Reviewer',kind:'牛',avatar:'01',
    duty:'Check copy Verify sources',skills:['spelling','syntax'],experience:'Check totals.',skillRevision}]);
  assert.ok(!calls.some(([url])=>url==='/api/edit'));
  assert.deepEqual(rows[1],original);
  assert.deepEqual(downloads,['sample.banzi.zip']);
  assert.equal(form.open,false)
});
test('referral import checks size, previews gaps and keeps local settings until explicitly hired',async()=>{
  const {nodes:n,c,calls,rows}=await fixture({skills:{localA:'charts',localB:'other'}});
  const fetch=c.fetch,requests=[];
  rows[0].name=' DELTA ';
  c.FileReader=class{readAsDataURL(){this.result='data:application/zip;base64,UEs=';this.onload()}};
  c.fetch=async(url,opts)=>{
    if(url!=='/api/referral-read')return fetch(url,opts);
    requests.push(JSON.parse(opts.body));
    return {ok:true,json:async()=>({name:'Delta',role:'Writer',duty:'Review books',kind:'马',avatar:'07',experience:'Keep sources.',
      skills:['charts'],missing:['format'],model:'remote',effort:'high',owner:true})}
  };
  await n['#sign'].click();await n['#people'].button('招聘牛马').click();
  const form=n['#dialog'],chooser=form.all().find(x=>x.type==='file');
  assert.ok(form.button('使用内推'));
  chooser.files=[{size:1024*1024+1}];await chooser.onchange();
  assert.equal(requests.length,0);
  assert.match(form.querySelector('.referral-warning').textContent,/1 MiB/);
  const file={size:1024*1024,name:'test.banzi.zip'},zone=form.querySelector('.referral-input');
  await zone.ondrop({preventDefault(){},dataTransfer:{files:[file,file]}});
  assert.equal(requests.length,0);
  await zone.ondrop({preventDefault(){},dataTransfer:{files:[file]}});
  assert.deepEqual(requests,[{data:'UEs='}]);
  assert.equal(form.querySelector('.avatar-preview').title,'珊瑚');
  assert.ok(form.all().some(x=>x.textContent.includes('format')&&!x.hidden));
  assert.equal(form.querySelector('.practices').value,'Keep sources.');
  assert.ok(form.all().some(x=>x.textContent.includes('点击「确认招聘」后才会创建新成员。')&&!x.hidden));
  assert.ok(!form.all().some(x=>x.textContent.includes('管理权限')&&!x.hidden));
  assert.ok(form.all().some(x=>x.textContent.includes('已有同名成员')&&!x.hidden));
  assert.equal(form.querySelector('.skill-count').textContent,'已选 1 项');
  assert.equal(calls.filter(([url])=>url==='/api/hire').length,0);
  await form.button('确认招聘').click();
  assert.equal(calls.filter(([url])=>url==='/api/hire').length,0);
  const name=form.querySelector('.config').all().find(x=>x.tag==='input');
  name.value='Delta II';name.oninput();
  assert.equal(name.getAttribute('aria-invalid'),'false');
  assert.ok(!form.all().some(x=>x.textContent.includes('已有同名成员')&&!x.hidden));
  form.querySelector('.practices').value='Check sources.';
  await form.button('确认招聘').click();
  assert.deepEqual(calls.filter(([url])=>url==='/api/hire'),[['/api/hire',{name:'Delta II',role:'Writer',duty:'Review books',
    kind:'马',avatar:'07',model:'local',effort:'medium',experience:'Check sources.',skills:['charts']}]])
});
async function referralForm(skills={a:'local',b:'extra'},notice=''){
  const {nodes:n,c,calls}=await fixture({skills});
  const fetch=c.fetch,read=[];
  c.FileReader=class{readAsDataURL(file){this.result='data:application/zip;base64,'+file.data;this.onload()}};
  c.fetch=async(url,opts)=>{
    if(url!=='/api/referral-read')return fetch(url,opts);
    const {data}=JSON.parse(opts.body);
    read.push(data);
    const base={name:'Editor',role:'Writer',duty:'Review books',kind:'马',avatar:'07',experience:'Keep sources.'};
    if(data==='YmFk')throw Error('无法读取内推包');
    if(data==='b2xk')return {ok:true,json:async()=>({...base,skills:['local'],missing:[]})};
    if(data==='bG9j')return {ok:true,json:async()=>({...base,skills:['local'],local:['local'],bundled:[],review:'local-only'})};
    if(data==='djE=')return {ok:true,json:async()=>({...base,skills:['local'],missing:[],review:'v1-review'})};
    if(data==='Y29weQ=='||data==='b29wcw=='||data==='bG9uZw=='){
      const suffix=data==='bG9uZw=='?'a7c2f49d':'a7c2f4';
      const bundled=['charts-'+suffix,'notes-'+suffix];
      const aliases={charts:bundled[0],notes:data==='b29wcw=='?'not-in-package':bundled[1]};
      return {ok:true,json:async()=>({...base,skills:['local',...bundled],local:['local'],bundled,aliases,notice,review:'renamed'})}
    }
    if(data==='djQw')return {ok:true,json:async()=>({...base,skills:['charts','notes-copy'],bundled:['charts','notes-copy'],
      aliases:{notes:'notes-copy'},review:'older-server'})};
    const next=data==='bmV3';
    const bundled=next?['charts']:['citations','spelling'];
    return {ok:true,json:async()=>({...base,name:next?'New':'First',skills:['local',...bundled],bundled,
      local:['local'],missing:next?[]:['grammar'],notice:'<b>Review</b>',
      review:data==='bm8='?null:next?'second-review':'first-review'})}
  };
  await n['#sign'].click();await n['#people'].button('招聘牛马').click();
  const form=n['#dialog'],chooser=form.all().find(x=>x.type==='file');
  const load=async data=>{chooser.files=[{data,size:100,name:data+'.zip'}];await chooser.onchange()};
  const ticks=()=>form.querySelector('.skill-options').children.map(label=>label.children[0]);
  return {n,form,read,load,ticks,calls}
}
test('bundled skills can be deselected and failed changes retain the last reviewed file and edits',async()=>{
  const {n,form,read,load,ticks,calls}=await referralForm();
  const trust=form.all().find(x=>x.textContent.includes('可信来源'));
  assert.ok(trust&&!trust.hidden);
  await n['#language'].click();
  assert.match(trust.textContent,/trusted sources/);
  await n['#language'].click();
  await load('b25l');
  assert.equal(trust.hidden,true);
  assert.deepEqual(ticks().map(x=>[x.value,x.checked]),[['citations',true],['extra',false],['local',true],['spelling',true]]);
  const name=form.querySelector('.config').all().find(x=>x.tag==='input');
  name.value='My editor';
  const omit=ticks()[0];omit.checked=false;omit.onchange();
  await load('YmFk');
  assert.ok(form.all().some(x=>!x.hidden&&x.textContent.includes('更换失败')));
  await load('bm8=');
  assert.deepEqual(read,['b25l','YmFk','bm8=']);
  assert.equal(form.querySelector('.skill-count').textContent,'已选 2 项');
  assert.equal(name.value,'My editor');
  assert.ok(form.all().some(x=>x.textContent==='b25l.zip'));
  assert.ok(form.all().some(x=>!x.hidden&&x.textContent.includes('grammar')));
  await n['#language'].click();
  const english=form.all().map(x=>x.textContent).join(' ');
  assert.match(english,/Import from package/);
  assert.match(english,/Use local version/);
  assert.ok(english.includes('<b>Review</b>'));
  await form.button('Confirm hire').click();
  assert.deepEqual(calls.filter(([url])=>url==='/api/hire'),[['/api/hire',{name:'My editor',role:'Writer',duty:'Review books',
    kind:'马',avatar:'07',model:'local',effort:'medium',experience:'Keep sources.',skills:['local','spelling'],
    referralData:'b25l',referralReview:'first-review'}]])
});
const overlappingSkills={a:'notes',b:'other',c:'local'};
test('even without a name conflict all packaged skills use the shared ID while a name-only skill stays local',async()=>{
  const {form,load,ticks}=await referralForm({a:'local'});
  await load('Y29weQ==');
  assert.deepEqual(ticks().filter(x=>x.checked).map(x=>x.value),['charts-a7c2f4','local','notes-a7c2f4']);
  assert.ok(form.all().some(x=>x.textContent==='使用本机版'));
  assert.ok(form.all().some(x=>x.textContent.includes('短 ID「a7c2f4」')))
});
test('all bundled skills share the new agent ID even if only one overlaps with a local skill',async()=>{
  const {n,form,load,ticks,calls}=await referralForm(overlappingSkills,'本机原版保留。');
  await load('Y29weQ==');
  const text=()=>form.all().map(x=>x.textContent).join(' ');
  assert.match(text(),/本机原版保留.*所有随包技能名.*新成员的短 ID「a7c2f4」/);
  assert.ok(text().includes('charts → charts-a7c2f4')&&text().includes('notes → notes-a7c2f4'));
  assert.doesNotMatch(text(),/优先使用本机版本|同名的随包技能/);
  assert.deepEqual(ticks().map(x=>[x.value,x.checked]),[
    ['charts-a7c2f4',true],['local',true],['notes-a7c2f4',true],['other',false]
  ]);
  const omit=ticks()[0];omit.checked=false;omit.onchange();
  await n['#language'].click();
  assert.match(text(),/All bundled skill names.*new agent’s short ID \(a7c2f4\)/);
  assert.ok(text().includes('notes → notes-a7c2f4'));
  await load('b29wcw==');
  assert.match(text(),/original referral is still in the form/);
  assert.ok(!ticks()[0].checked&&text().includes('notes → notes-a7c2f4'));
  await form.button('Confirm hire').click();
  const body=calls.find(([url])=>url==='/api/hire')[1];
  assert.deepEqual(body.skills,['local','notes-a7c2f4']);
  assert.equal(body.referralData,'Y29weQ==');
  assert.equal(body.referralReview,'renamed');
  assert.ok(!('aliases' in body))
});
test('a longer shared ID and a legacy partial rename both display exactly as reviewed',async()=>{
  const {form,load,ticks,calls}=await referralForm({...overlappingSkills,d:'notes-a7c2f4'});
  const text=()=>form.all().map(x=>x.textContent).join(' ');
  await load('djQw');
  assert.match(text(),/随包技能改名对照.*notes → notes-copy/);
  assert.doesNotMatch(text(),/短 ID/);
  await load('bG9uZw==');
  assert.match(text(),/短 ID「a7c2f49d」.*charts → charts-a7c2f49d.*notes → notes-a7c2f49d/);
  assert.ok(ticks().some(x=>x.value==='notes-a7c2f4'&&!x.checked));
  await form.button('确认招聘').click();
  const body=calls.find(([url])=>url==='/api/hire')[1];
  assert.deepEqual(body.skills,['charts-a7c2f49d','local','notes-a7c2f49d']);
  assert.equal(body.referralData,'bG9uZw==');
  assert.equal(body.referralReview,'renamed')
});
test('replacing or cancelling a referral restores the original local skills without stale aliases',async()=>{
  const {n,form,load,ticks}=await referralForm(overlappingSkills);
  const original=['local','notes','other'];
  assert.deepEqual(ticks().map(x=>x.value),original);
  await load('Y29weQ==');
  assert.ok(form.all().some(x=>x.textContent.includes('短 ID「a7c2f4」')));
  await load('b2xk');
  assert.deepEqual(ticks().map(x=>x.value),original);
  assert.deepEqual(ticks().filter(x=>x.checked).map(x=>x.value),['local']);
  assert.ok(!form.all().some(x=>/notes →|短 ID/.test(x.textContent)));
  await load('Y29weQ==');
  assert.ok(ticks().some(x=>x.checked&&x.value==='notes-a7c2f4'));
  await form.button('取消').click();
  await n['#people'].button('招聘牛马').click();
  assert.deepEqual(ticks().map(x=>x.value),original);
  assert.ok(ticks().every(x=>!x.checked));
  assert.ok(!form.all().some(x=>x.textContent.includes('notes →')))
});
test('replacing a referral drops stale choices and pairs the new review with the new file even when all skills are unchecked',async()=>{
  const {form,load,ticks,calls}=await referralForm();
  await load('b25l');await load('bmV3');
  assert.deepEqual(ticks().map(x=>x.value),['charts','extra','local']);
  assert.ok(!form.all().some(x=>x.textContent.includes('grammar')));
  for(const tick of ticks()){tick.checked=false;tick.onchange()}
  await form.button('确认招聘').click();
  const body=calls.find(([url])=>url==='/api/hire')[1];
  assert.deepEqual(body.skills,[]);
  assert.equal(body.name,'New');
  assert.equal(body.referralData,'bmV3');
  assert.equal(body.referralReview,'second-review')
});
for(const [kind,file,review] of [
  ['legacy server','b2xk',null],['local skills only','bG9j','local-only'],['v1 package','djE=','v1-review']
]){
  test('hiring after replacing a bundled file uses only the latest review when available: '+kind,async()=>{
    const {form,load,ticks,calls}=await referralForm();
    await load('b25l');await load(file);
    assert.deepEqual(ticks().map(x=>x.value),['extra','local']);
    assert.ok(form.all().some(x=>!x.hidden&&x.textContent.includes('可信来源')));
    await form.button('确认招聘').click();
    const body=calls.find(([url])=>url==='/api/hire')[1];
    assert.deepEqual(body.skills,['local']);
    if(review){
      assert.equal(body.referralData,file);
      assert.equal(body.referralReview,review)
    }else assert.ok(!('referralData' in body)&&!('referralReview' in body))
  })
}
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
  await chooseConversation(work,'a');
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

function conversationMenu(work){
  const picker=work.querySelector('.conversation-picker');
  const options=picker.children.filter(item=>item.tag==='select');
  assert.equal(options.length,1);
  return options[0]
}
async function chooseConversation(work,key){
  const menu=conversationMenu(work);
  assert.ok(menu.children.some(o=>o.value===key),'Missing choice '+key);
  menu.value=key;await menu.onchange();await flush()
}
test('one localized conversation picker replaces chat controls, leaving only the upload plus',async()=>{
  const conversations=[{key:'',mine:true,name:'Owner',dialogs:[{key:'',title:'Main'}]},
    {key:'friend',name:'Alex',dialogs:[{key:'',title:'View only'}]}];
  const {nodes:n,rows,tick,calls}=await fixture({conversations});
  await n['#sign'].click();
  assert.equal(calls.find(([url])=>url==='/api/conversations')[1].includeDialogs,false);
  const work=n['#work'];
  function check(label,menuLabel,attachLabel){
    const header=work.querySelector('.chat-head'),picker=header.querySelector('.conversation-picker');
    assert.ok(!picker.hidden);
    assert.deepEqual(picker.children.map(node=>node.tag),['small','select']);
    assert.equal(picker.children[0].textContent,label);
    const menu=conversationMenu(work);
    assert.equal(menu.getAttribute('aria-label'),menuLabel);
    assert.deepEqual(menu.children.map(x=>x.value),['','friend']);
    assert.equal(menu.children[1].textContent,'Alex');
    assert.equal(header.all().filter(x=>x.tag==='select').length,1);
    for(const cls of ['user-tabs','dialog-bar','dialog-list','new-dialog','open-codex']){
      assert.equal(header.querySelector('.'+cls),undefined)
    }
    const attach=work.querySelector('.composer').querySelector('.add');
    assert.equal(attach.getAttribute('aria-label'),attachLabel);
    assert.equal(attach.title,attachLabel);
    assert.deepEqual(work.all().filter(x=>x.tag==='button'&&x.textContent==='＋'),[attach])
  }
  check('会话对象','切换会话对象','添加图片、视频或文件');
  await n['#language'].click();
  check('Chat with','Switch conversations','Attach images, videos or files');
  rows[0].role='Reviewer';
  await tick(15000);
  assert.ok(work.querySelector('.chat-head').all().some(el=>el.textContent.includes('Reviewer')));
  check('Chat with','Switch conversations','Attach images, videos or files')
});

test('one owner needs no picker, even with legacy conversations, until the roster gains another person',async()=>{
  const conversations=[{key:'',mine:true,name:'班长',dialogs:[{key:'',title:'Original'},{key:'child',title:'Hidden'}]}];
  const {nodes:n,tick}=await fixture({conversations});
  await n['#sign'].click();
  const work=n['#work'],picker=work.querySelector('.conversation-picker');
  assert.ok(picker.hidden);
  assert.ok(!work.querySelector('.composer').hidden);
  conversations.push({key:'a',name:'Alex'});
  await tick(15000);
  assert.equal(picker.hidden,false);
  assert.deepEqual(conversationMenu(work).children.map(o=>o.value),['','a']);
  conversations.pop();await tick(15000);
  assert.ok(picker.hidden);
  assert.equal(work.querySelector('.new-dialog'),undefined)
});

test('many long names preserve identity, status, localized group labels and alias updates',async()=>{
  const name='Long friendly project name '.repeat(4).trim();
  const conversations=[{key:'',mine:true,name:'班长'},
    {key:'a',name:'Original',alias:name,state:'排队'},
    {key:'b',name, state:'飞书已接受'},
    {key:'c',name:'Alternate'},
    {key:'d',name:'Taylor'},
    {key:'room',name:'群聊 · '+name,group:true}];
  const {nodes:n,calls,tick}=await fixture({conversations});
  await n['#sign'].click();
  const work=n['#work'],labels=()=>conversationMenu(work).children.map(o=>o.textContent);
  assert.deepEqual(labels(),['班长（我）',name+' · 1 · 排队',name+' · 2 · 飞书已接受','Alternate','Taylor','群聊 · '+name]);
  await chooseConversation(work,'a');
  assert.equal(calls.filter(([url])=>url==='/api/history').at(-1)[1].conversation,'a');
  await work.querySelector('.edit-alias').click();
  const field=n['#dialog'].all().find(x=>x.tag==='input');
  assert.equal(field.value,name);
  field.value='  Alex  ';
  await n['#dialog'].button('保存').click();
  assert.deepEqual(calls.find(([url])=>url==='/api/view-name')[1],{mid:'deputy',conversation:'a',name:'Alex'});
  assert.equal(labels()[1],'Alex · 排队');
  await n['#language'].click();
  assert.equal(labels()[1],'Alex · Queued');
  assert.equal(labels().at(-1),'Group · '+name);
  conversations[1].alias='Alex 2';
  await tick(15000);
  assert.equal(conversationMenu(work).value,'a');
  assert.deepEqual(labels().slice(1,3),['Alex 2 · Queued',name+' · Accepted by Feishu']);
  assert.ok(work.querySelector('.reading').all().some(x=>x.textContent.includes('Alex 2')));
  assert.equal(work.querySelector('.composer').hidden,true)
});

test('legacy thread changes leave the picker intact and a removed guest cannot become the owner implicitly',async()=>{
  const guest={key:'guest',name:'Alex',dialogs:[{key:'',title:'Topic'}]};
  const conversations=[{key:'',mine:true,name:'Owner'},guest];
  const {nodes:n,tick,calls}=await fixture({conversations});
  await n['#sign'].click();
  const work=n['#work'],area=work.all().find(x=>x.tag==='textarea');
  area.value='owner only';area.oninput();
  await chooseConversation(work,'guest');
  const menu=conversationMenu(work);
  guest.dialogs[0].busy=true;await tick(15000);
  assert.equal(conversationMenu(work),menu);
  conversations.pop();await tick(15000);
  assert.equal(conversationMenu(work).selectedIndex,-1);
  assert.equal(work.querySelector('.composer').hidden,true);
  assert.equal(work.querySelector('.edit-alias').hidden,true);
  assert.equal(bubbles(work.querySelector('.log')).length,0);
  await work.button('发送  ↑').click();
  assert.ok(!calls.some(([url])=>url==='/api/post'));
  await chooseConversation(work,'');
  assert.equal(work.querySelector('.conversation-picker').hidden,true);
  assert.equal(work.querySelector('.composer').hidden,false);
  assert.equal(area.value,'owner only')
});

test('owner drafts, attachments and download requests stay on the original chat, away from guest history',async()=>{
  const dialogs=[{key:'d'.repeat(32),title:'Other chat',busy:true},{key:'',title:'Main'}];
  const conversations=[{key:'',mine:true,name:'Owner',dialogs},{key:'friend',name:'Alex',dialogs}];
  const {nodes:n,c,calls}=await fixture({conversations,historyPage:x=>({
    items:[{key:'k',text:x.conversation||'owner',files:['docs/readme.txt']}],next:'',revision:'shared'
  })});
  const fetch=c.fetch,uploads=[],downloads=[];
  c.fetch=async(url,opts)=>{
    if(url==='/upload')uploads.push(opts.headers['X-Dialog']);
    if(url==='/api/file'){
      downloads.push(JSON.parse(opts.body));
      return {ok:true,blob:async()=>new Blob(['abc'])}
    }
    return fetch(url,opts)
  };
  const element=c.document.createElement;
  c.document.createElement=tag=>{
    const node=element(tag);
    if(tag==='a')node.click=()=>{};
    return node
  };
  await n['#sign'].click();
  const work=n['#work'],area=work.all().find(el=>el.tag==='textarea');
  area.value='Main unsent';area.oninput();
  const picker=work.all().find(x=>x.type==='file');
  picker.files=[{name:'first.txt',type:'text/plain',size:3}];await picker.onchange();
  await work.button('↓ readme.txt').click();
  assert.deepEqual(downloads,[{mid:'deputy',file:'docs/readme.txt',bucket:'交付'}]);
  await chooseConversation(work,'friend');
  assert.equal(work.querySelector('.uploads').children.length,0);
  assert.equal(bubbles(work.querySelector('.log'))[0].textContent,'friend');
  assert.equal(work.button('↓ readme.txt'),undefined);
  assert.equal(work.querySelector('.composer').hidden,true);
  await work.button('回到我的会话').click();
  assert.equal(area.value,'Main unsent');
  assert.equal(work.querySelector('.uploads').children.length,1);
  await work.button('发送  ↑').click();
  assert.deepEqual(uploads,[undefined]);
  assert.ok(!calls.some(([url,args])=>url==='/api/new-dialog'||'dialog' in args||'auto' in args));
  assert.deepEqual(calls.filter(([url])=>url==='/api/post').map(([,x])=>[x.mid,x.text,x.files]),[
    ['deputy','Main unsent',['demo/first.txt']]
  ])
});
test('old auto-route responses cannot redirect subsequent web posts or restore the picker for secondary chats',async()=>{
  const key='a'.repeat(32),dialogs=[{key:'',title:'Main'}];
  const menu={items:[{key:'',mine:true,name:'Owner',dialogs}]};
  const {nodes:n,tick,calls}=await fixture({conversations:()=>menu});
  await n['#sign'].click();
  const work=n['#work'],text=work.all().find(x=>x.tag==='textarea');
  text.value='new topic';text.oninput();await work.button('发送  ↑').click();
  const sent=calls.find(([url])=>url==='/api/post')[1];
  menu.webDialog=key;menu.webRequest=sent.id;
  dialogs.unshift({key,title:'Second'});
  await tick(15000);await flush();
  assert.equal(work.querySelector('.dialog-list'),undefined);
  text.value='another topic';text.oninput();await work.button('发送  ↑').click();
  const posts=calls.filter(([url])=>url==='/api/post').map(([,x])=>x);
  assert.deepEqual(posts.map(x=>x.text),['new topic','another topic']);
  assert.ok(posts.every(x=>!('auto' in x)&&!('dialog' in x)&&!x.conversation))
});
test('group selector and summaries preserve the group label, separate aliases and keep a single read-only thread',async()=>{
  const dialogs=[{key:'',title:'Main'},{key:'a'.repeat(32),title:'Second'}];
  const conversations=[{key:'',mine:true,name:'班长',dialogs},
    {key:'person',name:'QA',alias:'QA',dialogs},
    {key:'room',name:'群聊 · QA',alias:'QA',group:true,dialogs},
    {key:'other',name:'群聊 · QA 02',group:true}];
  const users=[{key:'room',name:'群聊 · QA',group:true,custom:true}];
  const {nodes:n,calls}=await fixture({conversations,history:()=>[],summary:()=>({
    users,items:[{user:'room',userName:users[0].name,text:'Example',member:'deputy',kind:'任务',date:'2026-01-01'}]
  })});
  await n['#sign'].click();
  const work=n['#work'],text=work.all().find(x=>x.tag==='textarea');
  text.value='Private draft';text.oninput();
  await chooseConversation(work,'room');
  assert.equal(work.querySelector('.composer').hidden,true);
  assert.ok(work.querySelector('.reading').all().some(x=>x.textContent.includes('请在飞书群里 @')));
  assert.ok(work.all().some(x=>x.textContent==='这个群还没有聊天记录'));
  assert.equal(work.querySelector('.dialog-bar'),undefined);
  assert.equal(work.querySelector('.dialog-list'),undefined);
  assert.equal(work.querySelector('.new-dialog'),undefined);
  await work.button('发送  ↑').click();
  assert.ok(!calls.some(([url])=>url==='/api/post'));
  await chooseConversation(work,'other');
  await chooseConversation(work,'person');
  assert.equal(work.querySelector('.dialog-bar'),undefined);
  assert.deepEqual(calls.filter(([url,args])=>url==='/api/history'&&args.conversation)
    .map(([,args])=>[args.conversation,args.dialog]),[['room',undefined],['other',undefined],['person',undefined]]);
  await work.button('回到我的会话').click();
  assert.equal(text.value,'Private draft');
  await n['#language'].click();
  assert.deepEqual(conversationMenu(work).children.slice(-2).map(o=>o.textContent),['Group · QA','Group · QA 02']);
  await n.nav.children[2].click();
  assert.equal(work.querySelector('.summary-user').textContent,'Group · QA');
  assert.equal(work.querySelector('.filter').children[2].children.at(-1).textContent,'Group · QA');
  await n['#language'].click();
  assert.equal(work.querySelector('.summary-user').textContent,'群聊 · QA');
});
test('delayed image previews stay in the owner draft even across a read-only conversation switch',async()=>{
  const conversations=[{key:'',mine:true,name:'Owner'},{key:'friend',name:'Alex'}];
  const {nodes:n,c,events}=await fixture({conversations});
  const element=c.document.createElement;
  c.document.createElement=tag=>{
    const node=element(tag);
    if(tag==='canvas')node.getContext=()=>({drawImage(){}});
    return node
  };
  let ready;
  c.createImageBitmap=()=>new Promise(resolve=>ready=resolve);
  await n['#sign'].click();
  const work=n['#work'],uploads=work.querySelector('.uploads');
  await events.paste({clipboardData:{files:[{type:'image/png',size:100,name:'test.png'}]},preventDefault(){}});
  assert.equal(uploads.children.length,1);
  await chooseConversation(work,'friend');
  ready({width:32,height:32,close(){}});await flush();
  assert.equal(uploads.children.length,0);
  await work.button('回到我的会话').click();
  assert.equal(uploads.children.length,1);
  assert.equal(uploads.children[0].children[0].tag,'canvas')
});
test('switching to a guest during an upload or failed post preserves the owner’s draft only',async()=>{
  for(const stage of ['upload','post']){
    const conversations=[{key:'',mine:true,name:'Owner'},{key:'guest',name:'Guest'}];
    const {nodes:n,c}=await fixture({conversations});
    await n['#sign'].click();
    const work=n['#work'],fetch=c.fetch;
    let complete;
    const pause=new Promise(resolve=>complete=resolve);
    c.fetch=async(url,opts)=>{
      if(stage==='upload'&&url==='/upload')await pause;
      if(stage==='post'&&url==='/api/post'){await pause;throw Error('Offline')}
      return fetch(url,opts)
    };
    const area=work.all().find(el=>el.tag==='textarea');
    area.value='Main text';area.oninput();
    const picker=work.all().find(x=>x.type==='file');
    picker.files=[{name:'private.txt',type:'text/plain',size:3}];
    let running=picker.onchange();
    if(stage==='post'){await running;running=work.button('发送  ↑').click()}
    await chooseConversation(work,'guest');
    complete();await running;
    assert.equal(work.querySelector('.uploads').children.length,0);
    assert.equal(work.querySelector('.composer').hidden,true);
    await chooseConversation(work,'');
    assert.equal(area.value,'Main text');
    assert.equal(work.querySelector('.uploads').children.length,stage==='post'?1:0)
  }
});
test('an older guest page cannot populate a group with matching row keys and revision',async()=>{
  const conversations=[{key:'',mine:true,name:'Owner'},{key:'guest',name:'QA'},{key:'room',group:true,name:'群聊 · QA'}];
  let resolve;
  const {nodes:n,calls}=await fixture({conversations,
    historyPage:x=>{
      if(x.before)return new Promise(done=>resolve=done);
      return pageOf(messages(35,x.conversation==='guest'?100:0),x)
    }});
  await n['#sign'].click();
  const work=n['#work'],log=()=>work.querySelector('.log');
  await chooseConversation(work,'guest');
  const pending=log().button('加载更早消息').click();
  const req=calls.at(-1)[1];assert.equal(req.conversation,'guest');assert.ok(req.before);
  await chooseConversation(work,'room');
  resolve(pageOf(messages(35,100),req));await pending;
  assert.equal(bubbles(log()).length,16);
  assert.equal(bubbles(log()).at(-1).textContent,'row 34')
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
  assert.deepEqual(conversationMenu(work).children.slice(1).map(o=>o.textContent),['Taylor · 1','Taylor · 2']);
  await chooseConversation(work,'a');
  await chooseConversation(work,'b');
  assert.equal(bubbles(log).length,0);
  await chooseConversation(work,'a');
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

function enableAnswerFormatting(c){
  c.document.createTextNode=text=>Object.assign(new Node('text'),{textContent:text});
  vm.runInContext(source('chat_format.js'),c);
}

test('referral previews use the portable portrait with the bold identity across history pages',async()=>{
  const rows=messages(18);
  const heading='小舟 · 牛 · 编辑',last='确认导出';
  Object.assign(rows[17],{text:'**'+heading+'**\n\n**职责**\n审阅资料\n\n**'+last+'**',referralAvatar:'03'});
  Object.assign(rows[0],{text:'**Alex · Horse · Editor**\r\n**Role**\r\nReview notes.\n\n**Confirm export**',referralAvatar:'64'});
  // The desktop roster may use different IDs for the very same image files.
  const avatars=[{no:'03',file:'avatars/64.png'},{no:'64',file:'avatars/03.png'}];
  const {nodes:n,tick,c}=await fixture({avatars,historyPage:x=>pageOf(rows,x)});
  enableAnswerFormatting(c);
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log'),latest=bubbles(log).at(-1);
  function check(bubble,file,labels){
    const title=bubble.children[0];
    assert.equal(title.className,'referral-heading');
    const [pic,name]=title.children;
    assert.equal(pic.tag,'img');
    assert.equal(pic.src,'/avatars/'+file+'.png');
    assert.equal(pic.alt,'');
    assert.equal(name.children[0].tag,'strong');
    assert.equal(name.children[0].textContent,labels[0]);
    assert.deepEqual(bubble.all().filter(x=>x.tag==='strong').map(x=>x.textContent),labels);
    assert.equal(bubble.all().filter(x=>x.tag==='img').length,1);
  }
  check(latest,'03',[heading,'职责',last]);
  await log.button('加载更早消息').click();
  check(bubbles(log)[0],'64',['Alex · Horse · Editor','Role','Confirm export']);
  await tick(2800);
  assert.equal(bubbles(log).at(-1),latest);
  assert.equal(log.all().filter(x=>x.tag==='img').length,2)
});

test('pasted or malformed portrait values cannot load a URL or fall back to a different avatar',async()=>{
  const text='**Alex**\n\n![avatar](/avatars/01.png)\n<img src=x>';
  const rows=[undefined,null,3,['01'],'1','00','65','01\n','../01','//example.org/1','02','03'].map(referralAvatar=>(
    {text,files:[],mine:false,referralAvatar}
  ));
  rows.push({text,mine:true,files:[],referralAvatar:'01'});
  const avatars=defaultAvatars.concat({no:'03',file:'//example.org/avatars/03.png'});
  const {nodes:n,c}=await fixture({avatars,history:()=>rows,language:'en'});
  enableAnswerFormatting(c);
  await n['#sign'].click();
  const log=n['#work'].querySelector('.log');
  assert.equal(bubbles(log).length,rows.length);
  assert.equal(log.querySelector('.referral-heading'),undefined);
  assert.ok(!log.all().some(x=>x.tag==='img'));
  assert.equal(bubbles(log).at(-1).textContent,text)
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
  await chooseConversation(work,'a');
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
  await chooseConversation(work,'b');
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

test('Feishu group management is a fresh, explicit choice per hire',async()=>{
  for(const requested of [true,false]){
    const {nodes:n,calls}=await fixture({bound:false});
    await n['#sign'].click();
    await n['#people'].button('招聘牛马').click();
    const form=n['#dialog'],check=form.querySelector('.room-request');
    assert.equal(check.type,'checkbox');
    assert.ok(!check.checked);
    form.all().filter(x=>(x.tag==='input'&&!x.type)||x.tag==='textarea')
      .forEach((x,i)=>x.value=['Rae','Coordinator','Join the work group'][i]);
    check.checked=requested;
    await form.button('确认招聘').click();
    const created=calls.find(([url])=>url==='/api/hire')[1];
    assert.equal(created.roomManagement,requested||undefined);
  }
});
test('Feishu app connection and tenant permissions are separate states',async()=>{
  const {nodes:n,rows,tick}=await fixture();
  rows[0].feishu.roomAccess='pending';
  await n['#sign'].click();
  await n.nav.children[1].click();
  const work=n['#work'],status=()=>work.querySelector('.room-access').textContent;
  assert.match(status(),/审核/);
  assert.ok(work.button('解绑'));
  for(const [state,expected] of [['noInvite',/邀请/],['unknown',/未能核实/],['ready',/已生效/]]){
    rows[0].feishu={bound:true,state:'已连接',roomAccess:state};
    await tick(15000);
    assert.match(status(),expected);
  }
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

test('activity prioritizes work, links each task to its own thread and localizes elapsed time without reloading',async()=>{
  const thread=crypto.randomUUID(),next=crypto.randomUUID();
  const member=(name,...items)=>({id:name,name,role:'Editor',avatar:'07',items});
  const snapshot={now:5000,rows:[
    member('Idle'),
    member('Done',{state:'done',source:'web',thread:'javascript:alert(1)',at:60}),
    member('Working',{state:'queued',source:'codex',thread:next,at:0},{state:'running',source:'help',thread,at:3930}),
    member('Check',{state:'checking',source:'other',thread:thread+'?query'}),
    member('Deliver',{state:'delivering',source:'feishu',thread:''}),
    member('Failed',{state:'failed',source:'web'}),
    member('Stopped',{state:'stopped',source:'web'})
  ]};
  const {nodes:n,calls,tick}=await fixture({activity:()=>snapshot});
  const requests=()=>calls.filter(([url])=>url==='/api/activity');
  await n['#sign'].click();
  assert.equal(requests().length,0);
  await n.nav.children[3].click();
  assert.equal(n['#people'].hidden,true);
  const work=n['#work'],rows=work.querySelector('.activity-list').children;
  assert.deepEqual(requests(),[['/api/activity',{}]]);
  assert.deepEqual(rows.map(x=>x.querySelector('.activity-state').textContent),['工作中','交付中','核实中','排队','未完成','已停止','空闲','空闲']);
  assert.deepEqual(rows.map(x=>x.querySelector('.activity-member').children[1].textContent),['Working','Deliver','Check','Working','Failed','Stopped','Done','Idle']);
  assert.equal(rows[0].querySelector('.activity-member').children[0].src,'/avatars/07.png');
  assert.deepEqual(rows.filter(x=>x.tag==='a').map(x=>x.href),['codex://threads/'+thread,'codex://threads/'+next]);
  assert.ok(rows.filter(x=>x.tag!=='a').every(x=>x.getAttribute('aria-disabled')==='true'&&!x.href));
  assert.equal(rows[0].querySelector('.activity-clock').textContent,'已过 17 分钟');
  assert.equal(rows[6].querySelector('.activity-progress').children.at(-1).textContent,'网页任务已完成');
  assert.equal(rows[7].querySelector('.activity-progress').children[0].textContent,'暂无任务记录');
  await n['#language'].click();
  assert.equal(n.nav.children[3].textContent,'Activity');
  assert.equal(rows[0].querySelector('.activity-state').textContent,'Working');
  assert.equal(rows[0].querySelector('.activity-clock').textContent,'17 min elapsed');
  assert.equal(rows[3].querySelector('.activity-progress').children[0].textContent,'Codex task');
  snapshot.now+=10;await tick(10000);
  assert.equal(requests().length,2);
  assert.equal(work.querySelector('.activity-list').children[0],rows[0]);
  assert.equal(rows[0].querySelector('.activity-clock').textContent,'18 min elapsed');
  snapshot.rows=[];await tick(10000);
  assert.equal(work.querySelector('.empty').textContent,'No agents yet');
});

test('activity distinguishes waiting, retry and work and shows media estimate',async()=>{
  const items=['waiting','retrying','running'].map(phase=>({state:'running',phase,source:'feishu',
    at:1000,progressAt:1100,retries:phase==='retrying'?3:0,mediaBytes:20*1048576,summary:true}));
  const {nodes:n}=await fixture({activity:()=>({now:1200,rows:[{name:'One',role:'Editor',avatar:'01',items}]})});
  await n['#sign'].click();await n.nav.children[3].click();
  const rows=n['#work'].querySelector('.activity-list').children;
  assert.deepEqual(rows.map(x=>x.querySelector('.activity-state').textContent),['等待连接或响应','正在重试','工作中']);
  const text=()=>rows[1].querySelector('.activity-progress').children.map(x=>x.textContent).join(' ');
  assert.match(text(),/已重试 3 次.*最近进展.*20.0 MiB.*摘要/);
  await n['#language'].click();
  assert.equal(rows[1].querySelector('.activity-state').textContent,'Retrying');
  assert.match(text(),/Retries: 3.*Last update/);
});

test('activity only polls in the foreground, drops stale responses and never overlaps requests',async()=>{
  const pending=[];
  const {nodes:n,calls,events,c,timers,tick}=await fixture({
    activity:(_,signal)=>new Promise((resolve,reject)=>pending.push({resolve,reject,signal}))
  });
  await n['#sign'].click();
  const rosters=()=>calls.filter(([url])=>url==='/api/members').length;
  const initialRosters=rosters();
  c.document.hidden=true;
  await n.nav.children[3].click();
  assert.equal(pending.length,0);
  c.document.hidden=false;events.visibilitychange();events.visibilitychange();
  await n.nav.children[3].click();
  assert.equal(pending.length,1);
  c.document.hidden=true;events.visibilitychange();
  assert.equal(pending[0].signal.aborted,true);
  c.document.hidden=false;events.visibilitychange();
  assert.equal(pending.length,2);
  pending[1].resolve({now:123,rows:[]});await flush();
  pending[0].reject(Error('old response'));await flush();
  assert.equal(n['#work'].querySelector('.empty').textContent,'暂无成员');
  assert.match(n['#work'].querySelector('.activity-note').textContent,/仅显示班子/);
  events.visibilitychange();await tick(10000);
  assert.equal(pending.length,3);
  pending[2].reject(Error('offline'));await flush();
  assert.match(n['#work'].querySelector('.activity-note').textContent,/重试/);
  await tick(10000);assert.equal(pending.length,4);
  await n.nav.children[2].click();
  assert.equal(pending[3].signal.aborted,true);
  pending[3].reject(Error('left page'));await flush();
  assert.ok(![...timers.values()].includes(10000));
  assert.ok(n['#work'].querySelector('.summary-panel'));
  assert.equal(n.output.textContent,'');
  assert.equal(rosters(),initialRosters);
});

test('a hung activity request times out, and losing access removes previous rows and stops polling',async()=>{
  let count=0;
  const {nodes:n,tick,timers}=await fixture({activity:(_,signal)=>{
    if(++count===1)return new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(Error('timeout'))));
    if(count===2)return {now:10000,rows:[{name:'A',avatar:'01',role:'Editor',items:[{state:'running',at:6400,source:'web'}]}]};
    throw Object.assign(Error('Access denied'),{status:403});
  }});
  await n['#sign'].click();await n.nav.children[3].click();
  await tick(15000);
  assert.match(n['#work'].querySelector('.activity-note').textContent,/重试/);
  await tick(10000);
  assert.equal(n['#work'].querySelector('.activity-clock').textContent,'已过 1 小时 0 分钟');
  await tick(10000);
  assert.equal(n['#work'].querySelector('.activity-list').children.length,0);
  assert.equal(n['#work'].querySelector('.activity-note').textContent,'Access denied');
  assert.ok(![...timers.values()].includes(10000));
});

test('demo and management have no activity entry or activity requests',async()=>{
  for(const options of [{demo:true},{members:()=>({role:'management'})}]){
    const {nodes:n,calls}=await fixture(options);
    await n['#sign'].click();
    assert.equal(n.nav.children[3].hidden,true);
    await n.nav.children[3].click();
    assert.ok(!n['#work'].querySelector('.activity-panel'));
    assert.ok(!calls.some(([url])=>url==='/api/activity'));
  }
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
