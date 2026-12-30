import http.client
import ipaddress
import logging
import json
import os
import re
import secrets
import subprocess
import threading
import time
import unicodedata
from contextlib import ExitStack
from functools import wraps
from pathlib import Path
from queue import Empty, Queue
from urllib.parse import quote, urlsplit

import settings
from messages import preview_avatar, ticket
from native import Rejected, Unknown, key
from settings import is_guest_enabled, language, tr
from team import (BASE, allowed, ensure, group_fields, group_origin,
                  group_peer, group_record, group_uid, request_slot, sender_name)


def permitted_sender(binding, sender):
    app = binding.get("app") if isinstance(binding, dict) else None
    info = app.get("user_info") if isinstance(app, dict) else None
    scanner = info.get("open_id") if isinstance(info, dict) else None
    if not isinstance(scanner, str) or not re.fullmatch(r"ou_[a-zA-Z0-9_-]+", scanner):
        return False
    return bool(
        isinstance(sender, str)
        and re.fullmatch(r"ou_[a-zA-Z0-9_-]+", sender)
        and (sender == scanner or is_guest_enabled())
    )


def room_intent(text, *, group):
    """Parse one explicit human request. The caller must resolve every name or do nothing."""
    if (not isinstance(text, str) or len(text) > 512
            or re.search(r"[\x00-\x1f\u2028\u2029?？;；]|(?:cli|oc|ou|on|om|od)_", text, re.I)):
        return None
    s = re.sub(r"^(?:请\s*(?:帮我\s*)?|帮我\s*|please +)", "", text.strip(), flags=re.I)
    s = re.sub(r"[。！!.]$", "", s).rstrip()
    if re.search(r"不(?:要|用|会|能|必|含|拉|邀请)|别(?:拉|加|邀请)|先别|暂缓|取消|能否|是否|还是|为什么|怎么|如何|"
                 r"比如|例如|示例|例子|然后|转发|转述|[吗呢么]|"
                 r"\b(?:not|never|don't|can|could|would|should|how|if|example|then|unless|without)\b", s, re.I):
        return None
    title = None
    # Only a group title may be quoted. The rest must be a complete invitation.
    quoted = r'(?:「[^「」]+」|“[^“”]+”|"[^"]+")'
    create = re.fullmatch(
        rf"(?:新建|创建|建|开|组)\s*(?:一?个)?\s*(?:(?:群聊?)?(?:叫做?|名为)?\s*({quoted})(?:的?群聊?)?|"
        r"(?:叫做?|名为)([^\s，,、]+?)的群聊?|群聊?(?:叫做?|名为)([^，,、\s]+)(?=[，,])|"
        r"([^\s，,、群]+群))\s*[，,]?\s*(.*)", s)
    english = re.fullmatch(
        rf"(?:create|start|make) +(?:a +)?(?:new +)?(?:group(?: +chat)? +(?:(?:called|named) +)?"
        rf"({quoted}|[A-Za-z0-9 -]+?)|([A-Za-z0-9 -]+? +group)) *,? +(?:and +)?(with|invite|add) +(.+)", s, re.I)
    if create:
        title = create[1][1:-1] if create[1] else create[2] or create[3] or create[4]
        s = create[5]
        if create[4] and title.startswith(("叫", "名为")):
            return None
    elif english:
        title = english[1] or english[2]
        if title[0] in '"「“':
            title = title[1:-1]
        s = english[4]
    elif not group:
        return None
    if title is not None:
        title = title.strip()
        if title in ("个群", "一个群") or not re.fullmatch(r"[一-鿿A-Za-z0-9][一-鿿A-Za-z0-9 ·-]{0,59}", title):
            return None
    if not english:
        invite = re.fullmatch(
            r"(?:把|将)\s*(.+?)\s*(?:拉|加|邀请)(?:(?:进|入|到)(?:这个|本|该)?群(?:聊)?里?|进来|进去)"
            r"|(?:邀请|拉上?|加上)\s*(.+?)\s*(?:(?:加|进|入|到|加入)(?:这个|本|该)?群(?:聊)?里?|进来|进去)"
            r"|(?:add|invite) +(.+?) +(?:to|into) +(?:this|the) +group(?: +chat)?", s, re.I)
        if invite:
            s = next(value for value in invite.groups() if value)
        elif create and (short := re.fullmatch(r"(?:邀请|拉上?|加上)\s*(.+)", s)):
            s = short[1]
        else:
            return None
    names = []
    for part in re.split(r"[,，、](?:\s*and\s+)?|和|以及|与|及|\s+and\s+|\s*&\s*", s, flags=re.I):
        name = part.strip()
        if name.casefold() in ("我", "我自己", "你", "me", "you"):
            continue
        if (not re.fullmatch(r"[一-鿿A-Za-z0-9][一-鿿A-Za-z0-9·-]{0,63}", name)
                or re.search(r"群|拉进|拉到|接着|并且|顺便|再把|转告|通知|别加", name)):
            return None
        if name not in names:
            names.append(name)
    return (title, names) if names else None


def _room_dm_text(msg):
    """Read the original DM. Accept a single formatted line but never follow links or forwards."""
    data = json.loads(msg["body"]["content"])
    if msg.get("msg_type") == "text":
        return data.get("text", "").strip()
    if msg.get("msg_type") == "post":
        body = next((item for item in [data, data.get("zh_cn"), data.get("en_us"), *data.values()]
                     if isinstance(item, dict) and (item.get("content_v2") or item.get("content"))), {})
        lines = body.get("content_v2") or body.get("content") or []
        if (len(lines) == 1 and not body.get("title") and not body.get("files") and not data.get("files")
                and all(cell.get("tag") in ("text", "md") for cell in lines[0])):
            return "".join(cell["text"] for cell in lines[0]).strip()


def _room_api(path, *, token=None, body=None, method=None, content_type="application/json"):
    """Only fixed Feishu endpoints. No redirects, retries or raw errors in replies."""
    conn = http.client.HTTPSConnection("open.feishu.cn", timeout=12)
    try:
        headers = {"Content-Type": content_type}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        conn.request(method or ("GET" if body is None else "POST"), "/open-apis/" + path, data, headers)
        response = conn.getresponse()
        if not 200 <= response.status < 500 or 300 <= response.status < 400:
            raise Unknown()
        item = json.loads(response.read(1024 * 1024))
        if (not isinstance(item, dict) or type(item.get("code")) is not int
                or response.status >= 400 and not item["code"]):
            raise Unknown()
        return item
    finally:
        conn.close()


def _room_grants(app):
    """Check the bound app's own tenant grants. Never create a probe chat."""
    auth = _room_api("auth/v3/tenant_access_token/internal",
                     body=dict(app_id=app["client_id"], app_secret=app["client_secret"]))
    if auth["code"] or not auth.get("tenant_access_token"):
        return "unknown"
    result = _room_api("application/v6/applications/me?lang=zh_cn", token=auth["tenant_access_token"])
    if result["code"]:
        return "unknown"
    info = result["data"]["app"]
    if info.get("app_id") != app["client_id"]:
        return "unknown"
    scopes = {s["scope"] for s in info.get("scopes") or []
              if isinstance(s.get("token_types"), list) and "tenant" in s["token_types"]}
    create = bool({"im:chat", "im:chat:create"} & scopes)
    invite = bool({"im:chat", "im:chat.members:write_only"} & scopes)
    live = info.get("status") == 1 and bool(info.get("online_version_id"))
    if live and create and invite:
        return "ready"
    if info.get("unaudit_version_id"):
        return "pending"
    if not live or "im:message:send_as_bot" not in scopes:
        return "unknown"
    return "noInvite" if create else "noCreate" if invite else "missing"


def _room_targets(t, mid, names, room=None):
    """Resolve all names or none. Pin the app and binding version, never an alias or raw ID."""
    targets = []
    for name in names:
        hits = [k for k, m in t["members"].items() if not m.get("retired") and m.get("name") == name]
        if len(hits) != 1:
            return None
        peer = hits[0]
        if peer == mid:
            continue
        a = t["apps"].get(peer) or {}
        aid = a.get("app", {}).get("client_id")
        version = a.get("version")
        if (not version or not t["members"][peer].get("ready")
                or group_peer(t, mid, aid) != t["members"][peer]
                or room and group_uid(peer, version, room) + ":" + peer in t["revoked"]):
            return None
        targets.append((name, peer, aid, version))
    return targets


# The four grants govern autonomous calls, independently of the explicit
# human commands above. A grant never follows a replacement app binding.
ROOM_GRANTS = ("create", "invite", "send", "link")
_ROOM_SCOPES = {
    "read": {"im:chat", "im:chat:read", "im:chat:readonly"},
    "members": {"im:chat", "im:chat.members:read", "im:chat:readonly"},
    "create": {"im:chat", "im:chat:create"},
    "rename": {"im:chat", "im:chat:update"},
    "invite": {"im:chat", "im:chat.members:write_only"},
    "send": {"im:message", "im:message:send_as_bot", "im:message:send"},
    "upload": {"im:resource", "im:resource:upload"},
    "mentions": {"im:message.group_at_msg.include_bot:readonly", "im:message.group_msg.include_bot:read"},
}


def room_binding(t, mid):
    a = t["apps"].get(mid) or {}
    app = a.get("app", {})
    if a.get("version") and app.get("client_id"):
        return key("room-binding", mid, a["version"], app["client_id"])


def room_policy(store, t, mid):
    binding = room_binding(t, mid)
    record = store.get("room-policy:" + mid) or {}
    if binding and record.get("binding") == binding:
        return record
    return dict(binding=binding, enabled=[], revision=key("off", mid, binding or ""))


def _room_token(app):
    result = _room_api("auth/v3/tenant_access_token/internal",
                       body=dict(app_id=app["client_id"], app_secret=app["client_secret"]))
    ensure(result["code"] == 0 and result.get("tenant_access_token"))
    return result["tenant_access_token"]


def room_settings(bridge, mid, action, payload):
    """Owner route. The UI never gets app credentials, message bodies or workspace tickets."""
    s = bridge.s
    with s.lock:
        t = bridge.team.get()
        m = t["members"].get(mid)
        ensure(m and m.get("ready") and not m.get("retired"))
        policy = room_policy(s, t, mid)
        if action == "room-grants":
            enabled = payload["enabled"]
            ensure(policy["binding"] and policy["revision"] == payload["revision"]
                   and isinstance(enabled, list) and len(enabled) <= len(ROOM_GRANTS)
                   and all(g in ROOM_GRANTS for g in enabled) and len(set(enabled)) == len(enabled))
            if sorted(enabled) != policy["enabled"]:
                policy = dict(binding=policy["binding"], enabled=sorted(enabled),
                              revision=secrets.token_hex(16), since=time.time())
                log = dict(action="grants", at=time.time(), state="done", enabled=policy["enabled"])
                s.put_many({"room-policy:" + mid: policy, "room-log:" + policy["binding"] + ":" + policy["revision"]: log})
        app = (t["apps"].get(mid) or {}).get("app")
    if action == "room-check":
        scopes = None
        try:
            token = _room_token(app)
            result = _room_api("application/v6/applications/me?lang=zh_cn", token=token)
            info = result["data"]["app"]
            ensure(result["code"] == 0 and info["app_id"] == app["client_id"]
                   and info["status"] == 1 and info.get("online_version_id"))
            actual = {r["scope"] for r in info["scopes"] if "tenant" in r.get("token_types", [])}
            scopes = {k: bool(v & actual) for k, v in _ROOM_SCOPES.items()}
        except (Unknown, Rejected, KeyError, TypeError, ValueError, OSError, http.client.HTTPException):
            pass
        with s.lock:
            ensure(room_binding(bridge.team.get(), mid) == policy["binding"])
            s.put("room-check:" + mid, dict(binding=policy["binding"], scopes=scopes, at=time.time()))
    with s.lock:
        policy = room_policy(s, bridge.team.get(), mid)
        check = s.get("room-check:" + mid) or {}
        if check.get("binding") != policy["binding"]:
            check = {}
        prefix = "room-log:" + policy["binding"] + ":" if policy["binding"] else None
        logs = [s.get(k) for k in reversed(s.keys(prefix)[-50:])] if prefix else []
        return dict(enabled=policy["enabled"], revision=policy["revision"], bound=bool(policy["binding"]),
                    scopes=check.get("scopes"), checked=check.get("at"), logs=logs)


class RoomTools:
    """One authenticated, idempotent request from a single running task."""

    FIELDS = {
        "groups": (), "links": (), "info": ("ref",), "members": ("ref",),
        "create": ("ref", "name"), "rename": ("ref", "name"),
        "invite": ("ref", "users", "bots"), "link": ("ref", "chat"), "unlink": ("ref",),
        "send": ("ref", "text", "file", "image", "reply", "user", "bot"),
        "route": ("ref",), "unroute": (), "status": ("id",), "task": ("id",),
    }
    RIGHTS = {"create": "create", "rename": "create", "invite": "invite", "send": "send",
              "link": "link", "unlink": "link", "route": "link", "unroute": "link", "task": "link"}
    READS = frozenset(("info", "members", "links", "groups", "status", "task"))

    def __init__(self, bridge, chat, job):
        from team import help_scope
        self.bridge, self.d, self.s = bridge, bridge.d, bridge.s
        self.c, self.job, self.mid = chat, job, chat["member"]
        self.scope = help_scope(chat)
        t = bridge.team.get()
        self.policy = room_policy(self.s, t, self.mid)
        self.app = t["apps"][self.mid]["app"]
        self.actor = (job.get("origin") or {}).get("from") or self.app["user_info"]["open_id"]
        self.room = (job.get("origin") or {}).get("chat") if chat.get("group") else None
        self.owner = chat["uid"] == "owner" and self.actor == self.app["user_info"]["open_id"]
        self.space = key(self.policy["binding"], self.scope, self.actor)
        self.links = "room-links:" + self.space
        self.route = "room-route:" + job["id"]
        self.token = None
        self.dirty = False
        self.target = self.room
        self.bound = None
        self.replay = None
        self.listed = None
        self.expected = None
        self.peer = None
        self.invitees = None
        self.slot = None
        self.accepted = []

    def valid(self):
        t = self.bridge.team.get()
        b, c = self.job, self.c
        ensure(self.policy["enabled"] and b.get("roomGrant") == self.policy["revision"]
               and room_policy(self.s, t, self.mid) == self.policy
               and self.d.help.enabled(t, c) and self.mid in self.bridge.pipes
               and not self.bridge.stopping.is_set()
               and permitted_sender(t["apps"][self.mid], self.actor))
        now = self.s.get(b["id"])
        ensure(now and now["status"] in ("已提交", "插话") and now.get("turn") and now.get("client")
               and all(now.get(k) == b.get(k) for k in (
                   "id", "cid", "via", "thread", "dialog", "turn", "client", "roomGrant",
                   "origin", "returnBatch", "executionThread", "text", "returnTo"))
               and now["cid"] == c["cid"] and self.d.valid(t, now)
               and now["via"] in ("web", "飞书") and not now.get("plan")
               and not (now.get("origin") or {}).get("botMention")
               and not (now.get("origin") or {}).get("senderApp"))
        if now["via"] == "飞书":
            ensure(self.bridge.destination(now))
        if self.target:
            ensure(self.allowed_target(t, self.target))
        if self.listed is not None:
            ensure(self.listed == (self.s.get(self.links) or {}))
        if self.expected:
            ensure(self.s.get(self.route) == self.expected)
            current = (self.s.get(self.links) or {}).get(self.expected["ref"])
            ensure(current and current["version"] == self.expected["version"])
        if self.peer:
            name, binding = self.peer
            ensure(self.bridge._peer_binding(self.mid, self.target, name) == binding)
        if self.invitees:
            names, targets = self.invitees
            ensure(_room_targets(t, self.mid, names, self.target) == targets)
        if self.bound:
            ensure((self.s.get(self.links) or {}).get(self.ref) == self.bound)
        return t

    def allowed_target(self, t, chat):
        return group_uid(self.mid, t["apps"][self.mid]["version"], chat) + ":" + self.mid not in t["revoked"]

    def receipt(self, response):
        """Called with the store lock at both durable and mailbox publication."""
        try:
            t = self.valid()
            for item in response.get("result", {}).get("items", ()):
                ensure(self.allowed_target(t, item["chat"]))
        except Exception:
            return dict(state="uncertain" if self.dirty else "failed", reason="check_task_or_access")
        return response

    def guard(self):
        with self.s.lock:
            self.valid()
        if self.job["via"] == "飞书":
            ensure(self.bridge.access(self.job))
        with self.s.lock:
            return self.valid()

    @staticmethod
    def ident(value, prefix):
        ensure(isinstance(value, str) and re.fullmatch(prefix + r"_[a-zA-Z0-9_-]{1,128}", value))
        return value

    def api(self, path, *, body=None, **options):
        if not self.token:
            self.token = _room_token(self.app)
        if body is not None:
            self.guard()
            self.dirty = True
        else:
            self.valid()
        result = _room_api(path, token=self.token, body=body, **options)
        if result["code"] != 0:
            if not self.accepted and result["code"] in (99991672, 230002, 230013, 232003, 232006):
                self.dirty = False
            raise Rejected()
        return result.get("data") or {}

    def pages(self, url):
        rows, seen = [], set()
        for _ in range(50):
            data = self.api(url if not seen else url + "&page_token=" + quote(cursor, safe=""))
            ensure(isinstance(data.get("items", []), list))
            rows.extend(data.get("items", []))
            if data.get("has_more") is False:
                return rows
            cursor = data.get("page_token")
            ensure(data.get("has_more") is True and isinstance(cursor, str) and cursor and cursor not in seen)
            seen.add(cursor)
        raise Rejected()

    def inspect(self, *, manage=False):
        path = "im/v1/chats/" + self.ident(self.target, "oc")
        ensure(self.api(path + "/members/is_in_chat").get("is_in_chat") is True)
        info = self.api(path + "?user_id_type=open_id")
        ensure(info.get("chat_mode") in ("group", "topic")
               and info.get("chat_id", self.target) == self.target
               and info.get("chat_status", "normal") == "normal")
        admin = self.actor == info.get("owner_id") or self.actor in (info.get("user_manager_id_list") or [])
        if not admin:
            ensure(not manage and (self.room == self.target or self.owner or self.bound))
            if self.target != self.room:
                ensure(self.actor in self.users())
        return info

    def users(self):
        rows = self.pages("im/v1/chats/" + self.target + "/members?member_id_type=open_id&page_size=100")
        return {self.ident(r["member_id"], "ou"): str(r.get("name", ""))[:120] for r in rows
                if r.get("member_id_type", "open_id") == "open_id"}

    def bots(self):
        rows = self.api("im/v1/chats/" + self.target + "/members/bots")["items"]
        return {self.ident(r["bot_id"], "ou"): str(r.get("bot_name", ""))[:120] for r in rows}

    def _bind(self, name):
        with self.s.lock:
            self.valid()
            links = self.s.get(self.links) or {}
            ensure(self.ref not in links and len(links) < 500)
            links[self.ref] = dict(chat=self.target, name=name[:120], version=secrets.token_hex(12),
                                   task=self.job["id"], at=time.time())
            self.s.put(self.links, links)
            self.bound = links[self.ref]

    def _select(self, links):
        if self.ref:
            self.bound = links[self.ref]
            self.target = self.ident(self.bound["chat"], "oc")
        ensure(self.target)
        if self.replay:
            ensure(self.target == self.replay.get("chat")
                   and (self.bound or {}).get("version") == self.replay.get("linkVersion"))
        if self.target != self.room:
            ensure("link" in self.policy["enabled"] or self.bound["task"] == self.job["id"])
        self.valid()

    def _perform(self, r):
        op, rights = r["action"], self.policy["enabled"]
        ensure(op in self.FIELDS and set(r) <= {"action", *self.FIELDS[op]})
        ensure(op not in self.RIGHTS or self.RIGHTS[op] in rights)
        self.ref = r.get("ref", "")
        ensure(isinstance(self.ref, str) and (not self.ref or re.fullmatch(r"[\w.-]{1,80}", self.ref)))
        links = self.s.get(self.links) or {}
        if op == "status":
            rec = self.s.get("room-op:" + key(self.space, r["id"].lower()))
            ensure(rec and rec.get("grant") == self.policy["revision"])
            if rec.get("chat"):
                self.target = self.ident(rec["chat"], "oc")
                self.valid()
                if self.target != self.room:
                    # A status lookup needs no new Feishu scopes. Return only
                    # the outcome when the old link no longer identifies a room.
                    match = [(k, v) for k, v in links.items() if v["chat"] == self.target
                             and v["version"] == rec.get("linkVersion")]
                    if not match:
                        self.target = self.room
                        return {k: rec[k] for k in ("action", "state", "at")}
                    (self.ref, self.bound), = match
                    if rec["action"] in ("send", "invite"):
                        self.inspect()
            return {k: rec[k] for k in ("action", "state", "at", "receipt", "chat", "accepted") if k in rec}
        if op == "task":
            ensure(re.fullmatch(r"[\w-]{12,48}", r["id"], re.ASCII))
            child = self.s.get("msg:" + key(self.d.help.VIA, self.scope, r["id"].lower()))
            ensure(child and child["help"].get("roomSpace") == self.space and self.d.help.valid(self.bridge.team.get(), child))
            return dict(task=self.d.help.result(child)["status"])
        if op == "links":
            self.listed = links
            t = self.valid()
            return dict(items=[dict(ref=k, name=v["name"], chat=v["chat"]) for k, v in links.items()
                               if self.allowed_target(t, v["chat"])])
        if op == "groups":
            if self.room:
                return dict(items=[dict(chat=self.target, name=self.inspect().get("name", ""))])
            rows = self.pages("im/v1/chats?user_id_type=open_id&page_size=100")
            t = self.valid()
            return dict(items=[dict(chat=self.ident(g["chat_id"], "oc"), name=g.get("name", ""))
                               for g in rows if (self.owner or g.get("owner_id") == self.actor)
                               and self.allowed_target(t, g["chat_id"])])
        if op == "unlink":
            with self.s.lock:
                self.valid()
                ensure(self.ref in links and self.s.get(self.links) == links)
                self.target = links.pop(self.ref)["chat"]
                self.s.put(self.links, links)
            return {}
        if op == "unroute":
            with self.s.lock:
                self.valid()
                self.s.put(self.route, None)
            return {}
        if op in ("create", "rename"):
            name = r["name"]
            ensure(isinstance(name, str) and re.fullmatch(r"[^\x00-\x1f\x7f]{1,60}", name)
                   and name.strip() == name)
        if op in ("link", "create"):
            ensure(self.ref and self.ref not in links and len(links) < 500)
            if op == "link":
                self.target = self.ident(r["chat"], "oc")
                ensure(not self.room or self.target == self.room)
                info = self.inspect(manage=self.target != self.room and not self.owner)
                name = info.get("name", "")
            else:
                # Pin the business-neutral reference across new messages and restarts.
                slot = "room-create:" + key(self.space, self.ref)
                with self.s.lock:
                    self.valid()
                    ensure(not self.s.get(slot))
                    self.s.put(slot, self.tag)
                    self.slot = slot
                result = self.api("im/v1/chats?user_id_type=open_id&set_bot_manager=true&uuid=" +
                                  key(self.space, self.ref)[:32],
                                  body=dict(name=name, owner_id=self.actor, chat_type="private"))
                self.target = self.ident(result["chat_id"], "oc")
                self.accepted.append(self.target)
            self._bind(name)
            return dict(chat=self.target, name=name)
        self._select(links)
        if op == "route":
            ensure(self.ref and "send" in rights and not self.job.get("returnBatch"))
            self.inspect()
            with self.s.lock:
                self.valid()
                self.s.put(self.route, dict(space=self.space, grant=self.policy["revision"],
                                            ref=self.ref, version=self.bound["version"]))
            return dict(chat=self.target)
        info = self.inspect(manage=op == "rename")
        if op == "invite" and info.get("add_member_permission") != "all_members":
            ensure(self.actor == info.get("owner_id") or self.actor in (info.get("user_manager_id_list") or []))
        if op == "info":
            return dict(chat=self.target, name=info.get("name", ""), owner=info.get("owner_id"),
                        users=info.get("user_count"), bots=info.get("bot_count"))
        if op == "members":
            return dict(users=self.users(), bots=self.bots())
        if op == "rename":
            self.api("im/v1/chats/" + self.target, method="PUT", body=dict(name=name))
            self.accepted.append(self.target)
            if self.bound:
                with self.s.lock:
                    self.valid()
                    links = self.s.get(self.links)
                    links[self.ref]["name"] = name
                    self.bound = links[self.ref]
                    self.s.put(self.links, links)
            return dict(name=name)
        if op == "invite":
            return self.invite(r)
        ensure(op == "send")
        return self.send(r)

    def invite(self, r):
        t = self.valid()
        users, names = r.get("users", []), r.get("bots", [])
        ensure(isinstance(users, list) and isinstance(names, list) and (users or names)
               and len(users) <= 50 and len(names) <= 15
               and len(set(users)) == len(users) and len(set(names)) == len(names))
        # Guest invitations cannot be used to enumerate other customers.
        known = {self.actor}
        if self.owner:
            known.update(p.get(self.mid) for p in t["people"].values() if not p.get("group"))
        ensure(all(self.ident(u, "ou") in known for u in users))
        targets = _room_targets(t, self.mid, names, self.target)
        ensure(targets is not None and len(targets) == len(names))
        self.invitees = (names, targets)
        result = {}
        batches = []
        if users:
            existing = self.users()
            result.update({u: "member" for u in users if u in existing})
            batches.append(("open_id", [(u, u) for u in users if u not in existing]))
        for offset in range(0, len(targets), 5):
            todo = []
            for name, peer, aid, version in targets[offset:offset+5]:
                if self.bridge._room_member(self.mid, self.target, name, peer, aid, version):
                    result[name] = "member"
                else:
                    todo.append((name, aid))
            batches.append(("app_id", todo))
        for kind, batch in batches:
            if not batch:
                continue
            ensure(_room_targets(self.valid(), self.mid, names, self.target) == targets)
            data = self.api("im/v1/chats/" + self.target + "/members?member_id_type=" + kind,
                            body=dict(id_list=[v for _, v in batch]))
            invalid = set(data.get("invalid_id_list") or []) | set(data.get("not_existed_id_list") or [])
            pending = set(data.get("pending_approval_id_list") or [])
            for label, ident in batch:
                result[label] = "invalid" if ident in invalid else "pending" if ident in pending else "accepted"
                if ident not in invalid:
                    self.accepted.append(label)
        return dict(members=result)

    def upload(self, kind, ref):
        from messages import attachment_path
        from dialogs import select
        ensure(isinstance(ref, str) and Path(ref).parts[0] == "交付")
        c = select(self.bridge.team, self.c, self.job.get("dialog", ""))
        path = attachment_path(c, ref)
        image = kind == "image"
        limit = (10 if image else 30) * 1024 * 1024
        ensure(re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f\x7f]{1,180}', path.name))
        if not image:
            ensure(re.fullmatch(r"\.(xlsx?|xlsm|xlsb|docx?|docm|pptx?|pptm|ppsx?|pdf|csv|tsv|txt|md|rtf|"
                                r"odt|ods|odp|wps|et|dps|json|xml|html?|srt|vtt|zip|7z|rar|tar|gz)",
                                path.suffix, re.I))
        before = path.stat()
        ensure(before.st_nlink == 1 and 0 < before.st_size <= limit)
        with path.open("rb") as f:
            ensure(os.path.samestat(os.fstat(f.fileno()), before))
            raw = f.read(limit + 1)
        after = attachment_path(c, ref).stat()
        ensure(len(raw) == before.st_size and os.path.samestat(before, after)
               and after.st_mtime_ns == before.st_mtime_ns)
        mime = "application/octet-stream"
        if image:
            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                ensure(path.suffix.lower() == ".png")
                mime = "image/png"
            else:
                ensure(raw.startswith(b"\xff\xd8\xff") and path.suffix.lower() in (".jpg", ".jpeg"))
                mime = "image/jpeg"
        marker = secrets.token_hex(24)
        fields = {"image_type": "message"} if image else {"file_type": "stream", "file_name": path.name}
        head = "".join(f'--{marker}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                       for k, v in fields.items())
        head += (f'--{marker}\r\nContent-Disposition: form-data; name="{kind}"; filename="{path.name}"\r\n'
                 f'Content-Type: {mime}\r\n\r\n')
        body = head.encode() + raw + f"\r\n--{marker}--\r\n".encode()
        data = self.api("im/v1/" + kind + "s", body=body,
                        content_type="multipart/form-data; boundary=" + marker)
        field = kind + "_key"
        ensure(isinstance(data[field], str) and data[field])
        return {field: data[field]}

    def peer_id(self, name):
        binding = self.bridge._peer_binding(self.mid, self.target, name)
        ensure(binding)
        peer = self.bridge._verified_peer(self.mid, self.target, name, binding)
        ensure(peer)
        mention = self.ident(peer["openId"], "ou")
        bots = self.bots()
        if mention not in bots:
            # Feishu can assign different open IDs to the same bot per app.
            # Resolve only a unique pair in the sender's own view of a known message.
            anchor = self.ident(binding[4], "om")
            mentions = []
            for query in ("?user_id_type=open_id", ""):
                row, = self.api("im/v1/messages/" + anchor + query)["items"]
                ensure(row["message_id"] == anchor and row["chat_id"] == self.target
                       and row.get("deleted") is False and row.get("updated") is False)
                mentions.append(row["mentions"])
            typed, plain = mentions
            matches = set()
            for item in typed:
                if item.get("id_type") == "app_id" and item.get("id") == binding[2]:
                    token = item["key"]
                    ensure(re.fullmatch(r"@_user_\d+", token) and sum(m["key"] == token for m in typed) == 1)
                    pair, = [m for m in plain if m["key"] == token]
                    ensure(pair.get("id_type", "open_id") == "open_id")
                    matches.add(self.ident(pair["id"], "ou"))
            mention, = matches
        ensure(mention in bots and self.bridge._peer_binding(self.mid, self.target, name) == binding)
        self.peer = (name, binding)
        return mention

    def send(self, r):
        from messages import private_reply
        kind, = (k for k in ("text", "image", "file") if k in r)
        ensure(sum(k in r for k in ("user", "bot")) <= int(kind == "text"))
        path = "im/v1/messages"
        body = dict(msg_type=kind, uuid=key("send", self.space, self.tag)[:32])
        if "reply" in r:
            path += "/" + self.ident(r["reply"], "om")
            message, = self.api(path + "?user_id_type=open_id")["items"]
            ensure(message.get("message_id") == r["reply"] and message.get("chat_id") == self.target
                   and not message.get("deleted"))
            path += "/reply"
        else:
            path += "?receive_id_type=chat_id"
            body["receive_id"] = self.target
        if kind == "text":
            text = r["text"]
            ensure(isinstance(text, str) and text.strip() and len(text.encode()) <= 30000
                   and not private_reply({"uid": "guest"}, text)
                   and not re.search(r"<\s*/?\s*at\b|@_user_|【班内派单】|\.banzi-help|returnTo=", text, re.I))
            mention = None
            if "user" in r:
                mention = self.ident(r["user"], "ou")
                ensure(mention in self.users())
            if "bot" in r:
                mention = self.peer_id(r["bot"])
            if mention:
                text = f'<at user_id="{mention}"></at> ' + text
            item = dict(text=text)
        else:
            item = self.upload(kind, r[kind])
        body["content"] = json.dumps(item, ensure_ascii=False)
        result = self.api(path, body=body)
        ensure(result.get("chat_id") == self.target)
        receipt = self.ident(result["message_id"], "om")
        self.accepted.append(receipt)
        return dict(receipt=receipt)

    def run(self, tag, request, *, route=None):
        ensure(re.fullmatch(r"[A-Za-z0-9_-]{12,48}", tag) and isinstance(request, dict))
        self.tag = tag.lower()
        op = request.get("action")
        ensure(isinstance(op, str) and op in self.FIELDS)
        slot = "room-op:" + key(self.space, self.tag)
        fingerprint = key(json.dumps(request, sort_keys=True, ensure_ascii=False), self.job["id"],
                          self.policy["revision"], route)
        record = dict(action=op, at=time.time(), state="uncertain", task=self.job["id"], id=self.tag,
                      source=self.space[:12], grant=self.policy["revision"])
        with self.s.lock:
            self.valid()
            audit = "room-log:" + self.policy["binding"] + ":" + slot[8:]
            if old := self.s.get(slot):
                ensure(old["fingerprint"] == fingerprint)
                # Never replay a side effect or disclose a stored result. A successful
                # read can be reconstructed under current access to the original link.
                if old["state"] != "done" or op not in self.READS:
                    self.dirty = old["state"] != "failed" and op not in self.READS
                    return dict(state=old["state"])
                self.replay = old
            if route:
                ensure(route == self.s.get(self.route) and route["grant"] == self.policy["revision"]
                       and route["space"] == self.space and request["ref"] == route["ref"]
                       and (self.s.get(self.links) or {})[route["ref"]]["version"] == route["version"])
                self.expected = route
            # Reserve durably before the first RPC. Ambiguous outcomes survive restarts.
            if not self.replay:
                pending = dict(record, fingerprint=fingerprint, response=dict(state="uncertain"))
                self.s.put_many({slot: pending, audit: record})
        try:
            self.guard()
            result = self._perform(request)
            if op in self.READS:
                if op == "members" and self.target != self.room:
                    self.inspect()
                self.guard()
            response = dict(state="done", result=result)
        except Exception:
            response = dict(state="uncertain" if self.dirty else "failed")
        if self.accepted:
            response["accepted"] = self.accepted
        if self.target and response["state"] != "failed":
            response["chat"] = self.target
        if response["state"] == "failed":
            response["reason"] = "denied" if self.RIGHTS.get(op) and self.RIGHTS[op] not in self.policy["enabled"] else "check_access_or_input"
        with self.s.lock:
            response = self.receipt(response)
            if self.replay:
                return response
            record.update({k: response[k] for k in ("state", "chat", "accepted") if k in response})
            if receipt := response.get("result", {}).get("receipt"):
                record["receipt"] = receipt
            # Keep the audit and the durable duplicate guard, not member lists or names.
            writes = {slot: dict(record, fingerprint=fingerprint, linkVersion=(self.bound or {}).get("version"),
                                 response=dict(state=response["state"])), audit: record}
            if self.slot and not self.dirty and self.s.get(self.slot) == self.tag:
                writes[self.slot] = None
            self.s.put_many(writes)
        return response


def _room_problem(code, create):
    if code in (99991672, 99991679):
        grant = "im:chat:create" if create else "im:chat.members:write_only"
        return tr(f"请给发起操作的飞书应用开通并发布 {grant} 权限。",
                  f"Enable and publish {grant} for the initiating app.")
    if code == 232017:
        return tr("请检查群主或群管理员的邀请权限。", "Check who can invite members in this group.")
    if code in (232024, 232025, 232033, 232034, 232043):
        return tr("请检查应用可用范围、机器人状态和跨组织限制。",
                  "Check app availability, bot status and organization boundaries.")
    return tr(f"飞书拒绝请求（{code}）。", f"Feishu rejected this request ({code}).")


def public_avatar_host(host):
    # Exclude machine-local hosts and literal private addresses. This is an
    # operator-configured CDN, not a relay or an automatic image upload.
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return bool(
            host
            and "." in host
            and not host.endswith((".localhost", ".local", ".internal", ".lan"))
            and re.search(r"\.[a-z]{2,63}$", host)
            and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
        )
    return addr.is_global and not addr.is_multicast and not addr.is_reserved


def app_preset(member, avatar):
    # Feishu fetches images remotely. Only preset public artwork is mapped.
    # Never upload local files or send local paths to an image host.
    preset = dict(name=member["name"], desc=member["role"])
    if member.get("roomManagement") is True:
        preset["roomManagement"] = True
    base = os.environ.get("BANZI_FEISHU_AVATAR_BASE_URL", "").strip()
    number = avatar.get("no")
    if number:
        ensure(isinstance(number, str) and re.fullmatch(r"[0-9]{2}", number))
        # Existing desktop teams store the original portrait number. Files and
        # public links use the unified artwork order in both installations.
        if settings.desktop():
            number = settings.avatar_number(number)
        ensure(number and avatar.get("file") == f"avatars/{number}.png")
    if not base:
        if not number:
            return preset
        links = json.loads((BASE / "feishu-avatars.json").read_text("utf8"))
        link = links.get(number)
        ensure(
            isinstance(link, str)
            and re.fullmatch(
                r"https://images\.weserv\.nl/\?url=https://imgdb\.io/i/[a-zA-Z0-9_-]+\.png",
                link,
            ),
            "Invalid built-in avatar URL",
        )
        return dict(preset, avatar=link)
    try:
        url = urlsplit(base)
        port = url.port
    except ValueError:
        raise Rejected("Invalid BANZI_FEISHU_AVATAR_BASE_URL") from None
    ensure(
        url.scheme == "https"
        and public_avatar_host(url.hostname)
        and (port is None or 0 < port <= 65535)
        and url.username is None
        and url.password is None
        and not url.query
        and not url.fragment
        and not re.search(r"[\s\\\x00-\x1f\x7f]", base)
        and ".." not in url.path.split("/"),
        "Invalid BANZI_FEISHU_AVATAR_BASE_URL",
    )
    name = Path(avatar["file"]).name
    ensure(name.lower().endswith(".png"))
    return dict(preset, avatar=base.rstrip("/") + "/" + quote(name))


class _BindWait:
    """Only the pair worker owns this pipe. Never extend Feishu's scan window."""

    def __init__(self, active):
        self.active = active
        self.end = time.monotonic() + 45  # Node startup, SDK begin (20s) and rendering
        self.expires = None
        self.verifying = False

    def event(self, x):
        if x.get("type") == "verifying" and not self.verifying:
            # Credentials arrived in time. Owner proof has 35.5s of backoff plus I/O.
            self.verifying = True
            self.end = time.monotonic() + 120
            return dict(state="已扫码，正在核验所有者", verifying=True)
        if x.get("type") != "qr" or self.verifying or self.expires is not None:
            return None
        seconds = x.get("seconds")
        if type(seconds) is not int or not 0 < seconds <= 2147483:
            return None  # SDK uses a signed 32-bit timer in milliseconds.
        now = int(time.time() * 1000)
        expires = x.get("expiresAt", now + seconds * 1000)
        if type(expires) is not int:
            return None
        self.expires = min(expires, now + seconds * 1000)
        # Count rendering time against the SDK expiry. Allow the final IPC event.
        self.end = time.monotonic() + max(0, self.expires - now) / 1000 + 10
        return dict(
            state="请扫码",
            qr=x["image"],
            qrExpiresAt=self.expires,
            avatarPreset=x.get("avatarPreset") is True,
        )

    def receive(self, q):
        while self.active():
            remaining = self.end - time.monotonic()
            if remaining <= 0:
                break
            try:
                return q.get(timeout=min(1, remaining))
            except Empty:
                pass  # Recheck the live ticket and any deadline received on stdout.
        raise Empty

    def failure(self, exc):
        if self.verifying:
            return "飞书已创建应用，所有者核验未通过，请先核对已有应用"
        if str(exc) == "QR_EXPIRED" or (
            self.expires is not None and self.expires <= time.time() * 1000
        ):
            return "二维码已过期，请重新绑定"
        return "扫码或所有者核验未通过"


class Pipe:
    def __init__(self, events):
        self.events = events
        self.pending = {}
        self.lock = threading.Lock()
        # Require a project-local installation. A checkout inside another Node
        # project must not silently reuse the parent project's Feishu SDK.
        for module in ("@larksuite/channel", "@larksuiteoapi/node-sdk", "qrcode"):
            allowed(BASE, Path("node_modules") / module / "package.json")
        env = dict(
            os.environ,
            BANZI_LANG=language(),
            BANZI_ALLOW_GUESTS="1" if is_guest_enabled() else "0",
            BANZI_DESKTOP="1" if settings.desktop() else "0",
        )
        self.p = subprocess.Popen(
            ["node", str(BASE / "feishu.cjs")],
            cwd=BASE,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            for line in self.p.stdout:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if "id" in x:
                    q = self.pending.get(x["id"])
                    if q:
                        q.put(x)
                elif "type" in x:
                    self.events(x)
        finally:
            for q in list(self.pending.values()):
                q.put({})
            self.events(dict(type="offline"))

    def call(self, cmd, timeout=60, *, bind_wait=None, **kw):
        j = ticket()
        q = Queue()
        self.pending[j] = q
        try:
            with self.lock:
                self.p.stdin.write(
                    (json.dumps(dict(cmd=cmd, id=j, **kw)) + "\n").encode()
                )
                self.p.stdin.flush()
            r = (
                bind_wait.receive(q)
                if cmd == "bind" and bind_wait
                else q.get(timeout=timeout)
            )
            if cmd == "bind" and r.get("reason") == "QR_EXPIRED":
                raise Rejected("QR_EXPIRED")
            ensure("value" in r, "飞书未能核验当前状态")
            return r["value"]
        except (Empty, OSError):
            raise Unknown("飞书状态未知")
        finally:
            self.pending.pop(j, None)

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(4)
        except subprocess.TimeoutExpired:
            self.p.terminate()


def principal(a):
    return key("union", a)


def identify(app, event):
    if event["from"] == app["app"]["user_info"]["open_id"]:
        ensure(not event.get("union") or event["union"] == app["principal"])
        return principal(app["principal"])
    if re.fullmatch("on_[a-zA-Z0-9_-]+", event.get("union", "")):
        return principal(event["union"])
    return key("open", app["app"]["client_id"], event["from"])


def additional_owner(t, binding, pid):
    # A desktop team can already have several explicitly confirmed Feishu
    # accounts. Its other scanner IDs are valid across that team's apps.
    # The scanner of this app must always match its exact open_id.
    return (
        settings.desktop()
        and pid in t["owners"]
        and pid != principal(binding["principal"])
    )


# Original document names are display metadata, never staging paths.
DOCUMENT_SUFFIX = re.compile(
    r"\.(?:xlsx?|xlsm|xlsb|docx?|docm|pptx?|pptm|ppsx?|pdf|csv|tsv|txt|md|rtf|odt|ods|odp|wps|et|dps|json|xml|html?|srt|vtt|zip|7z|rar|tar|gz)",
    re.I | re.ASCII,
)
DEVICE_NAME = re.compile(
    r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])", re.I
)


def attachment_name(staged, names):
    name = names.get(staged) if isinstance(names, dict) else None
    ext = Path(staged).suffix
    if (
        not DOCUMENT_SUFFIX.fullmatch(ext)
        or not isinstance(name, str)
        or not 0 < len(name) <= 180
        or name != name.strip()
        or name.startswith(".")
        or re.search(r'[<>:"/\\|?*]', name)
        or any(
            unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") for ch in name
        )
        or DEVICE_NAME.fullmatch(name.partition(".")[0].rstrip())
        or Path(name).suffix.lower() != ext.lower()
        or len(name.encode("utf-16-le")) > 360
    ):
        return staged
    return name


def receive_files(c, stage, files, names):
    if not files:
        return []
    home = Path(c["cwd"]) / "附件"
    ensure(home.resolve(strict=True) == home and stage.resolve(strict=True) == stage)
    sources = {}
    for f in files:
        ensure(
            isinstance(f, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.[A-Za-z0-9]{1,12}", f)
            and not DEVICE_NAME.fullmatch(f.partition(".")[0])
            and f.lower() not in sources
        )
        sources[f.lower()] = allowed(stage, f)
    paths = []
    for source in sources.values():
        folder = home / ticket()
        folder.mkdir()
        target = folder / attachment_name(source.name, names)
        ensure(target.parent == folder and folder.resolve(strict=True) == folder)
        # Both locations are in the same workspace. Never overwrite a racing file.
        if os.name == "nt":
            source.rename(target)
        else:
            os.link(source, target)
            source.unlink()
        paths.append(target.relative_to(home).as_posix())
    return paths


def discard_duplicates(stage, files):
    """A live event and a history replay may stage two copies of one resource."""
    if not files or stage.resolve() != stage:
        return
    for f in files:
        if isinstance(f, str) and re.fullmatch(
            r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.[a-z0-9]{1,12}", f
        ):
            try:
                allowed(stage, f).unlink()
            except (OSError, Rejected):
                pass


MEDIA_ISSUES = {"deleted", "changed", "unverified"}


def media_check_fields(source):
    """The proof is produced by the receiving pipe. Never reconstruct it from a filename."""
    origin = source.get("origin") or source
    if origin.get("group") is True:
        keys = ("group", "groupProof", "botMention", "senderApp")
        return {k: origin[k] for k in keys if k in origin}
    if not source.get("files"):
        return {}
    fields = {"hasMedia": True}
    if "mediaProof" in origin:
        fields["mediaProof"] = origin["mediaProof"]
    return fields


COMM_PROTOCOL = 1


def comm_unit(bridge, module):
    """Bind verified code without opening a pipe or registering another listener."""
    implementation = getattr(module, "Bridge", None)
    if (getattr(module, "COMM_PROTOCOL", None) != COMM_PROTOCOL
            or not isinstance(implementation, type)
            or any(not callable(getattr(implementation, name, None))
                   for name in ("_dispatch", "receive", "_receive_group", "send", "ack", "access"))):
        raise ValueError("Incompatible communication protocol")
    # Construction must have no side effects. Share the dictionary itself so
    # replaced state (e.g. a pause token) is visible even to an older handler.
    view = object.__new__(implementation)
    view.__dict__ = bridge.__dict__
    return view


def _comm_entry(method):
    """Select one implementation per operation, including all nested calls."""
    @wraps(method)
    def call(self, *args, **kwargs):
        units = self.units
        if self is self._transport and units is not None:
            view = units.current.comm
            if view is self or view.__dict__ is not self.__dict__:
                raise RuntimeError("Wrong communication transport")
            return getattr(view, method.__name__)(*args, **kwargs)
        return method(self, *args, **kwargs)

    return call


class Bridge:
    UPDATE_TIMEOUT = 2.0

    def __init__(self, team, d, pipe=Pipe):
        self._transport = self
        self.units = None
        self.team = team
        self.d = d
        self.s = d.s
        self.pipe = pipe
        self.pipes = {}
        self.status = {}
        self._room_access = {}
        self.inbox = Queue()
        self._media_due = {}
        self.tickets = {}
        self.name_queue = Queue()
        self.name_due = {}
        self.list_due = {}
        self.d.sender = self.send
        self.d.report_bridge = self
        self.d.check = self.access
        self.d.ack = self.ack
        self._paused = None
        self._resuming = []
        self._update_dirty = threading.Event()
        self.stopping = threading.Event()

    def busy_for_update(self):
        # Never wait on a current change of binding, thread or profile.
        if settings.desktop() or not self.s.lock.acquire(blocking=False):
            return True
        try:
            t = self.team.get()
            pipes = self.pipes.copy()
            # unfinished_tasks includes the interval from get() through the
            # directory lookup and durable insertion of either msg: or hold:.
            return bool(
                self.inbox.unfinished_tasks or self.name_queue.unfinished_tasks or self._media_due
                or self.tickets or t["pending"] or set(t["apps"]) != set(pipes)
                or any(th.is_alive() for th in self._resuming)
                or (self._paused and (
                    self._update_dirty.is_set() or self._paused[0] != pipes
                ))
                or any(
                    p.pending or p.p.poll() is not None
                    or self.status.get(mid, {}).get("state") != "已连接"
                    for mid, p in pipes.items()
                )
            )
        except Exception:
            return True
        finally:
            self.s.lock.release()

    def _pause_pipe(self, mid, pipe, ready, release):
        # Use the same worker to cancel a pause whose acknowledgement was
        # lost or delayed. A resume must never overtake its own pause.
        try:
            held = pipe.call("pauseInbound", timeout=self.UPDATE_TIMEOUT)
            ready.put(held.get("paused") is True)
        except Exception:
            ready.put(False)
        release.wait()
        if self.stopping.is_set() or self.pipes.get(mid) is not pipe:
            return
        try:
            ensure(pipe.call("resumeInbound", timeout=20).get("resumed") is True)
        except Exception:
            # The existing connection runner will re-open this exact binding
            # and recover with fresh cursors if the SDK failed to reconnect.
            if self.pipes.get(mid) is pipe:
                self.status[mid] = dict(state="连接中断，离线消息可能不全")
                pipe.close()

    def pause_for_update(self):
        """Called by the standalone updater after it has gated new web writes."""
        if self._paused or self.busy_for_update():
            return False
        pipes = self.pipes.copy()
        ready, release, workers = Queue(), threading.Event(), []
        self._update_dirty.clear()
        self._paused = (pipes, release, workers)
        deadline = time.monotonic() + self.UPDATE_TIMEOUT
        ok = False
        try:
            for mid, pipe in pipes.items():
                th = threading.Thread(
                    target=self._pause_pipe, args=(mid, pipe, ready, release), daemon=True
                )
                th.start()
                workers.append(th)
            for _ in workers:
                if not ready.get(timeout=max(0, deadline - time.monotonic())):
                    return False
            if pipes:
                # Each pipe's stdout reader queued all preceding events before
                # resolving pauseInbound. Wait for the consumer, not empty().
                barrier = threading.Event()
                self.inbox.put(barrier)
                if not barrier.wait(max(0, deadline - time.monotonic())):
                    return False
            ok = not release.is_set() and not self.busy_for_update()
            return ok
        except (Empty, RuntimeError):
            return False
        finally:
            if not ok:
                self.resume_after_update()

    def resume_after_update(self):
        if self._paused:
            _, release, self._resuming = self._paused
            self._paused = None
            release.set()

    @_comm_entry
    def request_names(self, mid, a):
        # Coalesce owner page polls. Only this worker does directory I/O.
        if not a or mid not in self.pipes:
            return
        with self.s.lock:
            now = time.monotonic()
            if self.list_due.get(a["version"], 0) > now:
                return
            self.list_due[a["version"]] = now + 120
            self.name_queue.put((mid, a["version"], None))

    def name_worker(self):
        while True:
            item = self.name_queue.get()
            try:
                if item is None:
                    return
                mid, version, d = item
                if d is None:
                    for k in self.s.keys("dialog:" + version + ":"):
                        record = self.s.get(k)
                        if record:
                            self.name_queue.put((mid, version, record))
                    self.sync_owner_name(mid, version)
                else:
                    self.sync_name(mid, version, d)
            except Exception:
                # Optional metadata must never block a reply or clear a saved name.
                continue
            finally:
                self.name_queue.task_done()

    @_comm_entry
    def sync_owner_name(self, mid, version):
        t = self.team.get()
        a = t["apps"].get(mid)
        p = self.pipes.get(mid)
        if (
            not p
            or not a
            or a["version"] != version
            or t["members"][mid].get("retired")
        ):
            return
        pid = principal(a["principal"])
        token = ("owner", pid)
        if pid not in t["owners"] or self.name_due.get(token, 0) > time.monotonic():
            return
        result = p.call("ownerName", timeout=12)
        name = sender_name(result.get("name"))
        if not name or result.get("from") != a["app"]["user_info"]["open_id"]:
            return
        with self.s.lock:
            live = self.team.get()
            if (
                self.pipes.get(mid) != p
                or live["apps"].get(mid) != a
                or pid not in live["owners"]
                or live["members"][mid].get("retired")
            ):
                return
            cache = "owner-name:" + pid
            if self.s.get(cache) != name:
                self.s.put(cache, name)
            self.name_due[token] = time.monotonic() + 3600

    @_comm_entry
    def sync_name(self, mid, version, d):
        if not is_guest_enabled():
            return
        sender = d["from"]
        cid = d["cid"]
        token = (mid, version, sender)
        if cid == "owner:" + mid or self.name_due.get(token, 0) > time.monotonic():
            return
        p = self.pipes.get(mid)
        if not p:
            return

        def target(t):
            a = t["apps"].get(mid)
            c = t["chats"].get(cid)
            if (
                not a
                or a["version"] != version
                or self.pipes.get(mid) != p
                or not c
                or not c.get("thread")
                or cid in t["revoked"]
                or c["member"] != mid
                or t["members"][mid].get("retired")
            ):
                return
            uid = identify(a, d)
            if uid in t["owners"] or c["uid"] != uid or cid != uid + ":" + mid:
                return
            person = t["people"].get(uid)
            if person and person.get(mid) == sender:
                return person

        before = target(self.team.get())
        if before is None:
            return
        self.name_due[token] = time.monotonic() + 120
        # Directory visibility alone does not identify personal accounts.
        # The original direct message may prove access just for this lookup.
        evidence = {"from": sender}
        message = d.get("message") or d.get("nameMessage")
        if message:
            evidence.update(message=message, chat=d["chat"], at=d["at"])
        result = p.call("displayName", timeout=15, **evidence)
        name = sender_name(result.get("name"))
        if not name or result.get("from") != sender:
            return
        # Unbinding, revocation, or newer metadata may have arrived during the lookup.
        with self.s.lock:
            t = self.team.get()
            person = target(t)
            if person is None or person.get("name") != before.get("name"):
                return
            if person.get("name") != name:
                person["name"] = name
                self.team.save(t)
                if getattr(self.team, "local_sidebar", None):
                    self.team.local_sidebar.wake.set()
        # Existing desktop projects can still carry an old placeholder, even
        # when the web label already matches. Keep desktop I/O outside the lock.
        if settings.desktop() and not self.team.mockapi:
            from sidebar import verified

            def still_bound(latest):
                return (target(latest) or {}).get("name") == name and all(
                    latest["chats"][cid].get(k) == t["chats"][cid].get(k)
                    for k in ("thread", "project", "cwd")
                )

            verified(self.team, [cid], name_guard=still_bound)
        self.name_due[token] = time.monotonic() + 3600

    def start_pair(self, mid):
        with self.s.lock:
            t = self.team.get()
            m = self.team.member(t, mid)
            ensure(
                mid not in t["apps"]
                and mid not in t["pending"]
                and mid not in self.tickets,
                "请先核对已有绑定",
            )
            version = ticket()
            self.tickets[mid] = version
            self.status[mid] = {"state": "正在申请二维码"}

        def pair():
            wait = _BindWait(lambda: self.tickets.get(mid) == version)

            def event(x):
                with self.s.lock:
                    if wait.active() and (state := wait.event(x)):
                        self.status[mid] = state

            p = None
            try:
                p = self.pipe(event)
                a = next(x for x in self.team.avatars if x["no"] == m["avatar"])
                preset = app_preset(m, a)
                r = p.call("bind", bind_wait=wait, preset=preset)
                with self.s.lock:
                    if self.tickets.get(mid) == version:
                        self.offer(mid, r, version)
            except Exception as exc:
                with self.s.lock:
                    if self.tickets.get(mid) == version:
                        self.status[mid] = {"state": wait.failure(exc)}
            finally:
                with self.s.lock:
                    if self.tickets.get(mid) == version:
                        self.tickets.pop(mid, None)
                if p:
                    p.close()

        threading.Thread(target=pair, daemon=True).start()

    def offer(self, mid, r, version):
        t = self.team.get()
        self.team.member(t, mid)
        ensure(
            mid not in t["apps"]
            and all(
                a["app"]["client_id"] != r["app"]["client_id"]
                for a in t["apps"].values()
            )
        )
        ensure(re.fullmatch("on_[a-zA-Z0-9_-]+", r["principal"]))
        r = dict(r, version=version, expires=time.time() + 300)
        if t["owners"] and principal(r["principal"]) not in t["owners"]:
            t["pending"][mid] = r
            self.team.save(t)
            self.status[mid] = {"state": "请班长确认新增身份"}
            return
        self.activate(t, mid, r)

    def activate(self, t, mid, r):
        pid = principal(r["principal"])
        ensure(
            mid not in t["apps"]
            and all(
                a["app"]["client_id"] != r["app"]["client_id"]
                for a in t["apps"].values()
            )
        )
        if pid not in t["owners"]:
            for cid, c in list(t["chats"].items()):
                if c["uid"] == pid:
                    self.revoke(t, cid)
                    import dialogs
                    for chat in dialogs.all_chats(self.team, c):
                        self.team.client(c).call("thread/archive", threadId=chat["thread"])
                    t["archived"].append(t["chats"].pop(cid))
            t["owners"].append(pid)
        t["apps"][mid] = r
        t["pending"].pop(mid, None)
        self.team.save(t)
        self.connect(mid, r)

    def confirm(self, mid, token, role):
        with self.s.lock:
            t = self.team.get()
            r = t["pending"].get(mid)
            ensure(
                role == "owner"
                and r
                and secrets.compare_digest(r["version"], token)
                and t["owners"]
            )
            if r["expires"] <= time.time():
                self.cancel(mid)
                raise Rejected("确认已过期")
            p = self.pipe(lambda x: None)
            try:
                ensure(
                    r["principal"] == p.call("verify", app=r["app"])["principal"]
                    and r["expires"] > time.time()
                )
            finally:
                p.close()
            self.activate(t, mid, r)

    def cancel(self, mid):
        with self.s.lock:
            self.tickets.pop(mid, None)
            t = self.team.get()
            t["pending"].pop(mid, None)
            self.team.save(t)
            self.status.pop(mid, None)

    def unbind(self, mid):
        with self.s.lock:
            t = self.team.get()
            ensure(mid in t["apps"])
            t["apps"].pop(mid)
            self.team.save(t)
            if not settings.desktop():
                from extensions import sync_local_guest
                for chat in t["chats"].values():
                    if chat["member"] == mid and chat["uid"] != "owner":
                        sync_local_guest(self.team, chat)
            p = self.pipes.pop(mid, None)
            self.status.pop(mid, None)
            self._room_access.pop(mid, None)
        if p:
            p.close()

    def revoke(self, t, cid):
        if cid not in t["revoked"]:
            t["revoked"].append(cid)
        self.s.put("direct:" + cid, None)
        if t["chats"].get(cid, {}).get("group"):
            self.s.put("group-turn:" + cid, None)
        self.team.save(t)
        self.d.stop(cid)
        c = t["chats"].get(cid)
        if c and c["uid"] != "owner" and not settings.desktop():
            from extensions import sync_local_guest
            sync_local_guest(self.team, c)
        if c and c.get("thread"):
            if c.get("verifiedProfile"):
                for prefix in ("readgrant:", "webgrant:", "webtab:"):
                    self.s.put(prefix + c["verifiedProfile"], None)
                if settings.desktop():
                    self.s.put("desktop-proof:" + cid, None)
            api = self.team.client(c)
            import dialogs
            for chat in dialogs.all_chats(self.team, c):
                for turn in api.read(chat)["turns"]:
                    if turn["status"] == "inProgress":
                        api.call("turn/interrupt", threadId=chat["thread"], turnId=turn["id"])

    @_comm_entry
    def info(self, mid):
        with self.s.lock:
            t = self.team.get()
            r = t["pending"].get(mid)
            if r and r["expires"] <= time.time():
                self.cancel(mid)
                r = None
            info = dict(
                self.status.get(mid, {"state": "未绑定"}),
                bound=mid in t["apps"],
                pending=r["version"] if r else None,
                waiting=mid in self.tickets,
            )
            if t["members"].get(mid, {}).get("roomManagement") is True:
                version, state = self._room_access.get(mid, (None, "checking"))
                info["roomAccess"] = ("requested" if not info["bound"] else
                                      state if version == t["apps"][mid]["version"] else "checking")
            # Stop showing an expired image. Keep the valid binding attempt
            # alive for a scan that arrived just before its polling deadline.
            if info.get("qr") and info["qrExpiresAt"] <= time.time() * 1000:
                info.pop("qr")
                info.update(qrExpired=True, state="二维码已过期，正在核验扫码结果")
            return info

    @_comm_entry
    def dialogues(self, mid, a):
        t = self.team.get()
        results = []
        for k in self.s.keys("dialog:" + a["version"] + ":"):
            d = self.s.get(k)
            if (
                permitted_sender(a, d["from"])
                and d["cid"] not in t["revoked"]
                and d["cid"] in t["chats"]
                and t["chats"][d["cid"]]["member"] == mid
                and d["at"] > 0
            ):
                d["seen"] = [
                    b["origin"]["message"]
                    for b in self.d.batch(d["cid"])
                    if b["origin"]
                    and b["origin"]["version"] == a["version"]
                    and b["origin"]["chat"] == d["chat"]
                    and b["origin"]["from"] == d["from"]
                ]
                results.append(d)
        return results

    @_comm_entry
    def reconnected(self, mid, a, p):
        # Run on the inbox thread. The pipe reader must remain free to resolve
        # pending calls and must never wait for a database lock.
        if self.pipes.get(mid) != p or self.team.get()["apps"].get(mid) != a:
            return
        self.status[mid] = dict(state="已连接")
        try:
            p.call("recover", timeout=10, dialogues=self.dialogues(mid, a))
            self.request_names(mid, a)
        except (Rejected, Unknown, OSError, KeyError):
            if self.pipes.get(mid) == p:
                self.status[mid] = dict(state="已连接，历史消息补收不完整")

    def _check_room_grants(self, mid, a):
        import plan_reports

        def current(t):
            m = t["members"].get(mid) or {}
            return (not self.stopping.is_set() and m.get("roomManagement") is True
                    and m.get("ready") and not m.get("retired") and t["apps"].get(mid) == a)

        if not current(self.team.get()):
            return
        try:
            state = _room_grants(a["app"])
        except (OSError, Unknown, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
            state = "unknown"
        with self.s.lock:
            t = self.team.get()
            if not current(t):
                return
            self._room_access[mid] = (a["version"], state)
            if state != "pending":
                return state
            # Reuse the verified lead DM route. A report recipient or a second
            # scanner is not the lead. Reserve before sending, even across restarts.
            chat = t["chats"].get("owner:" + mid)
            slot = "room-review:" + key(mid, a["version"], a["app"]["client_id"])
            if not chat or self.s.get(slot):
                return state
            dest = plan_reports._route_approval(self, chat)
            if not dest:
                return state
            via, pin, pipe, proof, to, name = dest
            if (not current(self.team.get()) or self.pipes.get(via) is not pipe
                    or plan_reports._approval_pin(self, self.team.get(), chat, via) != pin):
                return state
            self.s.put(slot, "attempted")
        text = tr(f"「{name}」的飞书应用有版本待审核，建群和邀请权限尚未全部生效。请联系管理员审核，班子会自动复核，无需重新扫码。",
                  f"The Feishu app for {name} is under review. Group permissions are not fully active. "
                  "Please ask an administrator to review it. Banzi will recheck automatically. No new scan is needed.")
        try:
            result = pipe.call("send", timeout=35, to=to, planOwner=proof, token=key(slot)[:32], text=text)
            if result.get("state") == "飞书已接受" and result.get("receipt"):
                self.s.put(slot, "accepted")
        except (OSError, Rejected, Unknown):
            pass
        return state

    def _watch_room_grants(self, mid, a):
        # One worker per opted-in binding. No network access on the UI or inbox
        # threads. Stop when active, unbound, retired or shutting down.
        delay = 10
        while not self.stopping.is_set():
            if not self._paused:
                state = self._check_room_grants(mid, a)
                if state in (None, "ready"):
                    return
            if self.stopping.wait(delay):
                return
            delay = min(delay * 3, 3600)

    def connect(self, mid, a):
        # A new binding must not keep a version's request handlers alive
        # for the lifetime of the Feishu connection.
        if self is not self._transport:
            return self._transport.connect(mid, a)
        self.status[mid] = dict(state="连接中")
        if self.team.get()["members"].get(mid, {}).get("roomManagement") is True:
            threading.Thread(target=self._watch_room_grants, args=(mid, a),
                             name="feishu-room-grants", daemon=True).start()

        def runner():
            while not self.stopping.is_set() and self.team.get()["apps"].get(mid) == a:
                p = None

                def event(x):
                    if self.pipes.get(mid) != p:
                        return
                    if self._paused:
                        self._update_dirty.set()
                    if x["type"] == "updateActivity":
                        return
                    if x["type"] == "in":
                        self.inbox.put((mid, a, x))
                    elif x["type"] == "reconnected":
                        self.inbox.put((mid, a, {"type": "reconnected", "pipe": p}))
                    elif x["type"] == "failure" and x.get("reason") in (
                        "mediaDenied",
                        "mediaTooLarge",
                    ):
                        self.status[mid] = dict(
                            state="缺少消息附件读取权限"
                            if x["reason"] == "mediaDenied"
                            else "接收的附件超过 100 MB"
                        )
                    else:
                        self.status[mid] = dict(
                            state={
                                "online": "已连接",
                                "offline": "连接中断，离线消息可能不全",
                                "incomplete": "已连接，历史消息补收不完整",
                                "failure": "收到未能核验的消息或附件",
                            }.get(x["type"], "连接中")
                        )

                try:
                    path = self.s.root / "接收" / a["version"]
                    path.mkdir(parents=True, exist_ok=True)
                    p = self.pipe(event)
                    self.pipes[mid] = p
                    p.call(
                        "connect",
                        stage=str(path),
                        principal=a["principal"],
                        app=a["app"],
                        dialogues=self.dialogues(mid, a),
                    )
                    if self.pipes.get(mid) == p:
                        self.status[mid] = dict(state="已连接")
                        self.request_names(mid, a)
                    p.p.wait()
                except Exception:
                    if p:
                        p.close()
                if self.pipes.get(mid) == p:
                    self.status[mid] = dict(state="连接失败，离线消息可能不全")
                self.stopping.wait(12)

        threading.Thread(target=runner, daemon=True).start()

    def stop(self):
        self.stopping.set()
        if self._paused:
            self._paused[1].set()
        self.name_queue.put(None)
        self.inbox.put(threading.Event())

    def listener(self):
        names = threading.Thread(target=self.name_worker, daemon=True)
        names.start()
        # A quoted video may take seconds to arrive. Keep DMs and other
        # rooms moving, but never overtake another event from the same room.
        lanes = [Queue() for _ in range(4)]
        workers = [threading.Thread(target=self._room_worker, args=(q,), daemon=True)
                   for q in lanes]
        for worker in workers:
            worker.start()
        for mid, a in self.team.get()["apps"].items():
            self.connect(mid, a)
        for k in self.s.keys("media-pending:"):
            item = self.s.get(k)
            if item:
                self._media_due[k] = item["due"]
        while not self.stopping.is_set():
            try:
                self._retry_media()
            except Exception:
                logging.getLogger(__name__).warning("Feishu media check interrupted")
                self.stopping.wait(1)
            try:
                self._consume(lanes)
            except Exception:
                # One broken event must not disconnect all private chats.
                logging.getLogger(__name__).warning("Feishu inbox interrupted")
                self.stopping.wait(1)
        for lane in lanes:
            lane.put(None)
        for worker in workers:
            worker.join()
        names.join()

    def _room_worker(self, lane):
        while (item := lane.get()) is not None:
            try:
                self._dispatch(*item)
            except Exception:
                logging.getLogger(__name__).warning("Feishu room event interrupted")
            finally:
                # Keep the updater fenced until acceptance or a durable retry.
                self.inbox.task_done()

    @_comm_entry
    def _retry_media(self):
        # The initial access check precedes chat creation. Persist transient
        # failures until the original pipe can verify them, without keeping
        # other members waiting in the inbox or granting an unverified DM.
        now = time.time()
        for k, due in list(self._media_due.items()):
            if due > now:
                continue
            with self.s.lock:
                row = self.s.get(k)
                if not row:
                    self._media_due.pop(k, None)
                    continue
                mid, version, event = row["mid"], row["version"], row["event"]
                app = self.team.get()["apps"].get(mid)
                if not app or app["version"] != version:
                    discard_duplicates(self.s.root / "接收" / version, event["files"])
                elif mid not in self.pipes and now < row["expires"]:
                    self._media_due[k] = now + 2
                    continue
                elif now >= row["expires"]:
                    self._reject_media(mid, version, event, "unavailable")
                else:
                    self._media_due.pop(k, None)
                    self.inbox.put((mid, app, event))
                    continue
                self._media_due.pop(k, None)
                self.s.put(k, None)

    @_comm_entry
    def _reject_media(self, mid, version, event, reason):
        k = "media-rejected:" + key(mid, version, event["message"])
        self.s.put(k, dict(reason=reason, created=time.time()))
        self.status.setdefault(mid, dict(state="已连接"))["mediaWarning"] = tr(
            "有群消息未通过核验，未提交。", "A group message failed verification and was not submitted."
        ) if event.get("group") else tr(
            "有附件未通过核验，未提交。", "An attachment could not be verified and was not submitted."
        )
        discard_duplicates(self.s.root / "接收" / version, event["files"])

    def _consume(self, lanes=None):
        try:
            item = self.inbox.get(timeout=1 if lanes or self._media_due else None)
        except Empty:
            return
        assigned = False
        try:
            if isinstance(item, threading.Event):
                return
            if self._paused:
                self._update_dirty.set()
            mid, a, x = item
            if x["type"] == "reconnected":
                self.reconnected(mid, a, x["pipe"])
                return
            if lanes and x.get("group") is True:
                index = int(key(mid, a["version"], x.get("chat"))[:8], 16) % len(lanes)
                lanes[index].put(item)
                assigned = True
            else:
                self._dispatch(mid, a, x)
        finally:
            if not assigned:
                self.inbox.task_done()
            if isinstance(item, threading.Event):
                item.set()

    @_comm_entry
    def _dispatch(self, mid, a, x):
        try:
            self.receive(mid, a, x)
        except Exception as exc:
            logging.getLogger(__name__).warning("Feishu event held (%s)", type(exc).__name__)
            self.s.put(
                "hold:" + key(mid, x["message"]),
                dict(mid=mid, event=x, version=a["version"]),
            )
            self.status[mid] = dict(state="消息待核验，请检查飞书连接")
        if x.get("files") or x.get("group"):
            k = "media-pending:" + key(mid, a["version"], x["message"])
            with self.s.lock:
                if k not in self._media_due and (self.s.get(k) or {}).get("event") == x:
                    self.s.put(k, None)

    @_comm_entry
    def recover_direct(self, mid, handle):
        # Management can select a stored event, never supply a new recipient or body.
        with self.s.lock:
            ensure(
                isinstance(handle, str) and re.fullmatch("hold:[0-9a-f]{64}", handle)
            )
            held = self.s.get(handle)
            t = self.team.get()
            a = t["apps"].get(mid)
            ensure(
                a and held and held["mid"] == mid and held["version"] == a["version"]
            )
            x = held["event"]
            ensure(not x.get("group") and "groupProof" not in x)
            ensure(x["type"] == "in" and handle == "hold:" + key(mid, x["message"]))
            uid = identify(a, x)
            cid = uid + ":" + mid
            ensure(uid not in t["owners"] and cid not in t["revoked"])
            rid = "msg:" + key(cid, "飞书", x["message"])
            existing = self.s.get(rid)
            if not existing:
                ensure(
                    not any(
                        b["status"]
                        in ("排队", "提交中", "交付中", "插话", "已提交", "核实中")
                        for b in self.d.batch(cid)
                    ),
                    "此人的上一条消息还在处理中",
                )
                self.receive(mid, a, x)
                existing = self.s.get(rid)
            ensure(
                existing
                and existing["cid"] == cid
                and existing["origin"]["version"] == a["version"]
                and all(
                    existing["origin"][k] == x[k] for k in ("chat", "from", "message")
                )
            )
            self.s.put(handle, None)
            if self.status.get(mid, {}).get("state", "").startswith(
                "消息待核验"
            ) and not any(
                h and h.get("mid") == mid and h.get("version") == a["version"]
                for h in (self.s.get(k) for k in self.s.keys("hold:"))
            ):
                self.status[mid] = dict(state="已连接")
            return dict(status=existing["status"])

    @_comm_entry
    def _receive_group(self, mid, a, x):
        # A group is a separate guest workspace, even when the sender scanned
        # the pairing code. Never derive a DM, an owner or a contact from it.
        version, room = a["version"], x["chat"]
        stage = self.s.root / "接收" / version
        ensure(x.get("group") is True and isinstance(room, str)
               and re.fullmatch(r"oc_[\w-]{1,128}", room))
        ensure("senderApp" not in x and ("botMention" not in x or x["botMention"] is True))
        uid = group_uid(mid, version, room)
        cid = uid + ":" + mid
        origin = dict(group_fields(x), version=version, person=uid)
        rid = "msg:" + key(cid, "飞书", x["message"])
        token = key(mid, version, x["message"])
        slot = "media-pending:" + token
        retry = self.s.get(slot)
        if retry and retry["event"] != x:
            discard_duplicates(stage, [f for f in x["files"] if f not in retry["event"]["files"]])
            return

        def blocked(t):
            return (not is_guest_enabled() or not permitted_sender(a, x["from"])
                    or uid in t["owners"] or cid in t["revoked"]
                    or t["apps"].get(mid) != a or self.s.get(rid)
                    or self.s.get("media-rejected:" + token))

        if blocked(self.team.get()):
            discard_duplicates(stage, x["files"])
            return
        pipe = self.pipes.get(mid)
        fields = group_fields(origin)
        if x.get("groupQuote"):
            fields["groupQuote"] = x["groupQuote"]
        try:
            result = (pipe.call("access", timeout=45, includeName=True, **fields)
                      if pipe else {})
        except (Unknown, Rejected, OSError):
            result = {}
        # Only trust the receiving transport's response to this exact mention.
        # Do not persist supplemental staging paths in the replayable event.
        extras = result.get("groupFiles") or []
        ensure(isinstance(extras, list) and len(set(extras)) == len(extras) and all(
            isinstance(f, str) and re.fullmatch(
                r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.[a-z0-9]{1,12}", f
            ) and f not in x["files"] for f in extras))
        with ExitStack() as cleanup, self.s.lock:
            # Files accepted by receive_files have already left staging.
            cleanup.callback(discard_duplicates, stage, extras)
            t = self.team.get()
            if blocked(t):
                discard_duplicates(stage, x["files"])
                return
            if pipe is not self.pipes.get(mid) or result.get("ok") is None:
                now = time.time()
                retry = retry or dict(mid=mid, version=version, event=x, attempts=0, expires=now + 180)
                if retry["attempts"] < 3 and now < retry["expires"]:
                    retry["attempts"] += 1
                    retry["due"] = now + 4 ** retry["attempts"]
                    self.s.put(slot, retry)
                    self._media_due[slot] = retry["due"]
                    return
                self._reject_media(mid, version, x, "unavailable")
                return
            if result.get("ok") is not True or result.get("group") is not True:
                self._reject_media(mid, version, x, "unverified")
                return
            peer = None
            if x.get("botMention"):
                peer = group_peer(t, mid, result.get("senderApp"))
                pinned = result.get("groupProof")
                if not peer or not isinstance(pinned, str) or not re.fullmatch("[0-9a-f]{64}", pinned):
                    discard_duplicates(stage, x["files"])
                    return
                origin.update(senderApp=result["senderApp"], groupProof=pinned)
            elif "senderApp" in result:
                discard_duplicates(stage, x["files"])
                return
            m = self.team.member(t, mid)
            room_info = t["people"].setdefault(uid, dict(
                group=True, name="", member=mid, binding=version, room=room))
            ensure(group_record(t, uid) and group_origin(t, dict(
                uid=uid, member=mid, group=True), origin))
            title = sender_name(x.get("groupName"))
            if title and title != room_info["name"]:
                room_info["name"] = title
                if cid in t["chats"] and settings.desktop():
                    self.s.put("sidebar:pending", True)
                if getattr(self.team, "local_sidebar", None):
                    self.team.local_sidebar.wake.set()
            if peer:
                origin["speaker"] = tr("机器人 · ", "Bot · ") + sender_name(peer["name"])
            else:
                speakers = room_info.setdefault("speakers", {})
                number = speakers.setdefault(key(x["from"]), len(speakers) + 1)
                name = sender_name(result.get("name")) if result.get("from") == x["from"] else ""
                origin["speaker"] = name or tr(f"班友 {number:02d}", f"Teammate {number:02d}")
            self.team.save(t)
            c = self.team.chat(t, m, uid)
            ensure(group_origin(t, c, origin))
            if c.get("verifiedProfile"):
                from extensions import sync_access
                sync_access(self.team, c)
            source = result.get("groupFileSource")
            ensure(not extras or (not x["files"] and source in ("quoted", "recent")))
            if extras:
                paths = receive_files(c, stage, extras, result.get("groupFileNames"))
            else:
                paths = receive_files(c, stage, x["files"], x.get("fileNames"))
            # Only the reply from this verified pipe can supply background.
            # Do not take it from the event, a direct chat or a later send.
            text = x["text"]
            if x.get("mentionOnly") is True and not x.get("parent_id"):
                if not paths:
                    origin["mentionOnly"] = True
                elif extras and source == "recent" and not peer:
                    text = tr("[单独 @，附本人发送的附件]", "[Mention with the sender's attachments]")
            self.d.accept(c, x["message"], text, paths, "飞书", origin,
                          group_context=result.get("groupContext"),
                          group_quote=result.get("groupQuoteIssue") or result.get("groupQuoteText"),
                          group_source=source if extras else None,
                          group_issue=result.get("groupFileIssue"))

    @_comm_entry
    def receive(self, mid, a, x):
        # Directory requests and direct-message verification can block. Do not
        # hold the store lock across them. Revalidate the app, identity and
        # conversation after returning from the network.
        t = self.team.get()
        ensure(t["apps"].get(mid) == a)
        if any(k in x for k in ("group", "groupProof", "groupName", "botMention", "senderApp")):
            return self._receive_group(mid, a, x)
        if not permitted_sender(a, x["from"]):
            return
        pid = identify(a, x)
        scanner = x["from"] == a["app"]["user_info"]["open_id"]
        owner = scanner or additional_owner(t, a, pid)
        uid = "owner" if owner else pid
        cid = uid + ":" + mid
        stage = self.s.root / "接收" / a["version"]
        rid = "msg:" + key(cid, "飞书", x["message"])
        rejected = "media-rejected:" + key(mid, a["version"], x["message"])
        waiting = "media-pending:" + key(mid, a["version"], x["message"])
        retry = self.s.get(waiting) if x["files"] else None
        if retry and retry["event"] != x:
            discard_duplicates(stage, [f for f in x["files"] if f not in retry["event"]["files"]])
            return
        if cid in t["revoked"] or self.s.get(rid) or self.s.get(rejected):
            discard_duplicates(stage, x["files"])
            return
        if (scanner and pid in t["owners"] and x.get("type") == "in"
                and x["files"] == [] and "mediaProof" not in x):
            # Only the verified scanner's DM can answer a pending approval.
            # Catch-up can omit parent_id. The control handler consumes stale
            # choices too, so they never become prompts for the current task.
            import plan_reports
            if plan_reports.receive(self, mid, a, x):
                return
        if not owner:
            ensure(pid not in t["owners"])
            first = cid not in t["chats"] and not sender_name(
                t["people"].get(uid, {}).get("name")
            )
            p = self.pipes[mid]
            for attempt in range(2):
                try:
                    access = p.call(
                        "access",
                        timeout=12,
                        includeName=first,
                        **media_check_fields(x),
                        **{k: x.get(k) for k in ("from", "chat", "message", "at")},
                    )
                    if x["files"] and access.get("mediaIssue") in MEDIA_ISSUES:
                        break
                    ensure(type(access.get("ok")) is bool, "分享状态待核验")
                    break
                except (Rejected, Unknown, OSError):
                    if self.pipes.get(mid) is not p or (attempt and not x["files"]):
                        raise
                    if attempt:
                        access = dict(ok=None, mediaIssue="unavailable")
        with self.s.lock:
            t = self.team.get()
            ensure(t["apps"].get(mid) == a)
            if (
                not permitted_sender(a, x["from"])
                or cid in t["revoked"]
                or self.s.get(rid) or self.s.get(rejected)
            ):
                discard_duplicates(stage, x["files"])
                return
            if owner:
                ensure(pid in t["owners"] and (scanner or additional_owner(t, a, pid)))
            else:
                ensure(pid not in t["owners"] and self.pipes.get(mid) is p)
                if x["files"] and access.get("mediaIssue"):
                    # An unverified first contact must never open a chat, revoke
                    # another DM, trigger a reply, or block the entire inbox.
                    issue = access["mediaIssue"]
                    if issue == "unavailable":
                        now = time.time()
                        retry = retry or dict(mid=mid, version=a["version"], event=x,
                                              attempts=0, expires=now + 180)
                        if retry["attempts"] < 3 and now < retry["expires"]:
                            retry["attempts"] += 1
                            retry["due"] = now + 4 ** retry["attempts"]
                            self.s.put(waiting, retry)
                            self._media_due[waiting] = retry["due"]
                            return
                    self._reject_media(mid, a["version"], x, issue)
                    return
                if access["ok"] is False:
                    discard_duplicates(stage, x["files"])
                    self.revoke(t, cid)
                    return
                person = t["people"].setdefault(uid, dict(name=""))
                name = (
                    sender_name(access.get("name"))
                    if first and access.get("from") == x["from"]
                    else ""
                )
                name = name or sender_name(x.get("name"))
                if name and person.get("name") != name:
                    person["name"] = name
                    if getattr(self.team, "local_sidebar", None):
                        self.team.local_sidebar.wake.set()
                person[mid] = x["from"]
                self.team.save(t)
            m = self.team.member(t, mid)
            c = self.team.chat(t, m, uid)
            if not owner and c.get("verifiedProfile"):
                from extensions import sync_access
                sync_access(self.team, c)
            origin = {
                "version": a["version"],
                "person": uid,
                **{k: x[k] for k in ("from", "chat", "message")},
            }
            external = not owner and access.get("direct") is True
            if external or (owner and not scanner) or x["files"]:
                origin["at"] = x["at"]
            if x["files"] and "mediaProof" in x:
                origin["mediaProof"] = x["mediaProof"]
            for field in ("parent_id", "root_id"):
                if isinstance(x.get(field), str) and re.fullmatch(r"om_[\w-]{1,128}", x[field]):
                    origin[field] = x[field]
            paths = receive_files(c, stage, x["files"], x.get("fileNames"))
            self.d.accept(c, x["message"], x["text"], paths, "飞书", origin)
            if external:
                slot = "direct:" + c["cid"]
                last = self.s.get(slot) or {}
                if (
                    last.get("version") != a["version"]
                    or last.get("thread") != c["thread"]
                    or last.get("at", 0) <= x["at"]
                ):
                    self.s.put(slot, dict(origin, thread=c["thread"]))
            k = "dialog:" + a["version"] + ":" + key(x["chat"], x["from"])
            dialog = dict(
                cid=c["cid"],
                **{k: x.get(k, "") for k in ("from", "chat", "union", "at")},
            )
            if external or (owner and not scanner):
                dialog["message"] = x["message"]
            elif not owner:
                # Keep a verified lookup reference without granting DM-based recovery.
                dialog["nameMessage"] = x["message"]
            if (x.get("at") or 0) > self.s.get(k, {}).get("at", 0):
                self.s.put(k, dialog)
            if uid != "owner":
                self.name_queue.put((mid, a["version"], dialog))

    @_comm_entry
    def destination(self, b):
        """Pin a reply to its original binding, sender, session and transport."""
        with self.s.lock:
            t = self.team.get()
            c = t["chats"].get(b.get("cid"))
            if not c or not b.get("origin"):
                return
            mid = c["member"]
            p = self.pipes.get(mid)
            sender = b["origin"].get("from")
            a = t["apps"].get(mid)
            if not p or not permitted_sender(a, sender) or not a.get("version"):
                return
            if not self.d.valid(t, b):
                return
            if c.get("group"):
                if group_origin(t, c, b["origin"]):
                    return mid, p
                return
            expected = (
                a["app"]["user_info"]["open_id"]
                if c["uid"] == "owner"
                else t["people"].get(c["uid"], {}).get(mid)
            )
            if sender == expected:
                if (
                    c["uid"] == "owner"
                    and principal(a.get("principal")) not in t["owners"]
                ):
                    return
                return mid, p
            if c["uid"] == "owner" and settings.desktop():
                # Reread the receiver's binding-specific DM, never infer
                # cross-app owner status from the job's person field alone.
                chat = b["origin"]["chat"]
                d = self.s.get("dialog:" + a["version"] + ":" + key(chat, sender))
                if (
                    d
                    and d.get("cid") == c["cid"]
                    and d.get("from") == sender
                    and d.get("chat") == chat
                    and additional_owner(t, a, identify(a, d))
                ):
                    return mid, p

    @_comm_entry
    def bound_dm(self, b):
        origin = b["origin"]
        if not origin.get("at") or origin.get("person") == "owner":
            return False
        original = self.s.get("direct:" + b["cid"]) or {}
        return bool(original.get("thread") and original["thread"] == b.get("baseThread", b.get("thread")) and all(
            original.get(k) and original[k] == origin.get(k)
            for k in ("version", "person", "chat", "from")
        ))

    @_comm_entry
    def access(self, b):
        target = self.destination(b)
        if not target:
            return False
        mid, p = target
        if b["origin"].get("group"):
            # Revoking or editing one post must not revoke the entire group.
            try:
                result = p.call("access", timeout=12, **group_fields(b["origin"]))
            except (Unknown, Rejected, OSError):
                return False
            with self.s.lock:
                if self.pipes.get(mid) is not p or not self.destination(b):
                    return False
                if result.get("ok") is False and self.s.get(b["id"]) == b:
                    self.d.change(b, "已停止", ack="已停止" if b.get("ack") == "待发送" else b.get("ack"))
                return result.get("ok") is True and result.get("group") is True
        pending_text = (
            b.get("status") == "排队" and b.get("via") == "飞书"
            and b["origin"].get("person") != "owner" and b["origin"].get("at")
            and not any(b.get(k) for k in ("files", "turn", "queue_id", "plan", "receipts"))
        )
        try:
            result = p.call(
                "access",
                **media_check_fields(b),
                **({"readRevision": True} if pending_text else {}),
                **({"boundDirect": self.bound_dm(b)} if pending_text or b.get("editedDM") else {}),
                **({"confirmedRevision": b["text"]} if b.get("editedDM") else {}),
                **{
                    k: v
                    for k, v in b["origin"].items()
                    if k in ("from", "chat", "message", "at")
                },
            )
            ok = result["ok"]
        except (Unknown, Rejected, OSError):
            return False
        with self.s.lock:
            if self.pipes.get(mid) is not p or not self.destination(b):
                return False
            if b.get("files") and result.get("mediaIssue") in MEDIA_ISSUES:
                self.d.fail_check(b, result["mediaIssue"])
                return False
            if "revision" in result:
                text = result["revision"]
                if (ok is not True or not pending_text or result.get("direct") is not True
                        or not isinstance(text, str) or not text.strip()
                        or self.s.get(b["id"]) != b):
                    return False
                if b.get("text") != text or not b.get("editedDM"):
                    b.update(text=text, editedDM=True)
                    self.s.put(b["id"], b)
            if ok is False and b["origin"]["person"] != "owner":
                self.revoke(self.team.get(), b["cid"])
            return ok is True

    @_comm_entry
    def ack(self, b):
        # Independent idempotency key. A receipt for this reply is not a delivery.
        target = self.destination(b)
        if not target:
            return dict(state="已停止")
        o = b["origin"]
        _, p = target
        receipt = tr("已读", "Read")
        progress = b.get("progressNotice") is True and b.get("retryNotice") == "回执不明"
        if progress:
            retries = b["transport"]["retries"]
            receipt = (tr("正在重试，不用重发。", "Still retrying. No need to resend your message.")
                       if retries else tr("这次处理时间较长，还没有结果，不用重发。",
                                          "This is taking longer than usual. No need to resend your message."))
        return p.call(
            "send",
            timeout=10,
            to=o["from"],
            chat=o["chat"],
            message=o["message"],
            token=key(b["id"], "retry" if progress else "ack")[:32],
            text=receipt,
            **media_check_fields(b),
            **({"confirmedRevision": b["text"], "boundDirect": self.bound_dm(b)} if b.get("editedDM") else {}),
            **({"at": o["at"]} if "at" in o else {}),
        )

    def room_request(self, t, c, b):
        """Pin each explicit human request to the bindings present on arrival."""
        o = b.get("origin") or {}
        if (b.get("via") != "飞书" or b.get("files") or b.get("returnBatch")
                or any(k in o for k in ("botMention", "senderApp", "mentionOnly"))
                or not all(re.fullmatch(prefix + r"_[a-zA-Z0-9_-]{1,128}", o.get(field) or "")
                           for field, prefix in (("from", "ou"), ("message", "om"), ("chat", "oc")))
                or b.get("request") != o["message"]
                or b.get("id") != "msg:" + key(c["cid"], "飞书", o["message"])):
            return
        # The Feishu renderer terminates each rich-text paragraph with a newline.
        parsed = room_intent(b["text"].removesuffix("\n"), group=bool(c.get("group")))
        if parsed:
            title, names = parsed
            mid = c["member"]
            targets = _room_targets(t, mid, names, None if title else o["chat"])
            return key(mid, o["version"], t["apps"][mid]["app"]["client_id"],
                       o["from"], o["chat"], b["id"], b["text"], targets)

    def room_control(self, b):
        # Claim once before any write. An interrupted delivery is never replayed.
        with self.s.lock:
            target = self.destination(b)
            if not target or b["status"] != "排队" or self.s.get(b["id"]) != b:
                return
            self.d.change(b, "交付中", control=True)
        try:
            text = self._manage_room(b, target)
        except Exception:
            text = tr("操作结果待核实，请先查看飞书群，未重复提交。",
                      "Result unconfirmed. Check Feishu before retrying.")
        try:
            state, receipts = self.send(b, text, [])
            self.d.change(b, state, receipts=receipts, roomResult=text)
        except Exception:
            self.d.change(b, "回执不明", roomResult=text)

    def _manage_room(self, b, target):
        mid, _ = target
        o = b["origin"]
        title, names = room_intent(b["text"].removesuffix("\n"), group=bool(o.get("group")))
        room = None if title else o["chat"]
        changed = tr("消息或牛马绑定已变化，本次未继续，请重新确认。", "Message or binding changed. Stopped.")

        def current():
            with self.s.lock:
                t = self.team.get()
                if (self.s.get(b["id"]) == b and b["status"] == "交付中"
                        and self.destination(b) == target
                        and self.room_request(t, t["chats"][b["cid"]], b) == b["roomRequest"]):
                    return t

        t = current()
        if not t:
            return changed
        targets = _room_targets(t, mid, names, room)
        if not targets:
            return tr("请核对被邀请牛马的完整名称和飞书绑定。未找到唯一可邀请的牛马，本次没有操作。",
                      "Check the exact teammate names and Feishu bindings. No changes made.")
        if len(targets) > 14:
            return tr("飞书每群最多 15 个机器人，已包含发起方。请减少邀请数量，未操作。",
                      "Feishu allows 15 bots per group including the initiating bot. No changes made.")
        app = t["apps"][mid]["app"]
        auth = _room_api("auth/v3/tenant_access_token/internal",
                         body=dict(app_id=app["client_id"], app_secret=app["client_secret"]))
        token = auth.get("tenant_access_token")
        if auth["code"] or not token:
            return tr("发起应用的飞书身份核验失败，未操作。", "App verification failed. No changes made.")
        if not o.get("group"):
            # For DMs the usual delivery check proves the sender, not the message body.
            record = _room_api(f'im/v1/messages/{o["message"]}?user_id_type=open_id', token=token)
            items = (record.get("data") or {}).get("items") or []
            msg = items[0] if len(items) == 1 else {}
            sender = msg.get("sender") or {}
            if (record["code"] or msg.get("chat_type", "p2p") != "p2p" or msg.get("chat_id") != o["chat"]
                    or msg.get("message_id") != o["message"] or msg.get("deleted") is not False
                    or sender.get("sender_type") != "user" or sender.get("id_type") != "open_id"
                    or sender.get("id") != o["from"] or _room_dm_text(msg) != b["text"].strip()):
                return tr("无法核对私聊原文，请用一条文字消息发送建群要求。未建群。",
                          "Could not verify the original DM. Use a single text message. No group created.")
        if room:
            info = _room_api(f"im/v1/chats/{room}?user_id_type=open_id", token=token)
            data = info.get("data") or {}
            access = data.get("add_member_permission")
            if (info["code"] or data.get("chat_mode") not in ("group", "topic")
                    or not (access == "all_members" or access == "only_owner"
                            and (data.get("owner_id") == o["from"]
                                 or o["from"] in (data.get("user_manager_id_list") or [])))):
                return tr("无法确认你在这个群的邀请权限，未邀请。请检查群设置和应用群信息读取权限。",
                          "Cannot verify your invite rights. Check group settings and app chat-read access.")
        lines = []
        for start in range(0, len(targets), 5):
            batch = targets[start:start + 5]
            ids = [item[2] for item in batch]
            creating = not room
            if creating:
                uuid = key(app["client_id"], o["from"], o["message"])[:32]
                path = "im/v1/chats?user_id_type=open_id&uuid=" + uuid
                body = dict(name=title, owner_id=o["from"], chat_type="private", bot_id_list=ids)
            else:
                path = f"im/v1/chats/{room}/members?member_id_type=app_id"
                body = dict(id_list=ids)
            if not self.access(b) or not current():
                lines.append(changed)
                break
            try:
                result = _room_api(path, token=token, body=body)
                if result["code"]:
                    outstanding = "、".join(row[0] for row in targets[start:])
                    lines.append(tr(f"未完成邀请 {outstanding}。", f"Invitation incomplete for {outstanding}. ")
                                 + _room_problem(result["code"], creating))
                    break
                data = result["data"]
                if creating:
                    room = data["chat_id"]
                    if not re.fullmatch(r"oc_[a-zA-Z0-9_-]{1,128}", room):
                        raise Unknown()
                    lines.append(tr(f"已创建私有群「{title}」，你是群主。", f'Created private group "{title}". You are the owner.'))
                pending = set(data.get("pending_approval_id_list") or [])
                failed = set(data.get("invalid_id_list") or []) | set(data.get("not_existed_id_list") or [])
            except Exception:
                lines.append(tr("本批结果待核实，请先查看飞书群，未重复提交。",
                                "Batch unconfirmed. Check Feishu before retrying."))
                break
            for name, peer, aid, version in batch:
                if aid in failed:
                    status = tr("未入群", "Not added")
                elif aid in pending:
                    status = tr("待审批", "Pending approval")
                elif self._room_member(mid, room, name, peer, aid, version):
                    status = tr("已入群", "In group")
                else:
                    status = tr("入群待核实", "Membership unconfirmed")
                lines.append(f"{name} · {status}")
        return "\n".join(lines)

    def _room_member(self, mid, room, name, peer, aid, version):
        try:
            with self.s.lock:
                binding = self._peer_binding(mid, room, name)
            if not binding or binding[:3] != (peer, version, aid):
                return False
            return bool(self._verified_peer(mid, room, name, binding))
        except (Unknown, Rejected, OSError, AttributeError, TypeError):
            return False

    def _verified_peer(self, mid, room, name, binding):
        peer, version, app_id, other, _ = binding
        info = other.call("peerIdentity", timeout=10, chat=room, appId=app_id)
        if (not isinstance(info, dict) or info.get("appId") != app_id or info.get("chat") != room
                or not isinstance(info.get("openId"), str)
                or not re.fullmatch(r"ou_[\w-]{1,128}", info["openId"])):
            return
        with self.s.lock:
            live = self._peer_binding(mid, room, name)
            if live and live[:3] == (peer, version, app_id) and live[3] is other:
                return info

    def _peer_binding(self, mid, room, name):
        t = self.team.get()
        matches = [(k, m) for k, m in t["members"].items()
                   if m.get("name") == name and not m.get("retired")]
        if len(matches) != 1:
            return
        peer, member = matches[0]
        binding = t["apps"].get(peer) or {}
        app_id = binding.get("app", {}).get("client_id")
        version = binding.get("version")
        pipe = self.pipes.get(peer)
        if (not member.get("ready") or not version or not pipe
                or group_peer(t, mid, app_id) != member):
            return
        uid = group_uid(peer, version, room)
        cid = uid + ":" + peer
        if cid in t["revoked"]:
            return
        # Reuse the existing room pointer across upgrades. Only pass the
        # message ID, never the target's conversation, credentials or text.
        anchor = None
        chat = t["chats"].get(cid)
        if chat and chat.get("group") and chat["uid"] == uid and chat["member"] == peer:
            rid = self.s.get(request_slot(chat))
            job = self.s.get(rid) if rid else None
            if (job and job.get("cid") == cid and job.get("via") == "飞书"
                    and group_origin(t, chat, job.get("origin"))
                    and rid == job.get("id") == "msg:" + key(cid, "飞书", job["origin"]["message"])):
                anchor = job["origin"]["message"]
        return peer, version, app_id, pipe, anchor

    def _mention(self, b, mid, part):
        # This protocol belongs only to a final reply to a human mention.
        # Neither literal @names, raw IDs, nor strings embedded in a quote
        # can select another room, a direct recipient or a second send.
        origin = b["origin"]
        if not origin.get("group"):
            return part
        header, newline, body = part["text"].partition("\n")
        match = re.fullmatch(r"(?:【群内点名】|\[Mention teammate\])[ \t]*([^\r\n]{1,128})\r?", header)
        if not match or not newline or not body.strip():
            return part
        name = match[1].strip()
        if (origin.get("botMention") or b.get("returnBatch") or b.get("privacyNotice")
                or b.get("control") or b.get("via") != "飞书" or not b.get("turn")):
            return dict(text=body)
        fallback = dict(text=tr("未能核实同群牛马，未发出 @ 通知。", "Could not verify the teammate in this group. No mention sent.")
                        + "\n\n" + body)
        with self.s.lock:
            binding = self._peer_binding(mid, origin["chat"], name)
        if not binding:
            return fallback
        _, _, app_id, _, anchor = binding
        try:
            info = self._verified_peer(mid, origin["chat"], name, binding)
        except (Unknown, Rejected, OSError):
            return fallback
        if not info:
            return fallback
        target = dict(name=name, appId=app_id, openId=info["openId"])
        if anchor:
            target["anchor"] = anchor
        return dict(text=body, peerTarget=target)

    @_comm_entry
    def send(self, b, text, paths):
        origin = b["origin"]
        results = []
        part_text = dict(text=text)
        if (text and not paths and not b.get("privacyNotice") and b.get("turn")
                and b.get("cid") == "owner:deputy" and origin.get("person") == "owner"
                and (b.get("plan") or {}).get("referral") in ("export-preview", "export-edit")):
            import deputy

            receipt = self.s.get(deputy.receipt_id(b, dict(id=b["turn"])))
            avatar = preview_avatar(receipt)
            if avatar and receipt.get("text") and text.endswith(receipt["text"]):
                part_text["referralAvatar"] = avatar
        for i, part in enumerate(
            ([part_text] if text else []) + [dict(file=str(f)) for f in paths]
        ):
            if not self.access(b):
                return "已停止", results
            target = self.destination(b)
            if not target:
                return "已停止", results
            mid, p = target
            if "text" in part and origin.get("group"):
                part = self._mention(b, mid, part)
                if self.destination(b) != (mid, p):
                    return "已停止", results
            try:
                r = p.call(
                    "send",
                    timeout=600,
                    to=origin["from"],
                    chat=origin["chat"],
                    message=origin["message"],
                    token=key(b["id"], "dialog-control", i)[:32] if b.get("control") else key(b["id"], i)[:32],
                    **media_check_fields(b),
                    **({"confirmedRevision": b["text"], "boundDirect": self.bound_dm(b)} if b.get("editedDM") else {}),
                    **({"at": origin["at"]} if "at" in origin else {}),
                    **part,
                )
            except Unknown:
                return "回执不明", results
            if r["state"] != "飞书已接受":
                reason = {
                    "mediaTooLarge": "发送的附件超过 30 MB",
                    "mediaDenied": "缺少附件上传权限",
                    "uploadFailed": "附件上传失败，请核对文件格式",
                }.get(r.get("reason"))
                if reason:
                    self.status.setdefault(mid, dict(state="已连接"))["mediaWarning"] = reason
                return r["state"], results
            if "file" in part:
                self.status.get(mid, {}).pop("mediaWarning", None)
            results.append(r["receipt"])
            self.s.put("receipt:" + key(b["id"], i), r)
        return "飞书已接受", results
