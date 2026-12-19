const [name,id,secret,port]=info;
const matches=(await listTaskSpaces()).filter(x=>x.id===id||x.name===name);
const entry=matches[0];
if(matches.length!==1||entry.id!==id||entry.name!==name||entry.ownership!=='user')throw Error('not available');
const task=await claimTaskSpace(id);
try {
  if(task.spaceId!==id||task.name!==name)throw Error('wrong space');
  const url=`http://127.0.0.1:${port}/`;
  const tabs=await task.tabs();
  const previous=tabs.find(x=>x.url===url&&x.openedBy!=='unknown');
  const blank=tabs.find(x=>x.url==='about:blank'&&x.openedBy!=='unknown');
  const p=previous?.page||blank?.page||await task.newPage();
  if(await p.url()!==url)await p.goto(url);
  await p.evaluate(({url,secret})=>{if(location.href!==url)throw Error();sessionStorage.setItem('manager',secret)},{url,secret});
  await p.reload();
  await p.waitForFunction(()=>document.querySelector('#actor')?.dataset.role==='management',undefined,{timeout:15000});
  console.log('ADMIN_OK');
} finally {
  await task.finish({keep:'all'});
}
