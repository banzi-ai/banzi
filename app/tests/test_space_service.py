"""Exercise the service inbox with a real guard and synthetic Ego only."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import space_guard as guard
import space_service as service
from messages import Collaboration
from team import Team
from updater import Gate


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
        self.team.s = {"team": self.roster}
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
