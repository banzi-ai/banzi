"""Use temporary, synthetic packages. Never start Codex or a Feishu client."""

from pathlib import Path
import json
import shutil
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import live_units as live
import native
import settings
import site_app
import updater
from tests.test_web_unit import Stream


def replace(folder, path, old, new):
    file = folder / path
    text = file.read_text("utf8")
    assert old in text
    file.write_text(text.replace(old, new, 1), "utf8")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("settings.desktop", return_value=False))
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(temp).resolve()
        self.version = "7.0.1-alpha.1"
        self.slot = dict(id="a"*32, version=self.version)
        self.next = dst = updater.bundle(self.home, self.slot)
        src = settings.BASE
        dst.mkdir()
        for path in live._files(src):
            shutil.copyfile(path, dst / path.name)
        for directory in ("guides", "skills"):
            shutil.copytree(src / directory, dst / directory)
        (dst / "avatars").mkdir()
        (dst / "avatars/01.png").write_bytes(b"new-avatar")
        (dst / "index.html").write_bytes(b"new version")
        for name in ("README.md", "LICENSE"):
            (dst / name).touch()
        for name in ("settings.py", "package.json", "package-lock.json"):
            f = dst / name
            f.write_text(f.read_text("utf8").replace(settings.VERSION, self.version), "utf8")
        state = {"token:owner": "old"}
        team = NS(s=NS(get=state.get, put=Mock()), avatars=[{"file":"avatars/01.png"}])
        self.http = object.__new__(site_app._WebServer)
        self.http.server_port = 22100
        self.app = self.http.app = site_app.App(team, 22100)
        self.app.update_preference = updater.Preference(self.home)
        self.app.update_gate = updater.Gate()
        self.units = live.attach(self.http)
        self.assertIsNotNone(self.units)

    def request(self, path, body=None):
        stream = Stream(path, body)
        self.http.process_request(stream, ("127.0.0.1", 12222))
        return stream.result()

    def version_check(self):
        status, body = self.request("/api/check", b"{}")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["liveUpdates"])
        return json.loads(body)["version"]

    def offer(self):
        with patch.object(updater.source, "latest", return_value=NS(version=self.version)), \
             patch.object(updater, "stage", return_value=self.slot):
            updater.live_check(self.http, self.home)

    def test_all_services_can_switch_while_busy_without_a_second_listener(self):
        replace(self.next, "bridge.py", "def info(self, mid):",
                'def info(self, mid):\n        return "updated"')
        replace(self.next, "messages.py", "def note(self, c, b):",
                'def note(self, c, b):\n        return "updated"')
        start = self.units.current
        self.app.d.running.add("already-running")
        self.app.f.pipes["bound"] = pipe = Mock()
        with patch.object(self.app.f, "pause_for_update", side_effect=AssertionError):
            self.assertEqual(self.version_check(), settings.VERSION)
            self.offer()
            self.assertEqual(self.version_check(), self.version)
        self.assertEqual(settings.VERSION, start.version)
        self.assertIs(self.app.f.pipes["bound"], pipe)
        self.assertEqual(self.app.d.running, {"already-running"})
        self.assertFalse(self.app.update_gate.closed)
        pipe.close.assert_not_called()
        self.assertEqual(self.request("/"), (200, b"new version"))
        self.assertEqual(self.request("/avatars/01.png"), (200, b"new-avatar"))
        self.assertEqual(self.request("/api/members", b"{}")[0], 403)
        self.assertEqual(self.app.role("old"), "owner")
        now = self.units.current
        self.assertEqual(self.app.f.info("bound"), "updated")
        self.assertEqual(now.tasks.note({}, {}), "updated")
        cls = type(now.tasks).writer_connection
        self.assertIsInstance(cls(self.home), native._Connection)
        self.assertIsNot(cls, native._Connection)
        self.assertIs(type(start.tasks).writer_connection, native._Connection)
        self.assertEqual(updater.state(self.home)["active"], self.slot)
        self.assertEqual(updater.current(settings.BASE, self.home, updater.state(self.home)),
                         (self.next, self.version))

    def test_no_partial_activation_on_failed_persistence_or_stale_candidate(self):
        original = self.units.current
        candidate = self.units.prepare(self.next, self.version)
        with self.assertRaises(OSError):
            self.units.activate(candidate, Mock(side_effect=OSError))
        self.assertIs(self.units.current, original)
        self.assertEqual(self.version_check(), settings.VERSION)
        self.units.activate(candidate, lambda: None)
        save = Mock()
        with self.assertRaises(live.Incompatible):
            self.units.activate(candidate, save)
        save.assert_not_called()

    def test_fail_closed_on_fixed_code_protocol_and_runtime_changes(self):
        original = self.units.current
        for name, extra in [("team.py", b"\n# schema"), ("feishu.cjs", b"\n// SDK"),
                            ("guides/ego.md", b"\nchanged"), ("template.md", b"\nchanged"),
                            ("native.py", b"\nraise AssertionError()")]:
            with self.subTest(name):
                f = self.next / name
                old = f.read_bytes()
                f.write_bytes(old + extra)
                with self.assertRaises(live.Incompatible):
                    self.units.prepare(self.next, self.version)
                f.write_bytes(old)
        replace(self.next, "messages.py", "def note(self, c, b):", "def note(self, c):")
        with self.assertRaises(live.Incompatible):
            self.offer()
        self.assertIs(self.units.current, original)
        self.assertFalse(self.next.exists())
        self.assertEqual(updater.state(self.home), {})

    def test_permission_queue_and_protocol_edits_need_restart(self):
        for name, signature in [
            ("site_app.py", "safe(self, write)"),
            ("site_app.py", "handle(self, role, act, x)"),
            ("messages.py", "check_access(self, b)"),
            ("bridge.py", "access(self, b)"),
            ("messages.py", "_pump_thread(self, cid, tid)"),
            ("native.py", "_start_turn(self, m, opts, *, prior=None)"),
        ]:
            with self.subTest(signature):
                path = self.next / name
                original = path.read_bytes()
                replace(self.next, name, "def " + signature + ":",
                        "def " + signature + ":\n        return True")
                with self.assertRaises(live.Incompatible):
                    self.units.prepare(self.next, self.version)
                path.write_bytes(original)
        self.assertEqual(self.version_check(), settings.VERSION)

    def test_new_bundled_files_require_full_install(self):
        for name in ("guides/added.md", "skills/brief/changed.py", "new-runtime.md"):
            with self.subTest(name):
                path = self.next / name
                path.write_bytes(b"new")
                with self.assertRaises(live.Incompatible):
                    self.units.prepare(self.next, self.version)
                path.unlink()

    def test_auto_update_opt_out_while_staging_and_disabled_at_start(self):
        planned = self.units.prepare(self.next, self.version)
        def cancel(*args):
            self.app.update_preference.set(False)
            return planned
        with patch.object(self.units, "prepare", side_effect=cancel):
            self.offer()
        self.assertFalse(self.next.exists())
        self.assertEqual(self.units.current.version, settings.VERSION)
        self.assertEqual(updater.state(self.home), {})
        with patch.object(updater.source, "latest") as latest:
            updater.live_check(self.http, self.home)
            latest.assert_not_called()

    def test_incompatible_update_delegates_to_idle_controller_only(self):
        with patch.object(updater, "live_check", side_effect=live.Incompatible), \
             patch.object(updater, "cold_monitor") as cold:
            updater.live_monitor(self.http, self.home)
        cold.assert_called_once_with(self.http, self.home)
