"""Synthetic regression checks for coexistence with an installed desktop team."""

import os
import json
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import deputy
import dialogs
import extensions
import guest_config
import isolation
import messages
import native
import operations
import reviews
import sidebar
from team import Team


class InstalledRuntime(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.desktop = self.enterContext(patch("settings.desktop", return_value=True))
        self.run = self.enterContext(
            patch("subprocess.run", side_effect=AssertionError("Unexpected tool"))
        )
        self.spawn = self.enterContext(patch("subprocess.Popen"))
        self.workspace = self.root / "工作区"
        self.owner = self.workspace / "项目" / "班长" / "deputy"
        self.guest = self.workspace / "项目" / ("a" * 64) / ("b" * 32)
        self.shared = self.root / "skills" / "example"
        for path in (self.owner, self.guest, self.shared):
            path.mkdir(parents=True)

    def review_fixture(self):
        team = Team(
            self.workspace,
            api=Mock(),
            codec=SimpleNamespace(protect=bytes, unprotect=bytes),
        )
        self.addCleanup(team.s.db.close)
        mid = self.guest.name
        cid = self.guest.parent.name + ":" + mid
        t = team.get()
        t["members"][mid] = dict(
            id=mid, name="Example", kind="牛", ready=True, created="2025-01-01",
            kindHistory={"2025-01-01": "牛", "2025-01-05": "马", "2025-01-07": "牛"},
        )
        t["chats"][cid] = dict(cid=cid, member=mid, thread="t", cwd=str(self.guest))
        team.save(t)
        folder = self.guest / "工作记录"
        folder.mkdir()
        for day in ("03", "05", "07"):
            (folder / f"2025-01-{day}.md").write_text("任务：核对交付。\n", encoding="utf8")
        return team, cid, folder

    def test_type_changes_preserve_desktop_reviews_and_plans(self):
        team, cid, folder = self.review_fixture()
        today = date(2025, 1, 8)
        jobs = operations.pending(team, today)
        self.assertEqual(
            [(j["key"], j["kind"], j["review"], j["plan"]) for j in jobs],
            [
                ("日2025-01-03", "牛", True, False),
                ("日2025-01-05", "马", True, True),
                ("周2025-01-05", "马", True, True),
                ("日2025-01-06", "马", False, True),
                ("日2025-01-07", "牛", True, False),
            ],
        )
        self.assertEqual(jobs[2]["start"], "2025-01-01")
        sunday = folder / "2025-01-05.md"
        original = "任务：核对交付。\n复盘：保留原记录。\n"
        sunday.write_text(original, encoding="utf8")
        team.s.put("review:" + cid, {"日2025-01-03": "2025-01-04"})
        with patch("operations.date", wraps=date) as clock:
            clock.today.return_value = today
            operations.review(team, cid, "日2025-01-05", "改写旧记录。")
            operations.review(team, cid, "周2025-01-05", "保留每周安排。")
            operations.review(team, cid, "日2025-01-06", "")
            with self.assertRaises(native.Rejected):
                operations.review(team, cid, "周2025-01-05", "重复提交。")
        self.assertEqual(
            sunday.read_text(encoding="utf8"),
            original + "复盘（2025-01-01 至 2025-01-05）：保留每周安排。\n",
        )
        self.assertEqual([j["key"] for j in operations.pending(team, today)], ["日2025-01-07"])
        self.assertEqual(team.s.get("review:" + cid)["日2025-01-03"], "2025-01-04")

    def test_type_changes_use_period_end_for_community_catch_up(self):
        self.desktop.return_value = False
        team, cid, folder = self.review_fixture()
        with patch("reviews.observation", wraps=reviews.observation) as note:
            for _ in range(2):
                reviews.collect(team, date(2025, 1, 8))
        self.assertEqual(
            [(c.args[1], c.args[2]) for c in note.call_args_list],
            [(False, False), (True, False), (True, True), (False, False)],
        )
        self.assertFalse((folder / "2025-01-06.md").exists())
        self.assertEqual(len(team.s.get("review:" + cid + ":t")), 4)
        self.assertFalse(team.api.method_calls)

    def test_optional_browser_recovery_only_on_installed_desktops(self):
        team = SimpleNamespace(mockapi=None)
        stop = threading.Event()
        with patch.object(extensions, "BASE", self.root), patch.object(extensions, "_load") as load:
            self.assertIsNone(extensions.start_recovery(team, stop))
            (self.root / "ego_recovery.py").touch()
            self.desktop.return_value = False
            self.assertIsNone(extensions.start_recovery(team, stop))
            self.desktop.return_value = True
            self.assertIsNone(extensions.start_recovery(Mock(mockapi=True), stop))
            load.assert_not_called()
            result = extensions.start_recovery(team, stop)
            load.assert_called_once_with("ego_recovery")
            load.return_value.start.assert_called_once_with(team, stop)
            self.assertIs(result, load.return_value.start.return_value)
            load.side_effect = native.Rejected("unavailable")
            with self.assertLogs("extensions"):
                self.assertIsNone(extensions.start_recovery(team, stop))

    def test_desktop_stops_on_demand_worker_with_startup_recovery(self):
        from contextlib import nullcontext
        import site_app

        team = Mock(root=self.workspace, visitors={})
        team.get.return_value = {"members": {"a": {}}}
        http = Mock()
        http.app.f.pipes = {}
        started, finished = threading.Event(), threading.Event()

        def serve(owner, stop):
            started.set()
            if stop.wait(5):
                finished.set()

        def shutdown():
            self.assertTrue(started.wait(3))
            raise KeyboardInterrupt

        http.serve_forever = shutdown
        team.s.db.close.side_effect = lambda: self.assertTrue(finished.is_set())
        with patch.object(site_app, "Team", return_value=team), patch.object(
            site_app, "listen", return_value=nullcontext(http)
        ), patch.object(extensions, "refresh_guest_connectors"), patch.object(
            extensions, "start_recovery"
        ) as startup, patch.object(sidebar, "watch_owner"), patch(
            "space_service.serve", side_effect=serve
        ) as worker:
            with self.assertRaises(KeyboardInterrupt):
                site_app.main()
        startup.assert_called_once()
        worker.assert_called_once_with(team, startup.call_args.args[1])
        startup.return_value.join.assert_called_once()
        team.s.db.close.assert_called_once()

    def test_saved_profile_keeps_original_id_and_config(self):
        with patch.object(guest_config, "BASE", self.root):
            p = isolation.profile(self.guest, [self.shared])
            self.assertEqual(p["name"], "banzi_" + native.key(str(self.guest))[:16])
            self.assertEqual(guest_config._validated(p)[:2], (self.guest, p["name"]))
            self.desktop.return_value = False
            with self.assertRaises(native.Rejected):
                isolation.runtime(p, self.guest)
            independent = isolation.profile(self.guest, [self.shared])
            self.assertNotEqual(p["name"], independent["name"])
            with self.assertRaises(guest_config.GuestConfigError):
                guest_config._validated(independent)

    def test_desktop_home_and_guest_launch(self):
        p = isolation.profile(self.guest, [self.shared])
        conn = native._Connection(self.guest, True, p)
        conn.call = Mock(return_value={})
        conn._write = Mock()
        with (
            patch.dict(os.environ, CODEX_HOME="fixture", BANZI_TEST_SECRET="ignored"),
            patch("native.codex_executable", return_value="mock-codex"),
            patch("native.threading.Thread"),
        ):
            conn.start()
        args = self.spawn.call_args.args[0]
        env = self.spawn.call_args.kwargs["env"]
        self.assertEqual(args[1:4], ["app-server", "--listen", "stdio://"])
        self.assertNotIn("windows.sandbox", str(args))
        self.assertNotIn("ego_browser", str(args))
        self.assertNotIn('cli_auth_credentials_store="file"', args)
        self.assertEqual(env["CODEX_HOME"], "fixture")
        self.assertNotIn("BANZI_TEST_SECRET", env)

    def test_project_and_original_thread_ownership(self):
        conn = native._Connection(self.workspace)
        conn.rows = Mock(
            return_value=[dict(id="p", roots=[{"path": str(self.owner.parent)}])]
        )
        chat = dict(
            cwd=str(self.owner),
            project=conn.project(self.owner.parent, "owner"),
            thread="old",
        )
        self.assertEqual(chat["project"], "p")
        conn.call = Mock(
            return_value=dict(thread=dict(id="old", projectId="p", cwd=str(self.owner)))
        )
        self.assertEqual(conn.read(chat)["id"], "old")
        with self.assertRaises(native.Rejected):
            conn.read(dict(chat, project="another"))
        self.desktop.return_value = False
        self.assertNotEqual(conn.project(self.owner.parent, "owner"), "p")
        conn.rows.assert_called_once()
        with self.assertRaises(sidebar.LayoutError):
            sidebar.verified(Mock(), ["owner:deputy"])

    def sidebar_fixture(self):
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root)))
        codec = self.enterContext(patch("protect._WindowsUserCodec")).return_value
        codec.protect.side_effect = codec.unprotect.side_effect = lambda buf: buf
        db = sqlite3.connect(self.root / ".codex-global-state.sqlite")
        self.addCleanup(db.close)
        db.execute("create table settings(scope text,key text primary key,value text)")
        section = dict(name="班子", hostSectionIds={"local": "s"}, itemKeys=["codex:project:p"])
        for key, value in {
            sidebar.PROJECTS: {"p": dict(id="p", name="班长", rootPaths=[str(self.owner.parent)])},
            sidebar.MAPPING: {"local:" + str(self.root): {"p": "server"}},
            sidebar.ASSIGN: {},
            sidebar.HOSTS: {},
            sidebar.ORDER: [],
            "projectless-thread-ids": [],
            sidebar.SECTIONS: {"account": {"sections": [section]}},
        }.items():
            scope = "account" if key == sidebar.SECTIONS else "global"
            db.execute("insert into settings values(?,?,?)", (scope, key, sidebar.encode(value)))
        db.commit()
        team = Team.__new__(Team)
        team.root = self.workspace
        team.lock = threading.RLock()
        records = {}
        team.s = SimpleNamespace(root=self.root, lock=team.lock, get=records.get, put=records.__setitem__)
        team.mockapi = None
        team.api = Mock()
        team.api.reader = Mock()
        team.api.reader.rows.side_effect = lambda method: (
            [dict(name="班子", id="s")]
            if method == "threadSection/list"
            else [dict(name="班长", id="server", roots=[dict(path=str(self.owner.parent))])]
        )

        def read(c, full):
            self.assertFalse(full)
            return dict(name=dialogs.codex_name(team, team.get()["members"][c["member"]], c),
                        id=c["thread"], projectId="server", cwd=c["cwd"])

        team.api.reader.read.side_effect = read
        roster = dict(chats={}, members={}, revoked=[])
        team.get = lambda: roster

        def hire(mid):
            path = self.owner.parent / mid
            path.mkdir(exist_ok=True)
            cid = "owner:" + mid
            roster["members"][mid] = dict(name=mid, id=mid, ready=True)
            roster["chats"][cid] = dict(
                cid=cid, uid="owner", member=mid, thread=mid, cwd=str(path), project="server"
            )
            return cid

        def put(key, value):
            with db:
                db.execute("update settings set value=? where key=?", (sidebar.encode(value), key))

        def state():
            return {k: json.loads(v) for k, v in db.execute("select key,value from settings")}

        return team, hire, put, state

    def test_busy_successor_gets_only_the_missing_local_link(self):
        team, hire, put, state = self.sidebar_fixture()
        cid = hire("editor")
        base = team.get()["chats"][cid]
        self.assertEqual(sidebar.reconcile_owner(team), (1, 0))
        slot = dialogs._continuations(team, base)[0]
        team.s.put(slot, ["older", "active"])
        team.s.put(dialogs._help_slot(base), {"f"*32: dict(thread="internal")})
        original = state()
        read = team.api.reader.read.side_effect
        team.api.reader.read.side_effect = lambda c, full: dict(read(c, full), status={"type": "active"})
        self.assertEqual(sidebar.reconcile_owner(team, dry=True), (1, 0))
        self.assertEqual(state(), original)
        self.assertEqual(sidebar.reconcile_owner(team), (1, 0))
        original[sidebar.ASSIGN]["active"] = original[sidebar.ASSIGN]["editor"]
        original[sidebar.HOSTS]["active"] = "local"
        self.assertEqual(state(), original)
        team.api.reader.reset_mock()
        self.assertEqual(sidebar.reconcile_owner(team), (0, 0))
        team.api.reader.read.assert_not_called()
        self.assertEqual(base["thread"], "editor")
        self.assertEqual(team.s.get(slot), ["older", "active"])

    def test_repair_follows_only_current_public_dialog_and_rechecks_after_read(self):
        team, hire, put, state = self.sidebar_fixture()
        base = team.get()["chats"][hire("editor")]
        sidebar.reconcile_owner(team)
        ident = "f"*32
        team.s.put(dialogs._slot(base), {"": dict(thread="editor"),
                    ident: dict(thread="other", nativeTitle="Second")})
        slot = dialogs._continuations(team, dialogs.select(team, base, ident))[0]
        team.s.put(slot, ["fork"])
        read = team.api.reader.read.side_effect
        def advance(c, full):
            data = read(c, full)
            team.s.put(slot, ["fork", "next"])
            return data
        team.api.reader.read.side_effect = advance
        self.assertEqual(sidebar.reconcile_owner(team), (0, 1))
        team.api.reader.read.side_effect = read
        self.assertEqual(sidebar.reconcile_owner(team), (1, 0))
        self.assertEqual(set(state()[sidebar.ASSIGN]), {"editor", "next"})

    def test_successor_does_not_overwrite_manual_placements_or_claim_wrong_threads(self):
        team, hire, put, state = self.sidebar_fixture()
        base = team.get()["chats"][hire("editor")]
        sidebar.reconcile_owner(team)
        slot = dialogs._continuations(team, base)[0]
        team.s.put(slot, ["active"])
        before = state()
        read = team.api.reader.read.side_effect
        for patch_data in (dict(archived=True), dict(path="/archived_sessions/t"),
                           dict(ephemeral=True), dict(section={"id":"elsewhere"}),
                           dict(name="custom"), dict(projectId="unknown"), dict(id="another")):
            team.api.reader.read.side_effect = lambda c, full: dict(read(c, full), **patch_data)
            self.assertEqual(sidebar.reconcile_owner(team)[0], 0)
            self.assertEqual(state(), before)
        team.api.reader.read.side_effect = read
        put("projectless-thread-ids", ["active"])
        self.assertEqual(sidebar.reconcile_owner(team)[0], 0)
        self.assertNotIn("active", state()[sidebar.HOSTS])

    def test_guest_and_group_only_link_verified_current_successor(self):
        from team import group_uid
        team, hire, put, state = self.sidebar_fixture()
        t = team.get()
        mid = "editor"
        c = t["chats"].pop(hire(mid))
        t["apps"] = {mid: dict(version="v")}
        for uid, person in [
            ("a"*64, {mid: "ou_sample"}),
            (group_uid(mid, "v", "oc_room"), dict(group=True, member=mid, room="oc_room", binding="v")),
        ]:
            path = self.workspace / "项目" / uid / mid
            path.mkdir(parents=True)
            cid = uid + ":" + mid
            chat = dict(c, cid=cid, uid=uid, cwd=str(path), group=bool(person.get("group")),
                        verifiedProfile="profile")
            t["chats"] = {cid: chat}
            t["people"] = {uid: person}
            put(sidebar.PROJECTS, {"p": dict(id="p", name="Sample", rootPaths=[str(path.parent)])})
            team.api.reader.rows.side_effect = lambda method: (
                [dict(name="班子", id="s")] if method=="threadSection/list"
                else [dict(name="Sample", id="server", roots=[dict(path=str(path.parent))])])
            team.s.put(dialogs._continuations(team, chat)[0], ["next-"+uid])
            read = team.api.reader.read.side_effect
            def revoke(c, full):
                result = read(c, full)
                t["people"] = {}
                return result
            team.api.reader.read.side_effect = revoke
            self.assertEqual(sidebar.reconcile_owner(team)[0], 0)
            team.api.reader.read.side_effect = read
            t["people"] = {uid: person}
            self.assertEqual(sidebar.reconcile_owner(team), (1, 0))
            self.assertIn("next-"+uid, state()[sidebar.ASSIGN])
            self.assertNotIn("editor", state()[sidebar.ASSIGN])

    def test_owner_links_heal_after_success_without_pending_flag(self):
        team, hire, put, state = self.sidebar_fixture()
        first = hire("deputy")
        team.api.rows = team.api.reader.rows
        team.api.read = team.api.reader.read
        sidebar.verified(team, [first])
        original = state()
        put(sidebar.ASSIGN, {})
        put(sidebar.HOSTS, {})
        self.assertEqual(sidebar.reconcile_owner(team)[0], 1)
        self.assertEqual(state(), original)
        team.api.reset_mock()
        backups = list(self.root.glob("sidebar-*.bak"))
        self.assertEqual(sidebar.reconcile_owner(team)[0], 0)
        self.assertEqual(list(self.root.glob("sidebar-*.bak")), backups)
        team.api.reader.rows.assert_not_called()
        team.api.reader.read.assert_not_called()
        hire("next")
        self.assertEqual(sidebar.reconcile_owner(team)[0], 1)
        self.assertEqual(set(state()[sidebar.ASSIGN]), {"deputy", "next"})
        put(sidebar.HOSTS, {"deputy": "local"})
        self.assertEqual(sidebar.reconcile_owner(team)[0], 1)
        self.assertEqual(state()[sidebar.HOSTS]["next"], "local")
        self.desktop.return_value = False
        with patch("sidebar._desktop_db", side_effect=AssertionError):
            self.assertEqual(sidebar.reconcile_owner(team)[0], 0)

    def test_owner_repair_respects_deliberate_moves_and_retired_members(self):
        team, hire, put, state = self.sidebar_fixture()
        for mid in ("moved", "none", "custom", "other", "off", "old", "visitor", "bad", "new"):
            hire(mid)
        t = team.get()
        t["revoked"].append("owner:off")
        t["members"]["old"]["retired"] = True
        t["chats"]["owner:visitor"]["uid"] = "guest"
        t["chats"]["owner:bad"]["project"] = "unexpected"
        put("projectless-thread-ids", ["none"])
        put(sidebar.ASSIGN, {"moved": dict(projectKind="local", projectId="different")})
        put(sidebar.HOSTS, {"other": "remote"})
        sections = state()[sidebar.SECTIONS]
        sections["account"]["sections"].append(
            dict(name="private", itemKeys=["codex:thread:local:custom"])
        )
        put(sidebar.SECTIONS, sections)
        expected = state()
        expected[sidebar.ASSIGN]["new"] = dict(projectKind="local", projectId="p")
        expected[sidebar.HOSTS]["new"] = "local"
        self.assertEqual(sidebar.reconcile_owner(team)[0], 1)
        self.assertEqual(state(), expected)

    def test_recheck_moves_and_revocation_after_remote_read(self):
        team, hire, put, state = self.sidebar_fixture()
        cid = hire("new")
        read = team.api.reader.read.side_effect

        def changed(c, full):
            put("projectless-thread-ids", ["new"])
            return read(c, full)

        team.api.reader.read.side_effect = changed
        self.assertEqual(sidebar.reconcile_owner(team)[0], 0)
        put("projectless-thread-ids", [])

        def revoked(c, full):
            team.get()["revoked"].append(cid)
            return read(c, full)

        team.api.reader.read.side_effect = revoked
        self.assertEqual(sidebar.reconcile_owner(team)[0], 0)
        self.assertFalse(state()[sidebar.ASSIGN])
        self.assertFalse(list(self.root.glob("sidebar-*.bak")))

    def test_owner_watch_retries_unavailable_desktop(self):
        team, hire, put, state = self.sidebar_fixture()
        hire("new")
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        path = sidebar._desktop_db()
        with (
            patch("sidebar._desktop_db", side_effect=[sqlite3.OperationalError(), path, path]),
            self.assertLogs("sidebar"),
        ):
            sidebar.watch_owner(team, stop)
        self.assertEqual(state()[sidebar.HOSTS], {"new": "local"})

    def test_shutdown_during_check_cancels_write_and_next_read(self):
        team, hire, put, state = self.sidebar_fixture()
        hire("one")
        hire("two")
        stop = threading.Event()
        read = team.api.reader.read.side_effect

        def stop_now(c, full):
            stop.set()
            return read(c, full)

        team.api.reader.read.side_effect = stop_now
        sidebar.watch_owner(team, stop)
        self.assertFalse(state()[sidebar.ASSIGN])
        self.assertEqual(team.api.reader.read.call_count, 1)
        team.api.read.assert_not_called()

    def test_locked_desktop_is_retried_without_modifying_any_links(self):
        team, hire, put, state = self.sidebar_fixture()
        hire("new")
        db = sqlite3.connect(sidebar._desktop_db())
        try:
            db.execute("BEGIN IMMEDIATE")
            with self.assertLogs("sidebar"):
                self.assertEqual(sidebar.reconcile_owner(team), (0, 1))
            self.assertFalse(state()[sidebar.ASSIGN])
        finally:
            db.close()
        self.assertEqual(sidebar.reconcile_owner(team), (1, 0))

    def test_group_project_label_requires_room_proof_and_keeps_the_group_prefix(self):
        from team import group_uid

        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh"))
        mid, binding, room = "agent", "v1", "oc_example"
        uid = group_uid(mid, binding, room)
        cid = uid + ":" + mid
        project = dict(id="server", name="群聊 · QA", root=self.guest.parent)
        person = dict(group=True, member=mid, binding=binding, room=room, name="QA")
        c = dict(uid=uid, group=True, member=mid, verifiedProfile="verified", project="server")
        state = dict(people={uid:person}, owners=[], revoked=[], viewNames={},
                     members={mid:{}}, apps={mid:dict(version=binding)}, chats={cid:c})
        data = {}
        def rpc(method, projectId, **changes):
            self.assertEqual(projectId, project["id"])
            if method == "project/update":
                project.update(changes)
            return {"project": dict(project, roots=[{"path": str(project["root"])}])}

        team = SimpleNamespace(get=lambda:state, api=SimpleNamespace(call=rpc),
                               s=SimpleNamespace(get=data.get, put=data.__setitem__))
        write = Mock(return_value={"changes": 0})
        def verify(team, channels, name_guard):
            self.assertEqual(channels, [cid])
            self.assertFalse(name_guard(dict(state, apps={mid:dict(version="other")})))
            return sidebar.sync_label(team, dict(project), uid, name_guard, write)

        with patch("sidebar.verified", side_effect=verify) as checked:
            def repair():
                sidebar.repair_saved_labels(team, [cid])
                return project["name"]

            self.assertEqual(repair(), "群聊 · QA")
            state["viewNames"][uid] = "Review"
            self.assertEqual(repair(), "群聊 · Review")
            state["viewNames"].clear()
            person["name"] = "New team"
            self.assertEqual(repair(), "群聊 · New team")
            project["name"] = "My own project"
            self.assertEqual(repair(), "My own project")
            checked.reset_mock()
            c["group"] = False
            repair()
            c["group"] = True
            person["room"] = "oc_different"
            repair()
            person["room"] = room
            state["apps"][mid]["version"] = "replaced"
            repair()
            checked.assert_not_called()

    def test_saved_teammate_label_survives_a_stale_desktop_write(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table settings(scope text, key text primary key, value text)")
        project = dict(id="remote", name="同事", root=self.guest.parent, threads=["original"])
        for key,value in {
            sidebar.PROJECTS: {}, sidebar.MAPPING: {"local": {"other":"existing"}},
            sidebar.ASSIGN: {}, sidebar.HOSTS: {}, sidebar.ORDER: [], "projectless-thread-ids": [],
            sidebar.SECTIONS: {"a":{"sections":[dict(name="班子",hostSectionIds={"local":"s"},itemKeys=[])]}},
        }.items():
            scope = "account" if key == sidebar.SECTIONS else "global"
            db.execute("insert into settings values (?,?,?)", (scope,key,sidebar.encode(value)))
        db.commit()
        backups = []
        def write(target,dry):
            return sidebar.sync(db,"local","s",[target],backups.append,dry=dry)
        pid, = write(project,False)["ids"]
        def projects():
            return json.loads(db.execute("select value from settings where key=?", (sidebar.PROJECTS,)).fetchone()[0])
        def set_title(value):
            data = projects()
            data[pid]["name"] = value
            with db:
                db.execute("update settings set value=? where key=?", (sidebar.encode(data),sidebar.PROJECTS))
        def rpc(method,projectId,**data):
            self.assertEqual(projectId,"remote")
            if method == "project/update":
                project.update(data)
            return {"project": dict(id=projectId, name=project["name"],roots=[dict(path=str(project["root"]))])}
        db_store = {}
        uid,mid,cid = "guest","agent","guest:agent"
        state = dict(people={uid:dict(name="同事",agent="sender")}, owners=[], revoked=[],
                     members={mid:{}}, apps={mid:dict(version="v1")},
                     chats={cid:dict(uid=uid,member=mid,verifiedProfile="verified",project="remote")})
        team = SimpleNamespace(get=lambda:state,api=SimpleNamespace(call=rpc),
                               s=SimpleNamespace(get=db_store.get,put=db_store.__setitem__))
        def linked(team,channels,name_guard):
            self.assertEqual(channels,[cid])
            self.assertFalse(name_guard(dict(state,revoked=[cid])))
            self.assertFalse(name_guard(dict(state,apps={mid:dict(version="v2")})))
            return sidebar.sync_label(team,dict(project),uid,name_guard,write)
        with patch("sidebar.verified",side_effect=linked),patch.dict(os.environ,BANZI_LANG="zh"):
            def repair():
                sidebar.repair_saved_labels(team,[cid])
                return projects()[pid]["name"]
            def preview():
                return sidebar.sync_label(team,dict(project),uid,lambda _:True,write,dry=True)
            self.assertEqual(repair(),"班友 01")
            state["people"][uid]["name"] = "示例昵称"
            self.assertEqual(repair(),"示例昵称")
            self.assertEqual(project["name"],"示例昵称")
            set_title("同事")
            self.assertEqual(repair(),"示例昵称")
            count = len(backups)
            self.assertEqual(repair(),"示例昵称")
            self.assertEqual(len(backups),count)
            state["viewNames"] = {uid:"业务备注"}
            self.assertEqual(repair(),"业务备注")
            self.assertEqual(project["name"],"业务备注")
            state["people"][uid]["name"] = "新昵称"
            self.assertEqual(repair(),"业务备注")
            set_title("同事")
            self.assertEqual(repair(),"业务备注")
            state["viewNames"][uid] = "新的备注"
            self.assertEqual(repair(),"新的备注")
            # A desktop flush after the new marker was committed can still
            # restore a retired alias or a nickname from before the rename.
            marker = "sidebar:label:remote"
            state["viewNames"][uid] = "新  备注 A"
            self.assertEqual(repair(),"新  备注 A")
            self.assertNotIn("业务备注", sidebar.encode(db_store[marker]))
            self.assertNotIn("示例昵称", sidebar.encode(db_store[marker]))
            set_title("业务备注")
            before = (sidebar.encode(db_store),len(backups),project["name"])
            self.assertEqual(preview()["changes"],1)
            self.assertEqual(projects()[pid]["name"],"业务备注")
            self.assertEqual(before,(sidebar.encode(db_store),len(backups),project["name"]))
            self.assertEqual(repair(),"新  备注 A")
            project["name"] = "示例昵称"
            self.assertEqual(preview()["changes"],1)
            self.assertEqual(project["name"],"示例昵称")
            self.assertEqual(repair(),"新  备注 A")
            self.assertEqual(project["name"],"新  备注 A")
            self.assertEqual(preview()["changes"],0)
            set_title("新 备注 A")  # deliberate custom spelling
            self.assertEqual(repair(),"新 备注 A")
            set_title("新  备注 A")
            state["viewNames"].clear()
            self.assertEqual(repair(),"新昵称")
            set_title("新  备注 A")
            self.assertEqual(repair(),"新昵称")
            # Old markers contain one verified nickname but no history.
            db_store[marker] = dict(uid=uid,name="旧备注",alias=True,nickname="旧 昵称")
            project["name"] = "旧备注"
            set_title("旧 昵称")
            self.assertEqual(repair(),"新昵称")
            set_title("旧 昵称")
            self.assertEqual(repair(),"新昵称")
            foreign = sidebar._title_digest("different-project", uid, "无关标题")
            db_store[marker]["retired"].append(foreign)
            set_title("无关标题")
            self.assertEqual(repair(),"无关标题")
            set_title("新昵称")
            # Missing assignment belongs to ordinary sync, not to name repair.
            with db:
                db.execute("update settings set value='{}' where key=?", (sidebar.HOSTS,))
            state["viewNames"][uid] = "待关联"
            self.assertEqual(sidebar.repair_saved_labels(team,[cid]),[cid])
            self.assertEqual(project["name"],"新昵称")
            write(project,False)
            self.assertEqual(sidebar.repair_saved_labels(team,[cid]),[])
            self.assertEqual(projects()[pid]["name"],"待关联")
            # A failing local commit must not mark the remote-only change as done.
            state["viewNames"][uid] = "  另一个 备注  "
            def fail_commit(target,dry):
                if not dry:
                    raise sidebar.LayoutError
                return write(target,True)
            with self.assertRaises(sidebar.LayoutError):
                sidebar.sync_label(team,dict(project),uid,lambda _:True,fail_commit)
            self.assertEqual(project["name"],"另一个 备注")
            self.assertEqual(db_store[marker]["name"],"待关联")
            self.assertEqual(repair(),"另一个 备注")
            self.assertEqual(db_store[marker]["name"],"另一个 备注")
            state["viewNames"][uid] = "   "
            self.assertEqual(repair(),"新昵称")
            state["viewNames"].clear()
            state["people"][uid]["name"] = "示例昵称"
            self.assertEqual(repair(),"示例昵称")
            state["viewNames"] = {uid:"临时备注"}
            self.assertEqual(repair(),"临时备注")
            state["people"][uid]["name"] = ""
            state["viewNames"].clear()
            self.assertEqual(repair(),"示例昵称")
            project["name"] = "同事"
            set_title("同事")
            self.assertEqual(repair(),"示例昵称")
            set_title("自定标题")
            self.assertEqual(repair(),"自定标题")
            set_title("同事")
            state["revoked"] = [cid]
            self.assertEqual(repair(),"同事")

    def test_latest_desktop_settings_before_image_heavy_history(self):
        path = self.root / "rollout.jsonl"
        header = b'{"type":"event_msg","payload":{"type":"thread_settings_applied","thread_settings":'
        path.write_bytes(
            header + b'{"id":"old"}}}\n' + header + b'{"id":"current"}}}\n'
            + b'{"type":"response_item","payload":{"data":"' + b'x' * (5 << 20) + b'"}}\n'
            + b'{"type":"response_item","payload":{"type":"thread_settings_applied","thread_settings":{}}}\n'
        )
        self.assertEqual(native.latest_desktop_settings(path), {"id": "current"})

    def test_relocated_desktop_guest_session_and_visualizations(self):
        home = self.root / "fake-home"
        self.enterContext(patch.object(Path, "home", return_value=home))
        p = isolation.profile(self.guest, [self.shared])
        uid, member = self.guest.parent.name, self.guest.name
        chat = dict(uid=uid, member=member, cid=uid + ":" + member, cwd=str(self.guest),
                    thread="original", project="example", verifiedProfile=p["name"])
        sessions = home / ".codex/sessions"
        visual = home / ".codex/visualizations"
        store = self.root / "new-storage"
        log = sessions / "2026/02/20/rollout-original.jsonl"
        viz = visual / "2026/02/20/original"
        for d in (sessions, visual, store / "sessions/2026/02/20",
                  store / "visualizations/2026/02/20/original"):
            d.mkdir(parents=True)
        real_resolve = Path.resolve
        def mapped(path, *args, **kwargs):
            for base in (sessions, visual):
                if path.is_relative_to(base):
                    path = store / base.name / path.relative_to(base)
                    break
            return real_resolve(path, *args, **kwargs)
        self.enterContext(patch.object(Path, "resolve", mapped))
        entries = [dict(path=dict(type="special", value={"kind": "minimal"}), access="read")]
        for path, access in [(self.guest, "write"), (self.guest / ".codex", "deny"),
                             (self.guest / ".agents", "read"), (self.guest / "AGENTS.md", "read"),
                             (self.shared, "read")]:
            entries.append(dict(path=dict(type="path", path=str(path)), access=access))
        entries.append(dict(path=dict(type="path", path=str(viz)), access="write"))
        meta = dict(active_permission_profile=dict(id=":workspace"), cwd=chat["cwd"],
                    approval_policy=native.thread_permissions(chat, True)["approvalPolicy"],
                    approvals_reviewer="auto_review",
                    permission_profile=dict(network="restricted",
                                            file_system=dict(type="restricted", entries=entries)),
                    runtime_workspace_roots=[str(self.guest), str(viz)])
        thread = dict(id=chat["thread"], cwd=chat["cwd"], projectId=chat["project"],
                      path=str(log.resolve()))
        def save(**changes):
            log.resolve().write_text(json.dumps(dict(type="event_msg", payload=dict(
                type="thread_settings_applied", thread_settings=dict(meta, **changes)
            ))) + "\n", encoding="utf8")
        save()
        proof = native.desktop_proof(chat, thread, p)
        self.assertTrue(proof)
        self.assertEqual(proof, native.desktop_proof(chat, dict(thread, path=str(log)), p))
        api = native.Native(self.guest, True, p)
        api.reader.read = Mock(return_value=thread)
        api.reader.call = Mock(return_value={"queuedSubmission": {
            "id": "example", "clientUserMessageId": "client"}})
        payload = [dict(type="text", text="【飞书】fixture")]
        self.assertEqual(api._enqueue(chat, payload, "client"), ("example", "已入原队列"))
        api.reader.call.assert_called_once()
        entries[-1]["path"]["path"] = str(viz.resolve())
        save(runtime_workspace_roots=[str(self.guest), str(viz.resolve())])
        self.assertTrue(native.desktop_proof(chat, thread, p))
        save(runtime_workspace_roots=[str(self.guest), str(viz.with_name("another"))])
        with self.assertRaises(native.Busy):
            api._enqueue(chat, payload, "client")
        save()
        other = store / "outside" / log.name
        other.parent.mkdir()
        other.write_bytes(log.resolve().read_bytes())
        self.assertIsNone(native.desktop_proof(chat, dict(thread, path=str(other)), p))
        with patch.object(Path, "resolve", lambda path, *a, **kw:
                          other if path == log else mapped(path, *a, **kw)):
            self.assertIsNone(native.desktop_proof(chat, dict(thread, path=str(log)), p))
        save(approval_policy="never")
        self.assertIsNone(native.desktop_proof(chat, thread, p))
        api.reader.call.assert_called_once()

    def test_guest_queue_requires_matching_saved_proof(self):
        p = isolation.profile(self.guest, [self.shared])
        chat = dict(
            uid=self.guest.parent.name,
            member=self.guest.name,
            cid=self.guest.parent.name + ":" + self.guest.name,
            cwd=str(self.guest),
            thread="thread",
            verifiedProfile=p["name"],
        )
        api = native.Native(self.guest, True, dict(p, desktopProof="workspace:saved"))
        api.reader.read = Mock(return_value={})
        api.reader.call = Mock(
            return_value={
                "queuedSubmission": {"id": "q", "clientUserMessageId": "client"}
            }
        )
        payload = [dict(type="text", text="【飞书】hello")]
        with patch("native.desktop_proof", return_value="other") as proof:
            with self.assertRaises(native.Busy):
                api._enqueue(chat, payload, "client")
            proof.return_value = "workspace:saved"
            self.assertEqual(api._enqueue(chat, payload, "client"), ("q", "已入原队列"))
            self.desktop.return_value = False
            with self.assertRaises(native.Busy):
                api._enqueue(chat, payload, "client")
        api.reader.call.assert_called_once()

    def test_verified_dm_and_room_pin_the_active_turn_and_steer_their_exact_queue_row(self):
        profile = isolation.profile(self.guest, [self.shared])
        uid, mid = self.guest.parent.name, self.guest.name
        for group in (False, True):
            with self.subTest(group=group):
                c = dict(uid=uid, member=mid, cid=uid + ":" + mid, project="original",
                         cwd=str(self.guest), thread="thread", group=group,
                         verifiedProfile=profile["name"])
                api = native.Native(self.guest, True, dict(profile, desktopProof="workspace:verified"))
                payload = [dict(type="text", text="【飞书】test")]
                item = dict(id="q", clientUserMessageId="client", input=payload)
                turn = dict(id="active", status="inProgress")
                api.reader.read = Mock(return_value=dict(name="Example", turns=[turn]))
                api.reader.rows = Mock(return_value=[item])
                api.reader.call = Mock(side_effect=[dict(data=[turn]), dict(queuedSubmission=item)])
                self.run.reset_mock()
                self.run.side_effect = None
                self.run.return_value = subprocess.CompletedProcess([], 0, stdout=b"invoked")
                with (patch("native.desktop_proof", return_value="workspace:verified") as proof,
                      patch.object(native.os, "name", "nt"), patch.object(native, "Path", type(self.root))):
                    pins = []
                    self.assertEqual(api._enqueue(c, payload, "client", pin_target=pins.append),
                                     ("q", "已入原队列"))
                    self.assertEqual(pins, ["active"])
                    args = ("Example", "q", "client", "active", ["【飞书】test"])
                    for change in (dict(cid="owner:" + mid), dict(verifiedProfile="other"),
                                   dict(cwd=str(self.owner))):
                        with self.assertRaises(native.Busy):
                            api.desktop_steer(dict(c, **change), *args)
                    self.assertFalse(api.desktop_steer(c, *args[:3], "other", args[-1]))
                    proof.return_value = "workspace:other"
                    with self.assertRaises(native.Busy):
                        api.desktop_steer(c, *args)
                    self.run.assert_not_called()
                    proof.return_value = "workspace:verified"
                    self.assertTrue(api.desktop_steer(c, *args))
                    self.run.assert_called_once()
                    self.assertEqual([call.args[0] for call in api.reader.call.call_args_list],
                                     ["thread/turns/list", "thread/queue/add"])

    def test_desktop_queue_only_invokes_exact_feishu_row(self):
        api = native.Native(self.workspace)
        chat = dict(uid="owner", member="deputy", cid="owner:deputy", thread="t")
        api.reader.read = Mock(
            return_value=dict(name="test", turns=[dict(id="turn", status="inProgress")])
        )
        data = dict(
            id="queue",
            clientUserMessageId="only",
            input=[dict(type="text", text="【飞书】test")],
        )
        api.reader.rows = Mock(return_value=[data])
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 0, stdout=b"invoked")
        with (
            patch.object(native.os, "name", "nt"),
            patch.object(native, "Path", type(self.root)),
        ):
            args = (chat, "test", "queue", "only", "turn")
            self.assertFalse(api.desktop_steer(*args, ["【飞书】different"]))
            self.assertTrue(api.desktop_steer(*args, ["【飞书】test"]))
            self.desktop.return_value = False
            self.assertFalse(api.desktop_steer(*args, ["【飞书】test"]))
        self.run.assert_called_once()

    def _desktop_batch(self, *channels, invisible=False):
        api = Mock()
        team = Team(
            self.workspace, api=api, codec=SimpleNamespace(protect=bytes, unprotect=bytes)
        )
        self.addCleanup(team.s.db.close)
        chat = dict(
            uid="owner", member="deputy", cid="owner:deputy", thread="t",
            cwd=str(self.owner), project="p",
        )
        state = team.get()
        state["members"]["deputy"] = dict(id="deputy", name="Test", ready=True)
        state["chats"][chat["cid"]] = chat
        state["apps"]["deputy"] = dict(version="v")
        team.save(state)
        turn = dict(id="active", status="interrupted", completedAt=None, items=[])
        api.read.return_value = dict(name="Test", turns=[turn])
        api.send.return_value = ("queued", "已入原队列")
        api.desktop_steer.return_value = True
        if invisible:
            api.desktop_steer.side_effect = native.GuidePending("no-document")
        d = messages.Dispatcher(team)
        d.check = lambda _: True
        for n, channel in enumerate(channels):
            origin = None
            if channel == "飞书":
                origin = dict(person="owner", version="v", chat="chat", message=str(n),
                              **{"from": "sender"})
            d.accept(chat, str(n), f"note {n}", via=channel, origin=origin)
        d.pump(chat["cid"])
        api.send.assert_called_once()
        _, _, payload, client = api.send.call_args.args
        expected = [f"【{channel}】note {i}" for i, channel in enumerate(channels)]
        self.assertEqual([item["text"] for item in payload], expected)
        d.pump(chat["cid"])
        api.desktop_steer.assert_called_once_with(chat, "Test", "queued", client, "active", expected)
        return d, api, chat, turn, client, payload

    def test_desktop_web_guide_waits_for_a_matching_turn_item(self):
        d, api, chat, turn, client, payload = self._desktop_batch("web")
        turn["items"].append(dict(type="userMessage", clientId="another", content=payload))
        d.pump(chat["cid"])
        (waiting,) = d.batch()
        self.assertFalse(waiting.get("guided") or waiting.get("turn"))
        turn["items"].append(dict(type="userMessage", clientId=client, content=payload))
        d.pump(chat["cid"])
        (accepted,) = d.batch()
        self.assertTrue(accepted["guided"])
        self.assertEqual(accepted["turn"], "active")
        api.send.assert_called_once()
        api.desktop_steer.assert_called_once()

    def test_desktop_mixed_batch_never_steers_a_later_turn(self):
        d, api, chat, turn, *_ = self._desktop_batch("飞书", "web")
        turn.update(status="completed", completedAt=10)
        api.read.return_value["turns"].append(dict(id="next", status="inProgress", items=[]))
        with patch("messages.time.time", return_value=time.time() + 60):
            d.pump(chat["cid"])
        self.assertFalse(any(b.get("turn") or b.get("guided") for b in d.batch()))
        api.send.assert_called_once()
        api.desktop_steer.assert_called_once()

    def test_active_invisible_desktop_continues_only_after_confirmed_withdrawal(self):
        d, api, chat, turn, client, payload = self._desktop_batch("飞书", "web", invisible=True)
        cid = chat["cid"]
        with patch.object(type(api), "start_continuation", create=True, return_value="child") as start, \
             patch.object(type(api), "take_queued", create=True, return_value=True) as take, \
             patch("messages.time.time", return_value=time.time() + 3):
            d.pump(cid)
            take.assert_called_once()
            self.assertEqual(take.call_args.args[1:], (chat, "queued", client, payload, "active"))
            start.assert_called_once()
            self.assertEqual(start.call_args.args[1:], (chat, client, "active"))
            self.assertTrue(all(b["status"] == "排队" and "queue_id" not in b for b in d.batch()))
            # Simulate a clean restart before the new writer sees the batch.
            d = messages.Dispatcher(d.team)
            d.check = lambda _: True
            api.send.return_value = ("child-turn", "已提交")
            d.pump(cid)
            self.assertEqual(api.send.call_count, 2)
            target = api.send.call_args.args[1]
            self.assertEqual(target, dict(chat, thread="child", continuedFrom="t"))
            self.assertEqual(api.send.call_args.args[2], payload)
            self.assertTrue(all(b["thread"] == "t" and b["executionThread"] == "child"
                                and not b.get("continuedInput") for b in d.batch()))
            self.assertIsNone(turn["completedAt"])

    def test_no_second_writer_on_lost_withdrawal_or_consumed_item(self):
        d, api, chat, turn, client, payload = self._desktop_batch("飞书", invisible=True)
        with patch.object(type(api), "start_continuation", create=True) as start, \
             patch.object(type(api), "take_queued", create=True, side_effect=native.Unknown()) as take:
            for seconds in (3, 30):
                with patch("messages.time.time", return_value=time.time() + seconds):
                    d.pump(chat["cid"])
            take.assert_called_once()
            start.assert_not_called()
            api.send.assert_called_once()
            turn["items"].append(dict(type="userMessage", clientId=client, content=payload))
            d.pump(chat["cid"])
            self.assertEqual(d.batch()[0]["turn"], "active")

    def test_invisible_desktop_can_release_the_original_queue_after_an_hour(self):
        d, api, chat, turn, client, payload = self._desktop_batch("飞书", "web")
        api.desktop_steer.side_effect = native.GuidePending("no-document")
        now = time.time()
        with patch("messages.time.time", return_value=now + 15):
            d.pump(chat["cid"])
        self.assertTrue(any(b.get("guideReason") == "no-document" for b in d.batch()))
        turn.update(status="completed", completedAt=now + 4500)
        d = messages.Dispatcher(d.team)
        d.check = lambda _: False
        with patch.object(type(api), "resume_queued", create=True) as resume, \
             patch("messages.time.time", return_value=now + 4510):
            d.pump(chat["cid"])
            resume.assert_not_called()
            d.check = lambda _: True
            d.pump(chat["cid"])
            d.pump(chat["cid"])
            resume.assert_called_once()
            self.assertEqual(resume.call_args.args[1:], (chat, "queued", client, payload))
            self.assertTrue(all(b["status"] == "核实中" for b in d.batch()))
            next_turn = dict(id="accepted", status="inProgress", items=[
                dict(type="userMessage", clientId=client, content=payload)])
            api.read.return_value["turns"].append(next_turn)
            d.pump(chat["cid"])
            self.assertTrue(all(b.get("turn") == "accepted" for b in d.batch()))
            self.assertTrue(all("queue_text" not in b for b in d.batch()))
        api.send.assert_called_once()
        self.assertEqual(api.desktop_steer.call_count, 2)

    def test_an_unconsumed_native_item_stays_unique_until_its_turn_arrives(self):
        d, api, chat, turn, client, payload = self._desktop_batch("飞书")
        d.accept(chat, "next", "follow up", via="web")
        d.pump(chat["cid"])
        api.send.assert_called_once()
        self.assertEqual(sorted(b["status"] for b in d.batch()), sorted(["排队", "核实中"]))
        turn["items"].append(dict(type="userMessage", clientId=client, content=payload))
        api.send.return_value = ("active", "插话")
        d.pump(chat["cid"])
        self.assertEqual(api.send.call_count, 2)
        self.assertEqual(api.send.call_args.args[2][0]["text"], "【web】follow up")

    def test_mixed_queue_confirms_both_from_one_matching_receipt(self):
        d, api, chat, turn, client, payload = self._desktop_batch("web", "飞书")
        self.assertEqual(len(d.batch()), 2)
        self.assertTrue(all(b.get("targetTurn") == turn["id"] for b in d.batch()))
        turn["items"].append(dict(type="userMessage", clientId=client, content=payload))
        d.pump(chat["cid"])
        self.assertTrue(all(b.get("guided") and b.get("turn") == turn["id"] for b in d.batch()))
        api.send.assert_called_once()
        api.desktop_steer.assert_called_once()

    def test_desktop_queue_pins_the_original_turn_before_add(self):
        chat = dict(uid="owner", member="deputy", cid="owner:deputy", thread="t")
        payload = [dict(type="text", text="【web】note")]
        for data, expected in (
            ([dict(id="one", status="interrupted", completedAt=None)], "one"),
            ([dict(id="one", status="inProgress")], "one"),
            ([dict(id="one", status="completed", completedAt=7)], None),
            ([dict(id="one", status="interrupted")], None),
            ([], None),
        ):
            with self.subTest(data=data):
                api = native.Native(self.workspace)
                source = Mock()
                source.send.side_effect = native.OtherWriter("thread/resume")
                api._connect = Mock(return_value=source)
                api.reader.read = Mock(return_value={})
                pins = []

                def request(method, **kw):
                    self.assertEqual(kw["threadId"], "t")
                    if method == "thread/turns/list":
                        self.assertEqual((kw["limit"], kw["sortDirection"]), (1, "desc"))
                        return dict(data=data)
                    self.assertEqual(method, "thread/queue/add")
                    self.assertEqual(pins, [expected])
                    return dict(queuedSubmission=dict(id="q", clientUserMessageId="id"))

                api.reader.call = request
                self.assertEqual(api.send_channel({}, chat, payload, "id", pins.append),
                                 ("q", "已入原队列"))
                source.close.assert_called_once()

    def test_desktop_web_and_mixed_queue_require_exact_messages_and_active_turn(self):
        api = native.Native(self.workspace)
        chat = dict(uid="owner", member="deputy", cid="owner:deputy", thread="t")
        turn = dict(id="turn", status="inProgress")
        api.reader.read = Mock(return_value=dict(name="Test", turns=[turn]))
        row = dict(id="queued", clientUserMessageId="client")
        api.reader.rows = Mock(return_value=[row])
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 0, stdout=b"invoked")

        def invoke(*texts, target="turn"):
            return api.desktop_steer(chat, "Test", "queued", "client", target, list(texts))

        web, feishu = "【web】note", "【飞书】more"
        with patch.object(native.os, "name", "nt"), patch.object(native, "Path", type(self.root)):
            for texts in ((web,), (web, feishu), (feishu, web)):
                row["input"] = [dict(type="text", text=t) for t in texts]
                self.assertTrue(invoke(*texts))
            self.assertEqual(self.run.call_count, 3)
            self.run.reset_mock()
            self.assertFalse(invoke(web, feishu))
            self.assertFalse(invoke(feishu, web, target="another"))
            self.assertFalse(invoke(feishu, web + " changed"))
            for invalid in (dict(type="image", text=web), dict(type="text", text="【协作】note"),
                            dict(type="text", text=None), {}):
                row["input"] = [dict(type="text", text=web), invalid]
                self.assertFalse(invoke(web, invalid.get("text")))
            prefix = web + "x" * 80
            row["input"] = [dict(type="text", text=prefix + "A")]
            api.reader.rows.return_value.append(dict(
                id="other", clientUserMessageId="other", input=[dict(type="text", text=prefix + "B")]
            ))
            self.assertFalse(invoke(prefix + "A"))
            self.run.assert_not_called()

    def test_reopening_a_legacy_guest_does_not_register_saved_tool_definitions(self):
        team = Team(self.workspace, api=Mock(), codec=SimpleNamespace(protect=bytes, unprotect=bytes))
        self.addCleanup(team.s.db.close)
        team.mockapi = None
        profile = isolation.profile(self.guest, [self.shared])
        old = ("ego_browser", "banziapi", "banziread")
        profile.update(browser={"name": "legacy"}, desktopTools={
            name: {"command": "unused-old-command"} for name in old
        })
        uid, mid = self.guest.parent.name, self.guest.name
        chat = dict(uid=uid, member=mid, cid=uid + ":" + mid, cwd=str(self.guest),
                    thread="original", project="example", verifiedProfile=profile["name"])
        slot = "isolate:" + chat["cid"]
        team.s.put(slot, profile)
        with patch("team.is_guest_enabled", return_value=True):
            api = team.client(chat)
            self.assertIs(team.client(chat), api)
        self.assertNotIn("desktopTools", api.profile)
        self.assertNotIn("browser", api.profile)
        self.assertEqual(team.s.get(slot), profile)
        self.assertEqual(api.profile["name"], chat["verifiedProfile"])
        self.spawn.assert_not_called()

    def test_old_proxy_commands_never_reach_a_new_dm_or_group_writer(self):
        profile = isolation.profile(self.guest, [self.shared])
        profile["desktopTools"] = {
            name: {"command": "unused-old-command"} for name in ("ego_browser", "banziapi", "banziread")
        }
        for group in (False, True):
            with self.subTest(group=group), patch("native.codex_executable", return_value="mock-codex"), \
                    patch("native.threading.Thread"):
                conn = native._Connection(self.guest, True, profile)
                conn.call = Mock(return_value={})
                conn._write = Mock()
                conn.start()
                chat = dict(uid=self.guest.parent.name, cwd=str(self.guest), group=group,
                            verifiedProfile=profile["name"])
                config = conn.config(dict(model="example", effort="high"), chat)
                self.assertNotIn("mcp_servers", config["config"])
                self.assertNotIn("unused-old-command", str(self.spawn.call_args))
                self.assertEqual(config["runtimeWorkspaceRoots"], [str(self.guest)])
                self.assertFalse(config["config"]["memories.use_memories"])

    def test_reconcile_existing_guest_before_first_message(self):
        team = Mock(mockapi=False, lock=threading.RLock())
        team.check_path.return_value = self.root
        (self.root / ".codex").mkdir(exist_ok=True)
        (self.root / ".codex/config.toml").touch()
        c = dict(member="m", uid="u", verifiedProfile="profile", thread="a")
        member = dict(ready=True)
        team.get.return_value = dict(
            members={"m": member}, revoked=["revoked"],
            chats={"ok": c, "revoked": c, "owner": dict(c, uid="owner")},
        )
        with patch.object(extensions, "refresh_tools") as install:
            receipt = install.return_value
            receipt.changed = True
            extensions.refresh_guest_connectors(team)
            install.assert_called_once_with(team, c)
            team.guide.assert_called_once_with(member, c, refresh_only=True)
            receipt.changed = False
            extensions.refresh_guest_connectors(team)
            team.guide.assert_called_once()
            receipt.changed = True
            team.guide.side_effect = ValueError()
            with self.assertLogs(extensions.__name__, "WARNING"):
                extensions.refresh_guest_connectors(team)
            receipt.rollback.assert_called_once()

    def test_incomplete_binding_cannot_break_other_dispatches(self):
        d = messages.Dispatcher(Mock())
        c = dict(uid="owner", cid="owner:example", member="example", thread="t")
        t = dict(chats={c["cid"]: c}, revoked=[], members={"example": {}}, apps={})
        origin = {"person": "owner", "chat": "chat", "from": "sender", "version": "v"}
        job = dict(cid=c["cid"], via="飞书", thread=c["thread"], origin=origin)
        t["apps"]["example"] = {"app": None}
        self.assertFalse(d.valid(t, job))
        t["apps"]["example"]["version"] = "v"
        self.desktop.return_value = False
        for app in (None, {}, {"user_info": None}, {"user_info": {"open_id": "other"}}):
            t["apps"]["example"]["app"] = app
            self.assertFalse(d.valid(t, job))
        t["apps"]["example"]["app"] = {"user_info": {"open_id": "sender"}}
        self.assertTrue(d.valid(t, job))

    def test_verified_followup_hidden_only_with_matching_source(self):
        c = dict(
            member=self.guest.name,
            uid=self.guest.parent.name,
            thread="t",
            cwd=str(self.guest),
            cid="guest:worker",
        )
        team = Mock()
        team.get.return_value = dict(chats={c["cid"]: c})
        followup = dict(
            parent="m",
            chat="chat",
            state="飞书已接受",
            receipt="ack",
            text="corrected",
            deliveredAt=120,
            sourceTurn="source",
            sourceClient="original",
        )
        job = dict(
            via="飞书",
            id="m",
            thread="t",
            turn="first",
            origin=dict(message="m", chat="chat"),
            status="飞书已接受",
            followup=followup,
        )

        def final(text):
            return dict(type="agentMessage", phase="final_answer", text=text)

        first = dict(id="first", status="completed", items=[final("initial")])
        second = dict(
            id="source",
            status="completed",
            items=[
                dict(
                    type="userMessage",
                    clientId="original",
                    content=[dict(type="text", text="check")],
                ),
                final("corrected"),
            ],
        )
        team.api.read.return_value = dict(turns=[first, second])
        d = messages.Dispatcher(team)
        d.batch = Mock(return_value=[job])

        def answers():
            return [v["text"] for v in d.history(c, owner_view=True)]

        self.assertEqual(answers(), ["initial", "corrected"])
        followup["sourceClient"] = "unrelated"
        self.assertEqual(answers(), ["initial", "corrected", "check", "corrected"])

    def test_same_management_plan_does_not_repeat_on_restart(self):
        team = Team(
            self.workspace,
            api=Mock(),
            codec=SimpleNamespace(protect=bytes, unprotect=bytes),
        )
        self.addCleanup(team.s.db.close)
        c = dict(
            uid="owner",
            member="deputy",
            cid="owner:deputy",
            thread="t",
            cwd=str(self.owner),
        )
        t = team.get()
        t["members"]["deputy"] = {}
        t["chats"][c["cid"]] = c
        team.save(t)
        d = messages.Dispatcher(team)
        d.accept(c, "incoming", "组建团队")
        (b,) = d.batch()
        b["turn"] = "turn"
        team.s.put(b["id"], b)
        turn = dict(
            id="turn",
            items=[dict(type="agentMessage", text=deputy.OPEN + "{}" + deputy.CLOSE)],
        )
        with (
            patch("deputy.parse_plan", return_value={}),
            patch("deputy.prepare", return_value=[("hire", "Test", {}, [])]),
            patch.object(team, "hire", return_value="new") as hire,
            patch("deputy.summary", return_value="added"),
        ):
            first = d.resolve_plan(c, turn, [b])
            again = messages.Dispatcher(team).resolve_plan(c, turn, [b])
        self.assertEqual(first, again)
        self.assertIn("added", first)
        hire.assert_called_once()


class OwnerSteering(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("settings.desktop", return_value=True))
        self.api = Mock()
        self.team = Team(root, api=self.api, codec=SimpleNamespace(protect=bytes, unprotect=bytes))
        self.addCleanup(self.team.s.db.close)
        self.d = messages.Dispatcher(self.team)
        path = root / "项目" / "班长" / "worker"
        path.mkdir(parents=True)
        self.folder = path / ".banzi-help"
        self.c = dict(uid="owner", cid="owner:worker", member="worker", cwd=str(path),
                      project="p", thread="base")
        t = self.team.get()
        t["members"]["worker"] = dict(id="worker", ready=True, name="Example", role="Tester")
        t["chats"]["owner:worker"] = self.c
        t["apps"]["worker"] = dict(version="v")
        self.team.save(t)
        self.d.accept(self.c, "original", "check")
        self.b, = self.d.batch()
        self.b.update(client="client", status="已提交", routed=True, turn="live")
        self.team.s.put(self.b["id"], self.b)
        self.writer = SimpleNamespace(resumed="base", turn="live", started="live", completed=None,
                                      collaboration=None, proc=SimpleNamespace(poll=lambda: None))
        self.api.writers = {"base": self.writer}
        self.api.steer_channel.return_value = ("live", "插话")

    def scan(self):
        self.d.help.scan()
        for _ in range(300):
            if not self.d.help.steering:
                break
            time.sleep(.01)
        self.assertFalse(self.d.help.steering)
        return json.loads((self.folder / "directory.json").read_text("utf8"))

    def message(self, tag, delta=None):
        data = dict(scope=self.directory["scope"], turn=self.directory["steerTurn"], text="pause here")
        data.update(delta or {})
        (self.folder / f"steer-{tag}.json").write_text(json.dumps(data), encoding="utf8")
        self.scan()
        return json.loads((self.folder / f"receipt-{tag}.json").read_text("utf8"))["status"]

    def test_one_owner_turn_across_clients_and_restart(self):
        self.team.s.put("msg:extra", dict(self.b, id="msg:extra", status="插话", client="another"))
        self.directory = self.scan()
        self.assertEqual(self.message("owner_note_001"), "received")
        self.api.steer_channel.assert_called_once()
        m, c, payload, client, turn = self.api.steer_channel.call_args.args
        self.assertEqual((m["id"], c, turn), ("worker", self.c, "live"))
        self.assertEqual(payload, [dict(type="text", text="【Codex补充】pause here", text_elements=[])])
        self.assertTrue(client)
        (self.folder / "receipt-owner_note_001.json").unlink()
        self.d = messages.Dispatcher(self.team)
        self.scan()
        self.assertEqual(self.message("owner_note_001", dict(text="replace")), "failed")
        self.api.steer_channel.assert_called_once()
        self.assertEqual(len(self.d.batch()), 2)
        self.api.send.assert_not_called()

    def test_no_ambiguous_stale_or_privileged_update(self):
        self.directory = self.scan()
        for change in (dict(turn="other"), dict(plan={"request": "test"}), dict(via="复盘"),
                       dict(baseThread="other"), dict(dialog="other"), dict(executionThread="other"),
                       dict(status="核实中"), dict(origin={"group": True})):
            self.team.s.put(self.b["id"], dict(self.b, **change))
            self.assertNotIn("steerTurn", self.scan())
        self.team.s.put(self.b["id"], self.b)
        self.team.s.put("msg:extra", dict(self.b, id="msg:extra", turn="other"))
        self.assertNotIn("steerTurn", self.scan())
        self.assertEqual(self.message("owner_note_002"), "failed")
        self.team.s.put("msg:extra", dict(self.b, id="msg:extra", status="完成"))
        for idx, fields in enumerate((dict(to="other"), dict(scope="wrong"), dict(turn="wrong"),
                                      dict(text="<banzi-plan>{}</banzi-plan>"), dict(text=" "))):
            self.assertEqual(self.message(f"invalid_note_{idx}", fields), "failed")
        self.writer.completed = "live"
        self.assertNotIn("steerTurn", self.scan())
        self.assertEqual(self.message("owner_note_003"), "failed")
        self.api.steer_channel.assert_not_called()

    def test_dm_uses_verified_owner_and_physical_writer(self):
        class Channel:
            destination = Mock(return_value=("worker", object()))

            def access(self, b):
                raise AssertionError("Unexpected remote call")

        self.d.check = Channel().access
        self.b.update(via="飞书", origin={"person": "owner", "version": "v", "from": "alice", "chat": "dm"},
                      executionThread="continued")
        self.team.s.put(self.b["id"], self.b)
        slot, _ = messages.dialogs._continuations(self.team, self.c)
        self.team.s.put(slot, ["continued"])
        self.writer.resumed = "continued"
        self.api.writers = {"continued": self.writer}
        self.directory = self.scan()
        self.assertEqual(self.message("owner_note_004"), "received")
        self.assertEqual(self.api.steer_channel.call_args.args[1]["thread"], "continued")
        Channel.destination.return_value = None
        self.assertNotIn("steerTurn", self.scan())
        self.assertEqual(self.message("owner_note_005"), "failed")
        self.api.steer_channel.assert_called_once()

    def test_uncertain_receipt_does_not_retry_or_block_other_members(self):
        entered, release = threading.Event(), threading.Event()

        def wait(*args):
            entered.set()
            release.wait(3)
            raise native.Unknown()

        self.api.steer_channel.side_effect = wait
        self.directory = self.scan()
        request = dict(scope=self.directory["scope"], turn=self.directory["steerTurn"], text="stop")
        (self.folder / "steer-active_note_01.json").write_text(json.dumps(request), encoding="utf8")
        self.d.help.scan()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.team.s.lock.acquire(timeout=.2))
            self.team.s.lock.release()
            self.d.help.scan()
        finally:
            release.set()
        self.scan()
        self.d = messages.Dispatcher(self.team)
        self.scan()
        receipt = json.loads((self.folder / "receipt-active_note_01.json").read_text("utf8"))
        self.assertEqual(receipt, {"status": "uncertain"})
        self.api.steer_channel.assert_called_once()

    def test_live_switch_refreshes_old_guide_and_uses_original_writer(self):
        from tests.test_live_units import InFlightHandoff
        import team

        fixture = InFlightHandoff()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        case = fixture.case
        c = case.receive(1, who="owner")
        case.pump(c)
        original = case.current(c)["id"]
        folder = Path(c["cwd"])
        guide = folder / "AGENTS.md"
        old = team.TEAM_HELP[0].replace(team.OWNER_STEER[0] + "\n", "")
        guide.write_text("Keep this note.\n" + old + "\n", encoding="utf8")
        self.writer.resumed = c["thread"]
        self.writer.turn = self.writer.started = original
        api = case.team.mockapi
        api.writers = {c["thread"]: self.writer}
        api.steer_channel = Mock(return_value=(original, "插话"))
        old_helper = case.d._current_task().help
        fixture.switch()
        self.d = case.d._current_task()
        self.assertIsNot(self.d.help, old_helper)
        self.folder = folder / ".banzi-help"
        self.directory = self.scan()
        self.assertEqual(guide.read_text("utf8"), "Keep this note.\n" + team.TEAM_HELP[0] + "\n")
        with patch.object(self.d.help.team, "_refresh_help_guide", side_effect=AssertionError):
            self.assertEqual(self.message("live_steer_001"), "received")
        api.steer_channel.assert_called_once()
        self.assertEqual(api.steer_channel.call_args.args[-1], original)

    def test_guest_group_other_member_and_old_turn_cannot_use_owner_marker(self):
        self.directory = self.scan()
        t = self.team.get()
        for i, group in enumerate((False, True)):
            uid = str(i + 1) * 64
            path = self.team.root / "项目" / uid / "worker"
            path.mkdir(parents=True)
            t["people"][uid] = dict(name="Guest", group=group)
            cid = uid + ":worker"
            t["chats"][cid] = dict(self.c, uid=uid, cid=cid, cwd=str(path), thread=f"guest-{i}",
                                   group=group, verifiedProfile="test")
        self.team.save(t)
        self.scan()
        for c in t["chats"].values():
            if c["uid"] != "owner":
                folder = Path(c["cwd"]) / ".banzi-help"
                self.assertNotIn("steerTurn", json.loads((folder / "directory.json").read_text("utf8")))
                (folder / "steer-owner_note_006.json").write_text(json.dumps(dict(
                    scope=self.directory["scope"], turn=self.directory["steerTurn"], text="test"
                )), encoding="utf8")
        self.writer.turn = self.writer.started = "new-turn"
        self.team.s.put(self.b["id"], dict(self.b, turn="new-turn"))
        self.assertEqual(self.message("owner_note_007"), "failed")
        self.directory = self.scan()
        self.assertEqual(self.message("owner_note_008", dict(member="other")), "failed")
        self.writer.collaboration = ("prior", "other", "new-turn")
        self.assertNotIn("steerTurn", self.scan())
        self.api.steer_channel.assert_not_called()

    def test_busy_and_mismatched_ack_never_enqueue_or_redirect(self):
        self.directory = self.scan()
        self.api.steer_channel.side_effect = [native.Busy(), ("wrong", "插话")]
        self.assertEqual(self.message("owner_note_009"), "failed")
        self.assertEqual(self.message("owner_note_010"), "uncertain")
        self.d = messages.Dispatcher(self.team)
        self.scan()
        self.assertEqual(self.api.steer_channel.call_count, 2)
        self.assertEqual(self.d.batch(), [self.b])
        self.api.send.assert_not_called()
