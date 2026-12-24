'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const {Readable,PassThrough}=require('node:stream');
const {setTimeout:wait}=require('node:timers/promises');
const channelPath=require.resolve('../feishu.cjs');
const source=fs.readFileSync(channelPath,'utf8');
const channelRequire=require('node:module').createRequire(channelPath);
const image=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/qZkAAAAASUVORK5CYII=','base64');
const picture={tag:'img',image_key:'img_demo'};
const file=(bytes=image)=>({getReadableStream:()=>Readable.from([bytes])});
function event(id,type='image',body=picture,chat='oc_one'){
 return {chatType:'p2p',chatId:chat,senderId:'ou_test',senderType:'user',messageId:id,
  raw:{app_id:'cli_test',sender:{sender_type:'user',sender_id:{open_id:'ou_test'}},
   message:{chat_type:'p2p',message_id:id,chat_id:chat,message_type:type,content:JSON.stringify(body)}}};
}
async function fixture(t,{get=async()=>file(),dialogues=[],list,messageGet,deadline,timers,rawClient={},env={}}={}){
 const stage=fs.mkdtempSync(path.join(os.tmpdir(),'banzi-test-in-'));
 t.after(()=>{for(const f of fs.readdirSync(stage))fs.unlinkSync(path.join(stage,f));fs.rmdirSync(stage)});
 const events=[],requests=[],handlers={};
 let state='idle';
 const channel={connect:async()=>{state='connected'},disconnect:async()=>{state='idle'},
  getConnectionStatus:()=>({state}),on:(name,cb)=>{handlers[name]=cb},
  getAppInfo:async({userIdType})=>({ownerId:userIdType==='open_id'?'ou_test':'on_test'}),
  rawClient:{...rawClient,im:{v1:{messageResource:{get:async q=>{requests.push(q);return get(q)}},message:{list,get:messageGet}}}}};
 let policy;
 const modules={'@larksuite/channel':{createLarkChannel:opts=>{policy=opts.policy;return channel}},'node:readline':{createInterface:()=>({on(){}})}};
 const load=vm.compileFunction(source+'\nreturn run;',['require','process','setTimeout']);
 const run=load(n=>modules[n]||channelRequire(n),{env,stdin:null,stdout:{write:s=>events.push(JSON.parse(s))}},
  (fn,ms,...args)=>{timers?.push(ms);return setTimeout(fn,deadline??ms,...args)});
 await run({cmd:'connect',app:{client_id:'cli_test',client_secret:'test',user_info:{open_id:'ou_test'}},
  principal:'on_test',stage,dialogues});
 const until=async ready=>{for(let i=0;i<200;i++){if(ready())return;await wait(5)}assert.fail('expected a receive event')};
 return {stage,events,requests,until,run,policy,channel,push:m=>handlers.message(m),reconnect:()=>handlers.reconnected()};
}
test('a GitHub rich link carries the actual skill URL, never a spoofed label',async t=>{
 const f=await fixture(t);
 const href='https://github.com/example/guides/tree/main/sample-review';
 const send=(id,text,url)=>f.push(event(id,'post',{content:[[
  {tag:'text',text:'安装这个技能'},{tag:'a',text,href:url},{tag:'text',text:'绑定给Delta'}
 ]]}));
 await send('om_link','Skill guide',href);
 await send('om_spoof',href,'https://example.invalid/');
 await f.until(()=>f.events.filter(x=>x.type==='in').length===2);
 const [link,spoof]=f.events.filter(x=>x.type==='in');
 assert.equal(link.text.trim(),'安装这个技能 '+href+' 绑定给Delta');
 assert.ok(!spoof.text.includes('github.com'));
});
test('a cancelled update reconnects once and asks for fresh history cursors',async t=>{
 const f=await fixture(t);
 assert.equal((await f.run({cmd:'pauseInbound'})).paused,true);
 assert.equal(f.channel.getConnectionStatus().state,'idle');
 for(let i=0;i<2;i++)assert.equal((await f.run({cmd:'resumeInbound'})).resumed,true);
 assert.equal(f.channel.getConnectionStatus().state,'connected');
 assert.deepEqual(f.events,[{type:'reconnected'}]);
 await f.push(event('om_after','text',{text:'ok'}));
 assert.equal(f.events[1].message,'om_after');
});
test('retain verified direct and root message references in a DM',async t=>{
 const f=await fixture(t), first=event('om_direct','text',{text:'continue'});
 Object.assign(first.raw.message,{parent_id:'om_ack',root_id:'om_start'});
 await f.push(first);
 assert.equal(f.events[0].parent_id,'om_ack');
 assert.equal(f.events[0].root_id,'om_start');
 const second=event('om_invalid','text',{text:'next'});
 second.raw.message.parent_id='not-a-message';
 await f.push(second);
 assert.equal(Object.hasOwn(f.events[1],'parent_id'),false);
});
test('an ongoing download prevents disconnect',async t=>{
 let release;
 const blocked=new Promise(r=>release=r);
 const f=await fixture(t,{get:async()=>{await blocked;return file()}});
 const received=f.push(event('om_busy'));
 await f.until(()=>f.requests.length===1);
 assert.equal((await f.run({cmd:'pauseInbound'})).paused,false);
 assert.equal(f.channel.getConnectionStatus().state,'connected');
 release();await received;
 assert.deepEqual(f.events.map(e=>e.message),['om_busy']);
});
test('a flush invalidates the update immediately and delivers the file before the fence',async t=>{
 let release,settled=false;
 const blocked=new Promise(r=>release=r);
 const f=await fixture(t,{get:async()=>{await blocked;return file()}});
 const disconnect=f.channel.disconnect;
 f.channel.disconnect=async()=>{f.push(event('om_flush'));await disconnect()};
 const pause=f.run({cmd:'pauseInbound'}).then(v=>{settled=true;return v});
 await f.until(()=>f.requests.length===1);
 assert.equal(settled,false);
 assert.deepEqual(f.events,[{type:'updateActivity'}]);
 release();
 assert.equal((await pause).paused,true);
 assert.deepEqual(f.events.map(e=>e.message||e.type),['updateActivity','om_flush']);
});
test('a timeout resume cannot overtake a delayed disconnect',async t=>{
 let release;
 const blocked=new Promise(r=>release=r);
 const f=await fixture(t);
 const disconnect=f.channel.disconnect;
 f.channel.disconnect=async()=>{await blocked;await disconnect()};
 const pause=f.run({cmd:'pauseInbound'}),resume=f.run({cmd:'resumeInbound'});
 release();
 await Promise.all([pause,resume]);
 assert.equal(f.channel.getConnectionStatus().state,'connected');
 assert.deepEqual(f.events,[{type:'reconnected'}]);
});
test('desktop cannot pause the channel for an update',async t=>{
 const f=await fixture(t,{env:{BANZI_DESKTOP:'1'}});
 await assert.rejects(f.run({cmd:'pauseInbound'}));
 assert.equal(f.channel.getConnectionStatus().state,'connected');
});
test('the default channel accepts human DMs and ignores group or mismatched events', async t=>{
 const f=await fixture(t);
 assert.equal(f.policy.dmMode,'open');
 const m=event('om_coworker','text',{text:'Hello'});
 m.senderId=m.raw.sender.sender_id.open_id='ou_coworker';
 await f.push(m);
 assert.equal(f.events[0].from,'ou_coworker');
 assert.equal(f.events[0].name,'');
 await f.push({...m,chatType:'group'});
 assert.equal(f.events[1].type,'failure');
});
test('explicit owner-only mode and invalid flags reject guests before downloading media',async t=>{
 for(const value of ['0','true','yes','']){
  const f=await fixture(t,{env:{BANZI_ALLOW_GUESTS:value}});
  assert.equal(f.policy.dmMode,'allowlist');
  assert.deepEqual(f.policy.dmAllowlist,['ou_test']);
  const m=event('om_outsider');
  m.senderId=m.raw.sender.sender_id.open_id='ou_other';
  await f.push(m);
  assert.deepEqual(f.requests,[]);
  assert.deepEqual(f.events,[]);
  assert.deepEqual(await f.run({cmd:'access',from:'ou_other'}),{ok:false});
  await assert.rejects(f.run({cmd:'send',to:'ou_other',text:'no',token:'fake'}));
 }
});
test('plain image and localized rich text use the original message and support v2',async t=>{
 const f=await fixture(t);
 f.push(event('om_plain'));
 f.push(event('om_v1','post',{zh_cn:{content:[[picture]]}}));
 const body={content:[[{tag:'text',text:'legacy'}]],content_v2:[[{tag:'text',text:'current'},picture]]};
 for(const loc of ['en_us','ja_jp','fr_fr'])f.push(event('om_'+loc,'post',{[loc]:body}));
 f.push(event('om_md','post',{content:[[{tag:'md',text:'![photo](img_demo) ![not a key](https://example.invalid)'}]]}));
 await f.until(()=>f.events.length===6);
 for(const [i,e] of f.events.entries()){
  assert.equal(e.type,'in');assert.equal(e.files.length,1);
  assert.deepEqual(fs.readFileSync(path.join(f.stage,e.files[0])),image);
  assert.deepEqual(f.requests[i],{path:{message_id:e.message,file_key:'img_demo'},params:{type:'image'}});
 }
 assert.equal(f.events[2].text.trim(),'current');
});
test('reject mismatched sender, app, group, bot, invalid key and forwarded children',async t=>{
 const f=await fixture(t);
 const a=event('om_a');a.raw.app_id='cli_other';f.push(a);
 const b=event('om_b');b.raw.sender.sender_id.open_id='ou_other';f.push(b);
 f.push({...event('om_c'),chatType:'group'});
 f.push({...event('om_d'),senderIsBot:true});
 f.push(event('om_e','image',{image_key:'img_bad/../../name'}));
 f.push({...event('om_f','merge_forward',{}),resources:[{type:'image',fileKey:'img_demo'}]});
 await f.until(()=>f.events.length===6);
 assert.ok(f.events.every(e=>e.type==='failure'));assert.equal(f.requests.length,0);
});
test('a failed attachment removes all partial files and later messages still arrive',async t=>{
 const f=await fixture(t,{get:async q=>q.path.file_key==='img_bad'?file(Buffer.from('not an image')):file()});
 f.push(event('om_bad','post',{content:[[picture,{tag:'img',image_key:'img_bad'}]]}));
 f.push(event('om_good','text',{text:'later'}));
 await f.until(()=>f.events.length===2);
 assert.deepEqual(f.events.map(e=>e.type),['failure','in']);
 assert.equal(f.events[1].message,'om_good');assert.deepEqual(fs.readdirSync(f.stage),[]);
});
test('empty and interrupted streams leave no staged file',async t=>{
 const f=await fixture(t,{get:async q=>q.path.message_id==='om_empty'?file(Buffer.alloc(0)):{
  getReadableStream:()=>Readable.from((async function*(){yield image.subarray(0,8);throw Error('broken stream')})())
 }});
 f.push(event('om_empty'));f.push(event('om_broken'));
 await f.until(()=>f.events.length===2);
 assert.deepEqual(f.events.map(e=>e.type),['failure','failure']);
 assert.deepEqual(fs.readdirSync(f.stage),[]);
});
for(const phase of ['request','stream'])test(phase+' deadline isolates chats, preserves order and releases late streams',async t=>{
 const stalled=new PassThrough();let finish;
 const f=await fixture(t,{deadline:150,get:()=>phase==='request'?new Promise(r=>{finish=r}):{getReadableStream:()=>stalled}});
 f.push(event('om_wait'));
 f.push(event('om_queued','text',{text:'after'}));
 f.push(event('om_other','text',{text:'other'},'oc_two'));
 await f.until(()=>f.events.length===3);
 assert.deepEqual(f.events.map(e=>e.message||e.type),['om_other','failure','om_queued']);
 if(finish)finish({getReadableStream:()=>stalled});
 await f.until(()=>stalled.destroyed);
 assert.deepEqual(fs.readdirSync(f.stage),[]);
});
test('one denied history and one failed resource do not swallow later history',async t=>{
 const dialogues=['oc_denied','oc_ok'].map(chat=>({chat,from:'ou_test',seen:['om_seen'],at:1000}));
 const item=(id,type,content)=>({message_id:id,chat_id:'oc_ok',sender:{id:'ou_test',id_type:'open_id',sender_type:'user'},
  create_time:'1010',msg_type:type,body:{content:JSON.stringify(content)}});
 const f=await fixture(t,{dialogues,get:async()=>{throw Error('offline fixture')},
  list:async({params})=>params.container_id==='oc_denied'?{code:1}:{code:0,data:{items:[
   item('om_seen','image',picture),item('om_error','image',picture),
   {...item('om_later','text',{text:'ok'}),parent_id:'om_late_ack',root_id:'om_earlier'}]}}});
 await f.until(()=>f.events.length===3);
 assert.deepEqual(f.events.map(e=>e.type).sort(),['failure','in','incomplete']);
 assert.deepEqual(f.requests.map(q=>q.path.message_id),['om_error']);
 assert.equal(f.events.find(e=>e.type==='in').message,'om_later');
 assert.equal(f.events.find(e=>e.type==='in').parent_id,'om_late_ack');
 assert.equal(f.events.find(e=>e.type==='in').root_id,'om_earlier');
});
async function directory(t,{visible=true,blacklisted=visible===false,messageGet,openId='ou_guest',code=0,offline=false,pending,deadline,timers}={}){
 const calls=[];
 const checkWhiteBlackList=async q=>{
  calls.push(['visibility',q]);
  return {code:0,data:{user_visibility_list:[{user_id:q.data.user_ids[0],in_white_list:visible,in_black_list:blacklisted}]}};
 };
 const get=async q=>{
  calls.push(['contact',q]);
  if(offline)throw Error('directory offline');
  if(pending)return pending;
  return {code,data:{user:{open_id:openId,name:'示例',union_id:'on_guest',email:'private@example.invalid'}}};
 };
 const {run}=await fixture(t,{env:{BANZI_ALLOW_GUESTS:'1'},deadline,timers,messageGet,rawClient:{
  application:{v6:{applicationVisibility:{checkWhiteBlackList}}},
  contact:{v3:{user:{get}}}
 }});
 return {calls,owner:()=>run({cmd:'ownerName',from:'ou_not_the_owner'}),lookup:(from='ou_guest',args={})=>run({cmd:'displayName',from,...args}),
  access:(params={})=>run({cmd:'access',from:'ou_guest',...params})};
}
test('ownerName ignores caller IDs and checks the bound identity',async t=>{
 const f=await directory(t,{openId:'ou_test'});
 assert.deepEqual(await f.owner(),{from:'ou_test',name:'示例'});
 assert.deepEqual(f.calls,[['contact',{path:{user_id:'ou_test'},params:{user_id_type:'open_id'}}]]);
 await assert.rejects((await directory(t)).owner());
});
test('displayName checks this app and reads only the visible sender by open_id',async t=>{
 const {calls,lookup}=await directory(t);
 assert.deepEqual(await lookup(),{from:'ou_guest',name:'示例'});
 assert.deepEqual(calls,[
  ['visibility',{data:{user_ids:['ou_guest']},params:{user_id_type:'open_id'},path:{app_id:'cli_test'}}],
  ['contact',{path:{user_id:'ou_guest'},params:{user_id_type:'open_id'}}]
 ]);
});
test('displayName rejects invalid IDs before querying and invisible users before contact',async t=>{
 const {calls,lookup}=await directory(t,{visible:false});
 for(const id of ['on_guest','ou_','ou_guest/other','',null])await assert.rejects(lookup(id));
 assert.deepEqual(calls,[]);
 await assert.rejects(lookup());
 assert.deepEqual(calls.map(([kind])=>kind),['visibility']);
});
for(const [reason,options] of [
 ['mismatched open_id',{openId:'ou_other'}],
 ['contact error response',{code:99991672}],
 ['contact request failure',{offline:true}]
])test('displayName rejects '+reason,async t=>{
 const {calls,lookup}=await directory(t,options);
 await assert.rejects(lookup());
 assert.deepEqual(calls.map(([kind])=>kind),['visibility','contact']);
});
test('access can include the verified guest name with a single visibility check',async t=>{
 const {calls,access}=await directory(t);
 assert.deepEqual(await access({includeName:true}),{ok:true,from:'ou_guest',name:'示例'});
 assert.deepEqual(calls,[
  ['visibility',{data:{user_ids:['ou_guest']},params:{user_id_type:'open_id'},path:{app_id:'cli_test'}}],
  ['contact',{path:{user_id:'ou_guest'},params:{user_id_type:'open_id'}}]
 ]);
});
test('access never requests names without opt-in, for owners, malformed IDs or uncertain visibility',async t=>{
 const {calls,access}=await directory(t);
 for(const params of [{},{includeName:false},{includeName:'true'},{includeName:true,from:'ou_test'},
  {includeName:true,from:'ou_'},{includeName:true,from:'on_guest'},{includeName:true,from:'ou_guest/other'}]){
  assert.deepEqual(await access(params),{ok:true});
 }
 assert.ok(!calls.some(([kind])=>kind==='contact'));
 for(const visible of [false,null]){
  const denied=await directory(t,{visible});
  assert.deepEqual(await denied.access({includeName:true}),{ok:visible});
  assert.deepEqual(denied.calls.map(([kind])=>kind),['visibility']);
 }
});
test('access preserves confirmed visibility on contact mismatch, error or exception',async t=>{
 for(const options of [{openId:'ou_other'},{code:99991672},{offline:true}]){
  const {calls,access}=await directory(t,options);
  assert.deepEqual(await access({includeName:true}),{ok:true});
  assert.deepEqual(calls.map(([kind])=>kind),['visibility','contact']);
 }
});
test('access bounds the name lookup at 1500ms and ignores late failure',async t=>{
 let rejectLate;
 const pending=new Promise((_,reject)=>{rejectLate=reject});
 const timers=[];
 const {calls,access}=await directory(t,{pending,deadline:10,timers});
 assert.deepEqual(await access({includeName:true}),{ok:true});
 assert.deepEqual(timers,[1500]);
 assert.deepEqual(calls.map(([kind])=>kind),['visibility','contact']);
 rejectLate(Error('late directory error'));
 assert.deepEqual(await access(),{ok:true});
});

// External DMs are delivered without a directory entry. A verified incoming
// message must never become a standing grant for unrelated operations.
const dm={chat:'oc_same',message:'om_msg',at:123456};
const original={message_id:dm.message,chat_id:dm.chat,create_time:String(dm.at),
 sender:{id:'ou_guest',id_type:'open_id',sender_type:'user'},deleted:false,updated:false};
async function external(t,options={}){
 const reads=[];
 const f=await directory(t,{visible:false,blacklisted:false,messageGet:async q=>{
  reads.push(q);
  return {code:0,data:{items:[structuredClone(original)]}};
 },...options});
 return {...f,reads};
}
async function denied(request,why){
 const result=await request.catch(e=>{
  assert.match(e.message,/^(unverified|offline fixture)$/,why);
  return {ok:null};
 });
 assert.ok(result.ok===null||result.ok===false,why);
}
test('verified external DM admits only this sender and original message, never a bare access',async t=>{
 const {access,calls,reads}=await external(t);
 assert.equal((await access(dm)).ok,true);
 assert.equal(reads.length,1);
 assert.deepEqual(reads[0].path,{message_id:dm.message});
 assert.deepEqual(calls[0],['visibility',{data:{user_ids:['ou_guest']},params:{user_id_type:'open_id'},path:{app_id:'cli_test'}}]);
 for(const args of [{},{chat:dm.chat,at:dm.at},{message:dm.message,at:dm.at}]){
  await denied(access(args),'no proof without both chat and message');
 }
 assert.equal(reads.length,1);
});
test('only verified queued text can adopt an edit and replies pin the accepted revision',async t=>{
 const row={...original,chat_type:'p2p',msg_type:'text',updated:true,body:{content:JSON.stringify({text:'revised'})}};
 let item=row;
 const f=await external(t,{messageGet:async()=>({code:0,data:{items:[item]}})});
 await denied(f.access(dm),'no direct permission for arbitrary edited messages');
 assert.deepEqual(await f.access({...dm,readRevision:true}),{ok:true,direct:true,revision:'revised'});
 assert.deepEqual(await f.access({...dm,confirmedRevision:'revised'}),{ok:true,direct:true});
 await denied(f.access({...dm,confirmedRevision:'stale'}),'version changed');
 item={...row,chat_type:undefined};
 await denied(f.access({...dm,readRevision:true}),'unproven chat type');
 assert.equal((await f.access({...dm,readRevision:true,boundDirect:true})).revision,'revised');
 assert.equal((await f.access({...dm,confirmedRevision:'revised',boundDirect:true})).ok,true);
 item={...row,chat_type:'group'};
 await denied(f.access({...dm,readRevision:true,boundDirect:true}),'binding cannot override a group');
 for(const changed of [{deleted:true},{updated:null},{chat_type:'group'},{chat_id:'oc_other'},
    {sender:{...row.sender,id:'ou_other'}},{msg_type:'post'},{body:{content:'invalid'}},
    {body:{content:JSON.stringify({text:'  '})}}]){
   item={...row,...changed};
   await denied(f.access({...dm,readRevision:true}),'bad revision proof');
 }
});
test('personal DM name synchronization keeps message proof, including when contact access is unavailable',async t=>{
 const f=await external(t);
 assert.deepEqual(await f.access({...dm,includeName:true}),
  {ok:true,direct:true,from:'ou_guest',name:'示例'});
 assert.deepEqual(await f.lookup('ou_guest',dm),{from:'ou_guest',name:'示例'});
 await assert.rejects(f.lookup('ou_guest'));
 await assert.rejects(f.lookup('ou_guest',{...dm,message:'om_bad'}));
 assert.equal(f.calls.filter(([method])=>method==='contact').length,2);
 const offline=await external(t,{offline:true});
 assert.deepEqual(await offline.access({...dm,includeName:true}),{ok:true,direct:true});
});
test('personal DMs fall back to the verified sender name only after a failed contact lookup',async t=>{
 const reads=[];
 const messageGet=async q=>{
  reads.push(q);
  const item=structuredClone(original);
  if(q.params.with_sender_name)item.sender.sender_name='  示例昵称 ';
  return {code:0,data:{items:[item]}};
 };
 const f=await external(t,{code:41050,messageGet});
 const person={from:'ou_guest',name:'示例昵称'};
 assert.deepEqual(await f.access({...dm,includeName:true}),{ok:true,direct:true,...person});
 assert.deepEqual(await f.lookup('ou_guest',dm),person);
 const proof={path:{message_id:dm.message},params:{user_id_type:'open_id'}};
 const named={...proof,params:{...proof.params,with_sender_name:true}};
 assert.deepEqual(reads,[proof,named,proof,named]);
 reads.length=0;
 const listed=await directory(t,{offline:true,messageGet});
 assert.deepEqual(await listed.access({...dm,includeName:true}),{ok:true,...person});
 assert.deepEqual(await listed.access(dm),{ok:true});
 await assert.rejects(listed.lookup('ou_guest',{...dm,at:0}));
 assert.deepEqual(reads,[named]);
});
test('optional sender name must match the original DM and cannot invalidate confirmed access',async t=>{
 const sender={...original.sender,sender_name:'示例昵称'};
 const named={...original,sender};
 let report;
 const f=await external(t,{offline:true,messageGet:async q=>{
  if(!q.params.with_sender_name)return {code:0,data:{items:[original]}};
  if(!report)throw Error('offline fixture');
  return report;
 }});
 const changed=[{message_id:'om_wrong'},{chat_id:'oc_wrong'},{chat_type:'group'},{create_time:'123457'},
  {deleted:true},{updated:true},...['id','id_type','sender_type','sender_name'].map(key=>({sender:{...sender,[key]:' '}}))];
 const replies=changed.map(change=>({code:0,data:{items:[{...named,...change}]}}));
 replies.push({code:0,data:{items:[named,named]}},{code:1,data:{items:[named]}},null);
 for(report of replies){
  assert.deepEqual(await f.access({...dm,includeName:true}),{ok:true,direct:true});
  await assert.rejects(f.lookup('ou_guest',dm));
 }
});
test('an explicit blacklist overrides external DM evidence and even a matching whitelist',async t=>{
 for(const visible of [false,true]){
  const {access,reads,calls}=await external(t,{visible,blacklisted:true});
  assert.equal((await access({...dm,includeName:true})).ok,false);
  assert.deepEqual(calls.map(([kind])=>kind),['visibility']);
  assert.deepEqual(reads,[]);
 }
});
test('external DMs fail closed on ambiguous membership and incomplete proof',async t=>{
 for(const flags of [{visible:null},{blacklisted:null}]){
  const {access}=await external(t,flags);
  await denied(access(dm),JSON.stringify(flags));
 }
 const {access}=await external(t);
 await denied(access({...dm,at:0}),'no valid delivery time');
 await denied(access({...dm,at:dm.at+1}),'mismatched delivery time');
});
test('external DM verification rejects wrong identity, stale content and failed lookups',async t=>{
 const sender=changes=>({sender:{...original.sender,...changes}});
 const changed=[{message_id:'om_other'},{chat_id:'oc_other'},sender({id:'ou_other'}),
  sender({id_type:'union_id'}),sender({sender_type:'app'}),{sender:null},
  {deleted:true},{updated:true},{create_time:'123457'},{create_time:null},{chat_type:'group'}];
 const replies=changed.map(item=>({code:0,data:{items:[{...original,...item}]}}));
 replies.push({code:0,data:{items:[]}},{code:1,data:{items:[original]}},null);
 let response;
 const {access}=await external(t,{messageGet:async()=>{
  if(!response)throw Error('offline fixture');
  return response;
 }});
 for(response of replies)await denied(access(dm),JSON.stringify(response));
});
test('reconnect takes new host cursors, drops stale pages, duplicates and non-DMs',async t=>{
 const row=(id,args={})=>({message_id:id,chat_id:'oc_new',
  sender:{id:'ou_test',id_type:'open_id',sender_type:'user'},create_time:'2110',
  msg_type:'text',body:{content:'{"text":"ok"}'},...args});
 const requests=[];
 const f=await fixture(t,{list:async({params})=>{
  requests.push(params);
  return {code:0,data:{items:[row('om_skip'),row('om_group',{chat_type:'group'}),
   row('om_missing',{create_time:undefined}),row('om_new'),row('om_new')],has_more:true,page_token:'same'}};
 }});
 f.reconnect();
 assert.deepEqual(f.events,[{type:'reconnected'}]);
 assert.equal(requests.length,0);
 await f.run({cmd:'recover',dialogues:[{chat:'oc_new',from:'ou_test',at:2000,seen:['om_skip']}]});
 await f.until(()=>f.events.length===3);
 assert.deepEqual(f.events.map(e=>e.message??e.type),['reconnected','om_new','incomplete']);
 assert.deepEqual(requests.map(q=>[q.container_id,q.start_time]),[['oc_new','2'],['oc_new','2']]);
});
