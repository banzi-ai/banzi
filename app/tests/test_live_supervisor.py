"""Exercise live-to-cold handoff using only temporary controls and fake workers."""

import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import updater as u


def slot(n):
    return dict(id=str(n) * 32, version=f"1.0.{n}")


class LiveSupervisorTests(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = u.private(base / "BanziUpdates")
        self.worker = "a" * 32
        self.control = u.private(self.home / ("run-" + self.worker))
        self.state = self.home / "state.json"
        self.enterContext(patch.object(u.settings, "data_root", return_value=base / "data"))
        self.enterContext(patch.dict(os.environ, BANZI_AUTO_UPDATE="1"))
        self.enterContext(patch.object(u.settings, "BASE", u.bundle(self.home, slot(1))))
        self.enterContext(patch.object(u.settings, "VERSION", slot(1)["version"]))
        self.http = NS(app=NS(update_preference=u.Preference(self.home), update_gate=u.Gate()),
                       units=NS(current=NS(version=slot(1)["version"])))

    def test_thread_failure_leaves_trial_pending(self):
        u.save(self.state, dict(pending=slot(1)))
        with patch.object(threading.Thread, "start", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                u.ready(self.http, self.worker)
        self.assertEqual(u.state(self.home), dict(pending=slot(1)))
        self.assertFalse((self.control / "ready").exists())

    def test_failed_commit_never_starts_polling(self):
        u.save(self.state, dict(pending=slot(1)))
        with patch.object(u, "live_monitor") as live, patch.object(u, "save", side_effect=OSError):
            with self.assertRaises(OSError):
                u.ready(self.http, self.worker)
            self.assertTrue(self.http.app.update_gate.stopping.is_set())
            live.assert_not_called()
        self.assertEqual(u.state(self.home)["pending"], slot(1))

    def test_only_next_process_retires_superseded_host_and_backup(self):
        def activate(update, persist):
            persist()
            self.http.units.current = update

        self.http.units.activate = activate
        self.http.units.prepare = lambda path, version: NS(version=version)
        u.save(self.state, dict(active=slot(1)))
        folders = {}
        for n in range(1, 5):
            folders[n] = [u.private(self.home / (p + slot(n)["id"]))
                          for p in ("release-", "backup-")]
        for n in (2, 3, 4):
            with patch.object(u.source, "latest", return_value=NS(**slot(n))), \
                    patch.object(u, "stage", return_value=slot(n)), \
                    patch.object(u, "packaged", return_value=True):
                u.live_check(self.http, self.home)
        u._retire_deferred(self.home)
        self.assertTrue(all(p.exists() for p in folders[1]))
        self.assertFalse(any(p.exists() for p in folders[2]))
        started = threading.Event()
        with patch.object(u.settings, "BASE", folders[4][0]), \
                patch.object(u.settings, "VERSION", slot(4)["version"]), \
                patch.object(u, "live_monitor", side_effect=lambda *_: started.set()):
            u.ready(self.http, self.worker)
            self.assertTrue(started.wait(5))
        self.assertFalse((self.control / "ready").exists())
        self.assertFalse(any(p.exists() for p in folders[1]))
        self.assertTrue(all(p.exists() for p in folders[3] + folders[4]))
        self.assertEqual(u.state(self.home), dict(active=slot(4), previousUnits=slot(3)))

    def test_earlier_launcher_version_cannot_restage_rolled_back_feed(self):
        (self.control / "ready").touch()
        u.save(self.state, dict(active=slot(3)))
        child = Mock(returncode=0)
        child.poll.side_effect = [None, 0]
        with patch.object(u.source, "latest", return_value=NS(**slot(2))) as latest, \
                patch.object(u, "stage") as stage:
            self.assertEqual(u.wait_worker(child, self.home, self.control, "1.0.1", True, None),
                             (0, None))
        latest.assert_called_once_with("1.0.3")
        stage.assert_not_called()

    def test_stale_request_is_released(self):
        (self.control / "ready").touch()
        folder = u.private(u.bundle(self.home, slot(2)))
        child = Mock(returncode=0)
        child.poll.side_effect = [None, None, None, 0]
        child.wait.side_effect = lambda **kw: u.save(self.state, dict(active=slot(3)))
        with patch.object(u.source, "latest", return_value=NS(**slot(2))), \
                patch.object(u, "stage", return_value=slot(2)), \
                patch.object(u, "room_for_backup", return_value=True):
            self.assertEqual(u.wait_worker(child, self.home, self.control, "1.0.1", True, None),
                             (0, None))
        self.assertFalse((self.control / "request").exists())
        self.assertFalse(folder.exists())
