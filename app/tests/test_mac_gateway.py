"""macOS gateway checks with synthetic processes. No production state is opened."""

import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
try:
    import shared_gateway as g
except ModuleNotFoundError as exc:
    if exc.name.split(".")[0] in {"psutil", "websockets"}:
        raise unittest.SkipTest("Optional desktop dependencies unavailable") from exc
    raise
finally:
    sys.path.pop(0)


LOCAL = g.LOCAL, 28100
REMOTE = g.LOCAL, 28101
CONTENTS = HERE / "ChatGPT.app" / "Contents"
MAIN = CONTENTS / "MacOS" / "ChatGPT"
CLI = CONTENTS / "Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
HELPER = CONTENTS / "Frameworks" / "Codex Helper.app" / "Contents" / "MacOS" / "Codex Helper"
IMAGE = HERE / "Python.framework" / "Versions" / "3.12" / "Python.app" / "Contents" / "MacOS" / "Python"
ARGV = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "shared_transport.py")]
TID = str(uuid.uuid4())


def proc(pid, exe, parent=None):
    peer = Mock(pid=pid)
    peer.is_running.return_value = True
    peer.uids.return_value.effective = 501
    peer.username.return_value = "owner"
    peer.exe.return_value = str(exe)
    peer.parent.return_value = parent
    peer.children.return_value = []
    peer.create_time.return_value = pid
    peer.net_connections.return_value = []
    return peer


def flow():
    return SimpleNamespace(status=g.psutil.CONN_ESTABLISHED, laddr=REMOTE, raddr=LOCAL)


class DarwinChecks(unittest.TestCase):
    def setUp(self):
        self.root = proc(10, MAIN)
        self.helper = proc(11, HELPER, self.root)
        self.worker = proc(12, IMAGE)
        self.worker.cmdline.return_value = ARGV + ["--thread", TID]
        self.server = proc(13, CLI)
        self.processes = {None: proc(2, IMAGE), 10: self.root, 11: self.helper, 12: self.worker, 13: self.server}
        for patcher in (
            patch.object(g, "DARWIN", True),
            patch.object(g.psutil, "Process", side_effect=lambda pid=None: self.processes[pid]),
            patch.object(g.psutil, "net_connections", side_effect=AssertionError("global TCP table queried")),
            patch.object(g.os, "geteuid", return_value=501, create=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ids = g.Identities(MAIN, CLI, ARGV)
        self.ids.desktop = SimpleNamespace(pid=10, poll=lambda: None)
        self.ids.backend = SimpleNamespace(pid=13, poll=lambda: None)
        self.ids.started.set()
        self.conn = SimpleNamespace(local_address=LOCAL, remote_address=REMOTE, respond=lambda code, _: code)
        self.headers = {"Host": f"{LOCAL[0]}:{LOCAL[1]}"}

    def test_only_one_established_reverse_tuple_from_a_known_pid(self):
        self.server.net_connections.return_value = [flow()]
        self.assertEqual(g.pid_for_flow(REMOTE, LOCAL, pid=13), 13)
        self.assertTrue(self.ids.server(13))
        self.assertFalse(self.ids.server(12))
        self.server.net_connections.assert_called_once_with(kind="tcp4")
        for args in ({}, {"pid": 0}, {"pid": 12}):
            with self.assertRaises(PermissionError):
                g.pid_for_flow(REMOTE, LOCAL, **args)
        with self.assertRaises(PermissionError):
            g.pid_for_flow(LOCAL, REMOTE, pid=13)
        self.server.net_connections.return_value = [flow(), flow()]
        self.assertEqual(g.pid_for_flow(REMOTE, LOCAL, pid=13), 13)
        for rows in ([], [SimpleNamespace(status="LISTEN")]):
            self.server.net_connections.return_value = rows
            with self.assertRaises(PermissionError):
                g.pid_for_flow(REMOTE, LOCAL, pid=13)
        self.server.net_connections.reset_mock()
        self.server.uids.return_value.effective = 502
        with self.assertRaises(PermissionError):
            g.pid_for_flow(REMOTE, LOCAL, pid=13)
        self.server.net_connections.assert_not_called()

    def test_desktop_only_checks_same_bundle_candidates_and_uses_one_handshake(self):
        self.root.children.return_value = [self.helper, self.worker]
        self.root.net_connections.return_value = [flow()]
        gate = g.Access(self.ids.original_desktop, once=True, desktop_peer=self.ids.desktop_peer)
        req = SimpleNamespace(path=gate.path, headers=self.headers)
        self.helper.net_connections.return_value = [flow()]
        self.assertEqual(gate.check(self.conn, req), 403)
        self.helper.net_connections.return_value = []
        self.assertIsNone(gate.check(self.conn, req))
        self.assertEqual(gate.check(self.conn, req), 403)
        self.worker.net_connections.assert_not_called()

    def aperitif(self, version="159.0.8154.113"):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "ChatGPT.app/Contents"
        versions = base / "Frameworks/Codex Framework.framework/Versions"
        exe = versions / version / "Helpers/Codex (Aperitif).app/Contents/MacOS/Codex (Aperitif)"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"test network executable")
        exe.chmod(0o755)
        current = versions / "Current"
        if sys.platform == "darwin":
            current.symlink_to(version, target_is_directory=True)
        else:
            # Windows test workers may not be allowed to create symlinks.
            self.enterContext(patch.object(Path, "readlink", return_value=Path(version)))
        main = base / "MacOS/ChatGPT"
        self.root.exe.return_value = str(main)
        self.root.children.return_value = [self.helper, self.worker]
        self.helper.exe.return_value = str(exe)
        self.helper.cmdline.return_value = [
            str(exe), "--type=utility", "--utility-sub-type=network.mojom.NetworkService", "--lang=en",
        ]
        self.helper.net_connections.return_value = [flow()]
        ids = g.Identities(main, base / "Resources/codex", ARGV)
        ids.desktop = self.ids.desktop
        ids.started.set()
        gate = g.Access(ids.original_desktop, once=True, desktop_peer=ids.desktop_peer)
        req = SimpleNamespace(path=gate.path, headers=self.headers)
        check = self.enterContext(patch.object(g.subprocess, "run"))
        check.return_value.returncode = 0
        return exe, check, lambda: gate.check(self.conn, req)

    def test_aperitif_network_service_can_connect_once(self):
        exe, check, connect = self.aperitif()
        self.assertIsNone(connect())
        self.assertEqual(check.call_args.args[0][-1], str(exe))
        self.assertIn(g.MAC_REQUIREMENT, check.call_args.args[0][-2])
        self.assertIn('identifier "com.openai.codex.helper"', check.call_args.args[0][-2])
        self.assertEqual(connect(), 403)
        self.worker.net_connections.assert_not_called()

    def test_aperitif_checks_process_role_parent_signature_and_flow(self):
        exe, check, connect = self.aperitif("160.0.1.2")
        for args in ([], ["--type=renderer"], ["--type=utility", "--utility-sub-type=other"],
                     [*self.helper.cmdline.return_value[1:], "--type=renderer"]):
            with patch.object(self.helper, "cmdline", return_value=[str(exe), *args]):
                self.assertEqual(connect(), 403)
        for attr, value in (("username", "other"), ("parent", None), ("parent", self.worker),
                            ("exe", str(HERE / exe.name)), ("net_connections", [])):
            with self.subTest(attr=attr), patch.object(self.helper, attr, return_value=value):
                self.assertEqual(connect(), 403)
        check.return_value.returncode = 1
        self.assertEqual(connect(), 403)
        check.return_value.returncode = 0
        self.assertIsNone(connect())

    def test_aperitif_rejects_file_replaced_after_startup(self):
        exe, _, connect = self.aperitif()
        exe.write_bytes(b"different network binary")
        self.assertEqual(connect(), 403)

    def test_only_new_outbound_socket_waits_briefly_for_accept(self):
        with patch.object(g.time, "sleep") as pause:
            self.server.net_connections.side_effect = [[], [flow()]]
            self.assertEqual(g.pid_for_flow(REMOTE, LOCAL, pid=13, opening=True), 13)
            pause.assert_called_once_with(0.02)
            pause.reset_mock()
            self.server.net_connections.side_effect = [[], [flow()]]
            with self.assertRaises(PermissionError):
                g.pid_for_flow(REMOTE, LOCAL, pid=13)
            pause.assert_not_called()
            self.server.net_connections.side_effect = None
            with self.assertRaises(PermissionError):
                g.pid_for_flow(REMOTE, LOCAL, pid=13, opening=True)
            self.assertEqual(pause.call_count, 3)

    def test_helper_needs_verified_signature_same_bundle_and_live_ancestry(self):
        with patch.object(Path, "resolve", return_value=HELPER), patch.object(g.subprocess, "run") as check:
            check.return_value.returncode = 0
            self.assertTrue(self.ids.original_desktop(11))
            self.assertEqual(
                check.call_args.args[0],
                ["/usr/bin/codesign", "--verify", "--strict", "-R=" + g.MAC_REQUIREMENT, str(HELPER)],
            )
            check.return_value.returncode = 1
            self.assertFalse(self.ids.original_desktop(11))
            check.return_value.returncode = 0
            self.helper.parent.return_value = None
            self.assertFalse(self.ids.original_desktop(11))
            self.helper.parent.return_value = self.root
            self.helper.exe.return_value = str(HERE / HELPER.name)
            self.assertFalse(self.ids.original_desktop(11))
        self.root.username.return_value = "other"
        self.assertFalse(self.ids.original_desktop(10))
        self.root.username.return_value = "owner"
        self.ids.desktop.poll = lambda: 0
        self.assertFalse(self.ids.original_desktop(10))

    def test_worker_requires_both_the_actual_python_image_and_exact_argv(self):
        self.assertEqual(self.ids.worker(12), TID)
        self.worker.cmdline.return_value[0] = str(IMAGE)
        self.assertEqual(self.ids.worker(12), TID)
        for command in (
            [str(HERE / "other"), *ARGV[1:]], [*ARGV[:-1], "other.py"], [*ARGV, "--extra"],
        ):
            self.worker.cmdline.return_value = command + ["--thread", TID]
            self.assertIsNone(self.ids.worker(12))
        self.worker.cmdline.return_value = ARGV + ["--thread", TID]
        self.worker.exe.return_value = str(HERE / "other")
        self.assertIsNone(self.ids.worker(12))
        with self.assertRaises(PermissionError):
            g.Identities(MAIN, CLI, [*ARGV[:-1], str(HERE / "other" / "shared_transport.py")])

    def test_process_header_is_only_a_hint_and_tuple_is_rechecked(self):
        gate = g.Access(self.ids.worker, once=False)
        req = SimpleNamespace(path=gate.path, headers=self.headers)
        self.worker.net_connections.return_value = [flow()]
        for hint in ("", "0", "10", "+12", "12 ", "99999999999999999999999999"):
            self.headers["X-Banzi-Process"] = hint
            self.assertEqual(gate.check(self.conn, req), 403)
        self.headers["X-Banzi-Process"] = "12"
        self.worker.net_connections.side_effect = [[flow()], [], [flow()], [flow()]]
        self.assertEqual(gate.check(self.conn, req), 403)
        self.assertIsNone(gate.check(self.conn, req))
        self.assertEqual(self.conn.verified_identity, TID)

    def test_only_current_private_dialogs_of_multiple_members(self):
        rows = {}
        for member in ("deputy", "member_a", "member_b"):
            tid = str(uuid.uuid4())
            rows[tid] = dict(thread=tid, member=member, standalone=True, kind="dialog",
                             cwd=str(HERE / "projects" / member), project="local-fixture")
        gateway = g.Gateway(18001, self.ids, "fixture", rows.__getitem__, lambda: True)
        with patch.object(gateway, "_online"):
            for tid, row in rows.items():
                self.assertEqual(gateway._binding(tid), row)
                for change in (dict(kind="help"), dict(group=True), dict(uid="visitor"), dict(standalone=False)):
                    with patch.dict(row, change), self.assertRaises(PermissionError):
                        gateway._binding(tid)

    def test_no_relative_redirect_or_windows_extended_prefix(self):
        self.assertEqual(g._native_path(str(HERE)), HERE)
        for path in (str(HERE / ".." / "project"), "relative", "//example/dir", "\\\\?\\" + str(HERE), "a\x00"):
            with self.assertRaises(PermissionError):
                g._native_path(path)


@unittest.skipUnless(sys.platform == "darwin", "macOS loopback only")
class RealMacSocket(unittest.TestCase):
    def test_unprivileged_reverse_tuple(self):
        with socket.socket() as listener:
            listener.bind((g.LOCAL, 0))
            listener.listen()
            listener.settimeout(3)
            with socket.create_connection(listener.getsockname(), timeout=3) as sender:
                with listener.accept()[0] as receiver, sender.dup():
                    self.assertEqual(receiver.getpeername(), sender.getsockname())
                    self.assertEqual(
                        g.pid_for_flow(receiver.getpeername(), receiver.getsockname(), pid=os.getpid()), os.getpid()
                    )
