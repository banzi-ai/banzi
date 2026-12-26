"""Exercise in-process task upgrades using a private store and simulated transports."""

import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import messages
import native
from tests import test_dispatcher2 as base


class TaskHandoff(TestCase):
    start_dispatcher = base.DispatcherTest.start_dispatcher
    pipe = base.DispatcherTest.pipe
    receive = base.DispatcherTest.receive
    group_message = base.DispatcherTest.group_message
    helper = base.DispatcherTest.helper
    steer_help = base.DispatcherTest.steer_help
    request_help = base.DispatcherTest.request_help
    help_chat = base.DispatcherTest.help_chat
    update_help = base.DispatcherTest.update_help
    pump = base.DispatcherTest.pump
    current = base.DispatcherTest.current
    finish = base.DispatcherTest.finish
    sent = base.DispatcherTest.sent

    def setUp(self):
        base.DispatcherTest.setUp(self)
        self.called = []
        self.units = self.d.units = SimpleNamespace()
        self.old = self.switch("old")

    def switch(self, name):
        events = self.called
        writer = type("Writer", (), {})

        class Version(messages.Dispatcher):
            def _pump_thread(self, cid, tid):
                if native._task_connection.get() is not writer:
                    raise AssertionError("Wrong writer for this generation")
                events.append((name, "poll", tid))
                return super()._pump_thread(cid, tid)

            def _route_pending(self, cid):
                events.append((name, "route", cid))
                return super()._route_pending(cid)

            def _accept(self, c, *args, **kwargs):
                events.append((name, "accept", c["cid"]))
                return super()._accept(c, *args, **kwargs)

        module = SimpleNamespace(TASK_PROTOCOL=messages.TASK_PROTOCOL, Dispatcher=Version)
        unit = messages.task_unit(self.d, module)
        type(unit).writer_connection = writer
        self.units.current = SimpleNamespace(tasks=unit)
        return unit

    @staticmethod
    def job(c):
        return c["cid"], c["thread"]

    def test_pending_switches_but_poll_and_reply_stay_with_original(self):
        a = self.receive(1)
        self.pump(a)
        b = self.receive(2, who="B")
        new = self.switch("new")
        self.assertIs(self.d.__dict__, new.__dict__)
        self.assertIsNot(type(new).writer_connection, type(self.old).writer_connection)
        self.pump(b)
        self.assertIn(("new", "route", b["cid"]), self.called)
        self.assertIs(self.d._task_units[self.job(a)], self.old)
        self.assertIs(self.d._task_units[self.job(b)], new)
        self.called.clear()
        self.finish(a, "Old answer")
        self.assertIn(("old", "poll", a["thread"]), self.called)
        self.assertNotIn(self.job(a), self.d._task_units)
        self.receive(1)
        self.assertEqual(len(self.d.batch(a["cid"])), 1)
        self.finish(b, "New answer")
        self.pump(a)
        self.assertEqual([p["text"] for p in self.sent()],
                         ["收到", "收到", "Old answer", "New answer"])
        self.assertEqual(self.d._task_units, {})
        self.assertIsNone(native._task_connection.get())
        self.receive(3)
        self.assertIn(("new", "accept", a["cid"]), self.called)

    def test_group_waiter_is_not_started_by_the_retiring_unit(self):
        c = self.group_message(1)
        self.pump(c)
        second = self.group_message(2, who="B")
        self.assertEqual(self.job(c), self.job(second))
        self.pump(c)
        new = self.switch("new")
        self.finish(c, "First")
        self.assertIs(self.d._task_units[self.job(c)], new)
        self.finish(c, "Second")
        self.assertEqual([(p["to"], p["text"]) for p in self.sent()], [
            ("ou_A", "收到"), ("ou_B", "收到"), ("ou_A", "First"), ("ou_B", "Second"),
        ])

    def test_lost_start_receipt_survives_an_update_without_resubmission(self):
        self.writer.error = "committed"
        c = self.receive(1)
        self.pump(c)
        self.assertEqual(self.d.batch(c["cid"])[0]["status"], "核实中")
        self.writer.error = None
        self.switch("new")
        self.pump(c)
        self.assertIs(self.d._task_units[self.job(c)], self.old)
        self.finish(c)
        self.assertEqual(sum(op == "turn/start" for op, _ in self.log), 1)
        self.assertEqual([p["text"] for p in self.sent()], ["收到", "Done"])

    def test_busy_does_not_pin_an_unsubmitted_job(self):
        c = self.receive(1)
        self.writer.error = "busy"
        self.pump(c)
        self.assertNotIn(self.job(c), self.d._task_units)
        new = self.switch("new")
        self.pump(c)
        self.assertIs(self.d._task_units[self.job(c)], new)
        self.finish(c)
        self.assertEqual([p["text"] for p in self.sent()], ["收到", "Done"])

    def test_update_during_payload_preparation_leaves_new_work_queued(self):
        c = self.receive(1)
        note = self.old.note

        def prepare(*args):
            self.switch("new")
            return note(*args)

        with patch.object(type(self.old), "note", side_effect=prepare):
            self.pump(c)
        self.assertEqual(self.d.batch(c["cid"])[0]["status"], "排队")
        self.assertNotIn(self.job(c), self.d._task_units)
        self.assertFalse(any(op == "turn/start" for op, _ in self.log))
        self.pump(c)
        self.assertIs(self.d._task_units[self.job(c)], self.units.current.tasks)
        self.finish(c)
        self.assertEqual([p["text"] for p in self.sent()], ["收到", "Done"])

    def test_update_during_a_delivery_cannot_create_a_second_writer(self):
        c = self.receive(1)
        self.pump(c)
        turn = self.current(c)
        turn["items"].append(dict(type="agentMessage", phase="final_answer", text="Done"))
        turn.update(status="completed", completedAt=turn["startedAt"] + 1)
        entered, release = threading.Event(), threading.Event()
        sender = self.d.sender

        def delayed(*args):
            entered.set()
            if not release.wait(10):
                raise TimeoutError
            return sender(*args)

        with patch.object(self.d, "sender", delayed):
            thread = threading.Thread(target=self.d.work, args=(self.job(c),))
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                new = self.switch("new")
                new.work(self.job(c))
                self.assertEqual(self.d.batch(c["cid"])[0]["status"], "交付中")
            finally:
                release.set()
                thread.join(10)
            self.assertFalse(thread.is_alive())
        self.pump(c)
        self.assertEqual([p["text"] for p in self.sent()], ["收到", "Done"])
        self.assertEqual(self.d.batch(c["cid"])[0]["status"], "飞书已接受")

    def test_correction_goes_to_old_collaboration_then_new_request_switches(self):
        target = self.app.owner(self.helper())
        src = self.app.owner("deputy")
        self.team.mockapi.steer_collaboration = self.steer_help
        original = self.request_help(src)
        self.pump(target)
        first = self.help_chat(target)
        new = self.switch("new")
        update = self.update_help(src)
        later = self.request_help(src, tag="later_request_b")
        self.pump(target, 2)
        self.d.help.scan()
        self.assertEqual(update(), dict(status="received", via="steer"))
        second = self.help_chat(target, "later_request_b")
        self.assertEqual(later()["status"], "running")
        self.assertIs(self.d._task_units[self.job(first)], self.old)
        self.assertIs(self.d._task_units[self.job(second)], new)
        self.finish(second, "Next")
        self.assertIs(self.d._task_units[self.job(first)], self.old)
        self.finish(first, "Adjusted")
        self.d.help.scan()
        self.assertEqual((original()["answer"], later()["answer"]), ("Adjusted", "Next"))
        self.assertEqual(sum(op == "turn/steer" for op, _ in self.log), 1)
        self.assertEqual(sum(op == "turn/start" for op, _ in self.log), 2)

    def test_helper_client_uses_guest_grants_but_writer_only_sees_child(self):
        mid = self.helper()
        src = self.receive(1, "Help")
        self.request_help(src)
        dest = self.team.get()["chats"][src["uid"] + ":" + mid]
        [pending] = self.d.batch(dest["cid"])
        self.d.help.prepare(pending)
        child = self.help_chat(dest)
        with patch.object(self.team, "client", wraps=self.team.client) as client:
            self.pump(dest)
            client.assert_called_once_with(dest)
        self.assertFalse(self.team.mockapi.read(dest)["turns"])
        self.assertEqual(self.current(child)["status"], "inProgress")
        self.assertIn("交付/" + child["dialog"], self.current(child)["items"][0]["content"][0]["text"])

    def test_incompatible_generation_rejected_without_swapping(self):
        for invalid in (
            SimpleNamespace(TASK_PROTOCOL=0, Dispatcher=messages.Dispatcher),
            SimpleNamespace(TASK_PROTOCOL=messages.TASK_PROTOCOL, Dispatcher=SimpleNamespace(
                IN_FLIGHT=frozenset({"排队"}))),
        ):
            with self.assertRaises(ValueError):
                messages.task_unit(self.d, invalid)
        self.assertIs(self.units.current.tasks, self.old)

    def test_revoked_conversation_cannot_be_delivered_after_a_rollback(self):
        c = self.receive(1)
        self.pump(c)
        self.switch("new")
        t = self.team.get()
        t["revoked"].append(c["cid"])
        self.team.save(t)
        self.d.stop(c["cid"])
        self.assertEqual(self.d._task_units, {})
        self.units.current = SimpleNamespace(tasks=self.old)
        self.finish(c, "Must not be delivered")
        self.assertEqual([p["text"] for p in self.sent()], ["收到"])
        self.assertEqual(self.d.batch(c["cid"])[0]["status"], "已停止")

    def test_wrong_queue_is_not_a_valid_candidate(self):
        c = self.receive(1)
        self.units.current = SimpleNamespace(tasks=messages.task_unit(
            messages.Dispatcher(self.team), messages))
        with self.assertRaises(RuntimeError):
            self.pump(c)
        self.assertFalse(self.sent())
        self.assertEqual(self.d.batch(c["cid"])[0]["status"], "排队")
        self.assertFalse(self.d.gates[c["cid"], None].locked())
