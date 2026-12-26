"""Use a synthetic stream. No listening socket, Feishu, Codex or account data."""

import importlib.util
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import site_app
from native import Rejected


HOST = "127.0.0.1:22100"


class Stream:
    def __init__(self, path, body=None, *, headers=(), pause=False):
        verb = "GET" if body is None else "POST"
        body = body or b""
        rows = [
            f"{verb} {path} HTTP/1.0",
            "Host: " + HOST,
            "Origin: http://" + HOST,
            "Content-Type: application/json",
            f"Content-Length: {len(body)}",
            *headers,
        ]
        self.input = io.BytesIO(("\r\n".join(rows) + "\r\n\r\n").encode() + body)
        self.output = bytearray()
        self.started = threading.Event()
        self.release = threading.Event()
        self.closed = threading.Event()
        if pause:
            read = self.input.read

            def wait(n):
                self.started.set()
                if not self.release.wait(6):
                    raise TimeoutError
                return read(n)

            self.input.read = wait

    def makefile(self, *args):
        return self.input

    def sendall(self, data):
        self.output.extend(data)

    def shutdown(self, how):
        pass

    def close(self):
        self.closed.set()

    def result(self):
        if not self.closed.wait(6):
            raise TimeoutError
        head, body = bytes(self.output).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), body


class WebUnitTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.base / "附件").mkdir()
        (self.base / "avatars").mkdir()
        (self.base / "avatars/01.png").write_bytes(b"avatar")
        self.tokens = {"token:owner": "owner", "token:management": "manager"}
        self.team = SimpleNamespace(
            s=SimpleNamespace(get=self.tokens.get, put=Mock()),
            get=lambda: {"chats": {"owner:test": {"cwd": str(self.base)}}},
            avatars=[{"file": "avatars/01.png"}],
            member=lambda *_: {"ready": True},
        )
        self.bridge = self.enterContext(patch("site_app.Bridge"))
        self.dispatch = self.enterContext(patch("site_app.Dispatcher"))
        self.enterContext(patch("settings.desktop", return_value=False))
        with (
            patch("socket.socket") as sock,
            patch("socket.getfqdn", return_value="local"),
        ):
            sock.return_value.getsockname.return_value = ("127.0.0.1", 22100)
            self.http = self.enterContext(site_app.listen(self.team, 0))
        self.http.handle_error = Mock()

    def tearDown(self):
        self.http.handle_error.assert_not_called()
        self.bridge.assert_called_once()
        self.dispatch.assert_called_once()
        self.team.s.put.assert_not_called()

    def module(self, version):
        spec = importlib.util.spec_from_file_location("candidate", site_app.__file__)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.settings = SimpleNamespace(VERSION=version)
        for name in module.STATIC_FILES.values():
            (self.base / name).write_bytes(version.encode())
        return module

    def build(self, version):
        return site_app.web_unit(self.http, self.module(version), self.base)

    def start(self, *args, **kwargs):
        stream = Stream(*args, **kwargs)
        self.addCleanup(stream.release.set)
        self.http.process_request(stream, ("127.0.0.1", 12000))
        return stream

    def test_running_request_keeps_its_code_and_uses_same_port_after_switch(self):
        old, new = self.build("one"), self.build("two")
        self.assertEqual(self.start("/api/check", b"{}").result()[0], 200)
        self.http.units = SimpleNamespace(current=SimpleNamespace(web=old))
        self.assertEqual(self.start("/").result(), (200, b"one"))
        pending = self.start("/api/check", b"{}", pause=True)
        self.assertTrue(pending.started.wait(3))
        self.http.units.current = SimpleNamespace(web=new)
        self.assertEqual(self.start("/ui.js").result(), (200, b"two"))
        check = self.start("/api/check", b"{}").result()
        self.assertEqual(json.loads(check[1])["version"], "two")
        pending.release.set()
        self.assertEqual(json.loads(pending.result()[1])["version"], "one")
        for attr in ("d", "f", "t", "login"):
            self.assertIs(getattr(old.app, attr), getattr(new.app, attr))
            self.assertIs(getattr(new.app, attr), getattr(self.http.app, attr))
        self.assertIsNot(type(old.app), type(new.app))
        self.assertIsNot(old.handler, new.handler)

    def test_upload_finishes_once_while_next_generation_honors_gate(self):
        old, new = self.build("old"), self.build("new")
        self.http.units = SimpleNamespace(current=SimpleNamespace(web=old))
        gate = self.http.app.update_gate = Mock()
        gate.enter.return_value = True
        headers = ["X-Banzi: owner", "X-Member: test", "X-Name: sample.bin"]
        upload = self.start("/upload", b"contents", headers=headers, pause=True)
        self.assertTrue(upload.started.wait(3))
        self.http.units.current = SimpleNamespace(web=new)
        gate.enter.return_value = False
        self.assertEqual(self.start("/").result()[0], 503)
        upload.release.set()
        status, body = upload.result()
        self.assertEqual(status, 200)
        folder = self.base / "附件"
        target = folder / json.loads(body)["file"]
        self.assertEqual(list(folder.rglob("sample.bin")), [target])
        self.assertEqual(target.read_bytes(), b"contents")
        gate.leave.assert_called_once()

    def test_rollback_and_token_rotation_keep_single_dispatcher(self):
        old, new = self.build("old"), self.build("new")
        self.http.units = SimpleNamespace(current=SimpleNamespace(web=old))
        self.dispatch.return_value.accept.return_value = "queued"
        body = b'{"mid":"test","id":"once","text":"check","files":[]}'
        pending = self.start("/api/post", body, headers=["X-Banzi: owner"], pause=True)
        self.assertTrue(pending.started.wait(3))
        self.http.units.current = SimpleNamespace(web=new)
        pending.release.set()
        self.assertEqual(pending.result()[0], 200)
        self.tokens["token:owner"] = "next"
        self.http.units.current = SimpleNamespace(web=old)
        self.assertEqual(
            self.start("/api/post", body, headers=["X-Banzi: owner"]).result()[0], 403
        )
        self.assertEqual(self.start("/").result(), (200, b"old"))
        self.dispatch.return_value.accept.assert_called_once()

    def test_invalid_candidate_leaves_current_release_and_access_checks_intact(self):
        old = self.build("old")
        self.http.units = SimpleNamespace(current=SimpleNamespace(web=old))
        candidate = self.module("unsupported")
        candidate.WEB_PROTOCOL += 1
        with self.assertRaises(Rejected):
            site_app.web_unit(self.http, candidate, self.base)
        candidate = self.module("incomplete")
        (self.base / "ui.js").unlink()
        with self.assertRaises(FileNotFoundError):
            site_app.web_unit(self.http, candidate, self.base)
        self.assertEqual(self.start("/ui.js").result(), (200, b"old"))
        self.assertEqual(self.start("/avatars/01.png").result(), (200, b"avatar"))
        for path in ("/../index.html", "/avatars/../ui.js", "/.private/state.sqlite"):
            self.assertEqual(self.start(path).result()[0], 403)
        for header in ("Host: invalid", "Origin: http://invalid", "Content-Length: 2"):
            self.assertEqual(
                self.start("/api/check", b"{}", headers=[header]).result()[0], 403
            )
        self.assertEqual(self.start("/api/scoped-skill", b"{}").result()[0], 403)
        self.assertEqual(
            self.start("/api/post", b"{}", headers=["X-Banzi: manager"]).result()[0],
            403,
        )
        self.tokens["token:owner"] = "new-owner"
        self.assertEqual(
            self.start("/api/post", b"{}", headers=["X-Banzi: owner"]).result()[0], 403
        )
        self.dispatch.return_value.accept.assert_not_called()
