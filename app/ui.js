'use strict';
const $=s=>document.querySelector(s),nav=$('nav'),work=$('#work'),people=$('#people'),dialog=$('#dialog');
let tokenKey,token='',data,tab=0,mid,version=0,toastTimer;
let pasteToChat=null,applyRoster=null,rosterRequest=null,disposeView=null;
let resumeChat=null,activityVisibility=null,autonomyRevision=0;
function resumeView(){
 if(activityVisibility)return activityVisibility();
 if(document.hidden||!data||data.role!=='owner')return;
 syncMembers();
 resumeChat?.()
}
document.addEventListener('visibilitychange',resumeView);
globalThis.addEventListener?.('focus',resumeView);
// Only the owner can compose. Keep unsent text and files per agent in this tab.
const drafts=new Map();
// Only paged, server-identified chats may reuse a recent first page. Keep raw
// rows in this logged-in tab, never DOM nodes, credentials or persistent data.
const latestCount=16,olderCount=40,recentPages=new Map();
function rememberPage(key,page){
 if(!key)return;
 recentPages.delete(key);
 if(!page.items.length||page.items.length>latestCount||JSON.stringify(page).length>512*1024)return;
 recentPages.set(key,{page,at:Date.now()});
 if(recentPages.size>12)recentPages.delete(recentPages.keys().next().value)
}
function recentPage(key){
 const cached=recentPages.get(key);
 if(cached&&Date.now()>=cached.at&&Date.now()-cached.at<120000)return cached.page;
 recentPages.delete(key)
}
document.addEventListener('paste',e=>pasteToChat?.(e));
const el=(tag,txt,cls)=>{let x=document.createElement(tag);if(txt!=null)display(x,txt);if(cls)x.className=cls;return x};
const safe=f=>async(...args)=>{try{await f(...args)}catch(e){toast(errorLabel(e))}};
function button(t,click,cls){let b=el('button',t,cls);b.onclick=safe(click);return b}
function box(cls,...items){let d=el('div',null,cls);d.append(...items);return d}
function toast(t){let o=$('output');o.hidden=false;display(o,t);clearTimeout(toastTimer);toastTimer=setTimeout(()=>o.hidden=true,4800)}
function validSetting(setting){
 return typeof setting?.enabled==='boolean'&&typeof setting.locked==='boolean'
}
function showActor(){
 const actor=$('#actor');
 const configurable=data.role==='owner'&&!data.demo&&validSetting(data.autoUpdate);
 if(!configurable){
  actor.replaceChildren();
  display(actor,data.role?msg(data.role==='owner'?'班长':'老黄牛 · 管理'):'');
  return
 }
 if(actor.querySelector('.settings'))return;
 display(actor,'');
 const open=button('',updateSettings,'settings');
 open.setAttribute('aria-haspopup','dialog');
 open.append(el('span',msg('班长')),el('span',msg('设置')));
 actor.replaceChildren(open)
}
function updateSettings(){
 if(data.role!=='owner'||data.demo||!validSetting(data.autoUpdate))return;
 const toggle=el('input'),status=el('small'),lock=el('p',msg('环境变量 BANZI_AUTO_UPDATE=0 已关闭自动更新。移除该设置并重启班子后可在这里修改。'));
 toggle.type='checkbox';toggle.setAttribute('role','switch');
 status.setAttribute('role','status');
 const paint=()=>{
  const {enabled,locked}=data.autoUpdate;
  toggle.checked=enabled&&!locked;toggle.disabled=locked;lock.hidden=!locked
 };
 paint();
 toggle.onchange=async()=>{
  if(toggle.disabled||data.autoUpdate.locked)return;
  toggle.disabled=true;display(status,msg('正在保存…'));
  try{
   const {autoUpdate}=await api('auto-update',{enabled:toggle.checked});
   if(!validSetting(autoUpdate))throw Error('未能完成操作');
   data.autoUpdate=autoUpdate;
   display(status,msg('已保存'))
  }catch(e){display(status,errorLabel(e))}
  finally{paint()}
 };
 const label=el('label',null,'update-setting'),running=el('small');
 label.append(el('span',msg('自动更新')),toggle);
 dialog.replaceChildren(box('row',el('h2',msg('设置')),running,button(msg('关闭'),()=>dialog.close(),'minor')),
  label,el('p',data.desktop?msg('班子会在空闲时先备份，再自动更新。'):msg('班子启动时及运行期间每 6 小时检查一次 GitHub 发布的新版（含测试版）。空闲约 30 秒且没有飞书消息在处理时自动切换。')),
  el('p',msg('关闭后停止自动更新，保留当前版本。')),lock,status);
 dialog.showModal();
 // The page may predate a silent restart. Check the running service only on demand.
 api('check').then(({version})=>{
  if(typeof version==='string'&&version)display(running,msg('当前运行版本 v{0}',version))
 }).catch(()=>{/* The settings form remains usable while the service reconnects. */})
}
const error=async r=>{if(!r.ok)throw Object.assign(Error((await r.json()).error||'未能完成操作'),{status:r.status});return r};
async function api(name,x={},signal){
 const response=await fetch('/api/'+name,{method:'POST',headers:{'Content-Type':'application/json','X-Banzi':token},body:JSON.stringify(x),signal});
 if(response.status===401||response.status===403)recentPages.clear();
 let r=await error(response);
 return name==='file'?r.blob():r.json();
}
function avatar(id,cls){
 const i=el('img',null,cls),a=data.avatars.find(p=>p.no===id)||data.avatars[0];
 if(a)i.src='/'+a.file;
 i.alt='';return i
}
function referralPortrait(no){
 // A referral carries the portable file number. Desktop roster IDs can differ.
 if(typeof no!=='string'||!/^(?:0[1-9]|[1-5][0-9]|6[0-4])$/.test(no))return;
 const path='avatars/'+no+'.png';
 if(!data.avatars.some(a=>a.file===path))return;
 const pic=el('img');
 pic.src='/'+path;pic.alt='';
 return pic
}
function avatarName(a){
 return ()=>language==='en'&&a.nameEn||a.name||a.no
}
function avatarChoices(kind){return data.avatars.filter(a=>a.kind===kind)}
function preferredAvatar(kind,selected,memberId){
 const choices=avatarChoices(kind);
 return choices.find(a=>a.no===selected)||
  choices.find(a=>!data.rows.some(m=>m.id!==memberId&&m.avatar===a.no))||choices[0]
}
function kindSelect(){return select([['牛',msg('牛 · 稳定执行')],['马',msg('马 · 主动策划')]])}
function chooseAvatar(popup,kind,pic,onPick){
 const group=box('avatars'),close=button(msg('关闭'),()=>popup.close(),'minor');
 let selected;
 for(const a of avatarChoices(kind)){
  const name=avatarName(a);
  const b=button('',()=>{onPick(a);popup.close()});
  b.setAttribute('aria-pressed',String(a.no===pic));
  display(b,name,'aria-label');display(b,name,'title');
  b.append(avatar(a.no),el('small',name));group.append(b);
  if(a.no===pic){selected=b;b.autofocus=true}
 }
 const heading=msg('选择头像 · {0}',msg(kind));
 popup.setAttribute('aria-label',heading());
 popup.addEventListener('close',()=>popup.removeAttribute('aria-label'),{once:true});
 popup.replaceChildren(box('row',el('h2',heading),close),group);
 popup.showModal();(selected||close).focus()
}
function option(value,label){const o=el('option',label);o.value=value;return o}
function select(pairs,value){let x=el('select');for(let [k,v]of pairs)x.add(option(k,v));if(value!=null)x.value=value;return x}
function who(m,badge){
 const b=el('b',m.name),role=()=>msg(m.kind)()+' · '+m.role;
 const line=el('small',badge?null:role);
 if(badge)line.append(el('span',role),badge);
 b.append(line);return b
}
function current(){return data.rows.find(m=>m.id===mid)}

const autonomyLabels={
 waiting:msg('等待唤醒'),working:msg('正在推进'),scheduled:msg('已安排'),
 done:msg('本轮已完成'),blocked:msg('等待条件满足'),paused:msg('已暂停'),
 uncertain:msg('结果待核实'),failed:msg('本轮失败')
};
function autonomyOf(member){
 const a=member?.autonomy;
 if(data.role==='owner'&&!data.demo&&member?.kind==='马'&&!member.retired&&member.ownerChatKey&&
    typeof a?.enabled==='boolean'&&Object.hasOwn(autonomyLabels,a.status))return a
}
function autonomyLabel(a){
 return autonomyLabels[a.enabled?a.status:'paused']
}
function nextWake(a){
 if(!a.enabled||!Number.isFinite(a.nextAt)||a.nextAt<=0)return '';
 const date=new Date(a.nextAt*1000);
 if(Number.isNaN(date.getTime()))return '';
 const time=()=>date.toLocaleString(language==='en'?'en-US':'zh-CN',{
  month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'
 });
 return msg('下次唤醒 {0}',time)
}

function setupLinks(links){
 const items=[];
 for(const [key,title] of [['feedback','反馈与建议 · GitHub'],['releases','查看更新'],['sponsor','支持班子 · 爱发电']]){
  let url;
  try{url=new URL(links?.[key])}catch{continue}
  if(url.protocol!=='https:'||url.username||url.password)continue;
  const link=el('a',msg(title));
  link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';
  items.push(link)
 }
 $('#links').hidden=!items.length;
 $('#links').onclick=()=>{
  dialog.replaceChildren(box('row',el('h2',msg('社区')),button(msg('关闭'),()=>dialog.close())),box('resources',...items));
  dialog.showModal()
 }
}

for(const node of document.querySelectorAll('[data-key]'))display(node,msg(node.textContent));
$('#language').onclick=()=>setLanguage(language==='en'?'zh':'en',true);
display($('#language'),msg('语言'),'title');
setLanguage(localPreference()||(/^zh/i.test(navigator.language)?'zh':'en'));
const sign=$('#sign'),code=$('#code'),loginError=$('#login-error');
async function login(){
 recentPages.clear();
 sign.disabled=true;loginError.hidden=true;
 try{
  let r=await api('check');
  // Read the correct credential only after identifying this installation.
  // Existing desktop owners keep their original local login on upgrade.
  if(!tokenKey){
   tokenKey=r.desktop?'banzi':'banzi.community.token';
   token=(r.desktop&&sessionStorage.manager)||localStorage.getItem(tokenKey)||'';
   if(token)r=await api('check')
  }
  if(!localPreference()&&['zh','en'].includes(r.language))setLanguage(r.language);
  $('#demo').hidden=!r.demo;
  setupLinks(r.links);
  if(!r.role){
   code.textContent=String(100000+crypto.getRandomValues(new Uint32Array(1))[0]%900000);
   code.hidden=!!r.demo;
   if(r.demo){
    display($('.verify h2'),msg('体验班子'));
    display($('.verify p'),msg('试试招聘牛马、分派任务、查看工作摘要。'))
   }
   display(sign,msg(r.demo?'进入演示':'验证班长身份'));
   sign.onclick=async()=>{
    sign.disabled=true;loginError.hidden=true;display(sign,msg('登录中…'));
    try{
     const t=await api('login',{digits:code.textContent});
     token=t.token;localStorage.setItem(tokenKey,token);
     await login()
    }catch(e){
     display(loginError,errorLabel(e));loginError.hidden=false;
     display(sign,msg(r.demo?'进入演示':'验证班长身份'));sign.disabled=false
    }
   };
   sign.disabled=false;return
  }
  $('#actor').setAttribute('data-role',r.role);
  if(r.role!=='owner'){tab=1;nav.children[0].disabled=true}
  await refresh();
  $('#login').hidden=true;$('#body').hidden=nav.hidden=false;
 }catch(e){
  display(loginError,errorLabel(e));loginError.hidden=false;display(sign,msg('重试'));sign.onclick=login;sign.disabled=false
 }
}
async function refresh(){
 data=await api('members');$('#demo').hidden=!data.demo;if(data.links)setupLinks(data.links);
 showActor();
 if(!current())mid=data.rows[0]?.id;
 render()
}
// Deputy actions or Feishu messages can change the roster outside this page.
// Keep the active view and any draft or form in place when syncing the sidebar.
async function syncMembers(){
 const v=version,revision=autonomyRevision;
 const blocked=()=>dialog.open||(tab===1&&(current()?.feishu.waiting||current()?.feishu.pending||work.querySelector('.pair-dialog[open]')));
 if(document.hidden||data.role!=='owner'||rosterRequest===v||blocked())return;
 rosterRequest=v;
 try{
  const next=await api('members');
  if(v!==version||blocked()||revision!==autonomyRevision)return;
  if(next.role!=='owner'||!next.rows.some(r=>r.id===mid)){recentPages.clear();return}
  const signature=rows=>JSON.stringify(rows.map(r=>[r.id,r.name,r.role,r.kind,r.avatar]));
  const changed=signature(next.rows)!==signature(data.rows);
  const settingsChanged=validSetting(data.autoUpdate)!==validSetting(next.autoUpdate)||data.desktop!==next.desktop||data.demo!==next.demo;
  data=next;
  if(settingsChanged)showActor();
  if(changed)drawMembers();
  applyRoster?.(current(),changed);
 }catch{/* Background updates retry without interrupting a draft. */}
 finally{if(rosterRequest===v)rosterRequest=null}
}
function drawMembers(){
 people.hidden=tab>=2;people.replaceChildren();
 if(tab===3)return;
 for(let m of data.rows){
  const b=button('',()=>{mid=m.id;render()},'who'+(mid===m.id?' on':''));
  b.append(avatar(m.avatar),who(m));
  people.append(b)
 }
 if(data.role==='owner')people.append(button(msg('招聘牛马'),hire,'new-agent'))
}
function render(){
 const v=++version;
 disposeView?.();
 pasteToChat=applyRoster=disposeView=resumeChat=activityVisibility=null;
 const canViewActivity=data.role==='owner'&&!data.demo;
 if(tab===3&&!canViewActivity)tab=2;
 [...nav.children].forEach((b,i)=>{
  if(i===3)b.hidden=!canViewActivity;
  b.className=i===tab?'on':'';
  b.onclick=()=>{if(!b.hidden&&!(tab===3&&i===3)){tab=i;render()}}
 });
 drawMembers();
 work.replaceChildren();
 if(tab===3)return activity(v);
 if(tab===0)chat(current(),v);else if(tab===1)card(current(),v);else summary(v);
 function scheduleRoster(){
  if(v!==version)return;
  syncMembers();
  setTimeout(scheduleRoster,15000)
 }
 setTimeout(scheduleRoster,15000)
}
function populateEfforts(model,field,preferred){
 field.replaceChildren();
 const choices=data.models[model.value]||[];
 for(const effort of choices){
  const label=effort===''?msg('跟随模型默认设置'):effort[0].toUpperCase()+effort.slice(1);
  field.add(option(effort,label))
 }
 if(choices.includes(preferred))field.value=preferred
}
function addField(grid,title,field,cls){
 const label=el('label',null,cls);
 label.append(el('span',msg(title)),field);grid.append(label);return field
}
// Member duties are stored on a single line in the shared roster.
function dutyText(field){return field.value.trim().replace(/[ \t]*[\r\n\t]+[ \t]*/g,' ')}
// Original skill labels are data, not translation keys or HTML.
function skillHint(node,hint){
 if(typeof hint==='string'&&hint){
  node.title=hint;node.setAttribute('aria-description',hint)
 }else{
  node.removeAttribute('title');node.removeAttribute('aria-description')
 }
 return node
}
function hireSkills(choices=Object.values(data.skills||{}),source=()=>null){
 const names=[...new Set(choices)].sort((a,b)=>a.localeCompare(b));
 const selected=new Set(),controls=[];
 const group=el('fieldset',null,'hire-skills wide'),legend=el('legend',msg('业务 Skill（可多选）'));
 const count=el('span',null,'skill-count'),list=box('skill-options');
 count.setAttribute('aria-live','polite');group.append(legend);
 if(names.length>6){
  const search=el('input');search.type='search';search.className='skill-search';
  display(search,msg('搜索业务 Skill'),'placeholder');display(search,msg('搜索业务 Skill'),'aria-label');
  const empty=el('small',msg('没有匹配的 Skill'));empty.hidden=true;
  search.oninput=()=>{
   const q=search.value.trim().toLowerCase();
   for(const row of list.children)row.hidden=!row.getAttribute('data-skill').includes(q);
   empty.hidden=[...list.children].some(row=>!row.hidden)
  };
  group.append(search,empty);controls.push(search)
 }
 for(const name of names){
  const label=el('label'),check=el('input');check.type='checkbox';check.value=name;
  const hint=data.skillHints?.[name];
  skillHint(label,hint);skillHint(check,hint);
  label.setAttribute('data-skill',name.toLowerCase());
  check.onchange=()=>{
   if(check.checked)selected.add(name);else selected.delete(name);
   display(count,selected.size?msg('已选 {0} 项',selected.size):'')
  };
  const detail=source(name),title=el('span',name);
  label.append(check,detail?box('skill-source',title,el('small',detail)):title);
  list.append(label);controls.push(check)
 }
 group.append(count,names.length?list:el('small',msg('暂无可绑定的本地 Skill。')));
 return {group,selected,disable:on=>{for(const x of controls)x.disabled=on},fill(values){
  for(const x of controls){
   if(x.type==='search'){x.value='';x.oninput()}
   else{x.checked=values.includes(x.value);x.onchange()}
  }
 }}
}
function askDeputy(deputy){
 dialog.close();mid=deputy.id;tab=0;render();
 const draft=drafts.get(mid),area=draft.area;
 const template=msg('我做的是【业务】，想招一位帮我【具体工作】的牛马，希望交付【成果】。请你帮我选类型、配技能。');
 const insert=()=>{
  const text=template();
  if(!area.value.includes(text)){
   const prefix=area.value?area.value+'\n':'';
   area.value=prefix+text;area.oninput();
   const slot=text.match(/【[^】]+】|\[[^\]]+\]/);
   if(slot)area.setSelectionRange?.(prefix.length+slot.index,prefix.length+slot.index+slot[0].length)
  }
  area.focus()
 };
 if(!area.value.trim()&&!draft.files.length&&!draft.sending)return insert();
 // Preserve an unrelated message or upload in the owner's original conversation.
 if(!area.value.includes(template())){
  const add=button(msg('插入招聘模板'),()=>{insert();add.hidden=true},'minor template-insert');
  work.querySelector('.composer').prepend(add)
 }
 area.focus()
}
function practices(grid){
 const field=addField(grid,'工作经验',el('textarea'),'wide');
 field.className='practices';field.maxLength=4000;
 return field
}
const canRefer=m=>data.role==='owner'&&m.id!=='deputy';
async function refer(m){
 if(!canRefer(m)||dialog.open)return;
 const close=button(msg('取消'),()=>dialog.close());
 const title=el('h2',msg('内推给班友')),status=el('small',msg('正在整理你和这位牛马聊过的工作经验…'));
 status.setAttribute('role','status');
 const controller=new AbortController();
 dialog.addEventListener('close',()=>controller.abort(),{once:true});
 const live=()=>dialog.open&&dialog.contains(title)&&!controller.signal.aborted;
 dialog.replaceChildren(title,status,box('row',close));
 dialog.showModal();
 try{
  const r=await api('referral-preview',{mid:m.id},controller.signal);
  if(!live())return;
  const grid=box('config'),name=addField(grid,'姓名',el('input')),role=addField(grid,'岗位',el('input'));
  const duty=addField(grid,'职责',el('textarea'),'wide'),experience=practices(grid);
  name.value=r.name;role.value=r.role;duty.value=r.duty;experience.value=r.experience;
  const skills=hireSkills(r.skills,slug=>{
   if(r.localOnly?.includes(slug))return msg('仅名称');
   if(r.bundled?.includes(slug))return r.filtered?.includes(slug)?
    msg('随包文档有删减或需本机工具'):msg('随包文档');
  });
  grid.append(skills.group);skills.fill(r.skills);
  const head=box('referral-summary',avatar(r.avatar),box('referral-details',
   el('b',msg('类型 · {0}',msg(r.kind))),
   el('small',msg('班友会收到头像、下方资料和勾选的技能名称。')),
   ...(r.bundled?.length?[el('small',msg('勾选带文档的技能会附上可分享的 SKILL.md 正文和参考文档。'))]:[]),
   el('small',msg('内推包不含聊天记录、附件、登录凭据、脚本或本机配置。分享前请核对资料和文档，避免泄露隐私。')),
   el('small',msg('可以直接修改下面的信息，只影响这次内推。'))));
  const note=el('small',r.notice,'referral-note');note.hidden=!r.notice;
  display(status,'');status.className='form-error';
  const save=button(msg('下载内推包'),async()=>{
   if(save.disabled||!live())return;
   display(status,'');save.disabled=true;skills.disable(true);
   try{
    const pack=await api('referral-export',{mid:m.id,name:name.value.trim(),role:role.value.trim(),
     duty:dutyText(duty),kind:r.kind,avatar:r.avatar,experience:experience.value.trim(),
     skills:[...skills.selected],skillRevision:r.skillRevision},controller.signal);
    if(!live())return;
    const bytes=Uint8Array.from(atob(pack.data),s=>s.charCodeAt(0));
    const link=el('a');link.href=URL.createObjectURL(new Blob([bytes],{type:'application/zip'}));
    link.download=pack.name;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    dialog.close()
   }catch(e){if(live())display(status,errorLabel(e))}
   finally{save.disabled=false;skills.disable(false)}
  },'cta');
  dialog.replaceChildren(title,head,note,grid,status,box('row hire-actions',close,save));
  dialog.scrollTop=0
 }catch(e){if(live())display(status,errorLabel(e))}
}
function referralData(file){
 return new Promise((resolve,reject)=>{
  const reader=new FileReader();
  reader.onload=()=>resolve(reader.result.split(',')[1]);
  reader.onabort=reader.onerror=()=>reject(Error('无法读取内推包'));
  reader.readAsDataURL(file)
 })
}
function hire(){
 const grid=box('config'),error=el('small',null,'form-error');
 const name=addField(grid,'姓名',el('input')),role=addField(grid,'岗位',el('input'));
 const duty=addField(grid,'职责',el('textarea'),'wide');
 const kind=addField(grid,'选择类型',kindSelect());
 // Open the full gallery over the form so the draft stays put on small screens.
 const picker=el('dialog'),picks=new Map();
 const portrait=button('',()=>chooseAvatar(picker,kind.value,pic,a=>{
  picks.set(kind.value,a.no);portraits()
 }),'avatar-preview');
 portrait.setAttribute('aria-haspopup','dialog');
 grid.append(box('avatar-field',el('small',msg('选择头像')),portrait));
 const model=addField(grid,'模型',select(Object.keys(data.models).map(x=>[x,x]),current().model));
 const effort=addField(grid,'推理强度',el('select'));
 model.onchange=()=>populateEfforts(model,effort,current().effort);model.onchange();
 const skillSlot=box('wide'),deputy=data.rows.find(m=>m.id==='deputy');
 let skills=hireSkills(),referralPayload;
 skillSlot.append(skills.group);grid.append(skillSlot);
 const room=el('input',null,'room-request');room.type='checkbox';
 if(!data.demo){
  const option=el('label',null,'wide room-option');
  option.append(room,el('span',msg('负责在飞书建群、邀请其他牛马')));
  grid.append(option)
 }
 const recommend=button('',()=>askDeputy(deputy),'hire-deputy');
 if(deputy){
  const title=el('b',msg('找{0}招',deputy.name));
  recommend.append(avatar(deputy.avatar),box('hire-tip',box('hire-title',title,el('span',msg('推荐'))),
   el('small',msg('说说你要做什么，帮你定岗位、选牛马、配技能。'))))
 }
 let pic,experience;
 function portraits(){
  const choice=preferredAvatar(kind.value,picks.get(kind.value));
  pic=choice?.no;portrait.disabled=!choice;
  const title=choice?avatarName(choice):msg('头像或类型不可用');
  display(portrait,msg('选择头像 · {0}',title),'aria-label');
  display(portrait,title,'title');
  portrait.replaceChildren(avatar(pic),el('span',title))
 }
 kind.onchange=portraits;portraits();
 const chooser=el('input');chooser.type='file';chooser.accept='.zip';chooser.hidden=true;
 const use=button(msg('使用内推'),()=>chooser.click(),'minor');
 const filename=el('small',msg('选择内推包，或拖到这里'));
 const trust=el('small',msg('只导入可信来源的内推包。'));
 const referral=box('referral-input',use,box('referral-details',filename,trust));
 const hint=el('small',null,'referral-note'),missing=el('small',null,'referral-warning');
 const issue=el('small',null,'referral-warning'),renamed=box('referral-note');
 issue.setAttribute('role','alert');issue.hidden=hint.hidden=missing.hidden=renamed.hidden=true;
 const collision=el('small',msg('已有同名成员，请改名后再招聘。'),'referral-warning');
 collision.setAttribute('role','alert');collision.hidden=true;
 grid.children[0].append(collision);
 const taken=()=>experience&&data.rows.some(row=>row.name.trim().toLowerCase()===name.value.trim().toLowerCase());
 const suggest=()=>{
  collision.hidden=!taken();
  name.setAttribute('aria-invalid',String(!collision.hidden))
 };
 name.oninput=suggest;
 chooser.onchange=()=>{
  const file=chooser.files[0];chooser.value='';return readReferral(file)
 };
 referral.ondragover=e=>{
  if(!Array.from(e.dataTransfer?.types||[]).includes('Files'))return;
  e.preventDefault();e.dataTransfer.dropEffect=use.disabled?'none':'copy';
  referral.classList.toggle('drag-active',!use.disabled)
 };
 referral.ondragleave=e=>{if(!referral.contains(e.relatedTarget))referral.classList.toggle('drag-active',false)};
 referral.ondrop=e=>{
  e.preventDefault();referral.classList.toggle('drag-active',false);
  const files=e.dataTransfer?.files;
  if(files?.length===1)return readReferral(files[0]);
  display(issue,msg('请一次导入一个内推包。'));issue.hidden=false
 };
 async function readReferral(file){
  if(!file||use.disabled||!dialog.open)return;
  issue.hidden=true;use.disabled=create.disabled=true;display(use,msg('读取中…'));
  try{
   if(!file.size||file.size>1024*1024)throw Error('请选择不超过 1 MiB 的内推包');
   const encoded=await referralData(file);
   if(!dialog.open||!dialog.contains(use))return;
   const r=await api('referral-read',{data:encoded});
   if(!dialog.open||!dialog.contains(use))return;
   const {bundled=[],local=[],missing:gaps=[],aliases={}}=r;
   if(![r.name,r.role,r.duty,r.experience,r.avatar].every(x=>typeof x==='string')||
      !['牛','马'].includes(r.kind)||
      ![r.skills,bundled,local,gaps].every(names=>Array.isArray(names)&&names.every(x=>typeof x==='string'))||
      (bundled.length&&!r.review)||!aliases||typeof aliases!=='object'||Array.isArray(aliases))throw Error('无法读取内推包');
   const changes=Object.entries(aliases);
   if(changes.some(([from,to])=>!from||!bundled.includes(to)||!r.skills.includes(to)||Object.hasOwn(aliases,to)))
    throw Error('无法读取内推包');
   // Keep the reviewed names exactly as returned, including extended short IDs.
   const choices=[...Object.values(data.skills||{}),...r.skills,...bundled]
    .filter(s=>!gaps.includes(s)&&!Object.hasOwn(aliases,s));
   const next=hireSkills(choices,slug=>local.includes(slug)?msg('使用本机版'):bundled.includes(slug)?msg('随包导入'):null);
   next.fill(r.skills);
   // Swap the reviewed bytes and the skill list together, only after a successful read.
   // Even a names-only package depends on the local skill catalog at preview time.
   referralPayload=r.review?{referralData:encoded,referralReview:r.review}:undefined;
   room.checked=false;
   skills=next;skillSlot.replaceChildren(skills.group);
   name.value=r.name;role.value=r.role;duty.value=r.duty;
   kind.value=r.kind;picks.clear();picks.set(r.kind,r.avatar);portraits();
   if(!experience)experience=practices(grid);
   experience.value=r.experience;
   display(filename,file.name);
   trust.hidden=Boolean(r.notice);
   display(hint,()=>[msg('点击「确认招聘」后才会创建新成员。')(),r.notice].filter(Boolean).join(' '));
   hint.hidden=false;
   renamed.hidden=!changes.length;
   renamed.replaceChildren();
   if(changes.length){
    // Older servers return only partial renames. Use a neutral heading for those.
    const suffix=changes[0][1].match(/-([a-z0-9]{6,})$/)?.[1];
    const shared=suffix&&changes.length===bundled.length&&bundled.every(s=>s.endsWith('-'+suffix));
    renamed.append(el('small',shared?msg('所有随包技能名都加上新成员的短 ID「{0}」。',suffix):msg('随包技能改名对照')));
    for(const [from,to] of changes)renamed.append(el('small',from+' → '+to))
   }
   missing.hidden=!gaps.length;
   display(missing,gaps.length?msg('本机暂缺 {0}，可在招聘后补齐。',gaps.join('、')):'');
   display(error,'');
   suggest()
  }catch(e){
   display(issue,experience?msg('更换失败，仍保留原内推资料。{0}',errorLabel(e)):errorLabel(e));issue.hidden=false
  }finally{
   use.disabled=create.disabled=false;display(use,experience?msg('更换文件'):msg('使用内推'))
  }
 }
 const cancel=button(msg('取消'),()=>dialog.close());
 const create=button(msg('确认招聘'),async()=>{
  if(create.disabled)return;
  if(!pic)return display(error,msg('头像或类型不可用'));
  if(![name,role,duty].every(x=>x.value.trim()))return display(error,msg('请填写姓名、岗位和职责。'));
  if(taken()){suggest();name.focus();return}
  if(!model.value||!data.models[model.value]?.includes(effort.value))return display(error,msg('请选择可用的模型和推理强度。'));
  display(error,'');create.disabled=cancel.disabled=recommend.disabled=use.disabled=true;skills.disable(true);display(create,msg('招聘中…'));
  const selected=[...skills.selected];
  let hired=false;
  try{
   const r=await api('hire',{name:name.value.trim(),role:role.value.trim(),duty:dutyText(duty),
    kind:kind.value,avatar:pic,model:model.value,effort:effort.value,...(selected.length||referralPayload?{skills:selected}:{}),
    ...referralPayload,...(room.checked?{roomManagement:true}:{}),
    ...(experience?{experience:experience.value.trim()}:{})});
   hired=true;
   dialog.close();mid=r.mid;tab=1;await refresh();
   if(selected.length&&!selected.every(s=>current()?.id===r.mid&&current().business.includes(s)))
    toast(msg('已招聘，部分 Skill 未绑定，请核对名片。'));
   else toast(selected.length?msg('招聘成功，已绑定 {0} 项业务 Skill。',selected.length):
    data.demo?msg('招聘成功'):msg('招聘成功，可在名片中绑定业务 Skill 和飞书。'))
  }catch(e){
   if(hired)toast(msg('招聘成功，名片加载失败。请刷新页面查看。'));
   else if(e.message==='名字已使用')display(error,msg('名字已使用。若上次招聘中断，请先核对原成员，避免重复招聘。'));
   else display(error,errorLabel(e))
  }
  finally{create.disabled=cancel.disabled=recommend.disabled=use.disabled=false;skills.disable(false);display(create,msg('确认招聘'))}
 },'cta');
 dialog.oncancel=e=>{if(create.disabled)e.preventDefault()};
 dialog.addEventListener('close',()=>{dialog.oncancel=null;referralPayload=undefined},{once:true});
 const intro=deputy?[recommend]:[];
 dialog.replaceChildren(el('h2',msg('招聘牛马')),...intro,referral,issue,hint,renamed,missing,el('div',msg('自己招聘'),'hire-divider'),
  grid,error,box('row hire-actions',cancel,create),picker,chooser);
 dialog.showModal();dialog.scrollTop=0;(deputy?recommend:name).focus({preventScroll:true})
}
function clipboardFiles(clip){
 // These are two representations of the same files. Copy them synchronously
 // while the paste event still allows access, without uploading duplicates.
 const files=Array.from(clip.files||[]);
 if(files.length)return files;
 return Array.from(clip.items||[]).filter(x=>x.kind==='file').map(x=>x.getAsFile()).filter(Boolean)
}
function uploadName(f){
 if(f.name?.trim())return f.name;
 const ext={'image/png':'png','image/jpeg':'jpg','image/webp':'webp','image/gif':'gif','image/bmp':'bmp',
  'image/tiff':'tif','image/avif':'avif','application/pdf':'pdf','text/plain':'txt'}[f.type];
 return (f.type?.startsWith('image/')?msg('截图-')():msg('附件-')())+crypto.randomUUID().slice(0,8)+'.'+(ext||'bin')
}
async function previewImage(f,item,draw){
 if(!/^image\/(?:png|jpeg|webp|gif|bmp|avif)$/i.test(f.type)||typeof createImageBitmap!=='function')return;
 let image;
 try{
  image=await createImageBitmap(f);
  const canvas=el('canvas',null,'attachment-thumb');canvas.width=canvas.height=68;
  const scale=Math.min(68/image.width,68/image.height),w=image.width*scale,h=image.height*scale;
  canvas.getContext('2d').drawImage(image,(68-w)/2,(68-h)/2,w,h);
  item.thumb=canvas;draw()
 }catch{/* Filename and removal remain available when a preview cannot be decoded. */}
 finally{image?.close()}
}
function chat(m,v){
 const id=m.id,log=box('log'),list=box('uploads'),area=el('textarea'),file=el('input');
 // Only the owner composer has a draft. Do not persist private text to storage.
 const draft=drafts.get(id)||{text:'',files:[]},files=draft.files;
 drafts.set(id,draft);
 area.value=draft.text;area.oninput=()=>{draft.text=area.value};
 draft.area=area;
 disposeView=()=>{
  draft.text=area.value;delete draft.area;delete draft.redraw;
  cancelHistory();menuRequest?.abort()
 };
 const selector=box('conversation-picker'),note=el('span'),returnMine=button(msg('回到我的会话'),()=>choose(''),'minor');
 const editName=button(msg('备注名'),()=>{
  const row=entries.find(x=>x.key===selected);
  if(!row||row.mine||version!==v)return;
  const field=el('input'),err=el('small');
  field.value=row.alias||'';field.maxLength=32;display(field,msg('输入备注名，留空恢复原名'),'placeholder');
  const save=button(msg('保存'),async()=>{
   if(save.disabled||version!==v||row.key!==selected)return;
   save.disabled=true;
   try{await api('view-name',{mid:id,conversation:row.key,name:field.value.trim()});dialog.close();await users(true)}
   catch(e){display(err,errorLabel(e))}finally{save.disabled=false}
  },'cta');
  field.onkeydown=e=>{if(!e.isComposing&&e.key==='Enter')save.click()};
  dialog.replaceChildren(el('h2',msg('设置会话备注名')),el('p',msg('仅班长可见。会话、工作摘要和 Codex 侧边栏优先显示备注名，清空后恢复飞书名。')),field,err,
   box('row',button(msg('取消'),()=>dialog.close()),save));
  dialog.showModal();field.focus()
 },'edit-alias');
 const reading=box('reading',box('viewer-label',note,editName),returnMine);
 const syncing=el('small',null,'history-sync');
 syncing.setAttribute('role','status');syncing.hidden=true;
 reading.hidden=true;note.setAttribute('aria-live','polite');
 let feed=null,pending=null,selected='',generation=0,menuVersion='',menuTime=0;
 let ownerKey=m.ownerChatKey||'',menuRequest,loadingMenu=false;
 const controller=()=>typeof AbortController==='function'?new AbortController():null;
 const pageKey=(key=selected)=>data.role==='owner'&&(key||ownerKey)
  ?JSON.stringify([id,key?'viewer':'owner',key||ownerKey]):'';
 function cancelHistory(){
  pending?.controller?.abort();pending=null;
  feed?.paging?.abort()
 }
 function ownerChanged(key,withPage=false){
  if(key===ownerKey)return;
  recentPages.delete(pageKey(''));
  // The menu or history can observe a new binding before the roster does.
  if(m.ownerChatKey!==key){delete m.autonomy;showProgress()}
  m.ownerChatKey=ownerKey=key;
  if(selected)return;
  if(withPage)feed=null;
  else openFeed()
 }
 let entries=[{key:'',name:'班长',mine:true,state:''}];
 const label=x=>x.mine?msg('班长（我）'):()=>x.label()+(x.state?' · '+valueOfLabel(statusLabel(x.state)):'');
 function menu(){
  const selectedRow=entries.find(x=>x.key===selected);
  const options=entries.map(x=>[x.key,label(x)]);
  const dropdown=select(options,selected);
  display(dropdown,msg('切换会话对象'),'aria-label');
  dropdown.onchange=()=>choose(dropdown.value);
  if(!selectedRow)dropdown.selectedIndex=-1;
  selector.hidden=options.length===1&&selectedRow?.mine===true;
  selector.replaceChildren(el('small',msg('会话对象')),dropdown);
  display(note,!selectedRow?msg('当前会话已变更，请重新选择'):selectedRow.group?
   msg('只读查看 · 请在飞书群里 @{0} 继续对话',m.name):
   msg('只读查看 · {0} 与 {1} 的会话',selectedRow.label,m.name));
  editName.hidden=!selectedRow||selectedRow.mine;
 }
 async function users(force=false){
  if(v!==version||document.hidden||(loadingMenu&&force!==true))return;
  menuRequest?.abort();menuRequest=controller();loadingMenu=true;
  const epoch=++menuTime,startedOn=ownerKey;
  try{
   const {items}=await api('conversations',{mid:id,includeDialogs:false},menuRequest?.signal);
   if(v!==version||epoch!==menuTime)return;
   // Older services also return topic metadata. It must not reset an open picker.
   const signature=JSON.stringify(items, (key,value)=>key==='dialogs'?undefined:value);
   if(signature===menuVersion)return;
   menuVersion=signature;
   const counts=new Map(),shown=new Map();
   // Group names include a verified group label, even for local aliases.
   const title=x=>x.group?x.name:x.alias||x.name;
   for(const x of items)counts.set(title(x),(counts.get(title(x))||0)+1);
   entries=items.map(x=>{
    const name=title(x),n=(shown.get(name)||0)+1;shown.set(name,n);
    const displayName=x.group?userLabel(x.name,true):x.alias||userLabel(x.name);
    return {...x,label:()=>valueOfLabel(displayName)+(counts.get(name)>1?' · '+n:'')}
   });
   const mine=entries.find(x=>x.mine);
   if(mine?.ownerChatKey&&startedOn===ownerKey)ownerChanged(mine.ownerChatKey);
   if(!entries.some(x=>x.key===selected)){
    recentPages.delete(pageKey());
    cancelHistory();generation++;feed=null;syncing.hidden=true;log.replaceChildren(el('p',msg('会话已变更，请重新选择。'),'empty'))
   }
   menu()
  }catch(e){
   if(v===version&&epoch===menuTime&&!menuVersion)
    selector.replaceChildren(button(msg('重新加载会话对象'),users,'minor'))
  }finally{if(epoch===menuTime){loadingMenu=false;menuRequest=null}}
 }
 function choose(k){
  if(v!==version||selected===k||!entries.some(x=>x.key===k))return;
  selected=k;
  toggleComposer();
  menu();openFeed()
 }
 display(area,msg('给{0}发消息…',m.name),'placeholder');file.type='file';file.multiple=true;file.hidden=true;
 async function download(path,mine){
  if(selected||v!==version)return;
  const start=generation;
  let b=await api('file',{mid:id,file:path,bucket:mine?'附件':'交付'});
  if(selected||v!==version||start!==generation)return;
  let a=el('a');a.href=URL.createObjectURL(b);a.download=path.split('/').pop();a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)
 }
 function welcome(){
  const emptyLabel=entries.find(x=>x.key===selected)?.group?msg('这个群还没有聊天记录'):msg('这位班友还没有聊天记录');
  const empty=box('empty',avatar(m.avatar),el('b',m.name),el('p',selected?emptyLabel:m.duty));
  if(id==='deputy'&&!selected&&!composer.hidden){
   const sample=msg('我是做跨境电商的，帮我组建一个运营团队');
   const ask=button(sample,()=>{
    if(!activeDraft())return;
    // Never replace an existing draft or submit an example automatically.
    area.value+=(area.value.trim()?'\n':'')+sample();
    area.oninput();area.focus()
   },'example');
   empty.append(el('small',msg('试试这样告诉我你的需求'),'try'),ask)
  }
  return empty
 }
 function bubble(x){
  const d=box('msg'+(x.mine?' mine':' answer'));
  if(x.mine||typeof renderAnswer!=='function')d.textContent=x.text;
  else renderAnswer(d,x.text,referralPortrait(x.referralAvatar));
  for(const f of x.files){
   const name=f.split(/[\\/]/).pop();
   d.append(selected?el('small',msg('附件 · {0}',name),'file-label'):button('↓ '+name,()=>download(f,x.mine)))
  }
  if(x.state)d.append(el('small',statusLabel(x.state)));
  return d
 }
 // Older servers send the entire list. Slice before rendering or comparing it.
 function localPage(items,end=items.length,count=latestCount){
  const start=Math.max(0,end-count);
  return {items:items.slice(start,end).map((x,i)=>({...x,key:start+i})),next:start}
 }
 function segment(next){
  const owner=feed;
  const part={next,older:box('history-older'),latest:box('history-latest')};
  part.more=button(msg('加载更早消息'),()=>owner===feed&&earlier(part),'history-more');
  part.more.hidden=!next;
  log.append(part.more,part.older,part.latest);
  return part
 }
 function openFeed(){
  if(v!==version)return;
  cancelHistory();generation++;feed=null;
  const cached=recentPage(pageKey());
  syncing.hidden=!cached;
  if(cached){
   display(syncing,msg('正在同步最新消息…'));
   showLatest(cached)
  }
  else{
   const loading=el('p',msg('正在加载会话…'),'empty');
   loading.setAttribute('role','status');log.replaceChildren(loading)
  }
  update()
 }
 function historyError(e){
  if(!feed||e.status===401||e.status===403){
   syncing.hidden=true;
   feed=null;
   const error=box('empty',el('p',errorLabel(e)),button(msg('重试'),openFeed,'minor'));
   error.setAttribute('role','status');
   log.replaceChildren(error)
  }else if(!syncing.hidden)display(syncing,msg('暂时显示上次的消息，正在重试…'));
  if(e.status===403)users(true)
 }
 async function earlier(part){
  if(v!==version||!feed||feed.busy||!part.next)return;
  cancelHistory();
  const active=feed;
  active.busy=part.more.disabled=true;
  active.paging=controller();
  display(part.more,msg('正在加载…'));
  try{
   const {items,next,ownerChatKey}=active.local?localPage(active.local,part.next,olderCount):
    await api('history',{mid:id,conversation:selected,pageSize:olderCount,before:part.next},active.paging?.signal);
   if(v!==version||active!==feed)return;
   if(!selected&&ownerChatKey&&ownerChatKey!==ownerKey)return ownerChanged(ownerChatKey);
   // If the service rolled back during paging, let the next poll switch formats.
   if(!active.local&&typeof next!=='string')return;
   const rows=items.filter(x=>!active.seen.has(x.key));
   const nodes=rows.map(bubble);
   const height=log.scrollHeight,top=log.scrollTop;
   for(const x of rows)active.seen.add(x.key);
   part.older.prepend(...nodes);
   // A long suspension can leave a gap between pages. Stop at the first overlap.
   part.next=rows.length===items.length&&next!==part.next?next:'';
   part.more.hidden=!part.next;
   active.expanded=true;
   log.scrollTop=top+log.scrollHeight-height
  }catch(e){
   if(v!==version||active!==feed)return;
   if(e.status===403||e.status===401)historyError(e);else toast(errorLabel(e))
  }finally{
   active.paging=null;
   active.busy=part.more.disabled=false;
   display(part.more,msg('加载更早消息'))
  }
 }
 log.onscroll=()=>{
  if(feed?.first?.next&&log.scrollTop<=2&&log.scrollHeight>log.clientHeight)earlier(feed.first)
 };
 async function update(afterPost=false){
  if(version!==v||feed?.busy||document.hidden||!entries.some(x=>x.key===selected))return;
  // Focus, visibility and timer events can arrive while a slow response is in flight.
  if(pending?.generation===generation){
   if(afterPost)pending.again=true;
   return
  }
  const conversation=selected,request=pending={generation,controller:controller()};
  const live=()=>v===version&&request.generation===generation&&pending===request;
  const timeout=request.controller&&setTimeout(()=>request.controller.abort(),30000);
  try{
   const query={mid:id,conversation,pageSize:latestCount};
   if(feed?.revision)query.known=feed.revision;
   const result=await api('history',query,request.controller?.signal);
   if(!live())return;
   syncing.hidden=true;
   if(!conversation&&result.ownerChatKey&&result.ownerChatKey!==ownerKey){
    if(result.unchanged)return ownerChanged(result.ownerChatKey);
    ownerChanged(result.ownerChatKey,true)
   }
   const key=pageKey();
   if(result.unchanged){
    const recent=recentPages.get(key);
    if(recent&&recent.page.revision===feed?.revision)recent.at=Date.now();
    return
   }
   const previous=feed?.signature;
   showLatest(result);
   if(typeof result.next!=='string')recentPages.delete(key);
   else if(previous!==feed.signature||!recentPages.has(key))
    rememberPage(key,{items:result.items,next:result.next,revision:result.revision});
   if(id==='deputy'&&!conversation&&result.items.length&&previous!==feed.signature)syncMembers()
  }catch(e){
   if(live())historyError(e.name==='AbortError'?Error('会话加载超时'):e)
  }finally{
   clearTimeout(timeout);
   if(pending===request){
    pending=null;
    if(request.again&&request.generation===generation)update()
   }
  }
 }
 function showLatest(result){
   const local=typeof result.next==='string'?null:result.items;
   const {items,next}=local?localPage(local):result;
   const revision=result.revision||'';
   const signature=revision||JSON.stringify(items);
   if(feed?.signature===signature&&!!feed.local===!!local){feed.local=local;return}
   const scroll=!feed||log.scrollHeight-log.scrollTop-log.clientHeight<95;
   if(!feed||!items.length||!feed.head.length||(!next&&feed.expanded)||
      !!feed.local!==!!local||(local&&local.length<feed.local.length)){
    feed={head:[],seen:new Set()};
    log.replaceChildren();
    if(items.length)feed.first=feed.part=segment(next);
    else log.append(welcome())
   }
   Object.assign(feed,{local,revision,signature});
   if(!items.length)return;
   const previous=new Map(feed.head.map(row=>[row.key,row]));
   const keys=new Set(items.map(x=>x.key));
   const keep=feed.expanded||(!scroll&&next);
   if(!keep){
    feed.seen.clear();
    feed.part.next=next;feed.part.more.hidden=!next
   }else if(feed.head.length){
    const offset=feed.head.findIndex(row=>keys.has(row.key));
    if(offset<0)feed.part=segment(next);
    else{
     if(offset)feed.part.older.append(...feed.head.slice(0,offset).map(row=>row.node));
     for(const row of feed.head.slice(offset))feed.seen.delete(row.key)
    }
    feed.expanded=true
   }
   // Reconcile only the newest page. Keep all earlier pages and their cursor.
   feed.head=items.filter(x=>!feed.seen.has(x.key)).map(x=>{
    feed.seen.add(x.key);
    const old=previous.get(x.key),value=JSON.stringify(x);
    return old?.value===value?old:{key:x.key,value,node:bubble(x)}
   });
   feed.part.latest.replaceChildren(...feed.head.map(row=>row.node));
   if(scroll)log.scrollTop=log.scrollHeight
 }
 const activeDraft=()=>v===version&&tab===0&&mid===id&&data.role==='owner'&&!selected&&!composer.hidden&&!dialog.open;
 const drop=item=>{const i=files.indexOf(item);if(i>=0)files.splice(i,1)};
 function draw(){
  if(v!==version)return draft.redraw?.();
  if(selected)return list.replaceChildren();
  list.replaceChildren(...files.map(item=>{
   const b=button(()=> (item.path?item.name:msg('上传中 · {0}',item.name)())+'  ×',()=>{if(!item.sending){drop(item);draw()}},'minor');
   b.disabled=!!item.sending;
   const description=msg('移除 {0}',item.name);display(b,description,'title');display(b,description,'aria-label');
   if(item.thumb)b.prepend(item.thumb);
   return b
  }))
 }
 draft.redraw=draw;
 async function upload(batch){
  if(!activeDraft())return;
  // Keep completed attachments with their owner's draft. Switching to a
  // different chat must not start the rest of an in-flight batch there.
  const epoch=generation;
  const currentBatch=()=>activeDraft()&&epoch===generation&&!data.demo&&data.rows.some(r=>r.id===id);
  const queue=batch.map(f=>({f,item:{name:uploadName(f)}}));
  for(const {item}of queue)files.push(item);
  draw();
  try{
   for(const {f,item}of queue){
    if(!currentBatch())break;
    if(!files.includes(item))continue;
    try{
     if(!f.size)throw Error('文件为空');
     previewImage(f,item,()=>{if(files.includes(item))draw()});
     const r=await error(await fetch('/upload',{method:'POST',headers:{'X-Banzi':token,'X-Name':encodeURIComponent(item.name),'X-Member':id},body:f}));
     const result=await r.json();
     if(!currentBatch())break;
     if(!result.file)throw Error('未收到附件路径');
     item.path=result.file;draw()
    }catch(e){
     if(currentBatch()&&files.includes(item))toast(msg('{0} 上传失败 · {1}',item.name,errorLabel(e)));
     drop(item);draw()
    }
   }
  }finally{
   for(const {item}of queue)if(!item.path)drop(item);
   draw()
  }
 }
 file.onchange=safe(()=>{
  const batch=Array.from(file.files||[]);file.value='';
  if(batch.length)return upload(batch)
 });
 pasteToChat=safe(e=>{
  if(e.defaultPrevented||!activeDraft()||!e.clipboardData)return;
  const allowed=t=>!t||t===area||t===document.body||t===document.documentElement||t===document||
   (work.contains(t)&&!t.closest('input,textarea,select,button,a,dialog,[contenteditable],[role="textbox"]'));
  if(!allowed(e.target)||!allowed(document.activeElement))return;
  const clip=e.clipboardData,batch=clipboardFiles(clip);
  if(!batch.length){
   if(Array.from(clip.types||[]).includes('Files'))toast(msg('无法读取剪贴板文件，请使用＋添加'));
   return
  }
  e.preventDefault();
  if(data.demo)return toast(msg('演示模式不支持上传附件。'));
  const text=clip.getData?.('text/plain');
  area.focus({preventScroll:true});
  if(text){area.setRangeText(text,area.selectionStart,area.selectionEnd,'end');area.oninput()}
  return upload(batch)
 });
 async function post(){
  if(!activeDraft()||draft.sending||(!area.value.trim()&&!files.length))return;
  if(files.some(item=>!item.path)){toast(msg('附件还在上传'));return}
  const text=area.value,submitted=[...files],f=submitted.map(item=>item.path),signature=JSON.stringify([text,f]);
  if(draft.previous!==signature){draft.req=crypto.randomUUID();draft.previous=signature}
  draft.sending=true;area.value=draft.text='';
  for(const item of submitted)item.sending=true;
  draw();
  try{
   try{await api('post',{id:draft.req,mid:id,text,files:f})}
   catch(e){
    draft.text=text+(text&&draft.text?'\n':'')+draft.text;
    if(draft.area)draft.area.value=draft.text;
    throw e
   }
   draft.previous=null;
   for(const item of submitted)drop(item);
   draw();await update(true)
  }finally{
   draft.sending=false;
   for(const item of submitted)item.sending=false;
   draw()
  }
 }
 area.onkeydown=safe(async e=>{if(!e.isComposing&&e.key==='Enter'&&!e.shiftKey){e.preventDefault();await post()}});
 let add=button('＋',()=>file.click(),'add');display(add,msg('添加图片、视频或文件'),'title');display(add,msg('添加图片、视频或文件'),'aria-label');
 add.disabled=!!data.demo;
 const composer=box('composer',list,area,file,box('foot',add,el('small',msg(data.demo?'Shift + Enter 换行':'可粘贴或拖入图片和文件 · Shift + Enter 换行')),button(msg('发送  ↑'),post,'cta')));
 const fileDrop=e=>Array.from(e.dataTransfer?.types||[]).includes('Files');
 composer.ondragover=e=>{
  if(!fileDrop(e))return;
  e.preventDefault();
  const enabled=activeDraft()&&!data.demo;
  e.dataTransfer.dropEffect=enabled?'copy':'none';
  composer.classList.toggle('drag-active',enabled)
 };
 composer.ondragleave=e=>{if(!composer.contains(e.relatedTarget))composer.classList.toggle('drag-active',false)};
 composer.ondrop=safe(e=>{
  if(!fileDrop(e))return;
  e.preventDefault();composer.classList.toggle('drag-active',false);
  if(!activeDraft())return;
  if(data.demo)return toast(msg('演示模式不支持上传附件。'));
  return upload(clipboardFiles(e.dataTransfer))
 });
 const badge=el('span');
 function showProgress(){
  const a=!selected&&autonomyOf(m);
  badge.hidden=!a;
  badge.className=a?'chat-autonomy':'';
  display(badge,a?msg('自主推进 · {0}',autonomyLabel(a)):'');
  display(badge,a?nextWake(a):'','title')
 }
 function toggleComposer(){
  showProgress();
  composer.hidden=!!selected;reading.hidden=!selected;draw()
 }
 toggleComposer();
 const head=box('head chat-head',who(m,badge),selector);
 work.append(head,syncing,log,composer,reading);
 applyRoster=member=>{
  const changed=['name','role','kind','avatar','duty'].some(k=>member[k]!==m[k]);
  m=member;
  ownerChanged(m.ownerChatKey||'');
  if(!changed)return showProgress();
  head.replaceChildren(who(m,badge),selector);
  display(area,msg('给{0}发消息…',m.name),'placeholder');
  toggleComposer();menu();
  if(feed&&!feed.head.length)log.replaceChildren(welcome())
 };
 selector.append(el('small',msg('正在加载会话对象…')));
 resumeChat=()=>{update();users()};
 openFeed();
 function loop(){
  if(v!==version)return;
  update();
  setTimeout(loop,2800)
 }
 setTimeout(loop,2800);
 (async function menuLoop(){await users();if(v===version)setTimeout(menuLoop,15000)})()
}
function promptBox(title,field,run,ok=msg('确定')){
 let err=el('small');
 dialog.replaceChildren(el('h2',title),field,err,box('row',button(msg('取消'),()=>dialog.close()),button(ok,async e=>{
  e.currentTarget.disabled=true;let b=e.currentTarget;
  try{await run(field.value);dialog.close();await refresh()}catch(e){display(err,errorLabel(e))}finally{b.disabled=false}
 },'cta')));dialog.showModal()
}
function autonomyPanel(m,v){
 const panel=box('autonomy-panel'),status=el('span',null,'autonomy-status'),next=el('small',null,'autonomy-next');
 const {id,ownerChatKey}=m;
 let saving=false;
 const toggle=button('',async()=>{
  const a=autonomyOf(current());
  if(saving||v!==version||mid!==id||!a||current().ownerChatKey!==ownerChatKey)return;
  saving=toggle.disabled=true;
  try{
   const enabled=!a.enabled;
   const {autonomy}=await api('autonomy',{mid:id,enabled,ownerChatKey});
   const member=data.rows.find(row=>row.id===id);
   if(!autonomyOf(member)||member.ownerChatKey!==ownerChatKey)return;
   if(!autonomyOf({...member,autonomy})||autonomy.enabled!==enabled)throw Error('未能完成操作');
   // A members request started before this write must not undo its receipt.
   autonomyRevision++;
   member.autonomy=autonomy;
   if(mid===id&&v!==version)applyRoster?.(member,false)
  }finally{
   saving=false;
   if(v===version)paint(current())
  }
 },'minor autonomy-toggle');
 status.setAttribute('role','status');
 const info=box('autonomy-info',box('autonomy-heading',el('b',msg('自主推进')),status,next),
  el('small',msg('每天按目标复盘，在原对话制定计划并执行。暂停后不再自动唤醒，当前工作会继续。')));
 panel.append(info,toggle);
 function paint(member){
  const a=autonomyOf(member);
  panel.hidden=!a||member.ownerChatKey!==ownerChatKey;
  if(panel.hidden)return;
  display(status,autonomyLabel(a));
  const wake=nextWake(a);
  next.hidden=!wake;display(next,wake);
  display(toggle,a.enabled?msg('暂停推进'):msg('恢复推进'));
  toggle.disabled=saving
 }
 paint(m);
 return {panel,paint}
}
function roomPanel(m,v){
 const {id,ownerChatKey}=m,outer=box('room-panel'),body=box('room-body');
 const live=()=>version===v&&mid===id&&data.role==='owner'&&current()?.ownerChatKey===ownerChatKey;
 const labels={create:msg('创建群和修改群名'),invite:msg('邀请班友和牛马'),send:msg('主动发送群消息'),link:msg('跨会话关联群和任务')};
 const scopes={read:msg('群列表和信息'),members:msg('群成员'),create:msg('建群'),rename:msg('改群名'),invite:msg('邀请'),
  send:msg('发消息'),upload:msg('上传图片和文件'),mentions:msg('接收机器人提及')};
 const actions={...scopes,grants:msg('授权变更'),link:msg('关联群'),unlink:msg('取消群关联'),route:msg('指定回复群'),
  unroute:msg('取消指定回复群'),status:msg('查询操作'),task:msg('查询协作任务'),groups:msg('查询群列表'),
  links:msg('查询关联群'),info:msg('查询群信息'),members:msg('查询群成员')};
 const states={done:msg('已完成'),uncertain:msg('待核实'),failed:msg('未完成')};
 let busy=false;
 const open=button(msg('飞书群协作权限'),()=>load('room-settings'),'minor room-open');
 outer.append(open,body);
 async function load(action,options={}){
  if(busy||!live())return;
  busy=open.disabled=true;
  try{
   const p=await api(action,{mid:id,ownerChatKey,...options});
   if(!live())return;
   display(open,msg('刷新权限和记录'));
   body.replaceChildren(el('p',msg('仅作用于这位牛马自己的飞书应用。勾选并保存后对新任务生效，撤销立即生效。')));
   const toggles=box('room-options'),inputs={};
   for(const [k,label] of Object.entries(labels)){
    const row=el('label'),input=inputs[k]=el('input');
    input.type='checkbox';input.checked=p.enabled.includes(k);input.disabled=!p.bound;
    row.append(input,el('span',label));toggles.append(row)
   }
   const save=button(msg('保存群权限'),()=>load('room-grants',{revision:p.revision,
    enabled:Object.keys(inputs).filter(k=>inputs[k].checked)}),'cta');
   const check=button(msg('核对飞书授权'),()=>load('room-check'),'minor');
   save.disabled=check.disabled=!p.bound;
   body.append(toggles,box('row',save,check));
   if(!p.bound)body.append(el('small',msg('请先绑定飞书应用')));
   else if(!p.scopes)body.append(el('small',p.checked?msg('无法核对飞书授权'):msg('飞书授权尚未核对')));
   else {
    const grid=box('room-options');
    for(const [k,label] of Object.entries(scopes)){
     grid.append(box('room-scope',el('span',label),el('b',p.scopes[k]?msg('已授权'):msg('未查到'))))
    }
    body.append(el('small',new Date(p.checked*1000).toLocaleString()),grid)
   }
   const logs=box('room-log');
   body.append(el('b',msg('最近的操作记录')),logs);
   if(!p.logs.length)logs.append(el('small',msg('暂无群操作')));
   for(const item of p.logs){
    const line=box('room-event',el('small',new Date(item.at*1000).toLocaleString()),
     el('span',actions[item.action]||item.action),el('b',states[item.state]||item.state));
    if(item.enabled){
     if(!item.enabled.length)line.append(el('small',msg('关闭全部')));
     for(const k of item.enabled)line.append(el('small',labels[k]))
    }
    line.append(el('small',[item.id,item.chat,item.receipt].filter(Boolean).join(' · ')));logs.append(line)
   }
   if(action==='room-grants')toast(msg('群权限已保存'))
  }finally{busy=open.disabled=false}
 }
 return outer
}

function card(m,v){
 const id=m.id,wrap=box('panel'),ctl={},grid=box('config');
 let pic,alternate;
 const pick=button('',()=>chooseAvatar(dialog,ctl.kind.value,pic,a=>{
  if(ctl.kind.value!==m.kind)alternate=a.no;
  portrait(a.no)
 }),'profile-avatar');
 pick.setAttribute('aria-haspopup','dialog');
 display(pick,msg('选择头像'),'aria-label');
 function portrait(no){
  pic=no;
  const img=avatar(pic,'portrait'),active=data.avatars.find(a=>a.no===pic);
  if(active)display(img,avatarName(active),'title');
  pick.replaceChildren(img,el('small',msg('选择头像')))
 }
 portrait(m.avatar);
 const identity=box('row',pick,who(m));
 function field(k,n,x){x.value=m[k];ctl[k]=addField(grid,n,x,k==='duty'?'wide':'')}
 field('name','姓名',el('input'));field('role','岗位',el('input'));field('duty','职责',el('textarea'));
 field('model','模型',select(Object.keys(data.models).map(x=>[x,x.replace('gpt-','').replace('-astra',' Astra')])));
 field('effort','推理强度',el('select'));
 field('kind','选择类型',kindSelect());
 ctl.kind.className='profile-kind';
 ctl.kind.onchange=()=>{
  const kind=ctl.kind.value;
  // Keep legacy portraits intact on a round trip, even if the catalog changed.
  const no=kind===m.kind?m.avatar:preferredAvatar(kind,alternate,id)?.no;
  if(!no){ctl.kind.value=m.kind;return toast(msg('头像或类型不可用'))}
  portrait(no);identity.replaceChildren(pick,who({...m,kind}))
 };
 // A retired model or effort has no matching option. Keep the selection blank
 // until the owner chooses a replacement, including after reverting a model change.
 if(!Object.hasOwn(data.models,m.model))ctl.model.value='';
 const efforts=()=>{
  populateEfforts(ctl.model,ctl.effort,m.effort);
  if(!ctl.model.value||(ctl.model.value===m.model&&!data.models[m.model]?.includes(m.effort)))ctl.effort.value=''
 };
 efforts();ctl.model.onchange=efforts;
 const values=()=>({kind:ctl.kind.value,avatar:pic,name:ctl.name.value,role:ctl.role.value,duty:dutyText(ctl.duty),model:ctl.model.value,effort:ctl.effort.value});
 const initial=values();
 async function save(){
  const changes=Object.fromEntries(Object.entries(values()).filter(([k,value])=>value!==initial[k]&&value!==m[k]));
  if(changes.kind){
   if(!avatarChoices(changes.kind).some(a=>a.no===pic))return toast(msg('头像或类型不可用'));
   changes.avatar=pic
  }
  // The blank initial selection for a retired model and a new model's valid
  // default have the same HTML value. Send the default on an explicit switch.
  if(changes.model&&ctl.effort.value!==m.effort)changes.effort=ctl.effort.value;
  if(Object.keys(changes).length)await api('edit',{mid:id,...changes});
  await refresh();toast(msg('名片已保存'))
 }
 const chatButton=button(msg('开始对话'),()=>{tab=0;render()},data.demo?'cta':'minor');
 const cardActions=box('row',button(msg('保存修改'),save,'cta'));
 if(canRefer(m))cardActions.prepend(button(msg('内推给班友'),()=>refer(m),'minor'));
 if(data.role==='owner'&&!data.demo)cardActions.prepend(chatButton);
 const profile=box('block',box('row',identity,cardActions),grid);
 const progress=autonomyOf(m)?autonomyPanel(m,v):null;
 if(progress)profile.append(progress.panel);
 wrap.append(profile,box('block',el('h2',msg('工作环境')),el('p',m.cwd,'path'),el('small',statusLabel(m.permissions))));
 if(m.management?.length){
  const manage=box('block',el('h2',msg('副班长的内置能力')),el('p',msg('班长可以在对话里组建团队、调整分工、分配已安装的技能。')));
  for(const s of m.management)manage.append(box('row',el('span',s),el('small',msg('内置'))));
  wrap.append(manage)
 }
 const b=box('block',el('h2',msg('业务 Skill'))),skills=box('bound-skills');
 function linked(list,hints){
  skills.replaceChildren(...list.map(s=>{
   const unlink=()=>promptBox(msg('解绑 {0}',s),el('p',msg('保留本地源文件及其他成员的绑定。')),()=>api('unbind',{mid:id,skill:s}),msg('移除绑定'));
   return box('row',skillHint(el('span',s),hints?.[s]),button(msg('移除绑定'),unlink))
  }))
 }
 linked(m.business,m.businessHints);b.append(skills);
 const linkLocal=button(msg('绑定本地 Skill'),()=>{
  const choices=Object.entries(data.skills).filter(([p,s])=>!current().business.includes(s));
  if(!choices.length)return toast(msg('暂无可绑定的本地 Skill。'));
  const picker=select(choices);
  for(const opt of picker.children){
   skillHint(opt,data.skillHints?.[data.skills[opt.value]]);
   // An unlabelled option must not inherit the current selection's tooltip.
   if(!opt.title)opt.title=''
  }
  picker.onchange=()=>skillHint(picker,data.skillHints?.[data.skills[picker.value]]);
  picker.onchange();
  promptBox(msg('绑定本地 Skill'),picker,skill=>api('local',{mid:id,skill}),msg('绑定'))
 },'minor');
 const linkExternal=button(msg('绑定外部 Skill'),()=>{let f=el('input');display(f,msg('选择已下载并核验的 Skill，填写本机目录或 SKILL.md 路径'),'placeholder');promptBox(msg('安装并绑定外部 Skill'),f,skill=>api('external',{mid:id,skill}),msg('安装并绑定'))},'minor');
 linkExternal.disabled=!!data.demo;
 b.append(box('row',linkLocal,linkExternal));
 const conn=box('block',el('h2',data.demo?msg('飞书'):msg('飞书（可选）'))),status=el('p',statusLabel(m.feishu.state)),actions=box('pair-actions');
 const skillState=x=>JSON.stringify([x.business,x.businessHints]);
 let lastSkills=skillState(m);
 applyRoster=member=>{
  progress?.paint(member);
  if(lastSkills!==skillState(member)){
   linked(member.business,member.businessHints);lastSkills=skillState(member)
  }
  if(!data.demo&&JSON.stringify(m.feishu)!==JSON.stringify(member.feishu))show(member.feishu)
 };
 const sharing=el('p',msg('班友可在飞书私聊，或在群里 @ 这位牛马。每个群有独立对话，班长可查看记录。请确认应用的可见范围。'),'sharing-note');
 if(data.guests&&!data.demo&&data.role==='owner')conn.append(sharing);
 const warning=el('p',null,'form-error');
 warning.setAttribute('role','status');warning.hidden=true;
 const roomAccess=el('p',null,'room-access');
 roomAccess.setAttribute('role','status');roomAccess.hidden=true;
 conn.append(status,roomAccess,warning,actions);wrap.append(b,conn);
 work.append(wrap);
 if(data.demo){display(status,msg('模拟连接'));actions.append(chatButton);return}
 if(data.role!=='owner')return;
 if(m.ownerChatKey)wrap.append(roomPanel(m,v));
 const scan=el('dialog',null,'pair-dialog'),title=el('h2',msg('绑定飞书应用')),hint=el('p'),qr=el('img',null,'qr');
 const close=button(msg('关闭'),()=>scan.close(),'minor'),countdown=el('small',null,'qr-time'),avatarNotice=el('small',msg('未预设头像，飞书将使用默认头像。'),'qr-avatar');
 title.id='pair-title';scan.setAttribute('aria-labelledby',title.id);
 hint.setAttribute('role','status');
 display(qr,msg('{0}的飞书绑定二维码',m.name),'alt');qr.hidden=true;
 countdown.hidden=avatarNotice.hidden=true;
 scan.append(box('row',title,close),hint,countdown,qr,avatarNotice);wrap.append(scan);
 let step=0,timer,tick,busy=false;
 disposeView=()=>{clearTimeout(timer);clearTimeout(tick)};
 const live=n=>version===v&&mid===id&&n===step;
 const open=()=>{if(!scan.open)scan.showModal()};
 scan.onclose=()=>{if(version===v&&!scan.open)actions.querySelector('button:enabled')?.focus({preventScroll:true})};
 const inspect=button(msg('查看二维码'),()=>{readClock(m.feishu);open()},'minor'),start=button(msg('绑定飞书应用'),()=>act('bind'),'minor');
 const cancel=button(msg('取消'),()=>act('cancel'));
 function clearQr(){
  clearTimeout(tick);qr.hidden=countdown.hidden=avatarNotice.hidden=true;
  qr.removeAttribute('src')
 }
 function readClock(x){
  clearTimeout(tick);
  if(version!==v||m.feishu!==x)return;
  const seconds=Math.ceil((x.qrExpiresAt-Date.now())/1000);
  if(x.qrExpired||seconds<=0){
   clearQr();inspect.disabled=true;
   const expired=msg('二维码已过期，正在核验扫码结果');
   display(hint,expired);display(status,expired);
   return
  }
  if(!x.qr||qr.hidden||!Number.isFinite(seconds))return;
  countdown.hidden=false;display(countdown,msg('剩余 {0} 秒',seconds));
  tick=setTimeout(()=>readClock(x),1000)
 }
 function schedule(n,ms){
  clearTimeout(timer);timer=setTimeout(()=>poll(n),ms)
 }
 function unavailable(){
  step++;clearQr();scan.close();scan.remove();
  data.role=null;showActor();chatButton.disabled=true;
  for(const row of data.rows)row.feishu={state:'无法继续查看绑定状态，请刷新页面'};
  conn.replaceChildren(el('p',statusLabel(m.feishu.state)))
 }
 async function poll(n){
  if(!live(n))return;
  let result;
  try{result=await api('members')}catch(e){
   if(!live(n))return;
   if(e.status===403)return unavailable();
   clearQr();
   display(status,msg('暂时无法获取绑定状态，正在重试…'));display(hint,msg('暂时无法获取绑定状态，正在重试…'));
   schedule(n,2200);return
  }
  if(!live(n))return;
  const member=result.rows.find(r=>r.id===id);
  if(result.role!=='owner'||!member)return unavailable();
  show(member.feishu)
 }
 async function act(action){
  if(busy||version!==v)return;
  busy=true;clearTimeout(timer);clearQr();const n=++step;
  start.disabled=cancel.disabled=true;
  if(action==='bind'){
   display(hint,msg('正在获取{0}的二维码…',m.name));open()
  }
  try{await api(action,{mid:id})}
  catch(e){if(live(n))toast(errorLabel(e))}
  if(live(n))await poll(n)
 }
 function show(x){
  const samePending=x.pending&&x.pending===m.feishu.pending;
  current().feishu=m.feishu=x;busy=false;start.disabled=cancel.disabled=inspect.disabled=false;
  const waiting=x.waiting&&!x.pending&&!x.bound;
  display(status,!x.bound&&!x.waiting&&!x.pending&&x.state==='未绑定'
   ?msg('网页可直接使用。需要在飞书收发消息时，再绑定应用。'):statusLabel(x.state));
  warning.textContent=typeof x.mediaWarning==='string'?x.mediaWarning.trim():'';
  warning.hidden=!warning.textContent;
  const grants={
   requested:msg('扫码绑定时将申请建群和邀请成员权限。'),
   checking:msg('正在核验建群和邀请成员权限…'),
   ready:msg('建群和邀请成员权限已生效。'),
   pending:msg('飞书应用版本待审核。请联系管理员审核，班子会自动复核。'),
   unknown:msg('暂时未能核实建群权限，班子会自动重试。'),
   noCreate:msg('建群权限未生效，请检查飞书应用的权限和发布状态。'),
   noInvite:msg('邀请成员权限未生效，请检查飞书应用的权限和发布状态。'),
   missing:msg('建群和邀请成员权限未生效，请检查飞书应用的权限和发布状态。')
  };
  roomAccess.hidden=!Object.hasOwn(grants,x.roomAccess);
  display(roomAccess,roomAccess.hidden?'':grants[x.roomAccess]);
  sharing.hidden=!!x.bound;
  if(waiting){
   display(hint,x.qr?msg('请用飞书扫码绑定「{0}」',m.name):msg('正在获取{0}的二维码…',m.name));
   if(!x.qr||x.qrExpired||x.qrExpiresAt<=Date.now())clearQr();
   else{
    if(qr.getAttribute('src')!==x.qr)qr.src=x.qr;
    qr.hidden=false;avatarNotice.hidden=x.avatarPreset!==false
   }
   readClock(x);
   if(x.verifying){inspect.disabled=true;display(hint,statusLabel(x.state))}
   if(inspect.parentNode!==actions)actions.replaceChildren(inspect,cancel)
  }else{
   const wasOpen=scan.open;
   scan.close();clearQr();
   if(wasOpen)toast(statusLabel(x.state));
   if(samePending&&cancel.isConnected){schedule(step,2200);return}
   if(x.bound)actions.replaceChildren(button(msg('解绑'),()=>promptBox(msg('解绑飞书应用'),el('p',msg('只断开连接，应用和班长身份都会保留。')),()=>api('disconnect',{mid:id}),msg('解绑'))));
   else if(x.pending)actions.replaceChildren(button(msg('确认新增班长身份'),()=>promptBox(msg('核对本次扫码'),el('p',msg('仅当本次扫码使用的是你本人的另一个飞书身份时确认。确认后将共用班长原对话，该身份原有的班友任务将暂停。')),()=>api('confirm',{mid:id,token:x.pending}),msg('确认身份')),'cta'),cancel);
   else actions.replaceChildren(start)
  }
  // A successful scan returns before the Feishu socket has connected.
  if(x.waiting||x.pending||(x.bound&&(x.state==='连接中'||x.roomAccess==='checking')))schedule(step,waiting&&!x.qr?650:2200)
 }
 show(m.feishu)
}
function activity(v){
 const states={
  running:msg('工作中'),delivering:msg('交付中'),checking:msg('核实中'),queued:msg('排队'),
  failed:msg('未完成'),stopped:msg('已停止'),done:msg('空闲'),idle:msg('空闲')
 };
 const sources={feishu:msg('飞书任务'),web:msg('网页任务'),help:msg('协作任务'),codex:msg('Codex 任务'),other:msg('任务')};
 const order=Object.keys(states);
 const rank=x=>order.indexOf(x.state);
 const hint=msg('仅显示班子收到的任务，时间从收到消息算起。每 10 秒刷新一次。');
 const note=el('small',msg('正在加载…'),'activity-note'),list=box('activity-list');
 note.setAttribute('role','status');
 const head=box('activity-head',...['成员','当前状态','最近进度'].map(k=>el('span',msg(k))));
 work.append(box('panel activity-panel',note,head,list));
 let request,timer,deadline,signature,now;
 const clocks=[];
 function elapsed(at){
  const minutes=Math.max(0,Math.floor((now-at)/60));
  if(!minutes)return msg('不足 1 分钟')();
  return minutes<60?msg('已过 {0} 分钟',minutes)():msg('已过 {0} 小时 {1} 分钟',Math.floor(minutes/60),minutes%60)()
 }
 function row(m,{state,source,at,thread,phase,progressAt,retries,mediaBytes,summary}){
  const linked=typeof thread==='string'&&/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(thread);
  const line=el(linked?'a':'div',null,'activity-row');
  const name=el('b',m.name);
  name.append(el('small',m.role));
  const progress=box('activity-progress');
  const dated=Number.isFinite(at)&&at>0;
  if(dated){
   const date=new Date(at*1000);
   const time=el('time',()=>date.toLocaleString(language==='en'?'en-US':'zh-CN',{
    month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'
   }));
   time.dateTime=date.toISOString();progress.append(time)
  }
  const label=Object.hasOwn(sources,source)?sources[source]:sources.other;
  progress.append(el('span',state==='idle'?msg('暂无任务记录'):state==='done'?msg('{0}已完成',label):label));
  if(dated&&state==='running'){
   const clock=el('span',()=>elapsed(at),'activity-clock');
   progress.append(clock);clocks.push(clock)
  }
  const waiting=phase==='waiting'||phase==='retrying';
  const status=phase==='waiting'?msg('等待连接或响应'):phase==='retrying'?msg('正在重试'):states[state];
  if(Number.isInteger(retries)&&retries>0)progress.append(el('span',msg('已重试 {0} 次',retries)));
  if(Number.isFinite(progressAt)&&progressAt>0){
   const last=new Date(progressAt*1000);
   progress.append(el('span',()=>msg('最近进展 {0}',last.toLocaleTimeString(language==='en'?'en-US':'zh-CN',{hourCycle:'h23'}))()))
  }
  if(Number.isFinite(mediaBytes)&&mediaBytes>0)progress.append(el('span',msg('历史媒体约 {0} MiB',(mediaBytes/1048576).toFixed(1))));
  if(summary)progress.append(el('span',msg('已用摘要和文件引用接续')));
  line.append(box('activity-member',avatar(m.avatar),name),el('span',status,'activity-state '+(waiting?'checking':state)),progress);
  if(linked){
   line.href='codex://threads/'+thread;
   line.append(el('span',msg('打开 Codex'),'activity-open'))
  }else line.setAttribute('aria-disabled','true');
  return line
 }
 function show(snapshot){
  now=snapshot.now;
  const key=JSON.stringify(snapshot.rows);
  if(key===signature){clocks.forEach(refreshLabels);return}
  clocks.length=0;
  const tasks=snapshot.rows.flatMap(m=>(m.items.length?m.items:[{state:'idle'}]).map(item=>({m,item})));
  const rows=tasks.sort((a,b)=>rank(a.item)-rank(b.item)).map(({m,item})=>row(m,item));
  if(!rows.length)rows.push(el('p',msg('暂无成员'),'empty'));
  list.replaceChildren(...rows);
  signature=key
 }
 function stop(){
  clearTimeout(timer);clearTimeout(deadline);
  request?.abort();request=timer=null
 }
 async function poll(){
  if(v!==version||document.hidden||request)return;
  const controller=request=new AbortController();
  const live=()=>v===version&&controller===request&&!document.hidden;
  deadline=setTimeout(()=>controller.abort(),15000);
  try{
   const snapshot=await api('activity',{},controller.signal);
   if(!live())return;
   show(snapshot);
   if(note.textContent!==hint())display(note,hint)
  }catch(e){
   if(!live())return;
   if(e.status===401||e.status===403){
    list.replaceChildren();signature=undefined;clocks.length=0;display(note,errorLabel(e));stop();return
   }
   display(note,msg('动态更新失败，10 秒后重试。'))
  }finally{
   if(controller===request){
    clearTimeout(deadline);request=null;
    if(v===version&&!document.hidden)timer=setTimeout(()=>{timer=null;poll()},10000)
   }
  }
 }
 disposeView=stop;
 activityVisibility=()=>{if(document.hidden)stop();else if(!timer)poll()};
 poll()
}
function summary(v){
 let day=el('input');day.type='date';display(day,msg('日期'),'aria-label');
 const member=select([['',msg('全部成员')],...data.rows.map(m=>[m.id,m.name])]),kind=select([['',msg('全部类型')],['任务',msg('任务')],['复盘',msg('复盘')]]);
 const owner=data.role==='owner',user=select([['',msg('所有人')]]);
 display(user,msg('委托人'),'aria-label');
 display(member,msg('成员'),'aria-label');display(kind,msg('类型'),'aria-label');
 const pageSize=40,rows=box('entries'),count=el('span');
 let page=1,pages=1,seq=0,pending=false,lastQuery='',lastUsers='';
 const previous=button(msg('上一页'),()=>query(page-1),'minor');
 const next=button(msg('下一页'),()=>query(page+1),'minor');
 const pager=box('summary-pages',count,previous,next);
 count.setAttribute('role','status');
 rows.tabIndex=0;rows.setAttribute('role','region');display(rows,msg('工作摘要，按记录时间倒序'),'aria-label');
 function timestamp(x){
  const label=x.recordedAt||x.date,dt=el('time',label),stamp=el('small',null,'summary-stamp');
  dt.dateTime=label.replace(' ','T');
  display(dt,msg(x.recordedAt?'记录时间':'这条记录只保留了日期'),'title');
  stamp.append(dt);
  if(x.range||label.slice(0,10)!==x.date)stamp.append(el('span',x.range||msg('归属日期 {0}',x.date),'summary-period'));
  return stamp
 }
 async function query(target,background=false){
  if(version!==v||background&&pending)return;
  const n=++seq;
  const chosen=user.value,filters={mid:member.value,kind:kind.value,day:day.value,user:chosen};
  pending=true;
  if(!background){
   previous.disabled=next.disabled=true;
   rows.setAttribute('aria-busy','true')
  }
  try{
   const result=await api('summary',{...filters,page:target,pageSize});
   if(version===v&&n===seq)show(result,filters,target,background)
  }catch(e){
   if(version!==v||n!==seq)return;
   if(!lastQuery)display(count,errorLabel(e));
   else if(!background)throw e
  }finally{
   if(version===v&&n===seq){
    pending=false;
    previous.disabled=page<=1;next.disabled=page>=pages;
    rows.removeAttribute('aria-busy')
   }
  }
 }
 function show(result,filters,target,background){
  const {users}=result,chosen=filters.user;
  // Legacy services return all filtered entries already sorted newest first.
  const paged=Number.isSafeInteger(result.total)&&Number.isSafeInteger(result.page);
  const total=paged?result.total:result.items.length;
  const size=paged&&result.pageSize>0?result.pageSize:pageSize;
  pages=Math.max(1,Math.ceil(total/size));
  const current=Math.max(1,Math.min(paged?result.page:target,pages));
  const items=paged?result.items:result.items.slice((current-1)*size,current*size);
  const identities=new Map((users||[]).map(p=>[p.key,p]));
  const labelFor=(p,name)=>p?.group?userLabel(name,true):p?.custom?name:userLabel(name);
  if(owner&&users&&lastUsers!==JSON.stringify(users)){
   lastUsers=JSON.stringify(users);
   user.replaceChildren(option('',msg('所有人')),...users.map(p=>option(p.key,labelFor(p,p.name))));
   user.value=chosen;
  }
  const signature=JSON.stringify([filters,current,total,items,lastUsers,data.rows.map(m=>[m.id,m.name])]);
  if(background&&signature===lastQuery)return;
  lastQuery=signature;
  const scroll=background&&page===current?rows.scrollTop:0;
  page=current;
  display(count,msg('共 {0} 条 · 第 {1} / {2} 页',total,page,pages));
  rows.replaceChildren();
  if(!items.length)rows.append(el('p',msg(chosen?'当前筛选条件下，这位委托人没有工作摘要。':'这个范围内还没有摘要。'),'empty'));
  for(const x of items){
   const row=box('entry',timestamp(x),el('b',data.rows.find(p=>p.id===x.member)?.name||msg('已离开')));
   if(owner)row.append(el('span',x.userName?labelFor(identities.get(x.user),x.userName):msg('姓名未同步'),'summary-user'));
   row.append(el('span',msg(x.kind),'tag '+(x.kind==='复盘'?'review':'')),el('span',x.text,x.hidden?'summary-hidden':'summary-content'));
   rows.append(row)
  }
  rows.scrollTop=scroll
 }
 function reset(){
  page=pages=1;lastQuery='';
  rows.replaceChildren();
  display(count,msg('正在加载…'));
  return query(1)
 }
 const filter=box('filter',day,member);
 if(owner)filter.append(user);
 filter.append(kind);
 const head=box('summary-head',...['记录时间 ↓','牛马',...(owner?['委托人']:[]),'类型','工作摘要'] .map(x=>el('span',msg(x))));
 applyRoster=(_,changed)=>{
  if(changed){
   const chosen=member.value;
   member.replaceChildren(option('',msg('全部成员')),...data.rows.map(m=>option(m.id,m.name)));
   member.value=data.rows.some(m=>m.id===chosen)?chosen:'';
   if(chosen!==member.value){reset().catch(()=>{});return}
  }
  // Feishu display names may arrive after the first response.
  query(page,true).catch(()=>{})
 };
 day.onchange=member.onchange=user.onchange=kind.onchange=safe(reset);
 work.append(box('panel summary-panel'+(owner?' with-users':''),filter,head,rows,pager));safe(reset)()
}
login();
