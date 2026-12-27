"""Grant and revoke scoped reads in a verified conversation; never accept a caller path."""

import hmac
import json
from pathlib import Path
import re
import secrets
import threading

import installed_skills
import metric_tool
import settings
import skill_clients
from metric_tool import servers
from team import (ensure, key, connector_member, connector_recipient, connector_context)

LOCK = threading.BoundedSemaphore(6)
_DEFAULT = object()


def _reader():
    return installed_skills.load(metric_tool.provider(), "shared_read.py")


def __getattr__(name):
    if name == "HELP":
        return _reader().HELP
    raise AttributeError(name)


def needs_runtime(member):
    provider = metric_tool.provider()
    bound = member.get("business", {})
    try:
        return bool(
            provider
            and installed_skills.has(provider, "shared_read.py")
            and skill_clients.trusted(provider, bound.get(provider))
            and metric_tool.NAMES
            and _reader().needs_runtime(member)
        )
    except Exception:
        # A damaged optional provider cannot grant access or block chat.
        return False


def grant_for(t, c):
    mid = c["member"]
    return dict(
        cid=c["cid"],
        thread=c["thread"],
        version=t["apps"][mid]["version"],
        recipient=key(connector_recipient(t, c, read_only=True)),
        nonce=secrets.token_hex(32),
        hashes=_reader().fingerprints(),
    )


def eligible(t, c, g):
    if (
        not c
        or not g
        or c.get("uid") == "owner"
        or not c.get("thread")
        or not settings.is_guest_enabled()
    ):
        return False
    try:
        return _eligible(t, c, g)
    except (KeyError, TypeError, ValueError, OSError):
        return False


def _eligible(t, c, g):
    mid = c["member"]
    uid = c["uid"]
    cid = c["cid"]
    m = t["members"].get(mid) or {}
    a = t["apps"].get(mid) or {}
    recipient = connector_recipient(t, c, read_only=True)
    return bool(
        re.fullmatch("[a-f0-9]{64}", uid)
        and uid not in t.get("owners", ())
        and re.fullmatch("[a-f0-9]{32}|deputy", mid)
        and re.fullmatch("[a-f0-9]{64}", g["nonce"])
        and cid == uid + ":" + mid
        and cid == g["cid"]
        and t["chats"].get(cid) == c
        and cid not in t["revoked"]
        and c["thread"] == g["thread"]
        and c.get("verifiedProfile") == settings.profile_name(c["cwd"])
        and Path(c["cwd"]) == settings.runtime_root() / "项目" / uid / mid
        and Path(c["cwd"]).resolve() == Path(c["cwd"])
        and m.get("id") == mid
        and m.get("ready")
        and not m.get("retired")
        and recipient
        and key(recipient) == g["recipient"]
        and a.get("version")
        and a.get("version") == g["version"]
        and needs_runtime(m)
        and g["hashes"] == _reader().fingerprints()
    )


def registration(team, c):
    if c.get("uid") == "owner" or not c.get("verifiedProfile"):
        return {}
    profile = c["verifiedProfile"]
    g = team.s.get("readgrant:" + profile)
    return servers(profile) if eligible(team.get(), c, g) else {}


def sync_access(team, c):
    # Only run for an authenticated Feishu sender after the visibility check.
    import scoped_browser as web

    if (c["uid"] == "owner" or team.mockapi or getattr(team, "demo", False)
            or not settings.is_guest_enabled()):
        return
    t = team.get()
    m = t["members"][c["member"]]
    profile = c["verifiedProfile"]
    ensure(t["chats"].get(c["cid"]) == c and c["cid"] not in t["revoked"]
           and profile == settings.profile_name(c["cwd"]))
    slot = "readgrant:" + profile
    current = team.s.get(slot)
    g = None
    if needs_runtime(m):
        g = current if eligible(t, c, current) else grant_for(t, c)
        ensure(eligible(t, c, g))
    webslot = "webgrant:" + profile
    prior = team.s.get(webslot)
    browser = None
    if web.available(m) and connector_recipient(t, c):
        candidate = prior if web.eligible(t, c, prior) else web.grant_for(t, c)
        # A missing or ambiguous space must not block the verified inbox.
        # Clear any previous grant and advertise no browser until it is safe.
        if web.eligible(t, c, candidate):
            browser = candidate
    if not settings.desktop() and current == g and prior == browser:
        return
    p = team.s.get("isolate:" + c["cid"])
    ensure(p and p["cwd"] == c["cwd"] and p["name"] == profile)
    receipt = None
    if settings.desktop():
        from guest_config import install

        enabled = web.servers(profile, m) if browser else {}
        if g:
            enabled.update(servers(profile))
        receipt = install(p, servers=enabled)
    if current != g or prior != browser or (receipt and receipt.changed):
        try:
            team.s.put_many({slot: g, webslot: browser})
            team.guide(m, c, refresh_only=True)
        except BaseException:
            try:
                team.s.put_many({slot: current, webslot: prior})
            finally:
                if receipt:
                    receipt.rollback()
            raise


def serve(team, bridge, profile, nonce, op=_DEFAULT, args=None):
    ensure(settings.valid_profile(profile))
    ensure(isinstance(nonce, str) and re.fullmatch("[0-9a-f]{64}", nonce))
    ensure(settings.is_guest_enabled())
    grant = team.s.get("readgrant:" + profile)
    ensure(grant and hmac.compare_digest(grant["nonce"], nonce))
    reader = _reader()
    if op is _DEFAULT:
        op = reader.client.TOOL
    if args is None:
        args = {}
    ensure(
        isinstance(args, dict)
        and op in metric_tool.NAMES
        and reader.client.valid(op, args)
    )

    def check():
        g = team.s.get("readgrant:" + profile)
        ensure(g and hmac.compare_digest(g["nonce"], nonce))
        t = team.get()
        c = t["chats"].get(g["cid"])
        ensure(eligible(t, c, g) and c["verifiedProfile"] == profile)
        mid = connector_member(t, c, read_only=True)
        pipe = bridge.pipes.get(mid)
        context = connector_context(team.s, t, c, read_only=True)
        ensure(
            pipe
            and pipe.call("access", timeout=8, **context)["ok"]
            is True
        )
        ensure(
            bridge.pipes.get(mid) is pipe
            and team.s.get("readgrant:" + profile) == g
            and eligible(team.get(), c, g)
            and connector_context(team.s, team.get(), c, read_only=True) == context
        )
        # A second successful access check may belong to a different mention.
        # A DM can receive follow-ups from the same person during a long read.
        return g, context if c.get("group") else context["from"]

    ensure(LOCK.acquire(blocking=False))
    try:
        g, sender = check()
        result = reader.query(g, op, args)
        ensure(check() == (g, sender))
        body = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
        ensure(len(body) < 2 * 1024 * 1024 and nonce.encode() not in body)
        return result
    finally:
        LOCK.release()
