"""Use ordinary workspace files for Codex, including previously installed chats."""

import os
from threading import RLock
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import team
from messages import Collaboration
from native import Rejected


class WorkspaceGuide(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        source = (team.GUIDES / "ego.md").read_bytes()
        self.enterContext(patch.object(team, "GUIDES", base / "guides"))
        self.enterContext(patch.object(team, "BASE", base))
        self.enterContext(patch("extensions.instructions", return_value=[]))
        self.enterContext(patch.dict(os.environ, BANZI_LANG="zh"))
        self.enterContext(patch("settings.desktop", return_value=True))
        self.source = team.GUIDES / "ego.md"
        team.GUIDES.mkdir()
        self.source.write_bytes(source)
        team.atomic(team.GUIDES / "banzi-common" / "牛.md", "Role guide.")
        team.atomic(base / "skills" / "assistant" / "SKILL.md", "我的类型是牛。../banzi-common/牛.md")
        self.t = object.__new__(team.Team)
        self.t.root = base / "workspace"
        self.member = dict(id="a" * 32, name="Scout", kind="牛", role="Assistant", duty="Check",
                           spaceName="Scout · aa0011", personal="assistant", business={})
        self.owner = self.chat("owner")

    def chat(self, uid, group=False):
        mid = self.member["id"]
        cwd = self.t.root / "项目" / ("班长" if uid == "owner" else uid) / mid
        cwd.mkdir(parents=True)
        return dict(uid=uid, group=group, member=mid, cid=uid + ":" + mid, cwd=str(cwd))

    def guide(self, c, **kw):
        self.t.guide(self.member, c, state=dict(chats={}), **kw)

    def test_same_local_path_after_upgrade_and_fresh_install(self):
        chats = self.owner, self.chat("b" * 64), self.chat("c" * 64, group=True)
        for desktop in (True, False):
            for lang, locale in enumerate(("zh", "en")):
                with patch("settings.desktop", return_value=desktop), patch.dict(os.environ, BANZI_LANG=locale):
                    for c in chats:
                        cwd = Path(c["cwd"])
                        path, copy = cwd / "AGENTS.md", cwd / ".banzi-ego.md"
                        self.guide(c)
                        guide = path.read_text("utf8")
                        self.assertIn(team.EGO_GUIDE[lang] + " .banzi-ego.md\n", guide)
                        self.assertNotIn(str(self.source), guide)
                        self.assertEqual(copy.read_text("utf8"), self.source.read_text("utf8"))
                        note = "\ufeff# My own note about " + str(self.source) + "\r\n"
                        expected = note + guide.replace("\n", "\r\n")
                        path.write_bytes(expected.replace(".banzi-ego.md", str(self.source)).encode())
                        copy.unlink()
                        self.guide(c, refresh_only=True)
                        self.assertEqual(path.read_bytes(), expected.encode())
                        self.assertEqual(copy.read_text("utf8"), self.source.read_text("utf8"))
                        with patch.object(team._ProfileFiles, "replace", side_effect=AssertionError("no-op")):
                            self.guide(c, refresh_only=True)

    def test_refresh_replaces_busy_rule_but_keeps_original_space_and_local_notes(self):
        for chat in (self.owner, self.chat("b" * 64), self.chat("c" * 64, group=True)):
            with self.subTest(uid=chat["uid"]):
                self.guide(chat)
                cwd = Path(chat["cwd"])
                path, copy = cwd / "AGENTS.md", cwd / ".banzi-ego.md"
                original = path.read_bytes() + b"\nLocal note.\n"
                path.write_bytes(original)
                copy.write_text("Stop on a busy space or a handoff in progress.", encoding="utf8")
                self.guide(chat, refresh_only=True)
                self.assertEqual(path.read_bytes(), original)
                guide = copy.read_text("utf8")
                self.assertEqual(guide, self.source.read_text("utf8"))
                self.assertNotIn("占用或交接中均停止", guide)
                self.assertNotIn("a busy space or a handoff in progress", guide)
                self.assertNotIn("主对话和协作单共用固定空间", guide)
                self.assertNotIn("share a fixed space", guide)
                for rule in ("旧协作单", "2、4、8 秒", "最多重查 3 次", "禁止强占、借用或补建",
                             "older team requests", "2, 4 and 8 seconds", "at most 3 rechecks",
                             "only after release", "原账号和原单", "original account and request",
                             "不占着等待", "before waiting"):
                    self.assertIn(rule, guide)
                for token in ("user_control", "agentDelegatedToUser", "claimTaskSpace(id)",
                              'await task.finish({keep:"all"})'):
                    self.assertEqual(guide.count(token), 2)

    def test_dedicated_scope_is_only_in_the_request_not_in_the_shared_guide(self):
        job = dict(id="msg:" + "d" * 32, via=Collaboration.VIA, dialog="request", thread="thread",
                   help=dict(destination=self.owner["cid"], separate=True))
        self.assertEqual(Collaboration.space_hint(job), "")
        job["help"]["temporarySpace"] = True
        scope = Collaboration.space_scope(job)
        self.assertTrue(scope)
        guide = self.source.read_text("utf8")
        for phrase in ("仅在确需浏览器且允许创建时申请", "不取 `directory.json`", "以回执的 `name`",
                       "整单结束后由班子核实归属", "only if browsing is needed and creation is allowed",
                       "Do not use the fixed scope", "receipt's `name`", "Once the entire request ends"):
            self.assertIn(phrase, guide)
        chats = self.owner, self.chat("b" * 64), self.chat("c" * 64, group=True)
        for lang, locale in enumerate(("zh", "en")):
            with patch.dict(os.environ, BANZI_LANG=locale):
                marker = ("【协作临时空间】", "[Temporary help space]")[lang]
                hint = Collaboration.space_hint(job)
                self.assertIn(marker, hint)
                self.assertIn("scope=" + scope, hint)
                self.assertIn(marker, guide)
                self.assertNotIn(scope, guide)
                for c in chats:
                    self.guide(c)
                    path = Path(c["cwd"]) / "AGENTS.md"
                    fresh = path.read_text("utf8") + "\nMy own local note.\n"
                    self.assertIn(marker, fresh)
                    self.assertIn(team.RECOVERY[lang], fresh)
                    self.assertNotIn(scope, fresh)
                    old = fresh.replace(team.EGO_CLAIM[lang], team.FIXED_EGO_CLAIM[lang])
                    self.assertNotIn(marker, old)
                    path.write_bytes(old.encode())
                    self.guide(c, refresh_only=True)
                    self.assertEqual(path.read_text("utf8"), fresh)
                    edited = old.replace(team.FIXED_EGO_CLAIM[lang], "Custom space instructions.")
                    path.write_bytes(edited.encode())
                    self.guide(c, refresh_only=True)
                    self.assertEqual(path.read_text("utf8"), edited)

    def test_repair_copy_and_roll_back_without_changing_guide(self):
        self.guide(self.owner)
        cwd = Path(self.owner["cwd"])
        copy, path = cwd / ".banzi-ego.md", cwd / "AGENTS.md"
        old, saved = copy.read_bytes(), path.read_bytes()
        self.source.write_text("Updated guide.", encoding="utf8")
        batch = team._ProfileFiles()
        self.guide(self.owner, batch=batch)
        self.assertEqual(copy.read_bytes(), old)
        written = []
        batch.install(written)
        self.assertEqual(written, [copy])
        batch.restore(copy)
        self.assertEqual(copy.read_bytes(), old)
        self.guide(self.owner, refresh_only=True)
        self.assertEqual(copy.read_text("utf8"), "Updated guide.")
        self.assertEqual(path.read_bytes(), saved)

    def test_hard_link_rejected_before_publishing_reference(self):
        cwd = Path(self.owner["cwd"])
        other = self.t.root / "other.md"
        other.write_text("Private note.", encoding="utf8")
        copy = cwd / ".banzi-ego.md"
        copy.hardlink_to(other)
        with self.assertRaises(Rejected):
            self.guide(self.owner)
        self.assertFalse((cwd / "AGENTS.md").exists())
        self.assertEqual(other.read_text("utf8"), "Private note.")

    def test_linked_source_cannot_be_copied_into_another_chat(self):
        other = self.t.root / "other.md"
        other.hardlink_to(self.source)
        with self.assertRaises(Rejected):
            self.guide(self.owner)
        self.assertFalse((Path(self.owner["cwd"]) / ".banzi-ego.md").exists())

    def test_one_failed_owner_copy_isolated_then_retried_on_hot_refresh(self):
        chats = self.owner, self.chat("f" * 64, group=True)
        self.t.lock = RLock()
        self.member["ready"] = True
        self.t.mockapi = True
        self.t.s = SimpleNamespace(lock=self.t.lock, get=lambda _: None)
        state = dict(chats={c["cid"]: c for c in chats}, people={chats[1]["uid"]: {}},
                     members={self.member["id"]: self.member}, revoked=[])
        self.t.get = lambda: state
        for c in chats:
            c.update(thread="chat-" + c["uid"], verifiedProfile="ok")
            self.guide(c)
            cwd = Path(c["cwd"])
            path = cwd / "AGENTS.md"
            team.atomic(path, path.read_text("utf8").replace(".banzi-ego.md", str(self.source)))
            (cwd / ".banzi-ego.md").unlink()
        owner, group = [Path(c["cwd"]) for c in chats]
        copy = owner / ".banzi-ego.md"
        replace = team._ProfileFiles.replace

        def locked(path, data):
            if path == copy:
                raise PermissionError("busy")
            replace(path, data)

        helper = Collaboration(SimpleNamespace(team=self.t, s=self.t.s))
        folder = helper.directory(self.owner)
        with (patch.object(team._ProfileFiles, "replace", side_effect=locked),
              patch("team._roster"), patch("builtins.print") as warn):
            self.t.refresh_collaboration()
            self.assertIn(str(self.source), (owner / "AGENTS.md").read_text("utf8"))
            self.assertIn(".banzi-ego.md", (group / "AGENTS.md").read_text("utf8"))
            self.assertTrue((group / ".banzi-ego.md").is_file())
            self.t.sync(startup=True)
            self.assertEqual(warn.call_count, 2)
            helper._refresh_guide(self.owner, folder)
            self.assertNotIn(folder, helper.refreshed_guides)
            self.assertFalse(copy.exists())
        helper._refresh_guide(self.owner, folder)
        self.assertIn(folder, helper.refreshed_guides)
        self.assertEqual(copy.read_text("utf8"), self.source.read_text("utf8"))
        self.assertIn(".banzi-ego.md", (owner / "AGENTS.md").read_text("utf8"))
