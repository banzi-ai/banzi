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
async function fixture(t,{get=async()=>file(),dialogues=[],list,messageGet,deadline,timers,rawClient={},env={},verifyOnly=false,appId='cli_test'}={}){
 const stage=fs.mkdtempSync(path.join(os.tmpdir(),'banzi-test-in-'));
 t.after(()=>{for(const f of fs.readdirSync(stage))fs.unlinkSync(path.join(stage,f));fs.rmdirSync(stage)});
 const events=[],requests=[],handlers={};
 let state='idle';
 const channel={connect:async()=>{assert.ok(!verifyOnly);state='connected'},disconnect:async()=>{state='idle'},
  getConnectionStatus:()=>({state}),on:(name,cb)=>{assert.ok(!verifyOnly);handlers[name]=cb},
  getAppInfo:async({userIdType})=>({ownerId:userIdType==='open_id'?'ou_test':'on_test'}),
  rawClient:{...rawClient,im:{v1:{messageResource:{get:async q=>{requests.push(q);return get(q)}},message:{list,get:messageGet}}}}};
 let policy;
 const modules={'@larksuite/channel':{createLarkChannel:opts=>{policy=opts.policy;return channel}},'node:readline':{createInterface:()=>({on(){}})}};
 const load=vm.compileFunction(source+'\nreturn run;',['require','process','setTimeout']);
 const run=load(n=>modules[n]||channelRequire(n),{env,stdin:null,stdout:{write:s=>events.push(JSON.parse(s))}},
  (fn,ms,...args)=>{timers?.push(ms);return setTimeout(fn,deadline??ms,...args)});
 await run({cmd:verifyOnly?'verify':'connect',app:{client_id:appId,client_secret:'test',user_info:{open_id:'ou_test'}},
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
test('the default channel accepts human DMs and rejects mismatched events', async t=>{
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
function groupMessage(body={text:'@_user_1 sample'},from='ou_test'){
 const m=event('om_mention',body.text?'text':'post',body,'oc_room');
 m.senderId=m.raw.sender.sender_id.open_id=from;
 m.chatType=m.raw.message.chat_type='group';
 m.mentionedBot=true;m.mentionAll=false;m.senderIsBot=false;
 m.mentions=[{key:'@_user_1',openId:'ou_bot',isBot:true}];
 m.raw.message.mentions=[{key:'@_user_1',id:{open_id:'ou_bot'},mentioned_type:'bot'}];
 m.raw.message.create_time='12345';
 return m;
}
async function groupFixture(t,m,opts={}){
 const sent=[],creates=[],lookups=[];
 const f=await fixture(t,{...opts,rawClient:{application:{v6:{applicationVisibility:{
  checkWhiteBlackList:async()=>({code:0,data:{user_visibility_list:[
   {user_id:'ou_guest',in_white_list:false,in_black_list:!!opts.block}]}})
 }}}}});
 const p=m.raw.message,im=f.channel.rawClient.im.v1;
 f.channel.getBotIdentity=()=>{
  if(opts.verifyOnly)throw Object.assign(new Error('no websocket'),{code:'not_connected'});
  return {openId:'ou_bot'};
 };
 im.chat={get:async q=>{lookups.push(q);return {code:0,data:{name:'Room A',chat_mode:'group'}}}};
 const item={message_id:p.message_id,chat_id:p.chat_id,create_time:p.create_time,
  msg_type:p.message_type,body:{content:p.content},deleted:false,updated:false,
  sender:{sender_type:'user',id_type:'open_id',id:m.senderId,sender_name:'Sample user'}};
 im.message.get=async q=>{
  assert.deepEqual(q.path,{message_id:'om_mention'});
  return {code:0,data:{items:[item]}};
 };
 im.message.reply=async q=>{sent.push(q);return {code:0,data:{message_id:'om_ok',chat_id:'oc_room'}}};
 im.message.create=async q=>creates.push(q);
 const scope=()=>({group:true,groupProof:f.events[0].groupProof,chat:'oc_room',message:'om_mention',at:12345});
 return {...f,sent,creates,lookups,item,scope};
}
test('a verified mention alone reaches the original group once, even in a rich post',async t=>{
 for(const [body,lang] of [
  [{text:'@_user_1'},'zh'],
  [{text:' @_user_1 \n\u3000'},'en'],
  [{text:'@_user_1 @_user_1'},'zh'],
  [{content:[[{tag:'at',user_id:'ou_bot'}]]},'zh'],
  [{zh_cn:{content_v2:[[{tag:'md',text:'<at user_id="ou_bot"></at> '}]]}},'en']
 ]){
  const m=groupMessage(body,'ou_guest'),f=await groupFixture(t,m,{env:{BANZI_LANG:lang}});
  await f.push(m);
  assert.equal(f.events.length,1);
  const [row]=f.events;
  assert.equal(row.type,'in');
  assert.equal(row.mentionOnly,true);
  assert.equal(row.text,lang==='en'?'[Mentioned you without a question]':'[仅 @ 了你，未附问题]');
  assert.deepEqual(row.files,[]);
  assert.equal(row.groupQuote,undefined);
  const read={cmd:'access',from:m.senderId,...f.scope()};
  assert.equal((await f.run(read)).ok,true);
  const reply={cmd:'send',to:m.senderId,...f.scope(),text:'Hello',token:'test'};
  assert.equal((await f.run(reply)).state,'飞书已接受');
  assert.deepEqual(f.sent.map(q=>q.path.message_id),['om_mention']);
  f.item.body.content=JSON.stringify({text:'@_user_1 different'});
  assert.equal((await f.run(read)).ok,false);
 }
});
test('the mention-only fallback excludes empty DMs, invalid mentions, quotes and attachments',async t=>{
 const ping=groupMessage({text:'@_user_1'}),f=await groupFixture(t,ping);
 for(const edit of [
  m=>{m.mentionedBot=false},m=>{m.mentionAll=true},m=>{m.senderIsBot=true},
  m=>{m.raw.message.content='{"text":" "}'},m=>{m.raw.message.content='{"text":"@_all"}'},
  m=>{m.raw.message.mentions[0].id.open_id='ou_else'},m=>{m.raw.message.parent_id='bad'}
 ]){
  const m=structuredClone(ping);edit(m);await f.push(m);
 }
 await f.push(event('om_empty','text',{text:'  '}));
 assert.equal(f.events.some(r=>r.type==='in'),false);
 assert.deepEqual(f.lookups,[]);
 const quote=structuredClone(ping);quote.raw.message.parent_id='om_previous';
 const quoted=await groupFixture(t,quote);await quoted.push(quote);
 assert.equal(quoted.events[0].text,'[引用群消息]');
 assert.equal(quoted.events[0].groupQuote.message,'om_previous');
 assert.equal(quoted.events[0].mentionOnly,undefined);
 const photo=groupMessage({content:[[{tag:'at',user_id:'ou_bot'},picture]]});
 const media=await groupFixture(t,photo);await media.push(photo);
 assert.equal(media.events[0].files.length,1);
 assert.equal(media.events[0].text,'');
 assert.equal(media.events[0].mentionOnly,undefined);
});
test('a verify-only group check resolves this bot without a websocket, including current app-id mentions',async t=>{
 const m=groupMessage(undefined,'ou_guest'),live=await groupFixture(t,m),calls=[];
 await live.push(m);
 const f=await groupFixture(t,m,{verifyOnly:true});
 f.channel.rawClient.request=async options=>{calls.push(options);return {code:0,bot:{open_id:'ou_bot'}}};
 const read={cmd:'access',from:m.senderId,...live.scope()};
 assert.deepEqual(await f.run(read),{ok:true,group:true});
 f.item.mentions=[{key:'@_user_1',id:'cli_test',id_type:'app_id'}];
 f.item.updated=true;
 assert.deepEqual(await f.run(read),{ok:true,group:true});
 const send={cmd:'send',to:m.senderId,...live.scope(),text:'Answer',token:'test'};
 assert.equal((await f.run(send)).state,'飞书已接受');
 assert.deepEqual(calls,Array(3).fill({url:'/open-apis/bot/v3/info',method:'GET'}));
 assert.equal(f.channel.getConnectionStatus().state,'idle');
 assert.deepEqual(f.events,[]);
 assert.deepEqual(f.sent.map(r=>r.path.message_id),['om_mention']);
 assert.equal((await f.run({cmd:'access',from:'ou_test'})).ok,true);
 assert.equal(calls.length,3);
 f.channel.rawClient.request=async()=>({bot:{open_id:'ou_other'}});
 assert.equal((await f.run({...read,botId:'ou_bot'})).ok,false);
 assert.equal((await f.run({...send,botId:'ou_bot'})).state,'已停止');
 assert.equal(f.sent.length,1);
});
test('verify-only checks reject a failed identity lookup, forged identity, recall, wrong author or revoked access',async t=>{
 const m=groupMessage(undefined,'ou_guest'),live=await groupFixture(t,m);
 await live.push(m);
 const read={cmd:'access',from:m.senderId,...live.scope(),botId:'ou_bot'};
 const send={cmd:'send',to:m.senderId,...live.scope(),botId:'ou_bot',text:'Answer',token:'test'};
 const f=await groupFixture(t,m,{verifyOnly:true});
 for(const response of [null,{}, {code:1,bot:{open_id:'ou_bot'}},{bot:{open_id:'bad'}},
     {bot:{open_id:'ou_bot',app_id:'cli_other'}},{bot:{open_id:'ou_other'}}]){
  f.channel.rawClient.request=async()=>response;
  assert.notEqual((await f.run(read)).ok,true);
  assert.equal((await f.run(send)).state,'已停止');
 }
 f.channel.rawClient.request=async()=>{throw Error('offline')};
 assert.equal((await f.run(read)).ok,null);
 f.channel.rawClient.request=async()=>({bot:{open_id:'ou_bot'}});
 f.item.deleted=true;
 assert.equal((await f.run(read)).ok,false);
 f.item.deleted=false;f.item.sender.id='ou_else';
 assert.equal((await f.run(send)).state,'已停止');
 f.item.sender.id=m.senderId;
 assert.equal((await f.run({...read,groupProof:'0'.repeat(64)})).ok,false);
 assert.equal((await f.run(read)).ok,true);
 const denied=await groupFixture(t,m,{verifyOnly:true,block:true});
 denied.channel.rawClient.request=f.channel.rawClient.request;
 assert.equal((await denied.run(read)).ok,false);
 assert.deepEqual(f.sent,[]);
});
test('an available connected identity is authoritative and stale identity lookups cannot survive re-verification',async t=>{
 const m=groupMessage(),live=await groupFixture(t,m);
 await live.push(m);
 const read={cmd:'access',from:m.senderId,...live.scope()};
 let count=0;
 live.channel.rawClient.request=async()=>{count++;return {bot:{open_id:'ou_bot'}}};
 assert.equal((await live.run(read)).ok,true);
 live.channel.getBotIdentity=()=>({openId:'ou_other'});
 assert.equal((await live.run(read)).ok,false);
 assert.equal(count,0);
 const f=await groupFixture(t,m,{verifyOnly:true});
 f.channel.rawClient.request=async()=>{
  await f.run({cmd:'verify',app:{client_id:'cli_test',client_secret:'test',user_info:{open_id:'ou_test'}}});
  return {bot:{open_id:'ou_bot'}};
 };
 assert.notEqual((await f.run(read)).ok,true);
 assert.equal((await f.run(read)).ok,false);
});
test('a group mention is bound to its bot, original message, author and room after reconnect',async t=>{
 const m=groupMessage(undefined,'ou_guest'),f=await groupFixture(t,m);
 assert.equal(f.policy.requireMention,true);
 assert.equal(f.policy.respondToMentionAll,false);
 assert.equal(f.policy.groupAllowlist,undefined);
 await f.push(m);
 const [row]=f.events;
 assert.equal(row.group,true);assert.equal(row.groupName,'Room A');
 assert.deepEqual(f.lookups,[{path:{chat_id:'oc_room'}}]);
 assert.equal(row.text,'sample');assert.match(row.groupProof,/^[0-9a-f]{64}$/);
 assert.equal(row.mediaProof,undefined);
 const other=await groupFixture(t,m);
 const read={cmd:'access',from:m.senderId,...f.scope()};
 const send={cmd:'send',to:m.senderId,text:'已读',token:'ack',...f.scope()};
 assert.deepEqual(await other.run(read),{ok:true,group:true});
 assert.deepEqual(await other.run({...read,includeName:true}),{ok:true,group:true,from:'ou_guest',name:'Sample user'});
 assert.equal((await other.run(send)).state,'飞书已接受');
 assert.equal((await other.run({...send,text:'**Ready**',token:'answer'})).state,'飞书已接受');
 assert.deepEqual(other.sent.map(q=>[q.path.message_id,q.data.msg_type,q.data.receive_id]),
  [['om_mention','text',undefined],['om_mention','post',undefined]]);
 for(const change of [{groupProof:'a'.repeat(64)},{groupProof:undefined},{chat:'oc_different'},
    {at:54321},{message:undefined},{group:undefined},{boundDirect:true},{referralAvatar:'01'}]){
  assert.equal((await other.run({...send,...change})).state,'已停止');
 }
 assert.equal((await other.run({...send,to:'ou_test'})).state,'已停止');
 for(const change of [{deleted:true},{updated:true},{chat_type:'p2p'},{chat_id:'oc_else'},
   {sender:{...other.item.sender,id:'ou_test'}},{body:{content:'{"text":"changed"}'}},
   {mentions:[{key:'@_user_1',id:'ou_another',id_type:'open_id'}]}]){
  const prev={...other.item};Object.assign(other.item,change);
  assert.equal((await other.run(read)).ok,false);
  for(const k of Object.keys(change))delete other.item[k];
  Object.assign(other.item,prev);
 }
 other.channel.getBotIdentity=()=>({openId:'ou_other_bot'});
 assert.equal((await other.run(read)).ok,false);
 assert.equal((await (await groupFixture(t,m,{block:true})).run(read)).ok,false);
 assert.deepEqual(other.creates,[]);assert.equal(other.sent.length,2);
});
function botPing(body){
 const m=groupMessage(body,'ou_peer');
 m.senderType=m.raw.sender.sender_type='bot';
 m.senderIsBot=true;
 return m;
}
const peerTarget={appId:'cli_helper',openId:'ou_helper',name:'Helper'};
async function outboundPeer(t){
 const m=groupMessage(),f=await groupFixture(t,m);
 await f.push(m);
 const send={cmd:'send',to:m.senderId,...f.scope(),token:'reply1',text:'Check **this**',peerTarget};
 const bots=[{id:'ou_helper',name:'Helper',isBot:true,idType:'open_id'}];
 f.channel.getChatBots=async(chat,opts)=>{
  assert.equal(chat,'oc_room');assert.equal(opts.force,true);
  return bots;
 };
 const messages=f.channel.rawClient.im.v1.message,source=messages.get;
 const sent={...f.item,message_id:'om_ok',mentions:[{key:'@_user_1',id_type:'app_id',id:'cli_helper'}]};
 messages.get=q=>q.path.message_id==='om_ok'?{code:0,data:{items:[sent]}}:source(q);
 const post=i=>JSON.parse(f.sent[i].data.content).zh_cn.content.flat();
 return {...f,bots,send,messages,post,posted:sent};
}
test('peer identity checks the actual app and its own membership of that group',async t=>{
 const f=await groupFixture(t,groupMessage()),cmd={cmd:'peerIdentity',chat:'oc_room',appId:'cli_test'};
 const membership={code:0,data:{is_in_chat:true}};
 f.channel.rawClient.im.v1.chatMembers={isInChat:async q=>{
  assert.deepEqual(q.path,{chat_id:'oc_room'});return membership;
 }};
 assert.deepEqual(await f.run(cmd),{appId:'cli_test',chat:'oc_room',openId:'ou_bot'});
 for(const change of [{chat:'ou_foreign'},{appId:'cli_other'}])
  await assert.rejects(f.run({...cmd,...change}));
 membership.data.is_in_chat=false;
 f.channel.getChatBots=async()=>[{id:'ou_bot',idType:'open_id',isBot:true}];
 await assert.rejects(f.run(cmd));
 membership.code=99991672;
 assert.equal((await f.run(cmd)).openId,'ou_bot');
 f.channel.getChatBots=async()=>[];
 await assert.rejects(f.run(cmd));
});
test('native peer at signs the original reply once, preserving Markdown and escaped examples',async t=>{
 const f=await outboundPeer(t);
 const text='Check **this**\n<at user_id="all">All</at>\n'+'long '.repeat(7000);
 assert.deepEqual(await f.run({...f.send,text}),{state:'飞书已接受',receipt:'om_ok',mention:'verified'});
 assert.equal(f.sent.length,2);
 assert.equal(f.creates.length,0);
 assert.deepEqual(f.post(0)[0],{tag:'at',user_id:'ou_helper'});
 assert.match(f.post(0)[1].text,/Check \*\*this\*\*/);
 assert.ok(!f.post(0)[1].text.includes('<at'));
 assert.deepEqual(f.post(1).map(p=>p.tag),['md']);
 assert.ok(f.sent.every(q=>q.path.message_id==='om_mention'&&Buffer.byteLength(q.data.content)<=30*1024));
 assert.equal(f.sent[0].data.uuid,'reply1');
 assert.notEqual(f.sent[1].data.uuid,'reply1');
});
test('app-scoped Open ID uses the matching original mention slot as seen by the sender',async t=>{
 const f=await outboundPeer(t);
 f.bots[0].id='ou_scoped';
 const anchor={...f.item,message_id:'om_anchor'},previous=f.messages.get;
 const peer={...peerTarget,anchor:anchor.message_id};
 f.messages.get=q=>{
  if(q.path.message_id!==anchor.message_id)return previous(q);
  const typed=q.params?.user_id_type==='open_id';
  const mentions=[{key:'@_user_1',id:'ou_else',id_type:'open_id'},
   {key:'@_user_2',id_type:typed?'app_id':'open_id',id:typed?'cli_helper':'ou_scoped'}];
  return {code:0,data:{items:[{...anchor,mentions}]}};
 };
 assert.equal((await f.run({...f.send,peerTarget:peer})).mention,'verified');
 assert.deepEqual(f.post(0)[0],{tag:'at',user_id:'ou_scoped'});
 for(const change of [{chat_id:'oc_other'},{updated:true},{deleted:true}]){
  const orig={...anchor};Object.assign(anchor,change);
  assert.equal((await f.run({...f.send,peerTarget:peer})).mention,'unavailable');
  assert.deepEqual(f.post(f.sent.length-1).map(p=>p.tag),['md']);
  Object.assign(anchor,orig);
 }
});
test('a native post from one bot reaches the second as a verified peer request',async t=>{
 const a=await outboundPeer(t);
 await a.run(a.send);
 const sent=JSON.parse(a.sent[0].data.content);
 const m=botPing(sent);
 m.raw.app_id='cli_helper';
 m.mentions[0].openId=m.raw.message.mentions[0].id.open_id='ou_helper';
 const b=await groupFixture(t,m,{appId:'cli_helper'});
 b.channel.getBotIdentity=()=>({openId:'ou_helper'});
 b.item.sender={sender_type:'app',id_type:'app_id',id:'cli_test'};
 b.item.mentions=[{key:'@_user_1',id_type:'app_id',id:'cli_helper'}];
 await b.push(m);
 assert.equal(b.events.length,1);
 assert.equal(b.events[0].botMention,true);
 assert.equal(b.events[0].text,a.send.text);
 const proof=await b.run({cmd:'access',from:m.senderId,...b.scope(),botMention:true,includeName:true});
 assert.equal(proof.ok,true);
 assert.equal(proof.senderApp,'cli_test');
 assert.equal(b.sent.length,0);
});
test('a copied name, removed bot, ambiguous roster or lookup failure cannot ping anyone',async t=>{
 for(const change of [
  f=>{f.bots[0].id='ou_else'},f=>{f.bots.length=0},f=>{f.bots.push({...f.bots[0]})},
  f=>{f.bots[0].isBot=false},f=>{f.channel.getChatBots=async()=>{throw Error('denied')}},
  f=>{f.send.peerTarget={...peerTarget,appId:'cli_test'}}
 ]){
  const f=await outboundPeer(t);change(f);
  assert.equal((await f.run(f.send)).mention,'unavailable');
  assert.deepEqual(f.post(0).map(p=>p.tag),['md']);
  assert.match(f.post(0)[0].text,/未发出/);
  assert.equal(f.sent.length,1);
 }
});
test('peer at never crosses to a DM, a receipt, a file or another bot reply',async t=>{
 const f=await outboundPeer(t);
 for(const change of [{group:false},{text:'已读'},{text:'Read'},{file:'p'},{botMention:true}]){
  assert.equal((await f.run({...f.send,...change})).state,'已停止');
 }
 assert.equal((await f.run({cmd:'send',to:'ou_test',text:'Hi',peerTarget,token:'k'})).state,'已停止');
 assert.deepEqual(f.sent,[]);assert.deepEqual(f.creates,[]);
 const m=botPing(),b=await groupFixture(t,m);
 await b.push(m);
 b.item.sender={sender_type:'app',id_type:'app_id',id:'cli_peer'};
 const read={cmd:'access',from:m.senderId,...b.scope(),botMention:true,includeName:true};
 const proof=await b.run(read);
 assert.equal(proof.ok,true);
 assert.equal((await b.run({...f.send,to:m.senderId,botMention:true,senderApp:proof.senderApp,
   groupProof:proof.groupProof})).state,'已停止');
 assert.deepEqual(b.sent,[]);
});
test('a recalled human request stops the send and a missing post-read never resends',async t=>{
 const f=await outboundPeer(t);
 f.channel.getChatBots=async()=>{f.item.deleted=true;return f.bots};
 assert.equal((await f.run(f.send)).state,'已停止');
 assert.equal(f.sent.length,0);
 const b=await outboundPeer(t);
 b.posted.mentions=[];
 assert.equal((await b.run(b.send)).mention,'unconfirmed');
 assert.equal(b.sent.length,1);
});
test('a peer bot needs a native mention, a matching app author and a room-bound proof on every reply',async t=>{
 const m=botPing(),f=await groupFixture(t,m,{block:true});
 await f.push(m);
 const row=f.events[0];
 assert.equal(row.type,'in');assert.equal(row.botMention,true);
 assert.equal(row.from,'ou_peer');assert.equal(row.text,'sample');
 assert.equal(f.policy.botLoopGuard.enabled,true);
 assert.equal(f.policy.botLoopGuard.scope,'chat');
 assert.equal(f.policy.botLoopGuard.onTrip,'reject');
 const read={cmd:'access',from:row.from,...f.scope(),botMention:true,includeName:true};
 for(const s of [f.item.sender,{id:'cli_test'},{id:'ou_peer'},{id:'cli_peer',id_type:'open_id'}]){
  f.item.sender={sender_type:'app',id_type:'app_id',...s};
  assert.equal((await f.run(read)).ok,false);
 }
 f.item.sender={sender_type:'app',id_type:'app_id',id:'cli_peer',sender_name:'Owner'};
 f.item.mentions=[{key:'@_user_1',id:'cli_test',id_type:'app_id'}];
 const result=await f.run(read);
 assert.equal(result.ok,true);assert.equal(result.senderApp,'cli_peer');
 assert.equal(result.name,undefined);assert.notEqual(result.groupProof,row.groupProof);
 const pinned={...f.scope(),botMention:true,senderApp:result.senderApp,groupProof:result.groupProof};
 const send={cmd:'send',to:row.from,...pinned,text:'已读',token:'ack'};
 for(const change of [{groupProof:row.groupProof},{senderApp:'cli_another'},{botMention:false},
   {to:'ou_test'},{to:'ou_other'},{chat:'oc_other'},{message:undefined},{group:undefined}]){
  assert.equal((await f.run({...send,...change})).state,'已停止');
 }
 assert.equal((await f.run(send)).state,'飞书已接受');
 f.item.sender.id='cli_replaced';
 assert.equal((await f.run(send)).state,'已停止');
 assert.equal(f.sent.length,1);assert.equal(f.sent[0].path.message_id,'om_mention');
 assert.equal(f.creates.length,0);
});
test('bot events never become private chats, @all, self messages or spoofed mentions',async t=>{
 const m=botPing(),f=await groupFixture(t,m);
 for(const edit of [x=>{x.mentionedBot=false},x=>{x.mentionAll=true},x=>{x.senderIsBot=false},
  x=>{x.senderType='user'},x=>{x.raw.sender.sender_type='user'},
  x=>{x.senderId=x.raw.sender.sender_id.open_id='ou_bot'},
  x=>{x.senderId=x.raw.sender.sender_id.open_id='ou_test'},
  x=>{x.chatType=x.raw.message.chat_type='p2p'},x=>{x.raw.message.mentions=[]},
  x=>{x.raw.message.content='{"text":"@Helper"}'}]){
  const copy=structuredClone(m);edit(copy);await f.push(copy);
 }
 assert.equal(f.events.some(e=>e.type==='in'),false);
 const other=await groupFixture(t,m,{env:{BANZI_ALLOW_GUESTS:'0'}});
 await other.push(m);assert.deepEqual(other.events,[]);
});
function mentionMany(m){
 const rows=[
  ['ou_agent','Helper','bot'],['ou_bot','Here','bot'],
  ['ou_person','Alex','user'],['ou_bot','Here','bot']
 ];
 m.raw.message.mentions=rows.map(([open_id,name,mentioned_type],i)=>
  ({key:'@_user_'+(i+1),id:{open_id},name,mentioned_type}));
 m.mentions=m.raw.message.mentions.map(({key,id,name})=>
  ({key,name,openId:id.open_id,isBot:id.open_id==='ou_bot'}));
 return m;
}
test('a group post addressed to several bots and a person runs once per named bot',async t=>{
 for(const body of [
  {text:'@_user_1 @_user_2 @_user_3 @_user_4 sample'},
  {content:[[{tag:'at',user_id:'@_user_1'},{tag:'at',user_id:'ou_bot'},
             {tag:'at',user_id:'ou_person'},{tag:'at',user_id:'@_user_4'},{tag:'text',text:' sample'}]]},
  {content_v2:[[{tag:'md',text:'<at user_id="ou_agent">x</at><at user_id="ou_bot"></at><at user_id="ou_person"></at><at user_id="ou_bot"></at> sample'}]]}
 ]){
  const m=mentionMany(groupMessage(body)),f=await groupFixture(t,m);
  await f.push(m);
  assert.equal(f.events.length,1);
  assert.equal(f.events[0].text.replace(/\s+/g,''),'@Helper@Alexsample');
  const read={cmd:'access',from:m.senderId,...f.scope()},mentions=m.raw.message.mentions;
  f.item.mentions=mentions;
  assert.equal((await f.run(read)).ok,true);
  f.item.mentions=mentions.map(({key,id})=>({key,id:id.open_id,id_type:'open_id'})).reverse();
  assert.equal((await f.run(read)).ok,true);
  f.item.mentions=f.item.mentions.filter(r=>r.id!=='ou_bot');
  assert.equal((await f.run(read)).ok,false);
  f.item.mentions=[...mentions,{key:'@_all'}];
  assert.equal((await f.run(read)).ok,false);
  f.item.mentions=[...mentions,{key:'@_user_1',id:'ou_else',id_type:'open_id'}];
  assert.equal((await f.run(read)).ok,false);
 }
});
test('group mentions require matching bot identity and never print other open IDs',async t=>{
 const m=mentionMany(groupMessage({text:'@_user_1 @_user_2 @_user_3 @_user_4 hello'}));
 const f=await groupFixture(t,m);
 for(const edit of [
  x=>{x.raw.message.mentions[1].id.open_id='ou_else'},
  x=>{x.raw.message.mentions[1].key=x.mentions[1].key='@_user_1'},
  x=>{x.raw.message.mentions[1].key=x.mentions[1].key='@_all'},
  x=>{x.raw.message.content='{"text":"@_user_3 hello"}'},
  x=>{x.raw.message.content='{"text":"@_user_2 @_all hello"}'},
  x=>{x.raw.message.content='{"text":"@_user_2 @_user_9 hello"}'},
  x=>{x.mentions[2].isBot=true}
 ]){
  const bad=structuredClone(m);edit(bad);await f.push(bad);
 }
 assert.equal(f.events.some(e=>e.type==='in'),false);
 assert.equal(f.lookups.length,0);
 m.raw.message.mentions[0].name='ou_private';
 delete m.raw.message.mentions[2].name;
 await f.push(m);
 const row=f.events.at(-1);
 assert.equal(row.type,'in');
 assert.equal(row.text.replace(/\s+/g,''),'@群成员@群成员hello');
});
test('only real explicit mentions are routed before any group lookup or media download',async t=>{
 const m=groupMessage({content:[[{tag:'at',user_id:'ou_bot'},picture]]});
 const f=await groupFixture(t,m);
 for(const edit of [
  x=>{x.mentionedBot=false},x=>{x.mentionAll=true},x=>{x.senderIsBot=true},
  x=>{x.raw.sender.sender_type='bot'},x=>{x.raw.sender.sender_id.open_id='ou_else'},
  x=>{x.raw.message.mentions=[]},x=>{x.raw.message.mentions[0].id.open_id='ou_else'},
  x=>{x.mentions[0].openId='ou_else'},x=>{x.raw.app_id='cli_another'},
  x=>{x.raw.message.mentions.push({key:'@_user_2',id:{open_id:'ou_else'}})},
  x=>{x.raw.message.content=JSON.stringify({content:[[picture]]})},
  x=>{x.raw.message.content=JSON.stringify({content:[[{tag:'at',user_id:'all'},picture]]})},
  x=>{x.chatId='oc_mismatch'},x=>{x.raw.message.create_time='0'}
 ]){
  const copy=structuredClone(m);edit(copy);await f.push(copy);
 }
 await f.push(groupMessage({text:'@Demo bot manual mention'}));
 assert.equal(f.events.some(e=>e.type==='in'),false);
 assert.deepEqual(f.requests,[]);assert.deepEqual(f.lookups,[]);
 const only=await groupFixture(t,m,{env:{BANZI_ALLOW_GUESTS:'0'}});
 await only.push(groupMessage(undefined,'ou_guest'));
 await only.push(m);
 assert.deepEqual(only.events,[]);
});
test('group checks handle Markdown and real GET fields without broad access or sender-name permission',async t=>{
 for(const body of [
  {content:[[{tag:'at',user_id:'@_user_1'},{tag:'text',text:'sample'}]]},
  {zh_cn:{content_v2:[[{tag:'md',text:'<at user_id="ou_bot"></at> sample'}]]}}
 ]){
  const m=groupMessage(body),f=await groupFixture(t,m);
  await f.push(m);
  assert.equal(f.events[0].text,'sample');
  const read={cmd:'access',from:m.senderId,...f.scope(),includeName:true};
  const im=f.channel.rawClient.im.v1;
  f.item.mentions=[{key:'@_user_1',id:'ou_bot',id_type:'open_id'}];
  delete f.item.sender.sender_name;
  im.message.get=async q=>q.params.with_sender_name?{code:99991672}:{code:0,data:{items:[f.item]}};
  assert.deepEqual(await f.run(read),{ok:true,group:true});
  im.message.get=async()=>{throw Error('offline')};
  assert.deepEqual(await f.run(read),{ok:null});
  im.message.get=async()=>{throw {response:{data:{code:230110}}}};
  assert.deepEqual(await f.run(read),{ok:false});
  im.message.get=async()=>({code:230002});
  assert.deepEqual(await f.run(read),{ok:false});
 }
});
test('a group GET may identify the bot by app ID and mark unchanged content updated',async t=>{
 const m=groupMessage(),f=await groupFixture(t,m);
 await f.push(m);
 const read={cmd:'access',from:m.senderId,...f.scope()};
 const send={cmd:'send',to:m.senderId,text:'OK',token:'ack',...f.scope()};
 const self={key:'@_user_1',id_type:'app_id',id:'cli_test'};
 f.item.mentions=[self];
 for(const updated of [false,true]){
  f.item.updated=updated;
  assert.equal((await f.run(read)).ok,true);
 }
 assert.equal((await f.run(send)).state,'飞书已接受');
 const original=structuredClone(f.item);
 for(const change of [{deleted:true},{updated:'true'},{mentions:[]},
  {mentions:[{...self,id:'cli_other',name:'Same name'}]},
  {mentions:[{...self,id_type:'open_id'}]},{mentions:[{...self,key:'@_user_2'}]},
  {mentions:[self,{...self,id:'cli_else'}]},
  {body:{content:'{"text":"@_user_1 different"}'}},{chat_id:'oc_other'},
  {sender:{...original.sender,id:'ou_else'}},{create_time:'12346'}]){
  Object.assign(f.item,original,change);
  assert.equal((await f.run(read)).ok,false);
  assert.equal((await f.run(send)).state,'已停止');
 }
 assert.equal(f.sent.length,1);
});
test('group GET binds this app to the original mention slots even with another bot',async t=>{
 const m=mentionMany(groupMessage({text:'@_user_1 @_user_2 @_user_3 @_user_4 sample'}));
 const f=await groupFixture(t,m);
 await f.push(m);
 const read={cmd:'access',from:m.senderId,...f.scope()};
 const mentions=['cli_other','cli_test','ou_person','cli_test'].map((id,i)=>({
  key:'@_user_'+(i+1),id,id_type:i===2?'open_id':'app_id'
 }));
 f.item.updated=true;f.item.mentions=mentions.reverse();
 assert.equal((await f.run(read)).ok,true);
 [mentions[2].id,mentions[3].id]=[mentions[3].id,mentions[2].id];
 assert.equal((await f.run(read)).ok,false);
});
test('existing group jobs still verify on a matching unedited post only',async t=>{
 const m=groupMessage(),f=await groupFixture(t,m);
 await f.push(m);
 const payload=['banzi-mention-v1','cli_test','ou_bot',m.senderId,m.chatId,m.messageId,12345,
  'text',JSON.parse(m.raw.message.content)];
 const groupProof=require('node:crypto').createHmac('sha256','test').update(JSON.stringify(payload)).digest('hex');
 const read={cmd:'access',from:m.senderId,...f.scope(),groupProof};
 assert.equal((await f.run(read)).ok,true);
 f.item.updated=true;
 f.item.mentions=[{key:'@_user_1',id:'cli_test',id_type:'app_id'}];
 assert.equal((await f.run(read)).ok,false);
});
function ordinary(n,extra={}){
 return {message_id:'om_plain'+n,chat_id:'oc_room',create_time:String(12000+n),
  deleted:false,updated:false,msg_type:'text',body:{content:JSON.stringify({text:'note '+n})},
  sender:{id_type:'open_id',id:'ou_friend',sender_type:'user',sender_name:'A'},...extra};
}
test('a separate mention recognises the preceding speaker by verified ID, never by name',async t=>{
 const m=groupMessage({text:'@_user_1'});
 const mine=ordinary(3,{sender:{...ordinary(3).sender,id:m.senderId}});
 let items=[mine,ordinary(2)];
 const f=await groupFixture(t,m,{list:async()=>({code:0,data:{items}})});
 await f.push(m);
 const read={cmd:'access',from:m.senderId,includeName:true,...f.scope()};
 const result=await f.run(read);
 assert.equal(result.groupContext[1].previousBySender,true);
 assert.equal(result.groupContext[0].previousBySender,undefined);
 assert.equal(JSON.stringify(result.groupContext).includes(m.senderId),false);
 for(const later of [ordinary(4),ordinary(4,{msg_type:'file'}),ordinary(4,{deleted:true}),
                     ordinary(4,{create_time:mine.create_time}),ordinary(4,{create_time:'12345'})]){
  items=[mine,later];
  const data=(await f.run(read)).groupContext;
  assert.ok(data.some(x=>x.text==='note 3'));
  assert.ok(data.every(x=>!x.previousBySender));
 }
 items=[{...mine,body:{content:JSON.stringify({text:'😀'.repeat(1000)})}}];
 assert.equal((await f.run(read)).groupContext[0].previousBySender,true);
 items=[{...mine,body:{content:JSON.stringify({text:'😀'.repeat(1001)})}}];
 assert.equal((await f.run(read)).groupContext[0].previousBySender,undefined);
 assert.equal(f.sent.length,0);
});
test('only a verified incoming mention can request ordinary history, never a reply or a passive event',async t=>{
 const m=groupMessage(),calls=[];
 const f=await groupFixture(t,m,{list:async q=>{
  calls.push(q.params);
  return {code:0,data:{items:[ordinary(3),ordinary(2),ordinary(3),ordinary(1)]}};
 }});
 const passive=structuredClone(m);
 passive.mentionedBot=false;passive.mentions=[];passive.raw.message.mentions=[];
 await f.push(passive);assert.deepEqual(f.events,[]);
 await f.push(m);
 const read={cmd:'access',from:m.senderId,...f.scope()};
 assert.equal((await f.run(read)).ok,true);
 assert.equal((await f.run({...read,includeName:true,chat:'oc_other'})).ok,false);
 await f.run({cmd:'send',to:m.senderId,text:'ok',token:'ack',...f.scope()});
 assert.deepEqual(calls,[]);
 const result=await f.run({...read,includeName:true});
 assert.deepEqual(result.groupContext,[1,2,3].map(n=>({at:12000+n,speaker:'A',text:'note '+n})));
 assert.equal(calls.length,1);
 assert.deepEqual(calls[0],{container_id_type:'chat',container_id:'oc_room',
   end_time:'13',sort_type:'ByCreateTimeDesc',page_size:50});
 assert.equal(f.sent.length,1);
});
test('a standalone mention reads a preceding text-only rich post once, including styled paragraphs',async t=>{
 const m=groupMessage({text:'@_user_1'},'ou_guest'),at=2_003_108;
 m.raw.message.create_time=String(at);
 const previous=ordinary(1,{create_time:String(at-18_108),msg_type:'post',mentions:[],
  sender:{sender_type:'user',id_type:'open_id',id:m.senderId},
  body:{content:JSON.stringify({title:'',content:[[{tag:'text',text:'Which color?'}]]})}});
 const styled=ordinary(2,{create_time:String(at-20_000),msg_type:'post',
  body:{content:JSON.stringify({zh_cn:{content:[
   [{tag:'text',text:'First '},{tag:'text',text:'blue',style:['bold']}],
   [{tag:'text',text:'Then green',style:['italic']}]
  ]}})}});
 const f=await groupFixture(t,m,{list:async()=>({code:0,data:{items:[previous,previous,styled]}})});
 await f.push(m);
 assert.equal(f.events[0].mentionOnly,true);
 const result=await f.run({cmd:'access',from:m.senderId,includeName:true,...f.scope(),at});
 assert.equal(result.ok,true);
 assert.deepEqual(result.groupContext?.map(r=>[r.at,r.text.trim().replace(/\s+/g,' ')]),[
  [at-20_000,'First blue Then green'],[at-18_108,'Which color?']
 ]);
 assert.deepEqual(f.requests,[]);
 assert.deepEqual(f.sent,[]);
});
test('a standalone mention includes safe attachment descriptions, never other mentions or rooms',async t=>{
 const m=groupMessage({text:'@_user_1'});
 const text={tag:'text',text:'Caption'};
 const post=(n,data,extra={})=>ordinary(n,{msg_type:'post',body:{content:JSON.stringify(data)},...extra});
 const items=[
  post(1,{content:[[text]]},{chat_id:'oc_other'}),
  post(2,{content:[[text]]},{mentions:[{id:'ou_other'}]}),
  post(3,{content:[[text,{tag:'at',user_id:'ou_other'}]]}),
  post(4,{content_v2:[[{tag:'md',text:'<at user_id="ou_other"></at> hello'}]]}),
  post(5,{content:[[text,picture]]}),
  post(6,{content:[[text,{tag:'media',file_key:'file_example'}]]}),
  post(7,{content:[[text,{tag:'file',file_name:'example.txt',file_key:'file_example'}]]}),
  post(8,{content:[[{tag:'text',text:'@_user_1 hello'}]]}),
  post(9,{content:[[text]]},{deleted:true}),
  post(10,{content:[[text]]},{updated:true,update_time:'12346'}),
  ordinary(11)
 ];
 const f=await groupFixture(t,m,{list:async()=>({code:0,data:{items}})});
 await f.push(m);
 const result=await f.run({cmd:'access',from:m.senderId,includeName:true,...f.scope()});
 assert.equal(result.ok,true);
 assert.deepEqual(result.groupContext?.map(r=>r.text),[
  '[图片] Caption','[视频] Caption','[文件 example.txt] Caption','note 11'
 ]);
 assert.deepEqual(f.requests,[]);
 assert.deepEqual(f.sent,[]);
});
test('another app’s unaddressed text and Markdown are group background only, even before a bare mention',async t=>{
 for(const [lang,label] of [['zh','机器人'],['en','Bot']]){
  const m=groupMessage({text:'@_user_1'});
  const sender={sender_type:'app',id_type:'app_id',id:'cli_peer',sender_name:'Helper'};
  const mine=ordinary(1,{sender:{...ordinary(1).sender,id:m.senderId}});
  const text=ordinary(2,{sender});
  const post=ordinary(3,{sender:{...sender,sender_type:'bot',sender_name:'cli_peer'},
   msg_type:'post',body:{content:JSON.stringify({zh_cn:{content:[[{tag:'md',text:'**Sample**'}]]}})}});
  const items=[post,text,mine,text];
  const f=await groupFixture(t,m,{env:{BANZI_LANG:lang},list:async()=>({code:0,data:{items}})});
  await f.push(m);
  const result=await f.run({cmd:'access',from:m.senderId,includeName:true,...f.scope()});
  assert.deepEqual(result.groupContext,[
   {at:12001,speaker:'A',text:'note 1'},
   {at:12002,speaker:label+' · Helper',text:'note 2'},
   {at:12003,speaker:label,text:'**Sample**'}
  ]);
  assert.equal(f.events.length,1);assert.deepEqual(f.sent,[]);assert.deepEqual(f.requests,[]);
 }
});
test('bot context rejects our own app, invalid senders, mentions, attachments and foreign rooms',async t=>{
 const m=groupMessage(),sender={sender_type:'app',id_type:'app_id',id:'cli_peer'};
 const items=[
  {sender:{...sender,id:'cli_test'}},{sender:{...sender,id:m.senderId}},
  {sender:{...sender,id_type:'open_id'}},{sender:{...sender,sender_type:'user'}},
  {sender:{...sender,id:['cli_test']}},{sender:{...sender,sender_type:'system'}},
  {mentions:[{id:'cli_other'}]},{body:{content:'{"text":"@_user_1 hello"}'}},
  {msg_type:'post',body:{content:JSON.stringify({content:[[{tag:'md',text:'<at id="cli_peer"/>hello'}]]})}},
  {chat_id:'oc_other'},{chat_type:'p2p'},{deleted:true},{updated:true,update_time:'12346'},
  {msg_type:'image'},{msg_type:'file'},{msg_type:'post',body:{content:JSON.stringify({content:[[picture]]})}}
 ].map((extra,i)=>ordinary(i,{sender,...extra}));
 const f=await groupFixture(t,m,{list:async()=>({code:0,data:{items}})});
 await f.push(m);
 const result=await f.run({cmd:'access',from:m.senderId,includeName:true,...f.scope()});
 assert.equal(result.ok,true);assert.equal(result.groupContext,undefined);
 assert.deepEqual(f.requests,[]);assert.deepEqual(f.sent,[]);
});
test('history drops other rooms, late edits, self replies, malformed media, deleted posts and other mentions',async t=>{
 const m=groupMessage();const items=[
  {chat_id:'oc_other'},{chat_type:'p2p'},{deleted:true},{create_time:'12346'},
  {create_time:'12345'},{create_time:'0'},{updated:true,update_time:'12400'},
  {message_id:'om_mention'},{msg_type:'image'},{body:{content:'{'}},
  {mentions:[{id:'cli_other'}]},{body:{content:'{"text":"@_all hello"}'}},
  {sender:{sender_type:'app',id_type:'app_id',id:'cli_test'}},
  {sender:{sender_type:'user',id:'ou_next',id_type:'open_id'},body:{content:'{"text":"plain"}'}}
 ].map((x,n)=>ordinary(n,x));
 const f=await groupFixture(t,m,{list:async()=>({code:0,data:{items}})});
 await f.push(m);
 const result=await f.run({cmd:'access',from:m.senderId,includeName:true,...f.scope()});
 assert.deepEqual(result.groupContext,[{at:12013,speaker:'',text:'plain'}]);
 assert.equal(f.sent.length,0);assert.equal(f.requests.length,0);
});
test('group context keeps 50 older messages with 1000 code points each and no shared budget',async t=>{
 const m=groupMessage(),at=90*86400000;m.raw.message.create_time=String(at);
 const items=Array.from({length:51},(_,k)=>ordinary(51-k,{
   body:{content:JSON.stringify({text:'中'.repeat(999)+'😀尾'})}}));
 const f=await groupFixture(t,m,{list:async()=>({code:0,data:{items}})});
 await f.push(m);
 const read={cmd:'access',from:m.senderId,includeName:true,...f.scope(),at};
 const context=(await f.run(read)).groupContext;
 assert.deepEqual(context.map(x=>x.at),Array.from({length:50},(_,i)=>12002+i));
 assert.ok(context.every(x=>x.text==='中'.repeat(999)+'😀'));
});
test('the current mention and newer posts do not take slots from the 50 prior messages',async t=>{
 const m=groupMessage(),calls=[];
 const items=[ordinary(346),ordinary(345,{message_id:m.messageId}),
  ...Array.from({length:48},(_,k)=>ordinary(50-k))];
 const f=await groupFixture(t,m,{list:async q=>{
  calls.push(q.params);
  if(q.params.page_token)return {code:0,data:{items:[ordinary(2),ordinary(1)],has_more:true,page_token:'more'}};
  return {code:0,data:{items,has_more:true,page_token:'previous'}};
 }});
 await f.push(m);
 const read={cmd:'access',from:m.senderId,includeName:true,...f.scope()};
 const context=(await f.run(read)).groupContext;
 assert.deepEqual(context.map(x=>x.at),Array.from({length:50},(_,i)=>12001+i));
 assert.deepEqual(calls,[calls[0],{...calls[0],page_size:2,page_token:'previous'}]);
 f.channel.rawClient.im.v1.message.list=async q=>q.params.page_token
  ?{code:99991672}:{code:0,data:{items,has_more:true,page_token:'previous'}};
 assert.equal((await f.run(read)).groupContext.length,48);
});
test('history timeouts retry just the read once, ignoring a late first result',async t=>{
 const m=groupMessage(),calls=[],timers=[];
 let finish;
 const f=await groupFixture(t,m,{deadline:15,timers,list:async q=>{
  calls.push(q.params);
  if(calls.length===1)return new Promise(resolve=>{finish=resolve});
  return {code:0,data:{items:[ordinary(2)]}};
 }});
 await f.push(m);
 const read={cmd:'access',from:m.senderId,includeName:true,...f.scope()};
 const result=await f.run(read);
 assert.deepEqual(timers.slice(-2),[1500,3000]);
 assert.equal(calls.length,2);assert.deepEqual(calls[0],calls[1]);
 finish({code:0,data:{items:[ordinary(1)]}});
 await wait(1);
 assert.deepEqual(result.groupContext.map(x=>x.text),['note 2']);
 assert.equal(f.events.length,1);assert.equal(f.sent.length,0);
});
test('SDK timeouts retry once and exhausted timeouts still deliver the mention',async t=>{
 const m=groupMessage(),f=await groupFixture(t,m,{deadline:15});
 await f.push(m);
 const read={cmd:'access',from:m.senderId,includeName:true,...f.scope()};
 for(const error of [{code:'ETIMEDOUT'},{code:'ECONNABORTED'},{name:'TimeoutError'},{response:{status:504}}]){
  let calls=0;
  f.channel.rawClient.im.v1.message.list=async()=>{
   if(++calls===1)throw Object.assign(Error('deadline'),error);
   return {code:0,data:{items:[ordinary(1)]}};
  };
  assert.equal((await f.run(read)).groupContext[0].text,'note 1');
  assert.equal(calls,2);
 }
 let calls=0;
 f.channel.rawClient.im.v1.message.list=()=>{calls++;return new Promise(()=>{})};
 const result=await f.run(read);
 assert.equal(calls,2);assert.equal(result.ok,true);assert.equal(result.groupContext,undefined);
 assert.equal(f.events.length,1);assert.equal(f.sent.length,0);
});
test('denied or invalid history does not trigger a retry',async t=>{
 const m=groupMessage(),f=await groupFixture(t,m);
 await f.push(m);
 const read={cmd:'access',from:m.senderId,includeName:true,...f.scope()};
 for(const list of [async()=>({code:99991672}),async()=>{throw Error('unavailable')}, async()=>({code:0,data:{}})]){
  let calls=0;
  f.channel.rawClient.im.v1.message.list=()=>{calls++;return list()};
  const res=await f.run(read);assert.equal(res.ok,true);assert.equal(res.groupContext,undefined);
  assert.equal(calls,1);
 }
});
const archive={file_key:'file_archive',file_name:'Example.zip'};
const zipBytes=Buffer.from('504b0506'+'00'.repeat(18),'hex');
function attachment(n,type='file',body=archive,changes={}){
 return ordinary(n,{msg_type:type,body:{content:JSON.stringify(body)},...changes});
}
async function attachments(t,m,rows,opts={}){
 const calls=[];
 const f=await groupFixture(t,m,{
  list:async()=>({code:0,data:{items:rows}}),
  get:async q=>file(q.params.type==='image'?image:zipBytes),...opts});
 const api=f.channel.rawClient.im.v1.message,original=api.get;
 api.get=async q=>{
  const id=q.path.message_id;
  if(id===m.messageId)return original(q);
  calls.push(id);
  return {code:0,data:{items:rows.filter(x=>x.message_id===id).slice(0,1)}};
 };
 await f.push(m);
 const read=extra=>f.run({cmd:'access',includeName:true,from:m.senderId,...f.scope(),
  groupQuote:f.events[0].groupQuote,...extra});
 return {...f,read,calls};
}
test('an ordinary group ZIP is fetched on a later request, never on passive send or delivery',async t=>{
 const m=groupMessage({text:'@_user_1 看一下刚才发的 ZIP'});
 const f=await attachments(t,m,[attachment(1),attachment(2,'image',picture),ordinary(3)]);
 const passive=event('om_doc','file',archive,'oc_room');
 passive.chatType=passive.raw.message.chat_type='group';
 passive.mentionedBot=false;passive.mentions=[];
 await f.push(passive);
 assert.equal(f.events.length,1);
 assert.equal(f.requests.length,0);
 const read=await f.read();
 assert.equal(read.groupFileSource,'recent');assert.equal(read.groupFileIssue,undefined);
 assert.deepEqual(read.groupContext,[
  {at:12001,speaker:'A',text:'[文件 Example.zip]'},
  {at:12002,speaker:'A',text:'[图片]'},
  {at:12003,speaker:'A',text:'note 3'}
 ]);
 assert.equal(read.groupFiles.length,1);
 const [name]=read.groupFiles;
 assert.match(name,/^[a-f0-9-]+\.zip$/);
 assert.deepEqual(read.groupFileNames,{[name]:'Example.zip'});
 assert.deepEqual(fs.readFileSync(path.join(f.stage,name)),zipBytes);
 assert.deepEqual(f.requests,[{path:{message_id:'om_plain1',file_key:'file_archive'},params:{type:'file'}}]);
 assert.equal((await f.read({includeName:false})).groupFiles,undefined);
 assert.equal((await f.run({cmd:'send',to:m.senderId,text:'ok',token:'ack',...f.scope()})).state,'飞书已接受');
 assert.equal(f.requests.length,1);
});
test('a bare mention reads its signed direct quote even without history, a GET parent or a recent timestamp',async t=>{
 const m=groupMessage({text:'@_user_1'},'ou_guest');
 Object.assign(m.raw.message,{create_time:'1900000',parent_id:'om_plain1',root_id:'om_plain2'});
 const f=await attachments(t,m,[ordinary(1),ordinary(2)],{list:async()=>({code:99991672})});
 const read=await f.read({at:1900000});
 assert.equal(read.ok,true);
 assert.deepEqual(read.groupQuoteText,{at:12001,text:'note 1'});
 assert.equal(read.groupQuoteIssue,undefined);
 assert.equal(read.groupFileIssue,undefined);
 assert.ok(f.calls.length);assert.ok(f.calls.every(id=>id==='om_plain1'));
 assert.equal(f.requests.length,0);
});
test('a direct quote accompanies the question exactly once and is not fetched again to verify or reply',async t=>{
 const m=groupMessage({text:'@_user_1 What did this mean?'});
 const f=await attachments(t,m,[ordinary(1),ordinary(2)]);
 f.item.parent_id='om_plain1';
 const read=await f.read();
 assert.equal(f.events[0].text,'What did this mean?');
 assert.deepEqual(read.groupQuoteText,{at:12001,text:'note 1'});
 assert.deepEqual(read.groupContext,[{at:12002,speaker:'A',text:'note 2'}]);
 f.calls.length=0;
 const checked=await f.read({includeName:false});
 assert.equal(checked.ok,true);assert.equal(checked.groupQuoteText,undefined);
 const sent=await f.run({cmd:'send',to:m.senderId,text:'ok',token:'ack',...f.scope()});
 assert.equal(sent.state,'飞书已接受');assert.deepEqual(f.calls,[]);
 assert.equal(f.sent[0].path.message_id,m.messageId);
});
test('direct quotes support rich text and bot replies without promoting them to ordinary group history',async t=>{
 const m=groupMessage();
 m.raw.message.parent_id='om_plain1';
 for(const [body,extra] of [
  [{zh_cn:{content:[[{tag:'text',text:'First line'}],[{tag:'text',text:'Second line'}]]}},{}],
  [{content_v2:[[{tag:'md',text:'First line\nSecond line'}]]},
   {sender:{sender_type:'app',id_type:'app_id',id:'cli_test'}}]
 ]){
  const f=await attachments(t,m,[attachment(1,'post',body,extra)]);
  const read=await f.read();
  assert.equal(read.groupQuoteText.at,12001);
  assert.match(read.groupQuoteText.text,/First line\s+Second line/);
  assert.equal(read.groupContext,undefined);assert.equal(f.requests.length,0);
 }
});
test('an explicitly quoted caption accompanies a file and survives text-only requests',async t=>{
 const body={content:[[{tag:'text',text:'Read caption'},picture]]};
 for(const text of ['@_user_1','@_user_1 只看文字']){
  const m=groupMessage({text});m.raw.message.parent_id='om_plain1';
  const f=await attachments(t,m,[attachment(1,'post',body)]);
  const read=await f.read();
  assert.equal(read.groupQuoteText.text,'Read caption');
  assert.equal(read.groupFiles?.length||0,text.includes('只看文字')?0:1);
  assert.equal(f.requests.length,text.includes('只看文字')?0:1);
 }
});
test('a quoted parent is bounded by characters and never grants a second mention',async t=>{
 const m=groupMessage({text:'@_user_1'});m.raw.message.parent_id='om_plain1';
 const f=await attachments(t,m,[attachment(1,'text',{text:'@_user_2 ou_private '+'🐴'.repeat(12100)})]);
 const read=await f.read();
 assert.equal(read.groupQuoteText.truncated,true);
 assert.equal(Array.from(read.groupQuoteText.text).length,12000);
 assert.doesNotMatch(read.groupQuoteText.text,/@_user_2|ou_private/);
 assert.equal(f.events.length,1);assert.equal(f.sent.length,0);
});
test('a forged direct quote or mismatched parent never authorizes reading the supplied message',async t=>{
 const m=groupMessage();m.raw.message.parent_id='om_plain1';
 const f=await attachments(t,m,[ordinary(1),ordinary(2)],{list:async()=>({code:99991672})});
 const signed=f.events[0].groupQuote;
 for(const override of [{...signed,message:'om_plain2'},{...signed,proof:'invalid'},signed]){
  if(override===signed)f.item.parent_id='om_plain2';
  const read=await f.read({groupQuote:override});
  assert.equal(read.groupQuoteText,undefined);
  assert.equal(read.groupQuoteIssue,'unavailable');
 }
 assert.deepEqual(f.calls,[]);
});
test('foreign, recalled, later-edited or absent quotes cannot be replaced with a neighbouring message',async t=>{
 const m=groupMessage();m.raw.message.parent_id='om_plain1';
 for(const change of [{chat_id:'oc_else'},{chat_type:'p2p'},{deleted:true},{create_time:'12345'},
  {create_time:'12346'},{updated:true,update_time:'12346'},{body:{content:'{'}},{message_id:'om_other'}]){
  const f=await attachments(t,m,[ordinary(1,change),ordinary(2)]);
  const read=await f.read();
  assert.equal(read.ok,true);assert.equal(read.groupQuoteText,undefined);
  assert.equal(read.groupQuoteIssue,'unavailable');
  assert.equal(f.requests.length,0);
 }
});
test('a direct quote timeout keeps the mention but never recovers stale text from history',async t=>{
 const m=groupMessage();m.raw.message.parent_id='om_plain1';
 const f=await attachments(t,m,[ordinary(1),ordinary(2)],{deadline:40});
 const api=f.channel.rawClient.im.v1.message,get=api.get;
 api.get=async q=>q.path.message_id==='om_plain1'?new Promise(()=>{}):get(q);
 const read=await f.read();
 assert.equal(read.ok,true);
 assert.equal(read.groupQuoteIssue,'timeout');assert.equal(read.groupQuoteText,undefined);
 assert.ok(!JSON.stringify(read).includes('note 1'));
 assert.equal(f.requests.length,0);
});
test('a signed direct quote survives an omitted GET parent and outranks recent or root files',async t=>{
 const m=groupMessage({text:'@_user_1'});
 Object.assign(m.raw.message,{create_time:'1900000',parent_id:'om_plain1',root_id:'om_plain2'});
 const rows=[attachment(1),attachment(2,'image',picture,{create_time:'1899999'})];
 const f=await attachments(t,m,rows,{list:async()=>({code:99991672})});
 const [row]=f.events;
 assert.ok(row.groupQuote.proof);assert.equal(row.groupQuote.message,'om_plain1');
 const read=await f.read({at:1900000});
 assert.equal(read.groupFileSource,'quoted');assert.equal(read.groupFiles.length,1);
 assert.deepEqual(f.calls,['om_plain1','om_plain1']);
 assert.equal(f.requests.length,1);assert.equal(f.requests[0].path.message_id,'om_plain1');
 for(const quote of [{message:'om_plain2',proof:row.groupQuote.proof},{message:'om_plain1',proof:'x'}]){
  const blocked=await f.read({at:1900000,groupQuote:quote});
  assert.equal(blocked.groupFiles,undefined);assert.equal(blocked.groupFileIssue,'unavailable');
 }
 f.item.parent_id='om_plain2';
 assert.equal((await f.read({at:1900000})).groupFileIssue,'unavailable');
 assert.equal(f.requests.length,1);
});
test('a missing, deleted or foreign quote cannot select a neighbouring file',async t=>{
 const m=groupMessage({text:'@_user_1 请读取附件'});
 const f=await attachments(t,m,[attachment(1),attachment(2,'file',archive,{deleted:true}),
  attachment(3,'file',archive,{chat_id:'oc_other'}),attachment(4,'file',archive,{updated:true})]);
 for(const parent of ['om_absent','om_plain2','om_plain3','om_plain4']){
  f.item.parent_id=parent;
  const read=await f.read();
  assert.equal(read.ok,true);assert.equal(read.groupFileSource,'quoted');
  assert.ok(read.groupFileIssue);assert.equal(read.groupFiles,undefined);
 }
 assert.equal(f.requests.length,0);
});
test('no recent files on ordinary questions, on a supplied attachment or from a passive request in history',async t=>{
 for(const m of [groupMessage({text:'@_user_1 hello'}),groupMessage({text:'@_user_1 不要读取文件'}),
  groupMessage({content:[[{tag:'at',user_id:'ou_bot'},{tag:'text',text:'看附件'},picture]]})]){
  m.raw.message.root_id='om_plain1';
  const f=await attachments(t,m,[attachment(1),ordinary(2,{body:{content:'{"text":"read the file"}'}})]);
  const response=await f.read();assert.equal(response.ok,true);
  assert.equal(response.groupFiles,undefined);assert.deepEqual(f.calls,[]);
  assert.equal(f.requests.length,f.events[0].files.length);
 }
});
test('file references are distinct from new work, general questions and opt-outs',async t=>{
 const rows=[attachment(1),attachment(2,'image',picture),attachment(3,'media',{file_key:'file_video'})];
 for(const text of ['昨天视频播放量','帮我生成视频','怎么上传图片','写个文档','最近视频播放量如何',
  '说说本月的图片','请忽略这个文件','how to upload an image','generate a video']){
  const f=await attachments(t,groupMessage({text:'@_user_1 '+text}),rows);
  const result=await f.read();assert.equal(result.groupFileIssue,undefined,text);
  assert.equal(result.groupFiles,undefined,text);assert.deepEqual(f.calls,[],text);
 }
 for(const text of ['不用看这份文件','请忽略附件','do not download this file']){
  const m=groupMessage({text:'@_user_1 '+text});m.raw.message.parent_id='om_plain1';
  const f=await attachments(t,m,rows);assert.equal((await f.read()).groupFiles,undefined,text);
  assert.deepEqual(f.calls,[],text);
 }
 for(const id of ['om_absent','om_plain4']){
  const m=groupMessage();m.raw.message.parent_id=id;
  const f=await attachments(t,m,[...rows,ordinary(4)]);
  const result=await f.read();assert.equal(result.groupFileIssue,undefined);
  assert.equal(result.groupFiles,undefined);assert.equal(f.requests.length,0);
 }
});
test('natural requests select the requested type, name and number of recent attachments',async t=>{
 const rows=[attachment(1),attachment(2,'image',{image_key:'img_old'}),
  attachment(3,'image',{image_key:'img_other'}),attachment(4,'image',picture),
  attachment(5,'file',{...archive,file_name:'new.zip',file_key:'file_new'})];
 for(const [text,keys] of [
  ['帮我处理刚发的 ZIP',['file_new']],['看看这个文件',['file_new']],
  ['对比上面两张图',['img_demo','img_other']],['解压 Example.zip',['file_archive']]
 ]){
  const f=await attachments(t,groupMessage({text:'@_user_1 '+text}),rows);
  const result=await f.read();
  assert.equal(result.groupFileIssue,undefined,text);
  assert.deepEqual(f.requests.map(r=>r.path.file_key),keys,text);
 }
});
test('group media has no age cutoff but excludes edited, foreign, duplicate, bot and mentioned messages',async t=>{
 const m=groupMessage({text:'@_user_1 check all files'});
 m.raw.message.create_time='1900000';
 const rows=[{chat_id:'oc_other'},{chat_type:'p2p'},{deleted:true},{updated:true},{updated:null},
  {create_time:'0'},{create_time:'1900000'},{create_time:'1900001'},{sender:{sender_type:'app',id:'ou_other',id_type:'open_id'}},
  {sender:{sender_type:'user',id:'ou_bot',id_type:'open_id'}},{mentions:[{key:'@_user_1'}]}]
  .map((x,i)=>attachment(i,'file',archive,{create_time:'1899999',...x}));
 const f=await attachments(t,m,rows);
 const result=await f.read({at:1900000});assert.equal(result.groupFileIssue,'missing');
 assert.equal(f.requests.length,0);assert.equal(f.calls.length,0);
 rows.push(attachment(20,'file',archive,{create_time:'1000'}));
 rows.push(rows.at(-1),attachment(21,'file',archive,{create_time:'1001'}));
 assert.equal((await f.read({at:1900000,groupProof:'f'.repeat(64)})).ok,false);
 assert.equal(f.requests.length,0);
 assert.equal((await f.read({at:1900000})).groupFiles.length,1);
 assert.equal(f.requests.length,1);
});
test('recent rich posts, images and videos use original resource types beyond three files',async t=>{
 const m=groupMessage({text:'@_user_1 看看这些图片和视频'});
 const f=await attachments(t,m,[attachment(1,'image',{image_key:'img_first'}),
  attachment(2,'image',{image_key:'img_second'}),attachment(3,'media',{file_key:'file_video'}),
  attachment(4,'post',{content:[[picture,picture]]})],{
   get:async q=>file(q.params.type==='image'?image:Buffer.from('000000106674797069736f6d','hex'))});
 const result=await f.read();assert.equal(result.groupFileIssue,undefined);
 assert.deepEqual(result.groupFiles.map(name=>path.extname(name)),['.png','.mp4','.png','.png']);
 assert.deepEqual(f.requests.map(r=>r.path.file_key),['img_demo','file_video','img_second','img_first']);
 assert.deepEqual(f.requests.map(r=>r.params.type),['image','file','image','image']);
});
test('recalled or substituted attachments leave no staged file and preserve the mention',async t=>{
 const m=groupMessage({text:'@_user_1 看看附件'});
 for(const changes of [{deleted:true},{updated:true},{chat_id:'oc_else'},
  {body:{content:JSON.stringify({...archive,file_key:'file_changed'})}}]){
  const source=attachment(1);
  const f=await attachments(t,m,[source],{get:async()=>{Object.assign(source,changes);return file(zipBytes)}});
  const result=await f.read();
  assert.equal(result.ok,true);assert.equal(result.groupFileIssue,'unavailable');
  assert.equal(result.groupFiles,undefined);assert.deepEqual(fs.readdirSync(f.stage),[]);
 }
});
test('slow and oversized background files are optional, bounded and cleaned up',async t=>{
 for(const [reason,get] of [
  ['timeout',()=>new Promise(()=>{})],
  ['tooLarge',async()=>({...file(zipBytes),headers:{'content-length':100*1024*1024+1}})],
  ['unavailable',async()=>file(Buffer.from('no archive'))]
 ]){
  const f=await attachments(t,groupMessage({text:'@_user_1 look at the attachment'}),[attachment(1)],{get,deadline:100});
  const result=await f.read();
  assert.equal(result.ok,true);assert.equal(result.groupFileIssue,reason);
  assert.equal(result.groupFiles,undefined);assert.deepEqual(fs.readdirSync(f.stage),[]);
 }
});
test('group post retains inline images, tolerates no chat name and verifies before replying',async t=>{
 const m=groupMessage({content:[[{tag:'at',user_id:'ou_bot'},{tag:'text',text:' inspect '},picture]]});
 const f=await groupFixture(t,m);
 const im=f.channel.rawClient.im.v1;
 im.chat.get=async()=>{throw Error('scope not granted')};
 await f.push(m);
 const [row]=f.events;
 assert.equal(row.group,true);assert.equal(row.groupName,undefined);
 assert.equal(row.text,'inspect');assert.equal(row.files.length,1);
 assert.equal((await f.run({cmd:'access',from:m.senderId,...f.scope()})).ok,true);
 im.image={create:async({data})=>{
  for await(const bytes of data.image)assert.ok(bytes.length);
  return {image_key:'img_reply'};
 }};
 const send={cmd:'send',to:m.senderId,file:path.join(f.stage,row.files[0]),token:'reply',...f.scope()};
 assert.equal((await f.run(send)).state,'飞书已接受');
 assert.equal(f.sent[0].path.message_id,'om_mention');
 assert.equal(f.sent[0].data.msg_type,'image');
 im.message.get=async()=>({code:99991672});
 assert.equal((await f.run(send)).state,'已停止');
 assert.equal(f.sent.length,1);assert.deepEqual(f.creates,[]);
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

function mineInRoom(n,key='img_'+n,extra={}){
 return attachment(n,'image',{image_key:key},{sender:{...ordinary(n).sender,id:'ou_guest'},...extra});
}
test('a bare ping carries my recent pictures in message order across another human comment',async t=>{
 for(const body of [{text:' @_user_1 '},{content:[[{tag:'at',user_id:'ou_bot'}]]},
  {zh_cn:{content_v2:[[{tag:'md',text:'<at user_id="ou_bot"></at>'}]]}}]){
  const m=groupMessage(body,'ou_guest');
  const f=await attachments(t,m,[mineInRoom(1),ordinary(2),mineInRoom(3),ordinary(4)]);
  assert.equal(f.requests.length,0);
  const result=await f.read();
  assert.equal(result.ok,true);assert.equal(result.groupFileSource,'recent');
  assert.equal(result.groupFileIssue,undefined);assert.equal(result.groupFiles.length,2);
  assert.deepEqual(f.requests.map(r=>r.path.file_key),['img_1','img_3']);
  assert.deepEqual(f.calls.slice().sort(),['om_plain1','om_plain1','om_plain3','om_plain3']);
  assert.equal((await f.read({includeName:false})).groupFiles,undefined);
  assert.equal(f.requests.length,2);
 }
});
test('unchanged signed ping may have a GET update flag, changed content cannot fetch photos',async t=>{
 const m=groupMessage({text:'@_user_1'},'ou_guest');
 const f=await attachments(t,m,[mineInRoom(1)]);
 f.item.updated=true;
 f.item.mentions=[{key:'@_user_1',id_type:'app_id',id:'cli_test'}];
 assert.equal((await f.read()).groupFiles.length,1);
 f.item.body.content='{"text":"@_user_1 changed"}';
 assert.equal((await f.read()).ok,false);
 assert.equal(f.requests.length,1);
});
test('a bare ping never crosses an earlier request, a different photo or an ambiguous boundary',async t=>{
 const m=groupMessage({text:'@_user_1'},'ou_guest'),mine=mineInRoom(1);
 for(const boundary of [
  ordinary(2,{sender:mine.sender}),ordinary(2,{body:{content:'{"text":"@_user_2"}'}}),
  ordinary(2,{mentions:[{key:'@_user_1'}]}),ordinary(2,{parent_id:'om_quote'}),
  ordinary(2,{sender:{sender_type:'app',id_type:'app_id',id:'cli_peer'}}),
  ordinary(2,{create_time:mine.create_time}),ordinary(2,{create_time:'12345'}),
  ordinary(2,{msg_type:'post',body:{content:JSON.stringify({content:[[picture]]})}}),
  attachment(2),attachment(2,'image',picture),mineInRoom(2,'img_quote',{parent_id:'om_quote'}),
  mineInRoom(2,'img_else',{chat_id:'oc_else'}),mineInRoom(2,'img_dm',{chat_type:'p2p'}),
  mineInRoom(2,'img_other',{thread_id:'omt_other'}),mineInRoom(2,'img_gone',{deleted:true}),
  mineInRoom(2,'img_edit',{updated:true}),mineInRoom(2,'img_mention',{mentions:[{}]})
 ]){
  const f=await attachments(t,m,[mine,boundary]);
  const result=await f.read();
  assert.equal(result.ok,true);assert.equal(result.groupFiles,undefined,JSON.stringify(boundary));
  assert.equal(result.groupFileIssue,undefined);assert.deepEqual(f.calls,[]);assert.deepEqual(f.requests,[]);
 }
 const f=await attachments(t,m,[mine,ordinary(2,{sender:mine.sender}),mineInRoom(3)]);
 assert.equal((await f.read()).groupFiles.length,1);
 assert.deepEqual(f.requests.map(r=>r.path.file_key),['img_3']);
});
test('only a verified human ping gets implicit photos, with no fallback from a quote or direct request',async t=>{
 const rows=[attachment(1,'image',picture),mineInRoom(2)];
 const quoted=groupMessage({text:'@_user_1'},'ou_guest');
 quoted.raw.message.parent_id='om_plain1';
 const quote=await attachments(t,quoted,rows);
 assert.equal((await quote.read()).groupFileSource,'quoted');
 assert.deepEqual(quote.requests.map(r=>r.path.file_key),['img_demo']);
 for(const text of ['hello','只看文字','看下上面的 ZIP']){
  const f=await attachments(t,groupMessage({text:'@_user_1 '+text},'ou_guest'),rows);
  assert.equal((await f.read()).groupFiles,undefined);
  assert.deepEqual(f.requests,[]);
 }
 const ping=groupMessage({text:'@_user_1'},'ou_guest');
 const f=await attachments(t,ping,rows);
 assert.equal((await f.read({groupProof:'f'.repeat(64)})).ok,false);
 f.item.root_id='om_topic';
 assert.equal((await f.read()).groupFiles,undefined);
 assert.deepEqual(f.requests,[]);
 const peer=await attachments(t,botPing({text:'@_user_1'}),[mineInRoom(2,'img_peer',{
  sender:{...rows[1].sender,id:'ou_peer'}})]);
 peer.item.sender={sender_type:'app',id_type:'app_id',id:'cli_peer'};
 const result=await peer.read({botMention:true});
 assert.equal(result.ok,true);assert.equal(result.groupFiles,undefined);assert.deepEqual(peer.requests,[]);
});
test('implicit pictures use the same history window as text and keep every unique photo in order',async t=>{
 const m=groupMessage({text:'@_user_1'},'ou_guest');
 m.raw.message.create_time='132001';
 const earlier=await attachments(t,m,[mineInRoom(0)]);
 assert.equal((await earlier.read({at:132001})).groupFiles.length,1);
 assert.equal(earlier.requests.length,1);
 const f=await attachments(t,m,[mineInRoom(1),mineInRoom(2),mineInRoom(3),mineInRoom(4),mineInRoom(5,'img_4')]);
 const result=await f.read({at:132001});
 assert.equal(result.groupFileIssue,undefined);assert.equal(result.groupFiles.length,4);
 assert.deepEqual(f.requests.map(r=>r.path.file_key),['img_1','img_2','img_3','img_4']);
});
test('implicit photo ownership and recall are rechecked before and after downloading',async t=>{
 for(const after of [false,true]){
  const mine=mineInRoom(1);
  const f=await attachments(t,groupMessage({text:'@_user_1'},'ou_guest'),[mine],{
   get:async()=>{mine.deleted=true;return file(image)}});
  if(!after){
   const api=f.channel.rawClient.im.v1.message,get=api.get;
   api.get=async q=>{
    if(q.path.message_id===mine.message_id)mine.sender=ordinary(1).sender;
    return get(q);
   };
  }
  const result=await f.read();
  assert.equal(result.ok,true);assert.equal(result.groupFileIssue,'unavailable');
  assert.equal(result.groupFiles,undefined);assert.equal(f.requests.length,after?1:0);
  assert.deepEqual(fs.readdirSync(f.stage),[]);
 }
});
test('one verified 50-message window supports ordinary file records and explicit downloads at any age',async t=>{
 const m=groupMessage({text:'@_user_1 check all files'},'ou_guest');
 const at=90*86400000;
 m.raw.message.create_time=String(at);
 const rows=Array.from({length:51},(_,n)=>attachment(51-n,'file',{
  file_name:'Report-'+(51-n)+'.zip',file_key:'file_'+(51-n)
 }));
 const f=await attachments(t,m,rows,{env:{BANZI_LANG:'en'}});
 const r=await f.read({at});
 assert.equal(r.groupFileIssue,undefined);
 assert.equal(r.groupContext.length,50);
 assert.equal(r.groupContext[0].text,'[File Report-2.zip]');
 assert.equal(r.groupContext.at(-1).text,'[File Report-51.zip]');
 assert.equal(r.groupFiles.length,50);
 assert.deepEqual(r.groupFiles.map(name=>r.groupFileNames[name]),rows.slice(0,50).map(
  row=>JSON.parse(row.body.content).file_name));
 assert.equal(f.requests.length,50);
 assert.equal(f.calls.length,100);
 assert.ok(!f.calls.includes('om_plain1'));
 assert.ok(r.groupContext.every(row=>!row.previousBySender));
});
test('a solo ping collects the sender’s latest uninterrupted batch of files, posts, images and video',async t=>{
 const m=groupMessage({text:'@_user_1'},'ou_guest'),at=90*86400000;
 m.raw.message.create_time=String(at);
 const sender=mineInRoom(1).sender;
 const rows=[
  mineInRoom(0),attachment(1,'file',{file_name:'Other.zip',file_key:'file_other'}),
  attachment(2,'file',archive,{sender}),ordinary(3),mineInRoom(4),
  attachment(5,'post',{content:[[picture,{tag:'text',text:'Caption'}]]},{sender}),
  attachment(6,'media',{file_key:'file_video'},{sender})
 ];
 const f=await attachments(t,m,rows,{get:async q=>file(q.params.type==='image'?image:
   q.path.file_key==='file_video'?Buffer.from('000000106674797069736f6d','hex'):zipBytes)});
 const r=await f.read({at});
 assert.equal(r.groupFileIssue,undefined);
 assert.deepEqual(r.groupFiles.map(name=>path.extname(name)),['.zip','.png','.png','.mp4']);
 assert.equal(r.groupFileNames[r.groupFiles[0]],'Example.zip');
 assert.deepEqual(f.requests.map(q=>q.path.message_id),['om_plain2','om_plain4','om_plain5','om_plain6']);
 assert.ok(r.groupContext.every(row=>!row.previousBySender));
 assert.deepEqual(r.groupContext.map(row=>row.text),[
  '[图片]','[文件 Other.zip]','[文件 Example.zip]','note 3','[图片]','[图片] Caption','[视频]'
 ]);
});
test('ordinary attachment summaries never expose resource keys, trigger downloads or carry an instruction',async t=>{
 const hidden='img_secret',caption='文'.repeat(1500);
 const m=groupMessage({text:'@_user_1 hello'},'ou_guest');
 const f=await attachments(t,m,[
  attachment(1,'file',{file_key:'file_key',file_name:'ou_secret.zip'}),
  attachment(2,'post',{content:[[{tag:'img',image_key:hidden},{tag:'a',text:caption,href:'https://example.com'}]]},
   {sender:mineInRoom(2).sender})
 ]);
 const r=await f.read();
 assert.equal(r.groupContext.length,2);
 assert.equal(Array.from(r.groupContext[1].text).length,1000);
 assert.doesNotMatch(JSON.stringify(r.groupContext),/file_key|ou_secret|img_secret|https:|previousBySender/);
 assert.deepEqual(f.calls,[]);assert.deepEqual(f.requests,[]);
});
test('explicit request counts select the requested number even for Chinese and multi-digit numerals',async t=>{
 const rows=Array.from({length:15},(_,n)=>mineInRoom(n));
 for(const [numeral,wanted] of [['四',4],['十',10],['十一',11],['12',12]]){
  const m=groupMessage({text:'@_user_1 看看上面'+numeral+'张图'},'ou_guest');
  const f=await attachments(t,m,rows);
  const r=await f.read();
  assert.equal(r.groupFileIssue,undefined);
  assert.equal(r.groupFiles.length,wanted);
  assert.equal(f.requests.length,wanted);
 }
});
test('an unavailable file does not suppress other requested originals or pick a substitute',async t=>{
 const m=groupMessage({text:'@_user_1 检查上面四份文件'});
 const rows=Array.from({length:5},(_,n)=>attachment(n,'file',{file_name:n+'.zip',file_key:'file_'+n}));
 const f=await attachments(t,m,rows,{get:async q=>{
  if(q.path.file_key==='file_4')await wait(20);
  if(q.path.file_key==='file_3')rows[3].deleted=true;
  return file(zipBytes);
 }});
 const r=await f.read();
 assert.equal(r.groupFileIssue,'unavailable');
 assert.deepEqual(r.groupFiles.map(name=>r.groupFileNames[name]),['4.zip','2.zip','1.zip']);
 assert.equal(f.requests.length,4);
 assert.equal(fs.readdirSync(f.stage).length,3);
 assert.ok(!f.calls.includes('om_plain0'));
});
test('group file lookups and reads retry once on transient timeouts only, without duplicating files',async t=>{
 const m=groupMessage({text:'@_user_1 请看附件'});
 let resources=0,lookups=0;
 const f=await attachments(t,m,[attachment(1)],{get:async()=>{
  if(!resources++)throw Object.assign(Error('deadline'),{code:'ETIMEDOUT'});
  return file(zipBytes);
 }});
 const api=f.channel.rawClient.im.v1.message,get=api.get;
 api.get=async q=>{
  if(q.path.message_id==='om_plain1'&&!lookups++)throw Object.assign(Error('deadline'),{code:'ETIMEDOUT'});
  return get(q);
 };
 const r=await f.read();
 assert.equal(r.groupFileIssue,undefined);
 assert.equal(lookups,3);assert.equal(resources,2);
 assert.equal(r.groupFiles.length,1);assert.deepEqual(fs.readdirSync(f.stage),r.groupFiles);
 assert.equal(f.events.length,1);assert.equal(f.sent.length,0);
});
