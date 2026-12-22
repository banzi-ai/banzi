'use strict';
// Exercise the actual JSON command path with an isolated, in-memory Feishu client.
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const {Readable}=require('node:stream');
const {setTimeout:wait}=require('node:timers/promises');
const channelPath=require.resolve('../feishu.cjs');
const source=fs.readFileSync(channelPath,'utf8');
const channelRequire=require('node:module').createRequire(channelPath);
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/qZkAAAAASUVORK5CYII=','base64');
const mp4=Buffer.from('000000186674797069736f6d0000020069736f6d6d703431','hex');
const mov=Buffer.from('0000001466747970717420200000000071742020','hex');
const video={file_key:'file_video',file_name:'clip.MP4',image_key:'img_cover'};
const image={file_key:'file_photo',file_name:'原图.PNG'};
const resource=(buf,headers={})=>({headers,getReadableStream:()=>Readable.from([buf])});
async function setup(t,{get,list,dialogues=[],reply,upload,visible=()=>true,detail,black}={}){
 const stage=fs.mkdtempSync(path.join(os.tmpdir(),'test-media-'));
 t.after(()=>{for(const f of fs.readdirSync(stage))fs.unlinkSync(path.join(stage,f));fs.rmdirSync(stage)});
 const calls=[],events=[],handlers={},uploads=[],sent=[];
 const put=async({data})=>{
  const stream=data.image||data.file;
  let bytes=0,first;
  for await(const chunk of stream){bytes+=chunk.length;first??=chunk}
  uploads.push({bytes,first,kind:data.image_type??data.file_type,name:data.file_name});
  if(upload)return upload(data);
  return data.image?{image_key:'img_new'}:{data:{file_key:'file_new'}};
 };
 const post=async q=>{
  sent.push(q);
  return reply?reply(q):{code:0,data:{message_id:'om_reply',chat_id:'oc_one'}};
 };
 const im={image:{create:put},file:{create:put},message:{list,reply:post,create:post,get:detail},
  messageResource:{get:async q=>{
   calls.push(q);
   if(get)return get(q);
   return resource(q.path.file_key==='file_video'?mp4:png);
  }}};
 const channel={connect:async()=>{},on:(key,f)=>{handlers[key]=f},
  getAppInfo:async({userIdType})=>({ownerId:userIdType==='open_id'?'ou_self':'on_self'}),
  rawClient:{im:{v1:im},application:{v6:{applicationVisibility:{
   checkWhiteBlackList:async({data})=>({code:0,data:{user_visibility_list:data.user_ids.map(user_id=>({user_id,in_white_list:visible(user_id),in_black_list:black}))}})
  }}}}};
 const modules={'@larksuite/channel':{createLarkChannel:()=>channel},'node:readline':{createInterface:()=>({on(){}})}};
 const run=vm.compileFunction(source+'\nreturn run;',['require','process'])(n=>modules[n]||channelRequire(n),
  {env:{BANZI_ALLOW_GUESTS:'1'},stdin:null,stdout:{write:s=>events.push(JSON.parse(s))}});
 await run({cmd:'connect',principal:'on_self',app:{client_id:'cli_app',client_secret:'demo',user_info:{open_id:'ou_self'}},stage,dialogues});
 const push=(message_type,data,id='om_test',senderId='ou_self')=>handlers.message({
  senderType:'user',senderId,messageId:id,chatId:'oc_one',chatType:'p2p',
  raw:{app_id:'cli_app',sender:{sender_type:'user',sender_id:{open_id:senderId}},
   message:{chat_type:'p2p',chat_id:'oc_one',message_id:id,message_type,create_time:'321',content:JSON.stringify(data)}}});
 const write=(name,data,size)=>{const f=path.join(stage,name);fs.writeFileSync(f,data);if(size)fs.truncateSync(f,size);return f};
 const send=(file,opts)=>run({cmd:'send',to:'ou_self',message:'om_source',chat:'oc_one',token:'stable',file,...opts});
 return {stage,calls,events,uploads,sent,push,write,send,run};
}
test('media and video, file originals and rich-text attachments use the owning message and correct resource type',async t=>{
 const f=await setup(t);
 for(const type of ['media','video','file'])await f.push(type,video,'om_'+type);
 await f.push('file',image,'om_picture');
 await f.push('post',{zh_cn:{content_v2:[[{tag:'text',text:'look'},{tag:'media',...video}]]},files:[video,image]},'om_post');
 await f.push('post',{files:[video]},'om_only');
 assert.deepEqual(f.events.map(x=>x.files.map(n=>path.extname(n))),[['.mp4'],['.mp4'],['.mp4'],['.png'],['.mp4','.png'],['.mp4']]);
 assert.equal(f.events[4].text.trim(),'look');
 assert.deepEqual(f.calls.map(q=>q.path.message_id),['om_media','om_video','om_file','om_picture','om_post','om_post','om_only']);
 assert.ok(f.calls.every(q=>q.params.type==='file'&&q.path.file_key!=='img_cover'));
 for(const name of fs.readdirSync(f.stage)){
  assert.match(name,/^[a-f0-9-]+\.(png|mp4)$/);
  assert.deepEqual(fs.readFileSync(path.join(f.stage,name)),name.endsWith('.mp4')?mp4:png);
 }
});
test('a file tag with its name in the post attachment zone is fetched just once',async t=>{
 const f=await setup(t,{get:async()=>resource(Buffer.from('abc'))});
 const item={file_key:'file_text',file_name:'文档.txt'};
 await f.push('post',{zh_cn:{content:[[{tag:'file',file_key:item.file_key}]]},files:[item]});
 assert.equal(f.calls.length,1);
 assert.deepEqual(Object.values(f.events[0].fileNames),[item.file_name]);
});
test('offline file catchup skips seen and wrong-sender messages',async t=>{
 const item=(message_id,id='ou_self')=>({message_id,chat_id:'oc_one',sender:{id,id_type:'open_id',sender_type:'user'},
  create_time:'1010',msg_type:'file',body:{content:JSON.stringify(video)}});
 const f=await setup(t,{dialogues:[{chat:'oc_one',from:'ou_self',at:1000,seen:['om_seen']}],
  list:async()=>({code:0,data:{items:[item('om_seen'),item('om_other','ou_wrong'),item('om_recover')]}})});
 for(let i=0;i<100&&!f.events.length;i++)await wait(5);
 assert.deepEqual(f.events.map(e=>e.message),['om_recover']);
 assert.match(f.events[0].files[0],/\.mp4$/);
});
test('an executable, fake video, JSON error, folder and oversized resource are never staged',async t=>{
 const f=await setup(t,{get:async q=>{
  if(q.path.message_id==='om_big')return resource(mp4,{'content-length':String(100*1024*1024+1)});
  if(q.path.message_id==='om_json')return resource(Buffer.from('{"code":5000}'));
  return resource(png);
 }});
 await f.push('file',{...video,file_name:'skip.exe'});
 await f.push('file',{...video,is_folder:true});
 await f.push('media',video,'om_fake');
 await f.push('file',video,'om_json');
 await f.push('media',video,'om_big');
 assert.deepEqual(f.calls.map(q=>q.path.message_id),['om_fake','om_json','om_big']);
 assert.ok(f.events.every(e=>e.type==='failure'));
 assert.equal(f.events[4].reason,'mediaTooLarge');
 assert.deepEqual(fs.readdirSync(f.stage),[]);
});
// Synthetic resource bytes. The SDK returns the attachment stream separately
// from the filename and key in the P2P event (or message history).
const docs=[
 ['统计 表（最终）.XLSX',Buffer.from('PK\x03\x04\x14\x00\x06\x00\x08\x00[Content_Types].xml xl/workbook.xml')],
 ['合同.docx',Buffer.from('PK\x03\x04\x14\x00\x06\x00\x08\x00[Content_Types].xml word/document.xml')],
 ['说明.pdf',Buffer.from('%PDF-1.7\n1 0 obj\nendobj\n%%EOF\n')],
 ['便签.txt',Buffer.from('你好')],
 ['账单.csv',Buffer.from('\uFEFF日期,销售额\r\n周一,12\r\n周二,30\r\n')],
 ['资料.zip',Buffer.from('PK\x03\x04\x14\x00\x00\x00\x08\x00README.txt')],
 ['旧表.xls',Buffer.from('d0cf11e0a1b11ae10000000000000000','hex')],
 ['旧文档.doc',Buffer.from('d0cf11e0a1b11ae10000000000000000','hex')],
 ['中文导出.csv',Buffer.from('c8d5c6da2cbdf0b6ee0d0a31322c33340d0a','hex')],
 ['说明.txt',Buffer.from('\uFEFF中文内容','utf16le')]
].map(([file_name,bytes],i)=>({node:{file_key:'file_v3_demo-'+i,file_name,file_size:bytes.length},bytes}));
const sheet=docs[0];
function documentResource({path:{file_key}}){
 const {bytes}=docs.find(d=>d.node.file_key===file_key);
 return {headers:{'content-type':'application/octet-stream','content-length':String(bytes.length)},
  getReadableStream:()=>Readable.from([bytes.subarray(0,2),bytes.subarray(2)])};
}
function storedDocument(f,event,index,{node,bytes}){
 assert.equal(event.type,'in');
 const name=event.files[index];
 assert.match(name,/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}\.[a-z0-9]+$/);
 assert.equal(path.extname(name),path.extname(node.file_name).toLowerCase());
 assert.equal(event.fileNames[name],node.file_name);
 assert.deepEqual(fs.readFileSync(path.join(f.stage,name)),bytes);
}
test('standalone office, PDF, short text, Chinese CSV and ZIP files preserve names and raw bytes',async t=>{
 const f=await setup(t,{get:documentResource});
 for(const [i,doc] of docs.entries()){
  const id='om_document_'+i;
  await f.push('file',doc.node,id);
  const event=f.events[i];
  storedDocument(f,event,0,doc);
  assert.equal(event.message,id);
  assert.deepEqual(Object.keys(event.fileNames),event.files);
  assert.deepEqual(f.calls[i],{path:{message_id:id,file_key:doc.node.file_key},params:{type:'file'}});
 }
 assert.equal(f.calls.length,docs.length);
 assert.equal(fs.readdirSync(f.stage).length,docs.length);
});
test('localized post deduplicates repeated attachment keys, not names, alongside images and videos',async t=>{
 const second={node:{...sheet.node,file_key:'file_duplicate_name'},bytes:Buffer.concat([sheet.bytes,Buffer.from('2')])};
 const f=await setup(t,{get:async q=>{
  const key=q.path.file_key;
  if(key===second.node.file_key)return resource(second.bytes);
  if(key==='img_post')return resource(png);
  if(key===video.file_key)return resource(mp4);
  return documentResource(q);
 }});
 await f.push('post',{zh_cn:{title:'资料',content_v2:[
  [{tag:'text',text:'请核对'},{tag:'file',...sheet.node},{tag:'img',image_key:'img_post'}],
  [{tag:'media',...video},{tag:'file',...second.node}]]},files:[sheet.node,video,second.node]},'om_mixed');
 const [event]=f.events;
 assert.equal(event.type,'in');
 assert.match(event.text,/请核对/);
 assert.deepEqual(f.calls.map(q=>[q.path.file_key,q.params.type]),[
  [sheet.node.file_key,'file'],['img_post','image'],[video.file_key,'file'],[second.node.file_key,'file']]);
 assert.ok(f.calls.every(q=>q.path.message_id==='om_mixed'));
 assert.deepEqual(event.files.map(n=>path.extname(n)),['.xlsx','.png','.mp4','.xlsx']);
 assert.equal(new Set(event.files).size,4);
 storedDocument(f,event,0,sheet);
 storedDocument(f,event,3,second);
 assert.deepEqual(Object.keys(event.fileNames).sort(),[event.files[0],event.files[3]].sort());
 assert.deepEqual(fs.readFileSync(path.join(f.stage,event.files[1])),png);
 assert.deepEqual(fs.readFileSync(path.join(f.stage,event.files[2])),mp4);
});
test('a files-only post and a second message using the same key each receive a distinct original',async t=>{
 const f=await setup(t,{get:documentResource});
 await f.push('post',{files:docs.map(d=>d.node)},'om_files');
 await f.push('file',sheet.node,'om_again');
 docs.forEach((d,i)=>storedDocument(f,f.events[0],i,d));
 storedDocument(f,f.events[1],0,sheet);
 assert.notEqual(f.events[0].files[0],f.events[1].files[0]);
 assert.deepEqual(f.calls.map(q=>q.path.message_id),[...docs.map(()=>'om_files'),'om_again']);
});
test('history recovers file and post originals while ignoring seen, edited, deleted or unrelated messages',async t=>{
 const item=(message_id,fields={})=>({message_id,chat_id:'oc_one',create_time:'1010',
  sender:{id:'ou_self',id_type:'open_id',sender_type:'user'},msg_type:'file',
  body:{content:JSON.stringify(sheet.node)},...fields});
 const f=await setup(t,{dialogues:[{chat:'oc_one',from:'ou_self',at:1000,seen:['om_seen']}],
  get:documentResource,list:async()=>({code:0,data:{items:[item('om_seen'),item('om_wrong',{chat_id:'oc_other'}),
   item('om_changed',{updated:true}),item('om_deleted',{deleted:true}),item('om_sheet'),
   item('om_report',{msg_type:'post',body:{content:JSON.stringify({content:[[{tag:'file',...docs[2].node}]]})}})]}})});
 for(let i=0;i<200&&f.events.length<2;i++)await wait(5);
 assert.deepEqual(f.events.map(e=>e.message),['om_sheet','om_report']);
 assert.deepEqual(f.calls.map(q=>q.path.message_id),['om_sheet','om_report']);
 storedDocument(f,f.events[0],0,sheet);
 storedDocument(f,f.events[1],0,docs[2]);
});
test('missing resources and broken streams discard all files from the failed post and unblock later DMs',async t=>{
 const f=await setup(t,{get:async q=>{
  if(q.path.file_key==='file_missing')throw Error('synthetic missing resource');
  if(q.path.file_key==='file_broken')return {getReadableStream:()=>Readable.from((async function*(){
   yield sheet.bytes;throw Error('synthetic disconnect');
  })())};
  return documentResource(q);
 }});
 for(const key of ['file_missing','file_broken']){
  await f.push('post',{files:[sheet.node,{...sheet.node,file_key:key}]},'om_'+key);
  assert.equal(f.events.at(-1).type,'failure');
  assert.deepEqual(fs.readdirSync(f.stage),[]);
 }
 assert.deepEqual(f.calls.map(q=>q.path.file_key),[sheet.node.file_key,'file_missing',sheet.node.file_key,'file_broken']);
 await f.push('file',sheet.node,'om_later');
 storedDocument(f,f.events.at(-1),0,sheet);
});
test('empty or mislabeled documents and resource errors cannot pass as user files',async t=>{
 const invalid=[['空表.xlsx',Buffer.alloc(0)],['空文档.txt',Buffer.alloc(0)],
  ['假表.xlsx',png],['假文档.docx',Buffer.from('MZ invalid executable')],
  ['假报告.pdf',sheet.bytes],['假压缩包.zip',mp4],
  ['错误.xlsx',Buffer.from('{"code":5000}'),{'content-type':'application/json'}]];
 const f=await setup(t,{get:async q=>{
  const [,bytes,headers]=invalid[Number(q.path.message_id.slice(3))];
  return resource(bytes,headers);
 }});
 for(const [i,[file_name]] of invalid.entries()){
  await f.push('file',{file_name,file_key:'file_bad'},'om_'+i);
  assert.equal(f.events.at(-1).type,'failure',file_name);
 }
 assert.deepEqual(fs.readdirSync(f.stage),[]);
});
test('invalid resource keys fail before download and oversized documents never reach staging',async t=>{
 const f=await setup(t,{get:async()=>resource(sheet.bytes,{'content-length':String(100*1024*1024+1)})});
 for(const file_key of [undefined,'file_bad/../key','img_wrong']){
  await f.push('file',{...sheet.node,file_key});
  assert.equal(f.events.at(-1).type,'failure');
 }
 assert.equal(f.calls.length,0);
 await f.push('file',sheet.node,'om_oversized');
 assert.deepEqual(f.events.at(-1),{type:'failure',reason:'mediaTooLarge'});
 assert.equal(f.calls.length,1);
 assert.deepEqual(fs.readdirSync(f.stage),[]);
});
test('unsafe names never determine storage paths or propagate as delivery names',async t=>{
 const f=await setup(t,{get:documentResource});
 const bad=['../'+path.basename(f.stage)+'/原表.xlsx','..\\'+path.basename(f.stage)+'\\原表.xlsx',
  '子目录/原表.xlsx','子目录\\原表.xlsx','原表\r\n其他.xlsx','原表\u0000.xlsx'];
 for(const [i,file_name] of bad.entries()){
  await f.push('file',{...sheet.node,file_name},'om_name_'+i);
  const event=f.events.at(-1);
  if(event.type==='failure')continue;
  assert.equal(event.type,'in');
  assert.equal(event.files.length,1);
  const [stored]=event.files;
  assert.match(stored,/^[0-9a-f-]{36}\.xlsx$/);
  assert.equal(event.fileNames?.[stored]??stored,stored);
 }
 assert.deepEqual(fs.readdirSync(f.stage).sort(),f.events.flatMap(e=>e.files??[]).sort());
});
test('permission denial in an SDK error stream is reported once, with no text or credentials leaked',async t=>{
 const f=await setup(t,{get:async q=>{
  if(q.path.file_key==='file_photo')return resource(png);
  throw {response:{data:Readable.from([Buffer.from('{"code":9999'),Buffer.from('1672,"msg":"private"}')])}};
 }});
 await f.push('post',{title:'private',files:[image,video]});
 assert.deepEqual(f.events,[{type:'failure',reason:'mediaDenied'}]);
 assert.deepEqual(fs.readdirSync(f.stage),[]);
});
test('image and MP4 use their native upload and reply types, stable UUID and original message',async t=>{
 const f=await setup(t);
 for(const [filename,bytes] of [['图片.png',png],['短片.mp4',mp4]]){
  assert.deepEqual(await f.send(f.write(filename,bytes)),{state:'飞书已接受',receipt:'om_reply'});
 }
 assert.deepEqual(f.uploads.map(u=>u.kind),['message','mp4']);
 assert.deepEqual(f.uploads.map(u=>u.first),[png,mp4]);
 assert.equal(f.uploads[1].name,'短片.mp4');
 assert.deepEqual(f.sent.map(q=>[q.data.msg_type,JSON.parse(q.data.content)]),[['image',{image_key:'img_new'}],['media',{file_key:'file_new'}]]);
 assert.ok(f.sent.every(q=>q.path.message_id==='om_source'&&q.data.uuid==='stable'));
});
test('MOV and large images send as original files, above the file limit no upload is attempted',async t=>{
 const f=await setup(t);
 await f.send(f.write('clip.mov',mov));
 await f.send(f.write('photo.png',png,10*1024*1024+1));
 assert.deepEqual(await f.send(f.write('too.mp4',mp4,30*1024*1024+1)),{state:'明确失败',reason:'mediaTooLarge'});
 assert.deepEqual(f.uploads.map(u=>u.kind),['stream','stream']);
 assert.deepEqual(f.sent.map(q=>q.data.msg_type),['file','file']);
});
test('failed uploads never create a reply and invalid local files stay local',async t=>{
 const f=await setup(t,{upload:async()=>{throw {response:{data:{code:99991672}}}}});
 assert.deepEqual(await f.send(f.write('image.png',png)),{state:'明确失败',reason:'mediaDenied'});
 for(const name of ['wrong.mp4','fake.exe','missing.png']){
  const file=name==='missing.png'?path.join(f.stage,name):f.write(name,png);
  assert.equal((await f.send(file)).state,'明确失败');
 }
 assert.equal(f.uploads.length,1);
 assert.equal(f.sent.length,0);
});
test('revocation during an upload stops the reply',async t=>{
 let allowed=true;
 const f=await setup(t,{visible:()=>allowed,upload:async()=>{allowed=false;return {file_key:'file_new'}}});
 assert.equal((await f.send(f.write('clip.mp4',mp4),{to:'ou_guest'})).state,'已停止');
 assert.equal(f.sent.length,0);
});
test('indeterminate reply is not retried',async t=>{
 const f=await setup(t,{reply:async()=>{throw Error('timeout')}});
 assert.deepEqual(await f.send(f.write('image.png',png)),{state:'回执不明'});
 assert.equal(f.sent.length,1);
});
test('external DM allows the matching reply, never a blind send or a different DM',async t=>{
 const record={message_id:'om_source',chat_id:'oc_one',sender:{sender_type:'user',id_type:'open_id',id:'ou_guest'},
  create_time:'321',deleted:false,updated:false};
 const f=await setup(t,{visible:()=>false,black:false,detail:async()=>({code:0,data:{items:[record]}})});
 const reply={at:321,to:'ou_guest',text:'收到'};
 for(const changed of [{message:null},{to:'ou_other'},{chat:'oc_other'},{at:320}]){
  await assert.rejects(f.send(null,{...reply,...changed}));
 }
 assert.equal(f.sent.length,0);
 assert.equal((await f.send(null,reply)).state,'飞书已接受');
 assert.equal((await f.send(null,{...reply,text:'done'})).state,'飞书已接受');
 assert.equal(f.sent.length,2);
 assert.ok(f.sent.every(x=>x.path.message_id==='om_source'));
});

function mediaItem(msg_type,content,who='ou_guest'){
 return {message_id:'om_source',chat_id:'oc_one',sender:{sender_type:'user',id_type:'open_id',id:who},
  create_time:'321',msg_type,body:{content:JSON.stringify(content)},deleted:false,updated:true};
}
const lookup=(...items)=>({code:0,data:{items}});
async function inbound(f,item){
 await f.push(item.msg_type,JSON.parse(item.body.content),item.message_id,item.sender.id);
 const {type,message,from,at,chat,mediaProof,media}=f.events.at(-1);
 assert.equal(type,'in');
 assert.match(mediaProof,/^[a-f0-9]{64}$/);
 assert.equal(media,undefined);
 return {cmd:'access',message,from,at,chat,mediaProof,hasMedia:true};
}
test('a verified image survives a metadata-only update at intake, dispatch, ACK and reply',async t=>{
 for(const who of ['ou_guest','ou_listed','ou_self']){
  const item=mediaItem('image',{image_key:'img_photo'},who);
  let reads=0;
  const f=await setup(t,{visible:()=>who==='ou_listed',black:false,detail:async q=>{
   assert.equal(q.path.message_id,item.message_id);
   reads++;return lookup(item);
  }});
  const row=await inbound(f,item);
  for(const boundDirect of [false,true]){
   const access=await f.run({...row,boundDirect});
   assert.equal(access.ok,true);
   assert.equal(!!access.direct,who==='ou_guest');
  }
  for(const text of ['收到','done']){
   const ack=await f.send(null,{...row,cmd:'send',to:who,text});
   assert.equal(ack.state,'飞书已接受');
  }
  assert.equal(reads,4);
  assert.equal(f.sent.length,2);
  assert.equal(f.calls.length,1);
  assert.ok(!JSON.stringify(f.events).includes('img_photo'));
  assert.ok(!JSON.stringify(f.sent).includes(row.mediaProof));
 }
});
test('updated original files, videos and rich posts bind every resource, name and caption',async t=>{
 const post={zh_cn:{title:'sample',content:[[{tag:'text',text:'initial'},{tag:'img',image_key:'img_picture'}]]},
  files:[sheet.node,video]};
 const get=q=>q.path.file_key==='file_video'?resource(mp4):
  q.path.file_key.startsWith('img_')?resource(png):documentResource(q);
 for(const [type,raw] of [['media',video],['video',video],['file',sheet.node],['post',post]]){
  const row=mediaItem(type,raw);
  const f=await setup(t,{get,visible:()=>false,black:false,detail:async()=>lookup(row)});
  const dm=await inbound(f,row);
  row.body.content=JSON.stringify(Object.fromEntries(Object.entries(raw).reverse()),null,2);
  assert.equal((await f.run({...dm})).ok,true);
  const changes=type==='post'?[
   {...post,files:[video,sheet.node]},
   {...post,files:[sheet.node]},
   {...post,zh_cn:{...post.zh_cn,title:'different'}},
   {...post,zh_cn:{content:[[{tag:'text',text:'replaced'}]]}}
  ]:[{...raw,file_key:'file_other'},{...raw,file_name:'renamed.xlsx'}];
  for(const replacement of changes){
   row.body.content=JSON.stringify(replacement);
   assert.deepEqual(await f.run({...dm}),{ok:null,mediaIssue:'changed'});
   assert.deepEqual(await f.send(null,{...dm,cmd:'send',to:dm.from,text:'收到'}),{state:'已停止',mediaIssue:'changed'});
  }
  assert.equal(f.sent.length,0);
 }
});
test('missing signatures, deletion or mismatched routes cannot authorize stale media or revoke a teammate',async t=>{
 const item=mediaItem('image',{image_key:'img_original'});
 let reply=lookup(item);
 const f=await setup(t,{visible:()=>false,black:false,detail:async()=>reply});
 const dm=await inbound(f,item);
 for(const change of [{message_id:'om_other'},{chat_id:'oc_other'},{create_time:'322'},{chat_type:'group'},
    {sender:{...item.sender,id:'ou_other'}},{sender:null},{updated:undefined},{deleted:undefined},
    {body:{}},{body:{content:'not JSON'}}]){
  reply=lookup({...item,...change});
  assert.deepEqual(await f.run({...dm}),{ok:null,mediaIssue:'unverified'});
 }
 reply=lookup(item);
 for(const change of [{mediaProof:undefined},{mediaProof:'wrong'},{at:0},{readRevision:true}]){
  assert.deepEqual(await f.run({...dm,...change}),{ok:null,mediaIssue:'unverified'});
 }
 reply=lookup({...item,deleted:true});
 assert.deepEqual(await f.run({...dm}),{ok:null,mediaIssue:'deleted'});
 reply=lookup({...item,updated:false});
 assert.equal((await f.run({...dm,mediaProof:undefined})).ok,true);
 reply=lookup({...item,updated:false,msg_type:'text'});
 assert.deepEqual(await f.run({...dm,mediaProof:undefined}),{ok:null,mediaIssue:'unverified'});
 reply=lookup({...item,updated:false,msg_type:'file'});
 assert.deepEqual(await f.run({...dm}),{ok:null,mediaIssue:'changed'});
 reply=lookup({...item,message_id:'om_other'});
 assert.deepEqual(await f.run({...dm,message:'om_other'}),{ok:null,mediaIssue:'changed'});
 reply={code:503};
 assert.deepEqual(await f.run({...dm}),{ok:null});
});
test('blocked sender and a media change during upload prevent actual sends',async t=>{
 const item=mediaItem('image',{image_key:'img_original'});
 let reads=0;
 const detail=async()=>{reads++;return lookup(item)};
 const blocked=await setup(t,{black:true,detail});
 const dm=await inbound(blocked,item);
 assert.deepEqual(await blocked.run({...dm}),{ok:false});
 assert.equal(reads,0);
 const f=await setup(t,{visible:()=>false,black:false,detail,upload:async()=>{
  item.deleted=true;
  return {file_key:'file_new'};
 }});
 const reply=await f.send(f.write('outgoing.mp4',mp4),{...dm,cmd:'send',to:dm.from});
 assert.deepEqual(reply,{state:'已停止',mediaIssue:'deleted'});
 assert.equal(f.sent.length,0);
 assert.equal(reads,2);
});
test('a restricted single-message endpoint uses only a unique, verified history entry',async t=>{
 const item=mediaItem('image',{image_key:'img_original'},'ou_self');
 let rows=[item],more=false;
 const f=await setup(t,{detail:async()=>{throw {response:{data:{code:99991672}}}},list:async({params})=>{
  assert.deepEqual(params,{container_id_type:'chat',container_id:'oc_one',start_time:'0',end_time:'1',page_size:50});
  return {code:0,data:{items:rows,has_more:more}};
 }});
 const dm=await inbound(f,item);
 assert.equal((await f.run({...dm})).ok,true);
 rows=[item,item];
 assert.deepEqual(await f.run({...dm}),{ok:null,mediaIssue:'unverified'});
 rows=[{...item,message_id:'om_different'}];
 assert.deepEqual(await f.run({...dm}),{ok:null,mediaIssue:'unverified'});
 rows=[item];more=true;
 assert.deepEqual(await f.run({...dm}),{ok:null,mediaIssue:'unverified'});
});
