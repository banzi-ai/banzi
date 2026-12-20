'use strict';
// Real send path with the SDK, stdin and all delivery endpoints stubbed.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const channelPath=require.resolve('../feishu.cjs');
const source=fs.readFileSync(channelPath,'utf8');
const channelRequire=require('node:module').createRequire(channelPath);

async function fixture(outcome,env={}){
 const calls=[];
 const record=method=>async q=>{
  calls.push({method,...q});
  return outcome?outcome():{code:0,data:{message_id:'om_result',chat_id:'oc_dm'}};
 };
 const channel={connect:async()=>{},on:()=>{},
  getAppInfo:async({userIdType})=>({ownerId:userIdType==='open_id'?'ou_self':'on_self'}),
  rawClient:{im:{v1:{message:{reply:record('reply'),create:record('create')}}},
   application:{v6:{applicationVisibility:{checkWhiteBlackList:async({data})=>({
    code:0,data:{user_visibility_list:data.user_ids.map(user_id=>({user_id,in_black_list:true}))}
   })}}}}};
 const modules={'@larksuite/channel':{createLarkChannel:()=>channel},'node:readline':{createInterface:()=>({on(){}})}};
 const run=vm.compileFunction(source+'\nreturn run;',['require','process'])(n=>modules[n]||channelRequire(n),{env,stdin:null});
 await run({cmd:'connect',principal:'on_self',app:{client_id:'cli_demo',client_secret:'test',user_info:{open_id:'ou_self'}}});
 const send=(text,overrides={})=>run({cmd:'send',text,to:'ou_self',message:'om_origin',chat:'oc_dm',token:'stable',...overrides});
 return {send,calls};
}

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
