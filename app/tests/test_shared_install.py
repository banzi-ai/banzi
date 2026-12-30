"""Offline entry point tests: never launch a UI, pip or an external connection."""

from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
import contextlib
import threading

import launch
import provider_config
import settings
import shared_install as shared


class Install(TestCase):
    def setUp(self):
        self.local = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.local / ".codex"
        self.home.mkdir()
        self.root = self.local / "BanziCommunity"
        self.enterContext(patch.dict(os.environ))
        for key in list(os.environ):
            if key.upper().startswith(("CODEX_", "BANZI_", "OPENAI_")):
                del os.environ[key]
        os.environ.update(LOCALAPPDATA=str(self.local), CODEX_HOME=str(self.home))
        self.enterContext(patch.object(Path, "home", return_value=self.local))
        self.enterContext(patch.object(settings, "_standalone", True))
        self.enterContext(patch.object(launch, "data_root", return_value=self.root))
        self.enterContext(patch.object(launch, "signed_in", return_value=True))
        self.enterContext(patch.object(launch, "check", return_value=True))

    def test_owner_setup_then_update(self):
        # Provider selection and original pins are real. No account or model access.
        def serve(team, port, show):
            self.assertFalse(show)
            with patch.object(sys, "platform", "win32"):
                self.assertEqual(shared.eligible(self.root), self.home)
                with patch.object(shared.subprocess, "run") as child:
                    child.return_value = SimpleNamespace(returncode=0, stdout=b"pending\n")
                    shared.on_start(self.root)
                    child.assert_called_once()
                    cmd = child.call_args.args[0]
                    self.assertEqual(cmd[-1], "--prepare")
                    self.assertEqual(child.call_args.kwargs["env"]["CODEX_HOME"], str(self.home))
                    self.assertEqual(os.environ["CODEX_HOME"], str(self.root / ".codex-community"))

        with patch("team.Team"), patch("launch.serve", side_effect=serve) as app:
            self.assertEqual(launch.main(["setup", "--no-open"]), 0)
            data = self.root / ".private"
            pin = (data / "local-codex.sha256").read_bytes()
            self.assertEqual(pin, provider_config._fingerprint(self.home))
            (data / "state.sqlite").write_bytes(b"fixture-team-and-bindings")
            before = {p.name: p.read_bytes() for p in data.iterdir()}
            os.environ["CODEX_HOME"] = str(self.home)
            self.assertEqual(launch.main(["run", "--no-open"]), 0)
            self.assertEqual(before, {p.name: p.read_bytes() for p in data.iterdir()})
            self.assertEqual(app.call_count, 2)

    def test_legacy_api_keeps_history_even_with_local_chatgpt(self):
        import io

        dedicated = launch.prepare(self.root)
        state = self.root / ".private/state.sqlite"
        state.write_bytes(b"existing")
        with self.assertRaises(RuntimeError):
            with provider_config.session(self.home, dedicated, "auto", probe=lambda _: True):
                self.fail()
        self.assertFalse((state.parent / "local-codex.sha256").exists())
        os.environ["OPENAI_API_KEY"] = "generated-test-only"
        with provider_config.session(self.home, dedicated, "auto", probe=lambda _: True) as api:
            self.assertIsNotNone(api)
            self.assertIsNone(provider_config.local_home(dedicated))
            self.assertEqual(provider_config.source_home(), self.home)
            provider_config.pin_local_home(dedicated)
            with patch.object(sys, "platform", "win32"), patch.object(shared.subprocess, "run") as child:
                self.assertEqual(shared.eligible(self.root), dedicated)
                child.return_value = SimpleNamespace(returncode=0, stdout=b"pending\n")
                shared.on_start(self.root)
                child.assert_called_once()
                kw = child.call_args.kwargs
                self.assertEqual(kw["env"]["CODEX_HOME"], str(dedicated))
                self.assertNotIn(api.key, repr(kw["env"]) + repr(child.call_args.args))
                self.assertEqual(shared.read_request(io.BytesIO(kw["input"])), (api, self.home))
                with patch.object(provider_config, "active", return_value=object()):
                    self.assertIsNone(shared.eligible(self.root))
        self.assertEqual(
            (state.parent / "local-codex.sha256").read_bytes(), provider_config._fingerprint(dedicated)
        )
        self.assertEqual(state.read_bytes(), b"existing")

    def test_new_api_keeps_local_history_and_rejects_wrong_destinations(self):
        import io
        from dataclasses import replace

        dedicated = launch.prepare(self.root)
        os.environ["OPTION_FOR_MODEL"] = "generated-test-only"
        (self.home / "config.toml").write_text(
            'model_provider="test"\nmodel="mock"\n[model_providers.test]\n'
            'base_url="http://127.0.0.1:1/v1"\nenv_key="OPTION_FOR_MODEL"\n',
            encoding="utf8",
        )
        with provider_config.session(self.home, dedicated, "auto", probe=lambda _: True) as api:
            with patch.object(sys, "platform", "win32"):
                self.assertEqual(shared.eligible(self.root), self.home)
            self.assertNotIn("OPTION_FOR_MODEL", os.environ)
            self.assertEqual(
                shared.read_request(io.BytesIO(shared.pipe_request(api, self.home))), (api, self.home)
            )
            pin = shared.route_id(api, self.home)
            self.assertEqual(shared.route_id(replace(api, key="rotated"), self.home), pin)
            self.assertNotEqual(shared.route_id(replace(api, model="other"), self.home), pin)
            self.assertNotEqual(shared.route_id(None, self.home), pin)
            self.assertNotEqual(shared.route_id(api, dedicated), pin)
            for url in (
                "http://example.invalid",
                "https://user:pass@example.invalid",
                "https://example.invalid?key=1",
            ):
                with self.assertRaises(ValueError):
                    shared.read_request(io.BytesIO(shared.pipe_request(replace(api, url=url), self.home)))

    @skipUnless(sys.platform == "win32", "Windows desktop")
    def test_desktop_reopen_and_provider_isolation(self):
        try:
            import shared_desktop as desktop
        except ImportError as exc:
            if exc.name and exc.name.split(".")[0] in {"websockets", "psutil", "win32api", "win32crypt"}:
                self.skipTest("Windows dependencies unavailable")
            raise
        os.environ["CUSTOM_MODEL_ACCESS"] = "synthetic-only-api"
        (self.home / "config.toml").write_text(
            'model_provider="test"\nmodel="mock"\n[model_providers.test]\n'
            'base_url="http://127.0.0.1:1/v1"\nenv_key="CUSTOM_MODEL_ACCESS"\n',
            encoding="utf8",
        )
        provider = provider_config.detect(self.home, self.root / ".codex-community", "api")
        cfg = dict(
            home=str(self.home),
            source=str(self.home),
            host=str(self.root),
            provider="banzi_api",
            route=shared.route_id(provider, self.home),
        )
        with (
            patch.object(desktop, "HOME", self.home),
            patch.object(desktop, "CLI", "test", create=True),
            patch.object(desktop, "NODE", "node", create=True),
        ):
            self.assertEqual(desktop.resolve_route(cfg), provider)
            self.assertEqual(desktop.resolve_route(cfg, (provider, self.home)), provider)
            argv, backend, ui = desktop.execution_options(1234, "a" * 64, provider)
            self.assertEqual(backend["BANZI_PROVIDER_API_KEY"], provider.key)
            self.assertNotIn(provider.key, str(ui) + str(argv))
            self.assertIn('model_provider="banzi_api"', argv)
            self.assertNotIn('model_provider="openai"', argv)
            self.assertNotIn("CUSTOM_MODEL_ACCESS", backend)
            del os.environ["CUSTOM_MODEL_ACCESS"]
            with self.assertRaises(RuntimeError):
                desktop.resolve_route(cfg)
            with self.assertRaises(PermissionError):
                desktop.resolve_route(dict(cfg, provider="openai"), (provider, self.home))
            with self.assertRaises(PermissionError):
                desktop.resolve_route(dict(cfg, route="0" * 64), (provider, self.home))
            argv, backend, ui = desktop.execution_options(1234, "a" * 64, None)
            self.assertEqual(backend, ui)
            self.assertIn('model_provider="openai"', argv)

    def test_check_does_not_provision(self):
        with patch.object(shared, "on_start") as start:
            self.assertEqual(launch.main(["check"]), 0)
            start.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_environment_is_scoped(self):
        os.environ.update(
            BANZI_PROVIDER_API_KEY="fixture",
            OPENAI_API_KEY="fixture",
            CODEX_APP_SERVER_WS_URL="fixture",
            PYTHONPATH="fixture",
        )
        env = shared.env_for_owner(self.home)
        self.assertEqual(
            {k for k in env if k.startswith(("BANZI_", "OPENAI_", "CODEX_", "PYTHON"))}, {"CODEX_HOME"}
        )

    def test_natural_exit_waits_for_idle_once_and_respects_stop(self):
        from unittest.mock import Mock

        app = SimpleNamespace(t=SimpleNamespace(root=self.root))
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, False, True]
        launch_once = Mock(return_value="ready")
        with (
            patch.object(shared, "_after_exit", return_value=True),
            patch.object(shared, "eligible", return_value=self.home),
            patch("updater.busy", side_effect=[True, False]) as busy,
        ):
            self.assertEqual(shared._deferred(123, stop, app, self.home, launch_once), "ready")
            self.assertEqual(busy.call_count, 2)
            self.assertEqual(shared._deferred(123, stop, app, self.home, launch_once), "pending")
            launch_once.assert_called_once_with()

    @skipUnless(sys.platform == "win32", "Windows process wait handles")
    def test_real_exit_signal_waits_for_idle_and_can_be_cancelled(self):
        import subprocess
        from unittest.mock import Mock
        from concurrent.futures import ThreadPoolExecutor

        app = SimpleNamespace(t=SimpleNamespace(root=self.root))
        for cancelled in (True, False):
            stop = threading.Event()
            called = Mock(return_value="ready")
            joined = threading.Event()
            original = shared._after_exit

            def wait(pid, event):
                joined.set()
                return original(pid, event)

            with (
                subprocess.Popen(
                    [sys.executable, "-I", "-B", "-c", "import sys; sys.stdin.buffer.read(1)"],
                    stdin=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                ) as child,
                patch.object(shared, "_after_exit", side_effect=wait),
                patch.object(shared, "eligible", return_value=self.home),
                patch("updater.busy", side_effect=[True, False]) as busy,
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                future = pool.submit(shared._deferred, child.pid, stop, app, self.home, called)
                try:
                    self.assertTrue(joined.wait(3))
                    self.assertFalse(future.done())
                    busy.assert_not_called()
                    called.assert_not_called()
                    if cancelled:
                        stop.set()
                        self.assertEqual(future.result(4), "pending")
                        self.assertIsNone(child.poll())
                        called.assert_not_called()
                    else:
                        child.stdin.close()
                        self.assertEqual(future.result(10), "ready")
                        self.assertEqual(busy.call_count, 2)
                        called.assert_called_once_with()
                finally:
                    stop.set()
                    child.stdin.close()

    def test_launch_guard_returns_pending(self):
        with patch.object(shared.subprocess, "Popen") as start:
            start.return_value.poll.return_value = 20
            self.assertEqual(shared.connect(self.local), "pending")
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0][-1], "--auto")
            start.return_value.terminate.assert_not_called()

    def test_unverified_child_never_counts_as_ready(self):
        with patch.object(shared.subprocess, "Popen") as start:
            start.return_value.poll.return_value = 1
            self.assertEqual(shared.connect(self.local), "unavailable")

    def test_admission_before_shared_start(self):
        from unittest.mock import MagicMock
        import updater

        owner = MagicMock(demo=False, mockapi=None, root=self.root, update_worker="trial")
        server = MagicMock()
        server.server_port = settings.PORT
        admitted = threading.Event()
        called = threading.Event()

        def shared_job(root, **kwargs):
            if admitted.is_set() and root == self.root:
                called.set()

        def ready(*args):
            self.assertFalse(called.is_set())
            admitted.set()
            return MagicMock(closed=False)

        def serve_once():
            self.assertTrue(called.wait(4))

        server.serve_forever.side_effect = serve_once
        with (
            patch("site_app.listen", return_value=contextlib.nullcontext(server)),
            patch("local_sidebar.enabled", return_value=False),
            patch("live_units.attach"),
            patch("reviews.service"),
            patch("space_guard.startup"),
            patch("space_service.serve"),
            patch("horse_plans.serve"),
            patch.object(updater, "ready", side_effect=ready),
            patch.object(shared, "on_start", side_effect=shared_job) as start,
            patch.object(sys, "platform", "win32"),
        ):
            launch.serve(owner, settings.PORT, False)
            start.assert_called_once()
            self.assertEqual(start.call_args.args, (self.root,))
