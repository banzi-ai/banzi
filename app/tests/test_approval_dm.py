"""One-time human checks against in-memory Feishu fixtures only."""
import json
import re
import threading
import time
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import bridge
import native
import plan_reports as dm
from tests import test_unified_bridge


class ApprovalDM(TestCase):
    def setUp(self):
        f = self.f = test_unified_bridge.UnifiedBridgeTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.b = f.bridge
        self.b.status["helper"] = dict(state="已连接")
        self.chat = f.team.get()["chats"]["owner:helper"]
        self.req = dict(id=1, method="item/commandExecution/requestApproval",
                        params=dict(threadId=self.chat["thread"], itemId="item", turnId="turn",
                                    command="Write-Output Hello", cwd=self.chat["cwd"],
                                    kind="humanCommand", availableDecisions=["accept", "decline"]))
        self.calls = []
        self.pipe = f.pipe
        self.pipe.call.return_value = dict(state="飞书已接受", receipt="om_gate")
        self.board = dm._approval_board(self.b)[1]

    def wait(self, predicate):
        for i in range(200):
            if predicate():
                return
            time.sleep(.01)
        self.fail("approval not delivered")

    def offer(self, request=None, item=None, mid="helper", receipt="om_gate", via=None):
        cancel = dm.defer(self.b, self.chat, request or self.req, item, self.calls.append)
        self.addCleanup(cancel)
        self.wait(lambda: (mid, receipt) in self.board)
        text = (via or self.pipe).call.call_args.kwargs["text"]
        code, = re.findall("同意本次 ([0-9]{2})", text)
        self.assertIn("拒绝 " + code, text)
        return dict(type="in", message="om_test", chat="oc_DM", parent_id=receipt,
                    files=[], text="同意本次 " + code, **{"from": "ou_owner"}, union="on_owner")

    def test_authentic_quote_consumed_exactly_once_and_does_not_start_a_turn(self):
        reply = self.offer()
        kwargs = self.pipe.call.call_args.kwargs
        self.assertEqual(kwargs["to"], "ou_owner")
        self.assertEqual(kwargs["planOwner"], dict(clientId="cli_test", principal="on_owner"))
        self.assertNotIn("message", kwargs)
        self.assertIn("Write-Output Hello", kwargs["text"])
        self.assertNotIn(self.chat["cwd"], kwargs["text"])
        for edits in [{"text":"同意"}, {"text":"同意本次 12345"}, {"parent_id":None},
                      {"parent_id":"om_other"}, {"group":True}, {"union":"on_second"},
                      {"files":[{}]}, {"from":"ou_second"}, {"message":"om_gate"}]:
            self.assertTrue(dm.receive(self.b, "helper", self.f.binding, {**reply, **edits}))
        self.assertEqual(self.calls, [])
        view = bridge.comm_unit(self.b, bridge)
        self.b.units = SimpleNamespace(current=SimpleNamespace(comm=view))
        for i in range(2):
            view.receive("helper", self.f.binding, reply)
        self.assertEqual(self.calls, [dict(decision="accept")])
        self.assertEqual(self.f.d.batch(), [])
        self.assertFalse(self.board)
        self.assertEqual(self.pipe.call.call_count, 1)

    def test_cancel_only_is_disclosed_and_never_becomes_a_policy_grant(self):
        self.req["params"]["availableDecisions"] = [
            "accept", {"acceptWithExecpolicyAmendment": {}}, "cancel"]
        x = self.offer()
        self.assertIn("拒绝会停止本轮任务", self.pipe.call.call_args.kwargs["text"])
        x["text"] = x["text"].replace("同意本次 ", "拒绝　 ")
        self.b.receive("helper", self.f.binding, x)
        self.assertEqual(self.calls, [dict(decision="cancel")])

    def test_live_request_to_owner_and_back_through_original_pipe(self):
        # Nothing executable: the test pipe records JSON, not a real command.
        client = native.Native(".")
        client.report_bridge = self.b
        writer = client._connect()
        proc = writer.proc = Mock()
        proc.poll.return_value = None
        writer.resumed = self.chat["thread"]
        writer.started = writer.turn = self.req["params"]["turnId"]
        client._bind_approvals(writer, self.chat)
        self.addCleanup(writer._approvals.clear)
        self.assertIsNone(writer._respond(proc, self.req))
        self.wait(lambda: self.board)
        code, = re.findall("同意本次 ([0-9]{2})", self.pipe.call.call_args.kwargs["text"])
        reply = dict(type="in", chat="oc_DM", message="om_reply", files=[],
                     parent_id="om_gate", text="同意本次 " + code + "\n",
                     **{"from": "ou_owner"}, union="on_owner")
        for _ in range(2):
            self.b.receive("helper", self.f.binding, reply)
        proc.stdin.write.assert_called_once()
        self.assertEqual(json.loads(proc.stdin.write.call_args.args[0]),
                         dict(id=self.req["id"], result={"decision": "accept"}))
        self.assertFalse(self.board)
        self.assertFalse(writer._approvals.pending)
        self.assertEqual(writer.turn, "turn")
        self.assertEqual(self.f.d.batch(), [])

    def test_two_requests_and_late_replay(self):
        with patch.object(dm.secrets, "choice", side_effect=lambda choices: choices[0]):
            x = self.offer()
            self.pipe.call.return_value = dict(state="飞书已接受", receipt="om_second")
            y = self.offer({**self.req, "id":2}, receipt="om_second")
        self.assertEqual(x["text"], "同意本次 00")
        self.assertEqual(y["text"], "同意本次 01")
        self.b.receive("helper", self.f.binding, dict(x, text=y["text"]))
        self.assertEqual(self.calls, [])
        self.b.receive("helper", self.f.binding, dict(y, text="拒绝 01"))
        self.b.receive("helper", self.f.binding, x)
        self.assertEqual(self.calls, [dict(decision="decline"), dict(decision="accept")])
        self.assertFalse(self.board)
        self.assertFalse(self.b._transport._approval_codes)

    def test_leading_zero_and_exact_width(self):
        self.assertEqual(dm._CODES, tuple(f"{n:02d}" for n in range(100)))
        with patch.object(dm.secrets, "choice", return_value="07"):
            x = self.offer()
        self.assertEqual(x["text"], "同意本次 07")
        for bad in ("7", "007", "000007", "08", "０７", "07 later"):
            self.b.receive("helper", self.f.binding, dict(x, text="同意本次 " + bad))
        self.assertEqual(self.calls, [])
        self.b.receive("helper", self.f.binding, dict(x, text="Approve once 07"))
        self.assertEqual(self.calls, [dict(decision="accept")])

    def test_live_old_prompt_needs_its_original_full_code(self):
        x = self.offer()
        # A pending request from the previous generation retains its own code.
        self.board["helper", "om_gate"].code = "284107"
        self.b.receive("helper", self.f.binding, dict(x, text="同意本次 07"))
        self.assertEqual(self.calls, [])
        self.b.receive("helper", self.f.binding, dict(x, text="拒绝 284107"))
        self.assertEqual(self.calls, [dict(decision="decline")])

    def test_secondary_scanner_never_receives_lead_approval(self):
        t = self.f.team.get()
        t["members"]["deputy"] = dict(t["members"]["helper"], id="deputy", name="Lead")
        t["chats"]["owner:deputy"] = dict(self.chat, member="deputy", cid="owner:deputy", thread="desk")
        t["apps"]["deputy"] = deepcopy(self.f.binding)
        t["apps"]["helper"] = dict(principal="on_second", version="v2",
                                   app=dict(client_id="cli_two", user_info=dict(open_id="ou_two")))
        self.f.team.save(t)
        other = Mock()
        self.b.pipes["deputy"] = other
        self.b.status["deputy"] = dict(state="已连接")
        other.call.return_value = dict(state="飞书已接受", receipt="om_gate")
        self.chat = t["chats"][self.f.cid]
        # The request runs in the guest's workspace. An unrelated owner's
        # long temporary path must not be passed as the guest's command cwd.
        self.req["params"].update(threadId=self.chat["thread"], cwd=self.chat["cwd"])
        reply = self.offer(mid="deputy", via=other)
        self.pipe.call.assert_not_called()
        self.assertIn("Helper", other.call.call_args.kwargs["text"])
        self.assertIn("[当前工作区]", other.call.call_args.kwargs["text"])
        self.assertNotIn(self.f.uid, other.call.call_args.kwargs["text"])
        self.b.receive("deputy", t["apps"]["deputy"], reply)
        self.assertEqual(self.calls, [dict(decision="accept")])

    def test_approved_permissions_are_exact_and_turn_only(self):
        profile = dict(network=dict(enabled=True))
        req = deepcopy(self.req)
        req["method"] = "item/permissions/requestApproval"
        req["params"]["permissions"] = profile
        x = self.offer(req)
        self.b.receive("helper", self.f.binding, x)
        self.assertEqual(self.calls, [dict(permissions=profile, scope="turn")])

    def test_private_room_path_does_not_block_a_normal_approval(self):
        root = "C:/Example/" + "c" * 64 + "/worker"
        req = deepcopy(self.req)
        req["params"].update(cwd=root, command="Read " + root + "/notes.txt")
        _, details, _, _ = dm._approval_action(dict(self.chat, cwd=root), req, None)
        self.assertIn("notes.txt", details)
        self.assertNotIn(root, details)

    def test_visible_file_change_only(self):
        req = dict(self.req, method="item/fileChange/requestApproval")
        item = dict(id="item", type="fileChange", changes=[
            dict(path="sample.txt", kind=dict(type="update"), diff="-old\n+new")])
        x = self.offer(req, item)
        self.assertIn("sample.txt", self.pipe.call.call_args.kwargs["text"])
        self.b.receive("helper", self.f.binding, x)
        self.assertEqual(self.calls, [dict(decision="accept")])
        for context in (None, dict(item, id="other")):
            with self.assertRaises(ValueError):
                dm._approval_action(self.chat, req, context)
        req["params"]["grantRoot"] = "workspace"
        with self.assertRaises(ValueError):
            dm._approval_action(self.chat, req, item)

    def test_no_policy_amendment_or_unsafe_display(self):
        for override in (dict(availableDecisions=["acceptForSession","decline"]),
                         dict(command="echo test\u202e"), dict(command="x"*9000),
                         dict(command=""), dict(command="cmd --password example")):
            req = deepcopy(self.req)
            req["params"].update(override)
            with self.assertRaises(ValueError):
                dm._approval_action(self.chat, req, None)
        self.req["params"]["command"] = "echo token=fixture"
        dm.defer(self.b, self.chat, self.req, None, self.calls.append)
        self.wait(lambda: self.calls)
        self.assertNotIn("fixture", self.pipe.call.call_args.kwargs["text"])
        self.assertFalse(self.board)
        self.assertEqual(self.calls, [None])

    def test_disconnect_rebind_and_revoke_invalidate_prompt(self):
        x = self.offer()
        t = self.f.team.get()
        t["apps"]["helper"]["version"] = "changed"
        self.f.team.save(t)
        self.assertTrue(dm.receive(self.b, "helper", t["apps"]["helper"], x))
        t["apps"]["helper"]["version"] = "v1"
        t["revoked"].append("owner:helper")
        self.f.team.save(t)
        self.assertTrue(dm.receive(self.b, "helper", t["apps"]["helper"], x))
        self.b.pipes.clear()
        self.assertTrue(dm.receive(self.b, "helper", t["apps"]["helper"], x))
        self.assertEqual(self.calls, [])

    def test_expiration_is_not_consent(self):
        with patch.object(dm, "_APPROVAL_TTL", .15):
            x = self.offer()
            self.wait(lambda: self.calls)
        self.b.receive("helper", self.f.binding, x)
        self.assertEqual(self.calls, [None])
        self.assertFalse(self.board)
        self.assertEqual(self.f.d.batch(), [])

    def test_writer_cancelled_during_delivery_never_accepts_late_receipt(self):
        waiting, stopped = threading.Event(), threading.Event()
        running = []
        def send(*args, **kw):
            running.append(threading.current_thread())
            waiting.set()
            stopped.wait(2)
            return dict(state="飞书已接受", receipt="om_gate")
        self.pipe.call.side_effect = send
        cancel = dm.defer(self.b, self.chat, self.req, None, self.calls.append)
        self.assertTrue(waiting.wait(2))
        self.assertTrue(cancel())
        stopped.set()
        running[0].join(2)
        self.assertFalse(running[0].is_alive())
        self.assertFalse(self.board)
        self.assertEqual(self.calls, [])

    def test_uncertain_send_does_not_retry(self):
        self.pipe.call.return_value = dict(state="回执不明")
        dm.defer(self.b, self.chat, self.req, None, self.calls.append)
        self.wait(lambda: self.calls)
        self.pipe.call.assert_called_once()
        self.assertEqual(self.calls, [None])
        self.assertFalse(self.board)
