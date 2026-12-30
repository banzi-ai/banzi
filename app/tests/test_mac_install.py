"""Exercise fresh and upgraded Mac admission without any live user account."""

from contextlib import nullcontext
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import codex_runtime
import launch
import mac_dependencies as deps
import settings
import shared_mac_route
import updater


class MacInstall(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_official_cli_layouts(self):
        bundle = self.base / "ChatGPT.app"
        cli = bundle / "Contents/Resources/codex"
        self.assertEqual(codex_runtime.mac_cli(bundle), cli)
        cli.mkdir(parents=True)
        self.assertEqual(codex_runtime.mac_cli(bundle), cli / "bin/codex")
        embedded = cli.parent / "codex-cli/CodexCLI.app/Contents/MacOS/codex"
        embedded.parent.mkdir(parents=True)
        embedded.touch()
        self.assertEqual(codex_runtime.mac_cli(bundle), embedded)

    def test_original_virtualenv_check_is_read_only(self):
        with (
            patch.object(sys, "platform", "darwin"),
            patch("native.codex_executable", return_value="/mock"),
            patch("launch.shutil.which", return_value="/mock"),
            patch("launch.subprocess.check_output", return_value="v22.0.0"),
            patch("launch.importlib.util.find_spec", side_effect=lambda x: x if x in {"cryptography", "keyring"} else None),
            patch.object(deps, "prepare") as prepare,
            patch("launch.subprocess.run") as run,
        ):
            self.assertTrue(launch.check())
            prepare.assert_not_called()
            run.assert_not_called()

    def test_admission_setup_upgrade_and_opt_out(self):
        for worker, demo, disabled in [(None, False, False), ("worker", False, False),
                                        (None, True, False), (None, False, True)]:
            team = MagicMock(demo=demo, mockapi=None, root=self.base, update_worker=worker)
            server = MagicMock(server_port=settings.PORT)
            accepted = threading.Event()
            called = threading.Event()

            def start(root, **kw):
                if root == self.base and (not worker or accepted.is_set()):
                    called.set()

            def ready(*args):
                self.assertFalse(called.is_set())
                accepted.set()
                return MagicMock(closed=False)

            def serve():
                if not (disabled or demo):
                    self.assertTrue(called.wait(4))

            server.serve_forever.side_effect = serve
            with (
                patch("site_app.listen", return_value=nullcontext(server)),
                patch("local_sidebar.enabled", return_value=False),
                patch("live_units.attach"),
                patch("reviews.service"),
                patch("space_guard.startup"),
                patch("space_service.serve"),
                patch("horse_plans.serve"),
                patch.object(settings, "desktop", return_value=False),
                patch.object(launch, "data_root", return_value=self.base),
                patch.object(updater, "ready", side_effect=ready),
                patch.object(launch, "_mac_start", side_effect=start) as shared,
                patch.object(sys, "platform", "darwin"),
                patch.dict(os.environ, BANZI_SHARED_DESKTOP="0" if disabled else "1"),
            ):
                if not disabled:
                    os.environ.pop("BANZI_SHARED_DESKTOP")
                launch.serve(team, settings.PORT, False)
                self.assertEqual(shared.call_count, int(not (disabled or demo)))

    def test_upgrade_waits_for_live_desktop(self):
        app = MagicMock()
        app.d.last_arrival = 42
        gate = updater.Gate()
        with (
            patch.object(updater, "busy", return_value=False),
            patch.object(sys, "platform", "darwin"),
            patch.object(shared_mac_route, "busy", side_effect=[True, False]),
        ):
            self.assertFalse(gate.drain(app, 42))
            app.f.pause_for_update.assert_not_called()
            self.assertFalse(gate.closed)
            self.assertTrue(gate.drain(app, 42))

    def test_new_install_and_failure_isolate_optional_dependencies(self):
        stop = threading.Event()
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(deps, "_installed", return_value=True),
            patch.object(deps.subprocess, "run") as run,
        ):
            self.assertTrue(deps.prepare())
            run.assert_not_called()
        with (
            patch.object(deps, "prepare", side_effect=[OSError(), False, True]) as prepare,
            patch("shared_macos.on_start") as connect,
        ):
            for _ in range(2):
                launch._mac_start(self.base, stopping=stop, app=None)
                connect.assert_not_called()
            launch._mac_start(self.base, stopping=stop, app=None)
            connect.assert_called_once()
            stop.set()
            launch._mac_start(self.base, stopping=stop, app=None)
            self.assertEqual(prepare.call_count, 3)

    def test_old_launcher_bootstraps_once_without_changing_venv(self):
        target = self.base / "private/mac-fixture"
        env = {"OPENAI_API_KEY": "unused", "CODEX_HOME": "unused", "PIP_EXTRA_INDEX_URL": "unused"}

        def install(command, **kw):
            self.assertIn("--require-hashes", command)
            self.assertIn("--only-binary=:all:", command)
            self.assertIn("--no-deps", command)
            self.assertFalse(env.keys() & kw["env"].keys())
            req = Path(command[-1]).read_text("ascii")
            self.assertEqual(req.count("--hash=sha256:"), 13)
            directory = Path(command[command.index("--target") + 1])
            self.assertFalse(target.exists())
            self.assertTrue(directory.is_relative_to(target.parent))
            for name, version in deps.PACKAGES.items():
                self.assertIn(f"{name}=={version}", req)
                (directory / name).mkdir()
                (directory / name / "__init__.py").touch()
                dist = directory / f"{name}-{version}.dist-info"
                dist.mkdir()
                (dist / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n", encoding="ascii")

        with (
            patch.object(sys, "path", list(sys.path)),
            patch.object(sys, "platform", "darwin"),
            patch.dict(os.environ, env),
            patch.object(deps, "_folder", return_value=target),
            patch.object(deps, "_private"),
            patch.object(deps.metadata, "version", return_value="missing"),
            patch.object(deps.subprocess, "run", side_effect=install) as run,
        ):
            self.assertFalse(deps.activate())
            self.assertTrue(deps.prepare())
            self.assertTrue(deps.prepare())
            run.assert_called_once()
            self.assertEqual(sys.path.count(str(target)), 1)
            with patch.object(deps, "_private", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    deps.activate()
