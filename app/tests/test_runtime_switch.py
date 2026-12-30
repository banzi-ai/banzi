"""Runtime upgrades during a Banzi session, with no external tools or real accounts."""

import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import codex_runtime
import isolation
import launch
import native


class RuntimeSwitch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = self.root / ".codex-community"
        home.mkdir()
        self.old, self.new = [
            str(
                self.root
                / f"OpenAI.Codex_1.0.{v}.0_x64__fixture"
                / "app/resources/codex.exe"
            )
            for v in (1, 2)
        ]
        self.current = self.old
        self.enterContext(
            patch.dict(
                os.environ, CODEX_HOME=str(home), PATH=str(Path(self.old).parent)
            )
        )
        self.enterContext(
            patch.object(
                codex_runtime, "resolve_codex", side_effect=lambda: self.current
            )
        )
        self.spawned = []

        def spawn(argv, **params):
            process = Mock()
            process.poll.return_value = None
            process.exe = argv[0]
            process.env = params["env"]
            self.spawned.append(process)
            return process

        self.spawn = self.enterContext(
            patch("native.subprocess.Popen", side_effect=spawn)
        )

    def connection(self, guest=False, reader=True):
        root = self.root
        profile = None
        if guest:
            root = root / "项目" / ("a" * 64) / "helper"
            root.mkdir(parents=True)
            profile = isolation.profile(root, [])
        client = native.Native(root, guest, profile)
        conn = client.reader if reader else client._connect()
        conn._read = lambda p: None

        def respond(p, payload):
            if payload.get("id"):
                conn.wait[payload["id"]].put({"result": p.exe})

        conn._write = respond
        return conn

    def test_idle_reader_switches_with_its_existing_scope(self):
        for guest in (False, True):
            with self.subTest(guest=guest):
                self.current = self.old
                reader = self.connection(guest)
                self.assertEqual(reader.call("model/list"), self.old)
                previous = reader.proc
                self.current = self.new
                self.assertEqual(reader.call("model/list"), self.new)
                self.assertEqual(reader.call("model/list"), self.new)
                previous.stdin.close.assert_called_once()
                self.assertEqual(reader.proc.env["PATH"], str(Path(self.new).parent))
                self.assertEqual(
                    reader.proc.env["CODEX_HOME"], str(self.root / ".codex-community")
                )
                self.assertEqual(os.environ["PATH"], str(Path(self.old).parent))
        self.assertEqual([p.exe for p in self.spawned], [self.old, self.new] * 2)

    def test_inflight_request_prevents_rotation_until_all_calls_return(self):
        reader = self.connection()
        entered, release = threading.Event(), threading.Event()
        original = reader._write

        def hold(process, payload):
            if payload["method"] == "thread/read":
                entered.set()
                self.assertTrue(release.wait(5))
            original(process, payload)

        reader._write = hold
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(reader.call, "thread/read")
            try:
                self.assertTrue(entered.wait(3))
                self.current = self.new
                self.assertEqual(
                    pool.submit(reader.call, "model/list").result(3), self.old
                )
                self.assertEqual(len(self.spawned), 1)
                reader.proc.stdin.close.assert_not_called()
            finally:
                release.set()
            self.assertEqual(first.result(3), self.old)
        self.assertEqual(reader.call("model/list"), self.new)

    def test_no_migration_of_an_active_or_resumed_connection(self):
        writer = self.connection(reader=False)
        writer.start()
        reader = self.connection()
        reader.start()
        reader.resumed = "original"
        self.current = self.new
        self.assertEqual(writer.call("thread/read"), self.old)
        self.assertEqual(reader.call("thread/read"), self.old)
        reader.resumed = None
        reader.turn = "ongoing"
        self.assertEqual(reader.call("thread/read"), self.old)
        self.assertEqual(self.connection(reader=False).call("thread/read"), self.new)
        for conn in (reader, writer):
            conn.proc.stdin.close.assert_not_called()

    def test_missing_executable_at_launch_rechecks_before_first_message(self):
        spawn = self.spawn.side_effect

        def during_update(args, **kwargs):
            if args[0] == self.old:
                self.current = self.new
                raise FileNotFoundError()
            return spawn(args, **kwargs)

        self.spawn.side_effect = during_update
        conn = self.connection(reader=False)
        self.assertEqual(conn.call("thread/read"), self.new)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.spawn.call_count, 2)

    def test_lookup_error_is_a_user_facing_rejection(self):
        with patch.object(
            codex_runtime,
            "resolve_codex",
            side_effect=codex_runtime.RuntimeUnavailable("private path"),
        ):
            with self.assertRaises(native.Rejected) as raised:
                self.connection().start()
        self.assertNotIn("private path", str(raised.exception))
        self.spawn.assert_not_called()

    def test_login_probe_uses_new_command_and_child_path(self):
        calls = []

        def fake(argv, **params):
            calls.append((argv[0], params["env"]["PATH"]))
            self.current = self.new
            self.assertEqual(argv[1:], ["login", "status"])
            return Mock(returncode=0, stdout=b"Logged in using ChatGPT", stderr=b"")

        with (
            patch.object(launch.subprocess, "run", side_effect=fake),
            patch("builtins.print"),
        ):
            self.assertTrue(launch.signed_in(self.root))
            self.assertTrue(launch.signed_in(self.root))
        self.assertEqual(
            calls, [(v, str(Path(v).parent)) for v in (self.old, self.new)]
        )

    def test_updated_worker_waits_for_verified_completion(self):
        client = native.Native(self.root)
        previous = client.writers["chat"] = Mock(executable=self.old, turn="old")
        previous.send.return_value = ("old", "插话")
        previous.read.return_value = {
            "status": {"type": "active"},
            "turns": [{"id": "old", "status": "inProgress"}],
        }
        self.current = self.new
        chat = {"thread": "chat"}
        self.assertEqual(client.send({}, chat, [], "one"), ("old", "插话"))
        previous.close.assert_not_called()
        previous.read.return_value = {
            "status": {"type": "idle"},
            "turns": [{"id": "old", "status": "completed"}],
        }
        updated = Mock()
        updated.send.return_value = ("new", "已提交")
        with (
            patch.object(client, "_connect", return_value=updated),
            patch("native.threading.Thread"),
        ):
            self.assertEqual(client.send({}, chat, [], "two"), ("new", "已提交"))
        previous.close.assert_called_once()
        previous.send.assert_called_once_with({}, chat, [], "one")
        updated.send.assert_called_once_with({}, chat, [], "two")
