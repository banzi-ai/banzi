"""Service-owned, on-demand recovery for a conversation's own Ego space.

Each workspace has one fixed mailbox. There is no command, path, browser ID,
name or URL in a request. The same binding guard serves startup and guests.
"""

import json
import logging
import os
import re
import time

import space_guard as guard
from messages import Collaboration
from space_guard import require
from team import connector_context, connector_member, group_origin, key, recipient_id, request_slot

REQUEST = re.compile(r"space-request-([A-Za-z0-9_-]{12,48})\.json")
TEMPORARY = re.compile(r"help:([0-9a-f]{64}):([0-9a-f]{64})")
MAX_AGE = 120
MAX_IO_ATTEMPTS = 4


def _stamp(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


def _read(path):
    with guard.file_ok(path).open("rb") as stream:
        data = stream.read(1025)
    require(len(data) <= 1024)
    return json.loads(data.decode("utf-8-sig"))


def _binding(store, roster, chat):
    """Verify the fixed workspace and its current Feishu binding, not a speaker."""
    cid, uid = chat["cid"], chat["uid"]
    profile = store.get("isolate:" + cid)
    require(profile and profile.get("name") == chat["verifiedProfile"]
            and profile.get("cwd") == chat["cwd"] and uid not in roster.get("owners", ()))
    origin = connector_member(roster, chat, read_only=True)
    source = roster["chats"][uid + ":" + origin]
    version = roster["apps"][origin]["version"]
    recipient = recipient_id(roster, source)
    require(version and recipient and Collaboration.enabled(roster, source))
    return source, guard.digest([Collaboration.scope(chat), Collaboration.scope(source),
                                 chat["cwd"], origin, version, recipient,
                                 roster["apps"][chat["member"]]["version"]])


def restore_registered(store, live, stop):
    """A known space may be restored after restart, never a mere chat listing."""
    # The desktop restart worker supplies a Path, the isolated guard a string.
    live = live[0], live[1], str(live[2]), live[3]
    registered = store.get("team")
    for cid, chat in registered.get("chats", {}).items():
        if stop.is_set():
            return
        try:
            mid, uid = chat["member"], chat["uid"]
            if uid == "owner" or not (proof := store.get(guard.chat_slot(mid, uid))):
                continue
            name = guard.conversation_space(registered["members"][mid], uid)

            def authorize():
                roster = store.get("team")
                current = roster["chats"][cid]
                require(current["cid"] == cid == uid + ":" + mid and Collaboration.enabled(roster, current))
                cwd = guard.root() / "项目" / uid / mid
                require(str(cwd) == current["cwd"] and cwd.resolve(strict=True) == cwd and cwd.is_dir())
                _, binding = _binding(store, roster, current)
                require(proof == store.get(guard.chat_slot(mid, uid))
                        == guard.digest([live[0], name, binding]))

            guard.ensure_space(store, mid, uid=uid, expected_name=name, expected_live=live,
                               authorize=authorize, stop=stop)
        except Exception:
            # A revoked/changed chat or ambiguous receipt must not block any
            # other chat. The next actual request still gets a fresh check.
            continue


class Inbox:
    def __init__(self, team, stop, gate=None):
        self.team = team
        self.stop = stop
        self.gate = gate
        self.seen = {}
        self.folders = {}
        self.cleanup_deferred = {}
        self.refresh_at = 0

    def _folder(self, chat):
        folder = self.team.check_path(chat) / ".banzi-help"
        require(folder.is_dir() and folder.resolve(strict=True) == folder)
        return folder

    def _verify(self, cid, path, stamp, scope):
        require(not self.stop.is_set())
        roster = self.team.s.get("team")
        chat = roster["chats"][cid]
        require(Collaboration.enabled(roster, chat) and chat["cid"] == cid)
        require(self._folder(chat) == path.parent)
        temporary = TEMPORARY.fullmatch(scope)
        if temporary:
            help_id = "msg:" + temporary[1]
            child = self.team.s.get(help_id)
            require(child and child.get("id") == help_id and child.get("cid") == cid
                    and child.get("status") in Collaboration.ACTIVE and child.get("client")
                    and Collaboration.space_scope(child) == scope
                    and Collaboration.valid_request(self.team, roster, child))
        else:
            require(Collaboration.scope(chat) == scope)
        require(_stamp(guard.file_ok(path)) == stamp)
        uid, mid = chat["uid"], chat["member"]
        if uid == "owner":
            return mid, uid, None, None

        # The mailbox is shared by turns in this conversation. Check the
        # current binding on each pass, never a sender supplied in a file.
        store = self.team.s
        source, binding = _binding(store, roster, chat)
        identity = [binding]
        if source.get("group") or source != chat:
            # Validate the running mention (or its verified collaboration).
            # Old mail may not attach itself to a later speaker's request.
            rid = store.get(request_slot(source))
            if temporary and source != chat:
                ref = child["help"]
                require(rid and ref.get("sourceTurn") == rid and ref["source"] == source["cid"]
                        and ref.get("targetVersion") == roster["apps"][mid]["version"]
                        and (store.get("group-assist:" + cid) or {}).get(help_id) == rid)
            # A direct Codex turn in this room has no running Feishu sender.
            # It can recover only the room itself, never a helper's space.
            if source == chat and rid is None:
                return mid, uid, binding, None
            job = store.get(rid) if rid else None
            require(job and 0 < job.get("requestStartNs", 0) <= stamp[0])
            if source == chat and job.get("status") in ("飞书已接受", "完成", "明确失败", "回执不明"):
                origin = job.get("origin")
                require(job.get("id") == rid and job.get("cid") == cid and job.get("via") == "飞书"
                        and job.get("thread") == chat["thread"] and group_origin(roster, chat, origin)
                        and job.get("request") == origin["message"]
                        and rid == "msg:" + key(cid, "飞书", origin["message"]))
                context = None
            else:
                context = connector_context(store, roster, chat, read_only=True)
            require(store.get(request_slot(source)) == rid)
            identity.extend([rid, context])
        return mid, uid, binding, guard.digest(identity)

    def _handle(self, cid, path, stamp, tag):
        folder = path.parent
        result = folder / ("space-result-" + tag + ".json")
        request = _read(path)
        require(isinstance(request, dict) and set(request) == {"scope", "id"})
        scope = request["scope"]
        require(request["id"] == tag)
        identity = self._verify(cid, path, stamp, scope)
        mid, uid, binding, _ = identity
        match = TEMPORARY.fullmatch(scope)
        temporary = ("msg:" + match[1], match[2]) if match else None

        def authorize():
            require(self._verify(cid, path, stamp, scope) == identity)
            require(_read(path) == request)

        def reply(status):
            authorize()
            data = dict(id=tag, status=status)
            if temporary and status == "ready":
                data["name"] = guard.help_name(temporary[1])
            Collaboration.publish(folder, result.name, data)

        # Retain an opaque admission marker across restarts. An interrupted
        # request must not be run again, even if its visible receipt is lost.
        private = self.team.root / ".private"
        require(private.resolve(strict=True) == private)
        marker = private / ("space-request-" + guard.digest([scope, tag]))
        if marker.exists():
            try:
                previous = _read(result)
            except FileNotFoundError:
                pass
            else:
                if previous.get("id") == tag and previous.get("status") in (
                    "ready", "failed", "uncertain"
                ):
                    return
            reply("uncertain")
            return
        if not 0 <= time.time() - stamp[0] / 1e9 <= MAX_AGE:
            reply("failed")
            return
        authorize()
        guard.record(marker, "1")
        try:
            name = (guard.help_name(temporary[1]) if temporary else
                    guard.conversation_space(self.team.s.get("team")["members"][mid], uid))
        except Exception:
            reply("failed")
            return
        reply("pending")
        try:
            guard.ensure_space(
                self.team.s, mid, uid=uid, authorize=authorize, expected_name=name, stop=self.stop,
                **(dict(temporary=temporary) if temporary else dict(chat_binding=binding)),
            )
        except Exception:
            pending = private / ("ego-pending-" + guard.digest([mid, name]))
            restart = self.team.s.get("desktop:ego-restart:pending:v1")
            reply("uncertain" if pending.exists() or restart == guard.digest(name) else "failed")
            return
        reply("ready")

    def _accept(self, cid, path):
        match = REQUEST.fullmatch(path.name)
        if not match:
            return
        stamp = _stamp(path)
        previous, remaining = self.seen.get(path, (None, 0))
        if previous != stamp:
            remaining = MAX_IO_ATTEMPTS
        if not remaining:
            return
        if self.gate is not None and not self.gate.enter():
            return
        try:
            self.seen[path] = stamp, 0
            self._handle(cid, path, stamp, match[1])
        except OSError:
            # Retry a briefly locked file on later scans, never in a tight
            # loop. Once admitted, the marker permits receipt checks only.
            self.seen[path] = stamp, remaining - 1
        finally:
            if self.gate is not None:
                self.gate.leave()

    def _finished(self, token, receipt):
        rid = receipt["job"]
        job = self.team.s.get(rid)
        return bool(job and job.get("status") in ("完成", "明确失败")
                    and job.get("id") == rid and rid.startswith("msg:")
                    and Collaboration.space_scope(job) == "help:" + rid[4:] + ":" + token
                    and Collaboration.valid_request(self.team, self.team.s.get("team"), job))

    def _cleanup(self):
        # Only this service's creation receipts can trigger a close. A helper
        # waiting on nested work or a follow-up still owns its original space.
        for token, receipt in (self.team.s.get(guard.HELP_ACTIVE) or {}).items():
            if self.stop.is_set():
                return
            if self.cleanup_deferred.get(token, 0) > time.monotonic():
                continue
            try:
                if not self._finished(token, receipt):
                    continue
                if self.gate is not None and not self.gate.enter():
                    return
                try:
                    state = guard.close_help(self.team.s, token, receipt,
                                             lambda: self._finished(token, receipt), self.stop)
                    self.cleanup_deferred.pop(token, None)
                    if state not in ("closed", "absent"):
                        logging.warning("Ego help space retained (%s)", state)
                finally:
                    if self.gate is not None:
                        self.gate.leave()
            except Exception:
                self.cleanup_deferred[token] = time.monotonic() + 300
                logging.warning("Ego help space cleanup unverified")

    def scan(self):
        # Cache only where to look for mail. Read identity and permissions
        # afresh at admission, before creation and before returning a receipt.
        if time.monotonic() >= self.refresh_at:
            roster = self.team.s.get("team") or {}
            folders = {}
            for cid, chat in roster.get("chats", {}).items():
                try:
                    if Collaboration.enabled(roster, chat):
                        folders[cid] = self._folder(chat)
                except Exception:
                    continue
            self.folders = folders
            self.refresh_at = time.monotonic() + 10
        for cid, folder in self.folders.items():
            try:
                require(folder.resolve(strict=True) == folder)
                for path in folder.glob("space-request-*.json"):
                    if self.stop.is_set():
                        return
                    try:
                        self._accept(cid, path)
                    except Exception:
                        # Ignore invalid mail without starving other dialogs.
                        continue
            except (OSError, RuntimeError):
                continue
        self._cleanup()


def serve(team, stop, gate=None):
    if (
        getattr(team, "mockapi", True) or getattr(team, "demo", False)
        or os.environ.get("BANZI_TEST_CODEX_OFFLINE") or team.root != guard.root()
    ):
        return
    inbox = Inbox(team, stop, gate)
    while not stop.is_set():
        try:
            inbox.scan()
        except Exception:
            # A temporarily unavailable store is not a browser request.
            pass
        stop.wait(1)
