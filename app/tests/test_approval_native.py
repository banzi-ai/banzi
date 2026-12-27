"""In-memory Codex and DM transports. Never issue a command or contact Feishu."""

import json
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import Mock, patch

import native
import plan_reports


class ApprovalRPC(TestCase):
    def setUp(self):
        self.chat = dict(thread="thread", member="member", cid="owner:member", uid="owner")
        self.client = native.Native(".")
        self.client.report_bridge = object()
        self.api = self.client._connect()
        self.proc = self.api.proc = Mock()
        self.proc.poll.return_value = None
        self.api.resumed, self.api.turn, self.api.started = "thread", "turn", "turn"
        self.client._bind_feedback(self.api)
        self.client._bind_approvals(self.api, self.chat)
        self.tickets = []
        self.defer = self.enterContext(patch.object(plan_reports, "defer",
                                                    side_effect=self.record, create=True))

    def record(self, bridge, chat, req, context, respond):
        self.assertIs(bridge, self.client.report_bridge)
        cancel = Mock()
        self.tickets.append((respond, cancel))
        return cancel

    def request(self, rid=0, action="commandExecution", **params):
        fields = dict(threadId="thread", turnId="turn", itemId="item")
        fields.update(params)
        return dict(id=rid, method="item/" + action + "/requestApproval", params=fields)

    def notice(self, method, **params):
        fields = dict(threadId="thread", turnId="turn")
        fields.update(params)
        self.api._notice(self.proc, dict(method=method, params=fields))

    def replies(self):
        return [json.loads(call.args[0]) for call in self.proc.stdin.write.call_args_list]

    def test_only_bound_writer_advertises_human_capability(self):
        self.assertEqual(self.client.reader._capabilities(), dict(experimentalApi=True))
        self.assertEqual(self.client._connect()._capabilities(), dict(experimentalApi=True))
        self.assertEqual(self.api._capabilities(), dict(experimentalApi=True, requiredHumanApproval=True))
        self.api.shared_reader = True
        self.assertNotIn("requiredHumanApproval", self.api._capabilities())
        self.assertEqual(native.thread_permissions({"cwd": "."}, False)["approvalsReviewer"], "auto_review")

    def test_regular_and_collaboration_writers_including_guests(self):
        for guest in (True, False):
            for helping in (True, False):
                client = native.Native(".", guest)
                client.report_bridge = self.client.report_bridge
                chat = dict(self.chat, uid="guest" if guest else "owner",
                            dialog="internal" if helping else "")
                api = client._connect()
                api.send = api.send_collaboration = Mock(return_value=("turn", "submitted"))
                with patch.object(client, "_connect", return_value=api), patch("native.threading.Thread"):
                    client._new_writer({}, chat, [], "client", collaboration=helping)
                self.assertEqual(api._approvals.chat, chat)
                self.assertIsNot(api._approvals.chat, chat)
                self.assertIs(api._approvals.bridge, client.report_bridge)

    def test_reader_continues_while_interactive_request_pending(self):
        unrelated = self.api.wait["normal"] = Mock()
        ordinary = dict(id="normal", result={"status": "ok"})
        def lines():
            yield json.dumps(self.request(kind="humanCommand"))
            yield json.dumps(ordinary)
            unrelated.put.assert_called_once_with(ordinary)
            self.assertFalse(self.replies())
            respond, _ = self.tickets[0]
            with ThreadPoolExecutor(max_workers=4) as pool:
                statuses = list(pool.map(respond, [dict(decision="accept")] * 8))
            self.assertEqual(statuses.count(True), 1)
        self.proc.stdout.__iter__ = Mock(return_value=lines())
        self.api._read(self.proc)
        self.assertEqual(self.replies(), [dict(id=0, result=dict(decision="accept"))])
        self.assertFalse(self.api._feedback.rows)

    def test_process_turn_thread_and_item_are_required(self):
        for req in (self.request(threadId="wrong"), self.request(turnId="wrong"),
                    self.request(itemId=""), self.request(kind="unknown"), self.request(rid=True)):
            self.assertEqual(self.api._respond(self.proc, req)["error"]["code"], -32601)
        self.assertEqual(self.api._respond(Mock(), self.request())["error"]["code"], -32601)
        self.notice("item/autoApprovalReview/completed", action=dict(type="command"),
                    review=dict(status="denied"))
        self.defer.assert_not_called()

    def test_replayed_prompt_and_separate_callbacks_for_same_item(self):
        self.api._respond(self.proc, self.request())
        self.assertTrue(self.tickets[0][0](dict(decision="decline")))
        replay = self.api._respond(self.proc, self.request("replay"))
        self.assertEqual(replay["error"]["code"], -32601)
        self.api._respond(self.proc, self.request("retry", approvalId="retry-id"))
        self.assertFalse(self.tickets[0][0](dict(decision="accept")))
        self.assertTrue(self.tickets[1][0](dict(decision="decline")))
        self.assertEqual([r["id"] for r in self.replies()], [0, "retry"])

    def test_resolved_completed_stale_replies_never_write(self):
        for method, fields in (
            ("serverRequest/resolved", dict(requestId=0)),
            ("item/completed", dict(item=dict(id="item"))),
            ("turn/completed", dict(turn=dict(id="turn", status="completed"))),
            ("turn/started", dict(turn=dict(id="next"))),
        ):
            with self.subTest(method=method):
                self.api.started, self.api.completed = "turn", None
                self.api._respond(self.proc, self.request(approvalId=method))
                respond, cancel = self.tickets[-1]
                self.notice("serverRequest/resolved", threadId="other", requestId=0)
                self.notice("turn/completed", turn=dict(id="turn", status="interrupted", completedAt=None))
                cancel.assert_not_called()
                self.notice(method, **fields)
                cancel.assert_called_once_with()
                self.assertFalse(respond(dict(decision="accept")))
        self.assertFalse(self.replies())

    def test_disconnect_close_and_process_replacement(self):
        self.api._respond(self.proc, self.request())
        respond, cancel = self.tickets[-1]
        self.api.proc = Mock()
        self.assertFalse(respond(dict(decision="accept")))
        self.api.proc.stdin.write.assert_not_called()
        self.api.proc = self.proc
        self.api._respond(self.proc, self.request(approvalId="second"))
        self.api.close()
        self.tickets[-1][1].assert_called_once_with()
        self.assertFalse(self.tickets[-1][0](dict(decision="accept")))
        self.assertFalse(self.replies())

    def test_eof_discards_pending_approval(self):
        self.proc.stdout.__iter__ = Mock(return_value=iter([json.dumps(self.request())]))
        self.api._read(self.proc)
        respond, cancel = self.tickets[-1]
        cancel.assert_called_once_with()
        self.assertFalse(respond(dict(decision="accept")))
        self.assertFalse(self.replies())

    def test_no_persistent_grants_or_rule_changes(self):
        for idx, result in enumerate([dict(decision="acceptForSession"),
                                      dict(decision={"acceptWithExecpolicyAmendment": {}}),
                                      dict(decision="accept", scope="session")]):
            self.api._respond(self.proc, self.request(idx, approvalId=str(idx)))
            self.tickets[-1][0](result)
        permissions = dict(network=dict(enabled=True))
        for idx, result in enumerate([dict(scope="session", permissions=permissions),
                                      dict(scope="turn", permissions=dict(fileSystem={})),
                                      dict(scope="turn", permissions=permissions)]):
            self.api._respond(self.proc, self.request(idx+3, "permissions", itemId=str(idx),
                                                      permissions=permissions))
            self.tickets[-1][0](result)
        self.assertEqual([r["error"]["code"] for r in self.replies()[:-1]], [-32601] * 5)
        self.assertEqual(self.replies()[-1], dict(id=5, result=dict(scope="turn", permissions=permissions)))

    def test_changed_diff_expires_prompt(self):
        item = dict(id="item", type="fileChange", changes=[dict(path="a")])
        self.notice("item/started", item=item)
        self.notice("item/fileChange/patchUpdated", itemId="item", changes=[dict(path="b")])
        self.api._respond(self.proc, self.request(action="fileChange"))
        self.assertEqual(self.defer.call_args.args[3], dict(item, changes=[dict(path="b")]))
        respond, cancel = self.tickets[0]
        self.notice("item/fileChange/patchUpdated", itemId="item", changes=[dict(path="c")])
        cancel.assert_called_once_with()
        self.assertFalse(respond(dict(decision="accept")))
        self.assertEqual(self.replies()[0]["error"]["code"], -32601)

    def test_unreachable_dm_never_invents_a_decision(self):
        self.defer.side_effect = [None, OSError()]
        for n in range(2):
            self.api._respond(self.proc, self.request(n, itemId=str(n)))
        self.assertEqual([r["error"]["code"] for r in self.replies()], [-32601] * 2)
        self.assertEqual(self.api._feedback.read("thread", "turn")[0], ["command:interactive"])

    def test_queue_drain_waits_for_verified_resume(self):
        self.api.resumed = self.api.turn = self.api.started = None
        self.api.pending_client = "client"
        self.api._resuming_queue = "thread"
        self.notice("turn/started", turn=dict(id="turn"))
        self.assertIsNone(self.api._respond(self.proc, self.request()))
        self.defer.assert_not_called()
        self.api.resumed, self.api._resuming_queue = "thread", None
        with self.api.lock:
            self.api._approvals.flush()
        self.defer.assert_called_once()
        self.assertTrue(self.tickets[0][0](dict(decision="decline")))

    def test_no_dm_before_turn_start_receipt(self):
        def submit(*args, **kwargs):
            self.api.turn = None
            self.api.pending_client = "client"
            self.api._respond(self.proc, self.request())
            self.defer.assert_not_called()
            raise native.Unknown("unconfirmed")
        self.api._start_turn = submit
        with self.assertRaises(native.Unknown):
            self.api._start_verified({}, {})
        self.defer.assert_not_called()
        self.assertEqual(self.replies()[0]["error"]["code"], -32601)
