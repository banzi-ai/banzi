"""Link standalone owner chats to the local Codex sidebar via app-server.

The Banzi project key and the original thread never change. The server owns
project and section metadata. Never edit desktop preferences or resume a chat.
"""

from contextlib import closing
import logging
from pathlib import Path
import re
import threading

import dialogs
from native import Busy, Rejected, key
import provider_config
import settings

LOG = logging.getLogger(__name__)
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
SECTION = "local-sidebar:section"


def enabled(team):
    if (
        settings.desktop()
        or getattr(team, "mockapi", None)
        or getattr(team, "demo", False)
    ):
        return False
    try:
        return bool(
            getattr(team, "root", None)
            and provider_config.local_home(team.root / ".codex-community")
        )
    except (OSError, RuntimeError):
        return False


def _slot(chat):
    return "local-sidebar:chat:" + key(chat["cid"], chat["thread"], chat["cwd"])


def _list(api, method):
    try:
        return list(api.rows(method))
    except Busy:
        raise
    except Rejected:
        # Not all installed Codex versions implement both collections.
        return None


def _project(api, root):
    """Reuse only the unique Banzi root. Never change a user's project."""

    def existing(rows):
        found = [p for p in rows if any(Path(r["path"]) == root for r in p["roots"])]
        if not found:
            return None
        if len(found) != 1 or len(found[0]["roots"]) != 1:
            raise Rejected()
        return found[0]["id"]

    rows = _list(api, "project/list")
    if rows is None:
        return None
    project = existing(rows)
    if project:
        return project
    result = api.call(
        "project/create",
        name=settings.tr("班长", "Owner"),
        roots=[dict(path=str(root))],
        idempotencyKey="banzi-owner-" + key(str(root))[:32],
    )
    project = result["project"]["id"]
    if not project or existing(api.rows("project/list")) != project:
        raise Rejected()
    return project


def _section(api, store):
    """Section creation lacks an idempotency key. Reconcile lost receipts by list."""
    saved = store.get(SECTION, {})
    name = saved.get("name") or settings.tr("班子", "Banzi")

    def find(rows):
        matches = [
            row["id"]
            for row in rows
            if (row["id"] == saved["id"] if saved.get("id") else row["name"] == name)
        ]
        if len(matches) > 1 or (saved.get("id") and not matches):
            raise Rejected()
        return matches[0] if matches else None

    rows = _list(api, "threadSection/list")
    if rows is None:
        return None
    section = find(rows)
    if not section:
        if saved:
            raise Rejected()
        store.put(SECTION, dict(name=name))
        section = api.call("threadSection/create", name=name)["section"]["id"]
        if not section or find(api.rows("threadSection/list")) != section:
            raise Rejected()
    if not saved.get("id"):
        store.put(SECTION, dict(name=name, id=section))
    return section


class LocalSidebar:
    def __init__(self, team):
        self.team = team
        self.wake = threading.Event()
        self.verified = set()

    def link(self, chat):
        # No RPC in the web menu. Only show IDs read back for this exact binding.
        if chat.get("uid") == "owner" and _slot(chat) in self.verified:
            return chat["thread"]

    def _current(self, chat):
        team = self.team
        t = team.get()
        base = t["chats"].get(chat["cid"])
        member = t["members"].get(chat["member"], {})
        return (
            chat["uid"] == "owner"
            and chat["cid"] not in t["revoked"]
            and member.get("ready")
            and not member.get("retired")
            and dialogs.matches(team, base, chat)
            and chat["thread"] not in team.api.writers
        )

    def _read(self, api, chat, stop):
        if stop.is_set() or not self._current(chat):
            raise Busy()
        self.team.check_path(chat)
        row = api.read(chat, False)
        if (
            row["id"] != chat["thread"]
            or Path(row["cwd"]) != Path(chat["cwd"])
            or row.get("ephemeral")
            or row.get("originator") != "banzi_community"
            or "archived_sessions" in Path(row.get("path") or "").parts
        ):
            raise Rejected()
        if stop.is_set() or not self._current(chat):
            raise Busy()
        self.verified.add(_slot(chat))
        if row["status"]["type"] not in ("idle", "notLoaded"):
            raise Busy()
        return row

    def reconcile(self, stop):
        team = self.team
        if not enabled(team):
            return False
        t = team.get()
        chats = [
            c
            for cid, base in t["chats"].items()
            if base.get("uid") == "owner"
            and base.get("cid") == cid
            and base.get("thread")
            and cid not in t["revoked"]
            and t["members"][base["member"]].get("ready")
            and not t["members"][base["member"]].get("retired")
            for c in dialogs.all_chats(team, base)
            if UUID.fullmatch(c.get("thread") or "")
        ]
        retry = False
        target = None
        if not chats:
            return False
        # One short-lived metadata connection per batch. It owns no live turn.
        with closing(team.api._connect()) as api:
            for chat in chats:
                if stop.is_set():
                    break
                slot = _slot(chat)
                done = team.s.get(slot)
                if done == "done" and slot in self.verified:
                    continue
                try:
                    row = self._read(api, chat, stop)
                    # Leave pinned, manually grouped or subsequently moved chats alone.
                    if done == "done":
                        continue
                    if row.get("section") or (
                        row.get("projectId") and row["projectId"] != done
                    ):
                        team.s.put(slot, "done")
                        continue
                    if target is None:
                        project = (
                            _project(api, Path(chat["cwd"]).parent)
                            if "projectId" in row
                            else None
                        )
                        if stop.is_set() or not self._current(chat):
                            raise Busy()
                        section = _section(api, team.s) if "section" in row else None
                        target = project, section
                    project, section = target
                    if not (project or section):
                        continue
                    row = self._read(api, chat, stop)
                    if row.get("section") or row.get("projectId") not in (
                        None,
                        project,
                    ):
                        continue
                    if project and not row.get("projectId"):
                        # Only this pending assignment may be completed after a crash.
                        team.s.put(slot, project)
                        api.call(
                            "thread/metadata/update",
                            threadId=chat["thread"],
                            projectId=project,
                        )
                        row = self._read(api, chat, stop)
                        if row.get("projectId") != project:
                            raise Rejected()
                    if section and not row.get("section"):
                        api.call(
                            "thread/section/move",
                            threadId=chat["thread"],
                            sectionId=section,
                        )
                        row = self._read(api, chat, stop)
                    if (
                        not section or (row.get("section") or {}).get("id") == section
                    ) and (not project or row.get("projectId") == project):
                        team.s.put(slot, "done")
                except Busy:
                    retry = True
                except Rejected:
                    # A stale or unsupported thread cannot block unrelated chats.
                    continue
        return retry

    def serve(self, stop, gate=None):
        retry = True
        while not stop.is_set():
            if retry or self.wake.is_set():
                self.wake.clear()
                if gate and not gate.enter():
                    return
                try:
                    retry = self.reconcile(stop)
                except Exception:
                    # Neither a legacy CLI nor a slow metadata read blocks dispatch.
                    LOG.warning("Local Codex sidebar update unavailable.")
                    retry = True
                finally:
                    if gate:
                        gate.leave()
            if retry:
                stop.wait(5)
            else:
                self.wake.wait(1)
