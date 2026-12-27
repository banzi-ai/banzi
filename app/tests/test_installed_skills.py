"""Migration may inspect a verified legacy hint, but may not import its code."""

from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import installed_skills as registry
import settings


class LegacyHints(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(settings, "desktop", return_value=True))
        self.enterContext(patch.object(registry, "_BASE", self.home))
        self.pin = self.home / "installed_skills.sha256"
        self.index = self.home / ".codex/banzi-local/registry.json"
        self.source = self.home / ".codex/skills/sample/.local-api/shared_read.py"
        self.source.parent.mkdir(parents=True)
        self.index.parent.mkdir(parents=True)
        self.source.write_bytes(b"raise RuntimeError('not executable')")

    def enroll(self, *slugs):
        files = {s: {self.source.name: sha256(self.source.read_bytes()).hexdigest()} for s in slugs}
        data = json.dumps(dict(version=1, files=files, entries={})).encode()
        self.index.write_bytes(data)
        self.pin.write_text(sha256(data).hexdigest(), encoding="ascii")

    def test_only_reads_one_verified_hint(self):
        self.assertIsNone(registry.provider(self.source.name))
        self.enroll("sample")
        self.assertEqual(registry.provider(self.source.name), "sample")
        self.assertEqual(registry.read("sample", self.source.name), self.source.read_bytes())
        for method in ("load", "entry", "files", "invoke", "enabled"):
            self.assertFalse(hasattr(registry, method))
        self.source.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            registry.read("sample", self.source.name)
        self.index.write_bytes(b"{}")
        self.assertIsNone(registry.provider(self.source.name))

    def test_fail_closed_on_invalid_or_ambiguous_provider(self):
        self.enroll("../outside")
        self.assertIsNone(registry.provider(self.source.name))
        self.enroll("a", "b")
        with self.assertRaises(ValueError):
            registry.provider(self.source.name)

    def test_no_hardlink_substitutions(self):
        self.enroll("sample")
        os.link(self.source, self.home / "copy")
        with self.assertRaises(ValueError):
            registry.read("sample", self.source.name)
