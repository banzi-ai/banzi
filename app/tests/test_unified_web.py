"""Exercise both local web modes with synthetic state and in-memory requests."""

import io
import settings
import json
from email.message import Message
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from native import Rejected
from site_app import App, Handler, MANAGEMENT, main


def make_app(desktop):
    # Deliberately give both modes old credentials. The standalone server
    # must never honor the management credential, even if a key is present.
    state = {"token:owner": "old-owner", "token:management": "old-manager"}
    member = dict(
        id="deputy",
        name="Test",
        role="Deputy",
        kind="牛",
        avatar="01",
        model="test",
        effort="medium",
        duty="Team",
        ready=True,
        business={},
        environment="Existing profile",
    )
    team = SimpleNamespace(
        s=SimpleNamespace(get=state.get, put=Mock()),
        avatars=[],
        model_options=lambda: {"test": ["medium"]},
        available_skills=lambda: {},
        member=lambda t, mid: t["members"][mid],
        get=lambda: dict(
            members={"deputy": member},
            chats={"owner:deputy": {"cwd": "fixture"}},
            apps={},
        ),
    )
    with (
        patch("settings.desktop", return_value=desktop),
        patch("site_app.Bridge") as bridge,
        patch("site_app.Dispatcher") as dispatcher,
    ):
        bridge.return_value.info.return_value = dict(
            state="pending", bound=False, qr="dummy image", pending="proof"
        )
        dispatcher.return_value.accept.return_value = "queued"
        return App(team, 19191)


class WebModes(TestCase):
    def test_only_installed_owner_controls_update_preference(self):
        app = make_app(False)
        self.assertNotIn("autoUpdate", app.handle("owner", "members", {}))
        with self.assertRaises(Rejected):
            app.handle("owner", "auto-update", {"enabled": False})
        pref = app.update_preference = Mock(locked=False)
        pref.info.return_value = dict(enabled=True, locked=False)
        pref.set.return_value = dict(enabled=False, locked=False)
        self.assertTrue(app.handle("owner", "members", {})["autoUpdate"]["enabled"])
        for role, body in [(None, {"enabled": False}), ("owner", {"enabled": 1}),
                           ("owner", {"enabled": "false"}), ("owner", {}),
                           ("owner", {"enabled": True, "url": "x"})]:
            with self.assertRaises(Rejected):
                app.handle(role, "auto-update", body)
        self.assertFalse(app.handle("owner", "auto-update", {"enabled": False})["autoUpdate"]["enabled"])
        pref.set.assert_called_once_with(False)
        for desktop, demo in ((True, True), (False, True)):
            app = make_app(desktop)
            app.demo = demo
            app.update_preference = pref
            with self.assertRaises(Rejected):
                app.handle("owner", "auto-update", {"enabled": True})
        pref.set.assert_called_once()

    def test_silent_desktop_preferences_and_legacy_update_state(self):
        for desktop in (False, True):
            app = make_app(desktop)
            app.t.update_notice = dict(id="old", version="past", state="rollback")
            pref = app.update_preference = Mock(locked=False)
            pref.info.return_value = dict(enabled=True, locked=False)
            pref.set.return_value = dict(enabled=False, locked=False)
            rows = app.handle("owner", "members", {})
            self.assertNotIn("update", rows)
            self.assertTrue(rows["autoUpdate"]["enabled"])
            self.assertFalse(app.handle("owner", "auto-update", dict(enabled=False))["autoUpdate"]["enabled"])
            with self.assertRaises(Rejected):
                app.handle("management", "auto-update", dict(enabled=True))
            pref.set.assert_called_once_with(False)

    def test_page_parameters_and_legacy_history(self):
        app = make_app(False)
        app.d.history.return_value = ["legacy"]
        for size in (False, 0, 101, "40"):
            with self.assertRaises(Rejected):
                app.handle("owner","history",dict(mid="deputy",pageSize=size))
        for invalid in ({"known": []}, {"before": "x"*513}, {"known":"r","before":"b"}):
            with self.assertRaises(Rejected):
                app.handle("owner", "history", dict(mid="deputy",pageSize=40, **invalid))
        legacy = app.handle("owner","history",dict(mid="deputy"))
        self.assertEqual(legacy,dict(items=["legacy"]))
        app.d.history_page.return_value = dict(unchanged=True,revision="rev")
        result = app.handle("owner","history",dict(mid="deputy",pageSize=40,known="rev"))
        self.assertTrue(result["unchanged"])
        app.d.history_page.assert_called_once_with({"cwd":"fixture"},owner_view=False,page_size=40,before="",known="rev")

    def test_avatar_routes_for_old_and_new_tabs(self):
        desktop, standalone = make_app(True), make_app(False)
        catalog = json.loads((settings.BASE / "avatars.json").read_text("utf8"))
        desktop.t.avatars = standalone.t.avatars = catalog
        by_number = {a["no"]: a for a in catalog}

        def get(app, path):
            request = Handler.__new__(Handler)
            request.server = SimpleNamespace(app=app, server_port=app.port)
            request.path = "/avatars/" + path
            request.headers = Message()
            request.headers["Host"] = "127.0.0.1:" + str(app.port)
            request.reply = Mock()
            request.handle_call(False)
            return request.reply

        colors = {
            "牛": "bay black blue detective gold milk pink".split(),
            "马": "bay black blue gold milk pink".split(),
        }
        self.assertEqual(len(settings.DESKTOP_AVATARS), 64)
        for old_id, number in settings.DESKTOP_AVATARS.items():
            asset = by_number[number]
            kind = asset["kind"]
            prefix = "ox" if kind == "牛" else "horse"
            index = int(old_id)
            if index <= 51:
                suffix = "n" + old_id
            else:
                suffix = colors[kind][index - (52 if kind == "牛" else 59)]
            alias = f"{prefix}-{suffix}.png"
            expected = settings.BASE / asset["file"]
            with self.subTest(alias=alias):
                for app in (desktop, standalone):
                    get(app, number + ".png").assert_called_once_with(
                        200, expected, "image/png"
                    )
                get(desktop, alias).assert_called_once_with(200, expected, "image/png")
                with self.assertRaises(Rejected):
                    get(standalone, alias)
        for bad in (
            "ox-n01.png",
            "horse-n52.png",
            "horse-detective.png",
            "ox-gold.jpg",
            "ox-gold.png;extra",
            "../settings.py",
            "%2e%2e/settings.py",
            "../avatars/01.png",
        ):
            for app in (desktop, standalone):
                with (
                    self.subTest(path=bad, desktop=app.desktop),
                    self.assertRaises(Rejected),
                ):
                    get(app, bad)
        desktop.t.avatars = []
        with self.assertRaises(Rejected):
            get(desktop, "ox-gold.png")

    def test_original_desktop_login_and_owner_history_boundary(self):
        app = make_app(True)
        app.t.s.put.assert_not_called()
        self.assertEqual(app.role("old-owner"), "owner")
        self.assertEqual(app.role("old-manager"), "management")
        self.assertTrue(app.handle(None, "check", {})["desktop"])
        self.assertEqual(app.handle(None, "check", {})["version"], settings.VERSION)
        app.t.get()["members"]["deputy"]["business"][MANAGEMENT[0]] = "test binding"
        owner = app.handle("owner", "members", {})["rows"][0]
        self.assertEqual(owner["permissions"], "Existing profile")
        self.assertEqual(owner["business"], [MANAGEMENT[0]])
        self.assertFalse(owner["management"])
        self.assertEqual(owner["feishu"]["pending"], "proof")
        managed = app.handle("management", "members", {})["rows"][0]
        self.assertEqual(set(managed["feishu"]), {"state", "bound"})
        for action in (
            "post",
            "hire",
            "history",
            "conversations",
            "view-name",
            "bind",
            "disconnect",
        ):
            with self.subTest(action=action), self.assertRaises(Rejected):
                app.handle("management", action, {"mid": "deputy"})
        with self.assertRaises(Rejected):
            app.handle("owner", "maintain", {"cmd": "list"})
        app.d.accept.assert_not_called()

    def test_owner_history_cache_key_tracks_thread_identity(self):
        app = make_app(True)
        t = app.t.get()
        t["revoked"] = {}
        c = t["chats"]["owner:deputy"]
        c.update(thread="thread-one", cid="owner:deputy", member="deputy", uid="owner")
        app.t.get = lambda: t
        app.d.history_page.return_value = dict(items=[], revision="r", next="")
        first = app.handle("owner", "members", {})["rows"][0]["ownerChatKey"]
        self.assertRegex(first, "^[0-9a-f]{64}$")
        self.assertNotIn("ownerChatKey", app.handle("management", "members", {})["rows"][0])
        self.assertEqual(app.handle("owner", "conversations", dict(mid="deputy"))["items"][0]["ownerChatKey"], first)
        page = dict(mid="deputy", pageSize=16)
        self.assertEqual(app.handle("owner", "history", page)["ownerChatKey"], first)
        c.update(thread="thread-two")
        self.assertNotEqual(app.handle("owner", "history", page)["ownerChatKey"], first)

    def test_unlinked_owner_can_chat_in_both_modes(self):
        req = dict(mid="deputy", text="test", files=[], id="request")
        app = make_app(True)
        self.assertEqual(app.handle("owner", "post", req), {"status": "queued"})
        app.d.accept.assert_called_once()
        with self.assertRaises(Rejected):
            app.handle("owner", "post", dict(req, conversation="somebody-else"))
        app.d.accept.assert_called_once()
        other = make_app(False)
        self.assertIsNone(other.role("old-manager"))
        self.assertEqual(other.handle("owner", "post", req), {"status": "queued"})
        other.d.accept.assert_called_once()
        for role, action in (
            (None, "post"),
            ("management", "post"),
            ("management", "members"),
            ("management", "maintain"),
        ):
            with self.subTest(action=action), self.assertRaises(Rejected):
                other.handle(role, action, dict(req, desktop=True))
        other.d.accept.assert_called_once()

    def test_owner_group_views_are_independent_read_only_and_never_routed(self):
        import os
        import tempfile
        import threading
        from pathlib import Path
        from team import group_uid

        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh"))
        app = make_app(False)
        app.t.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        app.t.lock = threading.RLock()
        app.t.save = Mock()
        t = app.t.get()
        app.t.get = lambda: t
        t.update(people={}, owners=[], revoked=[], apps={"deputy": dict(version="v")})
        t["chats"]["owner:deputy"].update(
            member="deputy", uid="owner", cid="owner:deputy", thread="owner"
        )
        rooms = []
        for i, mid in enumerate(("deputy", "deputy", "helper")):
            room = "oc_test_" + str(i)
            uid = group_uid(mid, "v", room)
            t["people"][uid] = dict(group=True, name="QA", room=room, binding="v", member=mid)
            # A helper's internal copy is not a direct receipt by this member.
            cid = uid + ":deputy"
            t["chats"][cid] = dict(
                uid=uid, member="deputy", group=True, thread="g" + str(i), cid=cid,
                project="p" + str(i), cwd=str(app.t.root / "项目" / uid / "deputy")
            )
            rooms.append(t["chats"][cid])
        app.d.dialogs.listing.return_value = [dict(key="")]
        app.d.history.return_value = ["example"]

        def call(action, **kwargs):
            return app.handle("owner", action, dict(mid="deputy", **kwargs))

        rows = call("conversations")["items"]
        self.assertEqual([r["name"] for r in rows], ["班长", "群聊 · QA", "群聊 · QA 02"])
        self.assertNotIn("oc_test", json.dumps(rows))
        self.assertNotEqual(rows[1]["key"], rows[2]["key"])
        self.assertEqual(app.d.dialogs.listing.call_count, 1)
        for record, chat in zip(rows[1:], rooms):
            self.assertTrue(record["group"])
            self.assertNotIn("dialogs", record)
            selection = record["key"]
            self.assertEqual(call("history", conversation=selection), dict(items=["example"]))
            app.d.history.assert_called_with(chat, owner_view=True)
            for action in ("new-dialog", "post", "history"):
                with self.subTest(action=action), self.assertRaises(Rejected):
                    call(action, conversation=selection, id="attempt", text="no", files=[], dialog="a"*32)
            with self.assertRaises(Rejected):
                app.upload(dict(mid="deputy", conversation=selection, name="x.txt"), io.BytesIO(b"X"), 1)
        app.d.accept.assert_not_called()
        call("view-name", conversation=rows[2]["key"], name="Editors")
        updated = call("conversations")["items"][2]
        self.assertEqual((updated["name"], updated["alias"]), ("群聊 · Editors", "Editors"))
        self.assertEqual(updated["key"], rows[2]["key"])
        summary = app.summary_users(t)[rooms[1]["uid"]]
        self.assertEqual(summary["name"], updated["name"])
        self.assertTrue(summary["group"])
        t["people"][rooms[0]["uid"]]["room"] = "oc_different"
        with self.assertRaises(Rejected):
            call("history", conversation=rows[1]["key"])
        self.assertNotIn(rooms[0]["uid"], app.summary_users(t))
        rooms[1].pop("group")
        with self.assertRaises(Rejected):
            call("history", conversation=rows[2]["key"])
        call("post", text="message", files=[], id="from-old-tab", auto=True)
        app.d.accept.assert_called_once_with(t["chats"]["owner:deputy"], "from-old-tab", "message", [])
        t["chats"]["owner:deputy"] = rooms[0]
        with self.assertRaises(Rejected):
            call("post", text="message", files=[], id="spoof")

    def test_standalone_entry_point_will_not_open_a_desktop_workspace(self):
        with (
            patch("settings.desktop", return_value=False),
            patch("site_app.Team") as team,
        ):
            with self.assertRaises(Rejected):
                main()
            team.assert_not_called()

    def scoped(self, app, action, *, grants, token):
        request = Handler.__new__(Handler)
        request.server = SimpleNamespace(app=app, server_port=app.port)
        request.path = "/api/scoped-" + action
        request.headers = Message()
        host = "127.0.0.1:" + str(app.port)
        body = json.dumps(
            dict(mid="deputy", profile="profile", op="op", args={})
        ).encode()
        request.headers["Host"] = host
        request.headers["Origin"] = "http://" + host
        request.headers["Content-Type"] = "application/json"
        request.headers["Content-Length"] = str(len(body))
        if token:
            request.headers["X-Banzi"] = token
        for grant in grants:
            request.headers["X-Read-Grant"] = grant
        request.rfile = io.BytesIO(body)
        request.reply = Mock()
        request.handle_call(True)
        self.fail("Removed endpoint accepted a request")

    def test_no_business_endpoints_even_with_old_grant(self):
        for app in (make_app(True), make_app(False)):
            for action in ("browser", "read", "skill"):
                for grants in ((), ("bound",), ("first", "second")):
                    with self.subTest(desktop=app.desktop, action=action, grants=grants):
                        for token in ("", "old-owner"):
                            with self.assertRaises(Rejected):
                                self.scoped(app, action, grants=grants, token=token)
        app = make_app(False)
        self.assertIsNone(app.role("old-manager"))
        self.assertEqual(app.roles, ("owner",))


class SummaryPages(TestCase):
    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        from demo import make_demo

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.team = make_demo(root / "BanziCommunity")
        self.addCleanup(self.team.s.db.close)
        self.team.clock_start = 0
        self.app = App(self.team, 0)
        self.app.roles = ("owner", "management")
        t = self.team.get()
        self.a, self.b = "a" * 64, "b" * 64
        t["people"] = {self.a: dict(name="Original"), self.b: dict(name="Second")}
        t["viewNames"] = {self.a: "Tester", self.b: "Tester"}
        self.paths = []
        for n, uid in enumerate(("owner", self.a, self.b)):
            cid = uid + ":deputy"
            cwd = self.team.root / "项目" / ("班长" if uid == "owner" else uid) / "deputy"
            t["chats"][cid] = dict(cid=cid, uid=uid, member="deputy", cwd=str(cwd))
            folder = cwd / "工作记录"
            folder.mkdir(exist_ok=True, parents=True)
            path = folder / f"2026-01-0{n+1}.md"
            lines = ["任务：例" + chr(0x4e00 + j) for j in range(30)]
            if uid == self.a:
                lines.append("复盘：编号123")
            path.write_text("\n".join(lines) + "\n", encoding="utf8")
            stamp = 1700000000 + n
            os.utime(path, (stamp, stamp))
            self.paths.append(path)
        self.team.save(t)

    def query(self, role="owner", **params):
        return self.app.handle(role, "summary", params)

    def test_activity_is_owner_only_and_links_the_real_writer(self):
        from uuid import uuid4

        self.app.demo = False
        t = self.team.get()
        for c in t["chats"].values():
            c["thread"] = str(uuid4())
        self.team.save(t)
        c = t["chats"]["owner:deputy"]
        other = t["chats"][self.a + ":deputy"]
        writer, helper = str(uuid4()), str(uuid4())
        def put(n, status, chat=c, **options):
            job = dict(cid=chat["cid"], thread=chat["thread"], baseThread=chat["thread"],
                       created=1000 + n, via="飞书", status=status, text="private",
                       origin={"chat": "private"}, files=["private.png"])
            self.team.s.put("msg:" + str(n), {**job, **options})

        def items():
            body = self.app.handle("owner", "activity", {})
            self.assertNotIn("private", json.dumps(body))
            return next(r["items"] for r in body["rows"] if r["id"] == "deputy")

        self.assertFalse(items())
        for role, body in (("management", {}), (None, {}), ("owner", {"mid": "other"})):
            with self.assertRaises(Rejected):
                self.app.handle(role, "activity", body)
        put(1, "已提交", executionThread=writer)
        put(2, "插话", executionThread=writer)
        put(3, "已提交", other, via="协作", thread=helper)
        put(4, "排队", other, via="协作", thread=None)
        put(5, "已提交", baseThread="old")
        put(6, "完成")
        self.assertEqual(items(), [
            dict(state="running", source="feishu", at=1001, thread=writer),
            dict(state="running", source="help", at=1003, thread=helper),
            dict(state="queued", source="help", at=1004, thread=""),
        ])
        put(1, "已提交", executionThread=writer, transport=dict(phase="retrying", retries=3, at=1010),
            mediaBytes=12345678, summaryReason="media_history")
        self.assertEqual(items()[0], dict(state="running", source="feishu", at=1001, thread=writer,
                                         phase="retrying", retries=3, progressAt=1010, mediaBytes=12345678, summary=True))
        t["revoked"] = [other["cid"]]
        self.team.save(t)
        self.assertEqual(len(items()), 1)
        put(1, "飞书已接受", executionThread=writer)
        put(2, "回执不明", executionThread="codex://unsafe")
        self.assertEqual(items(), [dict(state="checking", source="feishu", at=1002, thread="")])
        put(2, "飞书已接受", executionThread=writer)
        self.assertEqual(items(), [dict(state="done", source="feishu", at=1002, thread=writer)])
        self.app.demo = True
        with self.assertRaises(Rejected):
            self.app.handle("owner", "activity", {})

    def test_activity_does_not_reread_completed_history(self):
        from uuid import uuid4
        self.app.demo = False
        t = self.team.get()
        c = t["chats"]["owner:deputy"]
        c["thread"] = str(uuid4())
        self.team.save(t)
        self.team.s.put_many({"msg:" + str(n): dict(cid=c["cid"], thread=c["thread"],
                              via="web", status="完成", created=n) for n in range(1000)})
        self.app.d._index_jobs()
        with patch.object(self.team.s, "get", wraps=self.team.s.get) as get:
            body = self.app.handle("owner", "activity", {})
            self.assertEqual([a.args[0] for a in get.call_args_list if a.args[0].startswith("msg:")],
                             ["msg:999"])
        self.assertIn(dict(state="done", source="web", at=999, thread=c["thread"]),
                      [item for row in body["rows"] for item in row["items"]])

    def test_owner_can_read_ordinary_task_details_with_original_times(self):
        from datetime import datetime
        from team import record_times

        path = self.paths[1]
        texts = [
            "完成第 3 章校对", "整理 2026-01-02 的清单", "升级到 v1.2.3",
            "已完成 3/5", "已校对。等待复核。", "优化账号登录流程",
            "核对 2026/01/02 的进度 3 / 5", "Checked 4 files.",
        ]
        lines = ["任务：" + text for text in texts[:-1]] + ["Task: " + texts[-1]]
        path.write_text("\n".join(lines), encoding="utf8")
        # An entry hidden by an earlier version already has a time under its original text.
        original = dict(kind="任务", range=None, text=texts[0])
        record_times(self.team.s, self.a + ":deputy", path.stem, [original], 1700000123000)
        filters = dict(day=path.stem, kind="任务", pageSize=4)
        rows = [r for p in (1, 2) for r in self.query(page=p, **filters)["items"]]
        self.assertEqual([r["text"] for r in rows], texts[::-1])
        self.assertEqual(rows[-1]["recordedAt"], str(datetime.fromtimestamp(1700000123)))
        self.assertFalse(any(r.get("hidden") or "_digest" in r for r in rows))
        self.assertEqual(self.query("management", page=1, **filters)["total"], 0)
        self.assertEqual(self.query(day=path.stem)["items"], rows)

    def test_private_task_details_stay_hidden_across_roles(self):
        path = self.paths[0]
        texts = [
            "账号：example", "密码：demo", "订单号 X42", "token=sample",
            "https://example.invalid/item", "test@example.invalid", "/tmp/example.txt",
            "已复核。电话 000-0000-0000", "第 2 步。Bearer sample", r"归档到 D:\example",
            "确认 3/5。编号：１２３４", "API_KEY＝sample", "示例 000 0000 0000",
        ]
        path.write_text("\n".join("任务：" + text for text in texts), encoding="utf8")
        view = self.query(day=path.stem, page=1)
        self.assertEqual(view["total"], len(texts))
        self.assertTrue(all(row.get("hidden") for row in view["items"]))
        self.assertNotIn("_digest", str(view))
        for text in texts:
            self.assertNotIn(text, str(view))
        self.assertEqual(self.query("management", day=path.stem, page=1)["total"], 0)
        with patch.dict("os.environ", BANZI_LANG="en"):
            for row in self.query(day=path.stem)["items"]:
                self.assertEqual(row["text"], "Content hidden")

    def test_pages_match_all_records_with_ties_and_clamp_after_filtering(self):
        legacy = self.query()
        self.assertEqual(set(legacy), {"items", "users"})
        pages = [self.query(page=p, pageSize=40) for p in (-1, 2, 99)]
        self.assertEqual([p["page"] for p in pages], [1, 2, 3])
        self.assertEqual([len(p["items"]) for p in pages], [40, 40, 11])
        self.assertTrue(all(p["total"] == 91 and p["pageSize"] == 40 for p in pages))
        self.assertEqual(sum((p["items"] for p in pages), []), legacy["items"])
        self.assertEqual(pages[0]["items"][0]["date"], "2026-01-03")
        who = next(p["key"] for p in legacy["users"] if p["name"] == "Tester · 1")
        filtered = self.query(page=3, mid="deputy", kind="复盘", day="2026-01-02", user=who)
        self.assertEqual((filtered["page"], filtered["total"]), (1, 1))
        self.assertEqual(filtered["users"], legacy["users"])
        self.assertEqual(filtered["items"][0]["userName"], "Tester · 1")
        self.assertTrue(filtered["items"][0]["hidden"])
        self.assertNotIn("编号123", str(filtered))
        empty = self.query(page=3, day="2026-01-01", user=who)
        self.assertEqual((empty["items"], empty["total"], empty["page"]), ([], 0, 1))

    def test_role_and_current_names_are_not_reused_from_cached_page(self):
        from team import log_entries

        with patch("team.log_entries", wraps=log_entries) as read:
            self.query(page=1)
            self.assertEqual(read.call_count, 3)
            t = self.team.get()
            t["viewNames"][self.a] = "New alias"
            self.team.save(t)
            filtered = self.query(page=1, day="2026-01-02")
            self.assertEqual(read.call_count, 3)
            self.assertEqual(filtered["items"][0]["userName"], "New alias")
            with self.paths[1].open("a", encoding="utf8") as log:
                log.write("任务：增补。\n")
            self.assertEqual(self.query(page=1)["total"], 92)
            self.assertEqual(read.call_count, 4)
        view = self.query("management", page=1)
        self.assertEqual(view["total"], 91)
        self.assertNotIn("users", view)
        self.assertFalse(any("user" in row or "hidden" in row for row in view["items"]))
        with self.assertRaises(Rejected):
            self.query("management", user=filtered["items"][0]["user"], page=1)
        for p in (dict(page=True), dict(pageSize=0), dict(pageSize=101), dict(page="1")):
            with self.assertRaises(Rejected):
                self.query(**p)
