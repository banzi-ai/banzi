'use strict';
// Synthetic clipboard, DOM and network. The production chat and upload handlers
// run unchanged. No OS clipboard, web server, or real conversation is accessed.
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const src=['i18n.js','ui.js'].map(f=>fs.readFileSync(path.join(__dirname,'..',f),'utf8')).join('\n');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const image={name:'',type:'image/png',size:100};
const pdf={name:'文档.pdf',type:'application/pdf',size:30};
async function fixture(upload,post,{desktop=true,management=false,conversations,language='zh'}={}){
 const requests=[],events=[],posts=[],checks=[],opened=[],polls=[];
 let next=0;
 class Node{
  constructor(tag){
   this.tag=tag;this.value='';this.children=[];this.textContent='';this.attrs={};
   this.classList={toggle(){},add(){}};this.selectionStart=this.selectionEnd=0
  }
  setAttribute(key,value){this.attrs[key]=value}
  append(...xs){for(const x of xs){this.children.push(x);x.parent=this}}
  prepend(x){this.children.unshift(x)}
  add(x){this.append(x)}
  replaceChildren(...xs){this.children=[];this.append(...xs)}
  getContext(){return {drawImage(){}}}
  contains(x){return this===x||this.children.some(c=>c.contains?.(x))}
  closest(q){return q.split(',').includes(this.tag)?this:this.parent?.closest(q)}
  querySelector(selector){return this.all().find(x=>x.className?.split(' ').includes(selector.slice(1)))}
  removeAttribute(key){delete this.attrs[key]}
  getAttribute(key){return this.attrs[key]}
  close(){this.open=false}
  focus(){document.activeElement=this}
  setRangeText(t,a,b){this.value=this.value.slice(0,a)+t+this.value.slice(b);this.selectionStart=this.selectionEnd=a+t.length}
  all(){return [this,...this.children.flatMap(c=>c.all?.()||[])]}
 }
 const work=new Node('section'),dialog=new Node('dialog'),notice=new Node('output'),nav=new Node('nav');
 nav.append(...[0,1,2].map(()=>new Node('button')));
 const nodes={nav,'#work':work,'#people':new Node('aside'),'#dialog':dialog,output:notice,'#sign':new Node('button')};
 for(const key of ['code','actor','language','login','body','links','login-error','demo'])nodes['#'+key]=new Node('div');
 const document={querySelector:s=>nodes[s],querySelectorAll:()=>[],documentElement:{},createElement:t=>new Node(t),body:new Node('body'),
  addEventListener:(type,fn)=>{if(type==='paste')events.push(fn)}};
 const response=(data,ok=true)=>({ok,json:async()=>data});
 const fetch=async(url,opt)=>{
  const token=opt.headers['X-Banzi'];
  const role=token==='legacy-admin'?'management':token==='legacy-owner'||token==='new-owner'?'owner':null;
  if(url==='/api/check'){
   checks.push(token);
   return response({role,desktop,language})
  }
  if(url==='/api/members'){
   const rows=['a','b'].map(id=>({id,name:id,avatar:'01',kind:'牛',role:'测试',duty:'测试',business:[],
    model:'local',effort:'low',feishu:{bound:false,state:'未绑定'}}));
   return response({role,desktop,rows,avatars:[{file:'test',no:'01',kind:'牛'}],models:{local:['low']},skills:{}})
  }
  if(url==='/upload'){
   const r={mid:opt.headers['X-Member'],name:decodeURIComponent(opt.headers['X-Name']),body:opt.body};
   requests.push(r);
   const fail=await upload?.(r);
   return fail?response({error:fail},false):response({file:'folder/'+r.name})
  }
  if(url==='/api/post'){
   posts.push(JSON.parse(opt.body));
   const fail=await post?.();
   if(fail)return response({error:fail},false)
  }
  if(url==='/api/conversations'&&conversations)return response({items:conversations});
  return response({items:url==='/api/conversations'?[{key:'',name:'本人',mine:true},{key:'x',name:'只读',mine:false}]:[]})
 };
 const ctx={document,fetch,setTimeout(fn,delay){if(delay===2800)polls.push(fn)},clearTimeout(){},navigator:{language},location:{assign:url=>opened.push(url)},
  sessionStorage:management?{manager:'legacy-admin'}:{},
  localStorage:{getItem:k=>({banzi:'legacy-owner','banzi.community.token':'new-owner'})[k]},
  createImageBitmap:async()=>({width:35,height:70,close(){}}),crypto:{randomUUID:()=>String(++next)},
  Option:class{constructor(label,value){this.value=value}}};
 vm.runInNewContext(src+"\nglobalThis.openChat=(id,role='owner')=>{mid=id;data.role=role;render()};",ctx);
 await tick();
 const find=(tag,cls)=>work.all().find(n=>n.tag===tag&&(!cls||n.className===cls));
 const input=()=>find('textarea'),chips=()=>find('div','uploads').children;
 const send=()=>find('button','cta').onclick();
 const paste=async(files,{text='',target=input(),items=files,prevented=false,types=[],focus=target}={})=>{
  let blocked=0;
  const e={target,defaultPrevented:prevented,preventDefault(){blocked++;this.defaultPrevented=true},
   clipboardData:{files,types,getData:k=>k==='text/plain'?text:'',
    items:items.map(f=>({kind:'file',getAsFile:()=>f}))}};
  document.activeElement=focus;
  await Promise.all(events.map(fn=>fn(e)));
  return blocked
 };
 return {requests,posts,events,paste,input,chips,send,find,work,dialog,notice,document,Node,openChat:ctx.openChat,nodes,checks,opened,polls}
}
const threadId=c=>[8,4,4,4,12].map(n=>c.repeat(n)).join('-');
test('Codex shortcut follows only the current owner dialog and cannot fire from a stale menu',async()=>{
 const main=threadId('a'),child=threadId('b');
 const conversations=[
  {key:'',name:'Owner',mine:true,ownerChatKey:'owner',dialogs:[
   {key:'',title:'Main',busy:false,codexThread:main},
   {key:'extra',title:'Another',busy:false,codexThread:child}
  ]},
  {key:'x',name:'Guest',mine:false,dialogs:[{key:'',busy:false,codexThread:threadId('c')}]}
 ];
 const f=await fixture(null,null,{desktop:false,conversations});
 const shortcut=()=>f.work.querySelector('.open-codex');
 const original=shortcut();
 assert.equal(original.attrs['aria-label'],'在 Codex 打开');
 assert.deepEqual(f.opened,[]);
 await original.onclick();
 const menu=f.work.querySelector('.dialog-list');
 menu.value='extra';menu.onchange();await tick();
 await original.onclick();
 assert.deepEqual(f.opened,['codex://threads/'+main]);
 const current=shortcut();
 await current.onclick();
 const person=f.find('select');
 person.value='x';person.onchange();await tick();
 assert.equal(shortcut(),undefined);
 await current.onclick();
 assert.deepEqual(f.opened,['codex://threads/'+main,'codex://threads/'+child]);
 assert.equal(f.posts.length,0)
});
test('Codex shortcut rejects missing or malformed targets and disables active chats',async()=>{
 const item={key:'',title:'Chat',busy:false};
 const conversations=[{key:'',name:'Owner',mine:true,dialogs:[item]}];
 for(const id of [undefined,threadId('g'),threadId('a')+'/else',threadId('b')+'?x',[],42]){
  item.codexThread=id;
  const f=await fixture(null,null,{desktop:false,conversations});
  assert.equal(f.work.querySelector('.open-codex'),undefined)
 }
 item.codexThread=threadId('a');item.busy=true;
 const f=await fixture(null,null,{desktop:false,conversations,language:'en'});
 const busy=f.work.querySelector('.open-codex');
 assert.equal(busy.disabled,true);
 assert.match(busy.title,/Add details here or in Feishu/);
 await busy.onclick();
 conversations[0].dialogs=[{...item,busy:false}];
 f.polls.shift()();await tick();
 assert.deepEqual(f.opened,[]);
 const ready=f.work.querySelector('.open-codex');
 assert.equal(ready.disabled,false);
 assert.equal(ready.title,'Open in Codex');
 await ready.onclick();
 assert.deepEqual(f.opened,['codex://threads/'+item.codexThread]);
 assert.equal(f.posts.length,0)
});
test('an upgraded owner keeps the original login and can still send from the web without pairing',async()=>{
 const f=await fixture();
 assert.deepEqual(f.checks,['','legacy-owner']);
 assert.equal(f.nodes['#actor'].attrs['data-role'],'owner');
 assert.equal(f.find('div','composer').hidden,false);
 f.input().value='web-only';
 await f.send();
 assert.equal(f.posts[0].text,'web-only')
});
test('admin login is confined to the desktop and cannot open the chat tab',async()=>{
 const f=await fixture(null,null,{management:true});
 assert.deepEqual(f.checks,['','legacy-admin']);
 assert.equal(f.nodes['#actor'].attrs['data-role'],'management');
 assert.equal(f.nodes.nav.children[0].disabled,true);
 assert.equal(f.find('div','composer'),undefined);
 const separate=await fixture(null,null,{management:true,desktop:false});
 assert.deepEqual(separate.checks,['','new-owner']);
 assert.equal(separate.nodes['#actor'].attrs['data-role'],'owner');
 assert.equal(separate.find('div','composer').hidden,false)
});
test('standalone owners can upload without Feishu while teammate conversations stay read-only',async()=>{
 const f=await fixture(null,null,{desktop:false});
 assert.deepEqual(f.checks,['','new-owner']);
 assert.equal(await f.paste([image,pdf],{text:'整理附件'}),1);
 assert.equal(f.requests.length,2);
 const select=f.find('select');
 select.value='x';select.onchange();await tick();
 assert.equal(f.find('div','composer').hidden,true);
 assert.equal(await f.paste([pdf]),0);
 await f.send();
 assert.equal(f.requests.length,2);
 assert.equal(f.posts.length,0);
 const mine=f.find('select');
 mine.value='';mine.onchange();await tick();
 assert.equal(f.find('div','composer').hidden,false);
 await f.send();
 assert.equal(f.posts[0].mid,'a');
 assert.equal(f.posts[0].text,'整理附件');
 assert.deepEqual(f.posts[0].files,f.requests.map(r=>'folder/'+r.name))
});
test('plain text stays native; mixed pasted files are uploaded only once and never auto-sent',async()=>{
 const f=await fixture(),a=f.input();a.value='前后';a.selectionStart=a.selectionEnd=1;
 assert.equal(await f.paste([],{text:'正文'}),0);
 assert.equal(a.value,'前后');
 assert.equal(await f.paste([image,pdf],{text:'中\n文'}),1);
 assert.equal(a.value,'前中\n文后');
 assert.equal(f.requests.length,2);assert.equal(f.posts.length,0);
 assert.equal(f.requests[0].body,image);assert.match(f.requests[0].name,/^截图-.*\.png$/);
 assert.equal(f.requests[1].name,pdf.name);
 assert.equal(f.chips()[0].children[0].tag,'canvas');
 await f.chips()[1].onclick();assert.equal(f.chips().length,1);
 await f.send();
 assert.equal(f.posts[0].text,'前中\n文后');
 assert.deepEqual(f.posts[0].files,['folder/'+f.requests[0].name]);
 assert.equal(f.chips().length,0)
});
test('body and chat log accept files; items fallback, repeated renders, and file picker share the queue',async()=>{
 const f=await fixture();
 for(const id of ['b','a','b'])f.openChat(id);
 assert.equal(f.events.length,1);
 await f.paste([],{items:[pdf],target:f.document.body});
 await f.paste([image],{target:f.find('div','log')});
 const picker=f.find('input');picker.files=[pdf];await picker.onchange();
 assert.deepEqual(f.requests.map(r=>r.mid),['b','b','b']);
 assert.equal(f.posts.length,0);
 await f.send();assert.equal(f.posts[0].mid,'b');
 assert.equal(f.posts[0].files.length,3)
});
test('readonly conversation, dialog, other controls, stale composer and non-owner cannot paste attachments',async()=>{
 const f=await fixture();
 const area=f.input();
 for(const tag of ['input','textarea','select','button','a','dialog']){
  const target=new f.Node(tag);f.work.append(target);
  assert.equal(await f.paste([image],{target}),0)
 }
 f.dialog.open=true;assert.equal(await f.paste([image]),0);f.dialog.open=false;
 assert.equal(await f.paste([image],{prevented:true}),0);
 const menu=f.find('select');menu.value='x';menu.onchange();
 assert.equal(await f.paste([image],{target:f.document.body}),0);
 assert.equal(await f.paste([image],{target:area}),0);
 f.openChat('b');assert.equal(await f.paste([image],{target:area}),0);
 f.openChat('b','management');assert.equal(await f.paste([image]),0);
 assert.equal(f.requests.length,0)
});
test('late upload cannot be sent or leak to another user or member',async()=>{
 for(const swap of ['member','guest']){
  let release;const gate=new Promise(done=>release=done);
  const f=await fixture(()=>gate);
  const work=f.paste([image,pdf]);
  await f.send();assert.equal(f.posts.length,0);
  assert.match(f.notice.textContent,/还在上传/);
  if(swap==='member')f.openChat('b');
  else{const sel=f.find('select');sel.value='x';sel.onchange()}
  release();await work;
  assert.equal(f.requests.length,1);
  assert.equal(f.chips().length,0);assert.equal(f.posts.length,0)
 }
});
test('failed and empty files show errors; other files survive and can be sent',async()=>{
 const f=await fixture(r=>r.name===pdf.name?'上传中断':'');
 await f.paste([pdf,image]);assert.match(f.notice.textContent,/上传中断/);
 await f.paste([{...pdf,size:0}]);assert.match(f.notice.textContent,/文件为空/);
 assert.equal(await f.paste([],{types:['Files']}),0);assert.match(f.notice.textContent,/无法读取/);
 assert.equal(f.chips().length,1);
 await f.send();assert.equal(f.posts[0].files.length,1);
 assert.match(f.posts[0].files[0],/\.png$/)
});
test('removing an in-flight chip cannot restore it on completion',async()=>{
 let release;const gate=new Promise(done=>release=done);
 const f=await fixture(()=>gate),work=f.paste([image]);
 await f.chips()[0].onclick();release();await work;
 assert.equal(f.chips().length,0);await f.send();assert.equal(f.posts.length,0)
});
test('while sending, picked files and mixed paste belong only to the next draft',async()=>{
 let release;const gate=new Promise(resolve=>release=resolve),f=await fixture(null,()=>gate);
 await f.paste([pdf],{text:'上一条'});const posting=f.send();
 assert.equal(f.chips()[0].disabled,true);
 const picker=f.find('input');picker.files=[pdf];await picker.onchange();
 await f.paste([image],{text:'新内容'});
 assert.equal(f.chips().length,3);
 release();await posting;
 assert.equal(f.input().value,'新内容');
 assert.equal(f.chips().length,2);
 assert.deepEqual(f.posts[0].files,['folder/'+pdf.name]);
 assert.equal(f.posts[0].text,'上一条');
 await f.send();
 assert.equal(f.posts[1].text,'新内容');assert.equal(f.posts[1].files.length,2)
});
test('a failed send restores the draft and its removable attachments',async()=>{
 const f=await fixture(null,()=> '提交失败');
 await f.paste([image],{text:'保留草稿'});
 await f.send();
 assert.equal(f.input().value,'保留草稿');assert.equal(f.chips().length,1);
 assert.equal(f.chips()[0].disabled,false);assert.match(f.notice.textContent,/提交失败/);
 await f.send();assert.equal(f.posts[0].id,f.posts[1].id)
});
