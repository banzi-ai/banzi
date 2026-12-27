// Create or verify a space binding without opening or reading a website.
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

export async function run({name, id, desktop = false, ...extra}, api) {
  if (Object.keys(extra).length) throw Error('invalid space request');
  if (typeof desktop !== 'boolean' || typeof name !== 'string' ||
      !(desktop ? desktopSpaceName : spaceName).test(name)) throw Error('invalid space name');
  const all = await api.listTaskSpaces();
  if (id != null) return 'BANZI_SPACE=' + resolveSpace(all, name, id).id;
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

if (globalThis.request) {
  console.log(await run(globalThis.request, {
    listTaskSpaces: () => listTaskSpaces(),
    createTaskSpace: name => createTaskSpace(name)
  }));
}
