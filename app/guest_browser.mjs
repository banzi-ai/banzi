// Fixed, non-programmable adapter. The desktop's private tabs are never used.
import {createHash} from 'node:crypto';
import {resolveSpace} from './ego.mjs';

const digest = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');
const problem = message => ({unavailable:true,message});
const standby='about:blank#banzi-web';
const blocked = /(?:\b(?:sign[- ]?(?:in|out|up)|log[- ]?(?:in|out)|logout|oauth|admin|settings|profile|passport|account[-_]?settings|password|security|credential|cookie|csrf|secret|token|apikey|api|__proxy__|third-party|webhook|callback|redirect|billing|wallet|checkout|payment|chat|message|inbox|delete|remove|publish|post|save|sync|execute|install|download|export|upload|send|follow|subscribe)\b|登录|登出|退出|注册|验证码|密码|授权|扫码|密钥|支付|结算|充值|转账|个人信息|个人中心|隐私|私信|通知|通讯录|切换账号|账号管理|账户管理|权限管理|设置|分享|邀请|绑定|发送|发布|投稿|提交|同意|确认|保存|删除|编辑|修改|新增|添加|创建|新建|上传|下载|导出|收藏|点赞|关注|评论|同步|刷新数据|采集|一键|批量|执行|启动|停止|暂停|启用|禁用|购买|下单|生成|重试|重置|清空|撤回)/i;
const queryAction = /查[看询找]|搜索|筛选|分组|账户|账号|数据|统计|详情|分析|看板|报表|日报|趋势|明细|范围|项目|排行|主页|内容|作品|素材|创作中心|概览|复盘|昨日|昨天|今天|最近|全部|时间|日期|月份|展开|更多|下一页|上一页|跳转|分页|^(?:\d+|[<>‹›»«]|search|next|previous|details|filter|analytics)$/i;

export function landing(raw, rules={}) {
  const origin=new URL(raw).origin, path=rules[origin]?.landing;
  return path && raw===origin+'/' ? origin+path : raw;
}

// Only the service constructs this subset, from the member's active skills.
// A generic search/documentation site never inherits an editor's capabilities.
function assigned(raw,business=[]) {
  const origin=new URL(raw).origin;
  return business.some(s=>new URL(s).origin===origin);
}
const privateAction=/(?:\b(?:sign[- ]?(?:in|out|up)|log[- ]?(?:in|out)|logout|oauth|admin|settings|passport|account[-_]?settings|password|security|credential|cookie|csrf|secret|token|apikey|api|__proxy__|third-party|webhook|callback|redirect|billing|wallet|checkout|payment|inbox)\b|登录|登出|退出|注册|验证码|密码|密钥|支付|结算|充值|钱包|个人信息|个人中心|隐私|私信|通讯录|切换账号|账号管理|账户管理|权限管理|账号设置|账户设置|授权管理|解绑|注销|修改手机号|清空数据)/i;
// The service checks DNS before every call. The temporary grant is for
// exactly one origin. Never apply a business site's rules or publicPath to it.
function publicPage(raw,u,origin,business,rules) {
  if(origin!==u.origin || u.port || assigned(raw,business) || Object.hasOwn(rules,origin) ||
     raw.match(/^https:\/\/[^/?#]*/)?.[0].toLowerCase()!==origin ||
     !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(u.hostname) ||
     /\.(?:localhost|local|internal|lan|home|arpa)$/.test(u.hostname)) return false;
  const route=decodeURIComponent(u.pathname+u.hash).normalize('NFKC').replaceAll('_','-');
  const unsafe=/(?:[\x00-\x1f\x7f\\]|\/\/|[a-z][\w+.-]*:|(?:bearer|basic)\s+\S+|(?:password|secret|credential|cookie|token|api[-_]?key|signature|session|auth)\s*=)/i;
  const file=/\.(?:exe|msi|dmg|pkg|deb|rpm|apk|iso|cmd|ps1|bat|sh|jar|zip|tar|gz|rar|7z|pdf|docx?|xlsx?|pptx?|csv|mp[34]|mov|avi)(?:$|[#;/])/i;
  const action=/\b(?:auth|sso|session|reset|unsubscribe|deactivate|edit|update|create|add|destroy|purchase|submit|action|run|invoke)\b/i;
  // A public article or a creator's profile can contain the same words as
  // controls on an editor. Match action paths separately from article IDs.
  const path=route.replace(/^\/(?:post|user\/profile)\/(?=[\da-f]{5,}(?:[/?#]|$))/i,'/');
  if(unsafe.test(route) || file.test(route) || action.test(path) || blocked.test(path)) return false;
  const fragment=u.hash.slice(1).split('?').at(-1);
  const params=fragment.includes('=') ? [...u.searchParams,...new URLSearchParams(fragment)] : u.searchParams;
  for(const [k,v] of params) {
    const key=k.normalize('NFKC').replace(/[_.-]/g,'');
    if(!/^[\p{L}\p{N}]{1,64}$/u.test(key) ||
       /token|secret|passwd|password|session|credential|csrf|auth(?!or(?:id)?$)|cookie|apikey|signature|redirect|callback|returnto|download|^(?:url|next|target|key|sig|sid|code|jwt|cmd|method|do|op)$/i.test(key) ||
       blocked.test(key) || action.test(key) || unsafe.test(v.normalize('NFKC')) ||
       file.test(v) || (!/^(?:q|query|keyword|search|wd)$/i.test(key) &&
          (blocked.test(v) || action.test(v)))) return false;
  }
  return true;
}

export function permitted(raw, sites, business=[], rules={}, browseOrigin=null) {
  try {
    if (typeof raw !== 'string' || raw.length>2048 || /[\x00-\x20\\]|%(?:25|2f|5c|0a|0d)/i.test(raw)) return false;
    const u = new URL(raw);
    if (u.protocol !== 'https:' || u.username || u.password || !sites.some(s=>new URL(s).origin===u.origin)) return false;
    if (browseOrigin!==null) return publicPage(raw,u,browseOrigin,business,rules);
    const edit=assigned(raw,business), rule=rules[u.origin];
    if (edit && !rule) return false;
    if (rule?.reportPaths) {
      const keys=rule.reportPaths[u.pathname];
      if(edit || !Array.isArray(keys) || u.hash || u.port || u.searchParams.size>keys.length) return false;
      for(const [k,v] of u.searchParams)
        if(!keys.includes(k) || u.searchParams.getAll(k).length!==1 || !/^[0-9]{1,24}$/.test(v)) return false;
    }
    if (!edit && u.hostname==='open.feishu.cn' && !u.pathname.startsWith('/document/')) return false;
    if (!edit && rule?.readPath && !new RegExp(rule.readPath).test(u.pathname)) return false;
    const route=decodeURIComponent(u.pathname+u.hash);
    const readException=!edit && rule?.publicPath && new RegExp(rule.publicPath,'i').test(route);
    if ((!readException && (edit?privateAction:blocked).test(route.replaceAll('_','-'))) ||
        /\.(?:zip|exe|msi|dmg|ps1|bat|pdf|docx?|xlsx?|csv|mp4)$/i.test(route)) return false;
    for (const [k,v] of u.searchParams) {
      if ((edit?(!/^[\w.-]{1,64}$/.test(k) || /redirect|callback|token|password|secret|cookie|api_key|^url$/i.test(k)):!rule?.reportPaths && !/^(?:q|query|wd|w|keyword|search|page|p|pageSize|limit|offset|date|start|end|start_date|end_date|id|project_id|tab|type|lang|sort|from|source|spm_id_from|form|qs|cvid|first|sid|ref|utm_\w+)$/i.test(k))
          || /(?:[a-z]+:|\/\/|[\x00-\x1f\\])/i.test(v)) return false;
    }
    return true;
  } catch {return false;}
}

function redact(value) {
  return value.replace(/https?:\/\/[^\s"'<>]+/gi,'[链接]')
    .replace(/(?:Bearer\s+\S+|[\w.-]+@[\w.-]+\.\w+|(?:\+86[- ]?)?1[3-9]\d{9}\b|[A-Za-z0-9_=-]{32,})/gi,'[已隐藏]')
    .replace(/(?:密码|验证码|密钥|access.token|secret|cookie)\s*[:：=]\s*\S+/gi,'[已隐藏]');
}

// View-only extraction. No credentials, hidden controls, HTML, hrefs or input values
// are sent back. A ref only resolves to the same control on the same document.
function inspect({offset,origins,expected,stamp}) {
  // Validate the document again inside the read. The tab may have navigated
  // between the preceding page.url() call and this evaluation.
  if(expected && (location.href!==expected || window!==window.top ||
     (stamp!=null && performance.timeOrigin!==stamp) || document.querySelector('input[type=password]'))) return null;
  const out=[];
  const edit=origins.includes(location.origin);
  const selector='a[href],button,input,[role="link"],[role="button"],[role="menuitem"],[role="tab"],[role="option"],[role="combobox"],.el-menu-item,.el-sub-menu__title,.el-select__wrapper,.el-select-dropdown__item,.ant-menu-item,.ant-menu-submenu-title,.ant-select-selector,.ant-select-item-option'+
    (edit?',textarea,select,label,[contenteditable="true"],[role="switch"],[role="radio"],[role="checkbox"],[role="gridcell"],[tabindex],td,li,div,span,i,svg':'');
  for(const el of document.querySelectorAll(expected?'a[href]':selector)){
    if (out.length>=500) break;
    const file=edit && el.matches('input[type=file]');
    if (el.matches(':disabled,[aria-disabled=true]') || el.closest('[inert]') ||
        (!file && (!el.getClientRects().length || el.closest('[hidden],[aria-hidden=true]') || getComputedStyle(el).visibility==='hidden'))) continue;
    const input=el.tagName==='INPUT';
    const field=edit ? (el.matches('textarea,[contenteditable=true]') || (input &&
        ['text','search','url','date','time','number','datetime-local'].includes(el.type))) && !el.readOnly : input;
    if (el.matches('input[type=password],input[type=hidden],[autocomplete*=password],[autocomplete=one-time-code]') ||
        el.closest('form')?.querySelector('input[type=password]') || el.parentElement?.closest('[contenteditable=true]')) continue;
    if(edit && el.matches('div,span,i,svg,li') && !el.matches('[role],[tabindex],[contenteditable=true]') &&
       (getComputedStyle(el).cursor!=='pointer'||el.closest('button,a[href],label,[role=button]') || el.parentElement?.closest('[role=option],td'))) continue;
    const pick=edit && el.tagName==='SELECT';
    const label=file ? '上传文件 '+(el.accept||'') : ((field || input || pick ? el.getAttribute('placeholder') : el.innerText) ||
        el.getAttribute('aria-label') || el.getAttribute('data-placeholder') || el.getAttribute('title') ||
        (edit && (el.labels?.[0]?.innerText || el.getAttribute('name') || (el.isContentEditable?'正文':el.getAttribute('class')||el.type))) || '');
    const name=label.replace(/\s+/g,' ').trim();
    if (!name || name.length>160 || el.hasAttribute('download')) continue;
    if (!edit && field && (!['search','text'].includes(el.type) || !/搜索|筛选|查询|查找|筛查|search|filter/i.test(name) || el.readOnly)) continue;
    if (!edit && el.closest('form') && !field && !/搜索|查询|查找|search/i.test(name)) continue;
    const path=[];
    for(let n=el;n && n!==document.documentElement;n=n.parentElement){
      path.unshift(n.tagName.toLowerCase()+':nth-child('+(Array.prototype.indexOf.call(n.parentNode.children,n)+1)+')');
    }
    const link=el.closest('a[href]');
    const action=file?'upload':pick?'select':field?'fill':'click';
    const selected=!!el.checked||el.getAttribute('aria-checked')==='true'||el.getAttribute('aria-selected')==='true';
    const detail=pick?[...el.options].map(o=>o.label).slice(0,40).join(' / '):
      edit && input && (['date','time','datetime-local'].includes(el.type)||/时间|日期|标题/.test(name)) ? el.value.slice(0,90) : '';
    out.push({name,field,action,selected,detail,href:link?.href||'',css:'html>'+path.join('>'),
      nav:el.matches('[role=tab],[role=option],[role=menuitem],[role=combobox],.el-menu-item,.el-select-dropdown__item,.ant-menu-item,.ant-select-item-option')});
  }
  const text=(document.body?.innerText||'').trim();
  return {url:location.href,stamp:performance.timeOrigin,text:text.slice(offset,offset+10000),
          more:text.length>offset+10000,controls:out};
}

export function controls(view, sites, business=[],rules={}) {
  // Even a button labelled "Details" can submit a change without navigation.
  if (rules[new URL(view.url).origin]?.reportPaths) return [];
  const edit=assigned(view.url,business);
  return view.controls.filter(c=>!(edit?privateAction:blocked).test(c.name) && (c.href ? permitted(c.href,sites,business,rules)
      : edit || c.field || queryAction.test(c.name)));
}

// Display only complete, non-conflicting days from the pinned chart's
// numeric columns. No raw response fields or resource URLs leave the helper.
export function dailyRows(result, chart) {
  if(!chart || result?.[chart.ok]!==true) return [];
  function series(list) {
    const values=new Map();
    if (!Array.isArray(list)) return values;
    for(const row of list){
      const date=row?.[chart.timestamp], value=row?.[chart.value];
      if(!chart.required.every(k=>row?.[k]) || !Number.isSafeInteger(date) ||
         !Number.isSafeInteger(value) || value<0) continue;
      const ms=date<1e11?date*1000:date;
      if(ms<946684800000 || ms>Date.now()) continue;
      const day=new Date(ms+chart.offset*60000).toISOString().slice(0,10);
      values.set(day,values.has(day)?null:value);
    }
    return values;
  }
  const days=new Map();
  for(const period of chart.groups){
    const data=result[chart.data]?.[period];
    const columns=chart.columns.map(k=>series(data?.[k]));
    for (const day of columns[0].keys()) {
      const values=columns.map(column=>column.get(day));
      if(values.some(v=>v==null)) continue;
      const row=[day,...chart.metrics.map(([label,i,j])=>
        label+' '+(j===undefined?values[i]:values[i]-values[j]))].join(' ');
      days.set(day,days.has(day)&&days.get(day)!==row ? null : row);
    }
  }
  return [...days.values()].filter(Boolean).sort().slice(-chart.limit);
}

async function navigate(page,url,chart) {
  const origin=new URL(url).origin;
  if(!chart || url!==origin+chart.page) {await page.goto(url); return [];}
  await page.cdp('Network.enable');
  try {
    await page.goto(url);
    if((await page.url()).split('?')[0]!==url) return [];
    // The header may display cached numbers before the daily chart has loaded.
    await page.waitForFunction(path=>performance.getEntriesByType('resource')
      .some(r=>r.name.split('?')[0]===path && r.responseEnd>0),origin+chart.resource,{timeout:8500}).catch(()=>false);
    const frame=(await page.cdp('Page.getFrameTree')).frameTree.frame;
    return await chartRows(page,frame,origin,chart);
  } finally {await page.cdp('Network.disable').catch(()=>{});}
}

export async function chartRows(page,frame,origin,chart) {
  if(!chart || !frame?.id || !frame.loaderId || frame.url?.split('?')[0]!==origin+chart.page) return [];
  for(const e of (await page.events()).reverse()){
    const r=e.params;
    if(e.method!=='Network.responseReceived' || r?.frameId!==frame.id || r.loaderId!==frame.loaderId ||
       r.response?.status!==200 || r.response.url.split('?')[0]!==origin+chart.resource) continue;
    try {
      const body=await page.cdp('Network.getResponseBody',{requestId:r.requestId});
      const data=JSON.parse(body.base64Encoded ? Buffer.from(body.body,'base64').toString('utf8') : body.body);
      return dailyRows(data,chart);
    } catch {return [];}
  }
  return [];
}

// Read visible option labels (never values, HTML, jump URLs or tokens)
// from a single, exact embedded report, nested under the assigned parent.
async function embeddedReport(page,parent,frame) {
  if(!frame || new URL(await page.url()).origin!==parent) return null;
  const present=await page.evaluate(url=>[...document.querySelectorAll('iframe')].filter(f=>{
    if (!f.src || !f.getClientRects().length) return false;
    const u=new URL(f.src);
    return !u.username && !u.password && u.origin+u.pathname===url;
  }).length===1,frame.url);
  if(!present) return null;
  const tree=await page.cdp('Page.getFrameTree');
  const frames=tree.frameTree.childFrames?.filter(f=>{
    if (!f.frame.url?.startsWith('https://')) return false;
    const u=new URL(f.frame.url);
    return !u.username && !u.password && u.origin+u.pathname===frame.url;
  })||[];
  if(frames.length!==1) return null;
  const ctx=await page.cdp('Page.createIsolatedWorld',{frameId:frames[0].frame.id,worldName:'banziFilterRead'});
  const readFilters=({url,fields})=>{
    if(location.origin+location.pathname!==url || document.querySelector('input[type=password]')) return null;
    const controls=[];
    for(const [field,title] of fields){
      const el=document.querySelector('select[name="'+field+'"]');
      if (!el || el.disabled || !el.getClientRects().length) continue;
      for(const option of el.options){
        if (option.disabled || !option.label.trim() || controls.length>=600) continue;
        controls.push({name:title+' · '+option.label.trim().slice(0,95),filter:title,
                       index:option.index,field:false,selected:option.selected});
      }
    }
    return {text:(document.body?.innerText||'').slice(0,850000),controls};
  };
  const result=await page.cdp('Runtime.callFunctionOn',{executionContextId:ctx.executionContextId,
    functionDeclaration:readFilters.toString(),arguments:[{value:{url:frame.url,fields:frame.fields}}],returnByValue:true});
  return result.result?.value||null;
}

async function selectFilter(page,item,frame){
  if(!frame || !frame.fields.some(([,label])=>label===item.filter)) return false;
  const tree=await page.snapshot({scope:'full_page'});
  const frames=tree.split('\n').filter(l=>{
    if(!l.trim().startsWith('iframe ')) return false;
    const url=l.match(/\burl=(https:\/\/[^\s?#,\]]+)/)?.[1];
    return url===frame.url;
  });
  const root=frames.length===1 && frames[0].match(/\bref=(\d+)/)?.[1];
  if(!root) return false;
  const sub=await page.snapshot({scope:'subtree',root:'@'+root});
  const select=sub.split('\n').find(l=>l.trim().startsWith('combobox "'+item.filter+'" [ref='));
  const ref=select?.match(/\bref=(\d+)/)?.[1];
  if(!ref) return false;
  await page.selectOption('@'+ref,{index:item.index});
  return true;
}

// Native Ego refs include controls in encapsulated components. Do not send
// snapshot text, selectors, field values or raw URLs to the caller. Only use
// uniquely named buttons in the assigned business document, never a subframe.
export function nativeButtons(snapshot,view,business) {
  if(!assigned(view.url,business) || typeof snapshot!=='string') return [];
  const buttons=new Map(), names=new Set(), seenRefs=new Set();
  let frame=null;
  for(const line of snapshot.split(/\r?\n/)){
    const raw=line.trimStart(), indent=line.length-raw.length;
    if(!raw) continue;
    if(frame!==null && indent>frame) continue;
    frame=null;
    if(/^iframe\b/.test(raw)) {frame=indent;continue;}
    if(!/^button(?:\s|$)/.test(raw)) continue;
    const ref=raw.match(/\[ref=(\d{1,8})\b/)?.[1];
    const label=raw.match(/^button\s+"([^"\\]{1,160})"/)?.[1] ??
      raw.match(/\brole:button\[\w+="([^"\\]{1,160})"\]/)?.[1];
    const name=label?.replace(/\s+/g,' ').trim();
    if(!name) continue;
    if(names.has(name)) {buttons.delete(name);continue;}
    names.add(name);
    if(!ref || /\b(?:disabled|hidden|inert|password|download)\b/i.test(raw) ||
       privateAction.test(name) || redact(name)!==name ||
       view.controls.some(c=>c.name===name)) continue;
    if(seenRefs.has(ref)) return [];
    seenRefs.add(ref);
    buttons.set(name,{name,action:'click',native:true,css:'@'+ref});
  }
  return [...buttons.values()].slice(0,250);
}

async function readPage(page,sites,offset,business,rules){
  const origins=business.map(s=>new URL(s).origin);
  const view=await page.evaluate(inspect,{offset:0,origins});
  const parent=new URL(view.url).origin;
  const frame=assigned(view.url,business) && permitted(view.url,sites,business,rules) && rules[parent]?.frame;
  let report=await embeddedReport(page,parent,frame);
  if (frame && view.text.includes(frame.trigger) && view.text.includes(frame.ready)){
    // Loading the outer document doesn't mean the embedded report has data.
    const deadline=Date.now()+6500;
    while(!report?.controls.length && Date.now()<deadline){
      await new Promise(resolve=>setTimeout(resolve,250));
      report=await embeddedReport(page,parent,frame);
    }
  }
  const text=report ? view.text+'\n'+report.text : view.text;
  const list=controls(view,sites,business,rules).concat(report?.controls||[]);
  if(assigned(view.url,business) && permitted(view.url,sites,business,rules) && page.snapshot){
    const tree=await page.snapshot({scope:'full_page'});
    list.push(...nativeButtons(tree,view,business));
  }
  if(!report && offset) {
    const more=await page.evaluate(inspect,{offset,origins});
    return {...more,items:list};
  }
  return {...view,text:text.slice(offset,offset+10000),more:view.more||text.length>offset+10000,items:list};
}

// Apply only to the dedicated public tab and only during this operation.
// Legacy CDP wildcards cover common literal private hosts; they do not check
// DNS or replace the origin and document checks below. Leave CDN assets alone.
const localHosts=['localhost','*.localhost','*.local','*.internal','*.lan','*.home',
  '0.*','127.*','10.*','169.254.*','192.168.*','[::1]','[fc*','[fd*','[fe8*',
  ...Array.from({length:16},(_,i)=>'172.'+(16+i)+'.*')];
const localPatterns=localHosts.flatMap(h=>['*://'+h+'/*','*://'+h+':*/*']);

async function browse(task,{args:a,sites,tab,business=[],rules={},browseOrigin:origin},out) {
  const allowed=url=>permitted(url,sites,business,rules,origin);
  const denied=()=>problem('普通网页仅支持读取、滚动和访问当前网站的安全链接。请用 open 打开所需页面。');
  const lost=()=>problem('未能核实普通网页或专用标签，请用 open 重新打开。');
  if(!['open','read','scroll','click'].includes(a.action) ||
     (a.action==='open' && !allowed(a.url)) || (a.action==='click' ? !a.ref : a.ref) ||
     (a.action==='scroll' && !['up','down'].includes(a.direction))) return denied();
  const tabs=[...await task.tabs()];
  const matching=tab?.browseOrigin===origin ? tabs.filter(t=>t.label===tab.label) : [];
  let p, previous;
  if(matching.length===1) {
    const t=matching[0];
    if(t.openedBy==='agent' && t.targetId && digest(t.targetId)===tab.target &&
       digest(t.url)===tab.url && allowed(t.url) && t.page.openedBy==='agent' &&
       t.page.label===t.label && t.page.targetId===t.targetId && await t.page.url()===t.url &&
       await t.page.evaluate(()=>performance.timeOrigin)===tab.stamp) {
      p=t.page;
      previous=t.url;
    }
  }
  if(!p) {
    if(a.action!=='open') return lost();
    p=await task.newPage();
    if(!p.label || !p.targetId || p.openedBy!=='agent' ||
       tabs.some(t=>t.label===p.label || t.targetId===p.targetId)) return lost();
  }
  let filtering=false;
  try {
    if(p.cdp) {
      await p.cdp('Network.setBlockedURLs',{urls:localPatterns});
      filtering=true;
    }
    const read=async (expected,stamp,offset=0)=>{
      if(!allowed(expected) || await p.url()!==expected) return null;
      const view=await p.evaluate(inspect,{expected,stamp,offset,origins:[]});
      if(!view || view.url!==expected || !Number.isFinite(view.stamp) ||
         (stamp!=null && view.stamp!==stamp) || await p.url()!==expected) return null;
      const links=view.controls.filter(c=>c.action==='click' && !c.field && c.href &&
        !blocked.test(c.name) && allowed(c.href));
      return {...view,links};
    };
    let next=a.action==='open'?a.url:null;
    if(a.action==='click'){
      const page=await read(previous,tab.stamp);
      const links=page?.links.filter(c=>digest(c)===tab.refs?.[a.ref]);
      if(links?.length!==1) return denied();
      next=links[0].href;
    }
    if(next){
      // Never invoke a page script, submit a form or follow a target window.
      out.tab=null;
      await p.goto(next);
      const url=await p.url();
      if(!allowed(url)) return lost();
      await p.waitForFunction(expected=>location.href===expected &&
        document.body?.innerText.trim().length>32,url,{timeout:5000}).catch(()=>{});
    } else if(a.action==='scroll'){
      const moved=await p.evaluate(({url,stamp,direction})=>{
        if(location.href!==url || performance.timeOrigin!==stamp || window.top!==window) return false;
        window.scrollBy(0,(direction==='down'?1:-1)*innerHeight*0.8);
        return true;
      },{url:previous,stamp:tab.stamp,direction:a.direction});
      if(!moved) return lost();
    }
    const offset=a.offset||0;
    const view=await read(next?await p.url():previous,next?undefined:tab.stamp,offset);
    if(!view) return lost();
    const refs={};
    const controls=view.links.map((c,i)=>{
      const ref='@'+(i+1);
      refs[ref]=digest(c);
      return [ref,'click',redact(c.name)];
    });
    out.tab={label:p.label,target:digest(p.targetId),url:digest(view.url),stamp:view.stamp,refs,browseOrigin:origin};
    return {site:new URL(view.url).hostname,text:redact(view.text),controls,nextOffset:view.more?offset+10000:null};
  } finally {
    if(filtering) await p.cdp('Network.setBlockedURLs',{urls:[]});
  }
}

export async function work(task,req,out) {
  const {args:a,sites,business=[],rules={}}=req;
  if (a.action==='finish') {
    out.tab=null;
    return {finished:true};
  }
  if(req.browseOrigin!=null) return browse(task,req,out);
  // Changing between a public and a registered site never promotes a tab.
  const tab=req.tab?.browseOrigin ? null : req.tab;
  const allowed=url=>permitted(url,sites,business,rules);
  const ruleFor=url=>assigned(url,business)?rules[new URL(url).origin]:undefined;
  const tabs=await task.tabs();
  // A label alone never proves that this is still the guest's work page.
  const matches=tab ? tabs.filter(t=>t.label===tab.label && t.openedBy==='agent') : [];
  let current=matches.length===1 ? matches[0] : null;
  if (current) {
    if(!allowed(current.url) || (tab.target && digest(current.targetId)!==tab.target)) current=null;
    else if(await current.page.evaluate(()=>performance.timeOrigin)!==tab.stamp || digest(current.url)!==tab.url) {
      if(!tab.target) current=null;
      else {tab.refs={};tab.stamp=await current.page.evaluate(()=>performance.timeOrigin);}
    }
  }
  if (!current && a.action!=='open') return problem('请先用 open 打开业务网站，当前操作没有对应的工作标签。');
  if (a.action==='open' && !allowed(a.url)) return problem('请从 sites 列出的正式网页入口进入。');
  const spare=!current && !req.tab?.browseOrigin && tabs.find(t=>t.openedBy==='agent' && t.url===standby);
  let p=current?.page || spare?.page;
  if (!p) p=await task.newPage();
  if (!p.label || p.openedBy!=='agent') return problem('未能核实专用工作标签。');
  const state=out.tab={label:p.label,url:digest(await p.url()),stamp:tab?.stamp,refs:{},
    reserved:current?!!tab.reserved:!!spare};
  if(p.targetId) state.target=digest(p.targetId);
  let daily=[];
  if (a.action==='open') {
    const destination=landing(a.url,rules);
    if(!allowed(destination)) return problem('请从 sites 列出的正式网页入口进入。');
    daily=await navigate(p,destination,ruleFor(destination)?.chart);
  } else {
    if (!allowed(await p.url())) return problem('当前页面需要登录或已离开授权站点。');
    const view=await readPage(p,sites,0,business,rules);
    if (view.stamp!==tab.stamp || !allowed(view.url)) {
      out.tab=null;
      return problem('页面已由其他操作更新，请重新打开业务入口。');
    }
    if (rules[new URL(view.url).origin]?.reportPaths &&
        (a.ref || !['read','scroll'].includes(a.action))) {
      return problem('报表页仅供读取和滚动，请用 open 切换到已登记的网址。');
    }
    if (a.ref) {
      const item=view.items.find(c=>digest(c)===tab.refs?.[a.ref]);
      const edit=assigned(view.url,business);
      if(!item || digest(view.url)!==tab.url || await p.url()!==view.url ||
          ((item.action||'click')!==a.action && !(edit && !item.filter && !item.native && ['hover','press'].includes(a.action))))
        return problem('请先 read 获取当前页面最新操作编号。');
      if(!edit && (!['click','fill'].includes(a.action) || (a.action==='fill' &&
          (a.text.length>160 || /[\u0000-\u001f\u007f]/.test(a.text))))) return problem('该站点仅用于查询。');
      if (a.action==='upload') await p.setInputFiles(item.css,a.files);
      else if (a.action==='select') await p.selectOption(item.css,{label:a.text});
      else if (a.action==='press') await p.press(item.css,a.text);
      else if (a.action==='hover') await p.hover(item.css);
      else if (a.action==='fill') await p.fill(item.css,a.text);
      else if (item.filter) {
        if(!await selectFilter(p,item,ruleFor(view.url)?.frame)) return problem('筛选列表已更新，请重新 read 核对。');
      } else if (item.href) daily=await navigate(p,item.href,ruleFor(item.href)?.chart);
      else {
        await p.click(item.css);
        const frame=ruleFor(view.url)?.frame;
        if(frame && item.name===frame.trigger) await p.waitForFunction(text=>document.body.innerText.includes(text),
          frame.ready,{timeout:4500}).catch(()=>{});
      }
    } else if (a.action==='scroll') {
      await p.evaluate(direction=>window.scrollBy(0,(direction==='down'?1:-1)*innerHeight*0.8),a.direction);
    } else if (a.action==='back') {
      if(state.reserved) return problem('请通过 open 重新打开所需入口，预留标签不访问早先的历史。');
      // Work tabs have no pre-existing human browsing history.
      await p.evaluate(()=>history.back());
      await p.waitForFunction(url=>location.href!==url,view.url,{timeout:3500}).catch(()=>{});
    }
  }
  if (a.action==='open' || a.action==='click') {
    await p.waitForFunction(()=>document.body?.innerText.trim().length>32,undefined,{timeout:5000}).catch(()=>{});
  }
  const url=await p.url();
  state.url=digest(url);
  if(!allowed(url)) {
    out.tab=null;
    return problem('站点跳转到登录或授权范围以外的页面，已保留现场。');
  }
  const offset=a.offset||0;
  const view=await readPage(p,sites,offset,business,rules);
  if (url!==view.url || !allowed(view.url)) return problem('页面正在跳转，请重新打开业务入口。');
  state.stamp=view.stamp;
  const items=view.items.map((c,i)=>{
    const ref='@'+(i+1);
    state.refs[ref]=digest(c);
    return [ref,c.action||'click',redact(c.name+(c.detail?' · '+c.detail:''))+(c.selected?' (当前)':'')];
  });
  let summary='';
  const chart=ruleFor(url)?.chart;
  if(chart) {
    const dashboard=new URL(url).origin+chart.page;
    summary=chart.hint.replace('{page}',dashboard)+'\n';
    if(daily.length && url.split('?')[0]===dashboard) summary=chart.title+'\n'+daily.join('\n')+'\n';
  }
  return {site:new URL(url).hostname,text:summary+redact(view.text),controls:items,
          nextOffset:view.more?offset+10000:null};
}

export async function run(req,out) {
  const spaces=await listTaskSpaces();
  let entry;
  try {entry=resolveSpace(spaces,req.name,req.id);}
  catch {
    // This sentinel is set only before claiming a space or running any page action.
    if(!req.release && req.args?.action!=='finish' && !spaces.some(s=>s.name===req.name))
      out.missingSpace=true;
    return problem('未找到唯一匹配的固定工作空间，未操作其他空间。');
  }
  if(req.release) {
    if(entry.id===req.id && entry.ownership==='agent'){
      const task=await useTaskSpace(req.id);
      if (task.spaceId===req.id && task.name===req.name) {
        await task.finish({keep:'all'});
        out.finished=true;
      }
    }
    return {};
  }
  if(entry.ownership!=='user') return problem('成员空间正在使用或交接中，请稍后再试。');
  const task=await claimTaskSpace(entry.id);
  if(task.spaceId!==entry.id || task.name!==req.name) return problem('空间不匹配。');
  out.claimed=true;
  out.claimedId=entry.id;
  return work(task,req,out);
}

if(globalThis.banziInput){
  const out={};
  try {out.result=await run(globalThis.banziInput,out);}
  catch {out.result=problem('页面操作未完成，请先 read 核对当前状态。');}
  console.log('BANZI_WEB='+Buffer.from(JSON.stringify(out)).toString('base64'));
}
