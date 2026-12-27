"""Synthetic space inventories, a temporary lock and no browser or user data."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import space_guard as guard


class SpaceGuardTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BANZI_TEST_CODEX_OFFLINE=""))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.private = self.root / ".private"
        self.private.mkdir()
        self.pin = self.private / "ego-instance.v1"
        self.mid = "deputy"
        self.name = "Banzi · Helper · 012345abcdef"
        self.member = dict(id=self.mid, ready=True, spaceName=self.name, space=7)
        self.cwd = self.root / "项目" / "班长" / self.mid
        self.cwd.mkdir(parents=True)
        self.chat = dict(
            cid="owner:deputy",
            uid="owner",
            member=self.mid,
            cwd=str(self.cwd),
            thread="example",
        )
        self.team = dict(
            members={self.mid: self.member},
            revoked=[],
            chats={self.chat["cid"]: self.chat},
        )
        self.store = {"team": self.team}
        self.live = ("a" * 64, "b" * 64, "fake-cli", 100)
        self.missing = dict(state="missing", fingerprint="c" * 64, id=None)
        self.present = dict(state="present", fingerprint="d" * 64, id=0)
        self.desktop = self.enterContext(patch("settings.desktop", return_value=False))
        self.enterContext(patch.object(guard, "root", return_value=self.root))
        self.enterContext(
            patch.object(guard, "snapshot_store", return_value=nullcontext(self.store))
        )
        self.enterContext(
            patch.object(guard, "time", SimpleNamespace(time=lambda: 500, sleep=Mock()))
        )
        self.instance = self.enterContext(
            patch.object(guard, "instance", return_value=self.live)
        )
        self.probe = self.enterContext(
            patch.object(guard, "probe", return_value=self.present)
        )

    def ensure(self, **kwargs):
        return guard.ensure_space(
            self.store, self.mid, authorize=lambda: None, **kwargs
        )

    def conversation(self, uid, *, group=False):
        self.enterContext(patch("settings.is_guest_enabled", return_value=True))
        cid = uid + ":" + self.mid
        chat = dict(self.chat, uid=uid, cid=cid, group=group, thread="turn-" + uid,
                    verifiedProfile="active")
        self.team["chats"][cid] = chat
        self.team.setdefault("people", {})[uid] = dict(group=group)
        return chat

    def test_owner_guest_and_room_names_are_stable_and_distinct(self):
        from team import group_uid

        uid = "a" * 64
        room = group_uid(self.mid, "version", "oc_room")
        self.conversation(uid)
        self.conversation(room, group=True)
        resolve = guard.conversation_space
        self.assertEqual(resolve(self.member, "owner"), self.name)
        names = [resolve(self.member, x) for x in (uid, room, "b" * 64)]
        names.append(resolve(dict(self.member, id="b" * 32), uid))
        self.assertEqual(len(set(names)), len(names))
        for name in names:
            self.assertRegex(name, guard.COMMUNITY)
            self.assertNotIn("Helper", name)
            self.assertNotIn(uid, name)
            self.assertNotIn(room, name)
        original = self.member.copy()
        for who, target in zip((uid, room), names):
            self.assertEqual(self.ensure(uid=who, expected_name=target), 0)
            self.probe.assert_called_with("fake-cli", target)
        self.assertEqual(self.member, original)
        self.member.update(name="Renamed", spaceName="Banzi · Renamed · 222222aaaaaa")
        self.assertEqual(resolve(self.member, uid), names[0])
        self.assertEqual(resolve(self.member, room), names[1])
        self.assertEqual(resolve(self.member, "owner"), self.member["spaceName"])

    def test_room_missing_creates_only_its_own_space_and_reuses_live_number(self):
        self.desktop.return_value = True
        self.member["spaceName"] = "Helper · a1b2c3"
        uid = "e" * 64
        self.conversation(uid, group=True)
        name = guard.conversation_space(self.member, uid)
        self.probe.side_effect = [self.missing] * 3 + [self.present] * 2 + [dict(self.present, id=21)]
        self.assertEqual(self.ensure(uid=uid, expected_name=name), 0)
        self.assertEqual(self.ensure(uid=uid, expected_name=name), 21)
        self.assertEqual(
            [call.args for call in self.probe.call_args_list],
            [("fake-cli", name)] * 3 + [("fake-cli", name, self.missing["fingerprint"])]
            + [("fake-cli", name)] * 2,
        )
        self.assertEqual(self.member["space"], 7)
        self.assertEqual(guard.binding(self.store, self.mid), ("Helper · a1b2c3", 7))

    def test_guest_requires_its_current_binding_and_authorization(self):
        uid = "a" * 64
        for invalid in (uid, uid.upper(), uid[:-1], None, "", "../owner"):
            with self.assertRaises(RuntimeError):
                self.ensure(uid=invalid)
        chat = self.conversation(uid)
        with self.assertRaises(RuntimeError):
            self.ensure(uid=uid, expected_name=self.name)
        with self.assertRaises(RuntimeError):
            guard.ensure_space(self.store, self.mid, uid=uid, authorize=lambda: False)
        with self.assertRaises(RuntimeError):
            self.ensure(uid=uid, expected_name=guard.conversation_space(self.member, "b" * 64))
        self.team["revoked"].append(chat["cid"])
        with self.assertRaises(RuntimeError):
            self.ensure(uid=uid)
        self.team["revoked"].clear()
        self.probe.assert_not_called()
        self.pin.write_text(self.live[0], encoding="ascii")
        self.probe.return_value = self.missing
        with self.assertRaises(RuntimeError):
            guard.ensure_space(self.store, self.mid, uid=uid, authorize=Mock(side_effect=[None, False]))
        guard.time.sleep.side_effect = lambda _: chat.update(thread="changed")
        with self.assertRaises(RuntimeError):
            self.ensure(uid=uid)
        self.assertTrue(all(len(call.args) == 2 for call in self.probe.call_args_list))
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_guest_collision_or_unverified_instance_never_creates(self):
        uid = "c" * 64
        self.conversation(uid)
        name = guard.conversation_space(self.member, uid)
        for label in (name, "Banzi · Different · " + name[-12:]):
            self.team["members"]["other"] = dict(spaceName=label)
            with self.assertRaises(RuntimeError):
                self.ensure(uid=uid)
        del self.team["members"]["other"]
        self.probe.assert_not_called()
        self.probe.return_value = self.missing
        with self.assertRaises(RuntimeError):
            self.ensure(uid=uid)
        self.probe.assert_called_once_with("fake-cli", self.name)
        self.assertFalse(self.pin.exists())
        self.pin.write_text(self.live[0], encoding="ascii")
        self.probe.return_value = dict(self.missing, state="conflict")
        with self.assertRaises(RuntimeError):
            self.ensure(uid=uid)
        self.probe.assert_called_with("fake-cli", name)
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_uncertain_guest_creation_blocks_only_that_conversation(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        first, second = "d" * 64, "f" * 64
        self.conversation(first)
        self.conversation(second)
        self.probe.side_effect = (
            [self.missing] * 3 + [TimeoutError(), self.missing] + [self.missing] * 3 + [self.present] * 4
        )
        with self.assertRaises(TimeoutError):
            self.ensure(uid=first)
        with self.assertRaises(RuntimeError):
            self.ensure(uid=first)
        self.assertEqual(self.ensure(uid=second), 0)
        self.assertEqual(len(list(self.private.glob("ego-pending-*"))), 1)
        self.assertEqual(self.ensure(uid=first), 0)
        self.assertFalse(list(self.private.glob("ego-pending-*")))
        self.assertEqual(
            [call.args[1] for call in self.probe.call_args_list if len(call.args) == 3],
            [guard.conversation_space(self.member, who) for who in (first, second)],
        )

    def test_owner_uses_live_zero_and_only_the_bound_owner_can_enroll(self):
        with patch.object(Path, "cwd", return_value=self.cwd):
            self.assertEqual(guard.owner(self.store), 0)
            self.assertEqual(self.pin.read_text("ascii"), self.live[0])
            self.assertEqual(self.member["space"], 7)
            self.team["revoked"].append(self.chat["cid"])
            with self.assertRaises(RuntimeError):
                guard.owner(self.store)
        with patch.object(Path, "cwd", return_value=self.root):
            with self.assertRaises(RuntimeError):
                guard.owner(self.store)
        self.probe.assert_called_once_with("fake-cli", self.name)

    def test_incomplete_retired_or_duplicate_binding_never_probes(self):
        for change in [
            dict(ready=False),
            dict(retired=True),
            dict(space=False),
            dict(space=-1),
            dict(creatingSpace=True),
            dict(id="other"),
        ]:
            self.team["members"][self.mid] = dict(self.member, **change)
            with self.assertRaises(RuntimeError):
                self.ensure()
        self.team["members"][self.mid] = self.member
        self.team["members"]["other"] = dict(spaceName="Banzi · Other · 012345abcdef")
        with self.assertRaises(RuntimeError):
            self.ensure()
        self.probe.assert_not_called()

    def test_owner_lock_denied_is_preflight_only(self):
        with (patch.object(Path, "cwd", return_value=self.cwd),
              patch.object(Path, "open", side_effect=PermissionError()),
              self.assertRaises(guard.LockNotOpened)):
            guard.owner(self.store)
        self.instance.assert_not_called()
        self.probe.assert_not_called()
        self.assertFalse(list(self.private.glob("ego-pending-*")))
        with (patch.object(Path, "cwd", return_value=self.cwd),
              patch.object(Path, "open", side_effect=PermissionError())):
            self.team["revoked"].append(self.chat["cid"])
            with self.assertRaises(RuntimeError):
                guard.owner(self.store)

    def test_permission_failure_during_create_is_never_a_lock_retry(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.probe.side_effect = [self.missing] * 3 + [PermissionError(), self.missing]
        with patch.object(Path, "cwd", return_value=self.cwd):
            with self.assertRaises(PermissionError) as caught:
                guard.owner(self.store)
            self.assertNotIsInstance(caught.exception, guard.LockNotOpened)
            self.assertEqual(len(list(self.private.glob("ego-pending-*"))), 1)
            with self.assertRaises(RuntimeError):
                guard.owner(self.store)
        self.assertEqual(sum(len(c.args) == 3 for c in self.probe.call_args_list), 1)

    def test_owner_thread_rebound_during_inventory_aborts_before_create(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        def switch(*args):
            self.chat["thread"] = "different"
            return self.missing
        self.probe.side_effect = switch
        with patch.object(Path, "cwd", return_value=self.cwd), self.assertRaises(RuntimeError):
            guard.owner(self.store)
        self.assertTrue(all(len(c.args) == 2 for c in self.probe.call_args_list))
        self.assertFalse(list(self.private.glob("ego-pending-*")))

    def test_only_enrolled_legacy_marker_is_accepted(self):
        self.desktop.return_value = True
        self.member.update(spaceName="Helper · 012345", creatingSpace=True)
        self.store["desktop:ego-restart:policy:v1"] = dict(
            legacy=[guard.digest(["legacy-v1", self.mid, self.member["spaceName"]])]
        )
        self.assertEqual(self.ensure(), 0)
        self.member["spaceName"] = "Changed · 012345"
        with self.assertRaises(RuntimeError):
            self.ensure()
        self.assertFalse(self.pin.exists())

    def test_disabled_or_untrusted_instance_cannot_rebuild(self):
        with patch.dict(os.environ, BANZI_TEST_CODEX_OFFLINE="1"):
            with self.assertRaises(RuntimeError):
                self.ensure()
        with self.assertRaises(RuntimeError):
            self.ensure(expected_name="Banzi · Stale · 012345abcdef")
        self.probe.assert_not_called()
        self.probe.return_value = self.missing
        with self.assertRaises((OSError, RuntimeError)):
            self.ensure()
        self.assertFalse(self.pin.exists())
        self.pin.write_text("e" * 64, encoding="ascii")
        with self.assertRaises(RuntimeError):
            self.ensure()
        self.probe.assert_called_once_with("fake-cli", self.name)

    def test_conflict_drift_cancel_and_warmup_block_creation(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.probe.side_effect = [
            dict(self.missing, state="conflict"),
            self.missing,
            self.present,
            self.missing,
            self.missing,
        ]
        with self.assertRaises(RuntimeError):
            self.ensure()
        with self.assertRaises(RuntimeError):
            self.ensure()
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.return_value = True
        with self.assertRaises(RuntimeError):
            self.ensure(stop=stop)
        self.instance.return_value = (*self.live[:3], 495)
        with self.assertRaises(RuntimeError):
            self.ensure()
        self.assertTrue(all(len(call.args) == 2 for call in self.probe.call_args_list))

    def test_recheck_binding_authorization_and_instance_before_creating(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.probe.return_value = self.missing
        auth = Mock(side_effect=[None, RuntimeError("revoked")])
        with self.assertRaises(RuntimeError):
            guard.ensure_space(self.store, self.mid, authorize=auth)
        guard.time.sleep.side_effect = lambda _: self.member.update(space=9)
        with self.assertRaises(RuntimeError):
            self.ensure()
        self.instance.side_effect = [self.live, (self.live[0], "new", "fake-cli", 100)]
        with self.assertRaises(RuntimeError):
            self.ensure()
        self.assertTrue(all(len(call.args) == 2 for call in self.probe.call_args_list))

    def test_uncertain_creation_is_not_repeated_until_verified(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.probe.side_effect = [self.missing] * 3 + [
            TimeoutError(),
            self.missing,
            self.present,
            self.present,
        ]
        with self.assertRaises(TimeoutError):
            self.ensure()
        with self.assertRaises(RuntimeError):
            self.ensure()
        self.assertTrue(list(self.private.glob("ego-pending-*")))
        self.assertEqual(self.ensure(), 0)
        self.assertFalse(list(self.private.glob("ego-pending-*")))
        self.assertEqual(
            sum(len(call.args) == 3 for call in self.probe.call_args_list), 1
        )

    def test_inventory_changed_before_creation_does_not_poison_future_requests(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.probe.side_effect = [self.missing] * 3 + [guard.NoCreation(), self.present]
        with self.assertRaises(guard.NoCreation):
            self.ensure()
        self.assertFalse(list(self.private.glob("ego-pending-*")))
        self.assertEqual(self.ensure(), 0)

    def test_hire_only_pins_after_live_match(self):
        app = SimpleNamespace(root=self.root, mockapi=None, s=self.store)
        self.probe.return_value = self.missing
        guard.remember_new(app, self.mid)
        self.assertFalse(self.pin.exists())
        self.probe.return_value = self.present
        guard.remember_new(app, self.mid)
        self.assertEqual(self.pin.read_text("ascii"), self.live[0])
        self.assertEqual(self.probe.call_count, 2)

    def test_scoped_reader_cannot_use_a_legacy_owner_space_grant(self):
        uid = "c" * 64
        cid = uid + ":" + self.mid
        cwd = self.root / "项目" / uid / self.mid
        cwd.mkdir(parents=True)
        c = dict(self.chat, uid=uid, cid=cid, cwd=str(cwd), verifiedProfile="active")
        self.team["chats"][cid] = c
        self.team["people"] = {uid: {self.mid: "ou_sender"}}
        scope = dict(cid=cid, hashes={"brief.page": "e" * 64}, name=self.name)
        self.store["isolate:" + cid] = dict(
            name="active", cwd=str(cwd), browser=scope, shared=[]
        )
        with (
            patch("browser_tool.grant", return_value=scope),
            patch("settings.is_guest_enabled", return_value=True),
        ):
            with self.assertRaises(RuntimeError):
                guard.shared(self.store, scope, "f" * 64)
            with self.assertRaises(RuntimeError):
                guard.shared(self.store, scope, "e" * 64)
            self.team["revoked"].append(cid)
            with self.assertRaises(RuntimeError):
                guard.shared(self.store, scope, "e" * 64)
        self.probe.assert_not_called()

    def test_two_callers_create_only_one_space_after_three_stable_checks(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        gate = Barrier(2)
        self.probe.side_effect = [self.missing] * 3 + [self.present] * 3

        def run():
            gate.wait(timeout=5)
            return self.ensure(expected_name=self.name)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run) for _ in range(2)]
            self.assertEqual([f.result(timeout=15) for f in futures], [0, 0])
        self.assertEqual(
            [c.args[2:] for c in self.probe.call_args_list],
            [(), (), (), (self.missing["fingerprint"],), (), ()],
        )
        self.assertEqual(self.member["space"], 7)

    def startup_app(self):
        store = SimpleNamespace(root=self.private, get=self.store.get,
                                put=self.store.__setitem__, put_many=self.store.update)
        return SimpleNamespace(root=self.root, mockapi=None, s=store)

    def test_startup_cannot_enroll_from_a_missing_space(self):
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = lambda seconds: seconds == 30
        with patch("ego_recovery.query", return_value=dict(
            states=["missing"], fingerprint="c" * 64
        )) as batch:
            guard.startup(self.startup_app(), stop)
        self.assertEqual(batch.call_count, 3)
        self.assertTrue(all(not c.kwargs for c in batch.call_args_list))
        self.assertFalse(self.pin.exists())
        self.assertFalse(self.store.get("desktop:ego-restart:processed:v1"))

    def test_startup_checks_once_and_skips_disabled_or_retired_members(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.team["members"]["old"] = dict(ready=True, retired=True)
        self.team["members"]["new"] = dict(ready=False)
        app = self.startup_app()
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = lambda seconds: seconds == 30
        with patch("ego_recovery.query", return_value=dict(
            states=["present"], fingerprint="d" * 64
        )) as batch:
            app.demo = True
            guard.startup(app, stop)
            batch.assert_not_called()
            app.demo = False
            guard.startup(app, stop)
            guard.startup(app, stop)
        self.assertEqual(batch.call_count, 3)
        for call in batch.call_args_list:
            self.assertEqual(call.args, (self.live, [self.name]))
            self.assertFalse(call.kwargs)
        self.assertEqual(self.store.get("desktop:ego-restart:processed:v1"), self.live[1])
