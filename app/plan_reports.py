"""Verified owner DMs: daily reports and live one-shot Codex approvals."""

import json
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime

from banzi_inference import redact
from native import key
from settings import is_guest_enabled, tr
from team import sender_name

PENDING = "pending-plan-reports"
PREFIX = "plan-report:"
COMMANDS = {
    "开启计划汇报": "owner",
    "关闭计划汇报": "off",
    "恢复计划汇报": "owner",
    "enable plan reports": "owner",
    "disable plan reports": "off",
}
REPORT = re.compile(r"(?ms)^\[banzi-report\]\s*\n(.+?)\n\[/banzi-report\]\s*$")


def pref(mid):
    return "horse-report-to:" + mid


def destination(t, mid):
    a = t["apps"].get(mid)
    c = t["chats"].get("owner:" + mid)
    m = t["members"].get(mid)
    if not (
        a
        and m
        and c
        and m.get("ready")
        and not m.get("retired")
        and c["cid"] == "owner:" + mid
        and c["member"] == mid
        and c.get("thread")
        and c["uid"] == "owner"
        and c["cid"] not in t["revoked"]
    ):
        return
    owner = a.get("principal")
    app = a.get("app", {})
    scanner = app.get("user_info", {}).get("open_id")
    if not (
        a.get("version")
        and app.get("client_id")
        and isinstance(owner, str)
        and re.fullmatch(r"on_[\w-]+", owner, re.ASCII)
        and key("union", owner) in t["owners"]
        and isinstance(scanner, str)
        and re.fullmatch(r"ou_[\w-]+", scanner, re.ASCII)
    ):
        return
    return key(mid, c["thread"], a["version"], app["client_id"], owner, scanner)


def _guest(s, t, mid, uid):
    """Only an existing, unambiguously verified direct chat in this app."""
    from bridge import identify

    if not is_guest_enabled() or uid in t["owners"] or uid == "owner":
        return
    cid = uid + ":" + mid
    c = t["chats"].get(cid)
    a = t["apps"][mid]
    who = t["people"].get(uid, {}).get(mid)
    if (
        not c
        or not c.get("thread")
        or c["cid"] != cid
        or c["uid"] != uid
        or c["member"] != mid
        or cid in t["revoked"]
        or not who
        or who == a["app"]["user_info"]["open_id"]
    ):
        return
    prefix = "dialog:" + a["version"] + ":"
    hits = []
    for k in s.keys(prefix):
        d = s.get(k) or {}
        chat = d.get("chat", "")
        message = d.get("message") or d.get("nameMessage") or ""
        if (
            d.get("cid") == cid
            and d.get("from") == who
            and k == prefix + key(chat, who)
            and re.fullmatch(r"oc_[\w-]+", chat, re.ASCII)
            and re.fullmatch(r"om_[\w-]+", message, re.ASCII)
            and type(d.get("at")) is int
            and d["at"] > 0
            and identify(a, d) == uid
        ):
            hits.append(
                dict(to=who, chat=chat, message=message, at=d["at"], thread=c["thread"])
            )
    if len(hits) == 1:
        return hits[0]


def _guest_key(uid, dm):
    return key(uid, dm["to"], dm["thread"], dm["chat"])


def recipient(s, t, mid):
    """Ignore the former team-wide subscription, including its sender."""
    pin = destination(t, mid)
    if not pin or mid == "deputy" or t["members"][mid].get("kind") != "马":
        return
    choice = s.get(pref(mid), {"kind": "owner"})
    mode = choice["kind"]
    if mode == "owner":
        to = t["apps"][mid]["app"]["user_info"]["open_id"]
        return dict(kind=mode, mid=mid, to=to, selection=key("own", pin, choice))
    if mode != "guest" or choice["pin"] != pin:
        return
    uid = choice["uid"]
    dm = _guest(s, t, mid, uid)
    if dm and _guest_key(uid, dm) == choice["chatKey"]:
        return dict(kind=mode, mid=mid, selection=key("guest", pin, choice), **dm)


def selection(s, t, mid):
    return (recipient(s, t, mid) or {}).get("selection")


def command(text):
    text = text.strip().rstrip("。！!").strip()
    if mode := COMMANDS.get(text.casefold()):
        return mode, ""
    match = (
        re.fullmatch(
            r"(?:以后|今后|之后|请)?\s*(?:请)?(?:把|将)?(?:我的|你的)?(?:每日|每天|今日|工作|每日工作)?计划(?:改为|改成|改)?(?:汇报给|发给|发送给|报给|转给)\s*(.{1,128})",
            text,
        )
        or re.fullmatch(
            r"(?:以后|今后|请)?(?:向|给)(.{1,128}?)汇报(?:每日|工作)?计划", text
        )
        or re.fullmatch(
            r"(?:以后|今后)(?:你)?(?:的计划)?(?:都)?(?:改为|改成)?汇报给\s*(.{1,128})",
            text,
        )
        or re.fullmatch(
            r"(?:send|report) (?:my )?(?:plan reports|plans) to (.{1,128})", text, re.I
        )
    )
    if not match:
        return
    name = match[1].strip().strip("「」“”")
    if name.casefold() in ("班长", "我", "我本人", "owner", "me"):
        return "owner", ""
    return "guest", name


def _set(s, t, base, b, mode, name):
    mid = base["member"]
    o = b["origin"]
    a = t["apps"].get(mid)
    pin = destination(t, mid)
    if (
        not pin
        or base != t["chats"].get("owner:" + mid)
        or b["cid"] != base["cid"]
        or o.get("person") != "owner"
        or not o.get("message")
        or not o.get("chat")
        or b["id"] != "msg:" + key(base["cid"], "飞书", o["message"])
        or b.get("baseThread", b.get("thread")) != base["thread"]
        or o.get("version") != a["version"]
        or o.get("from") != a["app"]["user_info"]["open_id"]
    ):
        return tr(
            "未更改。请用绑定这位成员的班长账号设置。",
            "No change. Use the account that paired this agent.",
        )
    if t["members"][mid].get("kind") != "马" or mid == "deputy":
        return tr(
            "请直接私聊要安排汇报的那匹马，发送「计划汇报给班长」或「计划汇报给姓名」。",
            "Message the Horse directly and say “Send plans to owner” or “Send plans to NAME”.",
        )
    choice = dict(kind=mode, change=key(b["id"]))
    if mode == "guest":
        wanted = sender_name(name).casefold()
        matches = [
            uid
            for uid, person in t["people"].items()
            if not person.get("group") and wanted
            and wanted
            in {
                sender_name(t.get("viewNames", {}).get(uid)).casefold(),
                sender_name(person.get("name")).casefold(),
            }
        ]
        dm = _guest(s, t, mid, matches[0]) if len(matches) == 1 else None
        if not dm:
            return tr(
                "未更改收件人。请使用唯一的备注名或飞书姓名，并确认对方已和我私聊且仍有使用权限。",
                "No change. Use a unique alias or Feishu name for a teammate with an active direct chat with me.",
            )
        uid = matches[0]
        choice.update(pin=pin, uid=uid, chatKey=_guest_key(uid, dm))
        text = tr(
            f"以后我的计划只汇报给{name}。发送「计划汇报给班长」可恢复。",
            f"My future plans will go only to {name}. Send “Send plans to owner” to reset.",
        )
    elif mode == "owner":
        text = tr(
            "以后我的计划直接汇报给班长。",
            "I will report my plans directly to the owner.",
        )
    else:
        text = tr(
            "已关闭我的飞书计划汇报，自主工作设置不变。",
            "My Feishu plan reports are off. Autonomous work settings are unchanged.",
        )
    s.put(pref(mid), choice)
    return text


def control(d, base, b):
    if b.get("via") != "飞书" or b.get("files") or base["uid"] != "owner":
        return False
    parsed = command(b["text"])
    if not parsed:
        return False
    with d.s.lock:
        if d.s.get(b["id"]) != b or b["status"] != "排队":
            return True
        text = _set(d.s, d.team.get(), base, b, *parsed)
    d.dialogs._reply(base, b, text)
    return True


def shared(body):
    if body.count("[banzi-report]") != 1 or body.count("[/banzi-report]") != 1:
        return ""
    match = REPORT.search(body)
    return match[1].strip() if match else ""


def text_only(name, b, body, next_at):
    # No upload protocol, local paths, citations, mentions, or report controls.
    heading = (
        tr("计划调整", "Plan update") if b["follow"] else tr("工作计划", "Work plan")
    )
    body = re.sub(
        r"(?im)^\s*(?:交付文件|output file|delivery file|deliverable|file)\s*[:：].*$",
        "",
        body,
    )
    body = re.sub(
        r"(?i)(?:file:|codex:|sandbox:|\\\\|/(?:Users|home|private|var|Volumes)/)\S+",
        "[…]",
        body,
    )
    body = redact(re.sub(r"(?m):codex-file-citation.*$", "", body)).strip()
    if not body:
        return ""
    if len(body) > 5000:
        body = body[:4990].rstrip() + tr("…（内容过长，已截断）", "… (truncated)")
    text = f"**{redact(name)} · {heading} · {b['day']}**\n\n{body}"
    if next_at:
        text += (
            "\n\n"
            + tr("**下次复查** ", "**Next check** ")
            + datetime.fromtimestamp(next_at).strftime("%H:%M")
        )
    return text


def stage(s, t, c, b, state, body):
    """Called inside the transaction that commits a verified autonomous turn."""
    route = b.get("planRoute")
    target = recipient(s, t, c["member"])
    if (
        not route
        or not target
        or route != target["selection"]
        or not state.get("enabled", True)
    ):
        return {}
    if target["kind"] == "guest":
        body = shared(body)
        if not body or re.search(
            r"(?i)BEGIN .*PRIVATE KEY|<oai-|\[banzi-|【飞书】|【渠道提示】", body
        ):
            return {}
    rid = PREFIX + key(b["id"], route)
    if s.get(rid):
        return {}
    text = text_only(t["members"][c["member"]]["name"], b, body, state.get("nextAt"))
    if not text:
        return {}
    digest = key(route, b["day"], text.split("\n\n", 1)[1])
    if state.get("lastPlan") == digest:
        return {}
    state["lastPlan"] = digest
    return {
        rid: dict(job=b["id"], route=route, status="排队", text=text),
        PENDING: [*s.get(PENDING, []), rid],
    }


def _end(s, rid, row, status, receipt=None):
    # Keep proof without retaining another copy of the report.
    short = dict(job=row["job"], status=status)
    if receipt:
        short["receipt"] = receipt
    s.put_many({rid: short, PENDING: [k for k in s.get(PENDING, []) if k != rid]})


def send_one(bridge, rid, now):
    from horse_plans import binding, slot, VIA

    s = bridge.s
    with s.lock:
        row = s.get(rid)
        if not row or row.get("status") not in ("排队", "交付中"):
            return
        if row["status"] == "交付中":
            # Single delivery worker. Only a crash can leave this transition.
            _end(s, rid, row, "回执不明")
            return
        t = bridge.team.get()
        job = s.get(row["job"])
        c = t["chats"].get(job["cid"]) if job else None
        sub = recipient(s, t, c["member"]) if c else None
        if (
            not sub
            or sub["selection"] != row["route"]
            or not c
            or not binding(t, c)
            or job.get("goal") != binding(t, c)
            or job.get("via") != VIA
            or job["status"] != "完成"
            or job["thread"] != c["thread"]
            or job["day"] != now.date().isoformat()
            or job.get("planRoute") != row["route"]
            or not s.get(slot(c), {}).get("enabled", True)
        ):
            _end(s, rid, row, "已停止")
            return
        mid = sub["mid"]
        p = bridge.pipes.get(mid)
        if (
            not p
            or bridge.status.get(mid, {}).get("state") != "已连接"
            or bridge._paused
            or bridge.stopping.is_set()
        ):
            return
        a = t["apps"][mid]
        pin = dict(clientId=a["app"]["client_id"], principal=a["principal"])
        if sub["kind"] == "guest":
            pin.update({k: sub[k] for k in ("chat", "message", "at")})
            proof = {"planGuest": pin}
        else:
            proof = {"planOwner": pin}
        s.put(rid, dict(row, status="交付中"))
    status = "回执不明"
    receipt = None
    try:
        r = p.call(
            "send",
            timeout=35,
            to=sub["to"],
            **proof,
            token=key(rid)[:32],
            text=row["text"],
        )
        if r.get("state") in ("明确失败", "已停止"):
            status = r["state"]
        elif (
            r.get("state") == "飞书已接受"
            and isinstance(r.get("receipt"), str)
            and re.fullmatch(r"om_[\w-]+", r["receipt"], re.ASCII)
        ):
            receipt = r["receipt"]
            status = "飞书已接受"
    except Exception:
        # An error after submission is not evidence of non-delivery.
        pass
    with s.lock:
        _end(s, rid, row, status, receipt)


def flush(bridge, now):
    if getattr(bridge.team, "demo", False):
        return
    for rid in bridge.s.get(PENDING, []):
        send_one(bridge, rid, now)


# Approvals only live while the original writer is listening. These are not
# durable jobs, plan reports, chat messages or reusable authorizations.
_APPROVAL_TTL = 600
# Keep live six-digit prompts from the previous generation answerable.
# A reply must match the entire code on its own verified, quoted receipt.
_CODES = tuple(f"{n:02d}" for n in range(100))
_REPLY = re.compile(r"[ \t\u3000]*(同意本次|拒绝|Approve once|Decline)[ \t\u3000]+([0-9]{2}|[0-9]{6})[ \t\u3000]*\r?\n?")
_SECRET_VALUE = re.compile(
    r"(?i)\b(?:bearer|authorization|cookie|password|passwd|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|secret|[\w-]*token|credential|client_secret)\b"
    r"|(?:密码|密钥|令牌|凭证)\s*[:=：]|-----BEGIN |(?:sk-|gh[pousr]_|(?:ou|on|om|oc)_)[\w-]{10,}"
    r"|https?://[^\s'\x22]*[?@#]|[\w+/=-]{52,}|<\s*/?\s*at\b|!\[.*?\]\(\s*img_"
)


def _show(value, cwd):
    """Display the actual action, never a model's summary in its place."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError()
    # Guest and room roots can include long opaque identifiers. Remove only
    # this exact registered workspace before checking for credential material.
    if cwd:
        for root in (cwd, cwd.replace("\\", "/"), cwd.replace("\\", "\\\\")):
            if len(root) > 3:
                value = value.replace(root, tr("[当前工作区]", "[workspace]"))
    if (len(value) > 6000 or _SECRET_VALUE.search(value)
            or any(unicodedata.category(c) in ("Cf", "Cc", "Cs") and c not in "\r\n\t"
                   for c in value)):
        raise ValueError()
    value = re.sub(r"(?i)([A-Z]:[/\\]Users[/\\]|/(?:Users|home)/)[^\\/\s'\x22]+",
                   r"\1[account]", value)
    # A single JSON string is data even for multiline commands. No injected
    # Markdown fences, link labels or extra instruction lines.
    return json.dumps(value, ensure_ascii=False).replace(chr(96), "\\u0060").replace("~", "\\u007e")


def _permission_text(profile):
    if not isinstance(profile, dict) or not profile or set(profile) - {"network", "fileSystem"}:
        raise ValueError()
    net, files = profile.get("network"), profile.get("fileSystem")
    if net is not None and net != {"enabled": True}:
        raise ValueError()
    if files is not None and (not isinstance(files, dict) or
                              set(files) - {"entries", "read", "write", "globScanMaxDepth"}):
        raise ValueError()
    if not (net or files):
        raise ValueError()
    result = []
    if net:
        result.append(tr("允许联网", "Network access"))
    if files:
        result.append(tr("文件权限 ", "File access ") + json.dumps(files, ensure_ascii=False))
    return " | ".join(result)


def _approval_action(chat, request, item):
    p = request["params"]
    cwd = chat["cwd"]
    lines = []
    allow, deny = {"decision": "accept"}, {"decision": "decline"}
    if request["method"] == "item/commandExecution/requestApproval":
        choices = p.get("availableDecisions")
        if choices is not None:
            if (not isinstance(choices, list) or "accept" not in choices
                    or not ("decline" in choices or "cancel" in choices)):
                raise ValueError()
            if "decline" not in choices:
                # Some servers only offer cancellation of the entire turn.
                deny = {"decision": "cancel"}
        kind = p.get("kind", "command")
        title = {"command": tr("执行命令", "Run command"),
                 "humanCommand": tr("命令需本人确认", "Human confirmation required"),
                 "writeStdin": tr("向运行中的终端输入", "Send terminal input")}[kind]
        if p.get("command"):
            lines.append(_show(p["command"], cwd))
        if p.get("networkApprovalContext"):
            net = p["networkApprovalContext"]
            if not net.get("host") or not net.get("protocol"):
                raise ValueError()
            lines.append(tr("连接 ", "Connect to ") +
                         _show(net["protocol"] + "://" + net["host"], cwd))
        if not lines:
            raise ValueError()
        if p.get("additionalPermissions"):
            lines.append(_show(_permission_text(p["additionalPermissions"]), cwd))
    elif request["method"] == "item/fileChange/requestApproval":
        if (p.get("grantRoot") is not None or not item or item.get("type") != "fileChange"
                or item.get("id") != p["itemId"] or not item.get("changes")):
            raise ValueError()
        title = tr("修改文件", "Change files")
        for change in item["changes"]:
            if not change.get("path") or not change.get("kind") or "diff" not in change:
                raise ValueError()
            lines.append(_show(json.dumps(change, ensure_ascii=False), cwd))
    elif request["method"] == "item/permissions/requestApproval":
        title = tr("申请权限，仅限本轮剩余时间", "Grant access for the rest of this turn only")
        lines.append(_show(_permission_text(p["permissions"]), cwd))
        allow = dict(scope="turn", permissions=p["permissions"])
        deny = dict(scope="turn", permissions={})
    else:
        raise ValueError()
    if p.get("cwd"):
        lines.append(tr("目录 ", "Folder ") + _show(p["cwd"], cwd))
    if p.get("reason"):
        try:
            reason = _show(p["reason"], cwd)
        except ValueError:
            reason = tr("含敏感信息，已隐藏", "Withheld for privacy")
        lines.append(tr("申请理由 ", "Reason ") + reason)
    details = "\n".join(lines)
    if len(details.encode("utf-8")) > 8000:
        raise ValueError()
    return title, details, allow, deny


def _approval_pin(bridge, t, chat, via):
    """The first verified owner is the team lead. Other approved application
    owners and custom report recipients must never get the lead's prompts."""
    import dialogs

    mid = chat["member"]
    person = t["members"].get(mid)
    base = t["chats"].get(chat["cid"])
    a = t["apps"].get(via)
    if (bridge._paused or bridge.stopping.is_set() or not t["owners"] or not a
            or not person or not person.get("ready") or person.get("retired")
            or chat["cid"] in t["revoked"] or not base or base.get("member") != mid
            or not dialogs.matches(bridge.team, base, chat, include_help=True)
            or key("union", a["principal"]) != t["owners"][0]):
        return
    dest = destination(t, via)
    if not dest:
        return
    src = t["apps"].get(mid) or {}
    return key(dest, chat["thread"], chat["cid"], mid, person["name"],
               src.get("version", ""), src.get("principal", ""),
               src.get("app", {}).get("client_id", ""))


def _approval_board(bridge):
    # Hot updates change the receiver but must not replace pending writers.
    return vars(bridge._transport).setdefault("_owner_approvals", (threading.Lock(), {}))


def _route_approval(bridge, chat):
    with bridge.s.lock:
        t = bridge.team.get()
        for via in dict.fromkeys([chat["member"], "deputy", *t["apps"]]):
            pipe = bridge.pipes.get(via)
            if not pipe or bridge.status.get(via, {}).get("state") != "已连接":
                continue
            pin = _approval_pin(bridge, t, chat, via)
            if pin:
                a = t["apps"][via]
                proof = dict(clientId=a["app"]["client_id"], principal=a["principal"])
                return (via, pin, pipe, proof, a["app"]["user_info"]["open_id"],
                        t["members"][chat["member"]]["name"])


class _OwnerApproval:
    def __init__(self, bridge, chat, respond):
        self.bridge = bridge
        self.chat = chat
        self.respond = respond
        self.lock, self.board = _approval_board(bridge)
        self.done = threading.Event()
        self.slot = None
        self.expires = 0
        self.codes = vars(bridge._transport).setdefault("_approval_codes", {})

    def cancel(self):
        with self.lock:
            if self.done.is_set():
                return False
            self.done.set()
            self.codes.pop(self, None)
            if self.board.get(self.slot) is self:
                del self.board[self.slot]
            return True

    def connected(self, via, pin, pipe):
        b = self.bridge
        with b.s.lock:
            return (b.pipes.get(via) is pipe and b.status.get(via, {}).get("state") == "已连接"
                    and _approval_pin(b, b.team.get(), self.chat, via) == pin)

    def run(self, request, item):
        try:
            route = _route_approval(self.bridge, self.chat)
            if not route or self.done.is_set():
                return
            via, self.pin, self.pipe, proof, to, name = route
            label = _show(name, "")[1:-1]
            header = tr("**需要班长确认**", "**Team lead confirmation required**")
            try:
                title, details, self.allow, self.deny = _approval_action(self.chat, request, item)
                # Reserve before sending so concurrent prompts can use distinct
                # codes. The original message ID always identifies the request.
                with self.lock:
                    if self.done.is_set():
                        return
                    used = set(self.codes.values())
                    free = [code for code in _CODES if code not in used]
                    self.code = self.codes[self] = secrets.choice(free or _CODES)
                approve = tr("同意本次", "Approve once")
                decline = tr("拒绝", "Decline")
                text = (
                    f"{header} · {title}\n\n```\n"
                    + tr("申请人 ", "From ") + label + "\n" + details + "\n```\n\n"
                    + tr("10 分钟内引用本条消息，复制回复 ", "Within 10 minutes, reply to this message with ")
                    + f"`{approve} {self.code}`" + tr(" 或 ", " or ") + f"`{decline} {self.code}`"
                    + tr("。仅对本条申请有效，超时不放行。", ". This request only. Expires without approval.")
                )
                if self.deny == {"decision": "cancel"}:
                    text += tr("\n**拒绝会停止本轮任务。**", "\n**Declining stops this turn.**")
                actionable = True
            except (ValueError, TypeError, KeyError, AttributeError):
                text = f"{header}\n\n`{label}`" + tr(
                    " 的请求包含敏感内容、长期授权或无法完整展示的操作，未授权。请在原设备核查。",
                    " requested a sensitive, persistent or undisplayable action. No approval granted. Check on the original device.")
                actionable = False
            if self.done.is_set() or not self.connected(via, self.pin, self.pipe):
                return
            result = self.pipe.call("send", timeout=35, to=to, planOwner=proof,
                                    token=secrets.token_hex(16), text=text)
            receipt = result.get("receipt")
            if (self.done.is_set() or not actionable or result.get("state") != "飞书已接受"
                    or not isinstance(receipt, str) or not re.fullmatch(r"om_[\w-]{1,128}", receipt, re.ASCII)
                    or not self.connected(via, self.pin, self.pipe)):
                return
            with self.lock:
                self.slot = (via, receipt)
                if self.done.is_set() or self.slot in self.board:
                    return
                self.expires = time.monotonic() + _APPROVAL_TTL
                self.board[self.slot] = self
            while (remaining := self.expires - time.monotonic()) > 0:
                if self.done.wait(min(remaining, 3)):
                    return
                if not self.connected(via, self.pin, self.pipe):
                    return
        except Exception:
            # No command, credentials or uncertain delivery contents in logs.
            pass
        finally:
            if self.cancel():
                self.respond(None)


def defer(bridge, chat, request, context, respond):
    """Called under the writer lock. Do not perform any store or network I/O here."""
    if not bridge or request["params"].get("threadId") != chat.get("thread"):
        return None
    ticket = _OwnerApproval(bridge, chat, respond)
    threading.Thread(target=ticket.run, args=(request, context), daemon=True,
                     name="owner-approval").start()
    return ticket.cancel


def receive(bridge, mid, a, x):
    """Consume control replies even on catch-up. Never promote one to a model input."""
    import bridge as channel

    match = _REPLY.fullmatch(x.get("text") or "")
    parent = x.get("parent_id")
    lock, board = _approval_board(bridge)
    with lock:
        ticket = board.get((mid, parent)) if isinstance(parent, str) else None
    if not ticket:
        return bool(match)
    if (not match or not secrets.compare_digest(ticket.code, match[2])
            or x.get("type") != "in" or x.get("files") != [] or x.get("media")
            or any(k in x for k in ("group", "groupProof", "groupName", "mediaProof"))
            or x.get("from") != a["app"]["user_info"]["open_id"]
            or x.get("union") and x["union"] != a["principal"]
            or not re.fullmatch(r"oc_[\w-]+", x.get("chat") or "", re.ASCII)
            or not re.fullmatch(r"om_[\w-]+", x.get("message") or "", re.ASCII)
            or x["message"] == parent):
        return True
    # Take the ticket once under the store lock. Never call into a writer
    # under either the registry or store lock (including after a hot update).
    with bridge.s.lock:
        t = bridge.team.get()
        if (t["apps"].get(mid) != a or not t["owners"]
                or channel.identify(a, x) != t["owners"][0]
                or not ticket.connected(mid, ticket.pin, ticket.pipe)
                or time.monotonic() >= ticket.expires or not ticket.cancel()):
            return True
    ticket.respond(ticket.allow if match[1] in ("同意本次", "Approve once") else ticket.deny)
    return True
