"""Isolated owner and visitor chats. No desktop preferences or live Codex calls."""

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
from team import Team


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
            self.projects.append(dict(id="p", roots=p["roots"], name=p["name"]))
            return dict(project=self.projects[-1])
        row = self.meta[p["threadId"]]
        if method == "thread/metadata/update":
            row["projectId"] = p["projectId"]
        elif method == "thread/section/move":
            row["section"] = dict(id=p["sectionId"])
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

    def test_no_work_after_update_gate_closes(self):
        self.service.serve(self.stop, SimpleNamespace(enter=lambda: False))
        self.team.api._connect.assert_not_called()
