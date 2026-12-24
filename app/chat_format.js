'use strict';

// The transcript is untrusted. Only create known tags; keep links and markup as text.
function renderAnswer(container, text, referralPortrait) {
 const lines=String(text??'').replace(/\r\n?/g,'\n').split('\n');
 function add(parent,tag,cls) {
  const node=document.createElement(tag);
  if(cls)node.className=cls;
  parent.append(node);
  return node;
 }
 function inline(parent,line) {
  let at=0;
  for(const m of line.matchAll(/`([^`]+)`|\*\*([^*]+)\*\*/g)) {
   if(m.index>at)parent.append(document.createTextNode(line.slice(at,m.index)));
   add(parent,m[1]?'code':'strong').textContent=m[1]||m[2];
   at=m.index+m[0].length;
  }
  if(at<line.length)parent.append(document.createTextNode(line.slice(at)));
 }
 function columns(line) {
  if(!line || !line.includes('|'))return [];
  // A pipe in inline code or escaped with a backslash is part of the value.
  const cells=[''];
  let code=false;
  for(let i=0;i<line.length;i++) {
   const ch=line[i];
   if(ch==='`')code=!code;
   if(!code && ch==='|')cells.push('');
   else if(!code && ch==='\\' && line[i+1]==='|'){cells[cells.length-1]+='|';i++}
   else cells[cells.length-1]+=ch;
  }
  if(code)return [];
  if(!cells[0].trim())cells.shift();
  if(!cells.at(-1)?.trim())cells.pop();
  return cells.map(x=>x.trim());
 }
 function tableAt(start) {
  if(!lines[start].includes('|') || !lines[start+1]?.includes('|'))return start;
  const sep=columns(lines[start+1]);
  if(sep.length<2 || !sep.every(c=>/^:?-{3,}:?$/.test(c)))return start;
  const head=columns(lines[start]);
  if(head.length!==sep.length)return start;
  const rows=[];
  let end=start+2;
  while(lines[end]?.includes('|')) {
   const row=columns(lines[end]);
   if(row.length!==head.length)break;
   rows.push(row);
   end++;
  }
  const table=add(add(container,'div','answer-table'),'table');
  function row(parent,values,tag) {
   const tr=add(parent,'tr');
   values.forEach((v,i)=>{
    const cls=sep[i].endsWith(':')?(sep[i].startsWith(':')?'align-center':'align-right'):'';
    inline(add(tr,tag,cls),v);
   });
  }
  row(add(table,'thead'),head,'th');
  const body=add(table,'tbody');
  for(const values of rows)row(body,values,'td');
  return end;
 }
 container.replaceChildren();
 if(referralPortrait){
  const heading=add(container,'div','referral-heading');
  heading.append(referralPortrait);
  inline(add(heading,'span'),lines.shift());
 }
 let paragraph=null, list=null, kind='';
 for(let i=0;i<lines.length;i++){
  const line=lines[i], fence=line.match(/^ {0,3}(```|~~~)[\w.+#-]*\s*$/);
  const heading=line.match(/^ {0,3}(#{1,6})\s+(.+)$/);
  const bullet=line.match(/^ {0,3}(?:[-+*]|(\d{1,9})[.)])\s+(.+)$/);
  if(!bullet)list=null;
  if(fence) {
   let end=i+1;
   while(end<lines.length && lines[end].trim()!==fence[1])end++;
   // If the fence is incomplete, show all remaining source verbatim.
   const begin=end===lines.length?i:i+1;
   add(add(container,'pre'),'code').textContent=lines.slice(begin,end).join('\n');
   i=end;
  }else if(!line.trim()) {
   paragraph=null;
  }else if(heading) {
   inline(add(container,'h'+heading[1].length),heading[2]);
  }else if(/^ {0,3}---+\s*$/.test(line)) {
   add(container,'hr');
  }else if(bullet) {
   const tag=bullet[1]?'ol':'ul';
   if(!list || kind!==tag){kind=tag;list=add(container,tag)}
   const item=add(list,'li');
   if(bullet[1])item.value=Number(bullet[1]);
   inline(item,bullet[2]);
  }else{
   const end=tableAt(i);
   if(end===i){
    if(paragraph)add(paragraph,'br');
    else paragraph=add(container,'p');
    inline(paragraph,line);
    continue;
   }
   i=end-1;
  }
  paragraph=null;
 }
 return container;
}
if(typeof module!=='undefined')module.exports={renderAnswer};
