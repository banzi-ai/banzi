"""Local day/week delivery reviews. Never submit a turn or send a message."""

import sqlite3
import time
from datetime import date, datetime
from pathlib import Path

from native import Rejected
import horse_plans
from settings import tr
from team import allowed, ensure, log_entries, log_files, missed, record_times


def review_jobs(member, since, today, done, dates):
    """Use the role at period end, without splitting weeks or changing receipt keys."""
    history = member.get("kindHistory", {})
    changes = iter(sorted(history.items()))
    change = next(changes, None)
    kind = member["kind"]
    # missed yields periods in chronological order. Include quiet periods
    # provisionally so a later change to Ox cannot erase overdue Horse plans.
    plans = kind == "马" or "马" in history.values()
    for job in missed(since, today, done, dates, horse=plans):
        while change and change[0] <= job["end"]:
            kind = change[1]
            change = next(changes, None)
        if job["review"] or kind == "马":
            yield dict(job, kind=kind, plan=kind == "马")


def observation(states, horse, weekly):
    if any(x in states for x in ("回执不明", "核实中", "交付中", "提交中")):
        return tr(
            "有消息的交付回执待核对，重发前先核查原会话以免重复。",
            "Check unresolved receipts in the original conversation before retrying delivery.",
        )
    if "附件无法访问" in states:
        return tr(
            "遇到附件读取失败，下次先核验原件是否完整可读。",
            "An attachment was unavailable. Check file readability before processing.",
        )
    if "明确失败" in states:
        return tr(
            "出现未完成的请求，下次先查明失败步骤再从断点继续。",
            "A request failed. Locate the failed step before resuming.",
        )
    if "排队" in states or "已提交" in states or "插话" in states:
        return tr(
            "仍有任务等待结果，继续处理前先核对原会话进度。",
            "Some tasks are pending. Check progress before continuing.",
        )
    if horse:
        return tr(
            "结合本周记录复核目标和下一周的验证安排。"
            if weekly
            else "依照已有目标核对进度和下一步的验证安排。",
            "Review goals and checks for the coming week."
            if weekly
            else "Check progress and the next test against existing goals.",
        )
    if "飞书已接受" in states:
        return tr(
            "飞书有接收回执，关键交付仍需按原会话的验收要求核对。",
            "Feishu acknowledged delivery. Verify key outputs against the original request.",
        )
    return tr(
        "对照本周任务记录核对重复步骤和遗漏项。"
        if weekly
        else "对照任务记录复核交付物和未确认的事项。",
        "Check the week's tasks for repeated or omitted steps."
        if weekly
        else "Check outputs and open items against the task log.",
    )


def collect(team, today):
    """The scope of each retrospective is exactly one conversation."""
    queue = {}
    for slot in team.s.keys("msg:"):
        b = team.s.get(slot)
        if not b or not b.get("created"):
            continue
        stamp = datetime.fromtimestamp(b["created"]).date().isoformat()
        # A helper's separate thread shares the member's existing work log.
        # Only aggregate status within the original binding, never its text.
        tid = b["thread"]
        if b.get("via") == "协作" and (b.get("help") or {}).get("separate"):
            tid = b["baseThread"]
        queue.setdefault((b["cid"], tid), []).append((stamp, b["status"]))
    t = team.get()
    for cid, c in t["chats"].items():
        m = t["members"][c["member"]]
        if not m.get("ready") or cid in t["revoked"] or not c.get("thread"):
            continue
        try:
            collect_one(team, c, m, today, queue.get((cid, c["thread"]), []))
        except (OSError, UnicodeError, ValueError, Rejected, sqlite3.Error):
            continue


def collect_one(team, c, m, today, events):
    root = Path(c["cwd"]) / "工作记录"
    ensure(root.resolve() == root and root.is_dir())
    when = date.fromisoformat(c.get("since", m["created"]))
    daylines = {}
    for path in log_files(root):
        if when.isoformat() <= path.stem < today.isoformat():
            daylines[path.stem] = list(
                log_entries(allowed(root, path), m["id"], metadata=True)
            )
    days = {d for d, rows in daylines.items() if any(x["kind"] == "任务" for x in rows)}
    if not days:
        return
    slot = "review:" + c["cid"] + ":" + c["thread"]
    done = team.s.get(slot, {})
    for job in review_jobs(m, when, today, done, days):
        if not job["review"] or horse_plans.managed(team,c,job):
            continue
        weekly = job["key"].startswith("周")
        start, end = job["start"], job["end"]
        span = start + " 至 " + end if weekly else None
        with team.lock:
            fresh = team.get()
            if c["cid"] in fresh["revoked"] or fresh["chats"].get(c["cid"]) != c:
                return
            path = root / (end + ".md")
            ensure(root.resolve() == root and path.resolve() == path)
            if path.exists():
                rows = list(log_entries(allowed(root, path), m["id"], metadata=True))
                if any(r["kind"] == "复盘" and r["range"] == span for r in rows):
                    done[job["key"]] = today.isoformat()
                    team.s.put(slot, done)
                    continue
            text = observation(
                {state for stamp, state in events if start <= stamp <= end},
                job["kind"] == "马",
                weekly,
            )
            prefix = "复盘" + ("（" + span + "）" if span else "") + "："
            with path.open("a", encoding="utf8") as f:
                f.write("\n" + prefix + text + "\n")
            record_times(
                team.s,
                c["cid"],
                end,
                [dict(kind="复盘", range=span, text=text)],
                path.stat().st_mtime_ns // 1000000,
            )
            done[job["key"]] = today.isoformat()
            team.s.put(slot, done)


def service(team, stopping=None):
    last = None
    while stopping is None or not stopping.is_set():
        today = date.today()
        if last != today:
            try:
                collect(team, today)
                last = today
            except (ValueError, KeyError, sqlite3.Error, OSError):
                pass
        if stopping is None:
            time.sleep(60)
        else:
            stopping.wait(60)
