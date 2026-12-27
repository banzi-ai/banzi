"""Mirror verified standalone chats into their own local Codex projects.

The Banzi project key and the original thread never change. The server owns
project and section metadata. Only the desktop owns project-in-section layout.
Never resume a chat or give a visitor an owner connection.
"""

from contextlib import ExitStack, closing
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time

import dialogs
import extensions
from native import Busy, Rejected, key
import provider_config
import settings
import sidebar
from team import recipient_id, teammate_name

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


def _project(api, root, title, *, create=True):
    """Reuse only the unique Banzi root. Never change a user's project."""

    def existing(rows):
        found = [p for p in rows if any(Path(r["path"]) == root for r in p["roots"])]
        if not found:
            return None
        if len(found) != 1 or len(found[0]["roots"]) != 1:
            raise Rejected()
        return found[0]

    rows = _list(api, "project/list")
    if rows is None:
        return None
    project = existing(rows)
    if project:
        return project
    if not create:
        raise Rejected()
    result = api.call(
        "project/create",
        name=title,
        roots=[dict(path=str(root))],
        idempotencyKey=("banzi-owner-" if root.name == "班长" else "banzi-chat-")
        + key(str(root))[:32],
    )
    project = result["project"]["id"]
    verified = existing(api.rows("project/list"))
    if not project or not verified or verified["id"] != project:
        raise Rejected()
    return verified


def _section(api, store):
    """Section creation lacks an idempotency key. Reconcile lost receipts by list."""
    saved = store.get(SECTION, {})
    name = saved.get("name") or settings.tr("班子", "Banzi")

    def find(rows):
        matches = [
            row["id"]
            for row in rows
            if row["name"] == name and (not saved.get("id") or row["id"] == saved["id"])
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
        self.layout_wait = {}
        self.pending_desktop = None
        self.metadata_missing = False

    def link(self, chat):
        # No RPC in the web menu. Only show IDs read back for this exact binding.
        if chat.get("uid") == "owner" and _slot(chat) in self.verified:
            return chat["thread"]

    def _current(self, chat, client, *, links_only=False):
        team = self.team
        t = team.get()
        base = t["chats"].get(chat["cid"])
        member = t["members"].get(chat["member"], {})
        return (
            chat["cid"] not in t["revoked"]
            and member.get("ready")
            and not member.get("retired")
            and dialogs.matches(team, base, chat, include_help=True)
            and (links_only or chat["thread"] not in client.writers)
            and (
                chat["uid"] == "owner"
                or (
                    chat["uid"] not in t.get("owners", {})
                    and recipient_id(t, chat)
                    and team.visitors.get(chat["cid"]) is client
                )
            )
        )

    def _read(self, api, chat, client, stop, *, links_only=False):
        if stop.is_set() or not self._current(chat, client, links_only=links_only):
            raise Busy()
        self.team.check_path(chat)
        row = api.read(chat, False)
        if (
            row["id"] != chat["thread"]
            or Path(row["cwd"]) != Path(chat["cwd"])
            or row.get("ephemeral")
            or row.get("archived")
            or row.get("originator") != "banzi_community"
            or "archived_sessions" in Path(row.get("path") or "").parts
        ):
            raise Rejected()
        if stop.is_set() or not self._current(chat, client, links_only=links_only):
            raise Busy()
        if chat["uid"] == "owner":
            self.verified.add(_slot(chat))
        if not links_only and row["status"]["type"] not in ("idle", "notLoaded"):
            raise Busy()
        return row

    def _link_successor(self, chat, client, api, stop):
        # A fork inherits its server project. A running turn needs no metadata
        # changes: restore only the missing local links to that exact project.
        team = self.team
        row = self._read(api, chat, client, stop, links_only=True)
        pid, uid = row.get("projectId"), chat["uid"]
        if not pid or row.get("section"):
            return False
        root = Path(chat["cwd"]).parent
        prior = team.s.get("local-sidebar:project:" + key(str(root), pid), {})
        section = team.s.get(SECTION, {})
        if not prior.get("local_id") or not section.get("id"):
            return False
        title = settings.tr("班长", "Owner") if uid == "owner" else teammate_name(team.get(), uid, project=True)
        project = _project(api, root, title, create=False)
        if not project or project["id"] != pid or project["name"] != title:
            return False
        latest = self._read(api, chat, client, stop, links_only=True)
        with team.lock:
            if (stop.is_set() or latest.get("projectId") != pid or latest.get("section")
                    or not self._current(chat, client, links_only=True)
                    or team.s.get(SECTION) != section
                    or latest.get("name") != dialogs.codex_name(team, team.get()["members"][chat["member"]], chat)):
                raise Busy()
            data = dict(id=pid, root=root, name=title, threads=[chat["thread"]], local_id=prior["local_id"])
            sidebar.mirror_local(team, section, data, links_only=True)
            team.s.put(_slot(chat), dict(project=pid, section=section["id"]))
        return True

    def _place(self, chat, client, api, stop, desktop):
        team = self.team
        uid, tid = chat["uid"], chat["thread"]
        owner = uid == "owner"
        slot = _slot(chat)
        done = team.s.get(slot)
        if done == "manual" and slot in self.verified:
            return
        if desktop and chat.get("continuedFrom") and not done and self._link_successor(chat, client, api, stop):
            return

        def read():
            return self._read(api, chat, client, stop)

        row = read()
        if done == "manual":
            return
        saved = team.s.get(SECTION, {})
        section_id = (row.get("section") or {}).get("id")
        assigned = row.get("projectId")
        root = Path(chat["cwd"]).parent
        # .46-.54 also wrote "done" for an existing manual placement. Only
        # migrate the exact owner root + project + saved section combination.
        tracked = done if isinstance(done, dict) else {}
        flat = done == "done"
        if flat:
            if not (
                owner
                and desktop
                and assigned
                and section_id
                and section_id == saved.get("id")
            ):
                return
        elif tracked:
            if (
                tracked["section"] != saved.get("id")
                or assigned != tracked["project"]
                or section_id
                and not (tracked.get("flat") and section_id == tracked["section"])
            ):
                return
        elif row.get("section") or (
            assigned
            and assigned != done
            and not (
                desktop
                and team.s.get(
                    "local-sidebar:project:" + key(str(root), assigned), {}
                ).get("local_id")
            )
        ):
            team.s.put(slot, "manual")
            return

        def label():
            return (
                settings.tr("班长", "Owner")
                if owner
                else teammate_name(team.get(), uid, project=True)
            )

        title = label()
        record = (
            _project(api, root, title, create=not (tracked or flat or assigned))
            if "projectId" in row
            else None
        )
        pid = record["id"] if record else None
        if assigned and assigned != pid:
            return
        if stop.is_set() or not self._current(chat, client):
            raise Busy()
        sid = _section(api, team.s) if "section" in row else None
        if not (pid or sid):
            return
        section = team.s.get(SECTION, {})
        layout = desktop and pid and sid
        if not layout and (tracked or flat or not owner):
            return

        if layout:
            # A separate ID is recorded for each actual server project. This
            # allows alias updates but never adopts a title manually edited later.
            marker = "local-sidebar:project:" + key(str(root), pid)
            prior = team.s.get(marker, {})
            project = dict(
                id=pid,
                root=root,
                uid=uid,
                name=title,
                threads=[tid],
                flat=flat or tracked.get("flat", False),
                local_id=prior.get("local_id"),
                label_digest=prior.get("label_digest"),
            )
            if (
                record["name"] != title
                and sidebar._title_digest(pid, uid, record["name"])
                != project["label_digest"]
            ):
                return
            sidebar.mirror_local(team, section, project, dry=True)
            self.layout_wait.pop(slot, None)

        # No writes after an intervening move, active turn or identity change.
        latest = read()
        if (
            latest.get("section") != row.get("section")
            or latest.get("projectId") != assigned
            or label() != title
        ):
            raise Busy()
        if pid and not assigned:
            team.s.put(slot, pid)
            api.call("thread/metadata/update", threadId=tid, projectId=pid)
            latest = read()
            if latest.get("projectId") != pid or latest.get("section"):
                raise Rejected()

        if not layout:
            # No desktop database / old CLI. Retain the owner-only shortcut
            # and the previous section fallback pending a compatible desktop.
            if sid:
                api.call("thread/section/move", threadId=tid, sectionId=sid)
                latest = read()
                if (latest.get("section") or {}).get("id") != sid:
                    raise Rejected()
            team.s.put(slot, "done")
            return

        if stop.is_set():
            raise Busy()
        existing = _project(api, root, title, create=False)
        if (
            not existing
            or existing["id"] != pid
            or existing["name"] != record["name"]
            or label() != title
            or stop.is_set()
            or not self._current(chat, client)
        ):
            raise Busy()
        if record["name"] != title:
            api.call("project/update", projectId=pid, name=title)
            updated = _project(api, root, title, create=False)
            if not updated or updated["id"] != pid or updated["name"] != title:
                raise Rejected()

        with team.lock:
            if stop.is_set() or not self._current(chat, client) or label() != title:
                raise Busy()
            result = sidebar.mirror_local(team, section, project)
            # Verify persisted membership without changing the original local-
            # key used by Banzi to validate all subsequent API calls.
            if sidebar.mirror_local(team, section, project, dry=True)["changes"]:
                raise Busy()
            placement = dict(project=pid, section=sid)
            updates = {
                marker: dict(
                    local_id=result["ids"][0],
                    label_digest=sidebar._title_digest(pid, uid, title),
                ),
                slot: dict(placement, flat=True) if project["flat"] else placement,
            }
            if updates[marker] != prior or updates[slot] != done:
                team.s.put_many(updates)
        if project["flat"]:
            # Only detach the old direct thread placement after the replacement
            # project is visible. Recover a lost receipt by reading it first.
            latest = read()
            if latest.get("projectId") != pid:
                raise Rejected()
            if (latest.get("section") or {}).get("id") == sid:
                api.call("thread/section/move", threadId=tid, sectionId=None)
                latest = read()
            if latest.get("section") or latest.get("projectId") != pid:
                raise Rejected()
            team.s.put(slot, placement)

    def reconcile(self, stop):
        team = self.team
        if not enabled(team):
            return False
        home = provider_config.local_home(team.root / ".codex-community")
        desktop = (home / ".codex-global-state.sqlite").is_file()
        self.pending_desktop = None if desktop else home / ".codex-global-state.sqlite"
        self.metadata_missing = False
        t = team.get()
        retry = False
        # Owner metadata can be read in a batch. Never pass a guest or group
        # through that connection, even for thread/read.
        with ExitStack() as stack:
            owner_api = None
            for cid, base in t["chats"].items():
                if stop.is_set():
                    break
                member = t["members"].get(base["member"], {})
                if (
                    base.get("cid") != cid
                    or not base.get("thread")
                    or cid in t["revoked"]
                    or not member.get("ready")
                    or member.get("retired")
                ):
                    continue
                owner = base["uid"] == "owner"
                if not owner and (
                    not desktop
                    or not base.get("verifiedProfile")
                    or base["uid"] in t.get("owners", {})
                    or not recipient_id(t, base)
                ):
                    continue
                try:
                    with ExitStack() as guest:
                        if owner:
                            client = team.api
                            if owner_api is None:
                                owner_api = stack.enter_context(
                                    closing(client._connect())
                                )
                            api = owner_api
                        else:
                            if extensions.sync_local_guest(team, base) is not True:
                                continue
                            client = team.client(base)
                            api = guest.enter_context(closing(client._connect()))
                        for chat in dialogs.sidebar_chats(team, base):
                            if stop.is_set():
                                break
                            if not UUID.fullmatch(chat.get("thread") or ""):
                                continue
                            try:
                                self._place(chat, client, api, stop, desktop)
                            except sidebar.MissingLink:
                                # The running desktop may not have flushed its
                                # new server section yet. Do not create a second
                                # account/section. Back off after the initial flush.
                                self.metadata_missing = True
                                slot = _slot(chat)
                                self.layout_wait[slot] = (
                                    self.layout_wait.get(slot, 0) + 1
                                )
                                retry |= self.layout_wait[slot] <= 6
                            except (Busy, sqlite3.OperationalError):
                                retry = True
                            except (Rejected, sidebar.LayoutError):
                                continue
                except Busy:
                    retry = True
                except Rejected:
                    continue
        return retry

    def serve(self, stop, gate=None):
        retry = True
        next_check = 0
        while not stop.is_set():
            # The desktop may start long after Banzi. Wait for its own database
            # before opening an RPC again. Missing host metadata gets a slow retry.
            if not retry and time.monotonic() >= next_check:
                if self.pending_desktop is not None:
                    retry = self.pending_desktop.is_file()
                    next_check = time.monotonic() + 10
                elif self.metadata_missing:
                    retry = True
                    next_check = time.monotonic() + 120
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
