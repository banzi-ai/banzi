"""Owner opt-in and durable, text-only delivery of autonomous plan updates."""

import re
from datetime import datetime

from banzi_inference import redact
from native import key
from settings import tr

ROUTE = "plan-report-destination"
PENDING = "pending-plan-reports"
PREFIX = "plan-report:"
COMMANDS = {
    "开启计划汇报": True,
    "关闭计划汇报": False,
    "enable plan reports": True,
    "disable plan reports": False,
}


def destination(t, mid):
    """Only the verified scanner of the selected bot can receive reports."""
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


def current(t, subscription):
    return bool(
        subscription
        and subscription.get("pin")
        and destination(t, subscription["mid"]) == subscription["pin"]
    )


def set_route(s, b, enabled):
    # Caller holds the store lock. Never infer the recipient from recent chats.
    t = s.get("team")
    c = t["chats"].get(b["cid"])
    o = b.get("origin") or {}
    if (
        not c
        or c["uid"] != "owner"
        or b.get("via") != "飞书"
        or b.get("files")
        or o.get("person") != "owner"
        or not o.get("message")
        or not o.get("chat")
        or b["id"] != "msg:" + key(c["cid"], "飞书", o["message"])
        or b.get("baseThread", b.get("thread")) != c["thread"]
    ):
        return False
    mid = c["member"]
    pin = destination(t, mid)
    a = t["apps"].get(mid)
    if (
        not pin
        or o.get("version") != a["version"]
        or o.get("from") != a["app"]["user_info"]["open_id"]
    ):
        return False
    sub = s.get(ROUTE)
    if current(t, sub) and sub["pin"] != pin:
        return False
    if enabled:
        if not current(t, sub):
            s.put(ROUTE, dict(mid=mid, pin=pin, selection=key(pin, b["id"])))
    else:
        s.put(ROUTE, None)
    return True


def subscribe(store, message_id):
    """One-time local setup after the operator verified the exact opt-in request."""
    with store.lock:
        b = store.get(message_id)
        if (
            not b
            or b.get("id") != message_id
            or b.get("status") != "飞书已接受"
            or not b.get("receipts")
        ):
            return False
        return set_route(store, b, True)


def control(d, base, b):
    if b.get("via") != "飞书" or b.get("files") or base["uid"] != "owner":
        return False
    enabled = COMMANDS.get(b["text"].strip().lower())
    if enabled is None:
        return False
    with d.s.lock:
        if d.s.get(b["id"]) != b or b["status"] != "排队":
            return True
        if not set_route(d.s, b, enabled):
            text = tr(
                "未更改。请使用原先开启汇报的飞书私聊和绑定账号。",
                "No change. Use the original bot and its verified owner account.",
            )
        elif enabled:
            text = tr(
                "马新制定或调整的计划会汇报到这个私聊。发送「关闭计划汇报」可停止接收。",
                "New and revised Horse plans will arrive in this direct chat. Send “disable plan reports” to stop.",
            )
        else:
            text = tr(
                "已关闭飞书计划汇报，马仍按原设置工作。",
                "Plan reports are off. Autonomous work settings are unchanged.",
            )
    d.dialogs._reply(base, b, text)
    return True


def selection(s, t):
    sub = s.get(ROUTE)
    if current(t, sub):
        return sub["selection"]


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
    if len(body) > 2000:
        body = body[:1990].rstrip() + tr("…（详见原对话）", "… (see original chat)")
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
    if not route or route != selection(s, t) or not state.get("enabled", True):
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
        sub = s.get(ROUTE)
        if (
            not current(t, sub)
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
        s.put(rid, dict(row, status="交付中"))
    status = "回执不明"
    receipt = None
    try:
        r = p.call(
            "send",
            timeout=35,
            to=a["app"]["user_info"]["open_id"],
            planOwner=dict(clientId=a["app"]["client_id"], principal=a["principal"]),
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
