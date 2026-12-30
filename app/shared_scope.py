"""Read current Banzi owner bindings without importing the running team.

The gateway must also verify the native thread's ID, cwd, project, origin and
write eligibility. A binding alone never proves the state of a Codex thread.
"""

import ctypes
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import threading
import unicodedata
from collections import Counter
from contextlib import closing
from ctypes import wintypes
from pathlib import Path


_MAC = sys.platform == "darwin"
_THREAD = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_DIALOG = re.compile(r"[0-9a-f]{32}")
_REQUEST = re.compile(r"msg:[0-9a-f]{64}")
_MEMBER = re.compile(r"[A-Za-z0-9_-]{1,128}")
_FRESH = {"context_window_exceeded", "http_413", "media_history", "summary_requested"}
_FORK = {"idle_writer_conflict", "idle_queue_withdrawn", "steer_declined", "queue_withdrawn"}


def _key(*args):
    return hashlib.sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _require(condition):
    if not condition:
        raise ValueError("Invalid Banzi binding")


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


class _Reader:
    """Use the same user DPAPI format as protect.py. Never prompt or write."""

    def __init__(self):
        self.decode = ctypes.WinDLL("crypt32.dll", winmode=0x800).CryptUnprotectData
        blob = ctypes.POINTER(_Blob)
        self.decode.argtypes = [
            blob,
            ctypes.POINTER(wintypes.LPWSTR),
            blob,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            blob,
        ]
        self.decode.restype = wintypes.BOOL
        self.free = ctypes.WinDLL("kernel32.dll", winmode=0x800).LocalFree
        self.free.argtypes = [ctypes.c_void_p]
        self.free.restype = ctypes.c_void_p

    def __call__(self, value):
        source = _Blob(len(value), ctypes.cast(ctypes.c_char_p(value), ctypes.c_void_p))
        output = _Blob()
        try:
            _require(self.decode(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)))
            return json.loads(ctypes.string_at(output.data, output.size))
        finally:
            if output.data:
                ctypes.memset(output.data, 0, output.size)
                self.free(output.data)


def _local(path):
    return path.is_absolute() and ".." not in path.parts and (
        path.anchor == "/" if _MAC else len(path.drive) == 2
    )


def _mac_permissions(info, *, ancestor=False, private=False):
    uid = os.geteuid()
    _require(uid > 0 and (info.st_uid == uid or (ancestor and info.st_uid == 0)))
    if private:
        _require(not info.st_mode & 0o077)
    # System ancestors may include a root-owned sticky temp directory.
    if info.st_mode & 0o022:
        _require(ancestor and info.st_uid == 0 and info.st_mode & stat.S_ISVTX)


def _check(path, *, folder=False, optional=False, ancestor=False, private=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return
        raise
    if _MAC:
        _mac_permissions(info, ancestor=ancestor, private=private)
    else:
        _require(not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    _require(stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def _same_folder(cwd, folder):
    if cwd == folder:
        return True
    # APFS may return different Unicode compositions of a directory name.
    # Never treat normalization alone as proof of directory identity.
    if not _MAC or unicodedata.normalize("NFC", str(cwd)) != unicodedata.normalize("NFC", str(folder)):
        return False
    try:
        return cwd.resolve(strict=True) == cwd and cwd.samefile(folder)
    except (OSError, RuntimeError, ValueError):
        return False


def _owners(team):
    # 'team' is one protected record. Only retain projected routing metadata.
    members, chats, revoked = team["members"], team["chats"], team["revoked"]
    archived = team.get("archived", [])
    _require(
        isinstance(members, dict)
        and isinstance(chats, dict)
        and isinstance(revoked, list)
        and all(isinstance(x, str) for x in revoked)
        and isinstance(archived, list)
    )
    roots, live = [], []
    for chat in [*chats.values(), *archived]:
        if isinstance(chat, dict) and _matches(_THREAD, chat.get("thread")):
            roots.append(chat["thread"])
    for mid, member in members.items():
        if (
            not _matches(_MEMBER, mid)
            or not isinstance(member, dict)
            or member.get("id") != mid
            or member.get("ready") is not True
            or member.get("retired")
        ):
            continue
        cid = "owner:" + mid
        chat = chats.get(cid)
        if (
            cid in revoked
            or not isinstance(chat, dict)
            or chat.get("cid") != cid
            or chat.get("uid") != "owner"
            or chat.get("member") != mid
            or chat.get("group")
            or chat.get("verifiedProfile") is not None
            or chat.get("dialog")
            or chat.get("continuedFrom")
            or chat.get("archived")
            or not _matches(_THREAD, chat.get("thread"))
            or not isinstance(chat.get("cwd"), str)
            or not isinstance(chat.get("project"), str)
            or not chat["project"].strip()
        ):
            continue
        live.append((mid, chat["thread"], chat["cwd"], chat["project"]))
    return roots, live


def _dialogs(data):
    _require(isinstance(data, dict))
    return {
        ident: entry.get("thread")
        for ident, entry in data.items()
        if isinstance(entry, dict)
        and (ident == "" or _matches(_DIALOG, ident))
        and _matches(_THREAD, entry.get("thread"))
    }


def _help(data):
    _require(isinstance(data, dict))
    if _MAC:
        # Retain only the IDs to exclude. An older or incomplete reservation
        # must never make a helper or its successors eligible for sharing.
        return {ident: (tid, None, None) for ident, tid in _dialogs(data).items() if ident}
    return {
        ident: (entry["thread"], entry["request"], entry["binding"])
        for ident, entry in data.items()
        if isinstance(entry, dict)
        and _matches(_DIALOG, ident)
        and _matches(_THREAD, entry.get("thread"))
        and _matches(_REQUEST, entry.get("request"))
        and _matches(re.compile("[0-9a-f]{64}"), entry.get("binding"))
    }


def _binding(mid, tid, cwd, project):
    # dialogs._binding uses the *logical* thread for each writer-lineage.
    return _key("dialogs:" + _key("owner:" + mid, tid), "owner", mid, project, None, cwd, False)


def _head(get, binding, ident, tid):
    slot = "writer-lineage:" + _key(binding, ident)
    chain = get(slot, [])
    _require(isinstance(chain, list) and all(_matches(_THREAD, x) for x in chain))
    archived = get("archived-writers:" + slot, {})
    _require(isinstance(archived, dict))
    reverse, seen = [], {tid}
    for child in reversed(chain):
        while True:
            _require(_matches(_THREAD, child) and child not in seen)
            seen.add(child)
            reverse.append(child)
            if child not in archived:
                break
            child = archived[child]
    _require(len(reverse) == len(chain) + len(archived))
    if not chain:
        return tid, None, reverse
    head = reverse[0]
    parent = reverse[1] if len(reverse) > 1 else tid
    audit = get("continuation-audit:" + _key(slot, parent, head), {})
    # Older installations did not write audits. A fork may only point at
    # the immediate predecessor. Fresh continuations must have no fork.
    _require(isinstance(audit, dict))
    reason = audit.get("reason")
    _require(not audit or reason in _FORK or reason in _FRESH)
    return head, None if reason in _FRESH else parent, reverse


_BAD_ROW = (ValueError, TypeError, KeyError, RecursionError, OSError)


class Scope:
    """One read-only snapshot per lookup, including changes since the last call."""

    def __init__(self, host, *, standalone=False, home=None, provider="openai"):
        self.host = Path(host)
        _require(_local(self.host))
        _require(type(standalone) is bool and (standalone or not _MAC))
        _require(provider == "openai" or (standalone and provider == "banzi_api"))
        self.provider = provider
        self.standalone = standalone
        self.home = Path(home) if home is not None else None
        if standalone:
            _require(
                self.home
                and _local(self.home)
                and (
                    not self.home.is_relative_to(self.host)
                    or (provider == "banzi_api" and self.home == self.host / ".codex-community")
                )
            )
        self.workspace = self.host if standalone else self.host / "工作区"
        self.owners = self.workspace / "项目" / "班长"
        self.db = self.workspace / ".private" / "state.sqlite"
        self._decode = None if _MAC else _Reader()
        self._key_id = None
        self._cache = {}
        self._lock = threading.Lock()

    def _check_host(self):
        for directory in reversed(self.workspace.parents):
            _check(directory, folder=True, ancestor=True)
        for directory in (self.workspace, self.db.parent):
            _check(directory, folder=True, private=True)
        for directory in (self.owners.parent, self.owners):
            _check(directory, folder=True)
        if self.standalone:
            # Recheck the original history location on every request. The only
            # allowed in-store location is a legacy API team's own directory.
            marker = self.db.parent / "local-codex.sha256"
            _check(marker)
            if _MAC:
                for directory in reversed(self.home.parents):
                    _check(directory, folder=True, ancestor=True)
            _check(self.home, folder=True)
            home = self.home.resolve(strict=True)
            _require(home == self.home and home.is_dir() and marker.stat().st_size == 64)
            pin = hashlib.sha256(os.fsencode(os.path.normcase(home))).hexdigest().encode()
            _require(marker.read_bytes() == pin)
        else:
            _check(self.host / ".安装标记")
        _check(self.db)
        for suffix in ("-wal", "-shm", "-journal"):
            _check(self.db.with_name(self.db.name + suffix), optional=True)
        if _MAC:
            from protect import UserCodec

            marker = self.db.parent / "keychain.id"
            _check(marker)
            _require(marker.stat().st_size == 32)
            ident = marker.read_bytes()
            if self._decode is None:
                codec = UserCodec(self.db.parent, create=False)
                _require(ident == marker.read_bytes())
                self._decode = lambda value: json.loads(codec.unprotect(value))
                self._key_id = ident
            _require(ident == self._key_id)

    def _snapshot(self, db, wanted):
        # Each metadata key is selected by equality. Never enumerate keys or
        # fetch jobs, messages, turn receipts, profile or credential records.
        cache = {}

        def get(key, default=None, project=None):
            row = db.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
            if row is None:
                return default
            value = row[0]
            _require(type(value) is bytes and value)
            if project is None:
                return self._decode(value)
            digest = hashlib.sha256(value).digest()
            old = self._cache.get(key)
            result = old[1] if old and old[0] == digest else project(self._decode(value))
            cache[key] = (digest, result)
            return result

        roots, owners = get("team", project=_owners)
        counts = Counter(roots)
        candidates = []
        for mid, base, cwd, project in owners:
            folder = self.owners / mid
            if folder.is_reserved() or not _same_folder(Path(cwd), folder):
                continue
            parent = Path(cwd).parent if _MAC else self.owners
            if self.standalone and project != "local-" + _key(str(parent)):
                continue
            slot = "dialogs:" + _key("owner:" + mid, base)
            try:
                ordinary = get(slot, {"": base}, _dialogs)
                _require(ordinary.get("") == base)
                helpers = get("help-" + slot, {}, _help)
            except _BAD_ROW:
                continue
            counts.update(tid for ident, tid in ordinary.items() if ident)
            counts.update(entry[0] for entry in helpers.values())
            for ident in ordinary.keys() | helpers.keys():
                try:
                    if ident in helpers:
                        logical, request, proof = helpers[ident]
                        if not _MAC:
                            _require(ident not in ordinary and proof == _binding(mid, base, cwd, project))
                            reservation = get("help-dialog-create:" + _key(request))
                            _require(reservation == dict(dialog=ident, thread=logical))
                        kind = "help"
                    else:
                        logical, kind = ordinary[ident], "dialog"
                    tid, parent, lineage = _head(get, _binding(mid, logical, cwd, project), ident, logical)
                    counts.update(lineage)
                    # Mac exposes only user-facing owner dialogs. Reserve each
                    # helper ID and its successors against duplicate bindings.
                    if _MAC and kind == "help":
                        continue
                    if wanted is None or tid == wanted:
                        row = dict(
                            thread=tid, cwd=cwd, project=project, member=mid, forkedFromId=parent, kind=kind
                        )
                        if self.standalone:
                            row["standalone"] = True
                        candidates.append((folder, [base, logical, *lineage], row))
                except _BAD_ROW:
                    continue
        self._cache = cache
        result = []
        for folder, lineage, row in candidates:
            if any(counts[x] != 1 for x in lineage):
                continue
            try:
                _check(folder, folder=True)
                if folder.resolve(strict=True) == folder:
                    result.append(row)
            except _BAD_ROW:
                continue
        return result

    def _list(self, wanted):
        try:
            with self._lock:
                self._check_host()
                with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                    db.execute("PRAGMA query_only=ON")
                    db.execute("PRAGMA trusted_schema=OFF")
                    db.execute("BEGIN")
                    _require(
                        db.execute("SELECT type FROM sqlite_master WHERE name='kv'").fetchone() == ("table",)
                    )
                    return self._snapshot(db, wanted)
        except (*_BAD_ROW, sqlite3.Error, RuntimeError):
            raise PermissionError("Banzi bindings unavailable") from None

    def list_bindings(self):
        return sorted(self._list(None), key=lambda row: (row["member"], row["thread"]))

    def __call__(self, tid):
        if _matches(_THREAD, tid):
            rows = self._list(tid)
            if len(rows) == 1:
                return rows[0]
        raise PermissionError("No unique current owner binding")
