"""Offline macOS binding tests with a synthetic store and in-memory Keychain."""

import hashlib
import importlib.util
import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import Mock, patch

import protect
import shared_scope as scope


class MacPaths(unittest.TestCase):
    def test_standalone_paths_and_unicode_identity(self):
        with patch.object(scope, "_MAC", True):
            self.assertTrue(scope._local(PurePosixPath("/fixture/试点/项目/班长")))
            for path in ("relative", "//remote/team", "/fixture/../tmp"):
                self.assertFalse(scope._local(PurePosixPath(path)))
            with self.assertRaises(ValueError):
                scope.Scope(Path.cwd())

            nfc = Path("/fixture/é/项目/班长/member")
            nfd = Path("/fixture/e\u0301/项目/班长/member")
            with patch.object(Path, "resolve", return_value=nfd), patch.object(Path, "samefile") as same:
                same.return_value = False
                self.assertFalse(scope._same_folder(nfd, nfc))
                same.return_value = True
                self.assertTrue(scope._same_folder(nfd, nfc))
                self.assertFalse(scope._same_folder(nfd, nfc.parent / "guest"))

    def test_user_mode_links_and_ancestors(self):
        def check(uid, mode, links=1, **kwargs):
            path = Mock()
            path.lstat.return_value = SimpleNamespace(st_uid=uid, st_mode=mode, st_nlink=links)
            scope._check(path, **kwargs)

        with patch.object(scope, "_MAC", True), patch.object(scope.os, "geteuid", return_value=501, create=True):
            check(0, stat.S_IFDIR | 0o755, folder=True, ancestor=True)
            check(0, stat.S_IFDIR | 0o1777, folder=True, ancestor=True)
            check(501, stat.S_IFDIR | 0o700, folder=True, private=True)
            check(501, stat.S_IFREG | 0o600)
            for uid, mode, links, kwargs in [
                (0, stat.S_IFDIR | 0o700, 1, dict(folder=True)),
                (0, stat.S_IFDIR | 0o777, 1, dict(folder=True, ancestor=True)),
                (501, stat.S_IFDIR | 0o755, 1, dict(folder=True, private=True)),
                (502, stat.S_IFREG | 0o600, 1, {}),
                (501, stat.S_IFREG | 0o620, 1, {}),
                (501, stat.S_IFREG | 0o600, 2, {}),
                (501, stat.S_IFLNK | 0o600, 1, {}),
            ]:
                with self.subTest(uid=uid, mode=mode), self.assertRaises(ValueError):
                    check(uid, mode, links, **kwargs)


@unittest.skipUnless(importlib.util.find_spec("cryptography"), "macOS crypto dependency")
class MacScope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.host = root / "BanziCommunity"
        self.home = root / ".codex"
        self.db = self.host / ".private" / "state.sqlite"
        self.marker = self.db.parent / "keychain.id"
        self.pin = self.db.parent / "local-codex.sha256"
        self.folder = self.host / "项目" / "班长" / "test_member"
        for path in (self.host, self.home, self.db.parent, self.folder):
            path.mkdir(mode=0o700, parents=True)
        self.pin.write_bytes(hashlib.sha256(os.fsencode(os.path.normcase(self.home))).hexdigest().encode())
        self.chain, self.store = Mock(), {}
        self.chain.get_password.side_effect = lambda service, account: self.store.get((service, account))
        self.chain.set_password.side_effect = lambda service, account, value: self.store.update(
            {(service, account): value}
        )
        self.enterContext(patch.object(protect, "_keychain", return_value=self.chain))
        self.enterContext(patch.object(protect, "sys", SimpleNamespace(platform="darwin")))
        self.enterContext(patch.object(scope, "_MAC", True))
        if sys.platform != "darwin":
            # Windows temp directories have drive letters and ACLs. The
            # independent tests above exercise POSIX paths and permissions.
            self.enterContext(patch.object(scope, "_local", side_effect=lambda path: path.is_absolute()))
            self.enterContext(patch.object(scope, "_mac_permissions"))

    def install(self):
        self.codec = protect.UserCodec(self.db.parent)
        self.chain.reset_mock()
        self.tid = str(uuid.uuid4())
        mid = self.folder.name
        self.chat = dict(
            cid="owner:" + mid, uid="owner", member=mid, cwd=str(self.folder), thread=self.tid,
            project="local-" + scope._key(str(self.folder.parent)),
        )
        self.team = dict(members={mid: dict(id=mid, ready=True)}, chats={self.chat["cid"]: self.chat}, revoked=[])
        self.save()
        self.reader = scope.Scope(self.host, standalone=True, home=self.home)

    def save(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v BLOB)")
            db.execute("INSERT OR REPLACE INTO kv VALUES ('team', ?)", (self.codec.protect(json.dumps(self.team).encode()),))

    def test_no_creation_on_empty_directory_or_missing_key(self):
        with self.assertRaises(OSError):
            protect.UserCodec(self.db.parent, create=False)
        self.assertFalse(self.marker.exists())
        self.chain.set_password.assert_not_called()
        self.install()
        self.store.clear()
        before = self.marker.read_bytes()
        with self.assertRaises(PermissionError):
            self.reader(self.tid)
        self.assertEqual(self.marker.read_bytes(), before)
        self.chain.set_password.assert_not_called()

    def test_lookup_requires_owner_and_current_binding(self):
        self.install()
        before = self.db.read_bytes()
        row = self.reader(self.tid)
        self.assertEqual(row["cwd"], str(self.folder))
        self.assertEqual(self.reader.list_bindings(), [row])
        api = scope.Scope(self.host, standalone=True, home=self.home, provider="banzi_api")
        self.assertEqual(api(self.tid), row)
        self.assertEqual(before, self.db.read_bytes())
        for changes in [dict(group=True), dict(uid="visitor"), dict(project="other"), dict(cwd=str(self.home))]:
            with patch.dict(self.chat, changes):
                self.save()
                with self.assertRaises(PermissionError):
                    self.reader(self.tid)
        self.save()
        self.assertEqual(self.reader(self.tid), row)
        self.team["revoked"].append(self.chat["cid"])
        self.save()
        self.assertEqual(self.reader.list_bindings(), [])
        self.chain.set_password.assert_not_called()

    def test_helpers_and_successors_are_never_shared_even_with_a_valid_reservation(self):
        self.install()
        dialog, helper = uuid.uuid4().hex, uuid.uuid4().hex
        other, internal, successor = (str(uuid.uuid4()) for _ in range(3))
        request = "msg:" + scope._key(helper)
        slot = "dialogs:" + scope._key(self.chat["cid"], self.tid)

        def binding(tid):
            return scope._binding(self.chat["member"], tid, self.chat["cwd"], self.chat["project"])

        def put(rows):
            with closing(sqlite3.connect(self.db)) as db, db:
                db.executemany("INSERT OR REPLACE INTO kv VALUES (?, ?)", [
                    (k, self.codec.protect(json.dumps(v).encode())) for k, v in rows.items()
                ])

        ordinary = {"": dict(thread=self.tid), dialog: dict(thread=other)}
        put({
            slot: ordinary,
            "help-" + slot: {helper: dict(thread=internal, request=request, binding=binding(self.tid))},
            "help-dialog-create:" + scope._key(request): dict(dialog=helper, thread=internal),
            "writer-lineage:" + scope._key(binding(internal), helper): [successor],
        })
        before = self.db.read_bytes()
        self.assertEqual({r["thread"] for r in self.reader.list_bindings()}, {self.tid, other})
        for tid in (internal, successor):
            with self.assertRaises(PermissionError):
                self.reader(tid)
        self.assertEqual(self.db.read_bytes(), before)
        # Missing old reservation fields still cannot expose a helper via a
        # duplicate ordinary dialog, including its latest successor.
        put({"help-" + slot: {helper: dict(thread=internal)}})
        for tid in (internal, successor):
            ordinary[dialog] = dict(thread=tid)
            put({slot: ordinary})
            self.assertEqual([r["thread"] for r in self.reader.list_bindings()], [self.tid])
        self.chain.set_password.assert_not_called()

    def test_pins_rechecked_and_never_repaired(self):
        self.install()
        self.assertTrue(self.reader(self.tid))
        for marker in (self.pin, self.marker):
            saved = marker.read_bytes()
            marker.write_bytes(b"x" * len(saved))
            with self.assertRaises(PermissionError):
                self.reader(self.tid)
            marker.unlink()
            with self.assertRaises(PermissionError):
                self.reader(self.tid)
            self.assertFalse(marker.exists())
            marker.write_bytes(saved)
        self.assertTrue(self.reader(self.tid))
        self.chain.set_password.assert_not_called()
