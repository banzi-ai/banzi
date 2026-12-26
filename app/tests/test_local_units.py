"""No installed directory, real releases, service, credentials or remote hosts."""

from contextlib import redirect_stderr
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import local_units as local
import update_source as source
from tests.test_update_source import bundle, package, VERSION


BASELINE = "0.2.0-alpha.20"
NEXT = "0.2.0-alpha.22"


class Host:
    def __init__(self, installed=BASELINE):
        self.current = SimpleNamespace(version=installed)
        self.ready = threading.Event()
        self.prepared = []

    def prepare(self, base, version):
        self.prepared.append(base)
        assert (base / "site_app.py").read_text("utf8") == "# app"
        return SimpleNamespace(version=version)

    def activate(self, candidate, persist):
        assert source.higher(candidate.version, self.current.version)
        persist()
        self.current = candidate
        self.ready.set()


class LocalUpdates(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.base = self.root / "installed"
        self.base.mkdir()
        self.home = self.base / ".banzi-updates"
        self.archive, self.release = self.package(VERSION)
        self.host = Host()
        self.enterContext(patch.object(local, "_BASE", self.base))
        self.enterContext(patch.object(local, "_VERSION", BASELINE))
        self.enterContext(patch("settings.VERSION", BASELINE))
        self.desktop = self.enterContext(patch("settings.desktop", return_value=True))
        self.enterContext(patch("settings.BASE", self.base))
        self.enterContext(patch.object(local, "_INTERVAL", 0.02))
        self.network = self.enterContext(
            patch.object(source, "_download", side_effect=AssertionError)
        )

    def tearDown(self):
        self.network.assert_not_called()
        self.assertFalse((self.base / "site_app.py").exists())
        self.assertFalse((self.base / "工作区").exists())

    def package(self, version):
        files = {k: v.replace(VERSION, version) for k, v in package().items()}
        _, raw = bundle(files, prefix="Banzi-Community-" + version)
        release = source.Release(version, sha256(raw).hexdigest(), len(raw))
        path = self.root / release.name
        path.write_bytes(raw)
        return path, release

    def stage(self):
        local.stage(self.archive, VERSION, self.release.digest)

    def start(self, host):
        stop = threading.Event()
        worker = local.start(host, stop)
        self.addCleanup(worker.join, 4)
        self.addCleanup(stop.set)
        return worker, stop

    def test_only_stage_until_listener_then_restore_fresh_copy(self):
        self.stage()
        self.assertEqual(local.status(), {"installed": BASELINE, "pending": VERSION})
        self.assertFalse(self.host.prepared)
        self.archive.unlink()
        worker, stop = self.start(self.host)
        self.assertTrue(self.host.ready.wait(6))
        stop.set()
        worker.join(4)
        self.assertFalse(worker.is_alive())
        self.assertEqual(local.status(), {"installed": BASELINE, "active": VERSION})
        again = Host()
        self.start(again)
        self.assertEqual(again.current.version, VERSION)
        self.assertEqual(len(again.prepared), 1)
        self.assertNotEqual(again.prepared, self.host.prepared)
        self.assertFalse(any(p.exists() for p in again.prepared + self.host.prepared))

    def test_incompatible_host_and_failed_commit_preserve_previous(self):
        self.stage()
        local._apply(self.host)
        pending, release = self.package(NEXT)
        before = (self.home / "active.json").read_bytes()
        for obj, name in [(self.host, "prepare"), (local, "_replace")]:
            local.stage(pending, NEXT, release.digest)
            with (
                patch.object(obj, name, side_effect=ValueError),
                self.assertRaises(ValueError),
            ):
                local._apply(self.host)
            self.assertEqual(self.host.current.version, VERSION)
            self.assertEqual((self.home / "active.json").read_bytes(), before)
            local._apply(self.host)
        self.assertEqual(self.host.current.version, NEXT)

    def test_pending_is_single_use_and_no_downgrade(self):
        self.stage()
        with self.assertRaises(source.UpdateError):
            self.stage()
        local._apply(self.host)
        local._apply(self.host)
        self.assertEqual(len(self.host.prepared), 1)
        with self.assertRaises(source.UpdateError):
            self.stage()

    def test_mutated_saved_archive_and_wrong_baseline_never_activate(self):
        self.stage()
        saved = self.home / (self.release.digest + ".zip")
        saved.write_bytes(b"x" * self.release.size)
        with self.assertRaises(source.UpdateError):
            local._apply(self.host)
        self.assertEqual(local.status()["rejected"], VERSION)
        self.assertFalse(self.host.prepared)
        saved.unlink()
        self.stage()
        local._apply(self.host)
        with (
            patch.object(local, "_VERSION", "0.2.0-alpha.19"),
            patch("settings.VERSION", "0.2.0-alpha.19"),
        ):
            host = Host("0.2.0-alpha.19")
            worker, stop = self.start(host)
            stop.set()
            worker.join(4)
            self.assertFalse(host.prepared)
        saved.write_bytes(b"x")
        again = Host()
        self.start(again)
        self.assertFalse(again.prepared)
        self.assertEqual(again.current.version, BASELINE)

    def test_revalidate_right_before_commit(self):
        self.stage()
        saved = self.home / (self.release.digest + ".zip")
        activate = self.host.activate

        def replace_after_prepare(candidate, persist):
            saved.write_bytes(b"x" * self.release.size)
            activate(candidate, persist)

        self.host.activate = replace_after_prepare
        with self.assertRaises(source.UpdateError):
            local._apply(self.host)
        self.assertFalse((self.home / "active.json").exists())
        self.assertEqual(self.host.current.version, BASELINE)
        self.assertEqual(local.status()["rejected"], VERSION)

    def test_new_installation_cannot_implicitly_reuse_control_directory(self):
        self.stage()
        second = self.root / "second"
        self.base.rename(second)
        with patch.object(local, "_BASE", second), patch("settings.BASE", second):
            with self.assertRaises(source.UpdateError):
                local._apply(self.host)
            self.assertFalse(self.host.prepared)
            self.assertEqual(local.status()["rejected"], "invalid")

    def test_explicit_archive_checked_before_dispatch(self):
        with self.assertRaises(source.UpdateError):
            local.stage(self.archive, VERSION, "0" * 64)
        for key in ("工作区", "附件", ".banzi-updates"):
            unsafe = self.root / key / self.archive.name
            unsafe.parent.mkdir()
            unsafe.write_bytes(self.archive.read_bytes())
            with self.assertRaises(source.UpdateError):
                local.stage(unsafe, VERSION, self.release.digest)
        for path in (Path(self.archive.name), self.base / ".." / self.archive.name):
            with self.assertRaises(source.UpdateError):
                local.stage(path, VERSION, self.release.digest)
        files = package()
        files["../invalid.py"] = "pass"
        bad, data = bundle(files)
        self.archive.write_bytes(data)
        with self.assertRaises(ValueError):
            local.stage(self.archive, VERSION, bad.digest)
        self.assertFalse((self.home / "pending.json").exists())

    def test_hardlink_and_reparse_point_refused(self):
        link = self.root / "another"
        os.link(self.archive, link)
        with self.assertRaises(source.UpdateError):
            self.stage()
        link.unlink()
        self.stage()
        os.link(self.home / "pending.json", link)
        with self.assertRaises(source.UpdateError):
            local._apply(self.host)
        self.assertFalse(self.host.prepared)
        link.unlink()
        original = Path.lstat

        def redirected(path):
            if path == self.home:
                return SimpleNamespace(
                    st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
                )
            return original(path)

        with (
            patch.object(Path, "lstat", redirected),
            self.assertRaises(source.UpdateError),
        ):
            local._apply(self.host)
        self.assertFalse(self.host.prepared)

    def test_descriptor_cannot_redirect_or_modify_installation(self):
        self.stage()
        pending = self.home / "pending.json"
        request = json.loads(pending.read_bytes())
        request["zip"] = str(self.archive)
        pending.write_text(json.dumps(request), encoding="utf8")
        with self.assertRaises(TypeError):
            local._apply(self.host)
        self.assertFalse(self.host.prepared)

    def test_non_desktop_does_not_stage_or_expose_argument(self):
        self.desktop.return_value = False
        output = io.StringIO()
        with redirect_stderr(output):
            self.assertEqual(
                local.main(
                    [
                        "stage",
                        "--archive",
                        str(self.archive),
                        "--version",
                        VERSION,
                        "--sha256",
                        self.release.digest,
                    ]
                ),
                1,
            )
        self.assertNotIn(str(self.archive), output.getvalue())
        self.assertNotIn(self.release.digest, output.getvalue())
        self.assertFalse(self.home.exists())
