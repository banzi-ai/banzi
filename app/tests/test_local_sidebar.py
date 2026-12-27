"""Isolated owner and visitor chats. No desktop preferences or live Codex calls."""

import json
import sqlite3
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import dialogs
import local_sidebar as sidebar
import native
import provider_config
import site_app
import sidebar as layout
from team import Team, group_uid


class StandaloneSidebar(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = base / "BanziCommunity"
        home = base / "local"
        home.mkdir()
        self.binding = (root / ".codex-community", home)
        self.enterContext(patch.object(provider_config, "_local", self.binding))
        self.enterContext(patch("settings.desktop", return_value=False))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError))
        self.stop = threading.Event()
        self.team = Team(root, codec=SimpleNamespace(protect=bytes, unprotect=bytes))
        self.addCleanup(self.team.s.db.close)
        self.service = self.team.local_sidebar = sidebar.LocalSidebar(self.team)
        self.m = dict(id="editor", name="Example", ready=True)
        self.cwd = root / "项目" / "班长" / self.m["id"]
        self.cwd.mkdir(parents=True)
        tid = str(uuid.uuid4())
        self.c = dict(
            cid="owner:editor",
            uid="owner",
            member="editor",
            thread=tid,
            project=self.team.api.project(self.cwd.parent, "Owner"),
            cwd=str(self.cwd),
        )
        t = self.team.get()
        t["members"]["editor"] = self.m
        t["chats"][self.c["cid"]] = self.c
        self.team.save(t)
        self.sections = []
        self.projects = []
        self.meta = {}
        self.create(self.m, self.c)
        self.api = Mock()
        self.api.rows.side_effect = self.rows
        self.api.create.side_effect = self.create
        self.api.read.side_effect = lambda c, full: self.meta[c["thread"]].copy()
        self.api.call.side_effect = self.call
        self.team.api._connect = Mock(return_value=self.api)
        self.team.api.reader.read = self.api.read

    def create(self, member, c):
        tid = c.get("thread") or str(uuid.uuid4())
        self.meta[tid] = dict(
            id=tid,
            cwd=c["cwd"],
            originator="banzi_community",
            section=None,
            projectId=None,
            name=member["name"],
            turns=[],
            status=dict(type="notLoaded"),
        )
        return tid

    def rows(self, method):
        return {"project/list": self.projects, "threadSection/list": self.sections}[
            method
        ]

    def call(self, method, **p):
        if method == "threadSection/create":
            self.sections.append(dict(id="s", name=p["name"]))
            return dict(section=self.sections[-1])
        if method == "project/create":
            self.assertTrue(p["idempotencyKey"])
            pid = "p" if not self.projects else "p" + str(len(self.projects))
            self.projects.append(dict(id=pid, roots=p["roots"], name=p["name"]))
            return dict(project=self.projects[-1])
        if method == "project/update":
            (project,) = [x for x in self.projects if x["id"] == p["projectId"]]
            project["name"] = p["name"]
            return dict(project=project)
        row = self.meta[p["threadId"]]
        if method == "thread/metadata/update":
            row["projectId"] = p["projectId"]
        elif method == "thread/section/move":
            row["section"] = dict(id=p["sectionId"]) if p["sectionId"] else None
        else:
            self.fail(method)

    def reconcile(self):
        return self.service.reconcile(self.stop)

    def test_original_and_new_dialog_share_one_group_with_unmodified_bindings(self):
        before = self.team.get()
        self.assertFalse(self.reconcile())
        child = dialogs.create(self.team, self.c, title="New")
        self.assertTrue(self.service.wake.is_set())
        self.assertFalse(self.reconcile())
        self.assertEqual(self.team.get(), before)
        self.assertEqual(len(self.projects), 1)
        self.assertEqual(len(self.sections), 1)
        self.assertEqual(self.projects[0]["roots"], [dict(path=str(self.cwd.parent))])
        for item in (self.c, child):
            row = self.meta[item["thread"]]
            self.assertEqual(row["section"]["id"], "s")
            self.assertEqual(row["projectId"], "p")
            self.assertEqual(self.service.link(item), item["thread"])
        self.api.call.reset_mock()
        self.meta[child["thread"]].update(projectId=None, section=None)
        self.service = sidebar.LocalSidebar(self.team)
        self.reconcile()
        self.api.call.assert_not_called()

    def test_manual_placements_and_foreign_threads_not_reassigned(self):
        row = self.meta[self.c["thread"]]
        for change in (
            dict(section=dict(id="pin")),
            dict(projectId="user-project"),
            dict(originator="other"),
            dict(cwd=str(self.cwd.parent)),
            dict(ephemeral=True),
            dict(path="/archived_sessions/other"),
        ):
            with self.subTest(change=change):
                self.team.s.put(sidebar._slot(self.c), None)
                self.service = sidebar.LocalSidebar(self.team)
                self.meta[self.c["thread"]] = dict(row, **change)
                self.reconcile()
                self.api.call.assert_not_called()
                if "section" not in change and "projectId" not in change:
                    self.assertIsNone(self.service.link(self.c))

    def test_ambiguous_root_never_claimed(self):
        for pid in ("p1", "p2"):
            self.projects.append(dict(id=pid, roots=[dict(path=str(self.cwd.parent))]))
        self.reconcile()
        self.api.call.assert_not_called()
        self.assertEqual(self.service.link(self.c), self.c["thread"])

    def test_deleted_section_not_recreated_or_replaced_by_name(self):
        self.reconcile()
        self.sections[:] = [dict(id="other", name=self.sections[0]["name"])]
        child = dialogs.create(self.team, self.c, title="Another")
        self.api.call.reset_mock()
        self.reconcile()
        self.api.call.assert_not_called()
        self.assertIsNone(self.meta[child["thread"]]["section"])

    def test_stopping_after_read_prevents_metadata_writes(self):
        def stop(c, full):
            self.stop.set()
            return self.meta[c["thread"]]

        self.api.read.side_effect = stop
        self.reconcile()
        self.api.call.assert_not_called()

    def test_busy_writers_and_revoked_bindings_are_skipped(self):
        tid = self.c["thread"]
        self.team.api.writers[tid] = object()
        self.assertTrue(self.reconcile())
        self.team.api.writers.clear()
        self.meta[tid]["status"] = dict(type="active")
        self.assertTrue(self.reconcile())
        self.api.call.assert_not_called()
        self.meta[tid]["status"] = dict(type="notLoaded")

        def revoke(c, full):
            t = self.team.get()
            t["revoked"].append(c["cid"])
            self.team.save(t)
            return self.meta[tid]

        self.api.read.side_effect = revoke
        self.reconcile()
        self.api.call.assert_not_called()
        self.assertFalse(self.reconcile())

    def test_no_shared_home_no_group(self):
        for flag in (
            patch.object(provider_config, "_local", None),
            patch("settings.desktop", return_value=True),
            patch.object(self.team, "demo", True, create=True),
            patch.object(self.team, "mockapi", Mock()),
        ):
            with flag:
                self.reconcile()
                self.team.api._connect.assert_not_called()

    def test_lost_section_create_receipt_is_not_replayed(self):
        def uncertain(method, **p):
            result = self.call(method, **p)
            if method == "threadSection/create":
                raise native.Unknown()
            return result

        self.api.call.side_effect = uncertain
        with self.assertRaises(native.Unknown):
            self.reconcile()
        self.api.call.side_effect = self.call
        self.reconcile()
        self.assertEqual(len(self.sections), 1)
        self.assertEqual(self.meta[self.c["thread"]]["section"]["id"], "s")

    def test_unconfirmed_assignment_is_verified_before_section_move(self):
        def changed(method, **p):
            res = self.call(method, **p)
            if method == "thread/metadata/update":
                self.meta[self.c["thread"]]["projectId"] = "other"
            return res

        self.api.call.side_effect = changed
        self.reconcile()
        self.reconcile()
        self.assertIsNone(self.meta[self.c["thread"]]["section"])

    def test_project_extension_disabled_keeps_section(self):
        def stable(method):
            if method == "project/list":
                raise native.Rejected(method)
            return self.rows(method)

        self.api.rows.side_effect = stable
        self.reconcile()
        self.assertEqual(self.projects, [])
        self.assertEqual(self.meta[self.c["thread"]]["section"]["id"], "s")

    def test_only_local_owner_gets_verified_shortcut_never_a_guest(self):
        t = self.team.get()
        uid = "a" * 64
        other = dict(
            self.c,
            cid=uid + ":editor",
            uid=uid,
            thread=str(uuid.uuid4()),
            cwd=str(self.team.root / "项目" / uid / "editor"),
        )
        t["chats"][other["cid"]] = other
        t["people"][uid] = dict(name="Guest")
        self.team.save(t)
        app = site_app.App(self.team, 0)

        def listing():
            return app.handle("owner", "conversations", dict(mid="editor"))["items"]

        self.assertNotIn("codexThread", str(listing()))
        self.reconcile()
        owner, guest = listing()
        self.assertNotIn("codexThread", str(guest))
        self.assertNotIn(other["thread"], str(guest))
        self.assertEqual(owner["dialogs"][0]["codexThread"], self.c["thread"])
        self.assertFalse(owner["dialogs"][0]["busy"])
        self.team.api.writers[self.c["thread"]] = object()
        self.assertTrue(listing()[0]["dialogs"][0]["busy"])
        self.assertTrue(
            all(c.args[0]["uid"] == "owner" for c in self.api.read.call_args_list)
        )

    def desktop(self, items=()):
        self.enterContext(patch("settings.tr", side_effect=lambda zh, en: zh))
        self.enterContext(patch("team.tr", side_effect=lambda zh, en: zh))
        self.guest_ok = self.enterContext(
            patch("extensions.sync_local_guest", return_value=True)
        )
        home = self.binding[1]
        self.host = "local:" + str(home)
        self.db = sqlite3.connect(home / ".codex-global-state.sqlite")
        self.addCleanup(self.db.close)
        self.db.execute("create table settings(scope text, key text, value text)")
        section = dict(name="班子", hostSectionIds={"local": "s"}, itemKeys=list(items))
        unrelated = dict(
            name="Custom", hostSectionIds={"local": "z"}, itemKeys=["keep"]
        )
        data = {
            layout.PROJECTS: {},
            layout.MAPPING: {self.host: {"other": "other-server"}},
            layout.ASSIGN: {},
            layout.HOSTS: {},
            layout.ORDER: ["other"],
            "projectless-thread-ids": [],
            layout.SECTIONS: {"example": dict(sections=[section, unrelated])},
        }
        for k, v in data.items():
            self.write(k, v)

    def write(self, key, value):
        scope = "account" if key == layout.SECTIONS else "global"
        with self.db:
            self.db.execute("delete from settings where key=?", (key,))
            self.db.execute(
                "insert into settings values (?,?,?)",
                (scope, key, layout.encode(value)),
            )

    def state(self):
        return {
            k: json.loads(v)
            for k, v in self.db.execute("select key, value from settings")
        }

    def visitor(self, room=None):
        t = self.team.get()
        mid = self.m["id"]
        t["apps"][mid] = dict(version="test")
        if room:
            uid = group_uid(mid, "test", room)
            t["people"][uid] = dict(
                group=True, member=mid, room=room, binding="test", name="Planning"
            )
        else:
            uid = "a" * 64
            t["people"][uid] = {mid: "ou_sample", "name": "A"}
            t.setdefault("viewNames", {})[uid] = "Alias"
        cwd = self.team.root / "项目" / uid / mid
        cwd.mkdir(parents=True)
        c = dict(
            self.c,
            cid=uid + ":" + mid,
            uid=uid,
            cwd=str(cwd),
            group=bool(room),
            project="local-" + native.key(str(cwd.parent)),
            thread=str(uuid.uuid4()),
            verifiedProfile="banzi_" + native.key(str(cwd))[:20],
        )
        t["chats"][c["cid"]] = c
        self.team.save(t)
        self.create(self.m, c)
        api = Mock()
        api.rows.side_effect = self.rows
        api.call.side_effect = self.call
        api.read.side_effect = lambda chat, full: self.meta[chat["thread"]].copy()
        self.team.visitors[c["cid"]] = SimpleNamespace(writers={}, _connect=lambda: api)
        return c

    def test_late_desktop_waits_for_host_before_first_project(self):
        self.assertFalse(self.reconcile())
        self.assertIsNotNone(self.service.pending_desktop)
        self.desktop()
        self.write(layout.MAPPING, {})
        with self.db:
            self.db.execute("delete from settings where key in (?,?)",
                            (layout.PROJECTS, layout.ORDER))
        before = self.state()
        for _ in range(6):
            self.assertTrue(self.reconcile())
        self.assertFalse(self.reconcile())
        self.assertTrue(self.service.metadata_missing)
        self.assertEqual(before, self.state())
        self.write(layout.MAPPING, {self.host: {}})
        self.assertFalse(self.reconcile())
        self.assertFalse(self.service.metadata_missing)
        state = self.state()
        self.assertEqual(len(state[layout.PROJECTS]), 1)
        self.assertEqual(state[layout.ORDER], list(state[layout.PROJECTS]))

    def test_project_tree_for_owner_alias_and_same_name_rooms(self):
        self.desktop()
        guest, a, b = self.visitor(), self.visitor("oc_one"), self.visitor("oc_two")
        child = dialogs.create(self.team, self.c, title="Second")
        before = self.team.get()
        self.assertFalse(self.reconcile())
        state = self.state()
        sections = state[layout.SECTIONS]["example"]["sections"]
        self.assertEqual(sections[1]["itemKeys"], ["keep"])
        self.assertEqual(len(sections[0]["itemKeys"]), 4)
        self.assertEqual(len(state[layout.PROJECTS]), 4)
        for c, name in (
            (self.c, "班长"),
            (child, "班长"),
            (guest, "Alias"),
            (a, "群聊 · Planning"),
            (b, "群聊 · Planning 02"),
        ):
            tid = c["thread"]
            pid = state[layout.ASSIGN][tid]["projectId"]
            self.assertEqual(state[layout.PROJECTS][pid]["name"], name)
            self.assertEqual(
                state[layout.PROJECTS][pid]["rootPaths"], [str(Path(c["cwd"]).parent)]
            )
            self.assertEqual(
                state[layout.MAPPING][self.host][pid], self.meta[tid]["projectId"]
            )
            self.assertIsNone(self.meta[tid]["section"])
            self.assertIn("codex:project:" + pid, sections[0]["itemKeys"])
            self.assertEqual(state[layout.HOSTS][tid], "local")
        self.assertEqual(self.team.get(), before)
        self.assertTrue(
            all(c.args[0]["uid"] == "owner" for c in self.api.read.call_args_list)
        )
        self.assertIsNone(self.service.link(a))
        self.assertIsNone(self.service.link(guest))
        backups = list(self.team.s.root.glob("*.bak"))
        self.reconcile()
        self.assertEqual(self.state(), state)
        self.assertCountEqual(backups, self.team.s.root.glob("*.bak"))

    def test_migrate_known_flat_owner_and_restore_backup(self):
        self.enterContext(patch("settings.tr", side_effect=lambda zh, en: zh))
        self.reconcile()
        tid = self.c["thread"]
        self.assertEqual(self.team.s.get(sidebar._slot(self.c)), "done")
        self.desktop(["keep", "codex:thread:local:" + tid])
        old = self.state()
        self.reconcile()
        state = self.state()
        pid = state[layout.ASSIGN][tid]["projectId"]
        self.assertEqual(
            state[layout.SECTIONS]["example"]["sections"][0]["itemKeys"],
            ["codex:project:" + pid, "keep"],
        )
        self.assertIsNone(self.meta[tid]["section"])
        (backup,) = self.team.s.root.glob("local-sidebar-*.bak")
        self.write(layout.ORDER, ["other", pid, "manual"])
        with self.assertRaises(layout.LayoutError):
            layout.restore_local(self.team, backup)
        self.assertEqual(self.state()[layout.PROJECTS], state[layout.PROJECTS])
        self.write(layout.ORDER, state[layout.ORDER])
        layout.restore_local(self.team, backup)
        self.assertEqual(self.state(), old)

    def test_unrecognized_flat_owner_not_migrated(self):
        self.desktop(["codex:thread:local:" + self.c["thread"]])
        self.team.s.put(sidebar._slot(self.c), "done")
        self.team.s.put(sidebar.SECTION, {"id": "s", "name": "班子"})
        self.sections.append(dict(id="s", name="班子"))
        self.projects.append(
            dict(id="p", name="班长", roots=[dict(path=str(self.cwd.parent))])
        )
        row = self.meta[self.c["thread"]]
        for section, project in (("z", "p"), ("s", "user"), (None, "p"), ("s", None)):
            row.update(projectId=project, section=dict(id=section) if section else None)
            self.reconcile()
            self.api.call.assert_not_called()
        self.assertFalse(self.state()[layout.PROJECTS])

    def test_binding_and_profile_failures_are_independent(self):
        self.desktop()
        guest = self.visitor()
        lost = self.visitor("oc_lost")
        allowed = self.visitor("oc_ok")
        t = self.team.get()
        t["people"][lost["uid"]]["binding"] = "different"
        self.team.save(t)
        self.guest_ok.side_effect = lambda team, c: c["uid"] != guest["uid"]
        self.reconcile()
        self.assertEqual(
            set(self.state()[layout.ASSIGN]), {self.c["thread"], allowed["thread"]}
        )
        self.assertIsNone(self.service.link(allowed))
        self.assertIsNone(self.meta[lost["thread"]]["projectId"])
        self.assertIsNone(self.meta[guest["thread"]]["projectId"])

    def test_managed_alias_changes_but_custom_titles_and_moves_stay(self):
        self.desktop()
        guest = self.visitor()
        self.reconcile()
        pid = self.state()[layout.ASSIGN][guest["thread"]]["projectId"]

        def rename(name):
            t = self.team.get()
            t["viewNames"][guest["uid"]] = name
            self.team.save(t)
            self.reconcile()

        rename("Revised")
        self.assertEqual(self.state()[layout.PROJECTS][pid]["name"], "Revised")
        self.assertEqual(self.projects[1]["name"], "Revised")
        changes = self.state()[layout.PROJECTS]
        changes[pid]["name"] = "Custom"
        self.write(layout.PROJECTS, changes)
        rename("Later")
        self.assertEqual(self.state()[layout.PROJECTS][pid]["name"], "Custom")
        self.assertEqual(self.projects[1]["name"], "Revised")
        value = self.state()[layout.SECTIONS]
        mine, other = value["example"]["sections"]
        item = "codex:project:" + pid
        mine["itemKeys"].remove(item)
        other["itemKeys"].append(item)
        self.write(layout.SECTIONS, value)
        self.reconcile()
        self.assertEqual(self.state()[layout.SECTIONS], value)

    def test_unknown_host_conflicting_assignments_and_custom_direct_entries(self):
        self.desktop()
        tid = self.c["thread"]
        original = self.state()
        other = self.state()[layout.SECTIONS]
        other["example"]["sections"][1]["itemKeys"].append("codex:thread:local:" + tid)
        for k, value in (
            (layout.MAPPING, {"wrong": {}}),
            (layout.SECTIONS, other),
            (layout.ASSIGN, {tid: {"projectKind": "local", "projectId": "another"}}),
            (layout.HOSTS, {tid: "remote"}),
            ("projectless-thread-ids", [tid]),
        ):
            with self.subTest(key=k):
                self.write(k, value)
                before = self.state()
                self.reconcile()
                self.assertEqual(self.state(), before)
                self.assertIsNone(self.meta[tid]["projectId"])
                self.assertFalse(list(self.team.s.root.glob("*.bak")))
                self.write(k, original[k])

    def test_no_work_after_update_gate_closes(self):
        self.service.serve(self.stop, SimpleNamespace(enter=lambda: False))
        self.team.api._connect.assert_not_called()

    def test_wait_for_desktop_to_save_new_section_then_attach(self):
        self.desktop()
        existing = self.state()[layout.SECTIONS]
        self.write(layout.SECTIONS, {})
        self.assertTrue(self.reconcile())
        self.assertFalse(self.state()[layout.PROJECTS])
        self.assertEqual(len(self.sections), 1)
        self.write(layout.SECTIONS, existing)
        self.assertFalse(self.reconcile())
        self.assertEqual(len(self.sections), 1)
        self.assertEqual(len(self.state()[layout.PROJECTS]), 1)
        self.assertIsNotNone(self.service.link(self.c))

    def test_failed_backup_does_not_remove_flat_placement(self):
        self.enterContext(patch("settings.tr", side_effect=lambda zh, en: zh))
        self.reconcile()
        tid = self.c["thread"]
        self.desktop(["codex:thread:local:" + tid])
        old = self.state()
        with patch("sidebar.os.fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                self.reconcile()
        self.assertEqual(self.state(), old)
        self.assertEqual(self.meta[tid]["section"], dict(id="s"))
        self.assertEqual(self.service.link(self.c), tid)
        self.reconcile()
        self.assertIsNone(self.meta[tid]["section"])

    def test_lost_detach_receipt_is_not_replayed(self):
        self.enterContext(patch("settings.tr", side_effect=lambda zh, en: zh))
        self.reconcile()
        tid = self.c["thread"]
        self.desktop(["codex:thread:local:" + tid])

        def uncertain(method, **params):
            result = self.call(method, **params)
            if method == "thread/section/move" and params["sectionId"] is None:
                raise native.Unknown()
            return result

        self.api.call.side_effect = uncertain
        with self.assertRaises(native.Unknown):
            self.reconcile()
        self.api.call.reset_mock()
        self.assertIsNone(self.meta[tid]["section"])
        self.assertFalse(self.reconcile())
        self.api.call.assert_not_called()
        self.assertEqual(len(self.state()[layout.PROJECTS]), 1)

    def test_moved_project_not_pulled_back_and_explicit_collapse_retained(self):
        self.desktop()
        self.reconcile()
        pid = self.state()[layout.ASSIGN][self.c["thread"]]["projectId"]
        sections = self.state()[layout.SECTIONS]
        mine, other = sections["example"]["sections"]
        item = "codex:project:" + pid
        mine["itemKeys"].remove(item)
        other["itemKeys"].append(item)
        self.write(layout.SECTIONS, sections)
        self.write(layout.EXPAND + pid, False)
        before = self.state()
        self.service = sidebar.LocalSidebar(self.team)
        self.reconcile()
        self.assertEqual(self.state(), before)

    def test_only_exact_local_account_and_root_are_eligible(self):
        self.desktop()
        sections = self.state()[layout.SECTIONS]
        sections["different"] = dict(sections=sections["example"]["sections"])
        self.write(layout.SECTIONS, sections)
        before = self.state()
        self.reconcile()
        self.assertEqual(self.state(), before)
        self.assertIsNone(self.meta[self.c["thread"]]["projectId"])
        self.assertEqual(self.service.link(self.c), self.c["thread"])

    def test_preassigned_child_of_managed_project_gets_local_membership(self):
        self.desktop()
        self.reconcile()
        child = dialogs.create(self.team, self.c, title="Another")
        self.meta[child["thread"]]["projectId"] = "p"
        self.api.call.reset_mock()
        self.reconcile()
        self.api.call.assert_not_called()
        state = self.state()
        self.assertEqual(
            state[layout.ASSIGN][child["thread"]],
            state[layout.ASSIGN][self.c["thread"]],
        )

    def successor(self, chat, *, handoff=False):
        source = dialogs.execution(self.team, chat)
        tid = str(uuid.uuid4())
        name = dialogs.continued_name(dialogs.codex_name(self.team, self.m, chat), tid)
        self.create(dict(self.m, name=name), dict(chat, thread=tid))
        self.meta[tid].update(
            projectId=self.meta[source["thread"]]["projectId"], status=dict(type="active")
        )
        row = dict(id="msg:" + native.key(tid), client=tid, cid=chat["cid"],
                   thread=chat["thread"], status="提交中")
        advance = dialogs.continue_idle
        if handoff:
            row.update(status="核实中", handoff="creating", queue_text="Follow up")
            advance = dialogs.handoff
        self.team.s.put(row["id"], row)
        self.service.wake.clear()
        advance(self.team, chat, source, tid, [row])
        self.assertTrue(self.service.wake.is_set())
        self.team.client(chat).writers[tid] = object()
        return tid

    def test_active_successors_join_only_their_own_managed_projects(self):
        self.desktop()
        guest, room = self.visitor(), self.visitor("oc_example")
        child = dialogs.create(self.team, self.c, title="Second")
        helper = dialogs.create_help(self.team, self.c, "msg:" + "a" * 64)
        self.reconcile()
        expected = self.state()
        self.assertNotIn(helper["thread"], expected[layout.ASSIGN])
        clients = [self.api, *(v._connect() for v in self.team.visitors.values())]
        for api in clients:
            api.reset_mock()
        before = self.team.get()
        for chat in (self.c, child, guest, room):
            tid = self.successor(chat)
            expected[layout.ASSIGN][tid] = expected[layout.ASSIGN][chat["thread"]]
            expected[layout.HOSTS][tid] = "local"
        self.reconcile()
        self.assertEqual(self.state(), expected)
        self.assertEqual(self.team.get(), before)
        for api in clients:
            api.call.assert_not_called()
        self.assertTrue(all(c.args[0]["uid"] == "owner" for c in self.api.read.call_args_list))
        for chat in (room, guest):
            self.assertIsNone(self.service.link(dialogs.execution(self.team, chat)))

    def test_successive_handoffs_show_the_latest_writer_without_replaying_stale_links(self):
        self.desktop()
        self.reconcile()
        old = self.successor(self.c)
        new = self.successor(self.c, handoff=True)
        self.api.reset_mock()
        self.reconcile()
        self.assertEqual(set(self.state()[layout.ASSIGN]), {self.c["thread"], new})
        self.assertEqual(self.service.link(dialogs.execution(self.team, self.c)), new)
        self.assertFalse(any(c.args[0]["thread"] == old for c in self.api.read.call_args_list))
        backups = list(self.team.s.root.glob("*.bak"))
        self.reconcile()
        self.assertCountEqual(backups, self.team.s.root.glob("*.bak"))
        self.api.call.assert_not_called()

    def test_busy_successor_rejects_manual_moves_archives_and_wrong_projects(self):
        self.desktop()
        self.visitor()
        self.reconcile()
        tid = self.successor(self.c)
        self.api.reset_mock()
        row = self.meta[tid].copy()
        original = self.state()
        changes = self.state()[layout.SECTIONS]
        changes["example"]["sections"][1]["itemKeys"].append("codex:thread:local:" + tid)
        for k, value in (
            (layout.SECTIONS, changes),
            (layout.ASSIGN, dict(original[layout.ASSIGN], **{tid: dict(projectKind="local", projectId="other")})),
            (layout.HOSTS, dict(original[layout.HOSTS], **{tid: "remote"})),
            ("projectless-thread-ids", [tid]),
        ):
            with self.subTest(key=k):
                self.write(k, value)
                before = self.state()
                self.reconcile()
                self.assertEqual(self.state(), before)
                self.write(k, original[k])
        for change in (dict(projectId="p1"), dict(section=dict(id="mine")),
                       dict(archived=True), dict(path="/archived_sessions/example"),
                       dict(name="Custom"), dict(ephemeral=True)):
            with self.subTest(change=change):
                self.meta[tid] = dict(row, **change)
                self.reconcile()
                self.assertEqual(self.state(), original)
        self.api.call.assert_not_called()
        self.assertIsNone(self.team.s.get(sidebar._slot(dialogs.execution(self.team, self.c))))

    def test_room_binding_revoked_between_successor_reads(self):
        self.desktop()
        room = self.visitor("oc_original")
        self.reconcile()
        before = self.state()
        tid = self.successor(room)
        api = self.team.visitors[room["cid"]]._connect()
        api.reset_mock()
        reads = []

        def revoke(chat, full):
            if chat["thread"] == tid:
                reads.append(tid)
                if len(reads) == 2:
                    t = self.team.get()
                    t["apps"][self.m["id"]]["version"] = "replaced"
                    self.team.save(t)
            return self.meta[chat["thread"]].copy()

        api.read.side_effect = revoke
        self.reconcile()
        self.assertEqual(reads, [tid, tid])
        self.assertEqual(self.state(), before)
        api.call.assert_not_called()
