"""Existing-workspace checks, with fake transports and no machine credentials."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import os
import json
import shutil
import zipfile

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


class ExternalSkillSource(TestCase):
    """No live workspace, credentials or Skill execution."""

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.src = self.home / "note-taker"
        self.src.mkdir()
        self.entry = self.src / "SKILL.md"
        self.entry.write_bytes(self.header())

    @staticmethod
    def header(name="note-taker"):
        return f'---\nname: "{name}"\ndescription: Take notes\n---\nNotes.\n'.encode()

    def stage(self, src, **opts):
        temp = Path(self.enterContext(TemporaryDirectory(dir=self.home)))
        result = team.external_source(src, temp, **opts)
        self.assertEqual(result, temp / self.src.name)
        self.assertEqual(team.skill(result / "SKILL.md"), self.src.name)
        return result

    def archive(self, items):
        path = self.home / "attachment.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, content in items:
                z.writestr(name, content)
        return path

    def test_directory_entry_and_standalone_attachment(self):
        resource = self.src / "scripts" / "task.py"
        resource.parent.mkdir()
        resource.write_bytes(b"raise AssertionError('must not execute')")
        for source in (self.src, str(self.entry)):
            copied = self.stage(source)
            self.assertEqual((copied / "scripts/task.py").read_bytes(), resource.read_bytes())
        single = self.stage(self.entry, attachment=True)
        self.assertEqual(list(single.iterdir()), [single / "SKILL.md"])
        self.assertEqual(self.entry.read_bytes(), self.header())
        with self.assertRaises(Rejected):
            self.stage(self.src, attachment=True)
        with self.assertRaises(Rejected):
            self.stage(str(self.src.name))

    def test_root_and_wrapped_archive_keep_resources(self):
        for prefix in ("", "note-taker/"):
            items = [("SKILL.md", self.header()), ("references/check.md", b"Check."),
                     ("scripts/example.py", b"raise AssertionError()"), ("assets/item", b"\0\xff")]
            path = self.archive(([("note-taker/", b"")] if prefix else []) +
                                [(prefix + name, data) for name, data in items])
            original = path.read_bytes()
            staged = self.stage(path, attachment=True)
            for name, data in items:
                self.assertEqual((staged / name).read_bytes(), data)
            self.assertEqual(path.read_bytes(), original)

    def test_reject_unsafe_archive_members_and_conflicts(self):
        link = zipfile.ZipInfo("link")
        link.external_attr = 0o120777 << 16
        reparse = zipfile.ZipInfo("junction")
        reparse.external_attr = 0x400
        for name in ("../outside", "/outside", "C:/outside", r"..\outside", "bad:stream",
                     "NUL.txt", "com1/sub", "LPT².bin", "CON .txt", "x/../z", "z/.",
                     "a//b", "foo. ", "folder/SKILL.md", "skill.md", "nested.ZIP", link, reparse):
            with self.subTest(name=name), self.assertRaises(Rejected):
                self.stage(self.archive([("SKILL.md", self.header()), (name, b"data")]))
        for names in (("ABC", "abc"), ("assets/a", "ASSETS/b"), ("file", "file/ref"),
                      ("e\u0301", "\u00e9")):
            with self.subTest(names=names), self.assertRaises(Rejected):
                self.stage(self.archive([("SKILL.md", self.header())] + [(n, b"x") for n in names]))
        self.assertFalse((self.home / "outside").exists())

    def test_reject_invalid_headers_mixed_packages_and_excessive_sizes(self):
        header = self.header()
        samples = [
            [("pet/SKILL.md", header)],
            [("note-taker/SKILL.md", header), ("other/x", b"x")],
            [("SKILL.md", header.replace(b"name:", b"name: extra\nname:"))],
            [("SKILL.md", b"bad")],
            [("SKILL.md", header + (b" " * (1024 * 1024)))],
            [("SKILL.md", header)] + [(f"f{i}", b"") for i in range(512)],
        ]
        for name in (*team.MANAGEMENT, "banzi-deputy", "banzi-common", "member-1",
                     "nul", "name.bad", "name/other", ""):
            samples.append([("SKILL.md", self.header(name))])
        for i, items in enumerate(samples):
            with self.subTest(i=i), self.assertRaises(Rejected):
                self.stage(self.archive(items))
        self.entry.write_bytes(self.header("another"))
        with self.assertRaises(Rejected):
            self.stage(self.src)

    def test_reject_links_and_never_replace_existing_files(self):
        cached = self.home / "temp" / self.src.name
        cached.mkdir(parents=True)
        old = cached / "SKILL.md"
        old.write_bytes(b"local")
        with self.assertRaises(Rejected):
            team.external_source(self.src, cached.parent)
        self.assertEqual(old.read_bytes(), b"local")
        # Some Windows sandboxes prohibit creating even temporary hard links.
        lstat = Path.lstat

        def linked(path):
            if path == self.entry:
                return SimpleNamespace(st_nlink=2, st_mode=lstat(path).st_mode)
            return lstat(path)

        with patch.object(Path, "lstat", linked), self.assertRaises(Rejected):
            self.stage(self.entry)
        self.assertEqual(old.read_bytes(), b"local")


class StandaloneModels(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(
            os.environ, BANZI_MODEL="", BANZI_LANG="zh", BANZI_DISCOVER_DESKTOP_SKILLS="0"
        ))
        self.enterContext(patch("settings.desktop", return_value=False))
        self.provider = SimpleNamespace(model="custom", effort="", custom=False)
        self.enterContext(patch("provider_config.active", return_value=self.provider))
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        api = DemoAgent()
        api.models = Mock(return_value={"regular": ["high", "medium"], "custom": [""]})
        self.t = team.Team(
            folder, api=api, ego=Mock(side_effect=range(10)), codec=EphemeralCodec()
        )
        self.addCleanup(self.t.s.db.close)

    def test_configured_model_hiring_and_model_only_edits(self):
        self.t.setup()
        with patch("site_app.Bridge"):
            app = App(self.t, 0)
        first = app.handle("owner", "members", {})
        self.assertEqual(first["models"]["custom"], [""])
        self.assertEqual(first["rows"][0]["model"], "custom")
        self.assertEqual(first["rows"][0]["effort"], "")
        card = dict(name="Finch", role="Editor", kind="牛", avatar="01",
                    duty="Review notes", model="custom")
        mid = app.handle("owner", "hire", card)["mid"]
        self.assertEqual(self.t.get()["members"][mid]["effort"], "")
        app.handle("owner", "edit", dict(mid=mid, model="regular", effort="high"))
        with self.assertRaises(Rejected):
            app.handle("owner", "edit", dict(mid=mid, effort=""))
        with self.assertRaises(Rejected):
            app.handle("owner", "edit", dict(mid=mid, model="custom", effort="high"))
        plan = dict(request="x", changes=[dict(op="edit", name="Finch", changes={"model": "custom"})])
        steps = deputy.prepare(self.t, self.t.get(), plan, dict(request="x", actions=["edit"]))
        self.assertEqual(steps[0][3], dict(model="custom", effort=""))
        app.handle("owner", "edit", dict(mid=mid, model="custom"))
        self.assertEqual(self.t.get()["members"][mid]["effort"], "")
        self.provider.model = "regular"
        self.t.setup()
        self.assertEqual(self.t.get()["members"]["deputy"]["model"], "custom")

    def test_legacy_generated_profile_keeps_personal_notes_across_role_changes(self):
        self.t.setup()
        mid = self.t.hire(dict(name="Finch", role="Editor", duty="Review",
                               kind="牛", avatar="01", model="custom"))
        data = self.t.get()
        cwd = Path(data["chats"]["owner:" + mid]["cwd"])
        profile = cwd / "guidance" / data["members"][mid]["personal"] / "SKILL.md"
        note = "## Personal notes\nFinch previously handled reviews as an Ox.\n"
        before = profile.read_text("utf8").partition("<!-- banzi:personal-notes -->")[0]
        profile.write_text(before + note, "utf8")
        for kind in ("马", "牛"):
            self.t.edit(mid, {"kind": kind})
            self.t.sync()
            current = profile.read_text("utf8")
            self.assertTrue(current.endswith(note))
            self.assertIn(str(team.GUIDES / "banzi-common" / (kind + ".md")), current)
            self.assertIn("类型为" + kind, (cwd / "AGENTS.md").read_text("utf8"))
        self.assertEqual(self.t.get()["chats"], data["chats"])

    def test_first_guide_and_restarted_guide_include_workspace_help(self):
        self.t.setup()
        t = self.t.get()
        mid = "deputy"
        uid = "b" * 64
        t["people"][uid] = dict(name="Guest")
        guest = self.t.chat(t, t["members"][mid], uid)
        owner = t["chats"]["owner:" + mid]
        for restart in (False, True):
            if restart:
                self.t.setup()
            for chat in (owner, guest):
                guide = (Path(chat["cwd"]) / "AGENTS.md").read_text("utf8")
                self.assertEqual(guide.count(".banzi-help/directory.json"), 2 if chat is owner else 1)
                self.assertEqual(guide.count(".banzi-help/space-request-<id>.json"), int(chat is owner))
                self.assertEqual(guide.count(".banzi-help/ask-<id>.json"), 1)
                self.assertEqual(guide.count(".banzi-help/reply-<id>.json"), 1)
                self.assertEqual(guide.count('"followUpTo"'), 1)
                self.assertIn(team.HELP_CHECK_UPDATES[0], guide)
                if chat is guest:
                    self.assertNotIn("codex://threads/", guide)
                    self.assertNotIn(owner["cwd"], guide)
                    self.assertNotIn(owner["thread"], guide)

    def test_configured_effort_overrides_medium_when_supported(self):
        self.provider.model = "regular"
        self.provider.effort = "high"
        self.t.setup()
        self.assertEqual(self.t.get()["members"]["deputy"]["effort"], "high")

    def test_explicit_model_override_does_not_inherit_another_models_effort(self):
        self.provider.effort = "high"
        with patch.dict(os.environ, BANZI_MODEL="regular"):
            self.t.setup()
        deputy_card = self.t.get()["members"]["deputy"]
        self.assertEqual((deputy_card["model"], deputy_card["effort"]), ("regular", "medium"))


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

    def _hire_editor(self, name):
        card = dict(
            name=name, role="Editor", kind="牛", avatar="56", duty="Review notes",
            model="demo", effort="medium",
        )
        return self.t.hire(card)

    def _guide(self, chat):
        return (Path(chat["cwd"]) / "AGENTS.md").read_text("utf8")

    def _check_help(self, guide, lang, *, owner):
        # Space recovery shares the chat directory, but has a separate request schema.
        guide = guide.replace(team.RECOVERY[0 if lang == "zh" else 1], "")
        for path in ("directory.json", "ask-<id>.json", "reply-<id>.json"):
            self.assertEqual(guide.count(".banzi-help/" + path), 1)
        for field in ("members", "name", "role", "[A-Za-z0-9_-]{12,48}", "status",
                      "queued", "running", "uncertain", "failed", "reason", "done", "answer"):
            self.assertIn(field, guide)
        start = guide.index('{"scope":')
        example, end = json.JSONDecoder().raw_decode(guide[start:])
        self.assertEqual(set(example), {"scope", "to", "task"})
        change = guide.index('{"scope":', start + end)
        update, _ = json.JSONDecoder().raw_decode(guide[change:])
        self.assertEqual(set(update), {"scope", "to", "task", "followUpTo"})
        self.assertEqual(guide.count('"followUpTo"'), 1)
        locale = 0 if lang == "zh" else 1
        self.assertIn("逐单补充" if lang == "zh" else "one update per request", guide)
        self.assertIn("禁止另发普通单" if lang == "zh" else "Never send a change as a separate task", guide)
        for state in ("queued", "pending", "received", "uncertain", "failed", "reason"):
            self.assertIn(state, team.HELP_FOLLOW_REPLY[locale])
        self.assertIn(team.HELP_FOLLOW_REPLY[locale], guide)
        self.assertIn(team.HELP_CHECK_UPDATES[locale], guide)
        self.assertIn("子代理 ID" if lang == "zh" else "subagent ID", guide)
        self.assertIn("不传凭据" if lang == "zh" else "Never include credentials", guide)
        self.assertIn("不重复派单" if lang == "zh" else "dispatch twice", guide)
        self.assertEqual("桌面原对话工具" in guide or "desktop thread tools" in guide, owner)

    def _planner(self):
        self.existing()
        for kind in ("牛", "马"):
            rel = "banzi-common/" + kind + ".md"
            shutil.copyfile(team.GUIDES / rel, self.base / "skills" / rel)
        avatar = next(x["no"] for x in self.t.avatars if x["kind"] == "马")
        mid = self.t.hire(dict(name="Before", role="Planner", duty="Plan",
                               kind="马", avatar=avatar, model="demo", effort="medium"))
        self.t.bind(mid, "local", str(self.base / "skills/brief/SKILL.md"))
        data = self.t.get()
        data["apps"][mid] = {"version": "kept"}
        uid = "a" * 64
        data["people"][uid] = dict(name="Guest")
        self.t.save(data)
        self.t.chat(data, data["members"][mid], uid)
        self.ego.reset_mock()
        path = self.base / "skills" / data["members"][mid]["personal"] / "SKILL.md"
        self.note = "Before 的历史经验。我的类型是马。../banzi-common/马.md"
        path.write_text(path.read_text("utf8") + "\n" + self.note + "\n", "utf8")
        return mid, path

    def test_desktop_switch_keeps_shared_personal_guide_and_separate_chats(self):
        mid, path = self._planner()
        before = self.t.get()
        old = before["members"][mid]
        original = path.read_bytes()
        with (
            patch.object(self.t, "client", side_effect=AssertionError("thread/resume")),
            patch.object(self.t, "model_options", side_effect=AssertionError("model/list")),
        ):
            self.t.edit(mid, {"kind": "牛"})
            with patch.object(self.t, "save", side_effect=AssertionError("no-op")):
                self.t.edit(mid, {"kind": "牛"})
        after = self.t.get()
        now = after["members"][mid]
        self.assertEqual(now["kind"], "牛")
        self.assertEqual(now["kindHistory"][team.date.today().isoformat()], "牛")
        self.assertEqual(next(x["kind"] for x in self.t.avatars if x["no"] == now["avatar"]), "牛")
        for k in old.keys() - {"kind", "avatar"}:
            self.assertEqual(old[k], now[k], k)
        for k in ("chats", "people", "apps"):
            self.assertEqual(before[k], after[k])
        self.assertIn("我的类型是牛。", path.read_text("utf8"))
        self.assertIn("../banzi-common/牛.md", path.read_text("utf8"))
        self.assertIn(self.note, path.read_text("utf8"))
        owners = [c for c in after["chats"].values() if c["member"] == mid]
        self.assertEqual(len(owners), 2)
        for c in owners:
            self.assertIn("类型为牛", self._guide(c))
            self.assertIn(str(path), self._guide(c))
            self.assertIn(old["business"]["brief"], self._guide(c))
        self.t.edit(mid, {"kind": "马", "avatar": old["avatar"]})
        self.assertEqual(original, path.read_bytes())
        self.ego.assert_not_called()

    def test_desktop_dialog_survives_role_changes_and_keeps_original_scope(self):
        import dialogs
        mid, _ = self._planner()
        t = self.t.get()
        original = [c for c in t["chats"].values() if c["member"] == mid]
        self.assertEqual(len(original), 2)
        children = [dialogs.create(self.t, c, "Draft") for c in original]
        with patch("team.is_guest_enabled", return_value=True):
            self.t.edit(mid, dict(kind="牛", name="After", role="Editor", duty="Review"))
        self.ego.assert_not_called()
        self.assertEqual(self.t.get()["members"][mid]["spaceName"], t["members"][mid]["spaceName"])
        for c,child in zip(original,children):
            self.assertEqual(self.t.get()["chats"][c["cid"]], c)
            self.assertTrue(dialogs.matches(self.t,c,child))
            self.assertEqual(child["uid"], c["uid"])
            self.assertEqual(child["cwd"], c["cwd"])
            self.assertTrue(self.api.read(child)["name"].startswith("After · Draft"))
            self.assertEqual(self.api.read(child)["turns"],[])
            self.assertEqual(child.get("verifiedProfile"), c.get("verifiedProfile"))

    def test_desktop_switch_and_rename_avoids_resuming_or_replacing_threads(self):
        mid, path = self._planner()
        before = self.t.get()
        with (
            patch("team.is_guest_enabled", return_value=True),
            patch.object(self.api, "update", side_effect=AssertionError("thread/resume")),
        ):
            self.t.edit(mid, dict(kind="牛", name="After", role="Editor", duty="Review"))
        self.t.bind(mid, "local", str(self.base / "skills/operations/SKILL.md"))
        after = self.t.get()
        m = after["members"][mid]
        self.assertEqual(before["chats"], after["chats"])
        self.assertEqual(m["spaceName"], before["members"][mid]["spaceName"])
        self.assertEqual(set(m["business"]), {"brief", "operations"})
        for c in after["chats"].values():
            if c["member"] == mid:
                self.assertEqual(self.api.read(c)["name"], "After")
                self.assertIn("After · Editor", self._guide(c))
        self.assertIn(self.note, path.read_text("utf8"))
        self.assertIn("我的名字是After。我的类型是牛。我的岗位是Editor。", path.read_text("utf8"))
        self.assertIn("我负责Review。", path.read_text("utf8"))
        self.assertIn("After", self._guide(after["chats"]["owner:deputy"]))
        self.ego.assert_not_called()

    def test_rejects_guest_wrong_avatar_and_unverified_role_guide(self):
        mid, path = self._planner()
        before = self.t.get()
        with patch("site_app.Bridge"):
            app = App(self.t, 19191)
        with self.assertRaises(Rejected):
            app.handle("guest", "edit", dict(mid=mid, kind="牛"))
        with self.assertRaises(Rejected):
            self.t.edit(mid, dict(kind="牛", avatar=before["members"][mid]["avatar"]))
        with self.assertRaises(Rejected):
            self.t.edit(mid, dict(kind="牛", personal="other"))
        path.write_text(path.read_text("utf8").replace("/马.md", "/牛.md", 1), "utf8")
        raw = path.read_bytes()
        with self.assertRaises(Rejected):
            self.t.edit(mid, dict(kind="牛"))
        self.assertEqual(before, self.t.get())
        self.assertEqual(path.read_bytes(), raw)

    def test_legacy_header_and_splitting_rename_from_switch(self):
        mid, path = self._planner()
        original = path.read_text("utf8")
        legacy = original.replace("我的名字是Before。我的类型是马。",
                                  "## 身份\n你的名字是Before。你的类型是马，")
        path.write_text(legacy, "utf8")
        with patch.object(self.api, "update", side_effect=AssertionError("thread/resume")):
            self.t.edit(mid, dict(name="After"))
            self.t.edit(mid, dict(kind="牛"))
        saved = path.read_text("utf8")
        self.assertIn("你的名字是After。你的类型是牛，", saved)
        self.assertIn(self.note, saved)

    def test_save_failure_rolls_back_all_guides_and_chat_names(self):
        mid, path = self._planner()
        before = self.t.get()
        files = [path, self.base / "skills/banzi-common/SKILL.md"]
        files += [Path(c["cwd"]) / "AGENTS.md" for c in before["chats"].values()]
        raw = {f: f.read_bytes() for f in files}
        with (
            patch("team.is_guest_enabled", return_value=True),
            patch.object(self.t, "save", side_effect=OSError("full disk")),
            self.assertRaises(OSError),
        ):
            self.t.edit(mid, dict(kind="牛", name="After", role="Editor"))
        self.assertEqual(before, self.t.get())
        for f in files:
            self.assertEqual(raw[f], f.read_bytes())
        for c in before["chats"].values():
            if c["member"] == mid:
                self.assertEqual(self.api.read(c)["name"], "Before")
        self.ego.assert_not_called()

    def test_owner_guides_allow_direct_help_on_upgrade_and_first_hire(self):
        _, original = self.existing()
        owners = [original]
        create = self.api.create
        first_guides = {}

        def capture(member, chat):
            # Read the initial guide before the post-hire sync can rewrite it.
            first_guides[chat["cid"]] = self._guide(chat)
            return create(member, chat)

        for lang, name, direct, approval, obsolete in (
            ("zh", "Finch", "可直接请其他成员协助", "无需另行授权", "需要协作时先获得用户授权"),
            ("en", "Pine", "ask other members directly", "without additional approval",
             "only contact another member with user authorization"),
        ):
            with self.subTest(lang=lang), patch.dict(os.environ, BANZI_LANG=lang):
                def check_guide(chat, guide):
                    self._check_help(guide, lang, owner=True)
                    self.assertIn(team.recovery_line(), guide)
                    self.assertEqual(guide.count(".banzi-help/space-request-<id>.json"), 1)
                    self.assertEqual(guide.count(".banzi-help/space-result-<id>.json"), 1)
                    self.assertNotIn("require_escalated", guide)
                    self.assertIn(direct, guide.lower())
                    self.assertIn(approval, guide.lower())
                    self.assertNotIn(obsolete, guide.lower())
                    others = [c for c in owners if c["cid"] != chat["cid"]]
                    self.assertEqual(guide.count("codex://threads/"), len(others))
                    for other in others:
                        self.assertIn("codex://threads/" + other["thread"], guide)

                with patch.object(self.api, "create", side_effect=capture) as start:
                    mid = self._hire_editor(name)
                    start.assert_called_once()
                new = self.t.get()["chats"]["owner:" + mid]
                owners.append(new)
                check_guide(new, first_guides[new["cid"]])
                for chat in owners:
                    check_guide(chat, self._guide(chat))
                # An existing workspace must pick up the policy again on startup.
                team.atomic(Path(original["cwd"]) / "AGENTS.md", obsolete)
                self.t.setup()
                check_guide(original, self._guide(original))
                self.assertEqual(self.t.get()["chats"][original["cid"]], original)

    def test_owner_help_excludes_revoked_retired_and_teammate_threads(self):
        _, original = self.existing()
        active, revoked, retired = [self._hire_editor(n) for n in ("Finch", "Pine", "Lark")]
        t = self.t.get()
        uid = "a" * 64
        t["people"][uid] = dict(name="Guest")
        guest = self.t.chat(t, t["members"][active], uid)
        t["revoked"].append("owner:" + revoked)
        t["members"][retired]["retired"] = True
        self.t.save(t)
        other = t["chats"]["owner:" + active]
        for lang in ("zh", "en"):
            with self.subTest(lang=lang), patch.dict(os.environ, BANZI_LANG=lang):
                self.t.sync()
                for owner, peer in ((original, other), (other, original)):
                    guide = self._guide(owner)
                    self.assertEqual(guide.count("codex://threads/"), 1)
                    self.assertIn("codex://threads/" + peer["thread"], guide)
                    self.assertNotIn(guest["thread"], guide)

    def test_teammate_guide_keeps_owner_collaboration_private(self):
        self.existing()
        mid = self._hire_editor("Finch")
        t = self.t.get()
        uid = "a" * 64
        t["people"][uid] = dict(name="Guest")
        guest = self.t.chat(t, t["members"][mid], uid)
        for lang, warning in (("zh", "禁止查看其他会话"), ("en", "Never inspect other chats")):
            with self.subTest(lang=lang), patch.dict(os.environ, BANZI_LANG=lang):
                self.t.sync()
                isolated = self._guide(guest)
                self._check_help(isolated, lang, owner=False)
                self.assertNotIn("space-request-<id>.json", isolated)
                self.assertNotIn("space-result-<id>.json", isolated)
                self.assertIn(warning, isolated)
                self.assertIn(
                    "无需另行授权" if lang == "zh" else "without additional approval", isolated
                )
                self.assertNotIn("codex://threads/", isolated)
                self.assertNotIn("可直接请其他成员协助", isolated)
                self.assertNotIn("ask other members directly", isolated.lower())
                for chat in t["chats"].values():
                    if chat["uid"] == "owner":
                        self.assertNotIn(chat["thread"], isolated)
                        self.assertNotIn(chat["cwd"], isolated)

    def test_refresh_collaboration_migrates_only_old_owner_lines_once(self):
        _, original = self.existing()
        current, english, revoked, retired = [
            self._hire_editor(name) for name in ("Finch", "Pine", "Lark", "Maple")
        ]
        t = self.t.get()
        uid = "a" * 64
        t["people"][uid] = dict(name="Guest")
        guest = self.t.chat(t, t["members"][current], uid)
        t["revoked"].append("owner:" + revoked)
        t["members"][retired]["retired"] = True
        self.t.save(t)
        chats = t["chats"]
        old = "需要协作时先获得用户授权。"
        expected = {}
        for chat, previous, replacement in (
            (original, "本项目协作原对话，仅经本人授权联系。", team.TEAM_HELP[0]),
            (chats["owner:" + current], old, team.TEAM_HELP[0]),
            (chats["owner:" + english], "Only contact another member with user authorization.",
             team.TEAM_HELP[1]),
            (chats["owner:" + revoked], old, old),
            (chats["owner:" + retired], old, old),
            (guest, old, old),
        ):
            path = Path(chat["cwd"]) / "AGENTS.md"
            # User-authored paragraphs can quote an old rule. Preserve them verbatim.
            header = f"# 保留自定义说明\n\nQuoted: {previous}\n"
            footer = "\n\n- Keep my workflow.  \n"
            team.atomic(path, header + previous + footer)
            expected[path] = header + replacement + footer
        self.t.refresh_collaboration()
        for path, content in expected.items():
            self.assertEqual(path.read_text("utf8"), content)
        with (patch.object(team, "atomic", side_effect=AssertionError("redundant write")),
              patch.object(team._ProfileFiles, "replace", side_effect=AssertionError("redundant write"))):
            self.t.refresh_collaboration()
        self.assertEqual(self.t.get(), t)

    def test_recovery_note_migrates_only_exact_owner_block_once(self):
        _, original = self.existing()
        path = Path(original["cwd"]) / "AGENTS.md"
        command = team._legacy_recovery_command()
        for lang, locale in enumerate(("zh", "en")):
            with patch.dict(os.environ, BANZI_LANG=locale):
                self.t.sync()
                new = team.recovery_line()
                guide = self._guide(original)
            self.assertIn(new, guide)
            self.assertIn("space_guard.py", new)  # Prevent old helpers re-inserting the command.
            self.assertNotIn(command, guide)
            self.assertNotIn("require_escalated", guide)
            self.assertNotIn("space-request.json", new)
            self.assertNotIn("space-result.json", new)
            self.assertEqual(len(new.splitlines()), 2)
            self.assertEqual(new.count("<id>"), 3)
            self.assertIn('[A-Za-z0-9_-]{12,48}', new)
            example, _ = json.JSONDecoder().raw_decode(new[new.index('{"scope":'):])
            self.assertEqual(set(example), {"scope", "id"})
            for status in ("ready", "pending", "failed", "uncertain"):
                self.assertIn(status, new)
            # Keep the saved language after a UI language change. Preserve handwritten text.
            prefix = "\ufeff# Guide\nQuoted: " + team.LEGACY_RECOVERY[lang] + "\n"
            expected = (prefix + guide + "\n- Keep my workflow.  \n").replace("\n", "\r\n")
            replacement = new.replace("\n", "\r\n") + "\r\n"
            with patch.dict(os.environ, BANZI_LANG="en" if lang == 0 else "zh"):
                for old in (None, team.LEGACY_RECOVERY[lang], team.APPROVAL_RECOVERY[lang]):
                    block = old + "\r\n" + command + "\r\n" if old else ""
                    body = expected.replace(replacement, block)
                    if old:
                        for raw, owner in ((body, False),
                                           (body.replace(command, command + " --custom"), True),
                                           (body.replace(block, "Note " + block), True),
                                           (body.replace(block, block + block), True),
                                           (body.replace("finish({", "custom({"), True)):
                            path.write_bytes(raw.encode())
                            self.t._refresh_help_guide(original, owner)
                            self.assertEqual(path.read_bytes(), raw.encode())
                    path.write_bytes(body.encode())
                    self.t._refresh_help_guide(original, True)
                    self.assertEqual(path.read_bytes(), expected.encode())
                    with patch.object(team._ProfileFiles, "replace", side_effect=AssertionError("repeat")):
                        self.t._refresh_help_guide(original, True)

    def test_refresh_collaboration_updates_existing_guides_without_rebuilding_them(self):
        _, original = self.existing()
        mid = self._hire_editor("Finch")
        t = self.t.get()
        guests = []
        for char in "abcd":
            uid = char * 64
            t["people"][uid] = dict(name="Guest " + char)
            guests.append(self.t.chat(t, t["members"][mid], uid))
        # Older installs retain this flag even after the original thread was linked.
        t["chats"][original["cid"]]["creating"] = True
        guests[0]["creating"] = True
        t["revoked"].append(guests[2]["cid"])
        guests[3].pop("verifiedProfile")
        self.t.save(t)
        link = "Finch codex://threads/" + t["chats"]["owner:" + mid]["thread"]
        for index, lang in enumerate(("zh", "en")):
            # Retain the saved language, original directory, custom text, BOM and CRLF.
            header = "\ufeff# My guide\r\n"
            footer = "\r\n\r\n- Keep this line.  \r\n"
            for chat in (original, *guests):
                if chat is original:
                    prior = team.OWNER_POLICY[index] + "\r\n" + link
                else:
                    prior = team.GUEST_SCOPE[index]
                    if chat is not guests[1]:
                        prior += "\r\n" + team.GUEST_POLICY[index]
                (Path(chat["cwd"]) / "AGENTS.md").write_bytes((header + prior + footer).encode())
            with patch.dict(os.environ, BANZI_LANG="zh" if lang == "en" else "en"):
                self.t.refresh_collaboration()
            for chat in (original, *guests):
                path = Path(chat["cwd"]) / "AGENTS.md"
                owner = chat is original
                if owner:
                    body = team.TEAM_HELP[index] + "\n" + link
                elif chat["cid"] in t["revoked"] or not chat.get("verifiedProfile"):
                    body = team.GUEST_SCOPE[index] + "\n" + team.GUEST_POLICY[index]
                else:
                    body = team.GUEST_SCOPE[index] + "\n" + team.GUEST_HELP[index]
                self.assertEqual(path.read_bytes(), (header + body.replace("\n", "\r\n") + footer).encode())
                if chat in (original, guests[0], guests[1]):
                    self._check_help(self._guide(chat), lang, owner=owner)
            with patch.object(team._ProfileFiles, "replace", side_effect=AssertionError("redundant write")):
                self.t.refresh_collaboration()
        self.assertEqual(self.t.get(), t)

    def test_follow_ups_inserted_after_original_receipt_in_existing_guides(self):
        _, owner = self.existing()
        mid = self._hire_editor("Finch")
        t = self.t.get()
        uid = "a" * 64
        t["people"][uid] = dict(name="Guest")
        guest = self.t.chat(t, t["members"][mid], uid)
        self.t.save(t)
        contact = "Finch codex://threads/" + t["chats"]["owner:" + mid]["thread"]
        for i, lang in enumerate(("zh", "en")):
            expected = {}
            for chat in (owner, guest):
                path = Path(chat["cwd"]) / "AGENTS.md"
                owner_chat = chat is owner
                policy = [team.OWNER_POLICY[i]] if owner_chat else [team.GUEST_SCOPE[i], team.GUEST_POLICY[i]]
                # Existing .35 guides can include personal lines between the generated instructions.
                prefix = ["\ufeff# Keep the header", *policy, team.HELP_DIRECTORY[i],
                          team.HELP_REQUEST[i], "My workflow stays here.  ", team.HELP_REPLY[i]]
                suffix = ([team.OWNER_FALLBACK[i], contact] if owner_chat else []) + [
                    "My footer", f"> {team.HELP_DIRECTORY[i]}", "",
                ]
                path.write_bytes("\r\n".join([*prefix, *suffix]).encode())
                expected[path] = "\r\n".join([
                    *prefix, team.HELP_FOLLOW_UP[i], team.HELP_FOLLOW_REPLY[i],
                    team.HELP_CHECK_UPDATES[i], *suffix,
                ]).encode()
            with patch.dict(os.environ, BANZI_LANG="en" if lang == "zh" else "zh"):
                self.t.refresh_collaboration()
                with patch.object(team._ProfileFiles, "replace", side_effect=AssertionError("rewritten")):
                    self.t.refresh_collaboration()
            for path, contents in expected.items():
                self.assertEqual(path.read_bytes(), contents)
        self.assertEqual(self.t.get(), t)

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
