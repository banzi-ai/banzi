'use strict';
// Only generated delivery files and a local stand-in for Feishu's IM client.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const channelPath=require.resolve('../feishu.cjs');
const source=fs.readFileSync(channelPath,'utf8');
const channelRequire=require('node:module').createRequire(channelPath);
const MB=1024*1024;
async function fixture(t,{upload,reply,owner={open:'ou_test',union:'on_test'}}={}){
 const root=fs.mkdtempSync(path.join(os.tmpdir(),'banzi-doc-'));
 const dir=path.join(root,'交付');
 fs.mkdirSync(dir);
 t.after(()=>{
  for(const name of fs.readdirSync(dir))fs.unlinkSync(path.join(dir,name));
  fs.rmdirSync(dir);fs.rmdirSync(root);
 });
 const write=(name,data,size)=>{
  const file=path.join(dir,name);
  fs.writeFileSync(file,data);
  if(size)fs.truncateSync(file,size);
  return file;
 };
 const uploads=[],sent=[];
 const im={
  file:{create:async({data})=>{
   const chunks=[];
   for await(const chunk of data.file)chunks.push(chunk);
   uploads.push({kind:data.file_type,name:data.file_name,bytes:Buffer.concat(chunks)});
   return upload?upload():{code:0,data:{file_key:'file_document'}};
  }},
  message:{create:async q=>{
   sent.push(q);
   return {code:0,data:{message_id:'om_plan'}};
  },reply:async q=>{
   sent.push(q);
   return reply?reply():{code:0,data:{message_id:'om_receipt',chat_id:'oc_dm'}};
  }}
 };
 const channel={connect:async()=>{},on:()=>{},rawClient:{im:{v1:im}},
  getAppInfo:async({userIdType})=>({ownerId:userIdType==='open_id'?owner.open:owner.union})};
 const mocks={'@larksuite/channel':{createLarkChannel:()=>channel},'node:readline':{createInterface:()=>({on(){}})}};
 const run=vm.compileFunction(source+'\nreturn run;',['require','process'])(n=>mocks[n]||channelRequire(n),{stdin:null});
 await run({cmd:'connect',app:{client_id:'cli_test',client_secret:'test',user_info:{open_id:'ou_test'}},principal:'on_test'});
 const send=(file,token='stable')=>run({cmd:'send',to:'ou_test',message:'om_source',chat:'oc_dm',file,token});
 const plan=changes=>run({cmd:'send',id:'test',to:'ou_test',text:'**今日计划**',token:'stable',
  planOwner:{clientId:'cli_test',principal:'on_test'},...changes});
 return {dir,write,send,uploads,sent,plan};
}
test('owner plans create a Markdown DM only to the verified application owner',async t=>{
 const f=await fixture(t);
 assert.deepEqual(await f.plan(),{state:'飞书已接受',receipt:'om_plan'});
 assert.deepEqual(f.sent,[{params:{receive_id_type:'open_id'},data:{
  receive_id:'ou_test',uuid:'stable',msg_type:'post',
  content:JSON.stringify({zh_cn:{content:[[{tag:'md',text:'**今日计划**'}]]}})
 }}]);
 assert.equal(f.uploads.length,0);
});
test('owner plans refuse mismatches, extra fields, reply targets and attachments before sending',async t=>{
 const f=await fixture(t);
 for(const change of [
  {to:'ou_guest'}, {planOwner:null}, {planOwner:[]}, {planOwner:{}},
  {planOwner:{clientId:'cli_other',principal:'on_test'}},
  {planOwner:{clientId:'cli_test',principal:'on_other'}},
  {planOwner:{clientId:'cli_test',principal:'on_test',extra:true}},
  {chat:'oc_dm'}, {message:'om_source'}, {file:f.write('plan.md','test')},
  {referralAvatar:'01'}, {hasMedia:true}, {readRevision:true}, {toOverride:'ou_guest'},
  {text:'收到'}, {text:'Received'}, {text:''}, {text:[]}, {token:''}
 ])assert.equal((await f.plan(change)).state,'已停止');
 assert.equal(f.uploads.length,0);assert.equal(f.sent.length,0);
});
test('owner proof runs again at delivery even for a previously connected plan channel',async t=>{
 const owner={open:'ou_test',union:'on_test'};
 const f=await fixture(t,{owner});
 owner.union='on_changed';
 await assert.rejects(f.plan(),/unverified/);
 owner.union='on_test';owner.open='ou_changed';
 await assert.rejects(f.plan(),/unverified/);
 assert.equal(f.sent.length,0);
});
test('documents preserve Unicode names, all file bytes and the exact reply target and UUID',async t=>{
 const {write,send,uploads,sent}=await fixture(t);
 for(const ext of ['xlsx','XLS','docx','doc','pdf','csv','pptx','ppt','zip','txt','md','tsv']){
  const name='统计表 甲（复核）.'+ext;
  const bytes=ext==='txt'?Buffer.from('短'):Buffer.from('PK\x03\x04\x00\xff合成文件 '+ext);
  const token='delivery-'+ext;
  assert.deepEqual(await send(write(name,bytes),token),{state:'飞书已接受',receipt:'om_receipt'});
  assert.deepEqual(uploads.at(-1),{kind:'stream',name,bytes});
  assert.deepEqual(sent.at(-1),{path:{message_id:'om_source'},
   data:{uuid:token,msg_type:'file',content:JSON.stringify({file_key:'file_document'})}});
 }
 assert.equal(uploads.length,12);
 assert.equal(sent.length,12);
});
test('document upload honors the existing 30 MB boundary and accepts a top-level SDK key',async t=>{
 const f=await fixture(t,{upload:()=>({file_key:'file_direct'})});
 assert.equal((await f.send(f.write('压缩包.zip','ZIP',30*MB))).state,'飞书已接受');
 assert.equal(f.uploads[0].bytes.length,30*MB);
 assert.equal(JSON.parse(f.sent[0].data.content).file_key,'file_direct');
 assert.deepEqual(await f.send(f.write('超限.pdf','PDF',30*MB+1)),{state:'明确失败',reason:'mediaTooLarge'});
 assert.equal(f.uploads.length,1);assert.equal(f.sent.length,1);
});
test('bad paths, empty files, links, executables and mislabeled media stay local',async t=>{
 const f=await fixture(t);
 const link=path.join(f.dir,'别名.xlsx');
 fs.linkSync(f.write('多链接.xlsx','PK'),link);
 const safe=f.write('文件.xlsx','PK');
 for(const file of [path.basename(safe),f.dir+path.sep+'..'+path.sep+'交付'+path.sep+path.basename(safe),
  link,f.write('空表.xlsx',''),f.write('工具.exe','MZ'),f.write('伪装.png','invalid image data'),
  f.write('伪装.mp4','invalid video data'),path.join(f.dir,'不存在.docx')]){
  assert.equal((await f.send(file)).state,'明确失败');
 }
 assert.equal(f.uploads.length,0);assert.equal(f.sent.length,0);
});
test('an upload failure never posts an empty reply, and a lost reply is never retried',async t=>{
 const failed=await fixture(t,{upload:()=>({code:12})});
 assert.deepEqual(await failed.send(failed.write('日报.xlsx','PK')),{state:'明确失败',reason:'uploadFailed'});
 assert.equal(failed.sent.length,0);
 const lost=await fixture(t,{reply:()=>{throw Error('offline')}});
 assert.deepEqual(await lost.send(lost.write('日报.xlsx','PK')),{state:'回执不明'});
 assert.equal(lost.uploads.length,1);assert.equal(lost.sent.length,1);
});
