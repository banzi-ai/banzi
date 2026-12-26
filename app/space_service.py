"""Service-owned, on-demand recovery for an owner's registered Ego space.

Each workspace has one fixed mailbox. There is no command, path, browser ID,
name or URL in a request. The same binding guard serves startup and guests.
"""

import json
import os
import re
import time

import space_guard as guard
from messages import Collaboration
from space_guard import require

REQUEST = re.compile(r"space-request-([A-Za-z0-9_-]{12,48})\.json")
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


class Inbox:
    def __init__(self, team, stop, gate=None):
        self.team = team
        self.stop = stop
        self.gate = gate
        self.seen = {}
        self.folders = {}
        self.refresh_at = 0

    def _folder(self, chat):
        require(chat["uid"] == "owner")
        folder = self.team.check_path(chat) / ".banzi-help"
        require(folder.is_dir() and folder.resolve(strict=True) == folder)
        return folder

    def _verify(self, cid, path, stamp, scope):
        require(not self.stop.is_set())
        roster = self.team.s.get("team")
        chat = roster["chats"][cid]
        require(Collaboration.enabled(roster, chat) and chat["cid"] == cid)
        require(self._folder(chat) == path.parent and Collaboration.scope(chat) == scope)
        require(_stamp(guard.file_ok(path)) == stamp)
        return chat["member"]

    def _handle(self, cid, path, stamp, tag):
        folder = path.parent
        result = folder / ("space-result-" + tag + ".json")
        request = _read(path)
        require(isinstance(request, dict) and set(request) == {"scope", "id"})
        scope = request["scope"]
        require(request["id"] == tag)
        mid = self._verify(cid, path, stamp, scope)

        def authorize():
            require(self._verify(cid, path, stamp, scope) == mid)
            require(_read(path) == request)

        def reply(status):
            authorize()
            Collaboration.publish(folder, result.name, dict(id=tag, status=status))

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
            name, _ = guard.binding(self.team.s, mid)
        except Exception:
            reply("failed")
            return
        reply("pending")
        try:
            guard.ensure_space(
                self.team.s, mid, authorize=authorize, expected_name=name, stop=self.stop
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

    def scan(self):
        # Cache only where to look for mail. Read identity and permissions
        # afresh at admission, before creation and before returning a receipt.
        if time.monotonic() >= self.refresh_at:
            roster = self.team.s.get("team") or {}
            folders = {}
            for cid, chat in roster.get("chats", {}).items():
                try:
                    if chat.get("uid") == "owner" and Collaboration.enabled(roster, chat):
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
