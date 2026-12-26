"""Exercise both installation paths against synthetic profiles and spaces."""

from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import ego_recovery as restart
import space_guard as guard
from updater import Gate


class Store(dict):
    def put(self, key, value):
        self[key] = value

    put_many = dict.update


class RestartTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, BANZI_TEST_CODEX_OFFLINE=""))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.store = Store()
        self.store.root = self.root / ".private"
        self.store.root.mkdir()
        self.app = SimpleNamespace(root=self.root, s=self.store, mockapi=None)
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.return_value = False
        self.gate = Gate()
        self.live = ("a" * 64, "b" * 64, "synthetic-cli", 100)
        self.pin = self.store.root / "ego-instance.v1"
        self.enterContext(patch.object(guard, "root", return_value=self.root))
        self.enterContext(
            patch.object(restart.subprocess, "run", side_effect=AssertionError)
        )
        self.desktop = self.enterContext(patch("settings.desktop", return_value=False))
        self.new_profile()

    def new_profile(self, desktop=False):
        self.desktop.return_value = desktop
        self.store.clear()
        self.names = (
            ["Original · feda12", "Next · 0192ea"]
            if desktop
            else ["Banzi · Original · feda12001234", "Banzi · Next · 0192eaa56789"]
        )
        self.store["team"] = dict(
            members={
                "one": dict(
                    id="one",
                    ready=True,
                    name="Renamed",
                    spaceName=self.names[0],
                    space=0,
                ),
                "two": dict(id="two", ready=True, spaceName=self.names[1], space=33),
                "past": dict(id="past", ready=True, retired=True),
                "draft": dict(id="draft", ready=False),
            }
        )
        self.states = ["present", "present"]
        self.created = []
        self.batch = Mock(side_effect=self.probe)
        self.worker = restart.Guard(
            self.store,
            self.stop,
            portable=not desktop,
            identify=lambda: self.live,
            probe=self.batch,
            now=lambda: 500,
        )

    def probe(self, live, names, **action):
        self.assertEqual(live, self.live)
        self.assertEqual(names, self.names)
        if action:
            target = action["index"]
            self.assertEqual(action["expected"], guard.digest(self.states))
            self.assertEqual(self.states[target], "missing")
            self.created.append(names[target])
            self.states[target] = "present"
        return dict(states=self.states.copy(), fingerprint=guard.digest(self.states))

    def test_both_modes_recover_a_restart_once_and_keep_the_original_binding(self):
        for desktop in (False, True):
            with self.subTest(desktop=desktop):
                self.new_profile(desktop)
                original = deepcopy(self.store["team"])
                if desktop:
                    self.worker.enroll()
                else:
                    self.worker.cycle()
                    self.assertEqual(self.pin.read_text("ascii"), self.live[0])
                self.assertFalse(self.created)
                self.live = (self.live[0], guard.digest(self.live), self.live[2], 200)
                self.states = ["missing", "missing"]
                self.worker.cycle()
                self.assertEqual(self.created, self.names)
                self.assertEqual(self.store["team"], original)
                self.assertEqual(self.store[restart.REPORT]["created"], 2)
                self.assertIsNone(self.store.get(restart.INTENT))
                self.batch.reset_mock()
                self.worker.cycle()
                self.batch.assert_not_called()

    def test_delayed_launch_waits_for_warmup_then_stops_scanning_inventory(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.states = ["missing", "conflict"]
        waits = []

        def wait(seconds):
            waits.append(seconds)
            return waits.count(30) == 4

        self.stop.wait.side_effect = wait
        startup = iter([OSError(), (*self.live[:3], time.time())])

        def identify(store):
            current = next(startup, self.live)
            if isinstance(current, OSError):
                raise current
            return current

        with (
            patch.object(guard, "instance", side_effect=identify),
            patch.object(restart, "query", self.batch),
        ):
            guard.startup(self.app, self.stop, self.gate)
        self.assertEqual(waits, [30, 30, 15, 15, 30, 30])
        self.assertEqual(self.gate.active, 0)
        self.assertEqual(self.created, self.names[:1])
        self.assertEqual(self.store[restart.REPORT]["skipped"], 1)
        self.assertEqual(self.batch.call_count, 5)

    def test_wrong_instance_gate_and_untrusted_creation_flags_block_recovery(self):
        self.pin.write_text("c" * 64, encoding="ascii")
        with self.assertRaisesRegex(restart.Unsafe, "other_instance"):
            self.worker.cycle()
        self.gate.closed = True
        self.stop.wait.return_value = True
        with patch.object(self.worker, "identify", side_effect=AssertionError):
            self.worker.serve(self.gate)
        self.stop.wait.assert_called_once_with(1)
        self.pin.write_text(self.live[0], encoding="ascii")
        self.store["team"]["members"]["one"]["creatingSpace"] = True
        with self.assertRaisesRegex(restart.Unsafe, "invalid_marker"):
            self.worker.cycle()
        self.batch.assert_not_called()

    def test_historical_marker_is_bound_to_member_and_original_name_only(self):
        self.new_profile(True)
        member = self.store["team"]["members"]["one"]
        member["creatingSpace"] = True
        self.states[0] = "missing"
        with self.assertRaisesRegex(restart.Unsafe, "incomplete_enrollment"):
            self.worker.enroll()
        self.assertFalse(self.created)
        self.states[0] = "present"
        self.worker.enroll()
        self.assertEqual(guard.binding(self.store, "one"), (self.names[0], 0))
        member["spaceName"] = "Changed · feda12"
        with self.assertRaisesRegex(restart.Unsafe, "unconfirmed_creation"):
            restart.inventory(self.store)

    def test_conflicting_or_changing_roster_does_not_create_or_modify_the_pin(self):
        self.states[0] = "missing"
        member = self.store["team"]["members"]["one"]
        self.stop.wait.side_effect = lambda _: member.update(space=42)
        with self.assertRaisesRegex(restart.Unsafe, "roster_changed"):
            self.worker.cycle()
        self.assertFalse(self.created)
        self.assertFalse(self.pin.exists())

    def test_restart_honors_lost_on_demand_receipt(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.states[0] = "missing"
        marker = self.store.root / (
            "ego-pending-" + guard.digest(["one", self.names[0]])
        )
        guard.record(marker, self.live[0])
        self.worker.cycle()
        self.assertTrue(marker.is_file())
        self.assertFalse(self.created)
        self.assertEqual(self.store[restart.REPORT]["skipped"], 1)

    def test_on_demand_honors_lost_restart_receipt(self):
        self.pin.write_text(self.live[0], encoding="ascii")
        self.states[0] = "missing"

        def lose_receipt(*args, **kwargs):
            if kwargs:
                raise TimeoutError()
            return self.probe(*args)

        self.batch.side_effect = lose_receipt
        with self.assertRaises(TimeoutError):
            self.worker.cycle()
        self.assertEqual(self.store[restart.INTENT], guard.digest(self.names[0]))
        with (
            patch.object(guard, "instance", return_value=self.live),
            patch.object(
                guard,
                "probe",
                return_value=dict(state="missing", fingerprint="f" * 64, id=None),
            ) as probe,
            self.assertRaises(RuntimeError),
        ):
            guard.ensure_space(self.store, "one", authorize=lambda: None)
        probe.assert_called_once_with(self.live[2], self.names[0])
        self.assertFalse(self.created)

    def test_cli_receipt_may_arrive_on_either_stream_but_must_be_unique(self):
        data = (
            b"BANZI_EGO_GUARD=" + json.dumps(self.probe(self.live, self.names)).encode()
        )
        result = SimpleNamespace(returncode=0, stdout=b"", stderr=data)
        with patch.object(restart.subprocess, "run", return_value=result) as run:
            self.assertEqual(
                restart.query(self.live, self.names)["states"], self.states
            )
            self.assertNotIn("Original", str(run.call_args.args))
            result.stdout = data
            with self.assertRaisesRegex(restart.Unsafe, "no_receipt"):
                restart.query(self.live, self.names)
            result.stderr = b""
            self.assertEqual(
                restart.query(self.live, self.names)["states"], self.states
            )
