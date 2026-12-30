'use strict';
class LocalError extends Error{}
function libraries() {
  const { registerApp } = require('@larksuite/channel');
  const QR = require('qrcode');
  return { registerApp, render: url => QR.toDataURL(url, { type: 'image/png', margin: 4, scale: 7, errorCorrectionLevel: 'M' }) };
}

async function register(preset, emit, { registerApp, render }) {
  // Only the local hiring record may opt this scan into group management.
  const { roomManagement, ...appPreset } = preset;
  const requested = Object.hasOwn(preset, 'roomManagement');
  if (requested && typeof roomManagement !== 'boolean') throw new LocalError('PAIR_FAILED');
  const roomScopes = requested && roomManagement === true
    ? ['im:chat:create', 'im:chat.members:write_only'] : [];
  const controller = new AbortController();
  let rendering, failure, timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new LocalError('PAIR_FAILED'));
    }, 20000);
  });
  try {
    const request = registerApp({
      source: process.env?.BANZI_DESKTOP === '1' ? 'studio-dm' : 'banzi',
      createOnly: true, signal: controller.signal,
      appPreset,
      addons: {
        preset: false,
        // messageResource.get needs message read access even with im:resource.
        // contact.v3.user.get and its name field have separate read permissions.
        scopes: { tenant: ['im:message:send_as_bot', 'im:message.p2p_msg:readonly', 'application:application:self_manage', 'im:resource', 'im:message:readonly',
          'contact:contact.base:readonly', 'contact:user.base:readonly',
          // Keep the history grant. Bot-inclusive events do not replace it.
          // chatMembers.isInChat verifies the addressed bot is still in this room.
          'im:message.group_at_msg:readonly', 'im:chat:read', 'im:chat.members:read', 'im:message.group_msg',
          'im:message.group_at_msg.include_bot:readonly', 'im:message.group_msg.include_bot:read', ...roomScopes] },
        events: { items: { tenant: ['im.message.receive_v1'] } },
      },
      onStatusChange({ status }) {
        if (status === 'domain_switched') {
          failure = 'NOT_FEISHU';
          controller.abort();
        }
      },
      onQRCodeReady({ url, expireIn }) {
        clearTimeout(timer);
        const expiresAt = Date.now() + expireIn * 1000;
        let u;
        try { u = new URL(url); } catch { throw new LocalError('QR_FAILED'); }
        if (u.protocol !== 'https:' || !u.hostname.endsWith('.feishu.cn') || u.port || u.username || u.password ||
            !Number.isSafeInteger(expireIn) || expireIn <= 0 || rendering) throw new LocalError('QR_FAILED');
        // The SDK does not await this callback. Abort polling if rendering fails.
        rendering = Promise.resolve().then(() => render(url)).then(image => {
          if (typeof image !== 'string' || !/^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(image)) {
            throw new LocalError('QR_FAILED');
          }
          if (Date.now() >= expiresAt) {
            failure = 'QR_EXPIRED';
            controller.abort();
            return;
          }
          if (!controller.signal.aborted) emit({ type: 'qr', image, seconds: expireIn, expiresAt,
            avatarPreset: !!appPreset.avatar && u.searchParams.get('avatar') === appPreset.avatar });
        }).catch(() => {
          failure = 'QR_FAILED';
          controller.abort();
        });
      },
    });
    const b = await Promise.race([request, timeout]);
    await rendering;
    if (!rendering || failure) throw new LocalError(failure || 'QR_FAILED');
    return b;
  } catch (error) {
    if (failure) throw new LocalError(failure);
    if (error instanceof LocalError) throw error;
    if (error?.code === 'expired_token') throw new LocalError('QR_EXPIRED');
    if (error?.code === 'access_denied') throw new LocalError('ACCESS_DENIED');
    throw new LocalError('PAIR_FAILED');
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
}

function minimal(b) {
  if (b?.user_info?.tenant_brand === 'lark') throw new LocalError('NOT_FEISHU');
  const scanner = b?.user_info?.open_id;
  if (typeof b?.client_id !== 'string' || !/^cli_[\w-]+$/.test(b.client_id) ||
      typeof b.client_secret !== 'string' || !b.client_secret.trim() ||
      typeof scanner !== 'string' || !/^ou_[\w-]+$/.test(scanner)) throw new LocalError('INVALID_BINDING');
  return { client_id: b.client_id, client_secret: b.client_secret, user_info: { open_id: scanner } };
}


module.exports={minimal,enroll:async (preset,emit)=>minimal(await register(preset,emit,libraries()))};
