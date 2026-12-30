"""Offline Windows tests. All state, participants and identifiers are synthetic."""

import ctypes
import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "binding_scope", Path(__file__).resolve().parents[1] / "shared_scope.py"
)
scope = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope)


def protect(data):
    """Match the host's user DPAPI record format without loading any host code."""
    value = json.dumps(data, ensure_ascii=False).encode()
    blob = ctypes.POINTER(scope._Blob)
    encode = ctypes.WinDLL("crypt32.dll", winmode=0x800).CryptProtectData
    encode.argtypes = [blob, wintypes.LPCWSTR, blob, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob]
    encode.restype = wintypes.BOOL
    free = ctypes.WinDLL("kernel32.dll", winmode=0x800).LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    source = scope._Blob(len(value), ctypes.cast(ctypes.c_char_p(value), ctypes.c_void_p))
    output = scope._Blob()
    try:
        if not encode(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
            raise RuntimeError("DPAPI test unavailable")
        return ctypes.string_at(output.data, output.size)
    finally:
        if output.data:
            free(output.data)


def uid():
    return str(uuid.uuid4())


def key(*args):
    return hashlib.sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()


def binding(chat, logical):
    return key(
        "dialogs:" + key(chat["cid"], logical),
        "owner",
        chat["member"],
        chat["project"],
        None,
        chat["cwd"],
        False,
    )


@unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
class ScopeTests(unittest.TestCase):
    standalone = False

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.host = root / ("BanziCommunity" if self.standalone else "host")
        self.home = root / ".codex"
        self.home.mkdir()
        self.scope = scope.Scope(self.host, standalone=self.standalone, home=self.home)
        self.scope.db.parent.mkdir(parents=True)
        if self.standalone:
            self.marker = self.scope.db.parent / "local-codex.sha256"
            self.marker.write_bytes(
                hashlib.sha256(os.fsencode(os.path.normcase(self.home))).hexdigest().encode()
            )
            self.project = "local-" + key(str(self.host / "项目" / "班长"))
        else:
            self.marker = self.host / ".安装标记"
            self.marker.touch()
            self.project = "project-test"
        self.db = sqlite3.connect(self.scope.db)
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE kv(k TEXT PRIMARY KEY, v BLOB)")
        self.state = dict(members={}, chats={}, revoked=[], archived=[], apps={"example": "omit-me"})
        self.base = self.add("deputy")
        self.other = self.add(uuid.uuid4().hex)
        self.tid = self.base["thread"]
        self.slot = "dialogs:" + key(self.base["cid"], self.tid)
        self.ident, self.child = uuid.uuid4().hex, uid()
        self.dialogs = {"": {"thread": self.tid}, self.ident: {"thread": self.child, "title": "omit-me"}}
        self.put(self.slot, self.dialogs)
        self.put("team", self.state)

    def add(self, mid):
        self.state["members"][mid] = dict(id=mid, ready=True)
        folder = self.scope.owners / mid
        folder.mkdir(parents=True)
        chat = dict(
            cid="owner:" + mid, uid="owner", member=mid, cwd=str(folder), thread=uid(), project=self.project
        )
        self.state["chats"][chat["cid"]] = chat
        return chat

    def put(self, slot, data):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (slot, protect(data)))

    def denied(self, *tids):
        for tid in tids:
            with self.assertRaises(PermissionError):
                self.scope(tid)

    def test_live_members_and_filtered_metadata_only(self):
        self.put("msg:" + "1" * 64, {"text": "omit-me"})
        self.put("token:owner", "omit-me")
        trace = []
        connect = sqlite3.connect

        def traced(database, **args):
            self.assertTrue(database.endswith("?mode=ro") and args["uri"])
            db = connect(database, **args)
            db.set_trace_callback(trace.append)
            return db

        before = self.scope.db.read_bytes()
        with patch.object(scope.sqlite3, "connect", traced):
            rows = self.scope.list_bindings()
        self.assertEqual(self.scope.db.read_bytes(), before)
        self.assertTrue(any("query_only=ON" in sql for sql in trace))
        self.assertTrue(all("msg:" not in sql and "token:" not in sql for sql in trace))
        self.assertNotIn("omit-me", str((self.scope._cache, rows)))
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["member"] for r in rows}, set(self.state["members"]))
        expected = dict(
            thread=self.child,
            cwd=self.base["cwd"],
            project=self.project,
            member="deputy",
            kind="dialog",
            forkedFromId=None,
        )
        if self.standalone:
            expected["standalone"] = True
        self.assertEqual(self.scope(self.child), expected)
        self.denied("", None, "../", uid(), self.child.upper())
        added = self.add("legacy-member")
        self.put("team", self.state)
        self.assertEqual(self.scope(added["thread"])["member"], "legacy-member")
        self.state["revoked"].append(self.base["cid"])
        self.put("team", self.state)
        self.denied(self.tid, self.child)
        self.assertEqual(len(self.scope.list_bindings()), 2)

    def test_non_owner_and_retired_denied_independently(self):
        for row, changes in [
            (self.base, dict(uid="visitor")),
            (self.base, dict(group=True)),
            (self.base, dict(cid="other:deputy")),
            (self.base, dict(verifiedProfile="profile")),
            (self.base, dict(project="")),
            (self.base, dict(member=self.other["member"])),
            (self.base, dict(cwd=self.other["cwd"])),
            (self.base, dict(archived=True)),
            (self.state["members"]["deputy"], dict(id="wrong")),
            (self.state["members"]["deputy"], dict(ready=1)),
            (self.state["members"]["deputy"], dict(retired=True)),
        ]:
            with self.subTest(fields=list(changes)), patch.dict(row, changes):
                self.put("team", self.state)
                self.denied(self.tid, self.child)
                self.assertEqual(self.scope(self.other["thread"])["member"], self.other["member"])

    def test_real_child_slot_and_archived_predecessor(self):
        first, old, head = uid(), uid(), uid()
        slot = "writer-lineage:" + key(binding(self.base, self.child), self.ident)
        self.put(slot, [first, head])
        self.put("archived-writers:" + slot, {head: old})
        self.put(
            "continuation-audit:" + key(slot, old, head),
            dict(reason="idle_writer_conflict", parentState="idle", code=-32600, at=1),
        )
        self.denied(self.child, old, first)
        self.assertEqual(self.scope(head)["forkedFromId"], old)
        self.assertEqual(self.scope(self.tid)["forkedFromId"], None)
        fresh = uid()
        self.put(slot, [first, head, fresh])
        self.put(
            "continuation-audit:" + key(slot, head, fresh),
            dict(reason="media_history", parentState="idle", code=None, at=1),
        )
        self.assertIsNone(self.scope(fresh)["forkedFromId"])
        self.denied(head)
        self.put("archived-writers:" + slot, {head: old, old: head})
        self.denied(fresh, self.child)
        self.assertEqual(len(self.scope.list_bindings()), 2)

    def test_ignore_unbound_branches_and_invalid_chains(self):
        fake, actual = uid(), uid()
        self.dialogs[self.ident]["executionThread"] = fake
        self.put(self.slot, self.dialogs)
        self.put("msg:" + "2" * 64, dict(executionThread=fake))
        self.put("writer-lineage:" + key(binding(self.base, self.tid), self.ident), [fake])
        self.denied(fake)
        slot = "writer-lineage:" + key(binding(self.base, self.tid), "")
        self.put(slot, [actual])
        self.assertEqual(self.scope(actual)["forkedFromId"], self.tid)
        self.denied(self.tid)
        for chain in [[actual, self.tid], [actual, actual], "bad", [None]]:
            self.put(slot, chain)
            self.denied(self.tid, actual)
            self.assertEqual(self.scope(self.child)["member"], "deputy")

    def test_help_requires_binding_and_matching_reservation(self):
        ident, tid = uuid.uuid4().hex, uid()
        request = "msg:" + key(ident)
        helper = dict(thread=tid, request=request, binding=binding(self.base, self.tid))
        self.put("help-" + self.slot, {ident: helper})
        reservation = "help-dialog-create:" + key(request)
        self.denied(tid)
        self.put(reservation, dict(dialog=ident, thread=uid()))
        self.denied(tid)
        self.put(reservation, dict(dialog=ident, thread=tid))
        self.assertEqual(self.scope(tid)["kind"], "help")
        child = uid()
        self.put("writer-lineage:" + key(binding(self.base, tid), ident), [child])
        self.assertEqual(self.scope(child)["forkedFromId"], tid)
        self.denied(tid)
        helper["binding"] = binding(self.other, self.other["thread"])
        self.put("help-" + self.slot, {ident: helper})
        self.denied(tid, child)
        self.assertEqual(len(self.scope.list_bindings()), 3)

    def test_duplicates_and_damaged_member_do_not_grant_writes(self):
        self.dialogs[uuid.uuid4().hex] = {"thread": self.child}
        self.put(self.slot, self.dialogs)
        self.denied(self.child)
        self.put(self.slot, {"": {"thread": self.tid}, self.ident: {"thread": self.child}})
        self.assertTrue(self.scope(self.child))
        self.state["archived"].append({"thread": self.tid})
        self.put("team", self.state)
        self.denied(self.tid, self.child)
        with self.db:
            self.db.execute("UPDATE kv SET v=? WHERE k=?", (b"invalid", self.slot))
        self.assertEqual([row["thread"] for row in self.scope.list_bindings()], [self.other["thread"]])
        with self.db:
            self.db.execute("UPDATE kv SET v=? WHERE k='team'", (b"invalid",))
        self.denied(self.other["thread"])

    def test_workspace_and_marker_rechecked_without_creating_anything(self):
        self.assertTrue(self.scope(self.tid))
        folder = Path(self.base["cwd"])
        folder.rmdir()
        self.denied(self.tid)
        self.assertFalse(folder.exists())
        self.assertTrue(self.scope(self.other["thread"]))
        marker = self.marker
        lstat = Path.lstat

        def linked(path):
            if path == marker:
                return SimpleNamespace(st_mode=lstat(path).st_mode, st_nlink=2, st_file_attributes=0)
            return lstat(path)

        with patch.object(Path, "lstat", linked):
            self.denied(self.other["thread"])
        marker.unlink()
        self.denied(self.other["thread"])
        self.assertFalse((self.host / "protect.py").exists())


class CommunityScopeTests(ScopeTests):
    standalone = True

    def test_api_history_exactly_pinned_new_and_existing(self):
        before = self.scope.db.read_bytes()
        dedicated = self.host / ".codex-community"
        dedicated.mkdir()
        old = scope.Scope(self.host, standalone=True, home=dedicated, provider="banzi_api")
        new = scope.Scope(self.host, standalone=True, home=self.home, provider="banzi_api")
        self.assertEqual(new(self.tid), self.scope(self.tid))
        with self.assertRaises(PermissionError):
            old(self.child)
        self.marker.write_bytes(hashlib.sha256(os.fsencode(os.path.normcase(dedicated))).hexdigest().encode())
        self.assertEqual(old(self.tid)["member"], "deputy")
        with self.assertRaises(PermissionError):
            new(self.tid)
        for other in (self.host, self.host / ".private", dedicated / "sessions", self.host / "another"):
            with self.assertRaises(ValueError):
                scope.Scope(self.host, standalone=True, home=other, provider="banzi_api")
        with self.assertRaises(ValueError):
            scope.Scope(self.host, standalone=True, home=self.home, provider="external")
        with self.assertRaises(ValueError):
            scope.Scope(self.host, provider="banzi_api")
        lstat = Path.lstat

        def linked(path):
            if path == dedicated:
                return SimpleNamespace(st_file_attributes=scope.stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return lstat(path)

        with patch.object(Path, "lstat", linked), self.assertRaises(PermissionError):
            old(self.tid)
        self.marker.unlink()
        with self.assertRaises(PermissionError):
            old(self.tid)
        self.assertEqual(before, self.scope.db.read_bytes())

    def test_local_marker_and_identity_are_bound_to_original_home(self):
        before = self.scope.db.read_bytes()
        self.assertEqual(self.scope(self.tid)["member"], "deputy")
        self.assertEqual(self.scope.db, self.host / ".private" / "state.sqlite")
        self.assertFalse((self.host / ".安装标记").exists())
        with self.assertRaises(ValueError):
            scope.Scope(self.host, standalone=True)
        with self.assertRaises(ValueError):
            scope.Scope(self.host, standalone=True, home=self.host / ".codex-community")
        other = self.home.with_name("independent")
        other.mkdir()
        with self.assertRaises(PermissionError):
            scope.Scope(self.host, standalone=True, home=other).list_bindings()
        self.marker.write_bytes(b"f" * 64)
        self.denied(self.tid)
        self.marker.unlink()
        self.denied(self.child)
        self.assertFalse(self.marker.exists())
        self.assertEqual(before, self.scope.db.read_bytes())

    def test_group_hash_must_match_even_for_a_valid_thread_and_cwd(self):
        for bad in ("legacy-project", "local-" + key(str(self.home)), uid()):
            with self.subTest(project=bad), patch.dict(self.base, project=bad):
                self.put("team", self.state)
                self.denied(self.tid, self.child)
                self.assertTrue(self.scope(self.other["thread"])["standalone"])

    def test_original_team_without_optional_fields_or_dialog_map(self):
        del self.state["archived"]
        with self.db:
            self.db.execute("DELETE FROM kv WHERE k=?", (self.slot,))
        self.put("team", self.state)
        before = self.scope.db.read_bytes()
        self.assertEqual(self.scope(self.tid)["project"], self.project)
        self.denied(self.child)
        self.assertEqual(self.scope.db.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
