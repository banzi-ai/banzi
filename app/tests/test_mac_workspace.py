"""Moving an installed release must not invalidate room and visitor settings."""

import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import extensions
import isolation
import native
import provider_config
import settings
import team


class ReleaseWorkspaces(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home, self.root = tmp / "home", tmp / "data"
        self.home.mkdir()
        self.user = self.home / "config.toml"
        self.user.write_bytes(b'model = "fixture"\n[features]\nhooks = false\n')
        self.enterContext(patch.object(Path, "home", return_value=tmp))
        self.enterContext(patch.object(settings, "_standalone", True))
        self.enterContext(patch.object(settings, "data_root", return_value=self.root))
        self.enterContext(patch.dict(os.environ, BANZI_ALLOW_GUESTS="1"))
        self.enterContext(patch.object(provider_config, "_local", (
            self.root / ".codex-community", self.home
        )))
        self.enterContext(patch.object(native.Native, "models", return_value={"stub": ["medium"]}))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))
        self.old = tmp / "original"
        shutil.copytree(team.GUIDES, self.old / "guides")
        shutil.copytree(team.BASE / "skills" / "brief", self.old / "skills" / "brief")
        self.mid = "b" * 32
        self.t = team.Team(self.root, codec=SimpleNamespace(protect=bytes, unprotect=bytes))
        self.addCleanup(self.t.s.db.close)
        self.state = self.t.get()
        self.state["members"][self.mid] = dict(
            id=self.mid, name="Test", kind="牛", role="writer", duty="test", ready=True,
            personal="member-" + self.mid, business={"brief": str(self.old / "skills/brief/SKILL.md")},
        )
        self.state["apps"][self.mid] = {"version": "original"}
        self.t.s.put("msg:existing", {"status": "完成", "receipts": ["original"]})

    def add_chat(self, number):
        mid = self.mid
        group = number % 2 == 1
        room = "oc_room" + str(number)
        uid = team.group_uid(mid, "original", room) if group else native.key("guest", str(number))
        self.state["people"][uid] = (
            dict(group=True, member=mid, binding="original", room=room)
            if group else {mid: "guest" + str(number)}
        )
        cwd = self.root / "项目" / uid / mid
        cwd.mkdir(parents=True)
        cid = uid + ":" + mid
        self.state["chats"][cid] = dict(
            cid=cid, uid=uid, member=mid, group=group, cwd=str(cwd),
            project="local-" + native.key(str(cwd.parent)), thread="saved-" + str(number)
        )
        return cwd / ".codex/config.toml"

    def previous_install(self, count):
        # The 0.2.0-alpha.92 and .102 releases used the same standalone profile format.
        paths = [self.add_chat(i) for i in range(count)]
        with patch.multiple(team, BASE=self.old, GUIDES=self.old / "guides"):
            self.t.save(self.state)
            self.t.setup()
        return paths

    def test_cold_upgrade_rebinds_profiles_before_synchronizing_the_sidebar(self):
        paths = self.previous_install(29)
        saved = self.t.s.get("team")
        old = {path: path.read_bytes() for path in [self.user, *paths]}
        shared = [team.GUIDES / "banzi-common", team.BASE / "skills" / "brief"]
        for chat in saved["chats"].values():
            record = self.t.s.get("isolate:" + chat["cid"])
            self.assertEqual(record["shared"][0], str(self.old / "guides/banzi-common"))
            # Identical skill contents do not authorize new paths before setup.
            with self.assertRaisesRegex(native.Rejected, "Guest skill bindings changed"):
                isolation.local_policy(record, Path(chat["cwd"]), shared)
        with patch("guest_config.remove_local", side_effect=AssertionError("unexpected removal")) as remove:
            self.t.setup()
            remove.assert_not_called()
        current = self.t.s.get("team")
        self.assertEqual(saved["chats"], current["chats"])
        self.assertEqual(saved["apps"], current["apps"])
        self.assertEqual(saved["people"], current["people"])
        self.assertEqual(self.t.s.get("msg:existing"), {"status": "完成", "receipts": ["original"]})
        self.assertEqual({path: path.read_bytes() for path in old}, old)
        for chat in current["chats"].values():
            cwd = Path(chat["cwd"])
            record = self.t.s.get("isolate:" + chat["cid"])
            self.assertEqual(record, isolation.profile(cwd, shared))
            self.assertTrue(extensions.sync_local_guest(self.t, chat))

    def test_upgrade_keeps_user_edits_and_removes_revoked_profile_only(self):
        edited, revoked, kept = self.previous_install(3)
        self.old.rename(self.old.with_name("retired"))
        data = edited.read_bytes() + b"# personal change\n"
        edited.write_bytes(data)
        policy = kept.read_bytes()
        state = self.t.s.get("team")
        chat = next(c for c in state["chats"].values() if c["group"])
        state["revoked"].append(chat["cid"])
        self.t.save(state)
        with self.assertLogs(extensions.__name__, "WARNING"):
            self.t.setup()
        self.assertEqual(edited.read_bytes(), data)
        self.assertFalse(revoked.exists())
        self.assertEqual(kept.read_bytes(), policy)
        self.assertNotIn(chat["verifiedProfile"].encode(), self.user.read_bytes())
