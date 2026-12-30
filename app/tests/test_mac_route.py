"""Synthetic desktop endpoint, process and writer tests. No Keychain or desktop access."""

from contextlib import ExitStack
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

import native
import provider_config
import shared_mac_route as route


class MacEndpoint(unittest.TestCase):
    def setUp(self):
        ctx = self.ctx = ExitStack()
        self.addCleanup(ctx.close)
        base = Path(ctx.enter_context(tempfile.TemporaryDirectory())).resolve(strict=True)
        self.home, self.host = base / ".codex", base / "BanziCommunity"
        self.home.mkdir()
        private = self.host / ".private"
        private.mkdir(parents=True)
        self.path = private / "shared-mac.active"
        (private / "keychain.id").write_bytes(b"fixture")
        self.codec = Mock(protect=lambda b: b[::-1], unprotect=lambda b: b[::-1])
        self.factory = ctx.enter_context(patch.object(route.protect, "UserCodec", return_value=self.codec))
        ctx.enter_context(patch.object(route.settings, "data_root", return_value=self.host))
        self.birth = {}
        self.ids = Mock()
        self.ids.backend.pid, self.ids.desktop.pid = os.getpid() + 1, os.getpid() + 2
        self.ids.backend.poll.return_value = self.ids.desktop.poll.return_value = None

        def process(pid):
            return SimpleNamespace(
                create_time=lambda: self.birth.get(pid, 123), is_running=lambda: True,
                uids=lambda: SimpleNamespace(effective=10), status=lambda: "running", exe=lambda: sys.executable,
            )

        ctx.enter_context(patch.dict(sys.modules, psutil=SimpleNamespace(Process=process, STATUS_ZOMBIE="zombie")))
        ctx.enter_context(patch.object(os, "getuid", return_value=10, create=True))
        self.command = (sys.executable, "-I", "-B", "-X", "utf8", str(route.SCRIPT))
        self.url = "ws://127.0.0.1:16384/" + "a" * 64

    def simulate_files(self):
        self.ctx.enter_context(patch.object(route, "_check", side_effect=lambda path, **kw: path.lstat()))
        self.ctx.enter_context(patch.object(route, "argv", return_value=self.command))
        return self.ctx.enter_context(patch.object(
            route, "_program", return_value=dict(actual=str(Path(sys.executable).resolve()), digests={"test": "ok"})
        ))

    def test_private_permissions(self):
        path = Mock()
        path.resolve.return_value = path
        for mode, uid, links in ((0o640, 10, 1), (0o600, 11, 1), (0o600, 10, 2)):
            path.lstat.return_value = SimpleNamespace(st_uid=uid, st_mode=stat.S_IFREG | mode, st_nlink=links)
            with self.assertRaises(PermissionError):
                route._check(path, private=True)
        path.lstat.return_value = SimpleNamespace(st_uid=10, st_mode=stat.S_IFREG | 0o600, st_nlink=1)
        route._check(path, private=True)
        path.resolve.return_value = Mock()
        with self.assertRaises(PermissionError):
            route._check(path, private=True)

    def test_venv_and_legacy_current_interpreter_only(self):
        prefix = self.host / "python"
        exe = prefix / "bin/python3"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"fixture")
        system = SimpleNamespace(platform="darwin", prefix=str(prefix), executable=str(exe), base_prefix=str(self.home))
        info = SimpleNamespace(st_uid=10, st_mode=stat.S_IFREG | 0o755)
        with (patch.object(route, "sys", system), patch.object(route, "_check") as check,
              patch.object(Path, "stat", return_value=info)):
            self.assertEqual(route.argv()[0], str(exe))
            check.assert_any_call(prefix, directory=True)
            check.assert_any_call(exe.parent, directory=True)
            system.executable = str(self.home / "other")
            with self.assertRaises(PermissionError):
                route.argv()
            system.executable = str(exe)
            system.base_prefix = system.prefix
            directory = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
            with patch.object(Path, "lstat", return_value=directory), patch.object(Path, "resolve", return_value=exe):
                self.assertEqual(route.argv()[0], str(exe))
                directory.st_mode |= 0o020
                with self.assertRaises(PermissionError):
                    route.argv()

    def test_pin_route_process_and_expiry(self):
        program = self.simulate_files()
        self.assertFalse(route.is_live(self.home, None))
        self.factory.assert_not_called()
        with route.publish(self.url, self.ids, self.home, None):
            self.assertNotIn(self.url.encode(), self.path.read_bytes())
            self.assertTrue(route.is_live(self.home, None))
            self.assertFalse(route.is_live(self.host, None))
            self.assertFalse(route.is_live(self.home, provider_config.Provider("https://fixture.invalid", "m", "", "k")))
            command, pin = route.select(self.home, None)
            self.assertEqual(command, self.command)
            with patch.dict(os.environ, {route.PIN: pin}):
                self.assertEqual(route.endpoint()["url"], self.url)
            with patch.dict(os.environ, {route.PIN: "wrong"}), self.assertRaises(PermissionError):
                route.endpoint()
            with self.assertRaises(PermissionError):
                with route.publish(self.url, self.ids, self.home, None):
                    self.fail("Overwrote live endpoint")
            self.birth[self.ids.desktop.pid] = 999
            self.assertFalse(route.is_live(self.home, None))
            self.birth.clear()
            program.return_value["digests"]["test"] = "changed"
            self.assertFalse(route.is_live(self.home, None))
        self.assertFalse(self.path.exists())
        self.assertTrue(all(c.kwargs == {"create": False} for c in self.factory.call_args_list))

    def test_replacement_not_removed(self):
        self.simulate_files()
        with route.publish(self.url, self.ids, self.home, None):
            self.path.write_bytes(b"changed")
            self.assertFalse(route.is_live(self.home, None))
        self.assertEqual(self.path.read_bytes(), b"changed")

    def test_optional_only_if_idle_and_no_endpoint(self):
        self.simulate_files()
        with patch.object(route.settings, "data_root", return_value=self.host / "missing"):
            self.assertIsNone(route.select(self.home, None, optional=True))
            self.assertFalse((self.host / "missing").exists())
        self.assertIsNone(route.select(self.home, None, optional=True))
        self.factory.assert_not_called()
        with patch.object(route, "busy", return_value=True), self.assertRaises(PermissionError):
            route.select(self.home, None, optional=True)
        with route.publish(self.url, self.ids, self.home, None):
            with self.assertRaises(PermissionError):
                route.select(self.host, None, optional=True)
            with self.assertRaises(PermissionError):
                route.clear_stale()
            self.assertTrue(self.path.is_file())
        self.path.write_bytes(b"")
        with self.assertRaises(PermissionError):
            route.select(self.home, None, optional=True)

    def test_stale_endpoint_requires_all_prior_owners_gone(self):
        self.simulate_files()
        with route.publish(self.url, self.ids, self.home, None):
            previous = self.path.read_bytes()
        self.path.write_bytes(previous)
        for pid in (self.ids.backend.pid, self.ids.desktop.pid):
            self.birth[pid] = 222
            with self.assertRaises(PermissionError):
                route.clear_stale()
            self.assertEqual(self.path.read_bytes(), previous)
        self.birth[os.getpid()] = 222
        route.clear_stale()
        self.assertFalse(self.path.exists())

    def test_readonly_lock_check(self):
        self.simulate_files()
        path = self.path.with_name("shared-mac.lock")
        self.assertFalse(route.busy())
        self.assertFalse(path.exists())
        path.write_bytes(b"unchanged")
        flock = Mock(side_effect=[BlockingIOError(), None])
        api = SimpleNamespace(flock=flock, LOCK_SH=1, LOCK_NB=4)
        with (patch.dict(sys.modules, fcntl=api),
              patch.object(os, "O_NOFOLLOW", getattr(os, "O_NOFOLLOW", 0), create=True)):
            self.assertTrue(route.busy())
            self.assertFalse(route.busy())
        self.assertEqual(path.read_bytes(), b"unchanged")
        self.assertEqual(flock.call_args.args[1], 5)
        self.factory.assert_not_called()

    def owner_connection(self):
        dedicated = self.host / ".codex-community"
        dedicated.mkdir()
        cwd = self.host / "项目" / "班长" / "deputy"
        cwd.mkdir(parents=True)
        self.m = dict(id="deputy", model="mock", effort=None, ready=True)
        self.chat = dict(member="deputy", uid="owner", cid="owner:deputy", cwd=str(cwd),
                         thread=str(uuid.uuid4()), project="local-" + native.key(str(cwd.parent)))
        ctx = self.ctx
        ctx.enter_context(patch.object(sys, "platform", "darwin"))
        ctx.enter_context(patch.dict(os.environ, CODEX_HOME=str(dedicated),
                                     BANZI_SHARED_DESKTOP="1", PRIVATE_TOKEN="mock", OPENAI_API_KEY="mock"))
        ctx.enter_context(patch.object(native.settings, "desktop", return_value=False))
        for k, v in {"_current": None, "_local": (dedicated, self.home), "_legacy": None, "_source": self.home}.items():
            ctx.enter_context(patch.object(provider_config, k, v))
        ctx.enter_context(patch.object(native.threading, "Thread"))
        self.spawn = ctx.enter_context(patch.object(native.subprocess, "Popen"))
        self.spawn.return_value.poll.return_value = None
        self.mock_exe = ctx.enter_context(patch.object(native, "codex_executable", side_effect=AssertionError()))
        return native._Connection(self.host)

    def test_stdio_only_before_publication_and_no_takeover(self):
        self.simulate_files()
        api = self.owner_connection()
        api._prepare_writer(self.m, self.chat)
        self.assertIsNone(api._shared)
        self.path.write_bytes(b"invalid")
        with self.assertRaises(native.Rejected):
            api.send(self.m, self.chat, [], "fixture")
        for extra in ({"group": True}, {"uid": "guest"}):
            api._prepare_writer(self.m, dict(self.chat, **extra))
        api.proc = object()
        api._prepare_writer(self.m, self.chat)
        self.assertIsNone(api._shared)
        self.spawn.assert_not_called()
        self.mock_exe.assert_not_called()

    def test_can_seed_unbound_owner_without_endpoint(self):
        api = self.owner_connection()
        cwd = self.chat["cwd"]
        tid = str(uuid.uuid4())
        response = dict(thread=dict(id=tid, cwd=cwd), model="mock", cwd=cwd, runtimeWorkspaceRoots=[cwd],
                        sandbox=dict(type="workspaceWrite", networkAccess=False),
                        activePermissionProfile=dict(id=":workspace"), approvalPolicy="on-request",
                        approvalsReviewer="auto_review")
        with patch.object(api, "call", return_value=response) as call:
            self.assertEqual(api.create(dict(self.m, name="test"), dict(self.chat, thread=None)), tid)
            self.assertEqual([c.args[0] for c in call.call_args_list],
                             ["thread/start", "thread/name/set", "thread/settings/update"])
            self.factory.assert_not_called()

    def test_same_thread_steer_only(self):
        self.simulate_files()
        api = self.owner_connection()
        log = []
        active = str(uuid.uuid4())
        cwd = self.chat["cwd"]
        thread = dict(id=self.chat["thread"], cwd=cwd, projectId=None, status=dict(type="active"),
                      turns=[dict(id=active, status="inProgress")])

        def write(proc, obj):
            method = obj["method"]
            log.append(method)
            if method == "initialized":
                return
            result = {
                "initialize": {},
                "config/read": dict(config=dict(features=dict(hooks=False), notify=False)),
                "thread/read": dict(thread=thread),
                "thread/resume": dict(thread=thread, model="mock", cwd=cwd, runtimeWorkspaceRoots=[cwd],
                                      sandbox=dict(type="workspaceWrite", networkAccess=False),
                                      activePermissionProfile=dict(id=":workspace"),
                                      approvalPolicy="on-request", approvalsReviewer="auto_review"),
                "turn/steer": dict(turnId=active),
            }
            api.wait[obj["id"]].put(dict(result=result[method]))

        with route.publish(self.url, self.ids, self.home, None), patch.object(api, "_write", write):
            self.assertEqual(api.send(self.m, self.chat, [dict(type="text", text="test")], "fixture"),
                             (active, "插话"))
            self.assertEqual(log.count("turn/steer"), 1)
            self.assertNotIn("turn/start", log)
            self.assertEqual(self.spawn.call_args.args[0], [*self.command, "--thread", thread["id"]])
            env = self.spawn.call_args.kwargs["env"]
            self.assertIn(route.PIN, env)
            self.assertTrue({"CODEX_HOME", "PRIVATE_TOKEN", "OPENAI_API_KEY"}.isdisjoint(env))
            self.mock_exe.assert_not_called()


class MacTransport(unittest.TestCase):
    def test_connect_only_after_tuple_and_identity_proof(self):
        with patch.object(sys, "path", list(sys.path)):
            try:
                import shared_transport as transport
            except ModuleNotFoundError as exc:
                if exc.name.split(".")[0] in {"psutil", "websockets"}:
                    self.skipTest("Optional desktop dependencies unavailable")
                raise

        peer_pid = 1102
        state = dict(gateway=[peer_pid, 1234], program=dict(actual=str(Path(sys.executable).resolve())),
                     url="ws://127.0.0.1:1234/" + "f" * 64)
        fake = SimpleNamespace(platform="darwin", flags=SimpleNamespace(isolated=1, utf8_mode=1),
                               dont_write_bytecode=True, argv=["transport", "--thread", str(uuid.uuid4())])
        with ExitStack() as ctx:
            ctx.enter_context(patch.object(transport, "sys", fake))
            ctx.enter_context(patch.object(route, "endpoint", return_value=state))
            proc = ctx.enter_context(patch.object(transport.psutil, "Process")).return_value
            proc.create_time.return_value = 1234
            proc.exe.return_value = sys.executable
            sock = ctx.enter_context(patch.object(transport.socket, "create_connection")).return_value.__enter__.return_value
            flow = ctx.enter_context(patch.object(transport, "pid_for_flow", return_value=peer_pid + 1))
            connect = ctx.enter_context(patch.object(transport, "connect"))
            with self.assertRaises(PermissionError):
                transport.open_worker()
            flow.assert_called_with(sock.getpeername(), sock.getsockname(), pid=peer_pid, opening=True)
            connect.assert_not_called()
            flow.return_value = peer_pid
            transport.open_worker()
            self.assertEqual(connect.call_args.kwargs["additional_headers"], {"X-Banzi-Process": str(os.getpid())})
            self.assertIsNone(connect.call_args.kwargs["proxy"])
            sock.settimeout.assert_called_once_with(None)
