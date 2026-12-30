'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
test('first scan keeps group history and requests bot-inclusive events without user grants', async()=>{
 const src=fs.readFileSync(path.join(__dirname,'..','register.cjs'),'utf8');
 const register=vm.compileFunction(src+'\nreturn register;', ['require','__dirname','module'])(require,path.dirname(__dirname),{});
 const events=[];
 await register({name:'Test'},e=>events.push(e),{
  render:async()=>'data:image/png;base64,AA==',
  registerApp:async options=>{
   assert.equal(options.createOnly,true);
   assert.equal(options.addons.preset,false);
   assert.deepEqual(options.addons.scopes,{tenant:['im:message:send_as_bot','im:message.p2p_msg:readonly',
     'application:application:self_manage','im:resource','im:message:readonly',
     'contact:contact.base:readonly','contact:user.base:readonly','im:message.group_at_msg:readonly','im:chat:read','im:chat.members:read','im:message.group_msg',
     'im:message.group_at_msg.include_bot:readonly','im:message.group_msg.include_bot:read']});
   assert.deepEqual(options.addons.events,{items:{tenant:['im.message.receive_v1']}});
   options.onQRCodeReady({url:'https://open.feishu.cn/mock',expireIn:120});
   return {};
  }
 });
 assert.equal(events[0].type,'qr');
});
test('only the selected hire requests room scopes and no local policy reaches the app preset',async()=>{
 const src=fs.readFileSync(path.join(__dirname,'..','register.cjs'),'utf8');
 const register=vm.compileFunction(src+'\nreturn register;', ['module'])({});
 const preset={name:'Helper',desc:'Group coordinator',avatar:'https://cdn.example.org/01.png'};
 const calls=[];
 const sdk={
  render:async()=>'data:image/png;base64,AA==',
  registerApp:async options=>{
   calls.push(options);
   options.onQRCodeReady({url:'https://open.feishu.cn/mock',expireIn:120});
   return {};
  }
 };
 for(const member of [preset,{...preset,roomManagement:true},{...preset,roomManagement:false},preset]){
  await register(Object.freeze(member),()=>{},sdk);
 }
 const [first,lead,ordinary,again]=calls;
 for(const call of calls){
  assert.deepEqual(call.appPreset,preset);
  assert.equal(call.createOnly,true);
 }
 assert.deepEqual(lead.addons,{...first.addons,scopes:{tenant:[
  ...first.addons.scopes.tenant,'im:chat:create','im:chat.members:write_only'
 ]}});
 assert.deepEqual(ordinary.addons,first.addons);
 assert.deepEqual(again.addons,first.addons);
 for(const roomManagement of [null,undefined,1,0,'true','false',{},[]]){
  await assert.rejects(register({...preset,roomManagement},()=>{},sdk),/PAIR_FAILED/);
 }
 assert.equal(calls.length,4);
});
test('registration returns only the app credentials and the scanner open ID',()=>{
 const {minimal}=require('../register.cjs');
 const fake={client_id:'cli_example',client_secret:'fake',user_info:{open_id:'ou_scanner',name:'Demo'},legacy:'skip'};
 assert.deepEqual(minimal(fake),{client_id:'cli_example',client_secret:'fake',user_info:{open_id:'ou_scanner'}});
 for(const invalid of [null,{...fake,client_secret:''},{...fake,user_info:{}},
                       {...fake,user_info:{open_id:'ou_scanner',tenant_brand:'lark'}}]){
  assert.throws(()=>minimal(invalid));
 }
});
test('registration rejects a QR code pointing outside Feishu and never emits it',async()=>{
 const src=fs.readFileSync(path.join(__dirname,'..','register.cjs'),'utf8');
 const register=vm.compileFunction(src+'\nreturn register;', ['require','__dirname','module'])(require,path.dirname(__dirname),{});
 for(const url of ['https://feishu.cn.example.org','https://example.invalid@open.feishu.cn','http://open.feishu.cn']){
  const events=[];
  await assert.rejects(register({},e=>events.push(e),{
   registerApp:async options=>options.onQRCodeReady({url,expireIn:120})
  }), /QR_FAILED/);
  assert.deepEqual(events,[]);
 }
});
test('QR forwards the exact expiration and checks whether the hosted avatar reached Feishu',async()=>{
 const src=fs.readFileSync(path.join(__dirname,'..','register.cjs'),'utf8');
 const register=vm.compileFunction(src+'\nreturn register;', ['require','__dirname','module'])(require,path.dirname(__dirname),{});
 const avatar='https://cdn.example.org/avatars/01.png';
 for(const [url,matched] of [['https://open.feishu.cn/mock?avatar='+encodeURIComponent(avatar),true],
  ['https://open.feishu.cn/mock?avatar=other',false],['https://open.feishu.cn/mock',false]]){
  const events=[],start=Date.now();
  await register({name:'Demo',avatar},e=>events.push(e),{
   render:async()=>'data:image/png;base64,AA==',
   registerApp:async options=>{
    assert.equal(options.appPreset.avatar,avatar);
    options.onQRCodeReady({url,expireIn:60});
    return {};
   }
  });
  assert.equal(events[0].avatarPreset,matched);
  assert.ok(events[0].expiresAt>=start+60000&&events[0].expiresAt<=Date.now()+60000);
 }
});
test('never emits a QR code when rendering has used up the scan window',async()=>{
 const src=fs.readFileSync(path.join(__dirname,'..','register.cjs'),'utf8');
 let time=8000;
 const register=vm.compileFunction(src+'\nreturn register;', ['require','__dirname','module','Date'])(require,path.dirname(__dirname),{},{now:()=>time});
 const events=[];
 await assert.rejects(register({},e=>events.push(e),{
  render:async()=>{time+=5000;return 'data:image/png;base64,AA=='},
  registerApp:async options=>{options.onQRCodeReady({url:'https://open.feishu.cn/fake',expireIn:5});return {}}
 }),/QR_EXPIRED/);
 assert.deepEqual(events,[]);
});
