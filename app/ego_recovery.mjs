// Only the roster states and a fingerprint leave the browser process.
import {checkSpaces} from './space_guard.mjs';

export async function recover(request, api) {
  const {fingerprint, rows} = await checkSpaces(request, api);
  return {fingerprint, states:rows.map(row => row.state)};
}

if (Object.hasOwn(globalThis,'banziRecovery')) {
  let result, attempted=false;
  try {
    result = await recover(globalThis.banziRecovery, {
      listTaskSpaces: () => listTaskSpaces(),
      createTaskSpace: name => {
        attempted=true;
        return createTaskSpace(name);
      }
    });
  } catch {
    result = {error:!attempted && Object.hasOwn(globalThis.banziRecovery || {},'index')
      ? 'not_started' : 'unverified'};
  }
  console.log('BANZI_EGO_GUARD='+JSON.stringify(result));
}
