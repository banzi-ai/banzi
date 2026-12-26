"""Run actual upgrade admission and routing with temporary data and mock transports."""

from pathlib import Path
import runpy
import tempfile
from unittest import TestCase

import live_units
import settings
import site_app
from tests import test_dispatcher2 as fixtures


class ExecutionUpdate(TestCase):
    def candidate(self, version):
        source = Path(__file__).resolve().parents[1]
        release = runpy.run_path(str(source.parent / "tools" / "release.py"))
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in release["APP_FILES"]:
            data = (source / name).read_bytes()
            if name in ("settings.py", "package.json", "package-lock.json"):
                data = data.replace(settings.VERSION.encode(), version.encode())
            if name == "messages.py":
                # Mark both the new submission and its reply. The running
                # collaboration and earlier DM must not pick up either marker.
                for before, after in (
                    (b"def note(self, c, b):",
                     b'def note(self, c, b):\n        b = dict(b, text=settings.VERSION + " " + b["text"])'),
                    (b"def feishu_delivery(c, answer):",
                     b'def feishu_delivery(c, answer):\n    answer = settings.VERSION + " " + answer'),
                ):
                    self.assertEqual(data.count(before), 1)
                    data = data.replace(before, after)
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return base

    def test_tasks_continue_across_real_generation_switch(self):
        self.assertEqual(settings.BASE, Path(__file__).resolve().parents[1])
        self.assertFalse(settings.desktop())
        case = fixtures.DispatcherTest()
        self.addCleanup(case.doCleanups)
        case.setUp()
        # A real application with the fixture's private store, bridge and
        # Codex writer. No system socket or production listener is required.
        http = object.__new__(site_app._WebServer)
        http.server_port = 0
        http.app = case.app
        http.app.demo = False
        units = live_units.attach(http)
        self.assertIsNotNone(units)
        previous = units.current
        source = case.app.owner("deputy")
        target = case.app.owner(case.helper())
        case.team.mockapi.steer_collaboration = case.steer_help
        original = case.request_help(source)
        case.pump(target)
        target = case.help_chat(target)
        turn = case.current(target)
        first = case.receive(1, "First")
        case.pump(first)
        pipe = case.b.pipes["deputy"]
        version = "99.0.0-alpha.1"
        candidate = units.prepare(self.candidate(version), version)
        units.activate(candidate, lambda: None)
        self.assertIsNot(previous.tasks, units.current.tasks)
        self.assertEqual(units.current.web.app.handle(None, "check", {})["version"], version)
        self.assertIs(case.b.pipes["deputy"], pipe)
        update = case.update_help(source)
        case.pump(target, 2)
        case.d.help.scan()
        self.assertEqual(update(), dict(status="received", via="steer"))
        self.assertIs(case.current(target), turn)
        self.assertTrue(turn["items"][-1]["content"][0]["text"].endswith("Only the first page."))
        second = case.receive(2, "Second", who="B")
        case.pump(second)
        self.assertIn(version + " Second", case.current(second)["items"][0]["content"][0]["text"])
        case.finish(second, "New answer")
        case.finish(first, "Original answer")
        case.finish(target, "Adjusted")
        case.d.help.scan()
        self.assertEqual(original()["answer"], "Adjusted")
        case.receive(1, "First")
        case.pump(first)
        self.assertEqual([(item["to"], item["text"]) for item in case.sent()], [
            ("ou_A", "收到"), ("ou_B", "收到"), ("ou_B", version + " New answer"),
            ("ou_A", "Original answer"),
        ])
        self.assertEqual(sum(op == "turn/start" for op, _ in case.log), 3)
        self.assertEqual(sum(op == "turn/steer" for op, _ in case.log), 1)
        self.assertFalse(case.d._task_units)
