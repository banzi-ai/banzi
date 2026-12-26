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

    def test_task_graph_keeps_one_resource_owner_and_pins_its_imports(self):
        import banzi_inference
        import team

        replace(self.next, "site_app.py", "def _handle_action(self, role, act, x, preference):",
                'def _handle_action(self, role, act, x, preference):\n        return "changed"')
        replace(self.next, "team.py", "def member(self, t, mid):",
                "def member(self, t, mid):\n        import extensions\n"
                '        return extensions._adapter("shared_read")')
        replace(self.next, "messages.py", "def _run_batch(self, cid, tid, t, c, base, m, api, todo):",
                'def _run_batch(self, cid, tid, t, c, base, m, api, todo):\n        return "changed"')
        self.offer()
        current = self.units.current
        modules = current.runtime.modules
        owner = object.__new__(team.Team)
        owner.ego = team.space
        view = live._team_view(owner, current.runtime)
        self.assertIs(view.member({}, ""), modules["shared_read"])
        self.assertIs(view.ego, modules["team"].space)
        owner.ego = Mock()
        self.assertIs(view.ego, owner.ego)
        self.assertIs(modules["native"]._HostConnection, native._Connection)
        self.assertIs(modules["banzi_inference"]._SLOT, banzi_inference._SLOT)
        self.assertEqual(current.web.app.handle("owner", "members", {}), "changed")
        self.assertEqual(self.request("/api/members", b"{}")[0], 403)
        with patch.object(self.app.f, "connect") as connect:
            current.comm.connect("new", {})
            connect.assert_called_once_with("new", {})

    def test_read_only_helper_uses_only_activated_bytes_and_keeps_its_session(self):
        import base64
        from hashlib import sha256
        import io
        import zipfile
        import local_units as local

        control = self.home / "control"
        control.mkdir()
        replace(self.next, "guest_browser.mjs", "// Fixed", "// Next")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            for name in [k + ".py" for k in live._WORKERS] + [live._BROWSER]:
                archive.write(self.next / name, f"Banzi-Community-{self.version}/{name}")
        data = buf.getvalue()
        release = local.source.Release(self.version, sha256(data).hexdigest(), len(data))
        saved = control / (release.digest + ".zip")
        saved.write_bytes(data)
        (control / "pending.json").write_bytes(local._record(release, settings.VERSION))
        with (patch("settings.desktop", return_value=True), patch.object(local, "_home", return_value=control),
              patch.object(local, "_CONTROL", str(control))):
            self.assertIsNone(local.browser_session())
            (control / "pending.json").rename(control / "active.json")
            session = local.browser_session()
            adapter = session.__globals__["_adapter"]("scoped_browser")
            self.assertEqual(adapter.settings.VERSION, self.version)
            saved.write_bytes(data[:-1] + b"!")
            with self.assertRaises(local.source.UpdateError):
                local.browser_session()
            script = base64.b64decode(adapter._browser_module.split(",", 1)[1])
            self.assertIn(b"// Next", script)
            self.assertIn((settings.BASE / "ego.mjs").as_uri().encode(), script)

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
        for name, extra in [("team.py", b"\nclass Store: pass\n"), ("feishu.cjs", b"\n// SDK"),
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


class InFlightHandoff(unittest.TestCase):
    """Actual intake, task routing and receipts with synthetic Feishu and Codex."""

    def setUp(self):
        from tests.test_dispatcher2 import DispatcherTest

        ServiceTests.setUp(self)
        case = self.case = DispatcherTest()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.http.app = case.app
        self.units = live.Units(self.http)
        for avatar in case.team.avatars:
            (self.next / avatar["file"]).write_bytes(b"fixture")
        replace(self.next, "messages.py", "def note(self, c, b):",
                'def note(self, c, b):\n        if b["via"] == "飞书": return "new " + b["text"]')
        replace(self.next, "messages.py", "def note(b):",
                'def note(b):\n        return "【协作】new " + b["text"]')
        replace(self.next, "bridge.py", "def send(self, b, text, paths):",
                'def send(self, b, text, paths):\n        text = "new " + text')

    def switch(self):
        pipe = self.case.b.pipes["deputy"]
        candidate = self.units.prepare(self.next, self.version)
        self.units.activate(candidate, lambda: None)
        self.assertIs(candidate.comm.pipes["deputy"], pipe)
        self.assertIs(candidate.tasks.s, self.case.d.s)

    def test_supplement_stays_on_old_turn_next_message_switches_in_place(self):
        c = self.case
        dm = c.receive(1)
        c.pump(dm)
        original = c.current(dm)
        self.switch()
        c.receive(2, "Correction")
        c.receive(2, "Correction")
        c.pump(dm)
        self.assertIs(c.current(dm), original)
        self.assertEqual(c.log[-1][1]["input"][0]["text"].splitlines()[0], "【飞书】Correction")
        c.finish(dm, "First answer")
        c.receive(3, "Next")
        c.pump(dm)
        self.assertEqual(c.current(dm)["items"][0]["content"][0]["text"], "new Next")
        c.finish(dm, "Second answer")
        self.assertEqual([op for op, _ in c.log if op.startswith("turn/")],
                         ["turn/start", "turn/steer", "turn/start"])
        self.assertEqual([(r["message"], r["text"]) for r in c.sent()], [
            ("om_1", "收到"), ("om_2", "收到"), ("om_2", "First answer"),
            ("om_3", "收到"), ("om_3", "new Second answer"),
        ])
        self.assertFalse(c.d._task_units)

    def test_group_waiter_runs_once_with_new_code_after_original_reply(self):
        c = self.case
        room = c.group_message(1)
        c.pump(room)
        c.group_message(2, who="B")
        c.pump(room)
        self.switch()
        c.group_message(2, who="B")
        c.finish(room, "First")
        c.finish(room, "Second")
        self.assertEqual([(r["to"], r["text"]) for r in c.sent()], [
            ("ou_A", "收到"), ("ou_B", "收到"), ("ou_A", "First"), ("ou_B", "new Second"),
        ])
        self.assertEqual(sum(op == "turn/start" for op, _ in c.log), 2)
        self.assertFalse(c.d._task_units)

    def test_help_correction_targets_old_child_while_new_child_starts(self):
        c = self.case
        dest, src = c.app.owner(c.helper()), c.app.owner("deputy")
        c.team.mockapi.steer_collaboration = c.steer_help
        first = c.request_help(src)
        c.pump(dest)
        old = c.help_chat(dest)
        self.switch()
        update = c.update_help(src)
        later = c.request_help(src, tag="second_request_2")
        c.pump(dest, 2)
        c.d.help.scan()
        new = c.help_chat(dest, "second_request_2")
        self.assertNotEqual(old["thread"], new["thread"])
        self.assertIn("【协作】new ", c.current(new)["items"][0]["content"][0]["text"])
        self.assertEqual(update(), dict(status="received", via="steer"))
        self.assertEqual([p["threadId"] for op, p in c.log if op == "turn/steer"], [old["thread"]])
        c.finish(new, "Second")
        c.finish(old, "First")
        c.d.help.scan()
        self.assertEqual((first()["answer"], later()["answer"]), ("First", "Second"))
        self.assertFalse(c.sent())
        self.assertFalse(c.d._task_units)
