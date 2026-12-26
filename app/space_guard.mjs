// The host checks the binding and instance and serializes recovery. Only a
// second, explicit request carrying a stable inventory can create one space.
import {createHash} from 'node:crypto';

function check(ok) {
  if (!ok) throw Error('unverified');
}

function canonical(text) {
  return text.normalize('NFKC').toLowerCase().replace(/[\s\u200b\u200c\u200d\ufeff]/gu,'');
}

function binding(name) {
  check(typeof name === 'string');
  const parts = /^Banzi · ([^\x00-\x1f\x7f]{1,50}) · ([0-9a-f]{12})$/u.exec(name)
    ?? /^([^\x00-\x1f\x7f]{1,50}) · ([0-9a-f]{6})$/u.exec(name);
  check(parts && canonical(parts[1]));
  return {name, stem:canonical(parts[1]), suffix:parts[2]};
}

// Similar labels can block a creation, but can never identify a space.
function overlaps(label, {stem,suffix}) {
  const key = canonical(label);
  const parts = /^banzi·(.+)·([0-9a-f]{12})$/u.exec(key)
    ?? /^(.+)·([0-9a-f]{6})$/u.exec(key);
  // Distinct, fully named members can share a prefix like "Banzi · Support".
  if (parts && suffix.length === 12) return parts[1] === stem || parts[2] === suffix;
  // Older six-digit bindings also treat partial matches as ambiguous.
  if (suffix.length === 6 && key.includes(stem)) return true;
  const base = key.replace(/^banzi·/u,'').replace(/·[0-9a-f]{1,12}$/u,'');
  return key.includes(suffix) || base.includes(stem) || (base.length > 0 && stem.includes(base));
}

function inspect(spaces, roster) {
  check(Array.isArray(spaces) && spaces.length > 0);
  const byId = new Map();
  for (const row of spaces) {
    check(row && Number.isSafeInteger(row.id) && row.id >= 0 && !byId.has(row.id));
    // The unnamed default belongs in the fingerprint, never in a binding.
    check((row.id === 0 && row.name === '') ||
      (typeof row.name === 'string' && canonical(row.name) && !/[\x00-\x1f\x7f]/u.test(row.name)));
    byId.set(row.id,row.name);
  }
  const pairs = [...byId].sort(([a],[b]) => a-b);
  const fingerprint = createHash('sha256').update(JSON.stringify(pairs)).digest('hex');
  const rows = roster.map(target => {
    if (roster.some(other => other !== target &&
        (other.stem === target.stem || other.suffix === target.suffix))) {
      return {state:'conflict',id:null};
    }
    const exact = pairs.filter(([,label]) => label === target.name);
    if (exact.length === 1) return {state:'present',id:exact[0][0]};
    const conflict = exact.length > 1 || pairs.some(([,label]) => label && overlaps(label,target));
    return {state:conflict ? 'conflict' : 'missing',id:null};
  });
  return {byId, rows, fingerprint};
}

const blank = new Set(['about:blank','about:newtab','chrome://newtab/','chrome://newtab',
  'chrome://new-tab-page/','chrome://new-tab-page','edge://newtab/','edge://newtab']);

async function verifyBlank(task) {
  let tab;
  if (typeof task.tabs === 'function') {
    const tabs = await task.tabs();
    check(Array.isArray(tabs) && tabs.length === 1 && tabs[0]);
    tab = tabs[0];
  }
  const page = tab?.page ?? (typeof task.page === 'function' ? await task.page('p1') : null);
  if (tab?.url != null) check(blank.has(tab.url));
  if (typeof page?.url === 'function') check(blank.has(await page.url()));
  else check(blank.has(tab?.url));
}

// Both the restart worker and individual requests use the exact same checks.
// A batch receipt contains no labels or live browser IDs.
export async function checkSpaces(req, api) {
  try {
    check(Array.isArray(req.names) && req.names.length > 0);
    const roster = Array.from(req.names,binding);
    const snapshot = async () => inspect(await api.listTaskSpaces(),roster);
    const before = await snapshot();
    if (!Object.hasOwn(req,'expected') && !Object.hasOwn(req,'index')) {
      return {fingerprint:before.fingerprint, rows:before.rows};
    }
    const {index,expected} = req;
    check(Number.isSafeInteger(index) && index >= 0 && index < roster.length);
    check(before.rows[index].state === 'missing' && expected === before.fingerprint);
    const {name} = roster[index];
    const task = await api.createTaskSpace(name);
    let after;
    try {
      after = await snapshot();
      check(after.byId.size === before.byId.size + 1 && after.rows[index].state === 'present');
      for (const [id,label] of before.byId) check(after.byId.get(id) === label);
      check(!before.byId.has(after.rows[index].id));
      // Some versions first report the new ID in the refreshed inventory.
      check(task && (task.name == null || task.name === name) &&
        (task.spaceId == null || task.spaceId === after.rows[index].id));
      await verifyBlank(task);
    } finally {
      await task.finish({keep:'all'});
    }
    const final = await snapshot();
    check(final.fingerprint === after.fingerprint);
    return {fingerprint:final.fingerprint, rows:final.rows};
  } catch {
    // Browser exceptions may contain addresses, account names or other labels.
    throw Error('unverified');
  }
}

export async function probe(req, api) {
  const request = {names:[req.name]};
  if (Object.hasOwn(req,'expected')) Object.assign(request, {index:0,expected:req.expected});
  const {fingerprint,rows} = await checkSpaces(request,api);
  return {fingerprint,...rows[0]};
}

if (Object.hasOwn(globalThis,'banziSpaceCheck')) {
  let result, attempted=false;
  try {
    result = await probe(globalThis.banziSpaceCheck, {
      listTaskSpaces: () => listTaskSpaces(),
      createTaskSpace: name => {
        attempted=true;
        return createTaskSpace(name);
      }
    });
  } catch {
    result = {error:!attempted && Object.hasOwn(globalThis.banziSpaceCheck || {},'expected')
      ? 'not_started' : 'unverified'};
  }
  console.log('BANZI_CHECK='+JSON.stringify(result));
}
