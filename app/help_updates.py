"""Corrections to a specific team request. Never an independent job or turn."""

import json
import uuid

from native import Busy, Rejected, key
from settings import tr
from team import allowed, ensure


def inbox_name(job):
    return "updates-" + key(job["id"], job["thread"])[:32] + ".json"


def hint(job):
    path = ".banzi-help/" + inbox_name(job)
    return tr(
        f"\n【本单补充】开始时、每次批处理下一步、提交、扣费、发布和交付前检查 {path}。"
        "若有补充，先按文件提示确认已读，优先遵守最新纠正。文件不存在表示暂无补充。",
        f"\n[Updates] Check {path} at the start, before each batch step, submission, charge, "
        "publication and final handoff. Acknowledge any update as instructed and honor the latest "
        "correction first. No file means no pending update.",
    )


def notice(b, row):
    return (
        "【协作补充】"
        + tr(
            f"原单 {b['help']['tag']}，补充 {row['tag']}。同一原单，以最新纠正为准，不重复执行。",
            f"Request {b['help']['tag']}, update {row['tag']}. Apply to this task only. Do not repeat work.",
        )
        + "\n"
        + row["task"]
    )


def matches(item, client, text, *, confirmed=False):
    parts = item.get("content", [])
    if (
        not client
        or len(parts) != 1
        or parts[0].get("type") != "text"
        or parts[0].get("text") != text
        or item.get("clientId") not in (None, client)
    ):
        return False
    # Only a receipt for this exact turn can substitute for an omitted client
    # ID. A server-generated item ID alone cannot recover a lost receipt.
    return confirmed or (item.get("clientId") or item.get("id")) == client


def original(b, turn, item):
    return turn["id"] == b.get("turn") and matches(
        item,
        b.get("client"),
        b["submittedText"],
        confirmed=not (b.get("queue_id") or b.get("recoveredByClient")),
    )


class FollowUps:
    """The encrypted parent index is separate from msg: so a supplement cannot
    start a turn, block the queue, or be overwritten by a stale dispatcher row.
    """

    def __init__(self, helpdesk):
        self.help = helpdesk
        self.s = helpdesk.s

    def rows(self, b):
        return self.s.get("help-updates:" + b["id"]) or []

    def save(self, b, rows):
        self.s.put("help-updates:" + b["id"], rows)

    def request(self, src, req, rid, tag):
        target = req["followUpTo"]
        ensure(
            isinstance(target, str)
            and self.help.NAME.fullmatch("ask-" + target + ".json")
        )
        parent = "msg:" + key(self.help.VIA, req["scope"], target.lower())
        with self.s.lock:
            team = self.help.team
            state = team.get()
            b = self.s.get(parent)
            ensure(
                parent != rid
                and self.s.get(rid) is None
                and not self.s.get("help-failed:" + rid)
            )
            ensure(
                b
                and b["id"] == parent
                and b["via"] == self.help.VIA
                and b["help"]["source"] == src["cid"]
                and b["help"]["scope"] == req["scope"]
                and b["help"]["tag"] == target
                and b["help"]["to"] == req["to"]
                and self.help.enabled(state, src)
                and self.help.valid(state, b)
            )
            dst = state["chats"][b["cid"]]
            team.check_path(src)
            team.check_path(dst)
            ensure(state["members"][dst["member"]]["name"] == req["to"])
            index = "help-parent:" + rid
            rows = self.rows(b)
            previous = self.s.get(index)
            if previous is None:
                ensure(not any(x["tag"].lower() == tag.lower() for x in rows))
                if b["status"] not in self.help.d.IN_FLIGHT | {self.help.WAIT}:
                    self.s.put("help-failed:" + rid, True)
                    return b, self.missed()
                row = dict(tag=tag, task=req["task"], state="waiting")
                rows.append(row)
                self.s.put_many({index: parent, "help-updates:" + parent: rows})
                self.help.d.wake.set()
            else:
                ensure(previous == parent)
                (row,) = [x for x in rows if x["tag"] == tag]
                ensure(row["task"] == req["task"])
            # A desktop queue receipt may precede visibility of the running
            # turn. The worker can already inspect this request's own mailbox.
            if (
                b.get("queue_id")
                and row["state"] == "waiting"
                and tag not in b.get("includedUpdates", [])
                and b["status"] in self.help.d.IN_FLIGHT
            ):
                row.update(state="mail", token=uuid.uuid4().hex)
                self.save(b, rows)
            if row["state"] == "mail":
                if b["status"] in self.help.d.IN_FLIGHT:
                    self.mail(b, dst, rows)
                else:
                    # Never treat a receipt written after the turn as a read.
                    # Retire stale instructions even on restart or interruption.
                    try:
                        self.help.publish(
                            self.help.directory(dst),
                            inbox_name(b),
                            dict(request=target, updates=[], closed=True),
                        )
                    except (OSError, Rejected, ValueError, RuntimeError):
                        pass
            return b, self.result(b, row)

    @staticmethod
    def missed():
        return dict(
            status="failed",
            reason=tr(
                "原协作已结束或停止，未确认收到补充，未另开任务。",
                "The original request ended or stopped. Update not confirmed. No new task started.",
            ),
        )

    def result(self, b, row):
        if row["state"] == "received":
            return dict(status="received", via=row["via"])
        if row["state"] == "uncertain":
            return dict(status="uncertain")
        if row["state"] == "failed":
            return dict(
                status="failed",
                reason=tr(
                    "未能核实原单或送达补充，请先核对原单。",
                    "Unable to deliver the update. Check the original request.",
                ),
            )
        if b["status"] not in self.help.d.IN_FLIGHT | {self.help.WAIT}:
            return self.missed()
        return dict(status="queued" if b["status"] == "排队" else "pending")

    def bundle(self, b, text):
        # Called under the lock committing the original submission. A proven
        # pre-start Busy lets us rebuild the same bundle on the next attempt.
        rows = [r for r in self.rows(b) if r["state"] == "waiting"]
        return "\n\n".join([text, *(notice(b, r) for r in rows)]), [
            r["tag"] for r in rows
        ]

    def mail(self, b, dst, rows):
        """Publish only into the original target's verified workspace. Publication
        is not a read receipt. Each additional update needs its own fresh proof.
        """
        updates = [r for r in rows if r["state"] == "mail"]
        if not updates:
            return
        name = inbox_name(b)
        proof = updates[-1]["token"]
        ack = "seen-" + proof + ".json"
        body = dict(
            request=b["help"]["tag"],
            updates=[dict(id=r["tag"], task=r["task"]) for r in updates],
            acknowledge=tr(
                f"读完本文件全部补充后，新建 .banzi-help/{ack}，只写下方 receipt 对象。不要重做已执行的步骤。",
                f"After reading all updates, create .banzi-help/{ack} containing only the receipt object below. "
                "Do not repeat completed work.",
            ),
            receipt=dict(read=proof),
        )
        try:
            self.help.publish(self.help.directory(dst), name, body)
        except (OSError, Rejected, ValueError, RuntimeError):
            # Fail closed without blocking the original or other requests.
            for row in updates:
                row.update(state="failed")
            self.save(b, rows)

    def acknowledge(self, b, dst, rows):
        try:
            folder = self.help.directory(dst)
        except (OSError, Rejected, ValueError, RuntimeError):
            return
        changed = False
        for row in rows:
            if row["state"] != "mail":
                continue
            proof = row["token"]
            path = folder / ("seen-" + proof + ".json")
            try:
                if not path.exists():
                    continue
                allowed(folder, path)
                if path.stat().st_size > 512:
                    continue
                result = json.loads(path.read_text("utf-8-sig"))
            except (OSError, Rejected, ValueError, RuntimeError):
                continue
            if result == dict(read=proof):
                for earlier in rows:
                    if earlier["state"] == "mail":
                        earlier.update(state="received", via="read")
                        changed = True
                    if earlier is row:
                        break
        if changed:
            self.save(b, rows)
            if any(r["state"] == "mail" for r in rows):
                self.mail(b, dst, rows)
            else:
                try:
                    self.help.publish(
                        folder,
                        inbox_name(b),
                        dict(request=b["help"]["tag"], updates=[]),
                    )
                except (OSError, Rejected, ValueError, RuntimeError):
                    pass

    def progress(self, b, turn, api, dst, member, active):
        """Run on the target's own dispatch lane, before ordinary FIFO work."""
        while True:
            with self.s.lock:
                rows = self.rows(b)
                if (
                    not rows
                    or self.s.get(b["id"]) != b
                    or not self.help.valid(self.help.team.get(), b)
                ):
                    return
                if turn["id"] != b.get("turn"):
                    return
                inputs = [i for i in turn["items"] if i["type"] == "userMessage"]
                if not inputs or not original(b, turn, inputs[0]):
                    return
                changed = False
                for row in rows:
                    if row["state"] == "waiting" and row["tag"] in b.get(
                        "includedUpdates", []
                    ):
                        row.update(state="received", via="original")
                        changed = True
                    elif (
                        row["state"] == "uncertain"
                        and sum(
                            bool(matches(i, row["client"], row["note"]))
                            for i in inputs[1:]
                        )
                        == 1
                    ):
                        row.update(state="received", via="steer")
                        changed = True
                if changed:
                    self.save(b, rows)
                if any(r["state"] == "mail" for r in rows):
                    self.acknowledge(b, dst, rows)
                if not active or not self.valid_inputs(b, turn, inputs, final=False):
                    return
                row = next((r for r in rows if r["state"] == "waiting"), None)
                if row is None:
                    return
                tag = row["tag"]
                steer = getattr(api, "steer_collaboration", None)
                if (
                    not steer
                    or b.get("queue_id")
                    or any(r["state"] == "mail" for r in rows)
                ):
                    row.update(state="mail", token=uuid.uuid4().hex)
                    self.save(b, rows)
                    self.mail(b, dst, rows)
                    continue
                client = str(uuid.uuid4())
                note = notice(b, row)
                # Commit before crossing the writer boundary. Restart, timeout
                # or a missing response must never cause another send.
                row.update(state="uncertain", client=client, note=note)
                self.save(b, rows)
            try:
                result = steer(
                    member,
                    dst,
                    [dict(type="text", text=note, text_elements=[])],
                    client,
                    turn["id"],
                )
                if result != (turn["id"], "插话"):
                    return
                outcome = "received"
            except Busy:
                outcome = "mail"
            except Rejected:
                outcome = "failed"
            except Exception:
                return
            with self.s.lock:
                if self.s.get(b["id"]) != b or not self.help.valid(
                    self.help.team.get(), b
                ):
                    return
                rows = self.rows(b)
                (row,) = [r for r in rows if r["tag"] == tag]
                if row.get("client") != client or row["state"] != "uncertain":
                    return
                if outcome == "received":
                    row.update(state=outcome, via="steer", confirmed=True)
                else:
                    row.pop("note")
                    row.pop("client")
                    row.update(state=outcome)
                    if outcome == "mail":
                        row["token"] = uuid.uuid4().hex
                self.save(b, rows)
                if outcome == "mail":
                    self.mail(b, dst, rows)
                self.help.d.wake.set()

    def valid_inputs(self, b, turn, inputs, *, final=True):
        # Only the exact, ordered, service-authored additions are part of
        # this request. Unrelated steering must never reach the requester.
        expected = [r for r in self.rows(b) if r.get("client") and r["tag"] not in b.get("pastUpdates", ())]
        if not inputs or len(inputs) - 1 > len(expected):
            return False
        if any(
            not matches(i, r["client"], r["note"], confirmed=r.get("confirmed", False))
            for i, r in zip(inputs[1:], expected)
        ):
            return False
        if not final:
            return True
        if len(inputs) - 1 != len(expected) or any(
            r["state"] != "received" for r in expected
        ):
            return False
        if expected:
            if not original(b, turn, inputs[0]):
                return False
            last = max(
                i for i, it in enumerate(turn["items"]) if it["type"] == "userMessage"
            )
            return any(
                it["type"] == "agentMessage"
                and it.get("phase") in (None, "final_answer")
                and it.get("text")
                for it in turn["items"][last + 1 :]
            )
        return True
