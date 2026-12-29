'use strict';
const {createLarkChannel}=require('@larksuite/channel');
const {enroll,minimal}=require('./register.cjs');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {pipeline}=require('node:stream/promises');
const io=require('node:readline').createInterface({input:process.stdin});
const emit=o=>process.stdout.write(JSON.stringify(o)+'\n');
const logger=Object.fromEntries(['log','warn','error','trace','info','debug','fatal'].map(k=>[k,()=>{}]));
let ch,app,principal,stage,recover,updateInbound,verifiedChannel;
const allowGuests=(process.env?.BANZI_ALLOW_GUESTS??'1')==='1';
const english=process.env?.BANZI_LANG==='en';
const check=ok=>{if(!ok)throw Error('unverified')};
function start(b){
 verifiedChannel=undefined;
 app=minimal(b);
 // Do not enumerate the roster. Only read names for a verified message.
 ch=createLarkChannel({appId:app.client_id,appSecret:app.client_secret,logger,resolveSenderNames:false,includeRawEvent:true,
  policy:{...(allowGuests?{dmMode:'open'}:{dmMode:'allowlist',dmAllowlist:[app.user_info.open_id]}),
    requireMention:true,respondToMentionAll:false,
    botLoopGuard:{enabled:true,scope:'chat',onTrip:'reject'}},
  safety:{chatQueue:{enabled:true,mergeWhileBusy:false},batch:{text:{maxMessages:1,delayMs:0,longDelayMs:0}}}});
}
async function proof(){
 const a=await ch.getAppInfo({userIdType:'open_id'});
 check(a?.ownerId===app.user_info.open_id);
 const u=await ch.getAppInfo({userIdType:'union_id'});
 check(/^on_[\w-]+$/.test(u?.ownerId));
 return u.ownerId;
}
// An SDK event verified by parse() binds the entire message, including the
// resource keys, file names, captions, locale variants and attachment order.
// Object key order and JSON whitespace can differ in the subsequent GET.
function signMessage(fields){
 const canonical=JSON.stringify(fields,
  (_,v)=>v&&typeof v==='object'&&!Array.isArray(v)
   ?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
 return crypto.createHmac('sha256',app.client_secret).update(canonical).digest('hex');
}
function mediaProof(who,dm,type,body){
 return signMessage(['banzi-media-v1',app.client_id,'p2p',who,dm.chat,dm.message,dm.at,type,body]);
}
function checkedBotId(id){
 check(typeof id==='string'&&/^ou_[\w-]+$/.test(id));
 return id;
}
const botId=()=>checkedBotId(ch.getBotIdentity().openId);
// A verify-only client has no websocket and the SDK has not populated its
// identity yet. Use the same authenticated endpoint as the SDK, once per
// check. Never accept a caller-supplied identity or keep one across checks.
async function verifiedBotId(channel){
 check(channel===ch&&channel===verifiedChannel);
 let info;
 try{info=channel.getBotIdentity?.()}
 catch(error){if(error?.code!=='not_connected')throw error}
 if(info!=null)return checkedBotId(info.openId);
 const result=await channel.rawClient.request({url:'/open-apis/bot/v3/info',method:'GET'});
 check(channel===ch&&channel===verifiedChannel&&(result?.code===undefined||result.code===0)
    &&result?.bot&&(!Object.hasOwn(result.bot,'app_id')||result.bot.app_id===app.client_id));
 return checkedBotId(result.bot.open_id);
}
function groupProof(who,row,type,body,slots,self=botId()){
 const fields=[app.client_id,self,who,row.chat,row.message,row.at,type,body];
 // Events identify a bot by open ID. Only the authenticated message GET
 // below establishes its app ID. Pin both for every subsequent access.
 if(row.botMention===true)return signMessage(['banzi-peer-mention-v1',...fields,slots,row.senderApp||'']);
 return slots?signMessage(['banzi-mention-v2',...fields,slots]):signMessage(['banzi-mention-v1',...fields]);
}
// Some message reads omit parent_id. Bind only the direct quote from the
// original event, never an ancestor, to the verified mention and its bot.
const quoteProof=(proof,id)=>signMessage(['banzi-group-quote-v1',proof,id]);
const groupCommand=j=>['group','groupProof','botMention','senderApp'].some(k=>Object.hasOwn(j,k));
async function originalPost(j){
 const get=async params=>{
  try{return await ch.rawClient.im.v1.message.get({path:{message_id:j.message},params})}
  catch(err){return {code:err?.response?.data?.code??err?.code}}
 };
 const params={user_id_type:'open_id'};
 if(j.includeName===true){
  const withName=await get({...params,with_sender_name:true});
  if(![230027,99991672].includes(withName?.code))return withName;
 }
 return get(params);
}
// Only a signed mention may create a group reply. Recheck just that
// message before dispatch and every send, including after a restart or upload.
// No DM grants, directory names, chat history or other messages prove a mention.
async function groupAccess(who,j){
 const startedAt=Date.now(),channel=ch;
 const denied={ok:false},unknown={ok:null};
 if(!channel||channel!==verifiedChannel||!allowGuests||j.group!==true||typeof j.groupProof!=='string'||!/^[a-f0-9]{64}$/.test(j.groupProof)
    ||typeof who!=='string'||!/^ou_[\w-]+$/.test(who)||typeof j.chat!=='string'||!/^oc_[\w-]+$/.test(j.chat)
    ||typeof j.message!=='string'||!/^om_[\w-]+$/.test(j.message)||!Number.isSafeInteger(j.at)||j.at<=0
    ||['boundDirect','confirmedRevision','readRevision','referralAvatar','mediaProof','planGuest','planOwner']
      .some(k=>Object.hasOwn(j,k)))return denied;
 const bot=j.botMention===true,initial=j.cmd==='access'&&j.includeName===true;
 if(bot){
  if(who===app.user_info.open_id||(!initial&&!j.senderApp))return denied;
 }else if(Object.hasOwn(j,'botMention')||Object.hasOwn(j,'senderApp'))return denied;
 else if(who===app.user_info.open_id){
  if(await proof()!==principal)return denied;
 }else{
  const res=await ch.rawClient.application.v6.applicationVisibility.checkWhiteBlackList({
   data:{user_ids:[who]},params:{user_id_type:'open_id'},path:{app_id:app.client_id}});
  const list=res?.data?.user_visibility_list;
  if(res?.code!==0||!Array.isArray(list)||list.length!==1||list[0]?.user_id!==who
     ||typeof list[0].in_black_list!=='boolean')return unknown;
  if(list[0].in_black_list)return denied;
 }
 if(channel!==ch||channel!==verifiedChannel)return denied;
 const result=await originalPost(j);
 if([230002,230013,230050,230110].includes(result?.code))return denied;
 if(result?.code!==0)return unknown;
 const rows=result.data?.items;
 if(!Array.isArray(rows)||rows.length!==1)return denied;
 const item=rows[0],s=item?.sender;
 if(item?.message_id!==j.message||item.chat_id!==j.chat||Number(item.create_time)!==j.at
    ||(item.chat_type!=null&&item.chat_type!=='group')||item.deleted!==false||typeof item.updated!=='boolean'
    ||!s||(bot
     ?(!['app','bot'].includes(s.sender_type)||s.id_type!=='app_id'||typeof s.id!=='string'
       ||!/^cli_[\w-]{1,128}$/.test(s.id)||s.id===app.client_id||(j.senderApp!==undefined&&j.senderApp!==s.id))
     :(s.sender_type!=='user'||s.id_type!=='open_id'||s.id!==who))
    ||typeof item.body?.content!=='string')return denied;
 // GET may omit chat_type and mentions. The event signature also binds the
 // current bot and the original body; reject any contradictory GET metadata.
 if(item.mentions!=null&&!Array.isArray(item.mentions))return denied;
 let slots,self;
 try{self=await verifiedBotId(channel)}catch{return unknown}
 if(channel!==ch||channel!==verifiedChannel||who===self)return denied;
 if(item.mentions?.length){
  try{slots=mentionList(item.mentions,undefined,self).slots}catch{return denied}
 }else if(item.updated)return denied;
 let body;
 try{body=JSON.parse(item.body.content)}catch{return denied}
 // Feishu can set updated even when the body still matches the original
 // event. Require a positive mention check and the exact signed slots then.
 // If GET omits mentions on an unmodified post, only a signed single
 // first mention can match this fallback. Legacy proofs also require no edit.
 const expected=slots??[['@_user_1',true]];
 const signedSlots=groupProof(who,j,item.msg_type,body,expected,self)===j.groupProof;
 if(!signedSlots&&(bot||item.updated||groupProof(who,j,item.msg_type,body,undefined,self)!==j.groupProof))return denied;
 const status={ok:true,group:true};
 if(bot){
  status.senderApp=s.id;
  status.groupProof=groupProof(who,{...j,senderApp:s.id},item.msg_type,body,expected,self);
 }else if(j.includeName===true&&typeof s.sender_name==='string'&&s.sender_name.trim()){
  status.from=who;status.name=s.sender_name.trim();
 }
 // Only the initial, verified receive requests background. Sending a reply,
 // retries of its delivery and all direct messages must never load history.
 if(initial){
  const history=await groupBackground(bot?{...j,from:s.id}:j,item.parent_id,self);
  if(history.context.length)status.groupContext=history.context;
  if(channel!==ch||channel!==verifiedChannel)return denied;
  // GET can mark an unchanged ping as updated. The signed original body
  // and mention slots still have to match, including the exact recipient.
  const soloSlot=!bot&&signedSlots&&expected.length===1&&expected[0][1]&&expected[0][0];
  try{await groupSupplement(j,item,body,history,status,startedAt,self,soloSlot)}
  catch(err){status.groupFileIssue=err?.message==='timeout'?'timeout':'unavailable'}
 }
 return channel===ch&&channel===verifiedChannel?status:denied;
}
function ordinaryText(row,caption=false){
 const data=JSON.parse(row.body.content);
 if(row.msg_type==='text')return data?.text;
 // A pasted sentence can arrive as a rich post with two representations.
 // Validate both, but render only the preferred one. Never turn a mention,
 // attachment or hidden link destination into ordinary discussion.
 if(row.msg_type!=='post'||!data||typeof data!=='object')return;
 const bodies=[data,...Object.keys(data).filter(k=>/^[a-z]{2,3}_[a-z]{2,4}$/i.test(k)).map(k=>data[k])];
 let plain;
 for(const body of bodies){
  if(!body||(!caption&&body.files?.length)||body.title!=null&&typeof body.title!=='string')return;
  for(const lines of [body.content_v2,body.content]){
   if(lines==null)continue;
   if(!Array.isArray(lines))return;
   const parts=[body.title||''];
   for(const line of lines){
    if(!Array.isArray(line))return;
    let text='';
    for(const part of line){
     if(caption&&['img','media','video','file'].includes(part?.tag))continue;
     if(!['text','a','md'].includes(part?.tag)||typeof part.text!=='string')return;
     text+=caption?part.text.replace(/!\[[^\]\r\n]*\]\(img_[\w-]+\)/g,''):part.text;
    }
    parts.push(text);
   }
   const rendered=parts.join('\n').trim();
   if(/@_(?:user_\d+|all)\b|<at\b|!\[[^\]\r\n]*\]\(/i.test(rendered))return;
   if(rendered&&!plain)plain=rendered;
  }
 }
 return plain;
}
function timedOut(err){
 return err?.message==='timeout'||err?.name==='TimeoutError'
    ||['ETIMEDOUT','ECONNABORTED','UND_ERR_CONNECT_TIMEOUT'].includes(err?.code)
    ||[408,504].includes(err?.response?.status);
}
// Retry reads only, never the inbound event or its acknowledgement.
async function listGroupHistory(channel,params){
 for(const ms of [1500,3000]){
  if(channel!==ch||channel!==verifiedChannel)return;
  let timer;
  try{
   return await Promise.race([channel.rawClient.im.v1.message.list({params}),
    new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('timeout')),ms)})]);
  }catch(err){
   if(!timedOut(err))return;
  }finally{clearTimeout(timer)}
 }
}
async function groupBackground(j,parent,self){
 const params={container_id_type:'chat',container_id:j.chat,
  end_time:String(Math.floor(j.at/1000)+1),sort_type:'ByCreateTimeDesc',page_size:50};
 try{
  // A tenant without the history grant can still address its bot normally.
  const channel=ch,result=await listGroupHistory(channel,params);
  if(result?.code!==0||!Array.isArray(result.data?.items))return {context:[]};
  const seen=new Set(),context=[],comments=new Set();
  // Feishu uses second precision for end_time. Replace only positions occupied
  // by this mention or later posts, without scanning past filtered history.
  const prior=row=>row?.message_id!==j.message&&Number(row?.create_time)<=j.at;
  const page=result.data.items.slice(0,params.page_size);
  const rows=page.filter(prior);
  const missing=page.length-rows.length,token=result.data.page_token;
  if(missing&&result.data.has_more===true&&typeof token==='string'&&token){
   const extra=await listGroupHistory(channel,{...params,page_token:token,page_size:missing});
   if(extra?.code===0&&Array.isArray(extra.data?.items))
    rows.push(...extra.data.items.slice(0,missing).filter(prior));
  }
  rows.sort((a,b)=>Number(b.create_time)-Number(a.create_time));
  // Check adjacency before filtering. A file, another mention or a tied
  // timestamp must not make an older post look like part of the same request.
  const before=rows.filter(r=>r.chat_id===j.chat);
  const previous=before[0];
  for(const row of rows){
   const at=Number(row?.create_time),sender=row?.sender;
   if(typeof sender?.id!=='string')continue;
   const human=sender.sender_type==='user'&&sender.id_type==='open_id'&&/^ou_[\w-]+$/.test(sender.id);
   const peer=(sender.sender_type==='app'||sender.sender_type==='bot')&&sender.id_type==='app_id'
      &&/^cli_[\w-]+$/.test(sender.id)&&sender.id!==app.client_id;
   if(!human&&!peer)continue;
   if(!Number.isSafeInteger(at)||at<=0||at>=j.at||row.chat_id!==j.chat
      ||(row.chat_type!=null&&row.chat_type!=='group')||row.message_id===j.message
      ||row.message_id===parent||row.message_id===j.groupQuote?.message
      ||typeof row.message_id!=='string'||!/^om_[\w-]+$/.test(row.message_id)||seen.has(row.message_id)
      ||row.deleted!==false||typeof row.body?.content!=='string'
      ||(row.mentions!=null&&(!Array.isArray(row.mentions)||row.mentions.length)))continue;
   if(row.updated!==false&&!(row.updated===true&&Number(row.update_time)>=at&&Number(row.update_time)<j.at))continue;
   // Use the same 50-message window for attachment records and text. No
   // resource download here. Captions and file names are background only.
   const source=human&&roomMedia(j,row,true,self);
   let raw;
   try{raw=source?mediaSummary(source,ordinaryText(row,true)):ordinaryText(row)}catch{continue}
   if(typeof raw!=='string'||/@_(?:user_\d+|all)\b|<at\b/i.test(raw))continue;
   const full=Array.from(raw.trim()),chars=full.slice(0,1000);
   if(!chars.length)continue;
   seen.add(row.message_id);
   if(!source&&human&&sender.id!==j.from&&sender.id!==self&&!row.updated&&!row.parent_id&&!row.root_id)
    comments.add(row);
   const name=typeof sender.sender_name==='string'?sender.sender_name.trim():'';
   const safeName=/(?:ou|on|om|oc|cli)_[\w-]+|[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(name)?'':name;
   const label=peer?(english?'Bot':'机器人'):'';
   const speaker=Array.from([label,safeName].filter(Boolean).join(' · ')).slice(0,40).join('');
   const entry={at,speaker,text:chars.join('')};
   // Peer replies are context only, never a request carried by a bare mention.
   if(!source&&human&&row===previous&&sender.id===j.from&&chars.length===full.length
      &&(!before[1]||Number(before[1].create_time)<at))entry.previousBySender=true;
   context.push(entry);
  }
  return {context:context.reverse(),rows,comments};
 }catch{return {context:[]}}
}
function mediaSummary(source,caption){
 const labels=[],seen=new Set();
 for(const [type,key,image,doc] of source.media){
  if(seen.has(key))continue;
  seen.add(key);
  const kind=doc?(english?'File':'文件'):type==='image'||image?(english?'Image':'图片'):(english?'Video':'视频');
  labels.push('['+kind+(doc?.name?' '+doc.name:'')+']');
 }
 if(caption)labels.push(caption);
 return labels.join(' ').replace(/(?:ou|on|oc|om|cli|img|file)_[\w-]+/g,'[…]');
}
// Look for a request in the signed mention itself, never in background text,
// file names from history, a sender's display name or an unrelated message.
function ignoreAttachments(text){
 return /(?:不(?:用|要|必|需要|看|读|处理)|别|无需|忽略|跳过).{0,12}(?:附件|文件|图|视频|素材|文档|压缩包|zip|下载|读取)|只看文字|\b(?:ignore|skip|without|do not|don't)\b.{0,40}\b(?:files?|attachments?|images?|videos?|zip|download|read)\b/i.test(text);
}
function fileRequest(text){
 // Asking how to upload an image or requesting a new video is not a
 // reference to anything the other participants have sent.
 const recent=/(?:刚(?:刚|才)?(?:上传|发|传)|(?:前面|之前|上面|刚才|刚刚|上一条|最近|最新|上个|上一个)|(?:发|传)(?:了|过|来|的|给你)|[这那](?:些|个|份|张|段|条|幅|批|两|几)|\b(?:these|those|that|this|earlier|previous|above|latest|sent|uploaded|attached)\b)/i.test(text);
 const action=/(?:查收|收到|查看|看看|看下|看一|[看读]\s*(?:附件|文件|图片?|视频|文档|截图)|检查|审核|解压|识别|分析|对比|比较|处理|打开|读取|读下|读一|提取|解析|审阅|解读|校对|翻译|总结|整理|下载|\b(?:read|inspect|check|look at|review|compare|process|examine|analyze|open|unzip|extract|summarize|translate|download)\b)/i.test(text);
 if((!recent&&!action)||/(?:怎么上传|如何上传|怎样上传|播放量|浏览量|点赞数|\b(?:how to upload|views)\b)/i.test(text))return;
 if(!recent&&/(?:怎么|如何|怎样|生成|制作|新建|创建|写个|\b(?:how to|create|generate)\b)/i.test(text))return;
 const formats=new Set((text.toLowerCase().match(/\b(?:zip|rar|7z|pdf|docx?|xlsx?|pptx?|csv|txt|json|srt)\b/g)||[]));
 const named=/[\p{L}\p{N}_-]\.(?:zip|rar|7z|pdf|docx?|xlsx?|pptx?|csv|txt|json|srt)\b/iu.test(text);
 const image=/(?:图[片像表]|截[图屏]|照片|上图|[张幅]图|(?:看|读|发)(?:看|下|一下|的)?图|配图|海报|封面图|\b(?:images?|photos?|screenshots?|pictures?)\b)/i.test(text);
 const video=/(?:视频|录像|录屏|片段|样片|\b(?:videos?|clips?|mp4|mov)\b)/i.test(text);
 const archive=!formats.size&&/(?:压缩包|解压|\barchives?\b)/i.test(text);
 const document=!formats.size&&/(?:文档|表格|报表|字幕|\b(?:excel|word|spreadsheets?|documents?)\b)/i.test(text);
 if(!formats.size&&!image&&!video&&!archive&&!document
    &&!/(?:附件|文件|素材|刚(?:才|刚)?发的|上面的资料|\b(?:files?|attachments?|uploads?)\b)/i.test(text))return;
 const numeral=text.match(/(\d+|[一两二三四五六七八九]?十[一二三四五六七八九]?|[一两二三四五六七八九])\s*[个份张段幅条]/)?.[1];
 const digit=n=>n==='两'?2:' 一二三四五六七八九'.indexOf(n);
 const [tens,ones]=numeral?.split('十')||[];
 const count=ones!=null?(tens?digit(tens):1)*10+(ones?digit(ones):0)
  :numeral?Number(numeral)||Math.max(0,digit(numeral)):0;
 const many=count>1||/(?:这些|所有|全部|多[个份张段]|几[个份张段]|都看|\b(?:all|files|attachments|videos|photos|images|documents)\b)/i.test(text)
    ||formats.size+Number(image)+Number(video)+Number(archive)+Number(document)>1;
 return {many,count,match:([type,,picture,doc])=>{
  if(!formats.size&&!image&&!video&&!archive&&!document)return true;
  if(doc){
   if(named)return !!doc.name&&text.toLowerCase().includes(doc.name.toLowerCase());
   const compressed=/^(zip|7z|rar|gz|tar)$/.test(doc.ext);
   return formats.has(doc.ext)||(compressed?archive:document);
  }
  return type==='image'||picture?image:video;
 }};
}
function roomMedia(j,row,recent,self){
 const at=Number(row?.create_time),sender=row?.sender;
 if(!Number.isSafeInteger(at)||at<=0||at>=j.at
    ||row.chat_id!==j.chat||(row.chat_type!=null&&row.chat_type!=='group')
    ||typeof row.message_id!=='string'||!/^om_[\w-]{1,128}$/.test(row.message_id)||row.message_id===j.message
    ||row.deleted!==false||row.updated!==false||typeof row.body?.content!=='string'
    ||sender?.sender_type!=='user'||sender.id_type!=='open_id'||typeof sender.id!=='string'
    ||!/^ou_[\w-]+$/.test(sender.id)||sender.id===self
    ||(row.mentions!=null&&(!Array.isArray(row.mentions)||(recent&&row.mentions.length)))
    ||!['file','image','media','video','post'].includes(row.msg_type))return;
 try{
  const body=JSON.parse(row.body.content);
  if(recent&&row.msg_type==='post'&&/@_(?:user_\d+|all)\b|<at\b|"tag"\s*:\s*"at"/i.test(JSON.stringify(body)))return;
  const {media}=contentParts(row.msg_type,body);
  if(media.length&&media.every(([type,key])=>typeof key==='string'&&
       (type==='image'?/^img_[\w-]+$/:/^file_[\w-]+$/).test(key)))
   return {id:row.message_id,at,sender:sender.id,type:row.msg_type,media};
 }catch{} // Unsupported background attachments never invalidate a request.
}
async function readRoomRow(id,budget){
 for(let attempt=0;attempt<2;attempt++){
  const ms=Math.min(3000,budget.left());
  let timer;
  try{
   const result=await Promise.race([
    ch.rawClient.im.v1.message.get({path:{message_id:id},params:{user_id_type:'open_id'}}),
    new Promise((_,reject)=>{timer=setTimeout(()=>reject(new MediaError('timeout')),ms)})
   ]);
   const rows=result?.data?.items;
   check(result?.code===0&&Array.isArray(rows)&&rows.length===1&&rows[0]?.message_id===id);
   return rows[0];
  }catch(err){
   if(!timedOut(err))throw err;
   if(attempt)throw new MediaError('timeout');
  }finally{clearTimeout(timer)}
 }
}
// A separate ping can follow a burst of attachments. Only cross plain comments
// by other people, never a previous request, a quote or another sender's files.
function pingMedia(j,item,row,self){
 if(row.sender?.id!==j.from||row.parent_id||row.root_id
    ||(row.thread_id||'')!==(item.thread_id||''))return;
 return roomMedia(j,row,true,self);
}
function pingAttachments(j,item,{rows=[],comments},self){
 const sources=[];
 for(const [i,row] of rows.entries()){
  const at=Number(row.create_time);
  if(!Number.isSafeInteger(at)||at<=0||at>=j.at
     ||Number(rows[i+1]?.create_time)===at)break;
  if(comments.has(row)&&(row.thread_id||'')===(item.thread_id||''))continue;
  const source=pingMedia(j,item,row,self);
  if(!source)break;
  sources.push(source);
 }
 return sources.reverse();
}
// This is an explicit reference, independent of the short background window.
// A quoted bot response is data too. Neither it nor mentions inside it can
// establish the current sender or grant permission to perform an action.
function quoteText(j,row){
 const at=Number(row.create_time),sender=row.sender;
 check(Number.isSafeInteger(at)&&at>0&&at<j.at&&row.chat_id===j.chat
    &&(row.chat_type==null||row.chat_type==='group')&&row.deleted===false
    &&(row.updated===false||(row.updated===true&&Number(row.update_time)>=at&&Number(row.update_time)<j.at))
    &&typeof row.body?.content==='string'&&typeof sender?.id==='string'
    &&((sender.sender_type==='user'&&sender.id_type==='open_id'&&/^ou_[\w-]+$/.test(sender.id))
      ||(sender.sender_type==='app'&&sender.id_type==='app_id'&&/^cli_[\w-]+$/.test(sender.id))));
 if(['image','file','media','video'].includes(row.msg_type))return;
 check(row.msg_type==='text'||row.msg_type==='post');
 const body=JSON.parse(row.body.content);
 const {text,media}=contentParts(row.msg_type,body);
 check(typeof text==='string');
 const plain=text.replace(/<at\b[^>]*>([^<]*)<\/at>/gi,'@$1')
  .replace(/@_(?:user_\d+|all)\b/g,english?'@Member':'@群成员')
  .replace(/\b(?:ou|on|oc|om|cli|img|file)_[\w-]+\b/g,'[…]')
  .trim();
 if(!plain&&media.length)return;
 check(plain);
 const chars=Array.from(plain);
 return {at,text:chars.slice(0,12000).join(''),...(chars.length>12000?{truncated:true}:{})};
}
async function groupSupplement(j,item,body,history,status,startedAt,self,soloSlot){
 let addressed=false,other=false;
 function render(ref){
  if(ref===self||ref===soloSlot)addressed=true;
  else other=true;
  return '';
 }
 const {text,media}=contentParts(item.msg_type,body,{render,finish:t=>t});
 const textOnly=/(?:只看文字|只读文字|\btext only\b)/i.test(text);
 if(!textOnly&&ignoreAttachments(text))return;
 const allowFiles=!media.length&&!textOnly;
 const request=allowFiles&&fileRequest(text);
 const quote=j.groupQuote;
 const parent=item.parent_id||quote?.message;
 const ping=!parent&&!quote&&!request&&soloSlot&&!item.root_id&&allowFiles
    &&!text.replace(/@_user_\d+/g,render).trim()&&addressed&&!other;
 if(!parent&&!quote&&!request&&!ping)return;
 // Leave time for cleanup and the response before the receiver's 45s deadline.
 const channel=ch,end=Math.min(Date.now()+30000,startedAt+40000);
 const budget={bytes:100*MB,left(){
  check(channel===ch&&channel===verifiedChannel);
  const ms=end-Date.now();
  if(ms<=0)throw new MediaError('timeout');
  return ms;
 }};
 const sources=[];
 if(parent||quote){
  if(typeof parent!=='string'||!/^om_[\w-]{1,128}$/.test(parent)||parent===j.message
     ||(quote!=null&&(quote.message!==parent||quote.proof!==quoteProof(j.groupProof,parent)))){
   status.groupQuoteIssue='unavailable';
   status.groupFileSource='quoted';
   status.groupFileIssue='unavailable';
   return;
  }
  let row;
  try{row=await readRoomRow(parent,budget)}
  catch(error){
   status.groupQuoteIssue=error?.message==='timeout'?'timeout':'unavailable';
   if(request){
    status.groupFileSource='quoted';
    status.groupFileIssue=status.groupQuoteIssue;
   }
   return;
  }
  try{
   const part=quoteText(j,row);
   if(part)status.groupQuoteText=part;
  }catch{status.groupQuoteIssue='unavailable'}
  if(!allowFiles)return;
  const source=roomMedia(j,row,false,self);
  if(!source&&!request)return;
  status.groupFileSource='quoted';
  if(source)sources.push(source);
 }else if(ping){
  sources.push(...pingAttachments(j,item,history,self));
  if(!sources.length)return;
  status.groupFileSource='recent';
 }else{
  status.groupFileSource='recent';
  check(history.rows);
  for(const row of history.rows){
   const source=roomMedia(j,row,true,self);
   if(source&&source.media.some(request.match))sources.push(source);
   if(sources.length&&!request.many)break;
  }
 }
 if(!sources.length){status.groupFileIssue='missing';return}
 const expected=parent||ping?0:request.count;
 const verify=row=>ping?pingMedia(j,item,row,self):roomMedia(j,row,!parent,self);
 const seen=new Set(),files=[],names={},jobs=[];
 for(const source of sources){
  if(expected&&seen.size>=expected)break;
  const selected=source.media.filter(entry=>{
   if((expected&&seen.size>=expected)||(!parent&&!ping&&!request.match(entry))||seen.has(entry[1]))return false;
   seen.add(entry[1]);return true;
  });
  if(selected.length)jobs.push({source,selected});
 }
 async function receive({source,selected}){
  const pending=[];
  try{
   if(!parent){
    const original=verify(await readRoomRow(source.id,budget));
    check(original&&JSON.stringify(original)===JSON.stringify(source));
   }
   // Use the attachment's own message ID, not the ID of the later mention.
   // A stale list or a recall during a download cannot deliver the old file.
   for(const [type,key,picture,doc] of selected){
    if(budget.bytes<=0)throw new MediaError('mediaTooLarge');
    const name=await download(source.id,type,key,picture,doc,budget).catch(err=>{
     // Retry only a transient read while the original shared deadline allows.
     if(!timedOut(err))throw err;
     budget.left();
     return download(source.id,type,key,picture,doc,budget);
    });
    pending.push([name,doc?.name]);
   }
   const refreshed=await readRoomRow(source.id,budget);
   const current=verify(refreshed);
   check(current&&JSON.stringify(current)===JSON.stringify(source));
   if(parent&&status.groupQuoteText)
    check(JSON.stringify(quoteText(j,refreshed))===JSON.stringify(status.groupQuoteText));
   return pending;
  }catch(err){
   for(const [name] of pending)discard(path.join(stage,name));
   if(parent&&status.groupQuoteText){delete status.groupQuoteText;status.groupQuoteIssue='unavailable'}
   status.groupFileIssue??=err?.message==='mediaTooLarge'?'tooLarge':timedOut(err)?'timeout':'unavailable';
   return [];
  }
 }
 // Concurrent reads share one transfer budget. Preserve the selected order
 // even if later messages finish first. Never substitute a failed source.
 const parallel=3;
 for(let i=0;i<jobs.length;i+=parallel){
  const results=await Promise.all(jobs.slice(i,i+parallel).map(receive));
  for(const pending of results)for(const [name,original] of pending){
   files.push(name);
   if(original)names[name]=original;
  }
 }
 if(files.length){
  status.groupFiles=files;
  if(expected>files.length)status.groupFileIssue??='partial';
  if(Object.keys(names).length)status.groupFileNames=names;
 }
}
async function groupName(chat){
 let timer;
 try{
  const result=await Promise.race([ch.rawClient.im.v1.chat.get({path:{chat_id:chat}}),
   new Promise(resolve=>{timer=setTimeout(()=>resolve(null),1200)})]);
  const data=result?.data;
  if(result?.code===0&&(!data?.chat_id||data.chat_id===chat)&&data?.chat_mode!=='p2p'
     &&typeof data?.name==='string'&&data.name.trim())return data.name.trim();
 }catch{}finally{clearTimeout(timer)}
}
function hasMedia(dm){return dm?.hasMedia===true||dm?.mediaProof!==undefined}
async function readMedia(dm){
 const messages=ch.rawClient.im.v1.message;
 let result;
 try{
  result=await messages.get({path:{message_id:dm.message},params:{user_id_type:'open_id'}});
 }catch(error){
  if((error?.response?.data?.code??error?.code)!==99991672)throw error;
  result={code:99991672};
 }
 // Some apps have history access but cannot fetch an individual message.
 // Never use a different chat, a neighbouring message or locally cached data.
 if(result?.code===99991672){
  const second=Math.floor(dm.at/1000);
  result=await messages.list({params:{container_id_type:'chat',container_id:dm.chat,
   start_time:String(second),end_time:String(second+1),page_size:50}});
  if(result?.code!==0)return;
  if(result.data?.has_more)return null;
  const matches=result?.data?.items?.filter(item=>item?.message_id===dm.message);
  return matches?.length===1?matches[0]:null;
 }
 if(result?.code!==0)return;
 const rows=result.data?.items;
 return Array.isArray(rows)&&rows.length===1?rows[0]:null;
}
async function verifyMedia(who,dm){
 const reject=reason=>{dm.mediaIssue=reason;return null};
 if(!/^ou_[\w-]+$/.test(who)||!/^oc_[\w-]+$/.test(dm.chat)||!/^om_[\w-]+$/.test(dm.message)
    ||!Number.isSafeInteger(dm.at)||dm.at<=0||dm.confirmedRevision!==undefined||dm.readRevision)
  return reject('unverified');
 const item=await readMedia(dm);
 if(item===undefined)return null; // Transient API error. Let the host bound retries.
 if(item?.message_id!==dm.message||item.chat_id!==dm.chat||Number(item.create_time)!==dm.at
    ||(item.chat_type!=null&&item.chat_type!=='p2p'))return reject('unverified');
 if(item.deleted===true)return reject('deleted');
 const sender=item.sender;
 if(item.deleted!==false||typeof item.updated!=='boolean'||sender?.sender_type!=='user'
    ||sender.id_type!=='open_id'||sender.id!==who)return reject('unverified');
 // Legacy inbox entries have no signed original. They can never establish that
 // an edited attachment is unchanged. A non-edited DM keeps the previous rule.
 if(dm.mediaProof===undefined)
  return item.updated===false&&['image','file','video','media','post'].includes(item.msg_type)?true:reject('unverified');
 if(typeof dm.mediaProof!=='string'||!/^[a-f0-9]{64}$/.test(dm.mediaProof)
    ||typeof item.msg_type!=='string'||typeof item.body?.content!=='string')return reject('unverified');
 let expected;
 try{expected=mediaProof(who,dm,item.msg_type,JSON.parse(item.body.content))}
 catch{return reject('unverified')}
 return expected===dm.mediaProof?true:reject('changed');
}
async function visible(who,dm,guestPlanChannel){
 if(who===app.user_info.open_id){
  if((await proof())!==principal)return false;
  return hasMedia(dm)?verifyMedia(who,dm):true;
 }
 if(!allowGuests)return false;
 const r=await ch.rawClient.application.v6.applicationVisibility.checkWhiteBlackList({
  data:{user_ids:[who]},params:{user_id_type:'open_id'},path:{app_id:app.client_id}});
 check(r?.code===0);
 if(guestPlanChannel){
  // Even a directory grant cannot establish the recipient's DM. Require
  // the same original user message on this channel for both account types.
  const rows=r.data?.user_visibility_list;
  if(ch!==guestPlanChannel||!Array.isArray(rows)||rows.length!==1
     ||rows[0]?.user_id!==who||rows[0].in_black_list!==false
     ||typeof rows[0].in_white_list!=='boolean')return false;
  return !!await verifiedDmSender(who,dm);
 }
 let a=r.data.user_visibility_list.find(x=>x.user_id===who);check(a);
 if(a.in_black_list===true)return false;
 if(a.in_white_list===true&&dm?.confirmedRevision===undefined)
  return hasMedia(dm)?verifyMedia(who,dm):true;
 // The tenant directory doesn't list external personal accounts. A real
 // inbound DM, not an arbitrary open_id, scopes access to this conversation.
 if((a.in_white_list===false||a.in_white_list===true)&&a.in_black_list===false&&
    (hasMedia(dm)?await verifyMedia(who,dm):await verifiedDmSender(who,dm))){
  dm.verifiedDirect=true;
  return true;
 }
 return null;
}
async function verifiedDmSender(who,dm,includeName=false){
 if(!dm||!guestId(who)||!/^oc_[\w-]+$/.test(dm.chat)||!/^om_[\w-]+$/.test(dm.message)
    ||!Number.isSafeInteger(dm.at)||dm.at<=0)return null;
 const params={user_id_type:'open_id'};
 if(includeName)params.with_sender_name=true;
 const result=await ch.rawClient.im.v1.message.get({path:{message_id:dm.message},params});
 const rows=result?.data?.items;
 if(result?.code!==0||!Array.isArray(rows)||rows.length!==1)return null;
 const item=rows[0],s=item?.sender;
 if(item?.message_id!==dm.message||item.chat_id!==dm.chat||Number(item.create_time)!==dm.at
    ||(item.chat_type&&item.chat_type!=='p2p')||item.deleted!==false
    ||s?.sender_type!=='user'||s.id_type!=='open_id'||s.id!==who)return null;
 if(item.updated===false&&dm.confirmedRevision===undefined)return s;
 // Never dispatch stale text. Only an unsubmitted, text-only inbox entry
 // may adopt a verified revision. Replies must match the accepted revision.
 if(item.updated!==true||includeName||item.msg_type!=='text')return null;
 // message.get can omit chat_type. Only a separately verified binding
 // for this same app, person, chat and thread can fill that gap.
 if(item.chat_type!=='p2p'&&!(item.chat_type==null&&dm.boundDirect===true))return null;
 if(dm.confirmedRevision===undefined&&!(dm.cmd==='access'&&dm.readRevision===true))return null;
 let text;
 try{text=JSON.parse(item.body.content).text}catch{return null}
 if(typeof text!=='string'||!text.trim())return null;
 if(dm.cmd==='access'&&dm.readRevision===true)dm.verifiedRevision=text;
 else if(dm.confirmedRevision!==text)return null;
 return s;
}
function guestId(from){
 return typeof from==='string'&&/^ou_[a-zA-Z0-9_-]+$/.test(from)&&from!==app.user_info.open_id;
}
// Call only after this app's visibility check for the same sender.
async function contactName(from){
 const r=await ch.rawClient.contact.v3.user.get({path:{user_id:from},params:{user_id_type:'open_id'}});
 const u=r?.data?.user;
 check(r?.code===0&&u?.open_id===from&&typeof u.name==='string'&&u.name.trim());
 return {from,name:u.name.trim()};
}
async function displayName(from,dm){
 try{return await contactName(from)}
 catch{
  // Personal accounts may lack a directory entry. Recheck this exact DM
  // before using the optional sender name, even after a visibility grant.
  const sender=await verifiedDmSender(from,dm,true);
  check(typeof sender?.sender_name==='string'&&sender.sender_name.trim());
  return {from,name:sender.sender_name.trim()};
 }
}
const MB=1024*1024;
const imageName=/\.(png|jpe?g|gif|webp|bmp|ico|tiff?|heic)$/i,videoName=/\.(mp4|mov|m4v)$/i;
const documentName=/\.(?:xlsx?|xlsm|xlsb|docx?|docm|pptx?|pptm|ppsx?|pdf|csv|tsv|txt|md|rtf|odt|ods|odp|wps|et|dps|json|xml|html?|srt|vtt|zip|7z|rar|tar|gz)$/i;
// Event mentions use nested open IDs. GET can identify bots by app ID.
// Neither a display name nor a typed placeholder can establish bot identity.
function mentionList(rows,normalized,self=botId()){
 const keys=new Map(),ids=new Map();
 check(Array.isArray(rows)&&rows.length>0);
 if(normalized!==undefined)check(Array.isArray(normalized)&&normalized.length===rows.length);
 for(const [index,r] of rows.entries()){
  const byApp=normalized===undefined&&r.id_type==='app_id';
  const raw=typeof r.id==='string'?r.id:r.id?.open_id,key=r.key;
  check(typeof raw==='string'&&(byApp?typeof r.id==='string'&&/^cli_[\w-]+$/.test(raw)
     :/^ou_[\w-]+$/.test(raw)&&(!r.id_type||r.id_type==='open_id')));
  const id=byApp&&raw===app.client_id?self:raw;
  check(typeof key==='string'&&/^@_user_\d+$/.test(key)&&(!keys.has(key)||keys.get(key).id===id)
     &&!(id===self&&r.mentioned_type==='user'));
  if(normalized!==undefined){
   const sdk=normalized[index];
   check(r.id?.open_id===id&&sdk?.openId===id&&sdk.key===key&&sdk.isBot===(id===self));
  }
  const name=typeof r.name==='string'?r.name.trim().replace(/^@+/,''):'';
  const label=name&&name.length<=128&&!/[\x00-\x1f\x7f<>\u202a-\u202e\u2066-\u2069]|(?:ou|on|om|oc|cli|_user)_[\w-]+/.test(name)
   ?name:english?'Member':'群成员';
  const entry={id,label:id===self?'':'@'+label};
  keys.set(key,entry);ids.set(id,entry);
 }
 check(ids.has(self));
 const slots=[...keys.keys()].sort().map(key=>[key,keys.get(key).id===self]);
 return {self,keys,ids,slots};
}
// Require a real mention of this bot anywhere in the list. The message
// produces one row even if the author explicitly addresses it several times.
function groupMention(m,p){
 const id=botId();
 check(m.raw.app_id===app.client_id&&m.chatId===p.chat_id&&m.senderId!==id
    &&m.mentionedBot===true&&m.mentionAll===false&&p.updated!==true
    &&Number.isSafeInteger(Number(p.create_time))&&Number(p.create_time)>0
    &&['text','post'].includes(p.message_type)&&!/@_all\b/.test(p.content));
 check(Array.isArray(m.mentions));
 const {self,keys,ids,slots}=mentionList(p.mentions,m.mentions);
 let addressed=false;
 function render(ref){
  const entry=keys.get(ref)||ids.get(ref);
  check(entry);
  if(entry.id===self)addressed=true;
  return entry.label;
 }
 return {render,slots,finish:text=>{
  const result=text.replace(/@_user_\d+/g,render).trim();
  check(addressed);
  return result;
 }};
}
function contentParts(type,data,mention){
 let text='',media=[];
 function attachment(f){
  // Keep only a display name. Staging always uses a generated filename.
  check(f&&f.is_folder!==true&&typeof f.file_name==='string');
  const image=imageName.test(f.file_name);
  if(image||videoName.test(f.file_name))media.push(['file',f.file_key,image]);
  else {
   const ext=f.file_name.match(documentName)?.[0].slice(1).toLowerCase();
   check(ext);
   const name=/[\x00-\x1f\x7f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]/.test(f.file_name)?'':f.file_name;
   media.push(['file',f.file_key,false,{ext,name}]);
  }
 }
 switch(type){
  case 'text':text=data.text;break;
  case 'image':media.push(['image',data.image_key]);break;
  case 'file':attachment(data);break;
  case 'video':
  case 'media':media.push(['file',data.file_key]);break;
  case 'post':{
   const locales=Object.keys(data).filter(k=>/^[a-z]{2,3}_[a-z]{2,4}$/i.test(k));
   const body=[data,data.zh_cn,data.en_us,data.ja_jp,...locales.map(k=>data[k])]
    .find(b=>b?.content_v2?.length||b?.content?.length||b?.title)??data;
   text=body.title||'';
   const lines=body.content_v2?.length?body.content_v2:body.content||[];
   const files=data.files??body.files??[];
   check(Array.isArray(files));
   const byKey=new Map(files.map(f=>[f?.file_key,f]));
   for(const line of lines){
    for(const i of line){
     if(mention&&i.tag==='at'){
      text+=mention.render(i.user_id);
     }else if(i.tag==='img')media.push(['image',i.image_key]);
     else if(i.tag==='media'||i.tag==='video')media.push(['file',i.file_key]);
     else if(i.tag==='file')attachment(i.file_name?i:byKey.get(i.file_key));
     else {
      // A pasted GitHub skill may be a rich link whose visible label is
      // only a title. Keep the actual destination for the owner's preview.
      // A misleading label must never substitute a different download URL.
      if(i.tag==='a'&&typeof i.href==='string'&&/^https:\/\/(?:github\.com|raw\.githubusercontent\.com)\//i.test(i.href)
         &&!/\s/.test(i.href)&&i.href.length<=2048){
       text+=' '+i.href+' ';
      }else if(i.tag==='a'&&i.href&&/^https:\/\/(?:github\.com|raw\.githubusercontent\.com)\//i.test(i.text||'')){
       text+='[link]';
      }else if(mention&&i.tag==='md'&&typeof i.text==='string'){
       // Feishu content_v2 embeds a real bot ID rather than a numbered
       // placeholder inside Markdown. Still require the event's mention.
       text+=i.text.replace(/<at\s+user_id\s*=\s*"([^"]+)">[^<]*<\/at>/g,(_,id)=>{
        return mention.render(id);
       });
      }else text+=i.text||'';
      if(i.tag==='md'&&typeof i.text==='string'){
       for(const match of i.text.matchAll(/!\[[^\]\r\n]*\]\((img_[\w-]+)\)/g))media.push(['image',match[1]]);
      }
     }
    }
    text+='\n';
   }
   for(const f of files)attachment(f);
   break;
  }
  default:throw Error('unsupported');
 }
 if(mention)text=mention.finish(text);
 return {text,media};
}
function peerMention(m){
 return m.chatType==='group'&&m.senderType==='bot'&&m.senderIsBot===true
    &&m.raw?.sender?.sender_type==='bot'&&m.senderId!==app.user_info.open_id;
}
function parse(m){
 const raw=m?.raw,s=raw?.sender?.sender_id,p=raw?.message;
 const peer=peerMention(m);
 check(peer||((m.chatType==='p2p'||m.chatType==='group')&&m.senderType==='user'&&!m.senderIsBot&&raw?.sender?.sender_type==='user'));
 check((!raw.app_id||raw.app_id===app.client_id)&&p?.chat_type===m.chatType&&s?.open_id===m.senderId&&m.messageId===p.message_id);
 check(!p.deleted);
 check(/^om_[\w-]+$/.test(m.messageId)&&/^ou_[\w-]+$/.test(m.senderId)&&/^oc_[\w-]+$/.test(p.chat_id));
 check(!m.chatId||m.chatId===p.chat_id);
 const mention=m.chatType==='group'?groupMention(m,p):null;
 const data=JSON.parse(p.content);
 let {text,media}=contentParts(p.message_type,data,mention);
 // Only a verified mention can become empty after rendering. Keep the
 // original body for groupProof and distinguish a ping from a direct quote.
 let mentionOnly=false;
 if(mention&&text===''&&!media.length){
  if(p.parent_id){
   check(typeof p.parent_id==='string'&&/^om_[\w-]{1,128}$/.test(p.parent_id));
   text=english?'[Quoted group message]':'[引用群消息]';
  }else{
   mentionOnly=true;
   text=english?'[Mentioned you without a question]':'[仅 @ 了你，未附问题]';
  }
 }
 check(typeof text==='string'&&(text.trim()||media.length));
 const row={type:'in',message:m.messageId,chat:p.chat_id,from:m.senderId,union:s.union_id||'',at:Number(p.create_time||m.createTime||0),name:m.senderName||'',text,media};
 for(const k of ['parent_id','root_id']){
  if(typeof p[k]==='string'&&/^om_[\w-]{1,128}$/.test(p[k]))row[k]=p[k];
 }
 if(mention){
  if(peer){row.botMention=true;row.name='';row.union=''}
  row.group=true;row.groupProof=groupProof(row.from,row,p.message_type,data,mention.slots);
  if(mentionOnly)row.mentionOnly=true;
  if(row.parent_id)row.groupQuote={message:row.parent_id,proof:quoteProof(row.groupProof,row.parent_id)};
 }else if(media.length)row.mediaProof=mediaProof(row.from,row,p.message_type,data);
 return row;
}
function mediaExtension(fd,image){
 const h=Buffer.alloc(12);
 check(fs.readSync(fd,h,0,12,0)===12);
 if(!image){
  // A failed API response, thumbnail or arbitrary file must not become an MP4.
  check(h.toString('latin1',4,8)==='ftyp');
  const brand=h.toString('latin1',8,12);
  if(brand==='qt  ')return 'mov';
  check(/^(iso\w|mp4\w|avc1|M4V |dash|MSNV|F4V )$/i.test(brand));
  return 'mp4';
 }
 if(h.toString('hex',0,8)==='89504e470d0a1a0a')return 'png';
 if(h.toString('hex',0,3)==='ffd8ff')return 'jpg';
 if(/^GIF8[79]a/.test(h.toString('ascii',0,6)))return 'gif';
 if(h.toString('ascii',0,4)==='RIFF'&&h.toString('ascii',8)==='WEBP')return 'webp';
 if(h.toString('latin1',0,2)==='BM')return 'bmp';
 if(h.readUInt32LE(0)===65536&&h.readUInt16LE(4)>0)return 'ico';
 if(['49492a00','4d4d002a'].includes(h.toString('hex',0,4)))return 'tiff';
 if(/^ftyp(heic|heix|hevc|hevx)$/.test(h.toString('latin1',4,12)))return 'heic';
 throw Error('unsupported image');
}
function discard(dest){try{fs.unlinkSync(dest)}catch{}}
class MediaError extends Error{}
// The SDK requests a stream even when the API returns an HTTP error.
async function resourceError(body,signal){
 if(body?.[Symbol.asyncIterator]){
  const chunks=[];let length=0;
  const stop=()=>body.destroy();
  signal.addEventListener('abort',stop,{once:true});
  try{
   for await(const chunk of body){
    length+=chunk.length;check(length<=16384);
    chunks.push(Buffer.from(chunk));
   }
   body=JSON.parse(Buffer.concat(chunks).toString());
  }finally{signal.removeEventListener('abort',stop)}
 }
 if(body?.code===99991672)throw new MediaError('mediaDenied');
 throw Error('resource unavailable');
}
function checkDocument(fd,ext){
 const buf=Buffer.alloc(1024);
 const n=fs.readSync(fd,buf,0,buf.length,0);
 check(n>0);
 const head=buf.subarray(0,n);
 const hex=head.toString('hex'),text=head.toString('latin1');
 const zip=/^504b(?:0304|0506|0708)/.test(hex),ole=hex.startsWith('d0cf11e0a1b11ae1');
 if(/^(?:xlsx|xlsm|xlsb|docx|docm|pptx|pptm|ppsx|odt|ods|odp|zip)$/.test(ext))
  return check(zip || (ole && !/^(?:zip|odt|ods|odp)$/.test(ext))); // encrypted Office files
 if(ext==='pdf')return check(text.includes('%PDF-'));
 if(ext==='7z')return check(hex.startsWith('377abcaf271c'));
 if(ext==='gz')return check(hex.startsWith('1f8b'));
 if(ext==='rar')return check(hex.startsWith('526172211a07'));
 if(ext==='tar')return check(text.slice(257,262)==='ustar'||fs.fstatSync(fd).size%512===0);
 if(/^(?:xls|doc|ppt|pps|wps|et|dps)$/.test(ext))
  return check(ole||zip||/^\s*(?:\{\\rtf|<\?xml|<!doctype|<html|<table)/i.test(text));
 // Text may use Chinese encodings or a UTF-16 BOM. Never interpret it as code.
 check(!/^(?:7f454c46|89504e47|ffd8ff)/.test(hex));
 check(!head.includes(0)||/^(?:fffe|feff)/.test(hex));
}
async function download(message,type,key,image=type==='image',doc,budget){
 check(typeof key==='string'&&(type==='image'?/^img_[\w-]+$/:/^file_[\w-]+$/).test(key));
 const f=crypto.randomUUID(),dest=path.join(stage,f+'.part');
 const controller=new AbortController(),signal=controller.signal;
 const timer=setTimeout(()=>controller.abort(),budget?budget.left():type==='image'?30000:120000);
 let created=false;
 try{
  // The generated SDK method has no signal option. Dispose any stream arriving after the deadline.
  const request=ch.rawClient.im.v1.messageResource.get({path:{message_id:message,file_key:key},params:{type}})
   .then(resource=>{
    if(resource?.code)return resourceError(resource,signal);
    const stream=resource.getReadableStream();
    if(signal.aborted){stream.destroy();throw signal.reason}
    const jsonFile=doc?.ext==='json' && /attachment|filename/i.test(resource.headers?.['content-disposition']||'');
    if(!jsonFile&&/^application\/json/i.test(resource.headers?.['content-type']))return resourceError(stream,signal);
    if(Number(resource.headers?.['content-length'])>(budget?.bytes??100*MB)){stream.destroy();throw new MediaError('mediaTooLarge')}
    return stream;
   },err=>{
    const body=err?.response?.data??err;
    if(signal.aborted){body?.destroy?.();throw signal.reason}
    if(budget&&timedOut(err)){body?.destroy?.();throw new MediaError('timeout')}
    return resourceError(body,signal);
   });
  const timeout=new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));
  const stream=await Promise.race([request,timeout]);
  const out=fs.createWriteStream(dest,{flags:'wx'});
  const closed=new Promise(resolve=>out.once('close',resolve));
  out.once('open',()=>{created=true});
  await pipeline(stream,async function*(source){
   let size=0;
   for await(const chunk of source){
    size+=chunk.length;
    if(budget)budget.bytes-=chunk.length;
    if(size>100*MB||budget?.bytes<0)throw new MediaError('mediaTooLarge');
    yield chunk;
   }
  },out,{signal}).finally(()=>closed);
  const fd=fs.openSync(dest,'r');let name;
  try{
   if(doc){checkDocument(fd,doc.ext);name=f+'.'+doc.ext;}
   else name=f+'.'+mediaExtension(fd,image);
  }finally{fs.closeSync(fd)}
  fs.renameSync(dest,path.join(stage,name));return name;
 }catch(e){
  if(created)discard(dest);
  if(budget&&signal.aborted)throw new MediaError('timeout');
  throw e;
 }
 finally{clearTimeout(timer)}
}
async function incoming(m){
 // Check before parsing content or fetching any attachment, including replay.
 if(!allowGuests&&(m?.chatType==='group'||m?.senderId!==app.user_info.open_id))return;
 if(m?.chatType==='group'&&m.raw?.message?.chat_type==='group'
    &&(!m.mentionedBot||m.mentionAll||!m.mentions?.length
       ||(!peerMention(m)&&(m.senderType!=='user'||m.senderIsBot))))return;
 const r=parse(m);r.files=[];
 try{
  if(r.group)r.groupName=await groupName(r.chat);
  const seen=new Set();
  for(const [type,key,image,doc] of r.media){
   if(seen.has(key))continue;
   const name=await download(r.message,type,key,image,doc);
   r.files.push(name);seen.add(key);
   if(doc?.name)(r.fileNames??={})[name]=doc.name;
  }
  delete r.media;
  emit(r);
 }catch(e){
  for(const f of r.files)discard(path.join(stage,f));
  if(e instanceof MediaError){emit({type:'failure',reason:e.message});return}
  throw e;
 }
}
async function catchup(d){
 check(!groupCommand(d));
 check(await visible(d.from,d)===true);
 const seen=new Set(d.seen),pages=new Set();
 let cursor;
 do{
  const r=await ch.rawClient.im.v1.message.list({params:{container_id_type:'chat',container_id:d.chat,start_time:String(Math.floor(d.at/1000)),sort_type:'ByCreateTimeAsc',page_size:50,page_token:cursor}});
  check(r?.code===0);
  for(const a of r.data?.items||[]){
   if(a.chat_id!==d.chat||(a.chat_type&&a.chat_type!=='p2p')||a.sender?.id!==d.from||a.sender.id_type!=='open_id'||a.sender.sender_type!=='user'||a.deleted||a.updated||!(Number(a.create_time)>=d.at)||seen.has(a.message_id))continue;
   if(!['text','post','image','media','video','file'].includes(a.msg_type))continue;
   try{
    await incoming({chatType:'p2p',senderType:'user',senderId:d.from,messageId:a.message_id,chatId:d.chat,raw:{app_id:app.client_id,sender:{sender_type:'user',sender_id:{open_id:d.from,union_id:d.union}},message:{...a,content:a.body.content,message_type:a.msg_type,chat_type:'p2p'}}});
    seen.add(a.message_id);
   }catch{emit({type:'failure'})}
  }
  cursor=r.data?.has_more?r.data.page_token:null;
  if(r.data?.has_more){
   check(typeof cursor==='string'&&cursor&&!pages.has(cursor));
   pages.add(cursor);
  }
 }while(cursor);
}
async function upload(im,f,avatar=false){
 check(typeof f==='string'&&path.isAbsolute(f)&&path.resolve(f)===f);
 const name=path.basename(f),image=imageName.test(name),video=videoName.test(name);
 check(!/[\x00-\x1f\x7f<>:"/\\|?*]/.test(name)&&(image||video||documentName.test(name)));
 const local=fs.lstatSync(f);
 check(local.isFile()&&local.nlink===1&&local.size>0);
 if(avatar)check(image&&local.size<=10*MB&&fs.realpathSync(f)===f);
 if(local.size>30*MB)throw new MediaError('mediaTooLarge');
 const stream=fs.createReadStream(f,{start:0,end:local.size-1});
 try{
  await require('node:events').once(stream,'open');
  const stat=fs.fstatSync(stream.fd);
  check(stat.isFile()&&stat.nlink===1&&stat.size===local.size&&stat.dev===local.dev&&stat.ino===local.ino);
  const ext=image||video?mediaExtension(stream.fd,image):null;
  if(avatar)check(ext==='png'&&fs.realpathSync(f)===f);
  if(image&&stat.size<=10*MB){
   const u=await im.image.create({data:{image_type:'message',image:stream}});
   const image_key=u?.image_key??u?.data?.image_key;
   check((u?.code==null||u.code===0)&&typeof image_key==='string'&&image_key.trim());
   if(avatar)check(Buffer.byteLength(image_key)<=512);
   return {msg_type:'image',value:{image_key}};
  }
  // Standard files, large originals and MOV use the generic file endpoint.
  const native=ext==='mp4';
  const u=await im.file.create({data:{file_type:native?'mp4':'stream',file_name:name,file:stream}});
  if(u?.code===99991672)throw new MediaError('mediaDenied');
  const file_key=u?.file_key??u?.data?.file_key;
  check((u?.code==null||u.code===0)&&typeof file_key==='string'&&file_key.trim());
  return {msg_type:native?'media':'file',value:{file_key}};
 }finally{stream.destroy()}
}
const isReceipt=text=>text==='已读'||text==='Read';
// The target's own authenticated connection checks its current membership.
// No credentials or private chat identifiers travel between bot sessions.
async function peerIdentity(j){
 const channel=ch;
 check(allowGuests&&channel&&channel===verifiedChannel&&j.appId===app.client_id
    &&typeof j.chat==='string'&&/^oc_[\w-]{1,128}$/.test(j.chat)&&await proof()===principal);
 const openId=await verifiedBotId(channel);
 const member=await channel.rawClient.im.v1.chatMembers.isInChat({path:{chat_id:j.chat}})
   .catch(e=>({code:e?.response?.data?.code??e?.code}));
 if(member?.code===99991672){
  // Some existing applications have only the bot roster grant. Never
  // override a negative membership result with a cached listing.
  const bots=await channel.getChatBots(j.chat,{force:true});
  check(Array.isArray(bots)&&bots.filter(b=>b?.isBot===true&&b.idType==='open_id'&&b.id===openId).length===1);
 }else check(member?.code===0&&member.data?.is_in_chat===true);
 check(channel===ch&&channel===verifiedChannel);
 return {chat:j.chat,appId:app.client_id,openId};
}
async function mentionedInRoom(channel,chat,message,typed){
 const res=await channel.rawClient.im.v1.message.get({path:{message_id:message},
  ...(typed?{params:{user_id_type:'open_id'}}:{})});
 const rows=res?.data?.items;
 check(channel===ch&&channel===verifiedChannel&&res?.code===0&&Array.isArray(rows)&&rows.length===1);
 const row=rows[0];
 check(row?.chat_id===chat&&row.message_id===message&&row.deleted===false&&row.updated===false
   &&(!row.chat_type||row.chat_type==='group')&&Array.isArray(row.mentions));
 return row.mentions;
}
async function resolvePeer(channel,j){
 const peer=j.peerTarget,self=await verifiedBotId(channel);
 check(typeof peer?.appId==='string'&&/^cli_[\w-]{1,128}$/.test(peer.appId)
   &&peer.appId!==app.client_id&&typeof peer.name==='string'&&peer.name.trim());
 const bots=await channel.getChatBots(j.chat,{force:true});
 check(channel===ch&&channel===verifiedChannel&&Array.isArray(bots));
 const member=id=>id!==self&&id!==j.to&&bots.filter(b=>b?.isBot===true&&b.idType==='open_id'&&b.id===id).length===1;
 const own=checkedBotId(peer.openId);
 if(member(own))return own;
 // Open IDs may be app-scoped. On the *sender's* connection, the same
 // mention key gives the app ID with user_id_type and the Open ID without.
 // Never use a display name to join these records.
 check(typeof peer.anchor==='string'&&/^om_[\w-]{1,128}$/.test(peer.anchor));
 const [typed,plain]=await Promise.all([true,false].map(mode=>
   mentionedInRoom(channel,j.chat,peer.anchor,mode)));
 const ids=new Set();
 for(const m of typed){
  if(m?.id_type!=='app_id'||m.id!==peer.appId)continue;
  check(typeof m.key==='string'&&/^@_user_\d+$/.test(m.key)&&typed.filter(x=>x.key===m.key).length===1);
  const pair=plain.filter(x=>x.key===m.key);
  check(pair.length===1&&(!pair[0].id_type||pair[0].id_type==='open_id'));
  ids.add(checkedBotId(pair[0].id));
 }
 const [id]=ids;
 check(ids.size===1&&member(id));
 return id;
}
function* messageParts(j,msg_type,value,avatarKey,peerId){
 const base={uuid:j.token};
 if(!j.message)base.receive_id=j.to;
 if(msg_type==='text'&&!isReceipt(value.text)){
  check(typeof value.text==='string'&&value.text.trim());
  // Only the verified upload path may attach media. Render model-generated
  // Feishu mentions and image-key references as literal examples.
  let text=value.text.replace(/<(?=\s*\/?\s*at\b)/gi,'＜')
   .replace(/!\[([^\]\r\n]*)\]\(\s*img_[\w-]+\s*\)/gi,s=>'！'+s.slice(1));
  // Measure serialized UTF-8 including escaping. Keep normal posts intact.
  const fits=data=>Buffer.byteLength(JSON.stringify(data))<=30*1024;
  for(let index=0;text.length;index++){
   // IM v1 requires each image and Markdown body to occupy separate paragraphs.
   const first=[];
   if(!index&&avatarKey)first.push([{tag:'img',image_key:avatarKey}]);
   if(!index&&peerId)first.push([{tag:'at',user_id:peerId}]);
   const post=text=>({...base,msg_type:'post',content:JSON.stringify({[english?'en_us':'zh_cn']:{
    content:[...first,[{tag:'md',text}]]
   }})});
   if(index)base.uuid=crypto.createHash('sha256').update(j.token+'-md-'+index).digest('hex').slice(0,32);
   const data=post(text.slice(0,30720));
   if(text.length<=30720&&fits(data)){yield data;return}
   let lo=1,hi=Math.min(text.length,30720);
   while(lo<hi){
    const mid=Math.ceil((lo+hi)/2);
    if(fits(post(text.slice(0,mid))))lo=mid;else hi=mid-1;
   }
   const head=text.slice(0,lo);
   let end=head.lastIndexOf('\n\n')+2;
   if(end<lo/2)end=head.lastIndexOf('\n')+1;
   if(end<lo/2)end=lo;
   if(/[\uD800-\uDBFF]/.test(text[end-1]))end--;
   check(end>0);
   yield post(text.slice(0,end));
   text=text.slice(end);
  }
  return;
 }
 yield {...base,msg_type,content:JSON.stringify(value)};
}
function planMatches(j,guest){
 const field=guest?'planGuest':'planOwner',proof=j[field];
 if(!proof||typeof proof!=='object'||Array.isArray(proof)
    ||proof.clientId!==app.client_id||proof.principal!==principal)return false;
 if(guest){
  if(!allowGuests||!guestId(j.to)||Object.keys(proof).length!==5
     ||typeof proof.chat!=='string'||!/^oc_[\w-]+$/.test(proof.chat)
     ||typeof proof.message!=='string'||!/^om_[\w-]+$/.test(proof.message)
     ||!Number.isSafeInteger(proof.at)||proof.at<=0)return false;
 }else if(Object.keys(proof).length!==2||j.to!==app.user_info.open_id)return false;
 return Object.keys(j).every(k=>['id','cmd','to',field,'text','token'].includes(k))
  &&typeof j.token==='string'&&j.token.trim()&&typeof j.text==='string'&&j.text.trim()
  &&!isReceipt(j.text);
}
async function send(j){
 const guest=Object.hasOwn(j,'planGuest');
 const group=groupCommand(j),channel=ch;
 const planChannel=guest||Object.hasOwn(j,'planOwner')?ch:null;
 check(await proof()===principal);
 check(/^ou_[\w-]+$/.test(j.to));
 const stopped=()=>({state:'已停止',...(j.mediaIssue?{mediaIssue:j.mediaIssue}:{})});
 // Historical DM fields are evidence only. The new post always targets
 // the pinned open_id, never the message used to prove the recipient.
 if(planChannel&&(ch!==planChannel||!planMatches(j,guest)))return stopped();
 if(group&&channel!==ch)return stopped();
 const allowed=async()=>group?(await groupAccess(j.to,j)).ok:guest?visible(j.to,j.planGuest,planChannel):visible(j.to,j);
 if(await allowed()!==true){
  if(guest||group)return stopped();
  if(hasMedia(j))return stopped();
  throw Error('unverified');
 }
 let msg_type='text',value={text:j.text},avatarKey;
 const im=ch.rawClient.im.v1;
 let peerId,mention;
 if(Object.hasOwn(j,'peerTarget')){
  if(!group||!j.message||j.botMention||j.senderApp||j.file||planChannel||j.referralAvatar!==undefined
     ||typeof j.text!=='string'||!j.text.trim()||isReceipt(j.text))return stopped();
  try{
   peerId=await resolvePeer(channel,j);
  }catch{
   mention='unavailable';
   value.text=(english?'Could not verify the bot in this group. No mention sent.':
    '未能核实同群机器人，未发出 @ 通知。')+'\n\n'+j.text;
  }
  if(ch!==channel||channel!==verifiedChannel||await allowed()!==true)return stopped();
 }
 if(j.referralAvatar!==undefined){
  // Only an owner preview may request a packaged avatar. Never interpret a
  // pathname or an image key in the message body as an upload instruction.
  const no=j.referralAvatar;
  if(j.to!==app.user_info.open_id||!/^om_[\w-]+$/.test(j.message)||!/^oc_[\w-]+$/.test(j.chat)
    ||j.file!==undefined||hasMedia(j)||j.confirmedRevision!==undefined
    ||typeof no!=='string'||!/^(?:0[1-9]|[1-5][0-9]|6[0-4])$/.test(no)
    ||typeof j.text!=='string'||!j.text.trim()||isReceipt(j.text))return stopped();
  try{
   const image=await upload(im,path.join(__dirname,'avatars',no+'.png'),true);
   avatarKey=image.value.image_key;
  }catch{
   // No message has been submitted yet. The text preview remains usable.
  }
  if(await visible(j.to,j)!==true)return stopped();
 }else if(j.file){
  try{({msg_type,value}=await upload(im,j.file))}
  catch(e){
   // Upload failed before any attempt to create/reply to a message.
   const denied=(e?.response?.data?.code??e?.code)===99991672;
   return {state:'明确失败',reason:e instanceof MediaError?e.message:denied?'mediaDenied':'uploadFailed'};
  }
  // Sharing may have changed while a large upload was in flight.
  if(await allowed()!==true)return stopped();
 }
 const reply=!!j.message;
 let receipt;
 for(const data of messageParts(j,msg_type,value,avatarKey,peerId)){
  if(receipt&&((await proof())!==principal||!await allowed()))return stopped();
  if(planChannel&&ch!==planChannel||group&&(ch!==channel||channel!==verifiedChannel))return stopped();
  let r;
  try{
   r=reply?await im.message.reply({path:{message_id:j.message},data}):
     await im.message.create({params:{receive_id_type:'open_id'},data});
  }catch{return {state:'回执不明'}}
  if(typeof r?.code==='number'&&r.code!==0)return {state:'明确失败'};
  const id=r?.data?.message_id;
  if(r?.code!==0||!id||group&&r.data.chat_id!==j.chat||reply&&r.data.chat_id&&r.data.chat_id!==j.chat
      ||guest&&r.data.chat_id&&r.data.chat_id!==j.planGuest.chat)return {state:'回执不明'};
  if(peerId&&!receipt){
   // A post accepted by Feishu is not evidence the other bot ran. Never
   // send a second copy when the post-read is missing or inconclusive.
   mention='unconfirmed';
   try{
    const rows=await mentionedInRoom(channel,j.chat,id,true);
    if(rows.length===1&&rows[0].id_type==='app_id'&&rows[0].id===j.peerTarget.appId)mention='verified';
   }catch{}
  }
  receipt=id;
 }
 return {state:'飞书已接受',receipt,...(mention?{mention}:{})};
}
async function run(j){
 if(j.cmd==='bind'){
  const registered=await enroll(j.preset,emit);
  emit({type:'verifying'});
  start(registered);
  for(const delay of [0,1500,3000,6000,10000,15000]){
   await new Promise(resolve=>setTimeout(resolve,delay));
   try{principal=await proof();break}catch{}
  }
  check(principal);return {app,principal};
 }
 if(j.cmd==='connect'){
  start(j.app);stage=j.stage;
  const channel=ch,owner=await proof();
  check(channel===ch&&owner===j.principal);principal=owner;verifiedChannel=channel;
  const queues=new Map();
  let paused=false,disconnecting;
  function enqueue(chat,job,type){
   // A late SDK callback must still reach the host. Invalidate the update
   // immediately, before the attachment download or history replay starts.
   if(paused)emit({type:'updateActivity'});
   const next=(queues.get(chat)||Promise.resolve()).then(job).catch(()=>emit({type}));
   queues.set(chat,next);
   return next.finally(()=>{if(queues.get(chat)===next)queues.delete(chat)});
  }
  updateInbound=async pause=>{
   if(pause){
    // Do not interrupt a running media transfer. disconnect() also flushes
    // messages still batched by the SDK, before the final stdout fence.
    if(paused||queues.size||ch.getConnectionStatus()?.state!=='connected')return {paused:false};
    paused=true;
    disconnecting=ch.disconnect();
    await disconnecting;
    while(paused&&queues.size)await Promise.all([...queues.values()]);
    return {paused:paused&&ch.getConnectionStatus()?.state==='idle'};
   }
   if(paused){
    // A host timeout can put resume on the wire before pause has replied.
    await disconnecting;
    await ch.connect();
    check(ch.getConnectionStatus()?.state==='connected');
    paused=false;
    emit({type:'reconnected'});
   }
   return {resumed:true};
  };
  recover=dialogs=>{for(const d of dialogs||[])enqueue(d.chat,()=>catchup(d),'incomplete')};
  ch.on('message',m=>{
   const job=enqueue(m.chatId||m.raw?.message?.chat_id,()=>incoming(m),'failure');
   // Let disconnect finish even if flushing a download takes longer than
   // the update window. The same chat queue still owns and drains the job.
   if(!paused)return job;
  });
  ch.on('error',()=>emit({type:'offline'}));
  ch.on('reconnecting',()=>emit({type:'offline'}));
  // The host owns the durable, binding-specific cursors. Obtain fresh ones
  // after reconnect; the launch snapshot is stale as soon as a new DM arrives.
  ch.on('reconnected',()=>emit({type:'reconnected'}));
  await ch.connect();recover(j.dialogues);return {connected:true};
 }
 if(j.cmd==='pauseInbound'||j.cmd==='resumeInbound'){
  check(process.env?.BANZI_DESKTOP!=='1'&&typeof updateInbound==='function');
  return updateInbound(j.cmd==='pauseInbound');
 }
 if(j.cmd==='recover'){
  check(typeof recover==='function'&&Array.isArray(j.dialogues));
  recover(j.dialogues);
  return {scheduled:true};
 }
 if(j.cmd==='verify'){
  start(j.app);
  const channel=ch,owner=await proof();
  // A verified reply-only client does not subscribe to websocket events.
  if(j.principal){check(channel===ch&&j.principal===owner);principal=owner;verifiedChannel=channel}
  return {principal:owner};
 }
 if(j.cmd==='access'){
  if(groupCommand(j))return groupAccess(j.from,j);
  const from=j.from,ok=await visible(from,j);
  const status=ok===true&&j.verifiedDirect?{ok,direct:true}:{ok};
  if(ok===null&&j.mediaIssue)status.mediaIssue=j.mediaIssue;
  if(ok===true&&j.verifiedRevision!==undefined)status.revision=j.verifiedRevision;
  if(ok!==true||j.includeName!==true||!guestId(from))return status;
  // Limit the first-message lookup. A slow or unavailable directory must
  // not turn confirmed access into a rejected or stalled message.
  let timer;
  try{
   const timeout=new Promise(resolve=>{timer=setTimeout(()=>resolve(null),1500)});
   const person=await Promise.race([displayName(from,j),timeout]);
   return {...status,...person};
  }catch{return status}
  finally{clearTimeout(timer)}
 }
 if(j.cmd==='ownerName'){
  check(principal&&await proof()===principal);
  return contactName(app.user_info.open_id);
 }
 if(j.cmd==='displayName'){
  const from=j.from;
  check(guestId(from)&&await visible(from,j)===true);
  return displayName(from,j);
 }
 if(j.cmd==='peerIdentity')return peerIdentity(j);
 if(j.cmd==='send')return send(j);
 throw Error();
}
io.on('line',async line=>{
 let id;
 try{const j=JSON.parse(line);id=j.id;emit({id,value:await run(j)})}
 catch(err){emit({id,error:true,...(err?.message==='QR_EXPIRED'?{reason:'QR_EXPIRED'}:{})})}
});
io.on('close',async()=>{try{await ch?.disconnect()}finally{process.exit(0)}});
