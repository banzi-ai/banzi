"""Swap verified message handlers over one synthetic Feishu and Codex session."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import bridge
from native import key
from tests import test_dispatcher2 as fixtures


class CommunicationUpdate(TestCase):
    def setUp(self):
        case = self.case = fixtures.DispatcherTest()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.b = case.b
        self.pipe = self.b.pipes["deputy"]
        self.history = []
        self.old = self.version("old")
        self.new = self.version("new")
        self.b.units = SimpleNamespace(current=self.old)

    def version(self, label, pause=None):
        history = self.history

        class Implementation(bridge.Bridge):
            def __init__(self, *args, **kwargs):
                raise AssertionError("Must not construct a second bridge")

            def _dispatch(self, mid, binding, x):
                if pause:
                    pause()
                return super()._dispatch(mid, binding, x)

            def receive(self, mid, binding, x):
                history.append((label, "in", x["message"]))
                return super().receive(mid, binding, x)

            def ack(self, b):
                history.append((label, "ack", b["origin"]["message"]))
                return super().ack(b)

            def access(self, b):
                history.append((label, "access", b["origin"]["message"]))
                return super().access(b)

            def send(self, b, text, paths):
                history.append((label, "send", b["origin"]["message"]))
                return super().send(b, text, paths)

        module = SimpleNamespace(COMM_PROTOCOL=1, Bridge=Implementation)
        return SimpleNamespace(comm=bridge.comm_unit(self.b, module))

    def test_room_lane_pins_dispatch_then_uses_new_code_in_order(self):
        entered, release = Event(), Event()

        def pause():
            entered.set()
            if not release.wait(5):
                raise AssertionError("Test dispatch timed out")

        self.b.units.current = self.version("old", pause)
        lane = Queue()
        for n in (1, 1, 2):
            event = dict(
                type="in",
                union="on_A",
                message="om_" + str(n),
                chat="oc_room",
                at=3000 + n,
                files=[],
                text="Hello",
                group=True,
                groupProof=f"{n:064x}",
                groupName="Example",
            )
            event["from"] = "ou_A"
            self.b.inbox.put(("deputy", self.case.binding, event))
            self.b._consume([lane])
        lane.put(None)
        with ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.b._room_worker, lane)
            try:
                self.assertTrue(entered.wait(5))
                self.b.units.current = self.new
            finally:
                release.set()
            worker.result(5)
        self.assertEqual(
            self.history,
            [("old", "in", "om_1"), ("new", "in", "om_1"), ("new", "in", "om_2")],
        )
        self.assertEqual(self.b.inbox.unfinished_tasks, 0)
        rows = sorted(self.case.d.batch(), key=lambda b: b["arrival"])
        self.assertEqual([b["origin"]["message"] for b in rows], ["om_1", "om_2"])
        self.assertEqual(len({b["thread"] for b in rows}), 1)

    def test_active_codex_turn_and_reply_not_reissued_on_swap_or_rollback(self):
        c = self.case.group_message()
        self.case.pump(c)
        turn = self.case.current(c)
        self.assertEqual(turn["status"], "inProgress")
        self.b.units.current = self.new
        self.assertIs(self.b.pipes["deputy"], self.pipe)
        self.assertIs(self.case.current(c), turn)
        self.case.finish(c, "Done")
        self.b.units.current = self.old
        self.case.group_message()
        self.case.pump(c)
        self.assertEqual(
            [op for op, _ in self.case.log], ["send", "turn/start", "send"]
        )
        self.assertEqual([p["text"] for p in self.case.sent()], ["已读", "Done"])
        self.assertIn(("old", "ack", "om_group1"), self.history)
        self.assertIn(("new", "send", "om_group1"), self.history)
        self.assertEqual(len(self.case.d.batch()), 1)

    def test_multipart_send_pins_access_and_receipts_to_original_binding(self):
        self.case.group_message()
        (job,) = self.case.d.batch()
        self.history.clear()

        def switch(op, **kw):
            if op == "send":
                self.b.units.current = self.new
            return self.case.pipe(op, **kw)

        with patch.object(self.pipe, "call", side_effect=switch):
            status, receipts = self.case.d.sender(job, "Body", ["sample.txt"])
        self.assertEqual(status, "飞书已接受")
        self.assertEqual(len(receipts), 2)
        self.assertEqual(
            [m[:2] for m in self.history],
            [
                ("old", "send"),
                ("old", "access"),
                ("old", "access"),
            ],
        )
        for n, receipt in enumerate(receipts):
            row = self.b.s.get("receipt:" + key(job["id"], n))
            self.assertEqual(row["receipt"], receipt)
            self.assertEqual(self.case.sent()[n]["token"], key(job["id"], n)[:32])
        self.assertTrue(self.case.d.check(job))
        self.assertEqual(self.history[-1][:2], ("new", "access"))
        team = self.case.team.get()
        team["apps"]["deputy"]["version"] = "changed"
        self.case.team.save(team)
        self.assertEqual(self.case.d.ack(job), {"state": "已停止"})
        self.assertEqual(self.case.d.sender(job, "Stale", []), ("已停止", []))
        self.assertEqual(len(self.case.sent()), 2)

    def test_retry_survives_without_another_subscription(self):
        with patch.object(self.pipe, "call", return_value={"ok": None}):
            self.assertIsNone(self.case.group_message())
        (slot,) = self.b._media_due
        self.b.units.current = self.new
        self.b._media_due[slot] = 0
        self.b._retry_media()
        self.assertEqual(self.b.inbox.qsize(), 1)
        self.b._consume()
        self.assertFalse(self.b.s.get(slot))
        self.assertFalse(self.old.comm._media_due)
        self.assertEqual(len(self.case.d.batch()), 1)
        self.assertEqual(self.history[-1], ("new", "in", "om_group1"))
        self.assertIs(self.new.comm.inbox, self.b.inbox)
        self.assertIs(self.old.comm.pipes, self.b.pipes)

    def test_lost_delivery_receipt_during_handoff_is_never_replayed(self):
        c = self.case.receive()
        self.case.pump(c)
        self.case.loss = "Done"

        def switch(op, **kw):
            if op == "send":
                self.b.units.current = self.new
            return self.case.pipe(op, **kw)

        with patch.object(self.pipe, "call", side_effect=switch):
            self.case.finish(c)
        self.assertIs(self.b.units.current, self.new)
        self.case.receive()
        self.case.pump(c)
        (row,) = self.case.d.batch()
        self.assertEqual(row["status"], "回执不明")
        self.assertEqual([p["text"] for p in self.case.sent()], ["已读", "Done"])

    def test_protocol_mismatch_or_foreign_transport_fails_closed(self):
        with self.assertRaises(ValueError):
            bridge.comm_unit(
                self.b, SimpleNamespace(COMM_PROTOCOL=2, Bridge=bridge.Bridge)
            )
        with self.assertRaises(ValueError):
            bridge.comm_unit(self.b, SimpleNamespace(COMM_PROTOCOL=1, Bridge=object))
        self.assertIs(self.b.units.current, self.old)
        foreign = bridge.Bridge(self.case.team, SimpleNamespace(s=self.b.s))
        self.b.units.current = SimpleNamespace(comm=bridge.comm_unit(foreign, bridge))
        with self.assertRaises(RuntimeError):
            self.case.group_message()
        self.assertFalse(self.case.d.batch())
        self.assertFalse(self.case.log)
