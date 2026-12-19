"""Portable regression tests for both editions. No network, UI, or app state."""
from queue import Empty
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from bridge import _BindWait


class PairWindowTests(TestCase):
    def setUp(self):
        self.now = 0
        clock = patch("bridge.time", SimpleNamespace(
            time=lambda: self.now + 10000, monotonic=lambda: self.now))
        clock.start()
        self.addCleanup(clock.stop)
        self.live = True
        self.wait = _BindWait(lambda: self.live)
        self.now = 3

    def test_scan_in_last_second_followed_by_slow_owner_check(self):
        state = self.wait.event(dict(type="qr", seconds=3600, expiresAt=13600000, image="test"))
        self.assertEqual(state["qrExpiresAt"], 13600000)

        def get(timeout):
            self.now += timeout
            if self.now == 3599:
                state = self.wait.event(dict(type="verifying"))
                self.assertNotIn("qr", state)
                self.assertTrue(state["verifying"])
            if self.now == 3690:
                return "verified"
            raise Empty

        self.assertEqual(self.wait.receive(SimpleNamespace(get=get)), "verified")

    def test_expiration_counts_rendering_time_and_ignores_duplicate_callbacks(self):
        self.wait.event(dict(type="qr", seconds=60, expiresAt=10060000, image="test"))
        self.assertIsNone(self.wait.event(dict(type="qr", seconds=3600, image="new")))
        self.assertEqual(self.wait.end, 70)
        self.assertIn("过期", self.wait.failure(ValueError("QR_EXPIRED")))

    def test_cancellation_exits_long_wait(self):
        self.wait.event(dict(type="qr", seconds=3600, image="test"))

        def get(timeout):
            self.assertLessEqual(timeout, 1)
            self.assertTrue(self.live)
            self.live = False
            raise Empty

        with self.assertRaises(Empty):
            self.wait.receive(SimpleNamespace(get=get))
