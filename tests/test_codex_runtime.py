import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import codex_runtime as runtime


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(runtime.sys, "platform", "win32"))
        self.enterContext(patch.object(runtime, "_cached", None))
        self.enterContext(patch.object(runtime, "_refresh_at", 0))
        self.old, self.new = (self.package(i) for i in (1, 2))
        self.current = self.old
        self.enterContext(
            patch.object(runtime, "_registered", side_effect=lambda: str(self.current))
        )
        self.enterContext(
            patch.object(runtime.shutil, "which", return_value=str(self.old))
        )
        self.enterContext(
            patch.object(
                runtime.os, "get_exec_path", return_value=[str(self.old.parent)]
            )
        )

    def package(self, i):
        p = (
            self.root
            / f"OpenAI.Codex_1.0.{i}.0_x64__sample"
            / "app/resources/codex.exe"
        )
        p.parent.mkdir(parents=True)
        p.write_bytes(b"sample")
        p.with_name(runtime.HOST).write_bytes(b"sample")
        return p

    def test_partial_package_switches_without_waiting_for_cache(self):
        self.assertEqual(runtime.resolve_codex(), str(self.old))
        self.old.with_name(runtime.HOST).unlink()
        self.current = self.new
        self.assertTrue(runtime.is_outdated(str(self.old)))
        self.assertEqual(runtime.resolve_codex(), str(self.new))

    def test_registration_replaces_still_intact_old_copy(self):
        with patch.object(runtime.time, "monotonic", return_value=1):
            self.assertEqual(runtime.resolve_codex(), str(self.old))
        self.current = self.new
        with patch.object(runtime.time, "monotonic", return_value=25):
            self.assertTrue(runtime.is_outdated(str(self.old)))
            self.assertFalse(runtime.is_outdated(str(self.new)))

    def test_missing_host_and_no_replacement(self):
        self.old.with_name(runtime.HOST).write_bytes(b"")
        with self.assertRaises(runtime.RuntimeUnavailable):
            runtime.resolve_codex()
        self.assertFalse(runtime.is_outdated(str(self.old)))

    def test_registration_unavailable_skips_partial_first_candidate(self):
        self.old.with_name(runtime.HOST).unlink()
        with (
            patch.object(runtime, "_registered", return_value=None),
            patch.object(
                runtime.os,
                "get_exec_path",
                return_value=[str(self.old.parent), str(self.new.parent)],
            ),
        ):
            self.assertEqual(runtime.resolve_codex(), str(self.new))

    def test_environment_is_local_and_keeps_unrelated_tools(self):
        env = {
            "Path": os.pathsep.join([str(self.old.parent), str(self.root)]),
            "CODEX_APP_RUNTIME_CLI_PATH": str(self.old),
            "OTHER": "yes",
        }
        result = runtime.child_environment(str(self.new), env)
        self.assertEqual(
            result["Path"].split(os.pathsep), [str(self.new.parent), str(self.root)]
        )
        self.assertIn(str(self.old.parent), env["Path"])
        self.assertNotIn("CODEX_APP_RUNTIME_CLI_PATH", result)
        self.assertEqual(result["OTHER"], "yes")

    def test_standalone_binary_without_packaged_companion(self):
        standalone = self.root / "codex"
        standalone.write_bytes(b"fixture")
        standalone.chmod(0o700)
        with (
            patch.object(runtime.sys, "platform", "darwin"),
            patch.object(runtime.shutil, "which", return_value=str(standalone)),
        ):
            self.assertEqual(runtime.resolve_codex(), str(standalone))
            self.assertEqual(runtime.child_environment(str(standalone), {}), {})
