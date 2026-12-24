"""Member-private referral documents, using only temporary homes and fake transports."""

import os
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import guest_config
import referral
import team
from demo import DemoAgent, EphemeralCodec
from native import Rejected


def documents(slug="notes"):
    return {
        slug: {
            "SKILL.md": (
                f"---\nname: {slug}\ndescription: Portable workflow for {slug}.\n---\n\n"
                "Check the evidence.\n"
            ),
            "references/check.md": "Extra notes.\n",
        }
    }


class ReferralInstall(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = self.base / "工作区"
        self.enterContext(patch.dict(
            os.environ, BANZI_LANG="zh", BANZI_ALLOW_GUESTS="1",
            BANZI_DISCOVER_DESKTOP_SKILLS="0", BANZI_MODEL="",
        ))
        self.enterContext(patch("pathlib.Path.home", return_value=self.base / "user"))
        self.enterContext(patch("provider_config.active", return_value=None))
        self.desktop = self.enterContext(patch("settings.desktop", return_value=False))
        self.enterContext(patch("guest_config.BASE", self.base))
        for name in ("avatars.json", "template.md"):
            shutil.copyfile(team.BASE / name, self.base / name)
        self.enterContext(patch("team.BASE", self.base))
        for slug in (*team.MANAGEMENT, "brief", "banzi-common"):
            team.atomic(self.base / "skills" / slug / "SKILL.md", documents(slug)[slug]["SKILL.md"])
        team.atomic(self.base / "skills/banzi-deputy/SKILL.md", "类型是牛。读 ../banzi-common/牛.md。")
        self.api = DemoAgent()
        self.spaces = Mock(side_effect=range(10, 40))

    def start(self, desktop=False):
        self.desktop.return_value = desktop
        self.t = team.Team(self.root, api=self.api, ego=self.spaces, codec=EphemeralCodec())
        self.addCleanup(self.t.s.db.close)
        self.t.setup()
        self.imported = team.imported_skills(self.root)
        self.card = dict(name="Scout", role="Reviewer", kind="牛", avatar="56" if desktop else "01",
                         duty="Review evidence", model="demo", effort="medium")

    def hire(self, name="Scout"):
        return self.t.hire(dict(self.card, name=name), skills=["brief", "notes"], portable=documents())

    def check_member(self, desktop):
        self.start(desktop)
        mid = self.hire()
        root = self.base if desktop else self.root
        path = root / "imported-skills/.referrals" / mid / "notes"
        state = self.t.get()
        member = state["members"][mid]
        self.assertEqual(member["business"]["notes"], str(path / "SKILL.md"))
        self.assertEqual(team.skill(path / "SKILL.md"), "notes")
        for name, value in documents()["notes"].items():
            self.assertEqual((path / name).read_bytes(), value.encode())
        self.assertEqual(list(member["business"]), ["brief", "notes"])
        self.assertNotIn("notes", self.t.available_skills().values())
        self.assertFalse((self.imported / "notes").exists())
        self.assertFalse((Path.home() / ".codex").exists())
        uid = "a" * 64
        state["people"][uid] = dict(name="Guest")
        self.t.save(state)
        with patch("browser_tool.pages", return_value={}) as pages:
            guest = self.t.chat(state, member, uid)
            if not desktop:
                pages.assert_called_once_with(self.root, ["brief"])
        profile = self.t.s.get("isolate:" + guest["cid"])
        if desktop:
            _, _, permission = guest_config._validated(profile)
            self.assertIn(f"'{path}'='read'", permission)
            self.assertNotIn(f"'{path.parent}'", permission)
        else:
            self.assertIn(str(path), profile["shared"])
            self.assertNotIn(str(path.parent), profile["shared"])
        for chat in (guest, state["chats"]["owner:" + mid]):
            guide = (Path(chat["cwd"]) / "AGENTS.md").read_text("utf8")
            self.assertIn(str(path / "SKILL.md"), guide)
            self.assertIn("不授予权限", guide)
        another = self.hire("Second")
        other = Path(self.t.get()["members"][another]["business"]["notes"])
        self.assertNotEqual(other.parent, path)
        self.assertNotIn(str(other.parent), str(profile))
        # A future shipped skill with the same slug must not replace this member's copy.
        team.atomic(self.base / "skills/notes/SKILL.md", "New shipped document")
        with patch.dict(os.environ, BANZI_LANG="en"):
            self.start(desktop)
        member = self.t.get()["members"][mid]
        self.assertEqual(member["business"]["notes"], str(path / "SKILL.md"))
        self.assertIn("grant no permissions", (Path(guest["cwd"]) / "AGENTS.md").read_text("utf8"))
        self.assertEqual(self.spaces.call_count, 3)

    def test_desktop_member_directory_and_guest_profile(self):
        self.check_member(True)

    def test_community_member_directory_and_browser_grant(self):
        self.check_member(False)

    def test_revalidation_and_whole_selection_preflight(self):
        self.start()
        original = self.t.get()
        for relative in ("references/../other.md", "references/code.py", "extra.txt", "../SKILL.md"):
            with self.subTest(relative=relative):
                package = documents() | documents("audit")
                package["audit"][relative] = "Invalid entry.\n"
                with self.assertRaises(Rejected):
                    self.t.hire(self.card, skills=["notes", "audit"], portable=package)
        with self.assertRaises(Rejected):
            self.t.hire(self.card, skills=["notes", "missing"], portable=documents())
        with self.assertRaises(Rejected):
            self.t.hire(self.card, skills=["brief"], portable=documents())
        with patch.object(referral, "validate_documents", side_effect=Rejected("changed")) as check:
            with self.assertRaisesRegex(Rejected, "changed"):
                self.hire()
            check.assert_called_once_with(documents())
        self.assertFalse(self.imported.exists())
        self.assertEqual(self.t.get(), original)

    def test_collision_and_untrusted_roots_are_never_reused(self):
        self.start()
        existing = self.imported / "audit/SKILL.md"
        team.atomic(existing, documents("audit")["audit"]["SKILL.md"])
        with self.assertRaises(Rejected):
            self.t.hire(self.card, skills=["notes", "audit"], portable=documents() | documents("audit"))
        self.assertFalse((self.imported / ".referrals").exists())
        self.assertEqual(existing.read_text("utf8"), documents("audit")["audit"]["SKILL.md"])
        directory = self.imported / ".referrals" / ("f" * 32)
        directory.mkdir(parents=True)
        marker = directory / "marker.txt"
        marker.write_text("untouched", encoding="utf8")
        with patch("team.uuid.uuid4", return_value=Mock(hex="f" * 32)):
            with self.assertRaises(Rejected):
                self.hire()
        self.assertEqual(list(directory.iterdir()), [marker])

    def test_redirected_parent_rejected_before_writes(self):
        self.start()
        self.imported.mkdir()
        outside = self.base / "outside"
        outside.mkdir()
        target = self.imported / ".referrals"
        try:
            target.symlink_to(outside, target_is_directory=True)
        except OSError:
            # A non-admin Windows account may not be able to make real symlinks.
            # Simulate the resolved target without granting the test extra rights.
            target.mkdir()
            resolve = Path.resolve
            def redirected(path, *args, **kwargs):
                if path.is_relative_to(target):
                    return outside / path.relative_to(target)
                return resolve(path, *args, **kwargs)
            self.enterContext(patch.object(Path, "resolve", redirected))
        with self.assertRaises(Rejected):
            self.hire()
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(list(target.iterdir()), [])

    def test_write_failure_after_first_skill_removes_partial_batch(self):
        self.start()
        original = team._ReferralFiles.write
        def write(files, path, text):
            if path.parent.name == "audit":
                raise OSError("disk full")
            original(files, path, text)
        with patch.object(team._ReferralFiles, "write", write):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.t.hire(self.card, skills=["notes", "audit"], portable=documents() | documents("audit"))
        self.assertFalse(self.imported.exists())
        self.assertEqual(list(self.t.get()["members"]), ["deputy"])

    def test_failed_save_cleans_only_files_created_for_this_hire(self):
        self.start(True)
        previous = self.hire("First")
        before = self.t.get()
        original = Path(before["members"][previous]["business"]["notes"])
        tree = set(self.base.rglob("*"))
        with patch.object(self.t, "save", side_effect=OSError("not saved")):
            with self.assertRaisesRegex(OSError, "not saved"):
                self.t.hire(self.card, skills=["notes", "audit"], portable=documents() | documents("audit"))
        self.assertEqual(self.t.get(), before)
        self.assertEqual(set(self.base.rglob("*")), tree)
        self.assertEqual(original.read_text("utf8"), documents()["notes"]["SKILL.md"])

    def test_failed_completion_keeps_documents_for_restart(self):
        self.start()
        with patch.object(self.t, "complete", side_effect=Rejected("interrupted")):
            with self.assertRaisesRegex(Rejected, "interrupted"):
                self.hire()
        pending, = [m for m in self.t.get()["members"].values() if not m["ready"]]
        path = Path(pending["business"]["notes"])
        self.assertTrue(path.is_file())
        self.start()
        resumed = self.t.get()["members"][pending["id"]]
        self.assertTrue(resumed["ready"])
        self.assertEqual(resumed["business"], pending["business"])
        self.assertEqual(self.spaces.call_count, 2)
