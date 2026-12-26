"""A Horse reports from its own app, normally to its verified owner."""

import re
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
