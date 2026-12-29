"""Exercise the service inbox with a real guard and synthetic Ego only."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import dialogs
import ego_recovery as restart
import space_guard as guard
import space_service as service
from messages import Collaboration
from team import Team, group_uid, key, request_slot
from updater import Gate


class Store(dict):
    put = dict.__setitem__
    put_many = dict.update


class SpaceServiceTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BANZI_TEST_CODEX_OFFLINE=""))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.private = self.root / ".private"
        self.private.mkdir()
        self.mid = "deputy"
        self.name = "Banzi · Original · 123456abcdef"
        self.member = dict(id=self.mid, ready=True, name="Renamed", spaceName=self.name, space=8)
        cwd = self.root / "项目" / "班长" / self.mid
        self.chat = dict(uid="owner", member=self.mid, cwd=str(cwd),
                         cid="owner:deputy", thread="original")
        self.roster = dict(chats={self.chat["cid"]: self.chat}, revoked=[],
                           members={self.mid: self.member})
        self.team = Team.__new__(Team)
        self.team.root = self.root
        self.team.mockapi = None
        self.team.s = Store(team=self.roster)
        self.team.s.root = self.private
        self.folder = cwd / ".banzi-help"
        self.folder.mkdir(parents=True)
        self.request = dict(id="request_001A", scope=Collaboration.scope(self.chat))
        self.stop = SimpleNamespace(wait=Mock(return_value=False), is_set=Mock(return_value=False))
        self.gate = Gate()
        self.inbox = service.Inbox(self.team, self.stop, self.gate)
        self.live = ("a" * 64, "b" * 64, "fake", 100)
        self.missing = dict(state="missing", fingerprint="c" * 64, id=None)
        self.present = dict(state="present", fingerprint="d" * 64, id=0)
        self.enterContext(patch.object(guard, "root", return_value=self.root))
        self.enterContext(patch("settings.desktop", return_value=False))
        self.instance = self.enterContext(patch.object(guard, "instance", return_value=self.live))
        self.probe = self.enterContext(patch.object(guard, "probe", return_value=self.present))
        self.pin = self.private / "ego-instance.v1"
        self.pin.write_text(self.live[0], encoding="ascii")

    @property
    def path(self):
        return self.folder / ("space-request-" + self.request["id"] + ".json")

    @property
    def reply(self):
        return self.folder / ("space-result-" + self.request["id"] + ".json")

    def send(self, **kwargs):
        self.path.write_text(json.dumps(dict(self.request, **kwargs)), encoding="utf8")
        self.inbox.scan()
        self.assertEqual(self.gate.active, 0)

    def status(self, status):
        self.assertEqual(json.loads(self.reply.read_bytes()), dict(id=self.request["id"], status=status))

    def helper(self, n):
        self.team.lock = RLock()
        self.team.get = lambda: self.roster
        src = dict(uid=self.chat["uid"], member="other", thread="src",
                   cid=self.chat["uid"] + ":other")
        self.roster["chats"][src["cid"]] = src
        self.roster["members"]["other"] = dict(id="other", ready=True)
        ref = dict(scope=Collaboration.scope(src), source=src["cid"], name="Other",
                   destination=Collaboration.scope(self.chat), tag=f"help_request_{n}",
                   separate=True, temporarySpace=True)
        rid = "msg:" + key("协作", ref["scope"], ref["tag"])
        job = dict(id=rid, via="协作", help=ref, thread=f"thread-{n}", baseThread=self.chat["thread"],
                   cid=self.chat["cid"], status="已提交", client="client", text="work", dialog=f"{n:032x}")
        self.team.s[rid] = job
        self.team.s[dialogs._reservation(rid)] = dict(dialog=job["dialog"], thread=job["thread"])
        self.team.s.setdefault(dialogs._help_slot(self.chat), {})[job["dialog"]] = dict(
            binding=dialogs._binding(self.chat), request=rid, thread=job["thread"])
        scope = Collaboration.space_scope(job)
        self.request.update(scope=scope, id=f"request_help_{n}")
        self.assertIn(scope, Collaboration.note(job))
        return job, scope.split(":")[-1]

    def provision(self, n):
        job, token = self.helper(n)
        row = dict(self.present, id=n)
        self.probe.side_effect = [self.missing] * 3 + [row] * 2
        self.send()
        name = guard.help_name(token)
        self.assertEqual(json.loads(self.reply.read_bytes()), dict(id=self.request["id"], status="ready", name=name))
        self.assertEqual(self.probe.call_args.args[1], name)
        self.assertEqual(self.team.s[guard.HELP_ACTIVE][token]["id"], n)
        return job, token

    def test_two_help_spaces_only_close_completed_original(self):
        first, token = self.provision(1)
        second, other = self.provision(2)
        self.assertNotEqual(token, other)
        self.assertNotIn(guard.chat_slot(self.mid, "owner"), self.team.s)
        with patch.object(guard, "_invoke", return_value=dict(state="closed")) as close:
            first["status"] = Collaboration.WAIT
            self.inbox.scan()
            close.assert_not_called()
            first["status"] = "完成"
            self.inbox.scan()
            self.inbox.scan()
            close.assert_called_once_with("fake", dict(name=guard.help_name(token), id=1), closing=True)
            self.assertEqual(list(self.team.s[guard.HELP_ACTIVE]), [other])
            second["status"] = "明确失败"
            service.Inbox(self.team, self.stop, self.gate).scan()
            self.assertEqual(close.call_count, 2)
        self.assertFalse(self.team.s[guard.HELP_ACTIVE])
        self.assertEqual(self.member["spaceName"], self.name)
        self.assertEqual(self.gate.active, 0)

    def test_help_reconnect_only_matches_service_creation(self):
        job, token = self.provision(3)
        self.probe.side_effect = [dict(self.present, id=3), dict(self.present, id=4), self.missing]
        for i, expected in enumerate(("ready", "failed", "failed")):
            self.request.update(id=f"help_reuse_00{i}")
            self.send()
            self.assertEqual(json.loads(self.reply.read_bytes())["status"], expected)
        self.assertEqual(self.team.s[guard.HELP_ACTIVE][token]["job"], job["id"])
        self.assertEqual(self.probe.call_count, 8)

    def test_help_no_adoption_and_stale_scope(self):
        job, token = self.helper(4)
        self.send()
        self.status("failed")
        self.assertNotIn(guard.HELP_ACTIVE, self.team.s)
        self.probe.reset_mock()
        for i, change in enumerate((dict(status="完成"), dict(status="已提交", cid="owner:other"),
                                    dict(cid=self.chat["cid"], thread="wrong"))):
            job.update(change)
            self.request.update(id=f"help_wrong_0{i}")
            self.send()
            self.assertFalse(self.reply.exists())
        job["help"].pop("temporarySpace")
        self.assertEqual(Collaboration.space_scope(job), "")
        self.assertNotIn(token, Collaboration.note(job))
        self.probe.assert_not_called()

    def test_help_close_verifies_generation_and_never_replays_a_lost_reply(self):
        job, token = self.provision(5)
        job["status"] = "完成"
        with patch.object(guard, "_invoke", side_effect=TimeoutError()) as close:
            with patch.object(guard, "instance", return_value=("a"*64, "c"*64, "fake", 101)):
                with self.assertLogs(level="WARNING"):
                    self.inbox.scan()
                close.assert_not_called()
            with self.assertLogs(level="WARNING"):
                service.Inbox(self.team, self.stop).scan()
            service.Inbox(self.team, self.stop).scan()
            close.assert_called_once()
            self.assertNotIn(token, self.team.s[guard.HELP_ACTIVE])

    def guest(self, room=None):
        self.enterContext(patch("settings.is_guest_enabled", return_value=True))
        version = "binding-v1"
        uid = group_uid(self.mid, version, room) if room else "a" * 64
        cid = uid + ":" + self.mid
        cwd = self.root / "项目" / uid / self.mid
        self.folder = cwd / ".banzi-help"
        self.folder.mkdir(parents=True)
        self.chat = dict(uid=uid, member=self.mid, cwd=str(cwd), cid=cid,
                         verifiedProfile="profile-" + uid, thread="thread-" + uid)
        self.roster["chats"][cid] = self.chat
        self.roster["apps"] = {self.mid: dict(version=version)}
        self.roster.setdefault("people", {})[uid] = {self.mid: "ou_sender"}
        self.team.s["isolate:" + cid] = dict(name=self.chat["verifiedProfile"], cwd=str(cwd))
        if room:
            self.chat["group"] = True
            self.roster["people"][uid] = dict(group=True, room=room, member=self.mid, binding=version)
            origin = dict(group=True, person=uid, version=version, chat=room, message="om_first",
                          groupProof="c" * 64, at=1)
            origin["from"] = "ou_sender"
            rid = "msg:" + key(cid, "飞书", origin["message"])
            self.job = dict(id=rid, via="飞书", origin=origin, request=origin["message"],
                            thread=self.chat["thread"], cid=cid, status="已提交", requestStartNs=1)
            self.team.s[request_slot(self.chat)] = rid
            self.team.s[rid] = self.job
        self.request.update(scope=Collaboration.scope(self.chat))
        self.inbox.refresh_at = 0
        return guard.conversation_space(self.member, uid)

    def test_same_request_tag_has_independent_owner_direct_and_room_spaces(self):
        names = [self.name]
        self.send()
        self.status("ready")
        for room in (None, "oc_first", "oc_second"):
            names.append(self.guest(room))
            self.probe.side_effect = [self.missing] * 3 + [self.present] * 2
            self.send()
            self.status("ready")
        self.assertEqual(len(set(names)), 4)
        self.assertEqual([call.args[1] for call in self.probe.call_args_list if len(call.args) == 3],
                         names[1:])
        self.assertEqual(len(list(self.private.glob("space-request-*"))), 4)
        self.assertEqual(guard.binding(self.team.s, self.mid), (self.name, 8))
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_invalid_profile_revoked_contact_or_wrong_scope_cannot_create(self):
        owner_scope = self.request["scope"]
        self.guest()
        self.send(scope=owner_scope)
        self.send(name=self.name)
        self.send(uid="owner")
        self.send(space=8)
        self.roster["revoked"].append(self.chat["cid"])
        self.send()
        self.roster["revoked"].clear()
        self.roster["owners"] = [self.chat["uid"]]
        self.send()
        self.roster["owners"].clear()
        profile = self.team.s["isolate:" + self.chat["cid"]]
        profile["name"] = "different"
        self.send()
        profile["name"] = self.chat["verifiedProfile"]
        self.roster["people"][self.chat["uid"]].clear()
        self.send()
        self.assertFalse(self.reply.exists())
        self.instance.assert_not_called()

    def test_group_turn_requires_current_room_message_and_fresh_mail(self):
        self.guest("oc_first")
        self.job["status"] = "排队"
        self.send()
        self.job["status"] = "已提交"
        self.job["origin"]["chat"] = "oc_wrong"
        self.send()
        self.job["origin"]["chat"] = "oc_first"
        self.job["requestStartNs"] = 2 ** 63
        self.send()
        self.job["requestStartNs"] = 1
        self.roster["apps"][self.mid]["version"] = "rebound"
        self.send()
        self.assertFalse(self.reply.exists())
        self.instance.assert_not_called()

    def test_group_sender_replacement_during_inventory_prevents_creation(self):
        self.guest("oc_live")
        def change(*args):
            self.job["origin"]["from"] = "ou_another"
            return self.missing
        self.probe.side_effect = change
        self.send()
        self.status("pending")
        self.assertTrue(all(len(c.args) == 2 for c in self.probe.call_args_list))
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_direct_codex_room_request_needs_no_previous_speaker(self):
        name = self.guest("oc_codex")
        slot = request_slot(self.chat)
        rid = self.team.s.pop(slot)
        self.probe.side_effect = [self.missing] * 3 + [self.present] * 2
        self.send()
        self.status("ready")
        self.assertEqual([c.args[1] for c in self.probe.call_args_list], [name] * 5)
        self.team.s[slot] = rid
        self.job["status"] = "飞书已接受"
        self.request["id"] = "new_codex_turn"
        self.probe.side_effect = None
        self.send()
        self.status("ready")
        self.assertEqual(self.probe.call_count, 6)
        self.assertEqual(self.job["status"], "飞书已接受")
        self.request["id"] = "forged_binding"
        self.job["origin"]["chat"] = "oc_other"
        self.send()
        self.assertFalse(self.reply.exists())
        self.assertEqual(self.probe.call_count, 6)

    def test_restart_uses_verified_members_and_chats_only_once(self):
        direct = self.guest()
        self.send()
        self.status("ready")
        room = self.guest("oc_ops")
        self.send()
        self.status("ready")
        self.job["status"] = "飞书已接受"
        self.guest("oc_never_used")
        # A file in a writable workspace cannot enroll anything.
        self.reply.write_text(json.dumps(dict(id=self.request["id"], status="ready")))
        self.probe.reset_mock()
        self.probe.side_effect = [self.missing] * 3 + [self.present] * 2 + [self.present]
        batch = Mock(return_value=dict(states=["present"], fingerprint="1" * 64))
        worker = restart.Guard(self.team.s, self.stop, portable=True, identify=lambda: self.live,
                               probe=batch, now=lambda: 500)
        worker.cycle()
        worker.cycle()
        self.assertEqual(batch.call_count, 3)
        self.assertEqual([c.args[1] for c in self.probe.call_args_list], [direct] * 5 + [room])
        self.assertEqual(self.member["space"], 8)
        self.assertEqual(self.team.s[restart.LAST], self.live[1])
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_restart_skips_revoked_rebound_or_unconfirmed_conversations(self):
        self.guest()
        self.send()
        self.status("ready")
        self.roster["revoked"].append(self.chat["cid"])
        self.guest("oc_changed")
        self.send()
        self.status("ready")
        self.chat["thread"] = "changed"
        self.guest("oc_timeout")
        self.probe.side_effect = TimeoutError()
        self.send()
        self.status("failed")
        self.probe.reset_mock()
        self.instance.reset_mock()
        service.restore_registered(self.team.s, self.live, self.stop)
        self.instance.assert_not_called()
        self.probe.assert_not_called()

    def test_desktop_restart_requires_same_instance_and_rechecks_while_waiting(self):
        with patch("settings.desktop", return_value=True):
            self.member["spaceName"] = "Desk · c0ffee"
            self.guest("oc_desktop")
            self.send()
            self.status("ready")
            self.probe.reset_mock()
            service.restore_registered(self.team.s, ("c" * 64, *self.live[1:]), self.stop)
            self.probe.assert_not_called()
            self.instance.return_value = (self.live[0], "b" * 63 + "c", "fake", 110)
            service.restore_registered(self.team.s, self.live, self.stop)
            self.probe.assert_not_called()
            self.instance.return_value = self.live
            self.probe.return_value = self.missing
            self.stop.wait.side_effect = lambda _: self.roster["revoked"].append(self.chat["cid"])
            desktop_live = (*self.live[:2], Path(self.live[2]), self.live[3])
            service.restore_registered(self.team.s, desktop_live, self.stop)
            self.assertEqual(self.probe.call_count, 3)
            self.assertTrue(all(len(c.args) == 2 for c in self.probe.call_args_list))
            self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_missing_restart_storage_does_not_disable_live_room(self):
        name = self.guest("oc_live")
        with patch.object(self.team.s, "put", side_effect=PermissionError):
            self.send()
        self.status("ready")
        self.probe.assert_called_once_with("fake", name)
        service.restore_registered(self.team.s, self.live, self.stop)
        self.assertEqual(self.probe.call_count, 1)

    def test_missing_room_creation_timeout_is_uncertain_only_for_that_room(self):
        name = self.guest("oc_live")
        self.probe.side_effect = [self.missing] * 3 + [TimeoutError()]
        self.send()
        self.status("uncertain")
        self.assertTrue((self.private / ("ego-pending-" + guard.digest([self.mid, name]))).exists())
        self.guest()
        self.probe.side_effect = None
        self.send()
        self.status("ready")

    def test_only_mail_triggers_check_and_zero_is_present(self):
        self.inbox.scan()
        self.inbox.scan()
        self.instance.assert_not_called()
        self.send()
        self.status("ready")
        self.inbox.scan()
        service.Inbox(self.team, self.stop).scan()
        self.send()
        self.probe.assert_called_once_with("fake", self.name)
        self.assertEqual(self.member["space"], 8)

    def test_retry_locked_mail_without_rewriting_it_respects_gate_and_stop(self):
        with patch.object(service, "_read", side_effect=PermissionError):
            self.send()
        self.assertFalse(self.reply.exists())
        self.assertFalse(list(self.private.glob("space-request-*")))
        self.gate.closed = True
        self.inbox.scan()
        self.gate.closed = False
        self.stop.is_set.return_value = True
        self.inbox.scan()
        self.instance.assert_not_called()
        self.stop.is_set.return_value = False
        self.inbox.scan()
        self.status("ready")
        self.assertEqual(self.gate.active, 0)
        self.probe.assert_called_once_with("fake", self.name)

    def test_retry_rechecks_owner_binding_before_admission(self):
        with patch.object(guard, "record", side_effect=PermissionError):
            self.send()
        self.chat["thread"] = "different"
        with patch.object(service, "_read", wraps=service._read) as checked:
            self.inbox.scan()
            checked.assert_called_once_with(self.path)
        self.assertFalse(self.reply.exists())
        self.assertFalse(list(self.private.glob("space-request-*")))
        self.instance.assert_not_called()

    def test_persistent_read_error_is_bounded_per_file_version(self):
        with patch.object(service, "_read", side_effect=OSError) as read:
            self.send()
            for _ in range(service.MAX_IO_ATTEMPTS + 2):
                self.inbox.scan()
            self.assertEqual(read.call_count, service.MAX_IO_ATTEMPTS)
        self.inbox.scan()
        self.instance.assert_not_called()
        self.path.write_text(json.dumps(self.request) + "\n", encoding="utf8")
        self.inbox.scan()
        self.status("ready")

    def test_locked_final_receipt_after_creation_only_allows_uncertain(self):
        self.probe.side_effect = [self.missing] * 3 + [self.present] * 2
        publish = Collaboration.publish

        def locked(folder, name, data):
            if data["status"] == "ready":
                raise PermissionError()
            publish(folder, name, data)

        with patch.object(Collaboration, "publish", side_effect=locked):
            self.send()
        self.status("pending")
        self.inbox.scan()
        self.status("uncertain")
        service.Inbox(self.team, self.stop).scan()
        self.assertEqual(self.probe.call_count, 5)
        self.assertEqual(sum(len(c.args) == 3 for c in self.probe.call_args_list), 1)

    def test_transient_result_read_error_preserves_final_receipt(self):
        self.send()
        self.status("ready")
        fresh = service.Inbox(self.team, self.stop)
        read = service._read

        def locked(path):
            if path == self.reply:
                raise PermissionError()
            return read(path)

        with patch.object(Collaboration, "publish") as publish:
            with patch.object(service, "_read", side_effect=locked):
                fresh.scan()
            with patch.object(service, "_read", wraps=read) as checked:
                fresh.scan()
                checked.assert_any_call(self.reply)
            publish.assert_not_called()
        self.status("ready")
        self.probe.assert_called_once_with("fake", self.name)

    def test_stable_missing_restores_only_registered_name_after_gate_opens(self):
        self.probe.side_effect = [self.missing] * 3 + [self.present] * 2
        self.gate.closed = True
        self.send()
        self.assertFalse(self.reply.exists())
        self.gate.closed = False
        self.inbox.scan()
        self.status("ready")
        self.assertEqual(self.gate.active, 0)
        self.assertEqual([c.args for c in self.probe.call_args_list],
                         [("fake", self.name)] * 3 +
                         [("fake", self.name, self.missing["fingerprint"]), ("fake", self.name)])
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_missing_startup_receipt_is_uncertain_without_duplicate_creation(self):
        self.team.s["desktop:ego-restart:pending:v1"] = guard.digest(self.name)
        self.probe.return_value = self.missing
        self.send()
        self.status("uncertain")
        self.probe.assert_called_once_with("fake", self.name)

    def test_wrong_scope_extra_fields_invalid_id_and_stale_mail(self):
        self.send(scope="other")
        self.send(member="another")
        self.send(id="../../not-a-valid-id")
        self.send(action="open")
        self.assertFalse(self.reply.exists())
        self.path.write_text(json.dumps(self.request))
        os.utime(self.path, (500, 500))
        self.inbox.scan()
        self.status("failed")
        self.probe.assert_not_called()

    def test_guest_revocation_retirement_and_mismatched_workspace(self):
        self.inbox.scan()
        self.chat["uid"] = "f" * 64
        self.send()
        self.chat["uid"] = "owner"
        self.roster["revoked"].append(self.chat["cid"])
        self.send()
        self.roster["revoked"].clear()
        self.member["retired"] = True
        self.send()
        self.member["retired"] = False
        self.chat["cwd"] = str(self.root)
        self.send()
        self.assertFalse(self.reply.exists())
        self.instance.assert_not_called()

    def test_request_and_result_hardlinks_are_ignored(self):
        source = self.root / "unrelated"
        source.write_text(json.dumps(self.request))
        self.path.hardlink_to(source)
        self.inbox.scan()
        self.assertFalse(self.reply.exists())
        self.path.unlink()
        self.reply.hardlink_to(source)
        self.send()
        self.instance.assert_not_called()
        self.assertEqual(json.loads(source.read_bytes()), self.request)

    def test_lost_creation_receipt_is_uncertain_and_not_replayed(self):
        self.probe.side_effect = [self.missing] * 3 + [TimeoutError()]
        self.send()
        self.status("uncertain")
        self.reply.unlink()
        service.Inbox(self.team, self.stop).scan()
        self.status("uncertain")
        self.assertEqual(self.probe.call_count, 4)
        self.assertEqual(len(list(self.private.glob("ego-pending-*"))), 1)

    def test_changed_thread_during_check_cannot_create_or_reply(self):
        def change(*args):
            self.chat["thread"] = "new"
            return self.missing

        self.probe.side_effect = change
        self.send()
        self.status("pending")
        self.assertTrue(all(len(c.args) == 2 for c in self.probe.call_args_list))
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_newer_mail_is_not_overwritten(self):
        def replace(*args):
            self.path.write_text(json.dumps(dict(self.request, id="another_request")))
            return self.present

        self.probe.side_effect = replace
        self.send()
        self.status("pending")
        self.probe.side_effect = None
        self.request["id"] = "another_request"
        self.send()
        self.status("ready")

    def test_two_dialogs_share_one_creation_with_separate_receipts(self):
        self.path.write_text(json.dumps(self.request))
        self.request["id"] = "second_attempt"
        self.path.write_text(json.dumps(self.request))
        self.probe.side_effect = [self.missing] * 3 + [self.present] * 3
        self.inbox.scan()
        self.status("ready")
        self.request["id"] = "request_001A"
        self.status("ready")
        self.assertEqual(sum(len(c.args) == 3 for c in self.probe.call_args_list), 1)

    def test_binding_conflict_is_reported_without_accessing_ego(self):
        self.roster["members"]["other"] = dict(spaceName="Banzi · Other · 123456abcdef")
        self.send()
        self.status("failed")
        self.instance.assert_not_called()

    def test_unpinned_conflict_and_instance_error_fail_closed(self):
        self.pin.unlink()
        self.probe.return_value = self.missing
        self.send()
        self.status("failed")
        self.probe.return_value = dict(self.missing, state="conflict")
        self.request["id"] = "other_request"
        self.send()
        self.status("failed")
        self.request["id"] = "third_request"
        self.instance.side_effect = RuntimeError()
        self.send()
        self.status("failed")
        self.assertEqual(self.probe.call_count, 2)

    def test_mock_demo_offline_and_noncanonical_roots_have_no_worker(self):
        self.team.mockapi = True
        service.serve(self.team, self.stop)
        self.team.mockapi = None
        self.team.demo = True
        service.serve(self.team, self.stop)
        self.team.demo = False
        with patch.dict(os.environ, BANZI_TEST_CODEX_OFFLINE="1"):
            service.serve(self.team, self.stop)
        self.team.root = self.private
        service.serve(self.team, self.stop)
        self.stop.is_set.assert_not_called()
