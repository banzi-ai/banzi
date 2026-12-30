"""Offline tests for verified delivery to an idle conversation."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import native


class NativeIdleDelivery(unittest.TestCase):
    """Start with no real clients, files or user sessions."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.enterContext(patch.object(native.subprocess, "Popen", side_effect=AssertionError("unexpected process")))
        self.enterContext(patch.object(native.settings, "desktop", return_value=False))
        self.enterContext(patch("provider_config.active", return_value=None))
        self.path = self.root / ".codex" / "sessions" / "fixture-parent.jsonl"
        self.path.parent.mkdir(parents=True)
        self.setup_chat()

    def setup_chat(self, who="owner"):
        uid = "owner" if who == "owner" else ("a" if who == "dm" else "b") * 64
        cwd = self.root / "项目" / ("班长" if uid == "owner" else uid) / "worker"
        cwd.mkdir(parents=True, exist_ok=True)
        self.member = dict(id="worker", name="Example", model="example", effort="medium", ready=True)
        self.chat = dict(uid=uid, member="worker", cid=uid + ":worker", thread="parent",
                         cwd=str(cwd), group=(who == "group"))
        if uid == "owner":
            self.api = native.Native(self.root)
        else:
            profile = dict(name=native.settings.profile_name(str(cwd)), cwd=str(cwd))
            self.chat["verifiedProfile"] = profile["name"]
            self.api = native.Native(cwd, True, profile)
        self.chat["project"] = self.api.project(cwd.parent, "Test")
        self.saved = dict(
            model="example", reasoning_effort="medium", cwd=str(cwd),
            active_permission_profile=dict(id=":workspace"), approval_policy="on-request",
            approvals_reviewer="auto_review", runtime_workspace_roots=[str(cwd)],
            permission_profile=dict(network="restricted", file_system=dict(type="restricted",
                entries=[dict(access="write", path=dict(type="path", path=str(cwd)))])),
        )
        self.save_settings()
        self.parent = dict(
            id="parent", originator="banzi_community", cwd=str(cwd), projectId="managed",
            updatedAt=10, status=dict(type="notLoaded"), path=str(self.path),
            turns=[dict(id="finished", status="completed", completedAt=9, items=[
                dict(type="userMessage", clientId="earlier", content=[]),
                dict(type="agentMessage", id="answer", text="Already delivered")])],
        )
        self.input = [dict(type="text", text="【飞书】Follow up", text_elements=[])]
        self.methods, self.queue = [], []
        self.proof = self.cursor = self.on_rpc = None
        self.writer = self.api._connect()
        self.writer.close = Mock()
        self.api._connect = Mock(return_value=self.writer)
        self.writer.call = Mock(side_effect=self.rpc)
        self.api.reader.call = Mock(side_effect=self.rpc)

    def save_settings(self):
        event = dict(type="event_msg", payload=dict(type="thread_settings_applied", thread_settings=self.saved))
        self.path.write_text(json.dumps(event) + "\n", encoding="utf8")

    def rpc(self, method, **params):
        self.methods.append(method)
        tid = params["threadId"]
        self.assertIn(tid, ("parent", "child"))
        if method == "thread/read":
            result = dict(thread=self.parent if tid == "parent" else self.child)
        elif method == "thread/turns/list":
            result = dict(data=self.parent["turns"][-1:])
        elif method == "thread/queue/list":
            result = dict(data=self.queue, nextCursor=self.cursor)
        elif method == "thread/queue/add":
            self.assertIsNotNone(self.proof, "proof must be reserved before submission")
            self.assertEqual(self.queue, [])
            self.assertEqual(params, dict(threadId="parent", input=self.input, clientUserMessageId="fresh"))
            item = dict(id="queue", clientUserMessageId="fresh", input=deepcopy(self.input))
            self.queue.append(item)
            result = dict(queuedSubmission=item)
        elif method == "thread/queue/delete":
            self.assertEqual(params, dict(threadId="parent", queuedSubmissionId="queue"))
            self.queue.clear()
            result = dict(deleted=True)
        elif method == "thread/fork":
            self.assertEqual(tid, "parent")
            self.assertFalse(self.queue)
            self.assertEqual(params["lastTurnId"], "finished")
            self.assertNotIn("input", params)
            self.child = dict(deepcopy(self.parent), id="child", forkedFromId="parent")
            result = dict(thread=self.child, cwd=self.chat["cwd"], approvalPolicy="on-request",
                          approvalsReviewer="auto_review", activePermissionProfile=dict(id=":workspace"),
                          runtimeWorkspaceRoots=[self.chat["cwd"]],
                          sandbox=dict(type="workspaceWrite", networkAccess=False))
        elif method == "thread/name/set":
            self.assertEqual(tid, "child")
            result = {}
        else:
            self.fail(method)
        result = deepcopy(result)
        if self.on_rpc:
            self.on_rpc(method, result)
        return result

    def reserve(self, proof):
        self.proof = proof

    def offer(self, project="managed", reserve=None):
        return self.api.offer_idle(self.member, self.chat, "fresh", self.input, project, reserve or self.reserve)

    def take(self):
        return self.api.take_queued(self.member, self.chat, "queue", "fresh", self.input, None,
                                    idle_proof=self.proof, project="managed")

    def fork(self):
        return self.api.fork_idle(self.member, self.chat, "fresh", idle_proof=self.proof, project="managed")

    def test_offer_and_verified_withdrawal_preserve_history(self):
        for who in ("owner", "dm", "group"):
            with self.subTest(who=who):
                self.setup_chat(who)
                if who == "owner":
                    self.input[0]["text"] = "【web】Follow up"
                self.assertEqual(self.offer(), ("queue", "已入原队列"))
                self.assertIs(self.take(), True)
                self.assertIs(self.take(), False)
                self.assertEqual(self.fork(), "child")
                self.assertEqual(self.parent["turns"], self.child["turns"])
                for method in ("thread/queue/add", "thread/queue/delete", "thread/fork"):
                    self.assertEqual(self.methods.count(method), 1)

    def test_no_desktop_evidence_skips_offer_and_allows_checked_fork(self):
        self.path.unlink()
        self.assertIsNone(self.offer())
        self.assertIsNone(self.proof)
        self.assertNotIn("thread/queue/add", self.methods)
        self.assertEqual(self.api.fork_idle(self.member, self.chat, "fresh"), "child")
        self.assertEqual(self.child["turns"], self.parent["turns"])

    def test_desktop_created_chat_can_consume_in_place_without_a_fork(self):
        for installed in (False, True):
            for who in ("owner", "dm", "group"):
                with self.subTest(installed=installed, who=who), patch.object(
                        native.settings, "desktop", return_value=installed):
                    if installed:
                        with patch.object(native.Native, "project", return_value="managed"):
                            self.setup_chat(who)
                    else:
                        self.setup_chat(who)
                    self.parent["originator"] = "Codex Desktop"
                    if who == "owner":
                        self.input[0]["text"] = "【web】Continue"
                    self.assertEqual(self.offer(), ("queue", "已入原队列"))
                    self.queue.clear()
                    self.parent["turns"].append(dict(id="next", status="completed", completedAt=12,
                        items=[dict(type="userMessage", clientId="fresh", content=self.input)]))
                    with self.assertRaises(native.Unknown):
                        self.take()
                    self.assertEqual(self.methods.count("thread/queue/add"), 1)
                    self.assertNotIn("thread/queue/delete", self.methods)
                    self.assertNotIn("thread/fork", self.methods)

    def test_desktop_origin_does_not_replace_workspace_or_identity_checks(self):
        for case in ("origin", "policy", "project", "attached", "active", "identity"):
            with self.subTest(case=case):
                self.setup_chat("group")
                self.parent["originator"] = "Codex Desktop"
                if case == "origin":
                    self.parent["originator"] = "other"
                elif case == "policy":
                    self.saved["permission_profile"]["network"] = "enabled"
                    self.save_settings()
                elif case == "project":
                    self.parent["projectId"] = "another-project"
                elif case == "attached":
                    self.parent["attachedToThreadId"] = "other"
                elif case == "active":
                    self.parent["turns"][-1]["status"] = "inProgress"
                else:
                    self.chat["verifiedProfile"] = "another-profile"
                if case == "identity":
                    with self.assertRaises(native.Rejected):
                        self.offer()
                else:
                    self.assertIsNone(self.offer())
                self.assertNotIn("thread/queue/add", self.methods)

    def test_desktop_origin_changes_before_enqueue_invalidate_proof(self):
        self.parent["originator"] = "Codex Desktop"
        def reserve(proof):
            self.reserve(proof)
            self.parent["originator"] = "banzi_community"
        with self.assertRaises(native.Busy):
            self.offer(reserve=reserve)
        self.assertNotIn("thread/queue/add", self.methods)

    def test_mismatched_project_or_saved_permissions_cannot_receive_input(self):
        self.setup_chat("group")
        self.assertIsNone(self.offer(project="another-project"))
        self.assertIsNone(self.offer(project=None))
        self.input[0]["text"] = "【web】Follow up"
        self.assertIsNone(self.offer())
        self.input[0]["text"] = "【飞书】Follow up"
        self.saved["runtime_workspace_roots"].append(str(self.root))
        self.save_settings()
        self.assertIsNone(self.offer())
        self.chat["verifiedProfile"] = "another-profile"
        with self.assertRaises(native.Rejected):
            self.offer()
        self.assertNotIn("thread/queue/add", self.methods)

    def test_history_or_queue_changing_during_reservation_blocks_add(self):
        def reserve(proof):
            self.reserve(proof)
            if case == "history":
                self.parent["turns"][0]["items"][-1]["text"] = "Updated"
            else:
                self.queue.append(dict(id="another"))
        for case in ("history", "queue"):
            with self.subTest(case=case):
                self.setup_chat()
                with self.assertRaises(native.Busy):
                    self.offer(reserve=reserve)
                self.assertNotIn("thread/queue/add", self.methods)

    def test_duplicate_missing_or_changed_queue_never_deleted(self):
        for case in ("duplicate", "cursor", "consumed", "client", "id", "text", "project", "history", "permission"):
            with self.subTest(case=case):
                self.setup_chat("dm")
                self.assertEqual(self.offer(), ("queue", "已入原队列"))
                if case == "duplicate":
                    self.queue.append(deepcopy(self.queue[0]))
                elif case == "cursor":
                    self.cursor = "more"
                elif case == "consumed":
                    self.queue.clear()
                elif case == "client":
                    self.queue[0]["clientUserMessageId"] = "somebody-else"
                elif case == "id":
                    self.queue[0]["id"] = "other-queue"
                elif case == "text":
                    self.queue[0]["input"][0]["text"] = "【飞书】Other"
                elif case == "project":
                    self.parent["projectId"] = "another-project"
                elif case == "history":
                    self.parent["turns"][0]["items"][-1]["text"] = "Changed"
                else:
                    self.saved["approval_policy"] = "never"
                    self.save_settings()
                self.assertIs(self.take(), False)
                self.assertNotIn("thread/queue/delete", self.methods)

    def test_desktop_consumption_is_never_followed_by_withdrawal(self):
        self.assertEqual(self.offer(), ("queue", "已入原队列"))
        self.queue.clear()
        self.parent["turns"].append(dict(id="next", status="completed", completedAt=12, items=[
            dict(type="userMessage", clientId="fresh", content=self.input)]))
        with self.assertRaises(native.Unknown):
            self.take()
        self.assertNotIn("thread/queue/delete", self.methods)
        self.assertNotIn("thread/fork", self.methods)

    def test_receipt_loss_or_post_delete_history_change_is_uncertain(self):
        for operation in ("add", "delete", "post-delete"):
            def hook(method, result):
                if method == "thread/queue/" + operation:
                    raise native.Busy("lost reply")
                if operation == "post-delete" and method == "thread/queue/delete":
                    self.parent["turns"][0]["items"][-1]["text"] = "Changed"
            with self.subTest(operation=operation):
                self.setup_chat()
                self.on_rpc = hook
                if operation != "add":
                    self.assertEqual(self.offer(), ("queue", "已入原队列"))
                with self.assertRaises(native.Unknown):
                    self.offer() if operation == "add" else self.take()
                self.assertEqual(self.methods.count("thread/queue/add"), 1)
                self.assertEqual(self.methods.count("thread/queue/delete"), int(operation != "add"))
                self.assertNotIn("thread/fork", self.methods)

    def test_changed_parent_between_delete_and_fork_blocks_transfer(self):
        self.assertEqual(self.offer(), ("queue", "已入原队列"))
        self.assertIs(self.take(), True)
        self.parent["projectId"] = "no-longer-managed"
        with self.assertRaises(native.Rejected):
            self.fork()
        self.assertNotIn("thread/fork", self.methods)


# Dispatcher integration
class IdleChannel(unittest.TestCase):
    from tests.test_connector_parity import ConnectorParity as _Fixture
    _clean_install = _Fixture._clean_install
    _receive_fixture = _Fixture._receive_fixture
    _idle_reader = _Fixture._idle_reader

    def setup_channel(self, room, *, web=False, lost=False):
        import dialogs
        import local_sidebar
        import messages
        import time
        self.enterContext(patch.object(native._Connection, "call", side_effect=AssertionError("live RPC")))
        t, _, bridge, receive = self._receive_fixture()
        d = bridge.d
        if web:
            state = t.get()
            member = next(iter(state["members"].values()))
            with patch.object(native.Native, "create", return_value="original"):
                chat = t.chat(state, member, "owner")
            d.accept(chat, "sample-request", "Hello", via="web")
        else:
            chat = receive(1, room=room)
        d.check = Mock(return_value=True)
        d.sender = Mock(return_value=("飞书已接受", ["receipt"]))
        t.s.put(local_sidebar.SECTION, dict(id="s"))
        t.s.put(local_sidebar._slot(chat), dict(project="p", section="s"))
        self.api = api = t.client(chat)
        self._idle_reader(api, chat)
        self.parent = dict(id="previous", status="completed", completedAt=9, items=[])
        self.turns = [self.parent]
        self.enterContext(patch.object(api, "read", side_effect=lambda c: dict(turns=self.turns)))
        self.enterContext(patch.object(native.Native, "delivery_turns", return_value=self.turns))
        self.enterContext(patch("messages.time.sleep"))
        self.clock = self.enterContext(patch("messages.time.time", return_value=time.time()))
        self.take = self.enterContext(patch.object(api, "take_queued", return_value=True))
        self.fork = self.enterContext(patch.object(api, "fork_idle", return_value="child"))
        self.enterContext(patch.object(api, "queued", return_value="q"))
        self.enterContext(patch.object(api, "resume_queued"))

        def submit(m, target, payload, client, pin):
            if target["thread"] == chat["thread"]:
                pin.on_conflict()
                self.fail("not an active turn")
            self.assertEqual(target["thread"], "child")
            self.assertEqual(payload, self.payload)
            return "new-turn", "已提交"

        def offer(m, target, client, payload, project, reserve):
            self.assertEqual(project, "p")
            reserve("proof")
            self.client, self.payload = client, payload
            [record] = d.batch(chat["cid"])
            self.assertEqual(record["idleOffer"]["proof"], "proof")
            if lost:
                raise native.Unknown()
            return "q", "已入原队列"

        self.enterContext(patch.object(api, "send_channel", side_effect=submit))
        self.offer = self.enterContext(patch.object(api, "offer_idle", side_effect=offer))
        self.pump = lambda: d.pump(chat["cid"])
        self.job = lambda: d.batch(chat["cid"])[0]
        self.audit = lambda: dialogs.continuation_audit(t, chat)
        self.d = d
        self.pump()
        self.assertEqual(self.job()["status"], "核实中")
        self.pump()
        self.take.assert_not_called()
        self.clock.return_value += 3

    def test_group_desktop_consumes_even_if_queue_reply_lost(self):
        self.setup_channel(True, lost=True)
        self.turns.append(dict(id="actual", status="completed", completedAt=10, items=[
            dict(type="userMessage", clientId=self.client, content=self.payload),
            dict(type="agentMessage", phase="final_answer", text="Delivered")]))
        self.pump()
        self.pump()
        self.assertEqual(self.job()["status"], "飞书已接受")
        self.assertEqual(self.job()["turn"], "actual")
        self.d.sender.assert_called_once()
        self.assertEqual(self.d.sender.call_args.args[1], "Delivered")
        self.take.assert_not_called()
        self.fork.assert_not_called()
        self.assertEqual(self.audit(), [])

    def test_dm_confirmed_withdrawal_requeues_once_on_verified_successor(self):
        self.setup_channel(False)
        self.pump()
        self.assertEqual(self.job()["status"], "排队")
        self.assertNotIn("queue_id", self.job())
        self.pump()
        self.assertEqual(self.job()["turn"], "new-turn")
        self.assertEqual(self.job()["executionThread"], "child")
        self.assertEqual(self.audit()[0]["reason"], "idle_queue_withdrawn")
        self.offer.assert_called_once()
        self.take.assert_called_once()
        self.fork.assert_called_once()

    def test_lost_withdrawal_does_not_replay_or_hold_followups_forever(self):
        self.setup_channel(False, web=True)
        self.take.side_effect = native.Unknown()
        self.pump()
        self.pump()
        self.assertEqual(self.job()["status"], "核实中")
        self.clock.return_value += 121
        self.pump()
        self.assertEqual(self.job()["failureCode"], "unconfirmed")
        self.offer.assert_called_once()
        self.take.assert_called_once()
        self.fork.assert_not_called()

    def test_group_withdrawal_without_confirmed_fork_sends_status_once(self):
        self.setup_channel(True)
        self.fork.side_effect = native.Unknown()
        self.pump()
        self.pump()
        self.d.sender.assert_called_once()
        self.assertEqual(self.job()["failureCode"], "withdrawn")
        self.offer.assert_called_once()
        self.take.assert_called_once()
        self.fork.assert_called_once()
