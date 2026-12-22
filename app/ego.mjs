/* Banzi only claims a uniquely identified, currently idle member space.
   The guest helper reads an existing tab and never opens a URL. */
const spaceName = /^Banzi · [^\r\n]{1,50} · [0-9a-f]{12}$/u;
const desktopSpaceName = /^[^\x00-\x1f]+ · [0-9a-f]{6}$/u;
const validId = id => Number.isSafeInteger(id) && id >= 0;

// Ego can renumber all spaces, including assigning a previous ID to someone
// else. Resolve the complete random-suffixed binding once per operation.
// During the operation the *live* ID and name must still agree.
export function resolveSpace(spaces, name, cachedId) {
  if (typeof name !== 'string' || !(spaceName.test(name) || desktopSpaceName.test(name)) ||
      !validId(cachedId)) throw Error('space mismatch');
  const id = spaces.find(s => s.name === name)?.id;
  return exact(spaces, name, id);
}

function exact(spaces, name, id) {
  const matches = spaces.filter(s => s.name === name || s.id === id);
  const entry = matches[0];
  if (matches.length !== 1 || entry.id !== id || entry.name !== name || !validId(id))
    throw Error('space mismatch');
  return entry;
}

// This function runs in an isolated world, with no bridge to the page's own scripts.
function visible({ url, selector }) {
  if (location.href !== url || window.top !== window) return null;
  const elements = document.querySelectorAll(selector);
  if (elements.length !== 1) return null;
  const node = elements[0];
  const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
  const lines = [];
  let length = 0;
  let count = 0;
  while (walker.nextNode()) {
    if (++count > 20000) return null;
    const text = walker.currentNode;
    const value = text.nodeValue.trim();
    if (!value) continue;
    const parent = text.parentElement;
    if (parent.closest('input,textarea,select,option,script,style,noscript,template,[hidden],[inert],[contenteditable],[aria-hidden="true"]')) continue;
    if (!parent.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
    const range = document.createRange();
    range.selectNodeContents(text);
    if (![...range.getClientRects()].some(rect => rect.width && rect.height)) continue;
    length += value.length + 1;
    if (length > 16384) return null;
    lines.push(value);
  }
  return lines.join('\n') || null;
}

async function readSelection(task, read) {
  if (!/^https:\/\/[a-z0-9.-]+\/[-a-zA-Z0-9_./~]*$/.test(read.url) ||
      !/^[#.][a-zA-Z][a-zA-Z0-9_-]{0,79}$/.test(read.selector)) throw Error('invalid selection');
  const matches = [];
  for (const tab of await task.tabs()) {
    if (await tab.page.url() === read.url) matches.push(tab.page);
  }
  if (matches.length !== 1) throw Error('expected one shared tab');
  const page = matches[0];
  const {frame} = (await page.cdp('Page.getFrameTree')).frameTree;
  if (frame.url !== read.url || !frame.id || !frame.loaderId) throw Error('unverified address');
  const {executionContextId} = await page.cdp('Page.createIsolatedWorld', {
    frameId: frame.id, worldName: 'BanziPage'
  });
  if (!executionContextId) throw Error('no isolated context');
  const result = await page.cdp('Runtime.evaluate', {
    contextId: executionContextId,
    expression: '(' + visible.toString() + ')(' + JSON.stringify(read) + ')',
    returnByValue: true
  });
  const text = result.result?.value;
  const current = (await page.cdp('Page.getFrameTree')).frameTree.frame;
  if (result.exceptionDetails || typeof text !== 'string' || !text.trim() ||
      text.length > 16384 || current.id !== frame.id || current.loaderId !== frame.loaderId ||
      current.url !== read.url || await page.url() !== read.url) throw Error('unavailable page');
  return text;
}

export async function run({name, id, read, desktop = false}, api) {
  if (typeof desktop !== 'boolean' || typeof name !== 'string' ||
      !(desktop ? desktopSpaceName : spaceName).test(name)) throw Error('invalid space name');
  // Existing desktop integrations authorize their browser reads separately.
  // Never claim those spaces from the community page helper.
  if (desktop && read) throw Error('desktop read unavailable');
  const all = await api.listTaskSpaces();
  if (id != null) {
    if (read && validId(id) && !all.some(s => s.name === name))
      throw Object.assign(Error('space mismatch'), {missingBinding:true});
    const entry = resolveSpace(all, name, id);
    id = entry.id;
    if (!read) return 'BANZI_SPACE=' + id;
    if (entry.ownership !== 'user') throw Error('space in use');
    const task = await api.claimTaskSpace(id);
    try {
      if (task.spaceId !== id || task.name !== name) throw Error('space changed');
      const text = await readSelection(task, read);
      exact(await api.listTaskSpaces(), name, id);
      return 'BANZI_PAGE=' + Buffer.from(text).toString('base64');
    } finally {
      await task.finish({keep:'all'});
    }
  }
  if (read) throw Error('no assigned space');
  const before = all.filter(s => s.name === name);
  // A hire with no existing binding must not adopt a desktop space.
  if (before.length && desktop) throw Error('name conflict');
  if (before.length) return 'BANZI_SPACE=' + exact(all, name, before[0].id).id;
  const task = await api.createTaskSpace(name);
  let created;
  try {
    // Some clients expose the ID only via listTaskSpaces on first creation.
    const after = await api.listTaskSpaces();
    created = exact(after, name, after.find(s => s.name === name)?.id).id;
    if (!task.page('p1') || (task.name != null && task.name !== name) ||
        (task.spaceId != null && task.spaceId !== created))
      throw Error('unable to verify new space');
  } finally {
    await task.finish({keep:'all'});
  }
  return 'BANZI_SPACE=' + exact(await api.listTaskSpaces(), name, created).id;
}

if (globalThis.request && !globalThis.banziInput) {
  try {
    console.log(await run(globalThis.request, {
      listTaskSpaces: () => listTaskSpaces(),
      createTaskSpace: name => createTaskSpace(name),
      claimTaskSpace: id => claimTaskSpace(id)
    }));
  } catch (error) {
    if (!error?.missingBinding) throw error;
    console.log('BANZI_PAGE_MISSING');
  }
}
