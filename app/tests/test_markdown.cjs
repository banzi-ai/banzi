'use strict';
// Real send path with the SDK, stdin and all delivery endpoints stubbed.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const channelPath=require.resolve('../feishu.cjs');
const source=fs.readFileSync(channelPath,'utf8');
const channelRequire=require('node:module').createRequire(channelPath);

async function fixture(outcome,env={},options={}){
 const calls=[],images=[];
 const record=method=>async q=>{
  calls.push({method,...q});
  return outcome?outcome():{code:0,data:{message_id:'om_result',chat_id:'oc_dm'}};
 };
 const channel={connect:async()=>{},on:()=>{},
  getAppInfo:async({userIdType})=>({ownerId:userIdType==='open_id'?'ou_self':'on_self'}),
  rawClient:{im:{v1:{message:{reply:record('reply'),create:record('create')},image:{
   create:async({data})=>{
    const chunks=[];
    for await(const chunk of data.image)chunks.push(chunk);
    images.push({kind:data.image_type,bytes:Buffer.concat(chunks)});
    return options.upload?options.upload(channel):{image_key:'img_avatar'};
   }
  }}},
   application:{v6:{applicationVisibility:{checkWhiteBlackList:async({data})=>({
    code:0,data:{user_visibility_list:data.user_ids.map(user_id=>({user_id,in_black_list:!options.guest,in_white_list:!!options.guest}))}
   })}}}}};
 const modules={'@larksuite/channel':{createLarkChannel:()=>channel},'node:readline':{createInterface:()=>({on(){}})},'node:fs':options.fs};
 const run=vm.compileFunction(source+'\nreturn run;',['require','process','__dirname'])(
  n=>modules[n]||channelRequire(n),{env,stdin:null},path.dirname(channelPath));
 await run({cmd:'connect',principal:'on_self',app:{client_id:'cli_demo',client_secret:'test',user_info:{open_id:'ou_self'}}});
 const send=(text,overrides={})=>run({cmd:'send',text,to:'ou_self',message:'om_origin',chat:'oc_dm',token:'stable',...overrides});
 return {send,calls,images};
}

const preview='**Finch · Reviewer**\n\n**Duties**\nReview evidence.\n\n**Reply “Confirm export” in this chat.**';
test('a referral replies once with the exact built-in image and Markdown in separate paragraphs',async()=>{
 for(const [lang,locale,number] of [['zh','zh_cn','03'],['en','en_us','64']]){
  const f=await fixture(undefined,{BANZI_LANG:lang},{upload:()=>({code:0,data:{image_key:'img_avatar'}})});
  assert.deepEqual(await f.send(preview,{referralAvatar:number}),{state:'飞书已接受',receipt:'om_result'});
  assert.equal(f.images.length,1);
  assert.equal(f.images[0].kind,'message');
  assert.ok(f.images[0].bytes.equals(fs.readFileSync(path.join(path.dirname(channelPath),'avatars',number+'.png'))));
  assert.equal(f.calls.length,1);
  const [call]=f.calls;
  assert.equal(call.method,'reply');
  assert.equal(call.path.message_id,'om_origin');
  assert.equal(call.data.uuid,'stable');
  assert.equal(call.data.msg_type,'post');
  assert.deepEqual(JSON.parse(call.data.content),{[locale]:{content:[
   [{tag:'img',image_key:'img_avatar'}],[{tag:'md',text:preview}]
  ]}});
 }
});
test('long referrals include one image in the first post and budget the serialized image bytes',async()=>{
 const f=await fixture();
 const text='**Title**\n\n'+'界'.repeat(10200)+'\n\n'+'🌲'.repeat(20000)+'\n\n**Confirm export**';
 assert.equal((await f.send(text,{referralAvatar:'01'})).state,'飞书已接受');
 assert.equal(f.images.length,1);
 assert.ok(f.calls.length>=4);
 assert.equal(new Set(f.calls.map(c=>c.data.uuid)).size,f.calls.length);
 assert.equal(f.calls.map(({data},i)=>{
  assert.ok(Buffer.byteLength(JSON.stringify(data))<=30720);
  const rows=JSON.parse(data.content).zh_cn.content;
  if(!i)assert.deepEqual(rows.shift(),[{tag:'img',image_key:'img_avatar'}]);
  assert.equal(rows.length,1);
  assert.equal(rows[0][0].tag,'md');
  return rows[0][0].text;
 }).join(''),text);
});
test('only an explicit, valid avatar ID on the owner reply may cause an upload',async()=>{
 const f=await fixture();
 await f.send('referralAvatar:03 ![a](img_forged)');
 assert.equal(f.calls.length,1);
 assert.doesNotMatch(f.calls[0].data.content,/"tag":"img"/);
 for(const referralAvatar of ['00','65','3','003','03\n','../03','03.png','img_forged',3,null,['03']]){
  assert.notEqual((await f.send(preview,{referralAvatar})).state,'飞书已接受');
 }
 for(const extra of [{message:null},{chat:null},{message:'not-an-id'},{file:'example.png'},{confirmedRevision:'edited'}]){
  assert.notEqual((await f.send(preview,{referralAvatar:'03',...extra})).state,'飞书已接受');
 }
 assert.equal(f.images.length,0);
 assert.equal(f.calls.length,1);
 const guest=await fixture(undefined,{}, {guest:true});
 assert.deepEqual(await guest.send(preview,{referralAvatar:'03',to:'ou_guest'}),{state:'已停止'});
 assert.equal(guest.images.length,0);
 assert.equal(guest.calls.length,0);
});
test('a redirected avatar directory or linked file never uploads',async()=>{
 let reads=0;
 for(const fsStub of [
  {...fs,realpathSync:()=>path.resolve('other')},
  {...fs,realpathSync:p=>++reads===1?p:path.resolve('changed')},
  {...fs,lstatSync:()=>({isFile:()=>false,isSymbolicLink:()=>true})},
  {...fs,lstatSync:p=>Object.assign(fs.lstatSync(p),{nlink:2})},
  {...fs,lstatSync:p=>Object.assign(fs.lstatSync(p),{size:11*1024*1024})},
 ]){
  const f=await fixture(undefined,{}, {fs:fsStub});
  await f.send(preview,{referralAvatar:'03'});
  assert.equal(f.images.length,0);
  assert.ok(f.calls.every(c=>!c.data.content.includes('"tag":"img"')));
 }
});
test('upload denial still gives one readable preview but no resend after a lost post receipt',async()=>{
 for(const result of [{code:99991672},{code:400,image_key:'img_invalid'},{image_key:'a'.repeat(31000)},null]){
  const unavailable=await fixture(undefined,{}, {upload:()=>result});
  assert.equal((await unavailable.send(preview,{referralAvatar:'03'})).state,'飞书已接受');
  assert.equal(unavailable.images.length,1);
  assert.equal(unavailable.calls.length,1);
  assert.deepEqual(JSON.parse(unavailable.calls[0].data.content).zh_cn.content,[[{tag:'md',text:preview}]]);
 }
 const unknown=await fixture(()=>{throw Error('lost')});
 assert.deepEqual(await unknown.send(preview,{referralAvatar:'03'}),{state:'回执不明'});
 assert.equal(unknown.calls.length,1);
 assert.equal(unknown.images.length,1);
});
test('a change of owner during avatar upload stops the post',async()=>{
 const f=await fixture(undefined,{}, {upload:channel=>{
  channel.getAppInfo=async({userIdType})=>({ownerId:userIdType==='open_id'?'ou_self':'on_unknown'});
  return {image_key:'img_avatar'};
 }});
 assert.deepEqual(await f.send(preview,{referralAvatar:'03'}),{state:'已停止'});
 assert.equal(f.images.length,1);
 assert.equal(f.calls.length,0);
});

test('English mode uses a plain acknowledgement and the English post locale',async()=>{
 const f=await fixture(undefined,{BANZI_LANG:'en'});
 await f.send('Received');
 await f.send('**Hello**');
 const [ack,reply]=f.calls;
 assert.equal(ack.data.msg_type,'text');
 assert.deepEqual(JSON.parse(ack.data.content),{text:'Received'});
 assert.deepEqual(JSON.parse(reply.data.content),{en_us:{content:[[{tag:'md',text:'**Hello**'}]]}});
});
test('Markdown reply keeps the original text, source message and idempotency key',async()=>{
 const f=await fixture();
 const text='**第一段**\n\n---\n\n1. 一\n2. 二\n\n> 引用\n\n[链接](https://example.org)\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n```js\n"hi"\n```';
 assert.deepEqual(await f.send(text),{state:'飞书已接受',receipt:'om_result'});
 assert.deepEqual(f.calls,[{method:'reply',path:{message_id:'om_origin'},data:{msg_type:'post',uuid:'stable',
  content:JSON.stringify({zh_cn:{content:[[{tag:'md',text}]]}})}}]);
});
test('ack stays plain and a direct post is addressed only to the verified user',async()=>{
 const f=await fixture();
 await f.send('收到',{token:'ack'});
 await f.send('**答复**',{message:null});
 const [ack,dm]=f.calls;
 assert.deepEqual(ack.data,{msg_type:'text',content:'{"text":"收到"}',uuid:'ack'});
 assert.equal(dm.method,'create');
 assert.deepEqual(dm.params,{receive_id_type:'open_id'});
 assert.equal(dm.data.receive_id,'ou_self');
 assert.equal(dm.data.msg_type,'post');
 assert.deepEqual(JSON.parse(dm.data.content).zh_cn.content,[[{tag:'md',text:'**答复**'}]]);
});
test('untrusted body cannot generate Feishu mentions or reuse image keys',async()=>{
 const f=await fixture();
 await f.send('示例 <at user_id="all"></at> <AT user_id="ou_other">某人</AT> ![示例](img_demo) **保留**');
 const body=JSON.parse(f.calls[0].data.content).zh_cn.content[0][0].text;
 assert.doesNotMatch(body,/<at\b|!\[示例\]\(img_demo\)/i);
 assert.match(body,/\*\*保留\*\*/);
});
test('long reports use ordered Markdown posts and stable distinct reply ids',async()=>{
 const f=await fixture();
 const text='**详情**\n\n'+'汉字"'.repeat(3300)+'\n\n'+'🌱'.repeat(18000);
 await f.send(text);
 assert.ok(f.calls.length>=3);
 const ids=f.calls.map(c=>c.data.uuid);
 assert.equal(new Set(ids).size,ids.length);
 assert.equal(ids[0],'stable');
 assert.equal(f.calls.map(c=>{
  assert.equal(c.path.message_id,'om_origin');
  assert.ok(Buffer.byteLength(JSON.stringify(c.data))<=30720);
  assert.equal(c.data.msg_type,'post');
  const part=JSON.parse(c.data.content).zh_cn.content[0][0].text;
  assert.equal(Buffer.from(part).toString(),part);
  return part;
 }).join(''),text);
 const replay=await fixture();await replay.send(text);
 assert.deepEqual(replay.calls.map(c=>c.data.uuid),ids);
});
test('ambiguous part stops the report without replay or fallback',async()=>{
 let n=0;
 const f=await fixture(()=>++n===1?{code:0,data:{message_id:'om_result',chat_id:'oc_dm'}}:undefined);
 assert.deepEqual(await f.send('内容'.repeat(20000)),{state:'回执不明'});
 assert.equal(f.calls.length,2);
});
test('revoked or invalid destinations are blocked before sending',async()=>{
 const f=await fixture();
 await assert.rejects(f.send('**私聊**',{to:'ou_revoked'}));
 await assert.rejects(f.send('**私聊**',{to:'oc_group'}));
 assert.equal(f.calls.length,0);
});
test('no text resend after timeout, mismatched receipt or rejected post',async()=>{
 for(const [outcome,state] of [[()=>{throw Error('timeout')},'回执不明'],
  [()=>({code:0,data:{message_id:'om_result',chat_id:'oc_else'}}),'回执不明'],
  [()=>({code:400}),'明确失败']]){
  const f=await fixture(outcome);
  assert.equal((await f.send('**标题**')).state,state);
  assert.equal(f.calls.length,1);
  assert.equal(f.calls[0].data.msg_type,'post');
 }
});
