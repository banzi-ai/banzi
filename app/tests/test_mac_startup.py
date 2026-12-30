"""Mac desktop startup guards, mocked on non-Darwin hosts."""

import io
from pathlib import Path
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    import shared_macos as mac
except ModuleNotFoundError as exc:
    if exc.name.split(".")[0] in ("psutil", "websockets"):
        raise unittest.SkipTest("Mac desktop dependencies unavailable") from exc
    raise


class MacStartup(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        self.root = self.home / "BanziCommunity"
        self.app = SimpleNamespace(t=SimpleNamespace(root=self.root), update_gate=Mock())
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.return_value = False
        self.enterContext(patch.object(mac, "mac_enabled", return_value=True))
        self.enterContext(patch.object(mac, "eligible", return_value=self.home))
        self.enterContext(patch.object(mac.provider_config, "source_home", return_value=self.home))
        self.enterContext(patch.object(mac.provider_config, "active", return_value=None))
        self.locked = self.enterContext(patch.object(mac.route, "busy", return_value=False))
        self.live = self.enterContext(patch.object(mac.route, "is_live", return_value=False))
        self.real_launch = mac._launch
        self.spawn = self.enterContext(patch.object(mac, "_launch", return_value="ready"))
        self.running = self.enterContext(patch.object(mac, "desktop_running", return_value=False))
        self.busy = self.enterContext(patch("updater.busy", return_value=False))

    def test_start_after_natural_exit_and_idle(self):
        self.running.side_effect = [True, False, False, False]
        self.busy.side_effect = [True, False, False]
        self.assertEqual(mac.start(self.root, self.stop, self.app), "ready")
        self.assertEqual(self.stop.wait.call_count, 3)
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[:2], (self.home, None))
        self.app.update_gate.enter.assert_called_once()
        self.app.update_gate.leave.assert_called_once()

    def test_cancel_on_stop_or_new_window(self):
        self.running.side_effect = [False, True, True]
        self.stop.wait.side_effect = [False, True]
        self.assertEqual(mac.start(self.root, self.stop, self.app), "pending")
        self.spawn.assert_not_called()

    def test_reuse_confirmed_live_desktop(self):
        self.live.return_value = True
        self.assertEqual(mac.start(self.root, self.stop, self.app), "ready")
        self.spawn.assert_not_called()
        self.running.assert_not_called()

    def test_keep_missing_or_new_member_bindings_untouched(self):
        for initial in ([], [dict(member="one"), dict(member="two")]):
            payload = mac.pipe_request(None, self.home) + b"\n"
            source = SimpleNamespace(buffer=io.BytesIO(payload))
            fake = SimpleNamespace(platform="darwin", stdin=source,
                                   flags=SimpleNamespace(isolated=1, utf8_mode=1), dont_write_bytecode=True)
            with (patch.object(mac, "sys", fake),
                  patch.dict(os.environ, CODEX_HOME=str(self.home)),
                  patch.object(os, "getuid", return_value=501, create=True), patch.object(os, "umask"),
                  patch.object(mac.settings, "data_root", return_value=self.root),
                  patch.object(mac.route, "argv"), patch.object(mac, "installed"),
                  patch.object(mac, "exclusive"), patch.object(mac.route, "clear_stale"),
                  patch.object(mac, "Scope") as scope, patch.object(mac, "run_gateway") as run):
                scope.return_value.list_bindings.return_value = initial
                mac._gateway()
                scope.return_value.list_bindings.assert_called_once()
                self.assertIs(run.call_args.args[3], scope.return_value)
                self.assertFalse(self.root.exists())

    def test_decline_new_window_and_start_once_when_switch_finishes(self):
        self.locked.side_effect = [True, False]
        self.assertEqual(mac.start(self.root, self.stop, self.app), "ready")
        self.spawn.assert_called_once()
        self.app.update_gate.enter.assert_called_once()
        self.assertEqual(self.stop.wait.call_count, 2)

    def test_close_gate_or_stop_during_signature_check(self):
        self.app.update_gate.enter.return_value = False
        self.assertEqual(mac.start(self.root, self.stop, self.app), "pending")
        self.spawn.assert_not_called()
        self.app.update_gate.leave.assert_not_called()
        self.app.update_gate.enter.return_value = True

        def stop_after_verification(home, provider, admit):
            self.stop.is_set.return_value = True
            self.assertFalse(admit())
            return "pending"

        self.spawn.side_effect = stop_after_verification
        self.assertEqual(mac.start(self.root, self.stop, self.app), "pending")
        self.app.update_gate.leave.assert_called_once()

    def test_abort_for_new_work_during_verification(self):
        def new_work(home, provider, admit):
            self.busy.return_value = True
            self.assertFalse(admit())
            return "pending"

        self.spawn.side_effect = new_work
        self.stop.wait.side_effect = [False, True]
        self.assertEqual(mac.start(self.root, self.stop, self.app), "pending")
        self.app.update_gate.leave.assert_called_once()

    def test_only_verified_legacy_api_keeps_history_in_place(self):
        dedicated = self.root / ".codex-community"
        provider = mac.provider_config.Provider("https://example.invalid/v1", "test", "low", "k")
        mac.eligible.return_value = dedicated
        with patch.object(mac.provider_config, "execution_home", return_value=dedicated):
            with self.assertRaises(PermissionError):
                mac.start(self.root, self.stop, self.app)
            mac.provider_config.active.return_value = provider
            self.assertEqual(mac.start(self.root, self.stop, self.app), "ready")
            self.assertEqual(self.spawn.call_args.args[:2], (dedicated, provider))
        self.assertFalse(self.root.exists())

    def test_unavailable_does_not_reopen_or_log_failure_detail(self):
        self.spawn.side_effect = ValueError("secret")
        with patch("builtins.print") as output:
            mac.on_start(self.root, stopping=self.stop, app=self.app)
        self.assertNotIn("secret", repr(output.call_args_list))
        self.spawn.assert_called_once()
        self.app.update_gate.leave.assert_called_once()

    def test_launch_requires_parent_confirmation_and_private_pipe(self):
        provider = mac.provider_config.Provider("https://example.invalid/v1", "test", "low", "private-value", "LOCAL")
        for approve in (False, True):
            with (patch.dict(os.environ, LOCAL="private-value"),
                  patch.object(mac.subprocess, "Popen") as start):
                child = start.return_value
                child.stdout.readline.side_effect = [b"confirm\n", b"ready\n"]
                status = self.real_launch(self.home, provider, lambda: approve)
                self.assertEqual(status, "ready" if approve else "pending")
                self.assertNotIn("private-value", repr(start.call_args))
                writes = [c.args[0] for c in child.stdin.write.call_args_list]
                self.assertEqual(writes[0], mac.pipe_request(provider, self.home) + b"\n")
                self.assertEqual(writes[1:], [b"go\n"] if approve else [])

    def test_verified_bundle_only(self):
        contents = self.home / "Codex.app/Contents"
        contents.mkdir(parents=True)
        info = dict(CFBundleExecutable="Codex", CFBundleIdentifier="com.openai.codex")
        (contents / "Info.plist").write_bytes(mac.plistlib.dumps(info))
        files = [contents / "MacOS/Codex", contents / "Resources/codex", contents / "Resources/app.asar"]
        for f in files:
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(b"CODEX_APP_SERVER_WS_URL")
        with (patch.object(mac, "_identity", side_effect=lambda x: x.stat().st_size),
              patch.object(os, "access", return_value=True),
              patch.dict(os.environ, CODEX_HOME=str(self.home)),
              patch.object(mac.subprocess, "run") as read):
            read.return_value.stdout = b"--listen --ws-auth --ws-token-sha256"
            image = mac.verify(contents.parent)
            self.assertIn("-R=" + mac.MAC_REQUIREMENT, read.call_args_list[0].args[0])
            self.assertEqual(read.call_args_list[1].args[0][-1], str(files[1]))
            self.assertIn("-R=" + mac.MAC_REQUIREMENT, read.call_args_list[1].args[0])
            self.assertTrue(image.intact())
            nested = files[1] / "bin" / "codex"
            files[1].unlink()
            nested.parent.mkdir(parents=True)
            nested.write_bytes(b"cli")
            image = mac.verify(contents.parent)
            self.assertEqual(image.cli, nested)
            self.assertEqual(read.call_args.args[0][0], str(nested))
            embedded = contents / "Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
            embedded.parent.mkdir(parents=True)
            embedded.write_bytes(b"embedded cli")
            image = mac.verify(contents.parent)
            self.assertEqual(image.cli, embedded)
            self.assertEqual(read.call_args_list[-2].args[0][-1], str(embedded))
            self.assertEqual(read.call_args.args[0][0], str(embedded))
            read.return_value.stdout = b"--listen"
            with self.assertRaises(PermissionError):
                mac.verify(contents.parent)
            files[-1].write_bytes(b"x")
            self.assertFalse(image.intact())
            with self.assertRaises(PermissionError):
                mac.verify(contents.parent)

    def test_no_live_window_takeover(self):
        with (patch.object(mac, "Identities"), patch.object(mac.route, "argv"),
              patch.object(mac.subprocess, "Popen") as child):
            self.running.return_value = True
            report = Mock()
            mac.run_gateway(Mock(), self.home, None, Mock(), report, Mock())
            report.assert_called_once_with("pending")
            child.assert_not_called()

    def test_manual_reopen_during_preflight_waits_until_next_idle_exit(self):
        with (patch.object(mac, "Identities") as ids, patch.object(mac.route, "argv"),
              patch.object(mac.socket, "socket") as sock, patch.object(mac, "Gateway") as gateway,
              patch.object(mac, "wait_for_backend"), patch.object(mac.subprocess, "Popen") as child):
            sock.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 20001)
            ids.return_value.desktop = None
            child.return_value.poll.return_value = None
            self.running.side_effect = [False, True]
            report = Mock()
            mac.run_gateway(Mock(), self.home, None, Mock(), report, lambda: True)
            report.assert_called_once_with("pending")
            child.assert_called_once()
            self.assertIn("app-server", child.call_args.args[0])
            gateway.return_value.stop_listening.assert_called_once()
            child.return_value.terminate.assert_called_once()
        # A manual window stays open through the next check. The waiting
        # launcher only proceeds once that window has exited naturally.
        self.running.side_effect = [False, False, True, False, False]
        self.spawn.side_effect = ["pending", "ready"]
        self.assertEqual(mac.start(self.root, self.stop, self.app), "ready")
        self.assertEqual(self.spawn.call_count, 2)
        self.assertEqual(self.app.update_gate.leave.call_count, 2)

    def test_image_change_still_blocks_launch(self):
        with (patch.object(mac, "Identities"), patch.object(mac.route, "argv"),
              patch.object(mac.subprocess, "Popen") as child):
            image = Mock()
            image.intact.return_value = False
            with self.assertRaises(PermissionError):
                mac.run_gateway(image, self.home, None, Mock(), Mock(), Mock())
            child.assert_not_called()

    def test_run_checks_idle_again_after_preflight_and_before_ui(self):
        with (patch.object(mac, "Identities") as ids, patch.object(mac.route, "argv"),
              patch.object(mac.socket, "socket") as socket, patch.object(mac, "Gateway"),
              patch.object(mac, "wait_for_backend"), patch.object(mac.subprocess, "Popen") as child):
            socket.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 20001)
            ids.return_value.desktop = None
            child.return_value.poll.return_value = None
            report = Mock()
            mac.run_gateway(Mock(), self.home, None, Mock(), report, lambda: False)
            report.assert_called_once_with("pending")
            child.assert_called_once()
            self.assertIn("app-server", child.call_args.args[0])
            child.return_value.terminate.assert_called_once()

    def test_provider_only_to_backend(self):
        provider = mac.provider_config.Provider("https://example.invalid/v1", "test", "low", "fixture", "LOCAL_MODEL")
        with patch.dict(os.environ, LOCAL_MODEL="fixture", CODEX_APP_SERVER_WS_URL="old"):
            args, backend, ui = mac.options(Mock(), self.home, 40000, "a"*64, provider)
            self.assertNotIn("fixture", repr(ui) + repr(args))
            self.assertNotIn("CODEX_APP_SERVER_WS_URL", ui)
            self.assertEqual(backend["BANZI_PROVIDER_API_KEY"], "fixture")
            self.assertIn("ws://127.0.0.1:40000", args)
            self.assertNotIn("features.windows_sandbox_service=true", args)
