"""Existing-workspace checks, with fake transports and no machine credentials."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import os
import json
import shutil

import deputy
import extensions
import guest_config
import isolation
import operations
import settings
import team
from demo import DemoAgent, EphemeralCodec
from messages import Dispatcher, LEGACY_HINTS, DESKTOP_HINTS, without_channel_hint
from native import Rejected
from site_app import App


class Upgrade(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.base = Path(tmp).resolve()
        self.root = self.base / "工作区"
        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh", BANZI_MODEL=""))
        self.enterContext(patch("settings.BASE", self.base))
        self.enterContext(patch("team.BASE", self.base))
        self.enterContext(patch("pathlib.Path.home", return_value=self.base / "user"))
        for f in ["template.md", "avatars.json"]:
            shutil.copyfile(team.GUIDES.parent / f, self.base / f)
        for folder in ("skills", "guides"):
            for src in (team.GUIDES.parent / folder).glob("*/SKILL.md"):
                if src.parent.name in (
                    *team.MANAGEMENT,
                    "banzi-common",
                    "brief",
                    "operations",
                    "content-planning",
                    "data-analysis",
                ):
                    team.atomic(
                        self.base / "skills" / src.parent.name / "SKILL.md",
                        src.read_text("utf8"),
                    )
        self.api = DemoAgent()
        self.ego = Mock(side_effect=range(11, 32))
        self.db = self.root / ".private/state.sqlite"
        self.db.parent.mkdir(parents=True)
        self.db.touch()
        (self.base / ".安装标记").write_text("fixture", encoding="utf8")
        self.assertTrue(settings.desktop())
        self.new_team()

    def new_team(self):
        self.t = team.Team(
            self.root, api=self.api, ego=self.ego, codec=EphemeralCodec()
        )
        self.addCleanup(self.t.s.db.close)

    def existing(self):
        # Synthetic pre-unification state. Keep the original IDs and guide.
        model = "demo"
        m = dict(
            name="Helper",
            role="Deputy",
            duty="Staffing",
            id="deputy",
            avatar="56",
            kind="牛",
            spaceName="Helper · aa0011",
            space=10,
            personal="banzi-deputy",
            model=model,
            effort="medium",
            ready=True,
            created="2025-03-01",
            business={
                s: str(self.base / "skills" / s / "SKILL.md") for s in team.MANAGEMENT
            },
        )
        t = self.t.get()
        t["members"] = {"deputy": m}
        self.personal = self.base / "skills" / "banzi-deputy" / "SKILL.md"
        team.atomic(
            self.personal, "我的类型是牛。先读 ../banzi-common/牛.md。保留手写内容。"
        )
        c = dict(
            cid="owner:deputy",
            uid="owner",
            member="deputy",
            project="old-project",
            thread="old-thread",
            cwd=str(self.root / "项目" / "班长" / "deputy"),
        )
        for folder in ("工作记录", "交付", "附件"):
            (Path(c["cwd"]) / folder).mkdir(parents=True)
        t["chats"][c["cid"]] = c
        t["apps"]["deputy"] = {"version": "test-binding"}
        self.api.threads[c["thread"]] = dict(name="Helper", turns=[])
        self.t.save(t)
        return t, c

    def test_preserves_existing_binding_skill_and_original_thread(self):
        before, c = self.existing()
        raw = self.personal.read_bytes()
        self.t.setup()
        self.assertEqual(before, self.t.get())
        self.assertEqual(raw, self.personal.read_bytes())
        a = next(a for a in self.t.avatars if a["no"] == "56")
        self.assertEqual(a["file"], "avatars/01.png")
        self.assertEqual(len(set(a["file"] for a in self.t.avatars)), 64)
        self.ego.assert_not_called()
        self.assertEqual(list(self.api.threads), ["old-thread"])
        guide = (Path(c["cwd"]) / "AGENTS.md").read_text("utf8")
        self.assertIn("Helper · aa0011", guide)
        self.assertIn("listTaskSpaces()", guide)
        self.assertNotIn("(ID 10)", guide)
        note = deputy.request_note(self.t, dict(request="example"))
        for name in team.MANAGEMENT:
            self.assertIn(str(team.GUIDES / name / "SKILL.md"), note)
        self.assertNotIn("\n", note.strip())

    def test_management_uses_current_space_including_zero_without_changing_saved_grants(self):
        before, _ = self.existing()
        self.ego.side_effect = None
        self.ego.return_value = 0
        with patch("operations.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = b"ADMIN_OK"
            run.return_value.stderr = b""
            operations.open_management(self.t)
        self.ego.assert_called_once_with("Helper · aa0011", 10)
        argv = run.call_args.kwargs["input"].decode().splitlines()[0]
        self.assertEqual(json.loads(argv.removeprefix("const info=")[:-1])[:2], ["Helper · aa0011", 0])
        self.assertEqual(before, self.t.get())

    def test_direct_web_hire_sets_up_one_desktop_agent_without_a_deputy_turn(self):
        self.existing()
        with patch("site_app.Bridge") as bridge:
            app = App(self.t, 19191)
        card = dict(
            name="Finch", role="Editor", kind="牛", avatar="56", duty="Review notes",
            model="demo", effort="medium",
        )
        mid = app.handle("owner", "hire", card)["mid"]
        t = self.t.get()
        member = t["members"][mid]
        self.assertTrue(member["ready"])
        self.assertEqual(member["business"], {})
        self.assertNotIn(mid, t["apps"])
        bridge.return_value.link.assert_not_called()
        self.assertEqual(self.api.threads["old-thread"]["turns"], [])
        self.assertEqual(self.api.threads[app.owner(mid)["thread"]]["name"], "Finch")
        personal = self.base / "skills" / member["personal"] / "SKILL.md"
        roster = self.base / "skills/banzi-common/SKILL.md"
        self.assertIn("Review notes", personal.read_text("utf8"))
        self.assertIn("Finch", roster.read_text("utf8"))
        skill = self.base / "skills/brief/SKILL.md"
        app.handle("owner", "local", {"mid": mid, "skill": str(skill)})
        guide = Path(app.owner(mid)["cwd"]) / "AGENTS.md"
        self.assertIn(str(skill), guide.read_text("utf8"))
        self.assertIn(member["spaceName"], guide.read_text("utf8"))
        self.assertIn("listTaskSpaces()", guide.read_text("utf8"))
        with self.assertRaises(Rejected):
            app.handle("owner", "hire", card)
        self.ego.assert_called_once_with(member["spaceName"])
        self.assertEqual(len(self.api.threads), 2)

    def test_edit_profile_while_original_chat_is_busy(self):
        self.existing()
        with patch("site_app.Bridge"):
            app = App(self.t, 19191)
        card = dict(name="Finch", role="Editor", kind="牛", avatar="56",
                    duty="Review notes", model="demo", effort="medium")
        mid = app.handle("owner", "hire", card)["mid"]
        original = app.owner(mid)
        before = self.t.get()
        m = before["members"][mid]
        personal = self.base / "skills" / m["personal"] / "SKILL.md"
        roster = self.base / "skills/banzi-common/SKILL.md"
        note = "手写复盘：Finch 最初的岗位是 Editor。"
        personal.write_text(personal.read_text("utf8") + "\n" + note + "\n", "utf8")
        guide = Path(original["cwd"]) / "AGENTS.md"
        with (
            patch.object(self.t, "client", side_effect=AssertionError("thread/resume")),
            patch.object(self.t, "model_options", side_effect=AssertionError("model/list")),
            patch.object(self.t, "sidebar", side_effect=AssertionError("sidebar")),
        ):
            # The previous UI resubmits even unchanged model and effort fields.
            app.handle("owner", "edit", dict(card, mid=mid, role="频道负责人"))
            self.assertIn("我的岗位是频道负责人。", personal.read_text("utf8"))
            self.assertIn("Finch在频道负责人工作", personal.read_text("utf8"))
            self.assertIn("遇到需要频道负责人协助时", personal.read_text("utf8"))
            self.assertIn("Finch（频道负责人）", roster.read_text("utf8"))
            self.assertIn("Finch · 频道负责人", guide.read_text("utf8"))
            self.assertIn(note, personal.read_text("utf8"))
            self.assertEqual(original, app.owner(mid))
            app.handle("owner", "edit", dict(mid=mid, duty="写稿。遇到错误时记录"))
            app.handle("owner", "edit", dict(mid=mid, duty="审稿"))
            self.assertIn("我负责审稿。遇到需要频道负责人协助时", personal.read_text("utf8"))
            self.assertNotIn("错误时记录", personal.read_text("utf8"))
            with patch.object(self.t, "save", side_effect=AssertionError("no-op")):
                app.handle("owner", "edit", dict(mid=mid, role="频道负责人"))
            with self.assertRaises(Rejected):
                app.handle("owner", "edit", dict(mid=mid, role="  "))
        with self.assertRaises(Rejected):
            app.handle("owner", "edit", dict(mid=mid, model="unlisted"))
        after = self.t.get()
        self.assertEqual(before["chats"], after["chats"])
        for field in ("model","effort","name","spaceName","business"):
            self.assertEqual(m[field], after["members"][mid][field])

    def test_web_hire_binds_selected_desktop_skills_before_thread_creation(self):
        before, _ = self.existing()
        with patch("site_app.Bridge"):
            app = App(self.t, 19191)
        local = Path.home() / ".codex/skills/brief/SKILL.md"
        team.atomic(local, "---\nname: brief\ndescription: Custom brief\n---\n")
        other = self.base / "skills/data-analysis/SKILL.md"
        card = dict(
            name="Lark", role="Analyst", kind="牛", avatar="56", duty="Check figures",
            model="demo", effort="medium", skills=["brief", "data-analysis"],
        )
        expected = {"brief": str(local), "data-analysis": str(other)}
        create = self.api.create

        def check_first_guide(member, chat):
            guide = (Path(chat["cwd"]) / "AGENTS.md").read_text("utf8")
            self.assertEqual(member["business"], expected)
            for path in expected.values():
                self.assertIn(path, guide)
            return create(member, chat)

        with patch.object(self.api, "create", side_effect=check_first_guide) as start:
            with self.assertRaises(Rejected):
                app.handle("management", "hire", card)
            mid = app.handle("owner", "hire", card)["mid"]
            start.assert_called_once()
        after = self.t.get()
        self.assertEqual(after["members"][mid]["business"], expected)
        self.assertEqual(after["members"]["deputy"], before["members"]["deputy"])
        self.assertEqual(len(self.api.threads), 2)

    def test_natural_hire_extends_existing_team_and_is_not_replayed(self):
        _, c = self.existing()
        d = Dispatcher(self.t)
        d.accept(c, "fixed", "我是做跨境电商的，帮我组建一个运营团队")
        for _ in range(3):
            d.pump(c["cid"])
        t = self.t.get()
        self.assertEqual(len(t["members"]), 4)
        self.assertEqual(self.ego.call_count, 3)
        self.assertEqual(self.t.get()["chats"]["owner:deputy"]["thread"], "old-thread")
        self.assertEqual(len(t["apps"]), 1)
        self.t.s.db.close()
        self.new_team()
        self.t.setup()
        self.assertEqual(self.t.get(), t)
        self.assertEqual(self.ego.call_count, 3)
        self.assertEqual(len(self.api.threads), 4)

    def test_foreign_paths_fail_before_rewriting(self):
        t, c = self.existing()
        p = self.base / "elsewhere"
        p.mkdir()
        c["cwd"] = str(p)
        self.t.save(t)
        with self.assertRaises(Rejected):
            self.t.setup()
        self.assertFalse((p / "AGENTS.md").exists())
        self.ego.assert_not_called()

    def test_local_skill_precedence_and_isolated_default(self):
        skill = Path.home() / ".codex/skills/brief/SKILL.md"
        team.atomic(skill, "---\nname: brief\ndescription: test\n---\n")
        self.assertEqual(self.t.available_skills()[str(skill)], "brief")
        with (
            patch("settings.desktop", return_value=False),
            patch.dict(os.environ, BANZI_DISCOVER_DESKTOP_SKILLS="0"),
        ):
            self.assertNotIn(str(skill), self.t.available_skills())
            with self.assertRaises(Rejected):
                extensions.approved_servers()

    def test_authored_desktop_skill_can_bind_to_an_existing_guest(self):
        t, _ = self.existing()
        uid = "a" * 64
        t["people"][uid] = dict(name="Guest")
        self.t.save(t)
        guest = self.t.chat(t, t["members"]["deputy"], uid)
        item = dict(
            op="create-skill",
            name="notes",
            description="Check notes",
            instructions="Summarize the supplied notes.",
        )
        deputy.save_instructions(self.t, item)
        path = self.base / "imported-skills" / "notes" / "SKILL.md"
        self.assertEqual(self.t.available_skills()[str(path)], "notes")
        self.assertFalse((self.root / "imported-skills").exists())
        self.t.bind("deputy", "local", str(path))
        profile = self.t.s.get("isolate:" + guest["cid"])
        with patch("guest_config.BASE", self.base):
            cwd, _, permissions = guest_config._validated(profile)
            self.assertIn(f"'{path.parent}'='read'", permissions)
            self.assertNotIn(f"'{path.parent.parent}'", permissions)
            # A sibling workspace must still fail the desktop config check.
            private = self.root / "imported-skills" / "other"
            private.mkdir(parents=True)
            with self.assertRaises(guest_config.GuestConfigError):
                guest_config._validated(isolation.profile(cwd, [private]))
        deputy.save_instructions(
            self.t, dict(item, op="revise-skill", instructions="Review notes.")
        )
        self.assertIn("Review notes.", path.read_text("utf8"))
        self.t.bind("deputy", "unbind", "notes")
        self.assertNotIn(
            str(path.parent), self.t.s.get("isolate:" + guest["cid"])["args"][3]
        )
        with patch("settings.desktop", return_value=False):
            self.assertEqual(
                team.imported_skills(self.root), self.root / "imported-skills"
            )
            self.assertNotIn(str(path), self.t.available_skills())

    def test_pre_upgrade_queue_does_not_change_on_steer(self):
        _, c = self.existing()
        d = Dispatcher(self.t)
        b = dict(queue_id="old", dm_hint=True, text="question", via="飞书", files=[])
        self.assertEqual(d.note(c, b), "【飞书】question\n" + LEGACY_HINTS[0])
        b["queue_text"] = "captured input"
        self.assertEqual(d.note(c, b), "captured input")
        for hint in DESKTOP_HINTS:
            self.assertEqual(without_channel_hint("q\n" + hint), "q")

    def test_both_catalogues_use_same_public_assets(self):
        self.assertEqual(
            set(settings.DESKTOP_AVATARS), set(settings.DESKTOP_AVATARS.values())
        )
        self.assertEqual(settings.avatar_number("56"), "01")
        with patch("settings.desktop", return_value=False):
            self.assertEqual(settings.avatar_number("56"), "56")
