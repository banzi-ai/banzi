"""Synthetic application checks. No sessions, accounts, network APIs or system UI."""

import http.client
import io
import json
import os
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from bridge import Bridge, principal
from demo import DemoAgent, EphemeralCodec, make_demo
from isolation import profile
from launch import prepare, single_writer
from messages import Dispatcher, delivery, file_ok
from native import Rejected, Unknown
from settings import project_links
from site_app import App, listen, skill_hint
from team import BASE, Team


class CommunityTest(TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {"BANZI_LANG": "zh", "BANZI_ALLOW_GUESTS": "0", "BANZI_MODEL": ""},
            )
        )
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder).resolve() / "BanziCommunity"
        self.team = make_demo(self.root)
        self.addCleanup(self.team.s.db.close)
        self.app = App(self.team, 0)
        self.chat = self.app.owner("deputy")

    def test_skill_hints_only_use_existing_chinese_labels_and_descriptions(self):
        p = self.root / "test-skill" / "SKILL.md"
        config = p.parent / "agents/openai.yaml"
        config.parent.mkdir(parents=True)
        def write(header, body=""):
            p.write_text("---\nname: test-skill\n" + header + "\n---\n\n" + body, "utf8")

        write("description: English only", "# Overview\n正文不是简介。")
        self.assertEqual(skill_hint(p), "")
        write("description: English only", "# Planning · 运营计划\n\n请执行任务。")
        self.assertEqual(skill_hint(p), "运营计划")
        write("description: '核对指标。'", "# English")
        self.assertEqual(skill_hint(p), "核对指标。")
        write('description: "核对报表。"', "**名称：数据核对**\n\n# 后面的小节")
        self.assertEqual(skill_hint(p), "数据核对\n核对报表。")
        write("description: 英文名也可有简介。\nmetadata:\n  display_name: 收件助手\n  display_description: 整理来件。", "# 别名")
        self.assertEqual(skill_hint(p), "收件助手\n整理来件。")
        config.write_text('interface:\n  display_name: "收件箱"\n  short_description: >-\n    整理邮件。\n  default_prompt: 不得用于简介\n', "utf8")
        self.assertEqual(skill_hint(p), "收件箱\n整理邮件。")
        config.write_text("interface:\n  display_name: English\n  short_description: '新的说明。'\n", "utf8")
        self.assertEqual(skill_hint(p), "收件助手\n新的说明。")
        config.write_bytes(b"\xff")
        self.assertEqual(skill_hint(p), "收件助手\n整理来件。")
        self.assertEqual(skill_hint(p.parent / "missing.md"), "")

    def test_hints_follow_catalog_and_exact_binding_in_authorized_members(self):
        info = self.app.handle("owner", "members", {})
        self.assertEqual(info["skillHints"]["operations"], "运营计划")
        self.assertTrue(info["skillHints"]["brief"].startswith("资料整理\n"))
        self.assertEqual(info["rows"][0]["businessHints"]["brief"], info["skillHints"]["brief"])
        self.assertEqual(set(info["skillHints"]), set(info["skills"].values()))
        self.assertNotIn(str(BASE), str(info["skillHints"]))
        with patch.object(self.team, "available_skills", return_value={}):
            empty = self.app.handle("owner", "members", {})
            self.assertEqual(empty["skillHints"], {})
            self.assertEqual(empty["rows"][0]["businessHints"], {})

    def test_demo_state_and_defaults(self):
        self.assertTrue(self.app.handle(None, "check", {})["demo"])
        self.assertIsNone(self.app.role("wrong"))
        with self.assertRaises(Rejected):
            self.app.handle(None, "members", {})
        with patch("team.local", side_effect=AssertionError):
            info = self.app.handle("owner", "members", {})
        self.assertEqual([m["name"] for m in info["rows"]], ["老黄牛"])
        self.assertEqual(info["rows"][0]["role"], "副班长")
        self.assertEqual(
            set(info["skills"].values()),
            {"brief", "data-analysis", "content-planning", "operations"},
        )
        self.assertEqual(info["rows"][0]["business"], ["brief"])
        for a in info["avatars"]:
            self.assertTrue((BASE / a["file"]).read_bytes().startswith(b"\x89PNG"))
        with self.assertRaises(Rejected):
            self.app.handle(
                "owner", "external", {"mid": "deputy", "skill": "does-not-exist"}
            )
        with self.assertRaises(Rejected):
            self.app.handle("owner", "bind", {"mid": "deputy"})

    def test_en_and_zh(self):
        for lang, expected in [("en", "Old Ox"), ("zh", "老黄牛")]:
            with patch.dict(os.environ, BANZI_LANG=lang):
                team = make_demo(self.root / lang)
                try:
                    self.assertEqual(team.get()["members"]["deputy"]["name"], expected)
                    guide = (
                        Path(team.get()["chats"]["owner:deputy"]["cwd"]) / "AGENTS.md"
                    ).read_text("utf8")
                    self.assertIn(
                        "Output file:" if lang == "en" else "交付文件：", guide
                    )
                finally:
                    team.s.db.close()

    def test_post_dedupe_and_summary(self):
        msg = {
            "id": "request",
            "mid": "deputy",
            "text": "A bilingual test",
            "files": [],
        }
        for _ in range(2):
            self.app.handle("owner", "post", msg)
        for _ in range(2):
            self.app.d.pump(self.chat["cid"])
        self.assertEqual(len(self.app.d.batch()), 1)
        self.assertEqual(len(self.app.d.history(self.chat)), 2)
        rows = self.app.handle("owner", "summary", {})["items"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["member"], "deputy")
        self.assertIn("userName", rows[0])
        self.assertEqual(self.app.d.batch()[0]["status"], "完成")

    def test_owner_can_hire_and_chat_without_feishu(self):
        t = self.team.get()
        t["apps"].clear()
        self.team.save(t)
        new = dict(
            name="Finch",
            role="Tester",
            kind="牛",
            avatar="02",
            model="demo",
            effort="medium",
            duty="Test changes.",
        )
        self.team.demo = self.app.demo = False
        self.assertFalse(self.app.desktop)
        for role in (None, "management"):
            with self.assertRaises(Rejected):
                self.app.handle(role, "hire", new)
        mid = self.app.handle("owner", "hire", new)["mid"]
        self.assertTrue(self.team.get()["members"][mid]["ready"])
        for agent in ("deputy", mid):
            payload = dict(mid=agent, id="a", text="hello", files=[])
            with self.assertRaises(Rejected):
                self.app.handle(None, "post", payload)
            with self.assertRaises(Rejected):
                self.app.handle("owner", "post", dict(payload, conversation="other"))
            self.app.handle("owner", "post", payload)
            cid = self.app.owner(agent)["cid"]
            for _ in range(2):
                self.app.d.pump(cid)
            self.assertEqual(self.app.d.batch(cid)[0]["status"], "完成")
            self.assertEqual(len(self.app.handle("owner", "history", dict(mid=agent))["items"]), 2)
        self.assertFalse(self.team.get()["apps"])
        path = next(iter(self.team.available_skills()))
        self.app.handle("owner", "local", {"mid": mid, "skill": path})
        self.assertIn(
            path, (Path(self.app.owner(mid)["cwd"]) / "AGENTS.md").read_text("utf8")
        )
        self.app.handle("owner", "unbind", {"mid": mid, "skill": "brief"})
        self.assertNotIn(
            path, (Path(self.app.owner(mid)["cwd"]) / "AGENTS.md").read_text("utf8")
        )

    def test_direct_hire_checks_all_skills_before_importing_or_creating(self):
        self.enterContext(patch.dict(os.environ, BANZI_DISCOVER_DESKTOP_SKILLS="0"))
        self.team.demo = False
        with patch("site_app.Bridge"):
            app = App(self.team, 0)
        source = self.root / ".codex-community/skills/notes/SKILL.md"
        source.parent.mkdir(parents=True)
        source.write_text("---\nname: notes\ndescription: Notes\n---\n", encoding="utf8")
        card = dict(
            name="Finch", role="Editor", kind="牛", avatar="01", duty="Review notes",
            model="demo", effort="medium",
        )
        before = self.team.get()
        invalid = (
            None, "notes", {"notes": True}, ["notes", {}], ["notes", "notes"],
            [str(source)], ["notes", "missing"], ["banzi-team-operations"],
        )
        with patch.object(self.team, "assigned_skill") as assign:
            for skills in invalid:
                with self.subTest(skills=skills), self.assertRaises(Rejected):
                    app.handle("owner", "hire", dict(card, skills=skills))
            assign.assert_not_called()
        self.assertEqual(self.team.get(), before)
        self.assertEqual(len(self.team.api.threads), 1)
        self.assertFalse((self.root / "imported-skills").exists())

        # A second discoverable skill can still have an unusable install target.
        blocked = source.parent.parent / "blocked" / "SKILL.md"
        blocked.parent.mkdir()
        blocked.write_text("---\nname: blocked\ndescription: Test\n---\n", encoding="utf8")
        (self.root / "imported-skills/blocked").mkdir(parents=True)
        with self.assertRaises(Rejected):
            app.handle("owner", "hire", dict(card, skills=["notes", "blocked"]))
        self.assertFalse((self.root / "imported-skills/notes").exists())
        self.assertEqual(self.team.get(), before)

        selection = ["notes", "operations"]
        mid = app.handle("owner", "hire", dict(card, skills=selection))["mid"]
        member = self.team.get()["members"][mid]
        self.assertEqual(list(member["business"]), selection)
        copy = self.root / "imported-skills/notes/SKILL.md"
        self.assertEqual(member["business"]["notes"], str(copy))
        self.assertEqual(copy.read_bytes(), source.read_bytes())
        guide = (Path(app.owner(mid)["cwd"]) / "AGENTS.md").read_text("utf8")
        self.assertNotIn(str(source), guide)
        for path in member["business"].values():
            self.assertIn(path, guide)
        self.assertNotIn(mid, self.team.get()["apps"])
        empty = app.handle("owner", "hire", dict(card, name="Pip", skills=[]))["mid"]
        self.assertEqual(self.team.get()["members"][empty]["business"], {})

    def test_skill_relocation(self):
        t = self.team.get()
        t["members"]["deputy"]["business"]["brief"] = str(
            self.root / "old" / "brief" / "SKILL.md"
        )
        self.team.save(t)
        self.team.sync()
        self.assertEqual(
            self.team.get()["members"]["deputy"]["business"]["brief"],
            str(BASE / "skills" / "brief" / "SKILL.md"),
        )

    def test_output_files_and_path_checks(self):
        path = Path(self.chat["cwd"]) / "交付" / "report.csv"
        path.write_bytes(b"result")
        self.assertEqual(
            delivery(self.chat, "done\nOutput file: report.csv\n交付文件：report.csv"),
            ("done", ["report.csv"]),
        )
        self.assertFalse(delivery(self.chat, "Output file: ../AGENTS.md")[1])
        with self.assertRaises(Rejected):
            file_ok(self.chat, "附件", "../AGENTS.md")
        with self.assertRaises(Rejected):
            self.app.upload(dict(mid="deputy", name="../no.txt"), io.BytesIO(b"x"), 1)
        row = self.app.upload(dict(mid="deputy", name="测试.csv"), io.BytesIO(b"x"), 1)
        self.assertEqual(file_ok(self.chat, "附件", row["file"]).read_bytes(), b"x")

    def test_official_sponsor_and_opt_out(self):
        with patch.dict(os.environ):
            os.environ.pop("BANZI_SPONSOR", None)
            os.environ.pop("BANZI_REPOSITORY", None)
            self.assertEqual(project_links()["sponsor"], "https://afdian.com/a/banziai")
            for repo in ("", "example/banzi"):
                os.environ["BANZI_REPOSITORY"] = repo
                self.assertFalse(project_links()["sponsor"])
            os.environ["BANZI_REPOSITORY"] = "banzi-ai/banzi"
            for value in ("", "https://afdian.com.evil.invalid/a/fake", "http://afdian.com/a/demo"):
                os.environ["BANZI_SPONSOR"] = value
                self.assertFalse(project_links()["sponsor"])

    def test_external_link_validation(self):
        with patch.dict(
            os.environ,
            BANZI_SPONSOR="https://untrusted.invalid/a/demo",
            BANZI_REPOSITORY="../private",
        ):
            self.assertFalse(any(project_links().values()))
        with patch.dict(
            os.environ,
            BANZI_SPONSOR="https://afdian.com/a/example",
            BANZI_REPOSITORY="example/banzi",
        ):
            self.assertEqual(project_links()["sponsor"], "https://afdian.com/a/example")
            self.assertTrue(project_links()["feedback"].endswith("/issues/new/choose"))

    def test_isolation_args(self):
        args = profile(Path(self.chat["cwd"]), [BASE / "skills/brief"])["args"]
        import tomllib

        parsed = tomllib.loads("\n".join(x for x in args if "=" in x))
        self.assertIs(
            parsed["permissions"][parsed["default_permissions"]]["network"]["enabled"],
            False,
        )
        with self.assertRaises(Rejected):
            profile(Path(self.chat["cwd"]), [self.root])

    def test_prepare_lock_and_reopen(self):
        prev = os.environ.get("CODEX_HOME")
        with patch.dict(os.environ):
            self.assertEqual(prepare(self.root), self.root / ".codex-community")
            with single_writer(self.root):
                with self.assertRaises(RuntimeError):
                    with single_writer(self.root):
                        pass
        self.assertEqual(os.environ.get("CODEX_HOME"), prev)
        reopened = Team(
            self.root,
            api=self.team.api,
            ego=lambda *args: self.fail(),
            codec=EphemeralCodec(),
        )
        try:
            reopened.setup()
            self.assertEqual(reopened.get()["chats"], self.team.get()["chats"])
        finally:
            reopened.s.db.close()

    def test_restart_after_rejected_create(self):
        api = DemoAgent()
        new = Team(
            self.root / "init", api=api, ego=lambda name: 1, codec=EphemeralCodec()
        )
        try:
            with patch.object(
                api, "create", side_effect=Rejected("thread/start rejected")
            ):
                with self.assertRaises(Rejected):
                    new.setup()
            new.setup()
            self.assertEqual(len(api.threads), 1)
            self.assertTrue(new.get()["members"]["deputy"]["ready"])
        finally:
            new.s.db.close()

    def test_lost_receipt_resumes_exact_thread(self):
        api = DemoAgent()
        new = Team(
            self.root / "resume", api=api, ego=lambda name: 1, codec=EphemeralCodec()
        )
        create = api.create

        def lost(m, c):
            api.threads[create(m, c)]["cwd"] = c["cwd"]
            raise Unknown()

        try:
            with patch.object(api, "create", side_effect=lost):
                with self.assertRaises(Unknown):
                    new.setup()
            api.rows = lambda *a, **kw: api.threads.values()
            new.setup()
            self.assertEqual(len(api.threads), 1)
        finally:
            new.s.db.close()

    def test_http(self):
        server = listen(self.team, 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def request(path, method="GET", payload=None, origin=None, token=""):
            conn = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=4
            )
            conn.request(
                method,
                path,
                None if payload is None else json.dumps(payload),
                headers={
                    "Origin": origin or "http://127.0.0.1:" + str(server.server_port),
                    "Content-Type": "application/json",
                    "X-Banzi": token,
                },
            )
            response = conn.getresponse()
            data = response.read()
            conn.close()
            return response.status, data

        try:
            for path in [
                "/",
                "/ui.js",
                "/i18n.js",
                "/style.css",
                "/banzi.png",
                "/chat_format.js",
                "/avatars/01.png",
            ]:
                self.assertEqual(request(path)[0], 200)
            for path in [
                "/.private/state.sqlite",
                "/../site_app.py",
                "/avatars/../team.py",
                "/AGENTS.md",
            ]:
                self.assertEqual(request(path)[0], 403)
            self.assertEqual(
                request("/api/check", "POST", {}, "https://untrusted.invalid")[0], 403
            )
            self.assertEqual(request("/api/members", "POST", {})[0], 403)
            self.assertEqual(
                request("/api/login", "POST", dict(digits="00000X"))[0], 403
            )
            token = json.loads(request("/api/login", "POST", dict(digits="105738"))[1])[
                "token"
            ]
            self.assertEqual(request("/api/members", "POST", {}, token=token)[0], 200)
            self.assertEqual(request("/upload", "POST", {}, token=token)[0], 403)
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()

    def test_fake_feishu_loop(self):
        t = self.team.get()
        binding = dict(
            version="v1",
            principal="on_owner",
            app=dict(client_id="app", user_info=dict(open_id="ou_sender")),
        )
        t["owners"] = [principal("on_owner")]
        t["apps"]["deputy"] = binding
        self.team.save(t)
        log = []

        def call(op, **kw):
            if op == "access":
                return dict(ok=True)
            self.assertEqual(op, "send")
            log.append(kw["text"])
            return dict(state="飞书已接受", receipt="receipt")

        dispatcher = Dispatcher(self.team)
        b = Bridge(self.team, dispatcher)
        b.pipes["deputy"] = SimpleNamespace(call=call)
        event = {
            "from": "ou_sender",
            "message": "message1",
            "chat": "chat",
            "at": 1,
            "files": [],
            "text": "Hello",
        }
        b.receive("deputy", binding, {**event, "from": "stranger"})
        self.assertFalse(dispatcher.batch())
        for _ in range(2):
            b.receive("deputy", binding, event)
        for _ in range(3):
            dispatcher.pump(self.chat["cid"])
        self.assertEqual(log[0], "收到")
        self.assertEqual(len(log), 2)
        self.assertEqual(dispatcher.batch()[0]["status"], "飞书已接受")
