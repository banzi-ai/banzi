"""Exercise real dispatcher coalescing with an in-memory Codex writer and a fake Feishu API."""

import json
import time
from unittest import TestCase

from bridge import RoomTools
from native import key
from tests import test_dispatcher2 as demo


class RoomBatch(TestCase):
    def setUp(self):
        self.sim = sim = demo.DispatcherTest()
        self.addCleanup(sim.doCleanups)
        sim.setUp()
        sim.room_setup()

        def transport(path, *, token=None, body=None, **kwargs):
            response = sim.group_transport(path, token=token, body=body, **kwargs)
            if path.startswith("im/v1/chats/oc_second?"):
                response["data"]["chat_id"] = "oc_second"
            if path.startswith("im/v1/messages?") and body:
                response["data"]["chat_id"] = body["receive_id"]
            return response

        sim.transport.side_effect = transport

    def submit(self, *, batch=False):
        sim = self.sim
        self.chat = sim.receive(1, "First request")
        if batch:
            self.assertEqual(sim.receive(2, "Second request"), self.chat)
        sim.pump(self.chat, 2)
        self.jobs = sim.d.batch(self.chat["cid"])
        self.turn = sim.current(self.chat)
        self.assertEqual(len(self.jobs), 2 if batch else 1)
        self.assertEqual(len({b["client"] for b in self.jobs}), 1)
        self.assertEqual({b["turn"] for b in self.jobs}, {self.turn["id"]})
        self.assertEqual(len(self.turn["items"]), 1)
        self.assertEqual(len(self.turn["items"][0]["content"]), len(self.jobs))

    def route(self, index, ref, chat):
        sim = self.sim
        job = self.jobs[index]
        for action, fields in (("link", dict(chat=chat)), ("route", {})):
            tool = RoomTools(sim.b, self.chat, job)
            result = tool.run(f"room-batch-{action}-{index}", dict(action=action, ref=ref, **fields))
            self.assertEqual(result["state"], "done")
        return sim.team.s.get("room-route:" + job["id"])

    def test_two_jobs_one_input_neither_target_gets_a_mixed_answer(self):
        self.submit(batch=True)
        self.route(0, "one", "oc_room")
        self.route(1, "two", "oc_second")
        self.sim.finish(self.chat, "Combined answer")
        self.assertEqual(self.sim.messages, [])
        self.assertEqual([b.get("roomDelivery") for b in self.sim.d.batch(self.chat["cid"])],
                         ["failed", "failed"])

    def test_only_one_route_still_blocks_the_combined_answer(self):
        self.submit(batch=True)
        self.route(1, "one", "oc_room")
        self.sim.finish(self.chat, "Combined answer")
        self.assertEqual(self.sim.messages, [])

    def test_same_room_is_not_an_exception_for_multiple_jobs(self):
        self.submit(batch=True)
        self.route(0, "one", "oc_room")
        tool = RoomTools(self.sim.b, self.chat, self.jobs[1])
        result = tool.run("room-batch-route-1", dict(action="route", ref="one"))
        self.assertEqual(result["state"], "done")
        self.sim.finish(self.chat, "Combined answer")
        self.assertEqual(self.sim.messages, [])

    def test_hidden_sibling_still_blocks_after_restart(self):
        self.submit(batch=True)
        self.route(1, "one", "oc_room")
        first, second = self.jobs
        # Even a partial echo with a matching digest does not remove a
        # sibling from the persisted client and turn ownership record.
        parts = self.turn["items"][0]["content"]
        del parts[0]
        self.sim.d.change(first, "完成")
        self.sim.d.change(second, "已提交", inputDigest=key(parts[0]["text"]))
        self.sim.start_dispatcher()
        self.sim.finish(self.chat, "Combined answer")
        self.assertEqual(self.sim.messages, [])

    def test_unmatched_echo_never_leaves_source(self):
        self.submit()
        self.route(0, "one", "oc_room")
        self.turn["items"][0]["content"][0]["text"] = "Different input"
        self.sim.finish(self.chat, "Unverified answer")
        self.assertEqual(self.sim.messages, [])

    def test_steer_with_single_visible_echo_cannot_take_over_a_shared_turn(self):
        self.submit()
        first = self.jobs[0]
        self.sim.receive(2, "Correction")
        self.sim.pump(self.chat, 2)
        self.jobs = self.sim.d.batch(self.chat["cid"])
        second = next(b for b in self.jobs if b["id"] != first["id"])
        self.assertEqual(second["turn"], first["turn"])
        self.assertNotEqual(second["client"], first["client"])
        self.route(self.jobs.index(second), "one", "oc_room")
        self.assertEqual(len(self.turn["items"]), 2)
        del self.turn["items"][0]
        self.sim.finish(self.chat, "Mixed turn")
        self.assertEqual(self.sim.messages, [])

    def test_single_input_preserves_durable_deduplication(self):
        self.submit()
        route = self.route(0, "one", "oc_room")
        reply = dict(type="agentMessage", phase="final_answer", text="Reviewed")
        self.turn["items"].append(reply)
        self.turn.update(status="completed", completedAt=time.time())
        sim = self.sim
        self.assertEqual(sim.d.help.deliver_room(self.chat, self.chat, self.jobs[0], self.turn, reply, route),
                         "done")
        # The operation was recorded, but the dispatcher had no chance to
        # persist the terminal job state before it restarted.
        sim.start_dispatcher()
        sim.pump(self.chat, 2)
        self.assertEqual([json.loads(m["content"])["text"] for m in sim.messages], ["Reviewed"])
        self.assertEqual(sim.d.batch(self.chat["cid"])[0]["roomDelivery"], "done")
