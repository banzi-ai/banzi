"""Offline upgrade tests with temporary data and simulated workers."""

import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import launch
from messages import Dispatcher
import updater as u

NEXT = "3.0.0-alpha.9"
SLOT = dict(id="a" * 32, version=NEXT)


def application():
    def client():
        return NS(writers={}, reader=NS(wait={}))

    team = NS(
        lock=threading.RLock(),
        api=client(),
        visitors={"guest": client()},
        get=Mock(return_value={"pending": {}}),
    )
    dispatcher = NS(
        gates={},
        running=set(),
        batch=Mock(return_value=[]),
        last_arrival=0,
        IN_FLIGHT=Dispatcher.IN_FLIGHT,
    )
    bridge = NS(
        busy_for_update=Mock(return_value=False),
        pause_for_update=Mock(return_value=True),
        resume_after_update=Mock(),
    )
    return NS(t=team, d=dispatcher, f=bridge)


class IdleTests(unittest.TestCase):
    def test_shutdown_joins_store_readers_before_leaving_service(self):
        from contextlib import nullcontext
        from bridge import Bridge
        from team import Team

        team = NS(
            get=lambda: {"apps": {}, "chats": {}},
            api=Mock(),
            visitors={},
            s=NS(
                keys=lambda prefix: [],
                lock=threading.RLock(),
                db=NS(execute=lambda *args: []),
            ),
            update_worker="a" * 32,
        )
        team.watch_records = lambda stop: Team.watch_records(team, stop)
        d = Dispatcher(team)
        f = Bridge(team, d)
        http = NS(app=NS(d=d, f=f), server_port=0)
        names_started = threading.Event()
        spaces_started = threading.Event()
        startup_started = threading.Event()
        gate = u.Gate()
        original_names = f.name_worker

        def names():
            names_started.set()
            original_names()

        f.name_worker = names
        threads = []
        start = threading.Thread.start

        def track(thread):
            threads.append(thread)
            start(thread)

        def spaces(owner, stop, *, gate):
            spaces_started.set()
            self.assertTrue(stop.wait(5))

        def handoff():
            self.assertTrue(names_started.wait(3))
            self.assertTrue(spaces_started.wait(3))
            self.assertTrue(startup_started.wait(3))
            self.assertTrue(gate.drain(application(), 0))

        http.serve_forever = handoff
        with patch("site_app.listen", return_value=nullcontext(http)), patch.object(
            u, "ready", return_value=gate
        ), patch("space_guard.startup", side_effect=lambda *_: startup_started.set()) as startup, patch(
            "space_service.serve", side_effect=spaces
        ) as worker, patch.object(threading.Thread, "start", track), patch.object(
            threading, "excepthook"
        ) as failed:
            self.assertEqual(launch.serve(team, 0, False), u.SWITCH)
            failed.assert_not_called()
        startup.assert_called_once()
        worker.assert_called_once_with(team, startup.call_args.args[1], gate=gate)
        self.assertGreaterEqual(len(threads), 5)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertTrue(f.stopping.is_set())

    def test_no_space_worker_in_demo_or_on_failed_update_admission(self):
        from contextlib import nullcontext

        team = Mock(demo=True, visitors={}, update_worker=None)
        http = Mock(server_port=0)
        http.app.f.pipes = {}
        with patch("site_app.listen", return_value=nullcontext(http)), patch(
            "space_service.serve"
        ) as worker, patch("space_guard.startup") as startup:
            launch.serve(team, 0, False)
            team.demo = False
            team.update_worker = "a" * 32
            with patch.object(u, "ready", side_effect=RuntimeError("declined")):
                with self.assertRaisesRegex(RuntimeError, "declined"):
                    launch.serve(team, 0, False)
            worker.assert_not_called()
            startup.assert_not_called()

    def test_all_workers_and_deliveries_must_be_idle(self):
        app = application()
        self.assertFalse(u.busy(app))
        for status in ("排队", "提交中", "核实中", "已提交", "插话", "交付中"):
            app.d.batch.return_value = [{"status": status}]
            self.assertTrue(u.busy(app))
        app.d.batch.return_value = [{"status": "回执不明"}, {"status": "飞书已接受"}]
        self.assertFalse(u.busy(app))
        for field in (
            app.t.get()["pending"],
            app.t.api.writers,
            app.t.api.reader.wait,
            app.t.visitors["guest"].writers,
        ):
            field["work"] = True
            self.assertTrue(u.busy(app))
            field.clear()
        app.d.gates["a"] = threading.Lock()
        with app.d.gates["a"]:
            self.assertTrue(u.busy(app))
        app.f.busy_for_update.return_value = True
        self.assertTrue(u.busy(app))

    def test_upload_and_new_arrival_cancel_shutdown(self):
        app, gate = application(), u.Gate()
        self.assertTrue(gate.enter())
        self.assertFalse(gate.drain(app, 0))
        app.f.pause_for_update.assert_not_called()
        gate.leave()

        def racing_message():
            self.assertFalse(gate.enter())
            app.d.last_arrival += 1
            return True

        app.f.pause_for_update.side_effect = racing_message
        self.assertFalse(gate.drain(app, 0))
        app.f.resume_after_update.assert_called_once()
        self.assertTrue(gate.enter())
        gate.leave()
        app.f.pause_for_update.side_effect = None
        self.assertTrue(gate.drain(app, 1))
        self.assertFalse(gate.enter())

    def test_drain_failure_does_not_freeze_the_site(self):
        app, gate = application(), u.Gate()
        app.f.pause_for_update.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            gate.drain(app, 0)
        self.assertTrue(gate.enter())

    def test_idle_window_restarts_for_new_work(self):
        http = NS(app=application(), shutdown=Mock())
        http.app.update_gate = u.Gate()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "request").touch()
            with patch.object(u.time, "sleep"), patch.object(
                u.time, "monotonic", side_effect=[0, 20, 29, 50, 60]
            ) as clock:
                http.app.d.batch.side_effect = [
                    [],
                    [],
                    [{"status": "交付中"}],
                    [],
                    [],
                    [],
                    [],
                    [],
                ]
                u.monitor(http, Path(tmp))
                self.assertEqual(clock.call_count, 5)
        http.shutdown.assert_called_once()


class ControllerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = u.private(base / "BanziCommunity")
        self.home = u.private(base / "BanziUpdates")
        self.store = u.private(self.root / ".private")
        self.base = u.private(base / "original")
        self.app = u.private(u.bundle(self.home, SLOT))
        for folder in (self.base, self.app):
            for name in ("LICENSE", "README.md", "launch.py", "Start-Mac.command"):
                (folder / name).touch()
        self.log = u.private(self.root / "项目") / "work.md"
        self.log.write_text("before")
        conn = sqlite3.connect(self.store / "state.sqlite")
        try:
            conn.execute("create table queue (id text)")
            conn.execute("insert into queue values ('original')")
            conn.commit()
        finally:
            conn.close()
        self.enterContext(patch.object(u.settings, "data_root", return_value=self.root))
        self.enterContext(
            patch.dict(
                os.environ,
                {"BANZI_AUTO_UPDATE": "1", "BANZI_REPOSITORY": "banzi-ai/banzi"},
            )
        )

    def transaction(self):
        with launch.single_writer(self.root):
            backup = u.snapshot(self.root, self.home, SLOT)
        self.assertFalse((backup / ".private" / "instance.lock").exists())
        data = dict(pending=dict(SLOT, previous=u.settings.VERSION))
        u.save(self.home / "state.json", data)
        self.log.write_text("during")
        (self.store / "state.sqlite").write_bytes(b"invalid")
        (self.store / "extra").touch()
        return data

    def run_controller(self, codes):
        def advance(*args):
            item = codes.pop(0)
            return item(*args) if callable(item) else item

        with patch.object(u, "spawn") as spawn, patch.object(
            u, "wait_worker", side_effect=advance
        ):
            result = u.supervise(self.base, ["setup"], ["run"], launch.single_writer)
        self.assertEqual(result, 0)
        return [c.args[:2] for c in spawn.call_args_list]

    def test_pre_admission_failure_restores_and_blocks_bad_release(self):
        def failed(*args):
            self.log.write_text("during")
            return 1, None

        launches = self.run_controller([(u.SWITCH, SLOT), failed, (0, None)])
        self.assertEqual(
            launches,
            [(self.base, ["setup"]), (self.app, ["run"]), (self.base, ["run"])],
        )
        self.assertEqual(self.log.read_text(), "before")
        state = u.state(self.home)
        self.assertEqual(state["blocked"], NEXT)
        self.assertNotIn("notice", state)

    def test_interrupted_trial_restored_on_next_launch(self):
        self.transaction()
        self.assertEqual(self.run_controller([(0, None)]), [(self.base, ["setup"])])
        self.assertEqual(self.log.read_text(), "before")
        self.assertFalse((self.store / "extra").exists())
        conn = sqlite3.connect(self.store / "state.sqlite")
        try:
            self.assertEqual(
                conn.execute("select * from queue").fetchall(), [("original",)]
            )
        finally:
            conn.close()
        self.assertNotIn("pending", u.state(self.home))

    def test_accepted_work_never_overwritten_and_opt_out_keeps_active(self):
        def trial(child, home, control, version, *args):
            with patch.object(u.settings, "BASE", self.app), patch.object(
                u.settings, "VERSION", NEXT
            ), patch.object(u.threading, "Thread"):
                http = NS(app=application())
                u.ready(http, control.name[4:])
                self.assertFalse(hasattr(http.app.t, "update_notice"))
                self.assertNotIn("notice", u.state(self.home))
            self.log.write_text("new")
            return 0, None

        self.run_controller([(u.SWITCH, SLOT), trial])
        self.assertEqual(self.log.read_text(), "new")
        self.assertEqual(
            (self.home / ("backup-" + SLOT["id"]) / "项目" / "work.md").read_text(),
            "before",
        )
        with patch.dict(os.environ, BANZI_AUTO_UPDATE="0"), patch.object(
            u, "spawn"
        ) as spawn, patch.object(u.source, "latest") as latest:
            spawn.return_value.returncode = 0
            u.supervise(self.base, ["run"], ["run"], launch.single_writer)
            self.assertEqual(spawn.call_args.args[0], self.app)
            latest.assert_not_called()

    def test_cold_update_preserves_bindings_history_receipts_and_account_home(self):
        # The updater must treat DPAPI records as opaque bytes, even if the
        # selected account cannot participate in desktop sharing.
        sessions = self.root / ".codex-community" / "sessions"
        sessions.mkdir(parents=True)
        (sessions / "history.jsonl").write_bytes(b'{"fixture":"history"}\n')
        rows = [(key, bytes([i, 0, 255])) for i, key in enumerate((
            "team", "dialogs:chat", "help-dialogs:chat", "writer-lineage:current",
            "archived-writers:current", "msg:job", "receipt:job", "token:owner",
        ))]
        db = sqlite3.connect(self.store / "state.sqlite")
        try:
            db.execute("create table kv (k text primary key,v blob)")
            db.executemany("insert into kv values (?,?)", rows)
            db.commit()
        finally:
            db.close()

        def files(root):
            return {p.relative_to(root): p.read_bytes() for p in root.rglob("*")
                    if p.is_file() and p.name != "instance.lock"}

        original = files(self.root)

        def trial(child, home, control, version, *args):
            self.assertEqual(files(self.root), original)
            self.assertEqual(files(home / ("backup-" + SLOT["id"])), original)
            with patch.object(u.settings, "BASE", self.app), patch.object(
                u.settings, "VERSION", NEXT
            ), patch.object(u.threading, "Thread"):
                u.ready(NS(app=application()), control.name[4:])
            return 0, None

        launches = self.run_controller([(u.SWITCH, SLOT), trial])
        self.assertEqual(launches, [(self.base, ["setup"]), (self.app, ["run"])])
        self.assertEqual(u.state(self.home)["active"]["version"], NEXT)
        self.assertEqual(files(self.root), original)
        self.assertEqual(files(self.home / ("backup-" + SLOT["id"])), original)

    def test_on_by_default_persist_opt_out_then_resume(self):
        pref = u.Preference(self.home)
        self.assertEqual(pref.info(), dict(enabled=True, locked=False))
        self.assertFalse(pref.set(False)["enabled"])
        self.assertFalse(u.Preference(self.home).enabled())
        app, gate = application(), u.Gate()
        app.update_preference = pref
        self.assertFalse(gate.drain(app, 0))
        app.f.pause_for_update.assert_not_called()
        with patch.dict(os.environ, BANZI_AUTO_UPDATE="0"):
            locked = u.Preference(self.home)
            self.assertEqual(locked.info(), dict(enabled=False, locked=True))
            with self.assertRaises(ValueError):
                locked.set(True)
        self.assertTrue(u.Preference(self.home).set(True)["enabled"])
        self.assertTrue(gate.drain(app, 0))
        pref.path.write_text("bad data")
        self.assertFalse(pref.enabled())

    def test_no_network_while_disabled_and_cancels_staged_release(self):
        pref = u.Preference(self.home)
        pref.set(False)
        control = u.private(self.home / "control")
        (control / "ready").touch()
        child = Mock(returncode=0)
        child.poll.side_effect = [None, None, None, None, 0]
        turns = []

        def wait(**kwargs):
            turns.append(len(turns))
            if len(turns) == 1:
                latest.assert_not_called()
                pref.set(True)
            elif len(turns) == 2:
                self.assertTrue((control / "request").exists())
                pref.set(False)
            else:
                self.assertFalse((control / "request").exists())

        child.wait.side_effect = wait
        with patch.object(
            u.source, "latest", return_value=NS(version=NEXT)
        ) as latest, patch.object(u, "stage", return_value=SLOT), patch.object(
            u, "room_for_backup", return_value=True
        ):
            self.assertEqual(
                u.wait_worker(child, self.home, control, "1.0.0", True, None), (0, None)
            )
        latest.assert_called_once()
        self.assertFalse(self.app.exists())

    def test_insufficient_disk_space_defers_before_shutdown(self):
        with patch.object(u.shutil, "disk_usage", return_value=NS(free=1024)):
            self.assertFalse(u.room_for_backup(self.root, self.home))

    def test_corrupt_database_never_switches(self):
        (self.store / "state.sqlite").write_bytes(b"invalid")
        def restarted(*args):
            self.assertGreater(args[-1], u.time.monotonic())
            return 0, None

        with patch("builtins.print") as output:
            self.assertEqual(
                self.run_controller([(u.SWITCH, SLOT), restarted]),
                [(self.base, ["setup"]), (self.base, ["run"])],
            )
            output.assert_not_called()
        self.assertEqual(u.state(self.home), {})

    def test_unavailable_metadata_keeps_worker(self):
        child = Mock(returncode=0)
        child.poll.side_effect = [None, 0]
        (self.home / "ready").touch()
        with patch.object(u.source, "latest", side_effect=OSError), patch("builtins.print") as output:
            self.assertEqual(
                u.wait_worker(child, self.home, self.home, "1.0.0", True, None),
                (0, None),
            )
            output.assert_not_called()
        self.assertFalse((self.home / "request").exists())
        child.kill.assert_not_called()

    def test_desktop_forks_sources_and_duplicate_launch_excluded(self):
        self.assertTrue(u.packaged(self.base))
        with patch.object(u.settings, "desktop", return_value=True):
            self.assertFalse(u.packaged(self.base))
        with patch.dict(os.environ, BANZI_REPOSITORY="example/fork"):
            self.assertFalse(u.packaged(self.base))
        (self.base / ".git").mkdir()
        self.assertFalse(u.packaged(self.base))
        with launch.single_writer(self.root), self.assertRaises(RuntimeError):
            u.supervise(self.base, [], [], launch.single_writer)

    def test_dependency_install_never_receives_provider_secrets(self):
        def fake_fetch(release, path):
            path.mkdir()
            for name in ("updater.py", "update_source.py"):
                (path / name).touch()

        with patch.object(u.source, "fetch", side_effect=fake_fetch), patch.object(
            u.shutil, "which", return_value="npm"
        ), patch.object(subprocess, "run") as run, patch.dict(
            os.environ, FAKE_PROVIDER_SECRET="test"
        ):
            row = u.stage(self.home, NS(version=NEXT))
            self.assertTrue(u.bundle(self.home, row).is_dir())
        self.assertEqual(run.call_count, 2)
        self.assertIn("--ignore-scripts", run.call_args_list[0].args[0])
        for call in run.call_args_list:
            self.assertNotIn("FAKE_PROVIDER_SECRET", call.kwargs["env"])
