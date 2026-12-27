"""Incoming approval replies, using a temporary store and no real transport."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import bridge
import plan_reports
from native import Rejected
from tests import test_unified_bridge


class ApprovalInbound(TestCase):
    def setUp(self):
        fixture = self.f = test_unified_bridge.UnifiedBridgeTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.b = fixture.bridge
        self.x = {
            "type": "in", "from": "ou_owner", "union": "on_owner",
            "chat": "oc_owner", "message": "om_answer", "at": 1122,
            "files": [], "text": "同意本次 07", "parent_id": "om_request",
        }
        self.offer = self.enterContext(patch.object(plan_reports, "receive", return_value=True))

    def receive(self, **changes):
        self.b.receive("helper", self.f.binding, {**self.x, **changes})

    def test_current_generation_handles_owner_reply_before_normal_inbox(self):
        view = bridge.comm_unit(self.b, bridge)
        self.b.units = SimpleNamespace(current=SimpleNamespace(comm=view))
        self.b.inbox.put(("helper", self.f.binding, self.x))
        self.b._consume()
        self.offer.assert_called_once_with(view, "helper", self.f.binding, self.x)
        self.assertIs(view._transport, self.b)
        self.assertFalse(self.b.s.keys("hold:"))
        self.assertEqual(self.f.d.batch(), [])
        self.f.pipe.call.assert_not_called()

    def test_replayed_reply_and_missing_quote_go_through_same_control_filter(self):
        # Catch-up may repeat a control reply with the original parent omitted.
        # Neither replay should be converted to a new user request.
        self.receive()
        again = dict(self.x)
        del again["parent_id"]
        self.b._dispatch("helper", self.f.binding, again)
        self.assertEqual(self.offer.call_count, 2)
        self.assertNotIn("parent_id", self.offer.call_args.args[3])
        self.assertEqual(self.f.d.batch(), [])

    def test_unrelated_reply_keeps_quote_and_is_accepted_once(self):
        self.offer.return_value = False
        for _ in range(2):
            self.receive(text="继续", parent_id="om_other")
        self.offer.assert_called_once()
        [job] = self.f.d.batch()
        self.assertEqual(job["origin"]["parent_id"], "om_other")

    def test_group_guests_and_other_owners_do_not_reach_approval_handler(self):
        with patch.object(self.b, "_receive_group") as room:
            self.receive(group=True, groupProof="0"*64)
            room.assert_called_once()
        self.f.pipe.call.return_value = {"ok": True}
        for who in ("guest", "second"):
            self.receive(**{"from": "ou_" + who, "union": "on_" + who, "message": "om_" + who})
        self.assertEqual(len(self.f.d.batch()), 2)
        self.offer.assert_not_called()

    def test_media_cannot_be_a_decision(self):
        with patch.object(bridge, "receive_files", return_value=[]) as files:
            self.receive(files=["staged"], mediaProof="0"*64)
            files.assert_called_once()
        self.offer.assert_not_called()

    def test_missing_owner_stale_binding_and_mismatched_identity(self):
        with self.assertRaises(Rejected):
            self.receive(union="on_else")
        with self.assertRaises(Rejected):
            self.b.receive("helper", dict(self.f.binding, version="stale"), self.x)
        t = self.f.team.get()
        t["owners"] = []
        self.f.team.save(t)
        with self.assertRaises(Rejected):
            self.receive()
        self.offer.assert_not_called()
        self.assertEqual(self.f.d.batch(), [])

    def test_revoked_owner_chat_never_reaches_control_or_normal_inbox(self):
        t = self.f.team.get()
        t["revoked"].append("owner:helper")
        self.f.team.save(t)
        self.receive()
        self.offer.assert_not_called()
        self.assertEqual(self.f.d.batch(), [])
